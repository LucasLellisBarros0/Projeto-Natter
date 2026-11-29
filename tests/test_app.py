"""App Streamlit sem navegador (AppTest), sobre dados controlados no banco comex_teste.

Os valores esperados vem de SQL escrito aqui, com subconsultas em vez dos joins do app:
um erro nas consultas do app nao se repete no teste.
"""
import itertools
import json
from pathlib import Path

import pytest
import streamlit as st
from sqlalchemy import create_engine, insert, text
from streamlit.testing.v1 import AppTest

import consultas
import leituras
from db_models import (dim_municipios, dim_ncm, dim_paises, fato_exportacoes, fato_importacoes,
                       metadata)

APP = str(Path(__file__).resolve().parent.parent / "app" / "streamlit_app.py")
CULTURAS = ("Soja", "Milho", "Algodão")
SORRISO, SP, EX, ND = 5107925, 3450308, 9300000, 9999999

NCM = [("1201", "Soja", "12", "c", "Soja", "in natura"),
       ("1005", "Milho", "10", "c", "Milho", "in natura"),
       ("5201", "Algodão", "52", "c", "Algodão", "in natura"),
       ("2304", "Farelo", "23", "c", "Soja", "derivado"),
       ("0901", "Café", "09", "c", None, None)]
PAISES = [("160", "China"), ("023", "Alemanha")] + [(f"5{i:02d}", f"País {i:02d}") for i in range(10)]
MUNICIPIOS = [(SORRISO, "Sorriso", "MT"), (SP, "São Paulo", "SP"), (EX, "Exterior", "EX"),
              (ND, "Município Não Declarado", "ND")]
EXP = [(2010, 1, "1201", "160", SORRISO, 2_000_000_000, 1_000_000_000),
       (2024, 1, "5201", "160", SORRISO, 0, 1_000),                       # peso zero
       (2025, 5, "1201", "160", SORRISO, 4_000_000_000, 2_000_000_000),
       (2025, 12, "1201", "160", SORRISO, 8_000_000_000, 3_000_000_000),  # depois de outubro
       (2026, 10, "1201", "160", SP, 5_000_000_000, 2_500_000_000),
       (2026, 3, "1005", "023", SP, 900_000_000, 200_000_000),
       (2026, 3, "1201", "023", EX, 0, 5_000_000),
       (2026, 4, "1201", "023", ND, 1_000_000, 1_000_000),
       (2026, 2, "2304", "160", SP, 1_000_000_000, 400_000_000),
       (2026, 2, "0901", "160", SP, 7_000_000_000, 9_000_000_000)]        # fora do escopo
# Peso e FOB em ordens opostas: o ranking muda com a metrica.
EXP += [(2011, 1, "1201", f"5{i:02d}", SORRISO, (10 - i) * 1_000, (i + 1) * 1_000) for i in range(10)]
IMP = [(2025, 6, "1005", "023", SP, 300_000_000, 60_000_000),
       (2026, 1, "1005", "023", SP, 100_000_000, 30_000_000)]


def linhas(tabela, valores):
    return [dict(zip([c.name for c in tabela.columns], v)) for v in valores]


@pytest.fixture(scope="module")
def engine(banco_de_teste):
    e = create_engine(banco_de_teste)
    assert e.url.database == "comex_teste"
    metadata.drop_all(e)
    metadata.create_all(e)
    with e.begin() as c:
        c.execute(insert(dim_ncm), linhas(dim_ncm, NCM))
        c.execute(insert(dim_paises), [{"co_pais": a, "no_pais": b} for a, b in PAISES])
        c.execute(insert(dim_municipios), linhas(dim_municipios, MUNICIPIOS))
        c.execute(insert(fato_exportacoes), linhas(fato_exportacoes, EXP))
        c.execute(insert(fato_importacoes), linhas(fato_importacoes, IMP))
    yield e
    metadata.drop_all(e)
    e.dispose()


