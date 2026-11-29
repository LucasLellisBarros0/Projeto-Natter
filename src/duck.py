"""Conexao DuckDB em memoria, com leitura do S3 e macros de conversao rigorosa."""
import logging
from pathlib import Path

import duckdb

import config

log = logging.getLogger("duck")

# lpad corta o excesso em silencio ('12345' -> '1234') e CAST arredonda ('1.5' -> 2).
# Por isso o formato e conferido antes: valor estranho interrompe o script.
MACROS = """
CREATE OR REPLACE MACRO codigo(x, n) AS
    CASE WHEN regexp_full_match(x, '[0-9]{1,' || n || '}') THEN lpad(x, n, '0')
         ELSE error('codigo invalido: ' || coalesce(x, 'NULO')) END;
CREATE OR REPLACE MACRO inteiro(x) AS
    CASE WHEN regexp_full_match(x, '-?[0-9]+') THEN CAST(x AS BIGINT)
         ELSE error('inteiro invalido: ' || coalesce(x, 'NULO')) END;
CREATE OR REPLACE MACRO municipio(x) AS
    CASE WHEN regexp_full_match(x, '[1-9][0-9]{6}') THEN CAST(x AS INTEGER)
         ELSE error('municipio invalido: ' || coalesce(x, 'NULO')) END;
CREATE OR REPLACE MACRO uf(x) AS
    CASE WHEN regexp_full_match(upper(x), '[A-Z]{2}') THEN upper(x)
         ELSE error('UF invalida: ' || coalesce(x, 'NULO')) END;
"""


def linhas(con, sql: str, parametros=None) -> list[tuple]:
    """Executa e consome todo o resultado (o DuckDB 2 exige isso entre consultas)."""
    return con.execute(sql, parametros or []).fetchall()


def um(con, sql: str, parametros=None):
    """Primeira coluna da primeira linha."""
    return linhas(con, sql, parametros)[0][0]


def parcial(pasta: Path, nome: str) -> str:
    return (pasta / f"{nome}.parquet.part").as_posix()


def gravar(con, pasta: Path, nome: str, consulta: str) -> None:
    """WRITE: Parquet local, ainda com nome provisorio."""
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = parcial(pasta, nome)
    linhas(con, f"COPY ({consulta}) TO '{arquivo}' (FORMAT parquet, COMPRESSION zstd)")
    n = um(con, f"SELECT count(*) FROM read_parquet('{arquivo}')")
    log.info("%s: %d linhas gravadas localmente", nome, n)


def preparar(con):
    for comando in MACROS.split(";"):
        if comando.strip():
            linhas(con, comando)
    pasta_tmp = config.RAIZ / "dados" / "tmp"
    pasta_tmp.mkdir(parents=True, exist_ok=True)
    linhas(con, f"SET temp_directory = '{pasta_tmp.as_posix()}'")
    return con


def conectar():
    """As credenciais vem do ambiente (CHAIN 'env'): nunca aparecem no SQL nem no log."""
    con = duckdb.connect()
    for extensao in ("httpfs", "aws"):
        linhas(con, f"INSTALL {extensao}")
        linhas(con, f"LOAD {extensao}")
    linhas(con, "CREATE SECRET s3_bronze (TYPE s3, PROVIDER credential_chain, "
                f"CHAIN 'env', REGION '{config.AWS_REGION}')")
    return preparar(con)
