"""Gold -> PostgreSQL, com SQLAlchemy, numa unica transacao.

Confere o manifesto do gold, cria as tabelas se faltarem, troca todo o conteudo e
valida contra o gold ANTES do COMMIT. Qualquer problema faz ROLLBACK: o banco fica
como estava. Rodar de novo da o mesmo resultado.

--recriar apaga e recria as cinco tabelas, na mesma transacao (so quando pedido).
"""
import argparse
import logging
import sys

import duckdb
from sqlalchemy import create_engine, func, insert, inspect, select, text
from sqlalchemy.exc import SQLAlchemyError

import config
import manifesto
from auditoria import Auditoria
from captura import configurar_log
from db_models import DIMENSOES, FATOS, TABELAS, dim_municipios, dim_ncm, dim_paises, metadata
from duck import conectar, linhas
from manifesto import ManifestoInvalido
from s3_utils import FalhaS3

log = logging.getLogger("carga")

LOTE = 10_000


class CargaRecusada(Exception):
    """Estrutura ou conteudo nao confere: provoca o ROLLBACK."""


def gold(tabela) -> str:
    return f"read_parquet('{config.LAKE}gold/{tabela.name}.parquet')"


def colunas(tabela) -> str:
    return ", ".join(c.name for c in tabela.columns)


# ------------------------------------------------------------- estrutura

def estrutura_diferente(conn) -> list[str]:
    """create_all nao altera tabela existente: compara o banco com o modelo."""
    insp, problemas = inspect(conn), []
    for t in TABELAS:
        tipo = conn.dialect.type_compiler_instance.process
        modelo = {c.name: (tipo(c.type), c.nullable) for c in t.columns}
        banco = {c["name"]: (tipo(c["type"]), c["nullable"]) for c in insp.get_columns(t.name)}
        if modelo != banco:
            problemas.append(f"{t.name}: colunas {sorted(set(modelo.items()) ^ set(banco.items()))}")
        if [c.name for c in t.primary_key] != insp.get_pk_constraint(t.name)["constrained_columns"]:
            problemas.append(f"{t.name}: chave primária")
        fks_modelo = {(fk.parent.name, fk.column.table.name) for fk in t.foreign_keys}
        fks_banco = {(f["constrained_columns"][0], f["referred_table"])
                     for f in insp.get_foreign_keys(t.name)}
        if fks_modelo != fks_banco:
            problemas.append(f"{t.name}: chaves estrangeiras")
        checks = {c.name for c in t.constraints if c.name and c.name.startswith("ck_")}
        if checks != {c["name"] for c in insp.get_check_constraints(t.name)}:
            problemas.append(f"{t.name}: restrições CHECK")
    return problemas


# ------------------------------------------------------------- carga

def carregar(con, conn) -> None:
    nomes = ", ".join(t.name for t in TABELAS)
    conn.execute(text(f"TRUNCATE {nomes}"))   # reversivel: faz parte da transacao
    for t in TABELAS:
        cursor = con.execute(f"SELECT {colunas(t)} FROM {gold(t)}")
        campos, total = [c.name for c in t.columns], 0
        while lote := cursor.fetchmany(LOTE):   # tuplas com tipos nativos do Python
            conn.execute(insert(t), [dict(zip(campos, linha)) for linha in lote])
            total += len(lote)
        log.info("%s: %d linhas inseridas", t.name, total)


# ------------------------------------------------------------- validacao

