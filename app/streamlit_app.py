"""App de consulta: le somente o PostgreSQL."""
import os
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

import consultas
from leituras import frase

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
st.set_page_config(page_title="Comex: soja, milho e algodão", layout="wide")

CULTURAS = ("Soja", "Milho", "Algodão")
MESES = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")

# Cor por entidade, fixa: filtrar nao repinta. Validadas para daltonismo nos dois temas.
escuro = getattr(st.context.theme, "type", None) == "dark"
COR = ({"Soja": "#338ced", "Milho": "#e76624", "Algodão": "#00a888",
        "Exportação": "#9887ef", "Importação": "#e24d8b"} if escuro else
       {"Soja": "#257de0", "Milho": "#f47230", "Algodão": "#00b894",
        "Exportação": "#6a4ce2", "Importação": "#ee7fac"})
FUNDO, GRADE = ("#191919", "#383838") if escuro else ("#ffffff", "#e6e6e6")


# ------------------------------------------------------------- dados

@st.cache_resource
def motor():
    return create_engine(os.environ["PG_URL"], pool_pre_ping=True, hide_parameters=True,
                         connect_args={"connect_timeout": 10})


@st.cache_data(ttl=600)
def consultar(nome: str, *args, **filtros):
    """Uma funcao de consultas.py, em cache por 10 minutos para cada combinacao de filtros."""
    return getattr(consultas, nome)(motor(), *args, **filtros)


# ------------------------------------------------------------- formatos

def br(x: float, casas: int = 1) -> str:
    return f"{x:,.{casas}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def compacto(valor: float, metrica: str) -> str:
    """Valor legivel: US$ bi/mi/mil, ou milhoes/mil toneladas."""
    if metrica == "fob":
        for escala, nome in ((1e9, "bi"), (1e6, "mi"), (1e3, "mil")):
            if abs(valor) >= escala:
                return f"US$ {br(valor / escala)} {nome}"
        return f"US$ {br(valor, 0)}"
    for escala, nome in ((1e9, "mi t"), (1e6, "mil t")):
        if abs(valor) >= escala:
            return f"{br(valor / escala)} {nome}"
    return f"{br(valor / 1e3)} t"


def eixo(maximo: float, metrica: str) -> tuple[float, str]:
    """Escala e unidade do eixo, conforme o maior valor."""
    opcoes = ([(1e9, "US$ bilhões"), (1e6, "US$ milhões"), (1e3, "US$ mil")] if metrica == "fob"
              else [(1e9, "milhões de t"), (1e6, "mil t"), (1e3, "t")])
    return next((o for o in opcoes if maximo >= o[0]), opcoes[-1])


def porcento(parte: float, total: float) -> str:
    """Participacao com uma casa; duas se for menor que 1%."""
    pct = 100 * float(parte) / float(total)
    return f"{br(pct, 1 if pct >= 1 or pct == 0 else 2)}%"


def preco(valor) -> str:
    return f"US$ {br(valor, 0)}/t" if pd.notna(valor) else "n/d"


def rotulo_ano(ano: int) -> str:
    return f"{ano} (jan–{MES_FIM})" if PARCIAL and ano == ULTIMO_ANO else str(ano)


# ------------------------------------------------------------- graficos

ALTURA = 400
AREA = ALTURA - 36 - 34   # altura util do grafico, sem margem superior e eixo


def layout(fig, altura: int, titulo_y: str = "", legenda: bool = True):
    fig.update_layout(height=altura, margin=dict(l=8, r=8, t=36, b=8), separators=",.",
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      showlegend=legenda, hovermode="x unified",
                      legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0))
    fig.update_yaxes(title=titulo_y, gridcolor=GRADE, gridwidth=1, zeroline=False, rangemode="tozero")
    fig.update_xaxes(showgrid=False)
    return fig


def mostrar(fig, chave: str, tabela: pd.DataFrame):
    st.plotly_chart(fig, width="stretch", key=chave, config={"displayModeBar": False})
    with st.expander("Ver tabela"):
        st.dataframe(tabela, width="stretch", hide_index=True)


def rascunho(grafico: str, fluxo=None):
    """So aparece quando o filtro e o recorte para o qual a frase foi escrita."""
    if texto := frase(grafico, fluxo, RECORTE_ATUAL):
        st.markdown(f":orange-badge[RASCUNHO] {texto}")