@pytest.fixture
def app(engine, monkeypatch):
    """Abre o app no banco de teste e aplica os filtros pedidos."""
    monkeypatch.setenv("PG_URL", engine.url.render_as_string(hide_password=False))
    st.cache_data.clear()
    st.cache_resource.clear()

    def abrir(fluxo=None, culturas=None, derivados=None, periodo=None, metrica=None):
        at = AppTest.from_file(APP, default_timeout=30).run()
        assert not at.exception, at.exception[0].message
        if fluxo is not None:
            at.radio[0].set_value(fluxo)
        if metrica is not None:
            at.radio[1].set_value(metrica)
        if culturas is not None:
            at.multiselect[0].set_value(list(culturas))
        if derivados is not None:
            at.checkbox[0].set_value(derivados)
        if periodo is not None:
            at.slider[0].set_value(periodo)
        at.run()
        assert not at.exception, at.exception[0].message
        return at
    yield abrir
    st.cache_data.clear()
    st.cache_resource.clear()


def direto(engine, fluxo, culturas=CULTURAS, derivados=False, periodo=(2010, 2026), mes=12):
    """(FOB, kg) com SQL independente do app."""
    categorias = "('in natura', 'derivado')" if derivados else "('in natura')"
    lista = ", ".join(f"'{c}'" for c in culturas)
    with engine.connect() as c:
        return c.execute(text(f"""
            SELECT COALESCE(SUM(vl_fob), 0)::bigint, COALESCE(SUM(kg_liquido), 0)::bigint
            FROM {consultas.TABELA[fluxo]}
            WHERE co_sh4 IN (SELECT co_sh4 FROM dim_ncm WHERE cultura IN ({lista})
                             AND categoria IN {categorias})
              AND co_ano BETWEEN {periodo[0]} AND {periodo[1]} AND co_mes <= {mes}""")).one()


def numero(texto, unidades):
    """'US$ 1.234,5 mi' -> 1234500000.0"""
    partes = texto.replace("US$ ", "").replace("/t", "").split(" ", 1)
    valor = float(partes[0].replace(".", "").replace(",", "."))
    return valor * unidades[partes[1] if len(partes) > 1 else ""]


PRECO = "Preço médio (só produtos in natura)"
FOB = {"bi": 1e9, "mi": 1e6, "mil": 1e3, "": 1}
KG = {"mi t": 1e9, "mil t": 1e6, "t": 1e3}


def perto(mostrado, exato):
    """Igual dentro do arredondamento da tela (uma casa decimal na unidade mostrada)."""
    for escala in (1e9, 1e6, 1e3, 1):
        if abs(exato) >= escala:
            return abs(mostrado - exato) <= 0.0501 * escala
    return mostrado == exato == 0


def textos(at):
    return [m.value for m in at.markdown]


def frases(at):
    return [t for t in textos(at) if t.startswith("**Leitura:**")]


def legendas(at):
    return " ".join(c.value for c in at.caption)


def figuras(at):
    """Os graficos na ordem da tela: evolucao, paises, municipios (por fluxo) e importacao."""
    return [json.loads(g.proto.spec) for g in at.get("plotly_chart")]


def ranking(at, coluna):
    return [list(d.value[coluna]) for d in at.dataframe if coluna in d.value.columns][0]


# ------------------------------------------------------------- carrega sem erro

@pytest.mark.parametrize("fluxo, culturas, derivados, periodo, metrica", list(itertools.product(
    ("Exportação", "Importação", "Ambos"), (CULTURAS, ("Algodão",)), (False, True),
    ((2010, 2026), (2010, 2010), (2026, 2026), (2025, 2025), (2015, 2020)),
    ("US$ FOB", "Peso (kg)"))))
def test_carrega_com_qualquer_filtro(app, fluxo, culturas, derivados, periodo, metrica):
    app(fluxo, culturas, derivados, periodo, metrica)


