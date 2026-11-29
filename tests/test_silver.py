"""Script 03 com bronze local em miniatura, DuckDB sem S3 e S3 falso."""
import importlib
import logging
from pathlib import Path

import duckdb
import pytest

import config
import duck

silver = importlib.import_module("03_bronze_para_silver")

CAB_FATO = config.CABECALHO_FATO
CAB_NCM = config.DADOS_MESTRES["NCM_SH.csv"][1]
CAB_PAIS = config.DADOS_MESTRES["PAIS.csv"][1]
CAB_MUN = config.DADOS_MESTRES["UF_MUN.csv"][1]
CAB_TOT = config.DADOS_MESTRES["EXP_TOTAIS_CONFERENCIA_MUN.csv"][1]


def ncm(sh6, desc6, desc4, sh4=None):
    sh4 = sh4 or sh6[:4]
    col = [sh6, desc6, "e", "i", sh4, desc4, "e", "i", sh6[:2], "Capítulo ", "e", "i", "I", "S", "s", "s"]
    return ";".join(f'"{c}"' for c in col)


def fato(ano, mes, sh4, pais, uf, mun, kg, fob):
    return f'"{ano}";"{mes}";"{sh4}";"{pais}";"{uf}";"{mun}";{kg};{fob}'


class Bronze:
    def __init__(self, raiz: Path):
        self.raiz = raiz
        self.fatos = {}
        for fluxo, pasta in (("EXP", "exportacoes"), ("IMP", "importacoes")):
            for ano in (2023, 2024):
                self.fatos[fluxo, ano] = [
                    fato(ano, "01", "1201", "160", "MT", "5107925", 1000, 500),
                    fato(ano, "02", "0901", "023", "SP", "3450308", 3000000000, 7)]
        self.ncm = [ncm("120110", "Soja para semeadura", "Soja, mesmo triturada"),
                    ncm("120190", 'Soja "exceto" semeadura', "Soja, mesmo triturada "),
                    ncm("090111", "Café", "Café")]
        self.pais = ['"023";"276";"DEU";"Alemanha";"Germany";"A"', '"160";"156";"CHN";"China";"China";"C"']
        self.mun = ['"5107925";"SORRISO";"Sorriso";"MT"', '"3450308";"SAO PAULO";"São Paulo";"SP"']
        self.totais = {}

    def escrever(self):
        for d in ("exportacoes", "importacoes", "dados_mestres"):
            (self.raiz / d).mkdir(parents=True, exist_ok=True)
        tot = {"EXP": [], "IMP": []}
        for (fluxo, ano), regs in self.fatos.items():
            pasta = config.FLUXOS[fluxo]
            self._csv(f"{pasta}/{fluxo}_{ano}_MUN.csv", CAB_FATO, regs)
            fob = sum(int(r.split(";")[-1]) for r in regs if r.split(";")[-1].lstrip("-").isdigit())
            kg = sum(int(r.split(";")[-2]) for r in regs if r.split(";")[-2].lstrip("-").isdigit())
            f, k, n = self.totais.get((fluxo, ano), (fob, kg, len(regs)))
            tot[fluxo].append(f'"{fluxo}_{ano}_MUN.csv";"{ano}";{k};{f};{n}')
        for fluxo in tot:
            tot[fluxo].append(f'"{fluxo}_1997_MUN.csv";"1997";1;1;1')   # fora do escopo
            self._csv(f"dados_mestres/{fluxo}_TOTAIS_CONFERENCIA_MUN.csv", CAB_TOT, tot[fluxo])
        self._csv("dados_mestres/NCM_SH.csv", CAB_NCM, self.ncm)
        self._csv("dados_mestres/PAIS.csv", CAB_PAIS, self.pais)
        self._csv("dados_mestres/UF_MUN.csv", CAB_MUN, self.mun)

    def _csv(self, nome, cab, regs):
        c = ";".join(f'"{x}"' for x in cab.split(";"))
        (self.raiz / nome).write_bytes(("\r\n".join([c, *regs]) + "\r\n").encode("latin-1"))


@pytest.fixture
def bronze(tmp_path, monkeypatch, s3, esperas):
    b = tmp_path / "bronze"
    monkeypatch.setattr(config, "BRONZE", b.as_posix() + "/")
    monkeypatch.setattr(config, "ANO_INICIAL", 2023)
    monkeypatch.setattr(config, "RAIZ", tmp_path)
    monkeypatch.setattr(silver, "MESTRES", b.as_posix() + "/dados_mestres/")
    monkeypatch.setattr(silver, "DIR_SILVER", tmp_path / "silver")
    monkeypatch.setattr(silver, "conectar", lambda: duck.preparar(duckdb.connect()))
    monkeypatch.setattr(silver, "configurar_log", lambda: None)
    s3.espelho = tmp_path / "s3"
    monkeypatch.setattr(config, "LAKE", (s3.espelho / "teste_comex").as_posix() + "/")
    return Bronze(b)


