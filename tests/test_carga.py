"""Script 05 num PostgreSQL real, sempre no banco comex_teste (nunca no comex).

Precisa do container do docker-compose; sem ele, estes testes sao pulados.
"""
import importlib
import json

import duckdb
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError

import config
import duck
from db_models import TABELAS, metadata
from test_gold import adulterar_silver, fato, fonte, gold, silver_ok  # noqa: F401  (fixtures)
from test_silver import bronze, silver  # noqa: F401  (fixtures)

carga = importlib.import_module("05_carga_postgres")


@pytest.fixture
def engine(banco_de_teste):
    e = create_engine(banco_de_teste)
    assert e.url.database == "comex_teste"
    metadata.drop_all(e)
    yield e
    metadata.drop_all(e)
    e.dispose()


@pytest.fixture
def pronto(silver_ok, engine, monkeypatch):  # noqa: F811
    """Publica um gold em miniatura no S3 falso e aponta a carga para o banco de teste."""
    monkeypatch.setattr(config, "PG_URL", engine.url.render_as_string(hide_password=False))
    monkeypatch.setattr(carga, "conectar", lambda: duck.preparar(duckdb.connect()))
    monkeypatch.setattr(carga, "configurar_log", lambda: None)

    def f():
        silver_ok()
        assert gold.main() == 0
    return f


def conteudo(engine):
    with engine.connect() as c:
        return {t.name: sorted(map(tuple, c.execute(t.select())), key=str) for t in TABELAS}


@pytest.fixture
def adulterar_gold(s3, tmp_path):
    """Troca um Parquet do gold e acerta o manifesto."""
    def f(nome, consulta):
        key = f"teste_comex/gold/{nome}.parquet"
        novo = tmp_path / "gold_adulterado.parquet"
        consulta = consulta.replace("FROM t", f"FROM read_parquet('{(s3.espelho / key).as_posix()}')")
        duckdb.connect().execute(f"COPY ({consulta}) TO '{novo.as_posix()}' (FORMAT parquet)").fetchall()
        s3.gravar(key, novo.read_bytes())
        m = json.loads(s3.objetos["teste_comex/gold/_manifesto.json"])
        for a in m["arquivos"]:
            if a["nome"] == f"{nome}.parquet":
                a["sha256"] = carga.manifesto.s3_utils.sha256(key)
                a["linhas"] = duckdb.connect().execute(
                    f"SELECT count(*) FROM read_parquet('{novo.as_posix()}')").fetchall()[0][0]
        s3.gravar("teste_comex/gold/_manifesto.json", json.dumps(m).encode())
    return f


def test_carrega_as_cinco_tabelas(pronto, engine):
    pronto()
    assert carga.main() == 0
    c = conteudo(engine)
    assert c["fato_exportacoes"] == [(2023, 1, "1201", "160", 5107925, 1000, 500),
                                     (2024, 1, "1201", "160", 5107925, 1000, 500)]
    assert ("023", "Alemanha", "Germany", "DEU") in c["dim_paises"]
    assert (3450308, "São Paulo", "SP") in c["dim_municipios"]
    assert {r[0]: r[4:] for r in c["dim_ncm"] if r[4]} == config.SH4_ESCOPO


def test_tipos_no_banco(pronto, engine):
    pronto()
    assert carga.main() == 0
    tipos = {c["name"]: str(c["type"]) for c in inspect(engine).get_columns("fato_exportacoes")}
    assert tipos == {"co_ano": "SMALLINT", "co_mes": "SMALLINT", "co_sh4": "VARCHAR(4)",
                     "co_pais": "VARCHAR(3)", "co_mun": "INTEGER",
                     "kg_liquido": "BIGINT", "vl_fob": "BIGINT"}
    padrao = [c["default"] for c in inspect(engine).get_columns("dim_municipios")]
    assert padrao == [None, None, None]   # nenhum SERIAL


def test_rodar_duas_vezes_da_o_mesmo_resultado(pronto, engine):
    pronto()
    assert carga.main() == 0
    antes = conteudo(engine)
    assert carga.main() == 0
    assert conteudo(engine) == antes


