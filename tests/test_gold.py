"""Script 04 sobre um silver real em miniatura, gerado pelo script 03."""
import importlib
import json
import logging

import duckdb
import pytest

import config
import duck
import manifesto
import s3_utils
from manifesto import ManifestoInvalido
from test_silver import bronze, fato, ncm, silver  # noqa: F401  (fixtures)

gold = importlib.import_module("04_silver_para_gold")

PREFIXO = "teste_comex/gold/"


@pytest.fixture
def fonte(bronze, tmp_path, monkeypatch):  # noqa: F811
    """Bronze com os 7 SH4 do escopo e cafe (0901), fora do escopo."""
    for sh6 in ("100510", "520100", "230400", "150710", "520210", "520300"):
        bronze.ncm.append(ncm(sh6, "x", f"Produto {sh6[:4]}"))
    monkeypatch.setattr(gold, "DIR_GOLD", tmp_path / "gold")
    monkeypatch.setattr(gold, "conectar", lambda: duck.preparar(duckdb.connect()))
    monkeypatch.setattr(gold, "configurar_log", lambda: None)
    return bronze


@pytest.fixture
def silver_ok(fonte, caplog):
    def f():
        caplog.set_level(logging.INFO)
        fonte.escrever()
        assert silver.main() == 0
        caplog.clear()
    return f


@pytest.fixture
def rodar(silver_ok):
    def f():
        silver_ok()
        return gold.main()
    return f


@pytest.fixture
def ler(s3):
    def f(nome, sql="SELECT * FROM t"):
        arq = (s3.espelho / PREFIXO / f"{nome}.parquet").as_posix()
        return duckdb.connect().execute(sql.replace("FROM t", f"FROM read_parquet('{arq}')")).fetchall()
    return f


@pytest.fixture
def adulterar_silver(s3, tmp_path):
    """Troca um Parquet do silver e acerta o manifesto: so a auditoria do gold pode pegar."""
    def f(nome, consulta):
        key = f"teste_comex/silver/{nome}.parquet"
        novo = (tmp_path / "adulterado.parquet").as_posix()
        atual = (s3.espelho / key).as_posix()
        duckdb.connect().execute(
            f"COPY ({consulta.replace('FROM t', f'''FROM read_parquet('{atual}')''')}) "
            f"TO '{novo}' (FORMAT parquet)").fetchall()
        s3.gravar(key, (tmp_path / "adulterado.parquet").read_bytes())
        m = json.loads(s3.objetos["teste_comex/silver/_manifesto.json"])
        for a in m["arquivos"]:
            if a["nome"] == f"{nome}.parquet":
                a["sha256"] = s3_utils.sha256(key)
                a["linhas"] = duckdb.connect().execute(
                    f"SELECT count(*) FROM read_parquet('{novo}')").fetchall()[0][0]
        s3.gravar("teste_comex/silver/_manifesto.json", json.dumps(m).encode())
    return f


def sem_gold(s3):
    return not [k for k in s3.objetos if k.startswith(PREFIXO)]


def conferir_gold():
    manifesto.conferir(duck.preparar(duckdb.connect()), "gold", gold.PARQUETS)


# ------------------------------------------------------------- caminho feliz

def test_publica_as_cinco_tabelas_e_o_manifesto(rodar, s3):
    assert rodar() == 0
    assert {k for k in s3.objetos if k.startswith(PREFIXO)} == {
        f"{PREFIXO}{n}.parquet" for n in gold.PARQUETS} | {PREFIXO + "_manifesto.json"}
    conferir_gold()


def test_so_o_escopo_vai_para_a_fato(rodar, ler):
    assert rodar() == 0
    assert ler("fato_exportacoes") == [(2023, 1, "1201", "160", 5107925, 1000, 500),
                                       (2024, 1, "1201", "160", 5107925, 1000, 500)]


def test_tipos(rodar, ler):
    assert rodar() == 0
    tipos = [(r[0], r[1]) for r in ler("fato_importacoes", "DESCRIBE SELECT * FROM t")]
    assert tipos == [("co_ano", "SMALLINT"), ("co_mes", "SMALLINT"), ("co_sh4", "VARCHAR"),
                     ("co_pais", "VARCHAR"), ("co_mun", "INTEGER"),
                     ("kg_liquido", "BIGINT"), ("vl_fob", "BIGINT")]


