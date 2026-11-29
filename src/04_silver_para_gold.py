"""Silver -> gold: so o escopo (soja, milho, algodao), em modelo estrela.

Confere o manifesto do silver antes de ler. Depois, write-audit-publish: grava os
cinco Parquets locais, audita os arquivos gravados e so publica (manifesto por
ultimo) se tudo passar. Se algo falha, o gold anterior continua no S3.
"""
import logging
import sys

import duckdb

import config
import duck
import manifesto
from auditoria import Auditoria
from captura import configurar_log
from duck import conectar, linhas, um
from manifesto import ManifestoInvalido
from s3_utils import FalhaS3

log = logging.getLogger("gold")

DIR_GOLD = config.RAIZ / "dados" / "gold"
PARQUETS = config.ARQUIVOS_GOLD
CHAVES = "co_ano, co_mes, co_sh4, co_pais, co_mun"


def gold(nome: str) -> str:
    """O Parquet do gold recem-gravado, ainda local."""
    return f"read_parquet('{duck.parcial(DIR_GOLD, nome)}')"


def gravar(con, nome: str, consulta: str) -> None:
    duck.gravar(con, DIR_GOLD, nome, consulta)


# ------------------------------------------------------------- preparacao

def preparar(con) -> None:
    """Views do silver, tabela de escopo e as linhas do silver dentro do escopo."""
    for nome in config.ARQUIVOS_SILVER:
        linhas(con, f"CREATE OR REPLACE VIEW s_{nome} AS "
                    f"SELECT * FROM read_parquet('{config.LAKE}silver/{nome}.parquet')")
    linhas(con, "CREATE OR REPLACE TABLE escopo "
                "(co_sh4 VARCHAR PRIMARY KEY, cultura VARCHAR, categoria VARCHAR)")
    for sh4, (cultura, categoria) in config.SH4_ESCOPO.items():
        linhas(con, "INSERT INTO escopo VALUES (?, ?, ?)", [sh4, cultura, categoria])
    for nome in config.FLUXOS.values():
        # SEMI JOIN: filtra sem poder multiplicar linhas.
        linhas(con, f"CREATE OR REPLACE TABLE e_{nome} AS "
                    f"SELECT * FROM s_{nome} SEMI JOIN escopo USING (co_sh4)")
    uniao = " UNION ALL ".join(f"SELECT * FROM e_{n}" for n in config.FLUXOS.values())
    linhas(con, f"CREATE OR REPLACE VIEW e_todos AS {uniao}")
    # Codigos usados no escopo e ausentes do cadastro.
    linhas(con, """CREATE OR REPLACE TABLE orfaos_pais AS
        SELECT co_pais, count(*) AS n, sum(vl_fob) AS fob
        FROM e_todos ANTI JOIN s_paises USING (co_pais) GROUP BY 1""")
    linhas(con, """CREATE OR REPLACE TABLE orfaos_mun AS
        SELECT co_mun, count(*) AS n, sum(vl_fob) AS fob,
               CASE WHEN count(DISTINCT sg_uf_mun) = 1 THEN min(sg_uf_mun) ELSE 'ND' END AS sg_uf
        FROM e_todos ANTI JOIN s_municipios USING (co_mun) GROUP BY 1""")