def test_carga_nova_substitui_a_antiga(fonte, pronto, engine):  # noqa: F811
    pronto()
    assert carga.main() == 0
    fonte.fatos["EXP", 2024] = [fato(2024, "09", "1005", "023", "SP", "3450308", 7, 8)]
    pronto()
    assert carga.main() == 0
    assert conteudo(engine)["fato_exportacoes"] == [
        (2023, 1, "1201", "160", 5107925, 1000, 500), (2024, 9, "1005", "023", 3450308, 7, 8)]


def test_peso_acima_do_limite_de_integer(fonte, pronto, engine):  # noqa: F811
    fonte.fatos["EXP", 2024].append(fato(2024, "09", "1201", "023", "SP", "3450308", 2386702473, 1))
    pronto()
    assert carga.main() == 0
    assert 2386702473 in {r[5] for r in conteudo(engine)["fato_exportacoes"]}


# ------------------------------------------------------------- rollback

def preparar_antes_e_depois(fonte, pronto, engine):  # noqa: F811
    pronto()
    assert carga.main() == 0
    antes = conteudo(engine)
    fonte.fatos["EXP", 2024].append(fato(2024, "09", "1201", "023", "SP", "3450308", 1, 1))
    pronto()
    return antes


@pytest.mark.parametrize("tabela", [t.name for t in TABELAS])
def test_erro_no_meio_da_carga_preserva_o_banco(
        fonte, pronto, engine, monkeypatch, caplog, tabela):  # noqa: F811
    antes = preparar_antes_e_depois(fonte, pronto, engine)
    original = carga.insert

    def falha(t):
        if t.name == tabela:
            raise SQLAlchemyError("queda simulada")
        return original(t)
    monkeypatch.setattr(carga, "insert", falha)
    assert carga.main() == 1
    assert conteudo(engine) == antes and "ROLLBACK" in caplog.text


def test_validacao_reprovada_faz_rollback(fonte, pronto, engine, monkeypatch, caplog):  # noqa: F811
    antes = preparar_antes_e_depois(fonte, pronto, engine)
    original = carga.carregar

    def com_bug(con, conn):
        original(con, conn)
        conn.execute(text("UPDATE fato_exportacoes SET vl_fob = vl_fob + 1 WHERE co_ano = 2024"))
    monkeypatch.setattr(carga, "carregar", com_bug)
    assert carga.main() == 1
    assert "fato_exportacoes 2024" in caplog.text and conteudo(engine) == antes


def test_primeira_carga_que_falha_nao_deixa_tabelas(pronto, engine, monkeypatch):
    pronto()
    monkeypatch.setattr(carga, "validar", lambda con, conn, aud: aud.exigir(False, "x"))
    assert carga.main() == 1
    assert inspect(engine).get_table_names() == []


@pytest.mark.parametrize("comando, mensagem", [
    ("DELETE FROM fato_importacoes WHERE co_ano = 2023", "fato_importacoes: 1 linhas"),
    ("UPDATE fato_importacoes SET kg_liquido = kg_liquido + 1", "fato_importacoes 2023"),
    ("UPDATE dim_paises SET no_pais = 'x' WHERE co_pais = '023'", "dim_paises: conteúdo difere"),
    ("DELETE FROM dim_municipios WHERE co_mun = 3450308", "dim_municipios: 1 linhas"),
    ("UPDATE dim_ncm SET cultura = 'Milho' WHERE co_sh4 = '1201'", "dim_ncm: conteúdo difere"),
    ("""ALTER TABLE fato_exportacoes DROP CONSTRAINT fato_exportacoes_co_pais_fkey;
        UPDATE fato_exportacoes SET co_pais = '999' WHERE co_ano = 2023""", "com joins"),
])
def test_cada_validacao_detecta(pronto, engine, monkeypatch, caplog, comando, mensagem):
    pronto()
    original = carga.carregar

    def com_bug(con, conn):
        original(con, conn)
        for parte in comando.split(";"):
            conn.execute(text(parte))
    monkeypatch.setattr(carga, "carregar", com_bug)
    assert carga.main() == 1
    assert mensagem in caplog.text


# ------------------------------------- o banco recusa dado invalido