def test_dim_ncm_completa_com_cultura_so_no_escopo(rodar, ler):
    assert rodar() == 0
    d = {r[0]: r[4:] for r in ler("dim_ncm")}
    assert {k: v for k, v in d.items() if v != (None, None)} == config.SH4_ESCOPO
    assert d["0901"] == (None, None) and len(d) == 8


def test_dimensoes_completas(rodar, ler):
    assert rodar() == 0
    assert ("023", "Alemanha", "Germany", "DEU") in ler("dim_paises")
    assert (3450308, "São Paulo", "SP") in ler("dim_municipios")


def test_ex_e_nd_sao_mantidos_com_aviso(fonte, rodar, ler, caplog):
    fonte.mun.append('"9999999";"ND";"Município Não Declarado";"ND"')
    fonte.fatos["EXP", 2024].append(fato(2024, "07", "1201", "160", "ND", "9999999", 5, 6))
    assert rodar() == 0
    assert (2024, 7, "1201", "160", 9999999, 5, 6) in ler("fato_exportacoes")
    assert "1 linhas em município EX ou ND (FOB 6)" in caplog.text


def test_avisa_sh4_sem_linhas_e_peso_zero(fonte, rodar, caplog):
    fonte.fatos["EXP", 2024].append(fato(2024, "07", "1005", "160", "MT", "5107925", 0, 6))
    assert rodar() == 0
    assert "fato_exportacoes: 1 linhas com peso zero" in caplog.text
    assert "exportacoes: SH4 do escopo sem nenhuma linha: ['1507', '2304'" in caplog.text


# ------------------------------------------------------------- negativos

@pytest.mark.parametrize("kg, fob", [(0, -1), (-5, 10)])
def test_negativo_no_escopo_interrompe_lista_a_linha_e_preserva_o_gold(
        fonte, rodar, s3, caplog, kg, fob):
    assert rodar() == 0
    antes = {k: v for k, v in s3.objetos.items() if k.startswith(PREFIXO)}
    fonte.fatos["IMP", 2024].append(fato(2024, "03", "1005", "023", "SP", "3450308", kg, fob))
    assert rodar() == 1
    assert (f"co_ano=2024 co_mes=3 co_sh4=1005 co_pais=023 co_mun=3450308 "
            f"vl_fob={fob} kg_liquido={kg}") in caplog.text
    assert {k: v for k, v in s3.objetos.items() if k.startswith(PREFIXO)} == antes
    conferir_gold()


def test_negativo_escondido_na_soma_e_detectado(rodar, silver_ok, adulterar_silver, s3, caplog):
    silver_ok()
    adulterar_silver("exportacoes", """SELECT * FROM t UNION ALL
        SELECT * REPLACE (CAST(-1 AS BIGINT) AS vl_fob) FROM t WHERE co_sh4 = '1201'""")
    assert gold.main() == 1
    assert "vl_fob=-1" in caplog.text and sem_gold(s3)


def test_negativo_fora_do_escopo_nao_interrompe(fonte, rodar):
    fonte.fatos["IMP", 2024].append(fato(2024, "03", "0901", "023", "SP", "3450308", 0, -1))
    assert rodar() == 0


# ------------------------------------------------------------- orfaos

def test_pais_orfao_vira_nao_identificado_sem_perder_valor(fonte, rodar, ler, caplog):
    fonte.fatos["EXP", 2024].append(fato(2024, "03", "1201", "777", "MT", "5107925", 1, 90))
    assert rodar() == 0
    assert ("777", "Não identificado (código 777)", None, None) in ler("dim_paises")
    assert ler("fato_exportacoes", "SELECT sum(vl_fob) FROM t") == [(1090,)]
    assert "1 co_pais sem cadastro" in caplog.text and "('777', 1, 90)" in caplog.text


def test_orfao_fora_do_escopo_nao_entra_na_dimensao(fonte, rodar, ler):
    fonte.fatos["EXP", 2024].append(fato(2024, "03", "0901", "777", "MT", "5107925", 1, 90))
    assert rodar() == 0
    assert "777" not in {r[0] for r in ler("dim_paises")}


def test_municipio_orfao_usa_a_uf_da_fato(fonte, rodar, ler):
    fonte.fatos["EXP", 2024].append(fato(2024, "03", "1201", "160", "MT", "5199999", 1, 90))
    fonte.fatos["IMP", 2024].append(fato(2024, "03", "1201", "160", "MT", "5199999", 1, 90))
    assert rodar() == 0
    assert (5199999, "Não identificado (código 5199999)", "MT") in ler("dim_municipios")


