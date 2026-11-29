"""Bronze (CSV) -> silver (Parquet): tipa e padroniza, sem filtro e sem regra de negocio.

Padrao write-audit-publish: grava o Parquet local, audita o proprio arquivo gravado
e so envia ao S3 se TODAS as verificacoes passarem. A credencial nao pode apagar
objetos: um arquivo ruim no S3 nao poderia ser removido.
"""
import logging
import sys

import duckdb

import config
import s3_utils
from auditoria import Auditoria
from captura import configurar_log
from duck import conectar, linhas, um
from s3_utils import FalhaEnvio

log = logging.getLogger("silver")

CSV = "delim=';', header=true, all_varchar=true"
MESTRES = f"{config.BRONZE}dados_mestres/"
DIR_SILVER = config.RAIZ / "dados" / "silver"
PARQUETS = ("exportacoes", "importacoes", "sh4", "paises", "municipios")


def parcial(nome: str) -> str:
    return (DIR_SILVER / f"{nome}.parquet.part").as_posix()


def gravar(con, nome: str, consulta: str) -> None:
    """WRITE: Parquet local, ainda com nome provisorio."""
    DIR_SILVER.mkdir(parents=True, exist_ok=True)
    linhas(con, f"COPY ({consulta}) TO '{parcial(nome)}' (FORMAT parquet, COMPRESSION zstd)")
    n = um(con, f"SELECT count(*) FROM read_parquet('{parcial(nome)}')")
    log.info("%s: %d linhas gravadas localmente", nome, n)


# ---------------------------------------------------------------- fatos

def escrever_fato(con, nome: str) -> None:
    # Ordenar por SH4 e ano agrupa os valores iguais no mesmo bloco do Parquet, que
    # guarda min/max: ao filtrar o escopo, blocos inteiros sao pulados. As demais
    # chaves so deixam a ordem (e o arquivo) deterministica.
    gravar(con, nome, f"""
        SELECT CAST(inteiro(CO_ANO) AS SMALLINT) AS co_ano,
               CAST(inteiro(CO_MES) AS SMALLINT) AS co_mes,
               codigo(SH4, 4)                    AS co_sh4,
               codigo(CO_PAIS, 3)                AS co_pais,
               uf(SG_UF_MUN)                     AS sg_uf_mun,
               municipio(CO_MUN)                 AS co_mun,
               inteiro(KG_LIQUIDO)               AS kg_liquido,
               inteiro(VL_FOB)                   AS vl_fob
        FROM read_csv('{config.BRONZE}{nome}/*.csv', {CSV}, union_by_name=true)
        ORDER BY co_sh4, co_ano, co_mes, co_pais, co_mun""")


def auditar_fato(con, aud: Auditoria, nome: str, fluxo: str) -> None:
    f = f"read_parquet('{parcial(nome)}')"

    # Contra os totais oficiais: so os anos do escopo temporal do projeto.
    oficial = {a: (fob, kg, n) for a, fob, kg, n in linhas(con, f"""
        SELECT inteiro(CO_ANO), inteiro(VL_FOB), inteiro(KG_LIQUIDO), inteiro(NUMERO_LINHAS)
        FROM read_csv('{MESTRES}{fluxo}_TOTAIS_CONFERENCIA_MUN.csv', {CSV})
        WHERE inteiro(CO_ANO) >= {config.ANO_INICIAL}""")}
    silver = {a: (int(fob), int(kg), n) for a, fob, kg, n in linhas(con, f"""
        SELECT co_ano, sum(vl_fob), sum(kg_liquido), count(*) FROM {f} GROUP BY 1""")}
    aud.exigir(set(silver) == set(oficial),
               f"{nome}: anos do silver e dos totais oficiais diferem: "
               f"{sorted(set(silver) ^ set(oficial), key=str)}")
    anos = sorted(a for a in silver if a is not None)
    aud.exigir(bool(anos) and anos == list(range(config.ANO_INICIAL, anos[-1] + 1)),
               f"{nome}: série de anos com buraco: {anos}")
    for ano in sorted(set(silver) & set(oficial)):
        for medida, s, o in zip(("FOB", "kg", "linhas"), silver[ano], oficial[ano]):
            aud.exigir(s == o, f"{nome} {ano}: {medida} {s} difere do oficial {o} "
                               "(se a fonte revisou, rode os scripts 01 e 02 de novo)")

    nulos = um(con, f"""SELECT count(*) FROM {f} WHERE co_ano IS NULL OR co_mes IS NULL
        OR co_sh4 IS NULL OR co_pais IS NULL OR sg_uf_mun IS NULL OR co_mun IS NULL
        OR kg_liquido IS NULL OR vl_fob IS NULL""")
    aud.exigir(nulos == 0, f"{nome}: {nulos} linhas com nulo")
    meses = um(con, f"SELECT count(*) FROM {f} WHERE co_mes NOT BETWEEN 1 AND 12")
    aud.exigir(meses == 0, f"{nome}: {meses} linhas com mês fora de 1 a 12")
    repetidos = um(con, f"""SELECT count(*) FROM (SELECT 1 FROM {f}
        GROUP BY co_ano, co_mes, co_sh4, co_pais, co_mun HAVING count(*) > 1)""")
    aud.exigir(repetidos == 0, f"{nome}: {repetidos} grãos repetidos")

    # Qualidade da fonte: o silver e fiel a ela, entao so avisa. O gold proibe negativos.
    negativos = linhas(con, f"""SELECT co_ano, co_mes, co_sh4, co_pais, co_mun, kg_liquido, vl_fob
        FROM {f} WHERE kg_liquido < 0 OR vl_fob < 0""")
    aud.avisar(bool(negativos), f"{nome}: {len(negativos)} linha(s) negativa(s): {negativos[:5]}")
    zero = um(con, f"SELECT count(*) FROM {f} WHERE kg_liquido = 0 AND vl_fob > 0")
    aud.avisar(zero > 0, f"{nome}: {zero} linhas com peso zero e FOB maior que zero")