# A mensagem tem de citar a restricao certa: outra poderia recusar antes e esconder a falta.
@pytest.mark.parametrize("nome, consulta, restricao", [
    ("fato_exportacoes", "SELECT * FROM t UNION ALL SELECT * FROM t", "fato_exportacoes_pkey"),
    ("fato_exportacoes", "SELECT * REPLACE ('777' AS co_pais) FROM t",
     "fato_exportacoes_co_pais_fkey"),
    ("fato_exportacoes", "SELECT * REPLACE ('9999' AS co_sh4) FROM t",
     "fato_exportacoes_co_sh4_fkey"),
    ("fato_exportacoes", "SELECT * REPLACE (1 AS co_mun) FROM t",
     "fato_exportacoes_co_mun_fkey"),
    ("fato_exportacoes", "SELECT * REPLACE (-1 AS vl_fob) FROM t",
     "ck_fato_exportacoes_medidas"),
    ("fato_exportacoes", "SELECT * REPLACE (-1 AS kg_liquido) FROM t",
     "ck_fato_exportacoes_medidas"),
    ("fato_exportacoes", "SELECT * REPLACE (13 AS co_mes) FROM t",
     "ck_fato_exportacoes_mes"),
    ("fato_exportacoes", "SELECT * REPLACE (2009 AS co_ano) FROM t WHERE co_ano = 2023",
     "ck_fato_exportacoes_ano"),
    ("fato_exportacoes", "SELECT * REPLACE (CAST(NULL AS BIGINT) AS vl_fob) FROM t",
     "vl_fob"),
    ("dim_ncm", "SELECT * REPLACE ('Café' AS cultura, 'derivado' AS categoria) FROM t",
     "ck_dim_ncm_cultura"),
    ("dim_ncm", "SELECT * REPLACE ('outra' AS categoria, 'Soja' AS cultura) FROM t",
     "ck_dim_ncm_categoria"),
    ("dim_ncm", "SELECT * REPLACE (CAST(NULL AS VARCHAR) AS categoria) FROM t",
     "ck_dim_ncm_escopo"),
    ("dim_ncm", "SELECT * REPLACE ('99' AS co_sh2) FROM t", "ck_dim_ncm_sh2"),
    ("dim_ncm", "SELECT * REPLACE (replace(co_sh4, '0901', '09A1') AS co_sh4) FROM t",
     "ck_dim_ncm_sh4"),
    ("dim_paises", "SELECT * REPLACE (replace(co_pais, '023', '23') AS co_pais) FROM t",
     "ck_dim_paises_codigo"),
    ("dim_municipios", "SELECT * REPLACE ('s1' AS sg_uf) FROM t", "ck_dim_municipios_uf"),
])
def test_banco_recusa_dado_invalido(pronto, engine, adulterar_gold, caplog, nome, consulta, restricao):
    pronto()
    assert carga.main() == 0
    antes = conteudo(engine)
    adulterar_gold(nome, consulta)
    assert carga.main() == 1
    erro = next(r.getMessage() for r in caplog.records if "IntegrityError" in r.getMessage())
    assert f'"{restricao}"' in erro
    assert conteudo(engine) == antes


# ------------------------------------------------------------- manifesto e estrutura

def test_gold_inconsistente_interrompe_antes_de_tocar_no_banco(pronto, engine, s3, caplog, monkeypatch):
    pronto()
    s3.gravar("teste_comex/gold/dim_paises.parquet", b"lixo")
    monkeypatch.setattr(carga, "create_engine", lambda *a, **k: pytest.fail("tocou no banco"))
    assert carga.main() == 1
    assert "camada gold inconsistente" in caplog.text