def auditar_silver(con, aud: Auditoria) -> None:
    """O que precisa ser visto antes de somar ou de completar cadastros."""
    for nome in config.FLUXOS.values():
        # Antes do SUM: depois de somado, um negativo some dentro de um positivo.
        negativos = linhas(con, f"""SELECT {CHAVES}, vl_fob, kg_liquido FROM e_{nome}
            WHERE vl_fob < 0 OR kg_liquido < 0 ORDER BY ALL""")
        detalhe = "".join(
            f"\n    co_ano={a} co_mes={m} co_sh4={s} co_pais={p} co_mun={c} "
            f"vl_fob={f} kg_liquido={k}" for a, m, s, p, c, f, k in negativos)
        aud.exigir(not negativos, f"{nome}: {len(negativos)} linha(s) negativa(s) no escopo; "
                                  f"investigue na fonte antes de seguir:{detalhe}")

        divergem = linhas(con, f"""SELECT e.co_mun, e.sg_uf_mun, m.sg_uf, count(*)
            FROM e_{nome} e JOIN s_municipios m USING (co_mun)
            WHERE e.sg_uf_mun <> m.sg_uf GROUP BY ALL ORDER BY ALL""")
        aud.exigir(not divergem, f"{nome}: UF da fato difere do cadastro "
                                 f"(co_mun, UF fato, UF cadastro, linhas): {divergem[:5]}")

        presentes = {r[0] for r in linhas(con, f"SELECT DISTINCT co_sh4 FROM e_{nome}")}
        ausentes = sorted(set(config.SH4_ESCOPO) - presentes)
        aud.avisar(bool(ausentes), f"{nome}: SH4 do escopo sem nenhuma linha: {ausentes}")

        n, fob = linhas(con, f"""SELECT count(*), coalesce(sum(vl_fob), 0) FROM e_{nome}
            WHERE sg_uf_mun IN ('EX', 'ND')""")[0]
        aud.avisar(n > 0, f"{nome}: {n} linhas em município EX ou ND (FOB {fob}), mantidas")

    cadastrados = {r[0] for r in linhas(con, "SELECT co_sh4 FROM s_sh4 SEMI JOIN escopo USING (co_sh4)")}
    faltam = sorted(set(config.SH4_ESCOPO) - cadastrados)
    aud.exigir(not faltam, f"SH4 do escopo fora do cadastro: {faltam}")

    # Diferenca de codificacao faria uma UF inteira ficar sem cadastro. Medido em todos
    # os produtos: no escopo, uma UF com um so municipio orfao pareceria "inteira".
    uniao = " UNION ".join(f"SELECT sg_uf_mun, co_mun FROM s_{n}" for n in config.FLUXOS.values())
    ufs = [r[0] for r in linhas(con, f"""SELECT sg_uf_mun FROM ({uniao}) f
        LEFT JOIN s_municipios m USING (co_mun) WHERE sg_uf_mun NOT IN ('EX', 'ND')
        GROUP BY 1 HAVING count(m.no_mun) = 0 ORDER BY 1""")]
    aud.exigir(not ufs, f"UFs inteiras sem cadastro de município: {ufs}; "
                        "provável diferença de codificação, crie uma regra de conversão")

    for tabela, chave in (("orfaos_pais", "co_pais"), ("orfaos_mun", "co_mun")):
        orfaos = linhas(con, f"SELECT {chave}, n, fob FROM {tabela} ORDER BY 1")
        aud.avisar(bool(orfaos), f"{len(orfaos)} {chave} sem cadastro, viram 'Não identificado' "
                                 f"(código, linhas, FOB): {orfaos[:10]}")


# ---------------------------------------------------------------- write

def escrever(con) -> None:
    for nome in config.FLUXOS.values():
        # SUM devolve HUGEINT; o CAST falha se nao couber em BIGINT.
        gravar(con, f"fato_{nome}", f"""
            SELECT {CHAVES}, CAST(sum(kg_liquido) AS BIGINT) AS kg_liquido,
                   CAST(sum(vl_fob) AS BIGINT) AS vl_fob
            FROM e_{nome} GROUP BY {CHAVES} ORDER BY {CHAVES}""")
    gravar(con, "dim_ncm", """
        SELECT co_sh4, no_sh4, co_sh2, no_sh2, cultura, categoria
        FROM s_sh4 LEFT JOIN escopo USING (co_sh4) ORDER BY co_sh4""")
    gravar(con, "dim_paises", """
        SELECT co_pais, no_pais, no_pais_ing, sigla_iso3 FROM s_paises
        UNION ALL
        SELECT co_pais, 'Não identificado (código ' || co_pais || ')', NULL, NULL FROM orfaos_pais
        ORDER BY co_pais""")
    gravar(con, "dim_municipios", """
        SELECT co_mun, no_mun, sg_uf FROM s_municipios
        UNION ALL
        SELECT co_mun, 'Não identificado (código ' || co_mun || ')', sg_uf FROM orfaos_mun
        ORDER BY co_mun""")


# ---------------------------------------------------------------- audit