def grafico_evolucao(df: pd.DataFrame, metrica: str, ini: int, fim: int):
    anos = list(range(ini, fim + 1))
    tabela = df.pivot(index="ano", columns="cultura", values=metrica).reindex(anos).fillna(0)
    maximo = float(tabela.to_numpy().max())
    escala, unidade = eixo(maximo, metrica)
    parcial = PARCIAL and fim == ULTIMO_ANO
    completos = anos[:-1] if parcial else anos
    fig, rotulos = go.Figure(), []
    for cultura in [c for c in CULTURAS if c in tabela]:
        y = (tabela[cultura] / escala).tolist()
        texto = [compacto(v, metrica) for v in tabela[cultura]]
        n = len(completos)
        if completos:
            fig.add_scatter(x=completos, y=y[:n], mode="lines+markers", name=cultura, legendgroup=cultura,
                            customdata=texto[:n], hovertemplate="%{customdata}", marker=dict(size=8),
                            cliponaxis=False,
                            line=dict(color=COR[cultura], width=2))
        if parcial:
            # Ponto solto e vazado: nao se liga ao ano anterior, que tem 12 meses.
            fig.add_scatter(x=anos[-1:], y=y[-1:], mode="markers", name=cultura, legendgroup=cultura,
                            showlegend=not completos, customdata=texto[-1:],
                            hovertemplate="%{customdata}", cliponaxis=False,
                            marker=dict(size=10, color=FUNDO, line=dict(color=COR[cultura], width=2)))
        rotulos.append((y[-1], cultura, texto[-1]))
    layout(fig, ALTURA, unidade)
    topo = maximo / escala * 1.08 or 1
    fig.update_yaxes(range=[0, topo])
    # Todas as culturas tem rotulo no fim: quando ficariam sobrepostos, o de cima sobe e um
    # fio liga o rotulo ao ponto. De baixo para cima, para nunca invadir o eixo.
    por_unidade, anterior = AREA / topo, None
    for valor, cultura, texto in sorted(rotulos):
        alvo = valor * por_unidade
        posicao = alvo if anterior is None else max(alvo, anterior + 17)
        fig.add_annotation(x=anos[-1], y=valor, text=f"{cultura}: {texto}", xanchor="left",
                           showarrow=True, arrowhead=0, arrowwidth=1, arrowcolor=GRADE, standoff=7,
                           ax=26, ay=-(posicao - alvo))
        anterior = posicao
    fig.update_layout(margin_r=170)
    passo = 1 if len(anos) <= 10 else 2
    marcas = [a for a in anos if (fim - a) % passo == 0]
    fig.update_xaxes(tickmode="array", tickvals=marcas, ticktext=[rotulo_ano(a) for a in marcas],
                     range=[ini - 0.5, fim + 0.5])
    saida = tabela.map(lambda v: compacto(v, metrica)).reset_index(names="Ano")
    saida["Ano"] = [rotulo_ano(a) for a in saida["Ano"]]
    return fig, saida


def grafico_ranking(df: pd.DataFrame, metrica: str, fluxo: str, rotulo: str, total: float):
    maior = float(df[metrica].max())
    escala, _ = eixo(maior, metrica)
    partes = [porcento(v, total) if total else "n/d" for v in df[metrica]]
    textos = [f"{compacto(v, metrica)} · {p}" for v, p in zip(df[metrica], partes)]
    fig = go.Figure(go.Bar(
        x=(df[metrica] / escala).tolist(), y=df["nome"].tolist(), orientation="h", text=textos,
        textposition="outside", cliponaxis=False, width=0.6,
        marker=dict(color=COR[fluxo], cornerradius=4), hovertemplate="%{y}: %{text}<extra></extra>"))
    layout(fig, ALTURA, legenda=False)
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=8, t=8, b=8))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    # Folga a direita para o rotulo da maior barra caber dentro do grafico.
    fig.update_xaxes(visible=False, range=[0, (maior / escala * 1.75) or 1])
    tabela = pd.DataFrame({rotulo: df["nome"], "FOB": [compacto(v, "fob") for v in df["fob"]],
                           "Peso": [compacto(v, "kg") for v in df["kg"]], "Participação": partes})
    return fig, tabela