def validar(con, conn, aud: Auditoria) -> None:
    for t in TABELAS:
        n_gold = linhas(con, f"SELECT count(*) FROM {gold(t)}")[0][0]
        n_pg = conn.execute(select(func.count()).select_from(t)).scalar_one()
        aud.exigir(n_pg == n_gold, f"{t.name}: {n_pg} linhas no PostgreSQL, {n_gold} no gold")

    for t in DIMENSOES:
        no_gold = set(linhas(con, f"SELECT {colunas(t)} FROM {gold(t)}"))
        no_pg = {tuple(r) for r in conn.execute(select(t))}
        aud.exigir(no_pg == no_gold, f"{t.name}: conteúdo difere do gold")

    for t in FATOS:
        por_ano_gold = {r[0]: tuple(int(x) for x in r[1:]) for r in linhas(con, f"""
            SELECT co_ano, count(*), sum(vl_fob), sum(kg_liquido) FROM {gold(t)} GROUP BY 1""")}
        por_ano_pg = {r[0]: tuple(int(x) for x in r[1:]) for r in conn.execute(
            select(t.c.co_ano, func.count(), func.sum(t.c.vl_fob), func.sum(t.c.kg_liquido))
            .group_by(t.c.co_ano))}
        for ano in sorted(set(por_ano_gold) | set(por_ano_pg)):
            g, p = por_ano_gold.get(ano), por_ano_pg.get(ano)
            aud.exigir(g == p, f"{t.name} {ano}: (linhas, FOB, kg) PostgreSQL {p}, gold {g}")

        medidas = (func.count(), func.sum(t.c.vl_fob), func.sum(t.c.kg_liquido))
        sem = tuple(conn.execute(select(*medidas)).one())
        com = tuple(conn.execute(select(*medidas).select_from(
            t.join(dim_ncm).join(dim_paises, t.c.co_pais == dim_paises.c.co_pais)
            .join(dim_municipios, t.c.co_mun == dim_municipios.c.co_mun))).one())
        aud.exigir(sem == com, f"{t.name}: com joins {com} difere de sem joins {sem}")
        log.info("%s: linhas %s, FOB %s, kg %s; com joins: idêntico=%s",
                 t.name, *sem, sem == com)


def main(recriar: bool = False) -> int:
    configurar_log()
    if not config.PG_URL:
        log.error("PG_URL não definida no .env")
        return 1
    aud = Auditoria()
    try:
        con = conectar()
        manifesto.conferir(con, "gold", config.ARQUIVOS_GOLD)
        # hide_parameters: uma mensagem de erro nunca despeja o lote inteiro no log.
        engine = create_engine(config.PG_URL, hide_parameters=True,
                               connect_args={"connect_timeout": 10})
        with engine.begin() as conn:   # sucesso: COMMIT; excecao: ROLLBACK
            if recriar:
                # Sem CASCADE: se algo depender das tabelas, o banco recusa.
                log.warning("--recriar: apagando %s", ", ".join(t.name for t in TABELAS))
                metadata.drop_all(conn)
            metadata.create_all(conn)
            if problemas := estrutura_diferente(conn):
                raise CargaRecusada("estrutura do banco difere do modelo: " + "; ".join(problemas)
                                    + ". Para apagar e recriar as cinco tabelas: "
                                      "python src/05_carga_postgres.py --recriar")
            carregar(con, conn)
            validar(con, conn, aud)
            if not aud.aprovada():
                raise CargaRecusada("validação reprovada")
            conn.execute(text("ANALYZE"))   # estatisticas para o planejador
    except (ManifestoInvalido, CargaRecusada) as e:
        log.error("%s; o banco ficou como estava", e)
        return 1
    except duckdb.Error as e:
        log.error("DuckDB: %s: %s; o banco ficou como estava", type(e).__name__, str(e)[:300])
        return 1
    except SQLAlchemyError as e:
        causa = str(getattr(e, "orig", None) or type(e).__name__)
        log.error("PostgreSQL: %s: %s; ROLLBACK, o banco ficou como estava",
                  type(e).__name__, causa[:300])
        return 1
    except FalhaS3 as e:
        log.error("S3: %s; o banco ficou como estava", e)
        return 1
    log.info("COMMIT: carga concluída e validada")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Carrega o gold no PostgreSQL.")
    parser.add_argument("--recriar", action="store_true",
                        help="apaga e recria as cinco tabelas antes de carregar")
    sys.exit(main(recriar=parser.parse_args().recriar))