def test_municipio_orfao_com_duas_ufs_fica_nd(fonte, rodar, ler):
    fonte.fatos["EXP", 2024] += [fato(2024, "03", "1201", "160", "MT", "5199999", 1, 90),
                                 fato(2024, "04", "1201", "160", "SP", "5199999", 1, 90)]
    assert rodar() == 0
    assert (5199999, "Não identificado (código 5199999)", "ND") in ler("dim_municipios")


def test_uf_inteira_orfa_interrompe(fonte, rodar, s3, caplog):
    fonte.fatos["EXP", 2024].append(fato(2024, "03", "0901", "160", "GO", "5208707", 1, 90))
    assert rodar() == 1
    assert "UFs inteiras sem cadastro de município: ['GO']" in caplog.text and sem_gold(s3)


def test_uf_diferente_do_cadastro_interrompe(fonte, rodar, s3, caplog):
    fonte.fatos["EXP", 2024].append(fato(2024, "03", "1201", "160", "SP", "5107925", 1, 90))
    assert rodar() == 1
    assert "UF da fato difere" in caplog.text and sem_gold(s3)


def test_sh4_do_escopo_fora_do_cadastro_interrompe(fonte, rodar, s3, caplog):
    fonte.ncm = [x for x in fonte.ncm if '"5203"' not in x]
    assert rodar() == 1
    assert "SH4 do escopo fora do cadastro: ['5203']" in caplog.text and sem_gold(s3)


# -------------------------------------------- silver errado com manifesto certo

@pytest.mark.parametrize("nome, consulta, mensagem", [
    ("sh4", "SELECT * FROM t UNION ALL SELECT * FROM t WHERE co_sh4 = '1201'", "com joins"),
    ("paises", "SELECT * FROM t UNION ALL SELECT * FROM t WHERE co_pais = '160'", "com joins"),
    ("municipios", "SELECT * FROM t UNION ALL SELECT * FROM t WHERE co_mun = 5107925", "com joins"),
    ("exportacoes", "SELECT * FROM t UNION ALL SELECT * FROM t", "difere do silver"),
    ("exportacoes", "SELECT * REPLACE (CAST(13 AS SMALLINT) AS co_mes) FROM t", "mês inválido"),
    ("exportacoes", "SELECT * REPLACE (CAST(2009 AS SMALLINT) AS co_ano) FROM t", "ano fora"),
    ("exportacoes", "SELECT * REPLACE (CAST(NULL AS SMALLINT) AS co_mes) FROM t", "com nulo"),
    ("exportacoes", "SELECT * REPLACE (CAST(NULL AS BIGINT) AS vl_fob) FROM t", "com nulo"),
    ("exportacoes", "SELECT * FROM t WHERE co_sh4 = '0901'", "vazia"),
    ("sh4", "SELECT * REPLACE ('' AS no_sh4) FROM t", "obrigatório vazio"),
    ("paises", "SELECT * REPLACE ('' AS no_pais) FROM t", "obrigatório vazio"),
    ("municipios", "SELECT * REPLACE ('' AS no_mun) FROM t", "obrigatório vazio"),
])
def test_silver_errado_interrompe(silver_ok, adulterar_silver, s3, caplog, nome, consulta, mensagem):
    silver_ok()
    adulterar_silver(nome, consulta)
    assert gold.main() == 1
    assert mensagem in caplog.text and sem_gold(s3)


# ------------------------------------------------------------- manifesto

def test_silver_inconsistente_interrompe_antes_de_ler(rodar, silver_ok, s3, caplog, monkeypatch):
    silver_ok()
    s3.gravar("teste_comex/silver/paises.parquet", b"lixo")
    monkeypatch.setattr(gold, "preparar", lambda con: pytest.fail("leu o silver sem conferir"))
    assert gold.main() == 1
    assert "camada silver inconsistente" in caplog.text
    assert "rode de novo o script que grava a camada silver" in caplog.text and sem_gold(s3)


def test_silver_sem_manifesto_interrompe(silver_ok, s3, caplog):
    silver_ok()
    del s3.objetos["teste_comex/silver/_manifesto.json"]
    assert gold.main() == 1
    assert "silver/_manifesto.json não existe" in caplog.text


@pytest.mark.parametrize("nome", ["fato_importacoes.parquet", "dim_municipios.parquet",
                                  "_manifesto.json"])