def auditar_gold(con, aud: Auditoria) -> None:
    for nome, pk, obrigatorias, origem, extras in (
            ("dim_ncm", "co_sh4", ("no_sh4", "co_sh2", "no_sh2"), "s_sh4", None),
            ("dim_paises", "co_pais", ("no_pais",), "s_paises", "orfaos_pais"),
            ("dim_municipios", "co_mun", ("no_mun", "sg_uf"), "s_municipios", "orfaos_mun")):
        total, distintos = linhas(con, f"SELECT count(*), count(DISTINCT {pk}) FROM {gold(nome)}")[0]
        aud.exigir(total > 0 and total == distintos,
                   f"{nome}: {total} linhas para {distintos} valores de {pk}")
        esperado = um(con, f"SELECT count(*) FROM {origem}")
        esperado += um(con, f"SELECT count(*) FROM {extras}") if extras else 0
        aud.exigir(total == esperado, f"{nome}: {total} linhas, esperadas {esperado}")
        vazios = um(con, f"SELECT count(*) FROM {gold(nome)} WHERE " + " OR ".join(
            f"coalesce(CAST({c} AS VARCHAR), '') = ''" for c in (pk, *obrigatorias)))
        aud.exigir(vazios == 0, f"{nome}: {vazios} linhas com campo obrigatório vazio")

    marcados = {r[0]: (r[1], r[2]) for r in linhas(con, f"""SELECT co_sh4, cultura, categoria
        FROM {gold('dim_ncm')} WHERE cultura IS NOT NULL OR categoria IS NOT NULL""")}
    aud.exigir(marcados == config.SH4_ESCOPO,
               f"dim_ncm: cultura/categoria diferem do escopo: {marcados}")

    for nome in config.FLUXOS.values():
        auditar_fato(con, aud, nome)


def auditar_fato(con, aud: Auditoria, nome: str) -> None:
    f, t = gold(f"fato_{nome}"), f"fato_{nome}"
    resumo = "count(*), coalesce(sum(vl_fob), 0), coalesce(sum(kg_liquido), 0)"
    silver = linhas(con, f"SELECT {resumo} FROM e_{nome}")[0]
    sem_join = linhas(con, f"SELECT {resumo} FROM {f}")[0]
    aud.exigir(sem_join[0] > 0, f"{t}: vazia")
    aud.exigir(sem_join == silver, f"{t}: (linhas, FOB, kg) {sem_join} difere do silver {silver}")

    # A prova central: juntar as dimensoes nao multiplica nem perde nada.
    com_join = linhas(con, f"""SELECT {resumo} FROM {f}
        JOIN {gold('dim_ncm')} USING (co_sh4) JOIN {gold('dim_paises')} USING (co_pais)
        JOIN {gold('dim_municipios')} USING (co_mun)""")[0]
    aud.exigir(com_join == sem_join,
               f"{t}: com joins {com_join} difere de sem joins {sem_join}")

    for dim, chave in (("dim_ncm", "co_sh4"), ("dim_paises", "co_pais"),
                       ("dim_municipios", "co_mun")):
        n = um(con, f"SELECT count(*) FROM {f} ANTI JOIN {gold(dim)} USING ({chave})")
        aud.exigir(n == 0, f"{t}: {n} linhas sem par em {dim}")

    for regra, condicao in (
            ("com nulo", "co_ano IS NULL OR co_mes IS NULL OR co_sh4 IS NULL OR co_pais IS NULL "
                         "OR co_mun IS NULL OR kg_liquido IS NULL OR vl_fob IS NULL"),
            ("com mês inválido", "co_mes NOT BETWEEN 1 AND 12"),
            ("com ano fora do escopo", f"co_ano < {config.ANO_INICIAL}"),
            ("negativas", "kg_liquido < 0 OR vl_fob < 0")):
        n = um(con, f"SELECT count(*) FROM {f} WHERE {condicao}")
        aud.exigir(n == 0, f"{t}: {n} linhas {regra}")
    repetidas = um(con, f"SELECT count(*) FROM (SELECT 1 FROM {f} GROUP BY {CHAVES} HAVING count(*) > 1)")
    aud.exigir(repetidas == 0, f"{t}: {repetidas} chaves primárias repetidas")
    zero = um(con, f"SELECT count(*) FROM {f} WHERE kg_liquido = 0 AND vl_fob > 0")
    aud.avisar(zero > 0, f"{t}: {zero} linhas com peso zero e FOB maior que zero")


def main() -> int:
    configurar_log()
    aud = Auditoria()
    try:
        con = conectar()
        manifesto.conferir(con, "silver", config.ARQUIVOS_SILVER)
        preparar(con)
        auditar_silver(con, aud)
        escrever(con)
        auditar_gold(con, aud)
        if not aud.aprovada():
            log.error("nada foi enviado ao S3; o gold anterior continua lá")
            return 1
        manifesto.publicar(con, "gold", DIR_GOLD, PARQUETS)
    except ManifestoInvalido as e:
        log.error("%s", e)
        return 1
    except duckdb.Error as e:
        log.error("DuckDB: %s: %s; nada foi enviado ao S3", type(e).__name__, str(e)[:300])
        return 1
    except FalhaS3 as e:
        log.error("S3: %s; rode de novo", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