@pytest.mark.parametrize("comando", [
    "ALTER TABLE dim_paises ADD COLUMN extra TEXT",
    "ALTER TABLE fato_exportacoes ALTER COLUMN vl_fob TYPE NUMERIC",
    "ALTER TABLE dim_ncm ALTER COLUMN no_sh2 DROP NOT NULL",
    "ALTER TABLE fato_importacoes DROP CONSTRAINT ck_fato_importacoes_medidas",
    "ALTER TABLE fato_importacoes DROP CONSTRAINT fato_importacoes_co_sh4_fkey",
    "ALTER TABLE fato_importacoes DROP CONSTRAINT fato_importacoes_pkey",
])
def test_estrutura_antiga_e_recusada(pronto, engine, caplog, comando):
    pronto()
    assert carga.main() == 0
    with engine.begin() as c:
        c.execute(text(comando))
    assert carga.main() == 1
    assert "estrutura do banco difere do modelo" in caplog.text
    assert "python src/05_carga_postgres.py --recriar" in caplog.text
    # O comando sugerido resolve, e a partir dai a carga normal volta a funcionar.
    assert carga.main(recriar=True) == 0
    assert carga.main() == 0


def test_recriar_que_falha_devolve_as_tabelas_antigas(pronto, engine, monkeypatch):
    pronto()
    assert carga.main() == 0
    with engine.begin() as c:
        c.execute(text("ALTER TABLE dim_paises ADD COLUMN extra TEXT DEFAULT 'guardado'"))
    antes = conteudo(engine)
    monkeypatch.setattr(carga, "validar", lambda con, conn, aud: aud.exigir(False, "x"))
    assert carga.main(recriar=True) == 1
    assert conteudo(engine) == antes
    with engine.connect() as c:
        assert set(c.execute(text("SELECT extra FROM dim_paises")).scalars()) == {"guardado"}


def test_recriar_nao_apaga_o_que_depende_das_tabelas(pronto, engine, caplog):
    pronto()
    assert carga.main() == 0
    antes = conteudo(engine)
    with engine.begin() as c:
        c.execute(text("CREATE VIEW minha_view AS SELECT * FROM dim_paises"))
    try:
        assert carga.main(recriar=True) == 1
        assert "ROLLBACK" in caplog.text and conteudo(engine) == antes
        assert inspect(engine).get_view_names() == ["minha_view"]
    finally:
        with engine.begin() as c:
            c.execute(text("DROP VIEW minha_view"))


def test_recriar_so_mexe_nas_cinco_tabelas(pronto, engine):
    pronto()
    assert carga.main() == 0
    with engine.begin() as c:
        c.execute(text("CREATE TABLE outra (x INT)"))
        c.execute(text("INSERT INTO outra VALUES (7)"))
    try:
        assert carga.main(recriar=True) == 0
        with engine.connect() as c:
            assert c.execute(text("SELECT x FROM outra")).scalar() == 7
    finally:
        with engine.begin() as c:
            c.execute(text("DROP TABLE outra"))


def test_sem_a_opcao_nada_e_recriado(pronto, engine, monkeypatch):
    pronto()
    monkeypatch.setattr(carga.metadata, "drop_all", lambda *a, **k: pytest.fail("apagou tabelas"))
    assert carga.main() == 0
    monkeypatch.undo()


@pytest.mark.parametrize("argumentos, esperado", [([], False), (["--recriar"], True)])
def test_opcao_na_linha_de_comando(argumentos, esperado):
    import runpy
    import sys
    from unittest.mock import patch
    recebido = []
    # Para logo no inicio de main: so interessa o argumento que chegou.
    with patch.object(sys, "argv", ["05_carga_postgres.py", *argumentos]), \
            patch("captura.configurar_log", lambda: recebido.append(
                sys._getframe(1).f_locals["recriar"])), \
            patch.object(config, "PG_URL", None), pytest.raises(SystemExit) as saida:
        runpy.run_path(carga.__file__, run_name="__main__")
    assert saida.value.code == 1 and recebido == [esperado]


def test_banco_fora_do_ar_nao_mostra_senha(pronto, monkeypatch, caplog):
    pronto()
    monkeypatch.setattr(config, "PG_URL", "postgresql+psycopg://u:SENHA_X@127.0.0.1:1/x")
    assert carga.main() == 1
    assert "OperationalError" in caplog.text and "SENHA_X" not in caplog.text


def test_sem_pg_url(pronto, monkeypatch, caplog):
    monkeypatch.setattr(config, "PG_URL", None)
    assert carga.main() == 1
    assert "PG_URL não definida" in caplog.text