def test_sem_cultura_avisa(app):
    at = app(culturas=())
    assert [w.value for w in at.warning] == ["Escolha ao menos uma cultura."]
    assert not at.metric


def test_sem_dados_informa(app):
    at = app(periodo=(2015, 2020))
    assert any("Sem dados" in i.value for i in at.info) and not at.metric


def test_banco_fora_do_ar_mostra_orientacao_sem_senha(app, monkeypatch):
    monkeypatch.setenv("PG_URL", "postgresql+psycopg://u:SENHA_X@127.0.0.1:1/x")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert "docker compose up -d" in at.error[0].value
    assert "SENHA_X" not in "".join(e.value for e in at.error) + legendas(at) + "".join(textos(at))


# ------------------------------------------------- indicadores x consulta direta

@pytest.mark.parametrize("fluxo, culturas, derivados, periodo", [
    ("Exportação", CULTURAS, False, (2010, 2026)), ("Exportação", CULTURAS, True, (2010, 2026)),
    ("Exportação", ("Soja",), False, (2010, 2026)), ("Exportação", ("Milho", "Algodão"), False, (2010, 2026)),
    ("Exportação", ("Soja",), True, (2026, 2026)), ("Exportação", CULTURAS, False, (2011, 2025)),
    ("Importação", CULTURAS, False, (2010, 2026)), ("Importação", ("Milho",), True, (2025, 2025))])
@pytest.mark.parametrize("metrica", ["US$ FOB", "Peso (kg)"])
def test_indicadores_batem_com_o_banco(app, engine, fluxo, culturas, derivados, periodo, metrica):
    at = app(fluxo, culturas, derivados, periodo, metrica)
    fob, kg = direto(engine, fluxo, culturas, derivados, periodo)
    m = {x.label.split(",")[0]: x.value for x in at.metric}
    assert perto(numero(m["FOB total"], FOB), fob), (m, fob)
    assert perto(numero(m["Peso total"], KG), kg), (m, kg)
    fob_in, kg_in = direto(engine, fluxo, culturas, False, periodo)   # preco: sempre in natura
    if len(culturas) == 1:
        assert abs(numero(m[PRECO], {"": 1}) - fob_in * 1000 / kg_in) <= 0.5
    else:
        assert PRECO not in m

    fim = periodo[1]
    mes = 10 if fim == 2026 else 12
    i = 0 if metrica == "US$ FOB" else 1
    atual = direto(engine, fluxo, culturas, derivados, (fim, fim), mes)[i]
    anterior = direto(engine, fluxo, culturas, derivados, (fim - 1, fim - 1), mes)[i]
    nome = "Variação do FOB" if i == 0 else "Variação do peso"
    if anterior:
        pct = float(m[nome].rstrip("%").replace(".", "").replace(",", "."))
        assert abs(pct - 100 * (float(atual) / float(anterior) - 1)) <= 0.0501
    else:
        assert m[nome] == "n/d"


def test_valores_do_filtro_padrao(app):
    """Conferidos a mao sobre os dados deste arquivo."""
    m = [x.value for x in app().metric]
    # FOB 8.706,056 mi; peso 19.901,055 mi kg. jan-out: 2.706 mi x 2.000 mi = +35,3%.
    assert m == ["US$ 8,7 bi", "19,9 mi t", "+35,3%"]


def test_ano_parcial_compara_os_mesmos_meses(app):
    at = app(culturas=("Soja",))
    # jan-out: 2.506 mi x 2.000 mi = +25,3%. Contra 2025 inteiro (5.000 mi) daria -49,9%.
    assert at.metric[3].value == "+25,3%"
    assert "jan–out 2026 × jan–out 2025" in legendas(at)


def test_ano_fechado_compara_o_ano_inteiro(app):
    at = app(fluxo="Exportação", periodo=(2010, 2025))
    assert "2025 × 2024" in legendas(at) and "jan–out 2025" not in legendas(at)