def grafico_importacao(tabela: pd.DataFrame, metrica: str):
    """Barras empilhadas por cultura: as partes somam o total do ano."""
    total = tabela.sum(axis=1)
    escala, unidade = eixo(float(total.max()), metrica)
    anos = list(tabela.index)
    x = [rotulo_ano(a) for a in anos]
    # Ano parcial: mesma cor, esmaecida, e o rotulo no eixo.
    opacidade = [0.45 if PARCIAL and a == ULTIMO_ANO else 1 for a in anos]
    fig = go.Figure()
    for cultura in tabela.columns:
        fig.add_bar(x=x, y=(tabela[cultura] / escala).tolist(), name=cultura,
                    customdata=[compacto(v, metrica) for v in tabela[cultura]],
                    hovertemplate="%{customdata}",
                    marker=dict(color=COR[cultura], opacity=opacidade, cornerradius=4,
                                line=dict(color=FUNDO, width=1)))
    # Sem marca visivel: so acrescenta o total do ano ao balao.
    fig.add_scatter(x=x, y=(total / escala).tolist(), name="Total", mode="markers", showlegend=False,
                    marker=dict(size=1, opacity=0), customdata=[compacto(v, metrica) for v in total],
                    hovertemplate="%{customdata}")
    layout(fig, ALTURA, unidade)
    fig.update_layout(barmode="stack", bargap=0.45, legend_traceorder="normal")
    fig.update_xaxes(type="category", tickangle=-45 if len(anos) > 10 else 0)
    return fig


# ------------------------------------------------------------- tela

st.title("Comércio exterior de soja, milho e algodão")

try:
    PRIMEIRO_ANO, ULTIMO_ANO, ULTIMO_MES = consultar("ultimo_periodo")
except (SQLAlchemyError, KeyError, ValueError, TypeError) as e:
    st.error(f"Não foi possível ler o PostgreSQL ({type(e).__name__}). Confira se o container está no ar "
             "(`docker compose up -d`), se a `PG_URL` está no `.env` e se o script 05 já rodou.")
    st.stop()
PARCIAL = ULTIMO_MES < 12
MES_FIM = MESES[ULTIMO_MES - 1]

with st.sidebar:
    st.header("Filtros")
    escolha = st.radio("Fluxo", ("Exportação", "Importação", "Ambos"))
    culturas = tuple(st.multiselect("Cultura", CULTURAS, default=CULTURAS))
    derivados = st.checkbox("Incluir derivados", value=False,
                            help="Farelo e óleo de soja; desperdícios e algodão cardado ou penteado.")
    ini, fim = st.slider("Período", PRIMEIRO_ANO, ULTIMO_ANO, (PRIMEIRO_ANO, ULTIMO_ANO))
    metrica = {"US$ FOB": "fob", "Peso (kg)": "kg"}[st.radio("Métrica", ("US$ FOB", "Peso (kg)"))]
    if PARCIAL:
        st.caption(f"{ULTIMO_ANO} é parcial: dados até {MES_FIM}.")

if not culturas:
    st.warning("Escolha ao menos uma cultura.")
    st.stop()

categorias = ("in natura", "derivado") if derivados else ("in natura",)
filtros = dict(culturas=culturas, categorias=categorias, ini=ini, fim=fim)
fluxos = ("Exportação", "Importação") if escolha == "Ambos" else (escolha,)
RECORTE_ATUAL = {"metrica": metrica, "derivados": derivados, "culturas": set(culturas),
                 "ini": ini, "fim": fim, "base_ate": (ULTIMO_ANO, ULTIMO_MES)}
nome_metrica = "FOB" if metrica == "fob" else "peso"
termina_parcial = PARCIAL and fim == ULTIMO_ANO
periodo = f"{ini} a {f'{MES_FIM}/' if termina_parcial else ''}{fim}"