# ------------------------------------------------------------ cadastros

def escrever_cadastros(con) -> None:
    # strict_mode=false e escape: o arquivo tem aspas internas sem escape.
    linhas(con, f"""CREATE OR REPLACE TABLE ncm_bruto AS SELECT * FROM read_csv(
        '{MESTRES}NCM_SH.csv', {CSV}, encoding='latin-1',
        strict_mode=false, quote='"', escape='"')""")
    # Uma linha por SH6 na fonte -> uma por SH4: sem isto o join multiplica valores.
    gravar(con, "sh4", """
        SELECT DISTINCT codigo(CO_SH4, 4) AS co_sh4, trim(NO_SH4_POR) AS no_sh4,
                        codigo(CO_SH2, 2) AS co_sh2, trim(NO_SH2_POR) AS no_sh2
        FROM ncm_bruto ORDER BY ALL""")
    gravar(con, "paises", f"""
        SELECT codigo(CO_PAIS, 3) AS co_pais, trim(NO_PAIS) AS no_pais,
               trim(NO_PAIS_ING) AS no_pais_ing, trim(CO_PAIS_ISOA3) AS sigla_iso3
        FROM read_csv('{MESTRES}PAIS.csv', {CSV}, encoding='latin-1') ORDER BY ALL""")
    gravar(con, "municipios", f"""
        SELECT municipio(CO_MUN_GEO) AS co_mun, trim(NO_MUN_MIN) AS no_mun, uf(SG_UF) AS sg_uf
        FROM read_csv('{MESTRES}UF_MUN.csv', {CSV}, encoding='latin-1') ORDER BY ALL""")


def auditar_cadastros(con, aud: Auditoria) -> None:
    # Nenhuma linha perdida nem coluna deslocada pela leitura tolerante do NCM_SH.
    bruto = um(con, f"SELECT content FROM read_blob('{MESTRES}NCM_SH.csv')")
    esperado = len([x for x in bytes(bruto).split(b"\n") if x.strip()]) - 1
    lidas = um(con, "SELECT count(*) FROM ncm_bruto")
    aud.exigir(lidas == esperado, f"NCM_SH: {lidas} linhas lidas, {esperado} no arquivo")
    deslocadas = um(con, """SELECT count(*) FROM ncm_bruto
        WHERE NOT coalesce(regexp_full_match(CO_SH6, '[0-9]{6}')
              AND CO_SH4 = left(CO_SH6, 4) AND CO_SH2 = left(CO_SH6, 2), false)""")
    aud.exigir(deslocadas == 0, f"NCM_SH: {deslocadas} linhas com SH4/SH2 incoerente com o SH6")

    for nome, pk, obrigatorias in (("sh4", "co_sh4", ("no_sh4", "co_sh2", "no_sh2")),
                                   ("paises", "co_pais", ("no_pais",)),
                                   ("municipios", "co_mun", ("no_mun", "sg_uf"))):
        t = f"read_parquet('{parcial(nome)}')"
        total, distintos = linhas(con, f"SELECT count(*), count(DISTINCT {pk}) FROM {t}")[0]
        aud.exigir(total > 0 and total == distintos,
                   f"{nome}: {total} linhas para {distintos} valores de {pk}")
        vazios = um(con, f"SELECT count(*) FROM {t} WHERE " + " OR ".join(
            f"coalesce(CAST({c} AS VARCHAR), '') = ''" for c in (pk, *obrigatorias)))
        aud.exigir(vazios == 0, f"{nome}: {vazios} linhas com campo obrigatório vazio")


# ------------------------------------------------------------ publicacao

def publicar() -> None:
    """PUBLISH: so depois da auditoria o arquivo ganha nome definitivo e vai ao S3."""
    for nome in PARQUETS:
        destino = DIR_SILVER / f"{nome}.parquet"
        (DIR_SILVER / f"{nome}.parquet.part").replace(destino)
        key = s3_utils.chave("silver", destino.name)
        s3_utils.enviar(destino, key)
        log.info("publicado: %s (%.1f MB)", key, destino.stat().st_size / 1e6)


def main() -> int:
    configurar_log()
    aud = Auditoria()
    try:
        con = conectar()
        escrever_cadastros(con)
        auditar_cadastros(con, aud)
        for fluxo, nome in config.FLUXOS.items():
            escrever_fato(con, nome)
            auditar_fato(con, aud, nome, fluxo)
        if not aud.aprovada():
            log.error("nada foi enviado ao S3")
            return 1
        publicar()
    except duckdb.Error as e:
        log.error("DuckDB: %s: %s; nada foi enviado ao S3", type(e).__name__, str(e)[:300])
        return 1
    except FalhaEnvio as e:
        log.error("S3: %s; rode de novo para completar a publicação", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