def test_preco_medio_com_peso_zero_nao_quebra(app):
    at = app(culturas=("Algodão",))
    assert at.metric[0].value == "US$ 1,0 mil" and at.metric[2].value == "n/d"


def test_primeiro_ano_nao_tem_variacao(app):
    assert app(periodo=(2010, 2010)).metric[2].value == "n/d"


def test_derivados_desligados_por_padrao(app):
    assert app().checkbox[0].value is False
    assert app(periodo=(2026, 2026)).metric[0].value == "US$ 2,7 bi"
    assert app(periodo=(2026, 2026), derivados=True).metric[0].value == "US$ 3,1 bi"


def test_ambos_mostra_os_fluxos_separados(app, engine):
    m = [x.value for x in app(fluxo="Ambos").metric]
    assert len(m) == 6 and m[0] == "US$ 8,7 bi" and m[3] == "US$ 90,0 mi"


# ------------------------------------------------------------- rankings e avisos

def test_top_10_paises_segue_a_metrica(app):
    por_fob = ranking(app(), "País")
    por_kg = ranking(app(metrica="Peso (kg)"), "País")
    assert len(por_fob) == len(por_kg) == 10
    assert por_fob[:4] == ["China", "Alemanha", "País 09", "País 08"]
    assert por_kg[:4] == ["China", "Alemanha", "País 00", "País 01"]


def test_ex_e_nd_fora_do_ranking_com_nota_e_dentro_do_total(app, engine):
    at = app()
    assert ranking(at, "Município") == ["Sorriso (MT)", "São Paulo (SP)"]
    assert "Exterior (EX): 1 registro, US\\$ 5,0 mi" in legendas(at)
    assert "Não declarado (ND): 1 registro, US\\$ 1,0 mi" in legendas(at)
    total = consultas.resumo(engine, "Exportação", culturas=CULTURAS, categorias=("in natura",),
                             ini=2010, fim=2026).fob
    assert total == direto(engine, "Exportação")[0]


def test_sem_ex_e_nd_nao_ha_nota(app):
    assert "Fora do ranking" not in legendas(app(fluxo="Importação"))


def test_avisos_fixos(app):
    t = legendas(app())
    assert "empresa declarante" in t and "não o da produção" in t
    assert "2026 é parcial: dados até out" in t
    assert "Comex Stat" in t and "SH4" in t and "jan/2010 a out/2026" in t


def test_evolucao_e_comparacao_batem_com_o_banco(app, engine):
    at = app(fluxo="Exportação")
    evolucao = next(d.value for d in at.dataframe if "Soja" in d.value.columns)
    comparacao = next(d.value for d in at.dataframe if "Total importado" in d.value.columns)
    for ano in range(2010, 2027):
        rotulo = "2026 (jan–out)" if ano == 2026 else str(ano)
        for cultura in CULTURAS:
            v = evolucao.loc[evolucao["Ano"] == rotulo, cultura].iloc[0]
            assert perto(numero(v, FOB), direto(engine, "Exportação", (cultura,), False, (ano, ano))[0])
            v = comparacao.loc[comparacao["Ano"] == rotulo, cultura].iloc[0]
            assert perto(numero(v, FOB), direto(engine, "Importação", (cultura,), False, (ano, ano))[0])
        for coluna, fluxo in (("Total importado", "Importação"), ("Exportação", "Exportação")):
            v = comparacao.loc[comparacao["Ano"] == rotulo, coluna].iloc[0]
            assert perto(numero(v, FOB), direto(engine, fluxo, periodo=(ano, ano))[0])


# ------------------------------------------------------------- preco medio