@pytest.fixture
def rodar(bronze, caplog):
    def f():
        caplog.set_level(logging.INFO)
        bronze.escrever()
        return silver.main()
    return f


def ler(tmp_path, nome, sql="SELECT * FROM t"):
    arq = (tmp_path / "silver" / f"{nome}.parquet").as_posix()
    return duckdb.connect().execute(sql.replace("FROM t", f"FROM read_parquet('{arq}')")).fetchall()


def test_publica_os_cinco_parquets_e_o_manifesto(rodar, s3):
    assert rodar() == 0
    assert set(s3.objetos) == {f"teste_comex/silver/{n}.parquet" for n in silver.PARQUETS} | {
        "teste_comex/silver/_manifesto.json"}


def test_tipos_e_zeros_a_esquerda(rodar, tmp_path):
    assert rodar() == 0
    tipos = {r[0]: r[1] for r in ler(tmp_path, "exportacoes", "DESCRIBE SELECT * FROM t")}
    assert tipos == {"co_ano": "SMALLINT", "co_mes": "SMALLINT", "co_sh4": "VARCHAR",
                     "co_pais": "VARCHAR", "sg_uf_mun": "VARCHAR", "co_mun": "INTEGER",
                     "kg_liquido": "BIGINT", "vl_fob": "BIGINT"}
    assert (2023, 2, "0901", "023", "SP", 3450308, 3000000000, 7) in ler(tmp_path, "exportacoes")


def test_codigos_sem_zero_na_fonte_recebem_zero(bronze, rodar, tmp_path):
    bronze.fatos["EXP", 2023] = [fato(2023, "1", "901", "23", "SP", "3450308", 1, 1)]
    assert rodar() == 0
    assert (2023, 1, "0901", "023", "SP", 3450308, 1, 1) in ler(tmp_path, "exportacoes")


def test_sh4_tem_uma_linha_por_posicao_e_acentos(rodar, tmp_path):
    assert rodar() == 0
    assert ler(tmp_path, "sh4") == [("0901", "Café", "09", "Capítulo"),
                                    ("1201", "Soja, mesmo triturada", "12", "Capítulo")]
    assert (3450308, "São Paulo", "SP") in ler(tmp_path, "municipios")


def test_silver_nao_filtra_e_sai_ordenado(bronze, rodar, tmp_path):
    for mes in ("12", "03"):   # fora de ordem e depois do 0901 no arquivo
        bronze.fatos["EXP", 2023].append(fato(2023, mes, "0101", "160", "MT", "5107925", 1, 1))
    assert rodar() == 0
    ordem = ler(tmp_path, "exportacoes", "SELECT co_sh4, co_ano FROM t")
    assert ordem == sorted(ordem) and {x[0] for x in ordem} == {"0101", "0901", "1201"}


def test_negativo_e_peso_zero_so_avisam_e_ficam_no_silver(bronze, rodar, tmp_path, caplog):
    bronze.fatos["IMP", 2024] += [fato(2024, "03", "1201", "160", "MT", "5107925", 0, -1),
                                  fato(2024, "04", "1201", "160", "MT", "5107925", 0, 9)]
    assert rodar() == 0
    assert "1 linha(s) negativa(s)" in caplog.text and "1 linhas com peso zero" in caplog.text
    assert (-1,) in ler(tmp_path, "importacoes", "SELECT vl_fob FROM t")


@pytest.mark.parametrize("registro", [
    fato(2023, "03", "12345", "160", "MT", "5107925", 1, 1),     # lpad cortaria
    fato(2023, "03", "12A1", "160", "MT", "5107925", 1, 1),
    fato(2023, "03", "", "160", "MT", "5107925", 1, 1),
    fato(2023, "03", "1201", "1600", "MT", "5107925", 1, 1),
    fato(2023, "03", "1201", "160", "M1", "5107925", 1, 1),
    fato(2023, "03", "1201", "160", "MT", "0107925", 1, 1),
    fato(2023, "03", "1201", "160", "MT", "510792", 1, 1),
    fato(2023, "03", "1201", "160", "MT", "5107925", "1.5", 1),  # CAST arredondaria
    fato(2023, "03", "1201", "160", "MT", "5107925", 1, "1e3"),
    fato(2023, "03", "1201", "160", "MT", "5107925", 1, ""),
    fato(2023, "13", "1201", "160", "MT", "5107925", 1, 1),
    fato(2023, "01", "1201", "160", "MT", "5107925", 1, 1),      # grao repetido
])
def test_dado_invalido_nao_publica_nada(bronze, rodar, s3, registro):
    bronze.fatos["EXP", 2023].append(registro)
    assert rodar() == 1
    assert s3.objetos == {}