for fluxo in fluxos:
    st.header(fluxo)
    r = consultar("resumo", fluxo, **filtros)
    if r.fob == 0 and r.kg == 0:
        st.info("Sem dados para este filtro.")
        continue

    # Ano parcial e comparado com os mesmos meses do ano anterior.
    mes = ULTIMO_MES if termina_parcial else 12
    recorte = f"jan–{MES_FIM} " if termina_parcial else ""
    variacao = "n/d"
    if fim > PRIMEIRO_ANO:
        atual = consultar("total_ate_mes", fluxo, fim, mes, culturas, categorias)[metrica]
        anterior = consultar("total_ate_mes", fluxo, fim - 1, mes, culturas, categorias)[metrica]
        if anterior:
            pct = 100 * (atual / anterior - 1)
            variacao = f"{'+' if pct > 0 else ''}{br(pct)}%"
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(f"FOB total, {periodo}", compacto(r.fob, "fob"))
    c2.metric(f"Peso total, {periodo}", compacto(r.kg, "kg"))
    # Efeito composicao: uma media que misturasse culturas, ou grao com farelo e oleo, mudaria so
    # por mudar a cesta. Por isso e por cultura e sempre in natura, mesmo com derivados ligados.
    with c3:
        por_cultura = consultar("preco_por_cultura", fluxo, **filtros).set_index("cultura")["preco"]
        if len(culturas) == 1:
            st.metric("Preço médio (só produtos in natura)", preco(por_cultura.get(culturas[0])))
        else:
            st.markdown("Preço médio por cultura (só produtos in natura)")
            st.markdown("  \n".join(f"**{c}** {preco(por_cultura.get(c))}".replace("$", "\\$") for c in culturas))
            st.caption("Sem média geral: ela misturaria produtos de preços muito diferentes.")
        st.caption("Média do período selecionado, ponderada pelo volume, em US\\$ nominais.")
    c4.metric(f"Variação do {nome_metrica}", variacao)
    c4.caption(f"{recorte}{fim} × {recorte}{fim - 1}")

    st.subheader(f"Evolução anual do {nome_metrica} por cultura")
    fig, tabela = grafico_evolucao(consultar("evolucao", fluxo, **filtros), metrica, ini, fim)
    mostrar(fig, f"evolucao-{fluxo}", tabela)
    rascunho("evolucao", fluxo)

    esquerda, direita = st.columns(2)
    with esquerda:
        st.subheader("Top 10 países " + ("de destino" if fluxo == "Exportação" else "de origem"))
        fig, tabela = grafico_ranking(consultar("top_paises", fluxo, metrica, **filtros), metrica, fluxo, "País",
                                      r[metrica])
        mostrar(fig, f"paises-{fluxo}", tabela)
        st.caption(f"% do total da {fluxo.lower()} no filtro.")
        rascunho("paises", fluxo)
    with direita:
        st.subheader("Top 10 municípios")
        mun = consultar("top_municipios", fluxo, metrica, **filtros)
        if mun.empty:
            st.info("Sem municípios identificados neste filtro.")
        else:
            fig, tabela = grafico_ranking(mun, metrica, fluxo, "Município", r[metrica])
            mostrar(fig, f"municipios-{fluxo}", tabela)
        st.caption(f"% do total da {fluxo.lower()} no filtro. Município da **empresa declarante** "
                   "(domicílio fiscal), não o da produção.")
        fora = consultar("fora_do_ranking", fluxo, **filtros)
        if not fora.empty:
            nomes = {"EX": "Exterior (EX)", "ND": "Não declarado (ND)"}
            partes = [f"{nomes[x.uf]}: {x.linhas} registro{'s' if x.linhas != 1 else ''}, "
                      f"{compacto(x.fob, 'fob')}".replace("$", "\\$") for x in fora.itertuples()]
            st.caption("Fora do ranking, por não serem municípios, mas incluídos nos totais: "
                       + "; ".join(partes) + ".")
        rascunho("municipios", fluxo)

st.header("Exportação × importação")
anos = list(range(ini, fim + 1))
exportacao = consultar("por_ano", "Exportação", **filtros).set_index("ano")[metrica].reindex(anos).fillna(0)
imp = consultar("evolucao", "Importação", **filtros).pivot(index="ano", columns="cultura", values=metrica)
imp = imp.reindex(index=anos, columns=[c for c in CULTURAS if c in culturas]).fillna(0)
total_imp, total_exp = imp.to_numpy().sum(), exportacao.sum()

if not total_imp and not total_exp:
    st.info("Sem dados para este filtro.")
else:
    if total_exp:
        st.markdown(f"#### A importação equivale a {porcento(total_imp, total_exp)} da exportação no período selecionado")
        st.caption(f"{nome_metrica.capitalize() if metrica == 'kg' else nome_metrica}, {periodo}: "
                   f"importação de {compacto(total_imp, metrica)} e exportação de "
                   f"{compacto(total_exp, metrica)}.".replace("$", "\\$"))
    else:
        st.markdown("#### Não há exportação neste filtro para comparar")
    if total_imp:
        st.subheader(f"Importação por ano e cultura ({nome_metrica})")
        st.plotly_chart(grafico_importacao(imp, metrica), width="stretch", key="importacao",
                        config={"displayModeBar": False})
        if termina_parcial:
            st.caption(f"{ULTIMO_ANO} é parcial (barra esmaecida): dados de janeiro a {MES_FIM}.")
    with st.expander("Ver tabela"):
        tabela = imp.assign(**{"Total importado": imp.sum(axis=1), "Exportação": exportacao})
        tabela = tabela.map(lambda v: compacto(v, metrica)).reset_index(names="Ano")
        tabela["Ano"] = [rotulo_ano(a) for a in tabela["Ano"]]
        st.dataframe(tabela, width="stretch", hide_index=True)
    rascunho("comparacao")

st.divider()
st.caption(f"Fonte: Comex Stat, MDIC/SECEX, base por município. Produtos no nível SH4 (posição de 4 dígitos). "
           f"Dados de jan/{PRIMEIRO_ANO} a {MES_FIM}/{ULTIMO_ANO}. FOB em dólares nominais, "
           "sem correção pela inflação.")