def test_varias_culturas_mostram_preco_de_cada_uma_e_o_motivo(app):
    at = app()
    precos = next(t for t in textos(at) if "**Soja**" in t)
    # Soja 8.506,056/19.001,055; milho 200/900; algodao com peso zero.
    assert "**Soja** US\\$ 448/t" in precos and "**Milho** US\\$ 222/t" in precos
    assert "**Algodão** n/d" in precos
    assert "Sem média geral" in legendas(at) and "preços muito diferentes" in legendas(at)
    assert "Preço médio por cultura (só produtos in natura)" in textos(at)
    assert PRECO not in [m.label for m in at.metric]


def test_uma_cultura_mostra_o_preco_medio(app):
    at = app(culturas=("Milho",))
    assert {m.label: m.value for m in at.metric}[PRECO] == "US$ 222/t"
    assert "Sem média geral" not in legendas(at)


def test_preco_ignora_derivados_mesmo_ligados(app):
    # Com o farelo (400 mi / 1.000 mi kg) a soja iria de 448 para 445.
    sem, com = app(culturas=("Soja",)), app(culturas=("Soja",), derivados=True)
    assert [{m.label: m.value for m in at.metric}[PRECO] for at in (sem, com)] == ["US$ 448/t"] * 2
    assert sem.metric[0].value != com.metric[0].value     # o FOB total, sim, inclui os derivados
    varias = next(t for t in textos(app(derivados=True)) if "**Soja**" in t)
    assert "**Soja** US\\$ 448/t" in varias


def test_preco_so_de_derivados_fica_sem_valor(app):
    # Soja em fev/2026 so tem farelo; no ano ha grao. Algodao 2026 nao tem nada in natura.
    at = app(culturas=("Algodão", "Soja"), derivados=True, periodo=(2026, 2026))
    assert any("**Algodão** n/d" in t for t in textos(at))


@pytest.mark.parametrize("filtro", [{}, dict(culturas=("Soja",)), dict(derivados=True),
                                    dict(fluxo="Importação")], ids=str)
def test_preco_explica_como_e_calculado(app, filtro):
    assert ("Média do período selecionado, ponderada pelo volume, em US\\$ nominais."
            in legendas(app(**filtro)))


def test_preco_e_ponderado_pelo_volume(app, engine):
    # 2010: 500 US$/t; 2025: 5.000 mi / 12.000 mi kg = 417. Media simples daria outro numero.
    at = app(culturas=("Soja",), periodo=(2010, 2025))
    assert {m.label: m.value for m in at.metric}[PRECO] == "US$ 429/t"


# ------------------------------------------------------------- graficos

def test_ano_parcial_e_ponto_solto_e_vazado(app):
    traços = figuras(app())[0]["data"]
    linhas_ = [t for t in traços if "lines" in t["mode"]]
    soltos = [t for t in traços if t["mode"] == "markers"]
    assert [t["name"] for t in linhas_] == list(CULTURAS) == [t["name"] for t in soltos]
    assert all(max(t["x"]) == 2025 for t in linhas_)            # a linha nao chega a 2026
    assert all(t["x"] == [2026] for t in soltos)
    assert not any(t["line"].get("dash") for t in linhas_)      # nada pontilhado
    assert all(t["marker"]["color"] != t["marker"]["line"]["color"] for t in soltos)


def test_rotulo_do_ano_parcial_no_eixo(app):
    eixo = figuras(app())[0]["layout"]["xaxis"]
    assert eixo["ticktext"][-1] == "2026 (jan–out)" and eixo["tickvals"][-1] == 2026
    assert figuras(app(periodo=(2010, 2025)))[0]["layout"]["xaxis"]["ticktext"][-1] == "2025"


def test_ano_fechado_nao_tem_ponto_solto(app):
    traços = figuras(app(periodo=(2010, 2025)))[0]["data"]
    assert all("lines" in t["mode"] and max(t["x"]) == 2025 for t in traços)


@pytest.mark.parametrize("filtro", [{}, dict(metrica="Peso (kg)"), dict(fluxo="Importação"),
                                    dict(periodo=(2010, 2025)), dict(periodo=(2026, 2026))], ids=str)