@pytest.mark.parametrize("pos", [0, 1, 2])
def test_total_diferente_do_oficial_nao_publica(bronze, rodar, s3, caplog, pos):
    certo = [507, 3000001000, 2]
    certo[pos] += 1
    bronze.totais["EXP", 2024] = tuple(certo)
    assert rodar() == 1
    assert s3.objetos == {} and "difere do oficial" in caplog.text
    assert "rode o script 01 com --ano 2024 e depois o 02" in caplog.text


def test_buraco_na_serie_nao_publica(bronze, rodar, s3, caplog):
    for fluxo in ("EXP", "IMP"):
        bronze.fatos[fluxo, 2026] = [fato(2026, "01", "1201", "160", "MT", "5107925", 1, 1)]
    assert rodar() == 1
    assert s3.objetos == {} and "buraco" in caplog.text


def test_ano_oficial_que_falta_no_bronze_nao_publica(bronze, rodar, s3, caplog):
    bronze.escrever()
    (bronze.raiz / "exportacoes" / "EXP_2024_MUN.csv").unlink()
    bronze.escrever = lambda: None
    assert rodar() == 1
    assert s3.objetos == {} and "anos do silver" in caplog.text


@pytest.mark.parametrize("quebra", [
    lambda b: b.ncm.append(ncm("120199", "x", "Outra descrição")),            # 2 linhas p/ 1201
    lambda b: b.ncm.append(ncm("100510", "Milho", "Milho", sh4="1006")),     # coluna deslocada
    lambda b: b.pais.append('"160";"156";"CHN";"China 2";"China";"C"'),      # pais repetido
    lambda b: b.pais.append('"161";"1";"AAA";"";"x";"x"'),                   # nome vazio
    lambda b: b.mun.append('"5107925";"X";"X";"MT"'),                        # municipio repetido
])
def test_cadastro_invalido_nao_publica(bronze, rodar, s3, quebra):
    quebra(bronze)
    assert rodar() == 1
    assert s3.objetos == {}


def test_linha_perdida_na_leitura_do_ncm_e_detectada(bronze, rodar, s3, monkeypatch, caplog):
    original = silver.escrever_cadastros

    def perde(con):
        original(con)
        con.execute("DELETE FROM ncm_bruto WHERE CO_SH6 = '090111'").fetchall()
    monkeypatch.setattr(silver, "escrever_cadastros", perde)
    assert rodar() == 1
    assert s3.objetos == {} and "linhas lidas" in caplog.text


def test_falha_de_envio_termina_com_1(rodar, s3):
    s3.falhas = 3
    assert rodar() == 1


def test_reexecucao_gera_os_mesmos_parquets(rodar, s3):
    assert rodar() == 0
    antes = {k: v for k, v in s3.objetos.items() if k.endswith(".parquet")}
    assert rodar() == 0
    assert {k: v for k, v in s3.objetos.items() if k.endswith(".parquet")} == antes


@pytest.mark.parametrize("expressao", [
    "inteiro('1.5')", "inteiro('1e3')", "inteiro(' 1')", "inteiro('')", "inteiro(NULL)",
    "codigo('12345', 4)", "codigo('12a', 4)", "codigo(NULL, 4)",
    "municipio('0107925')", "municipio('51079251')", "municipio(NULL)",
    "uf('M1')", "uf('MTX')", "uf(NULL)"])
def test_macros_recusam_valor_estranho(bronze, expressao):
    con = duck.preparar(duckdb.connect())
    with pytest.raises(duckdb.Error):
        duck.um(con, f"SELECT {expressao}")


def test_macros_convertem(bronze):
    con = duck.preparar(duckdb.connect())
    assert duck.linhas(con, "SELECT inteiro('-1'), codigo('23', 3), municipio('5107925'), uf('mt')")         == [(-1, "023", 5107925, "MT")]


@pytest.mark.parametrize("coluna", ["co_ano", "co_mes", "co_sh4", "co_pais", "sg_uf_mun",
                                    "co_mun", "kg_liquido", "vl_fob"])
def test_auditoria_encontra_nulo(bronze, rodar, coluna):
    assert rodar() == 0
    con = duck.preparar(duckdb.connect())
    publicado = silver.parcial("exportacoes").removesuffix(".part")
    duck.linhas(con, f"""COPY (SELECT * REPLACE (CASE WHEN co_sh4 = '1201' THEN NULL
        ELSE {coluna} END AS {coluna}) FROM read_parquet('{publicado}'))
        TO '{silver.parcial("exportacoes")}' (FORMAT parquet)""")
    aud = silver.Auditoria()
    silver.auditar_fato(con, aud, "exportacoes", "EXP")
    assert any("linhas com nulo" in e for e in aud.erros)