def test_envio_do_gold_interrompido_e_detectado(fonte, rodar, s3, nome):
    assert rodar() == 0
    for fluxo in ("EXP", "IMP"):
        fonte.fatos[fluxo, 2024].append(fato(2024, "05", "1201", "160", "MT", "5107925", 9, 9))
    s3.morre_em = "gold/" + nome
    with pytest.raises(KeyboardInterrupt):
        rodar()
    s3.morre_em = None
    with pytest.raises(ManifestoInvalido, match="gold inconsistente"):
        conferir_gold()
    assert rodar() == 0
    conferir_gold()


def test_falha_de_envio_termina_com_1(silver_ok, s3):
    silver_ok()
    s3.falhas = 3
    assert gold.main() == 1


def test_reexecucao_gera_os_mesmos_parquets(rodar, s3):
    assert rodar() == 0
    antes = {k: v for k, v in s3.objetos.items() if k.endswith(".parquet")}
    assert rodar() == 0
    assert {k: v for k, v in s3.objetos.items() if k.endswith(".parquet")} == antes


# --------------------------------------- cada barreira da auditoria, isolada

@pytest.mark.parametrize("nome, consulta, mensagem", [
    ("dim_ncm", "SELECT * FROM t UNION ALL SELECT * FROM t WHERE co_sh4 = '0901'", "valores de co_sh4"),
    ("dim_paises", "SELECT * FROM t UNION ALL SELECT * FROM t WHERE co_pais = '023'", "valores de co_pais"),
    ("dim_municipios", "SELECT * FROM t UNION ALL SELECT * FROM t WHERE co_mun = 3450308",
     "valores de co_mun"),
    ("dim_paises", "SELECT * FROM t WHERE co_pais <> '023'", "dim_paises: 1 linhas, esperadas 2"),
    ("dim_ncm", "SELECT * REPLACE (nullif(cultura, 'Milho') AS cultura) FROM t", "diferem do escopo"),
    ("dim_ncm", "SELECT * REPLACE (coalesce(categoria, 'derivado') AS categoria) FROM t",
     "diferem do escopo"),
    ("dim_ncm", "SELECT * FROM t WHERE co_sh4 <> '1201'", "sem par em dim_ncm"),
    ("dim_paises", "SELECT * FROM t WHERE co_pais <> '160'", "sem par em dim_paises"),
    ("dim_municipios", "SELECT * FROM t WHERE co_mun <> 5107925", "sem par em dim_municipios"),
    ("fato_importacoes", "SELECT * FROM t UNION ALL SELECT * FROM t", "chaves primárias repetidas"),
    ("fato_importacoes", "SELECT * REPLACE (vl_fob + 1 AS vl_fob) FROM t", "difere do silver"),
    ("fato_importacoes", "SELECT * REPLACE (kg_liquido + 1 AS kg_liquido) FROM t", "difere do silver"),
    ("fato_importacoes", "SELECT * REPLACE (-vl_fob AS vl_fob) FROM t", "linhas negativas"),
    ("fato_importacoes", "SELECT * REPLACE (-kg_liquido AS kg_liquido) FROM t", "linhas negativas"),
])
def test_auditoria_do_gold_gravado(silver_ok, tmp_path, nome, consulta, mensagem):
    silver_ok()
    con = gold.conectar()
    gold.preparar(con)
    gold.escrever(con)
    parte = duck.parcial(gold.DIR_GOLD, nome)
    novo = (tmp_path / "novo.parquet").as_posix()
    trocada = consulta.replace("FROM t", f"FROM read_parquet('{parte}')")
    duck.linhas(con, f"COPY ({trocada}) TO '{novo}' (FORMAT parquet)")
    (tmp_path / "novo.parquet").replace(parte)
    aud = gold.Auditoria()
    gold.auditar_gold(con, aud)
    assert any(mensagem in e for e in aud.erros), aud.erros


def test_grao_repetido_e_somado(silver_ok):
    silver_ok()
    con = gold.conectar()
    gold.preparar(con)
    duck.linhas(con, "INSERT INTO e_exportacoes SELECT * REPLACE (3 AS kg_liquido, 4 AS vl_fob) "
                     "FROM e_exportacoes WHERE co_ano = 2023")
    gold.escrever(con)
    assert duck.linhas(con, f"SELECT kg_liquido, vl_fob FROM {gold.gold('fato_exportacoes')} "
                            "WHERE co_ano = 2023") == [(1003, 504)]