def test_todas_as_culturas_tem_rotulo_e_nenhum_se_sobrepoe(app, filtro):
    figura = figuras(app(**filtro))[0]
    notas = figura["layout"]["annotations"]
    culturas = {t["name"] for t in figura["data"]}
    assert {n["text"].split(":")[0] for n in notas} == culturas
    topo = figura["layout"]["yaxis"]["range"][1]
    alturas = sorted(n["y"] / topo * 330 - n["ay"] for n in notas)
    assert all(b - a >= 16.9 for a, b in zip(alturas, alturas[1:])) and alturas[0] >= 0


@pytest.mark.parametrize("metrica, i", [("US$ FOB", 0), ("Peso (kg)", 1)])
def test_participacao_no_rotulo_dos_rankings(app, engine, metrica, i):
    at = app(metrica=metrica)
    total = direto(engine, "Exportação")[i]
    with engine.connect() as c:
        coluna = ("vl_fob", "kg_liquido")[i]
        china = c.execute(text(f"""SELECT SUM({coluna}) FROM fato_exportacoes WHERE co_pais = '160'
            AND co_sh4 IN ('1201', '1005', '5201')""")).scalar()
        sorriso = c.execute(text(f"""SELECT SUM({coluna}) FROM fato_exportacoes WHERE co_mun = {SORRISO}
            AND co_sh4 IN ('1201', '1005', '5201')""")).scalar()
    for figura, nome, valor in ((figuras(at)[1], "China", china), (figuras(at)[2], "Sorriso (MT)", sorriso)):
        barra = figura["data"][0]
        rotulo = barra["text"][barra["y"].index(nome)]
        mostrado, pct = rotulo.split(" · ")
        assert perto(numero(mostrado, (FOB, KG)[i]), float(valor))
        assert abs(float(pct.rstrip("%").replace(",", ".")) - float(100 * valor / total)) <= 0.0501


def test_participacao_de_municipios_usa_o_total_com_ex_e_nd(app):
    textos_ = figuras(app())[2]["data"][0]["text"]
    soma = sum(float(t.split(" · ")[1].rstrip("%").replace(",", ".")) for t in textos_)
    assert soma == pytest.approx(100 * (8706.056 - 6) / 8706.056, abs=0.11)


def test_importacao_equivale_a_x_por_cento(app, engine):
    imp, exp = direto(engine, "Importação")[0], direto(engine, "Exportação")[0]
    assert round(100 * imp / exp, 1) == 1.0
    assert "#### A importação equivale a 1,0% da exportação no período selecionado" in textos(app())
    # Pelo peso: 400 mi / 19.901 mi kg = 2,0%.
    assert any("equivale a 2,0%" in t for t in textos(app(metrica="Peso (kg)")))


def test_frase_da_importacao_segue_o_periodo_e_a_cultura(app):
    assert any("equivale a 15,0%" in t for t in textos(app(culturas=("Milho",), periodo=(2026, 2026))))


def test_sem_exportacao_nao_divide_por_zero(app):
    # Milho em 2025: so ha importacao.
    assert "#### Não há exportação neste filtro para comparar" in textos(
        app(culturas=("Milho",), periodo=(2025, 2025)))


def test_importacao_empilhada_soma_o_total_do_ano(app, engine):
    figura = figuras(app())[-1]
    barras = [t for t in figura["data"] if t["type"] == "bar"]
    assert figura["layout"]["barmode"] == "stack" and [b["name"] for b in barras] == list(CULTURAS)
    assert barras[0]["x"][-1] == "2026 (jan–out)" and barras[0]["x"][0] == "2010"
    total = next(t for t in figura["data"] if t["name"] == "Total")
    for k, ano in enumerate(range(2010, 2027)):
        soma = sum(b["y"][k] for b in barras)
        assert soma * 1e6 == pytest.approx(float(direto(engine, "Importação", periodo=(ano, ano))[0]))
        assert total["y"][k] == pytest.approx(soma)


def test_importacao_marca_so_o_ano_parcial(app):
    barra = next(t for t in figuras(app())[-1]["data"] if t["type"] == "bar")
    assert barra["marker"]["opacity"] == [1] * 16 + [0.45]
    assert "2026 é parcial (barra esmaecida)" in legendas(app())
    fechado = next(t for t in figuras(app(periodo=(2010, 2025)))[-1]["data"] if t["type"] == "bar")
    assert set(fechado["marker"]["opacity"]) == {1}


def test_nao_ha_mais_grafico_das_duas_na_mesma_escala(app):
    assert len(figuras(app())) == 4
    assert "As duas na mesma escala" not in [s.value for s in app().subheader]


# ------------------------------------------------------------- frases

def test_frases_no_recorte_padrao(app):
    esperadas = [leituras.FRASES[g, f] for g, f in (
        ("evolucao", "Exportação"), ("paises", "Exportação"), ("municipios", "Exportação"),
        ("comparacao", None))]
    achadas = frases(app())
    assert len(achadas) == 4
    assert all(any(e in a for a in achadas) for e in esperadas)


def test_frases_da_importacao_sao_as_dela(app):
    achadas = " ".join(frases(app(fluxo="Importação")))
    assert leituras.FRASES["paises", "Importação"] in achadas
    assert leituras.FRASES["paises", "Exportação"] not in achadas


def test_ambos_mostra_as_sete_frases(app):
    achadas = frases(app(fluxo="Ambos"))
    assert sorted(achadas) == sorted(f"**Leitura:** {t}" for t in leituras.FRASES.values())


def test_frases_finais_e_com_cifrao_escapado():
    # "$" sem barra vira formula no Markdown; "RASCUNHO" nao pode chegar a tela.
    assert len(leituras.FRASES) == 7
    for t in leituras.FRASES.values():
        assert t.count("$") == t.count("US\\$") and "RASCUNHO" not in t.upper()


@pytest.mark.parametrize("filtro", [
    dict(metrica="Peso (kg)"), dict(derivados=True), dict(culturas=("Soja", "Milho")),
    dict(culturas=("Soja",)), dict(periodo=(2011, 2026)), dict(periodo=(2010, 2025)),
    dict(fluxo="Ambos", metrica="Peso (kg)"), dict(fluxo="Importação", derivados=True)], ids=str)
def test_fora_do_recorte_nenhuma_frase(app, filtro):
    assert frases(app(**filtro)) == []


def test_ordem_das_culturas_nao_esconde_as_frases(app):
    assert len(frases(app(culturas=("Algodão", "Soja", "Milho")))) == 4


def test_mes_novo_na_base_esconde_as_frases(app, engine):
    with engine.begin() as c:
        c.execute(insert(fato_importacoes), linhas(fato_importacoes, [
            (2026, 11, "1005", "023", SP, 1, 1)]))
    try:
        assert frases(app()) == []
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM fato_importacoes WHERE co_ano = 2026 AND co_mes = 11"))


# ------------------------------------------------------------- seguranca

def test_filtro_e_parametro_e_nao_texto_no_sql(engine):
    malicioso = "Soja') OR 1=1; DROP TABLE fato_exportacoes; --"
    r = consultas.resumo(engine, "Exportação", culturas=(malicioso,), categorias=("in natura",),
                         ini=2010, fim=2026)
    assert (r.fob, r.kg) == (0, 0)
    assert direto(engine, "Exportação")[0] > 0


def test_fluxo_e_metrica_so_aceitam_valores_conhecidos(engine):
    f = dict(culturas=CULTURAS, categorias=("in natura",), ini=2010, fim=2026)
    with pytest.raises(KeyError):
        consultas.resumo(engine, "fato_exportacoes; DROP TABLE x", **f)
    with pytest.raises(KeyError):
        consultas.top_paises(engine, "Exportação", "vl_fob; DROP TABLE x", **f)
