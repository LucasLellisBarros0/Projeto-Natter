"""Frases de leitura dos graficos: RASCUNHOS, a reescrever.

Numeros do PostgreSQL em 28/11/2026, com o filtro padrao: in natura (sem derivados),
FOB em US$ nominais, as tres culturas, 2010 a out/2026. A frase e fixa e os filtros
mudam: ela so aparece quando o filtro e exatamente este recorte. O ultimo mes da base
faz parte dele: com dados novos as frases somem ate serem revisadas.
"""

RECORTE = {"metrica": "fob", "derivados": False, "culturas": {"Soja", "Milho", "Algodão"},
           "ini": 2010, "fim": 2026, "base_ate": (2026, 10)}


def frase(grafico: str, fluxo: str | None, filtro: dict) -> str | None:
    """A frase do grafico, ou None se o filtro nao for o recorte dela."""
    return RASCUNHOS.get((grafico, fluxo)) if filtro == RECORTE else None


RASCUNHOS = {
    ("evolucao", "Exportação"):
        "A soja puxa a série: foi de US\\$ 11,0 bi (2010) a US\\$ 53,2 bi (2023), o pico. Em 2024 caiu 19% "
        "em valor com só 3% menos peso (101,9 para 98,8 milhões de t), ou seja, a queda foi "
        "principalmente de preço médio (US\\$ 523 para US\\$ 435 por t).",
    ("evolucao", "Importação"):
        "As importações oscilam: o milho foi de US\\$ 203 mi (2020) a US\\$ 734 mi (2021) e recuou a "
        "US\\$ 316 mi em 2025. O algodão teve um pico isolado em 2011 (US\\$ 390 mi) e quase sumiu: "
        "US\\$ 2,8 mi em 2025.",
    ("paises", "Exportação"):
        "A China compra 59,8% do valor exportado; o segundo, a Espanha, fica com 3,9%. "
        "O destino é muito concentrado.",
    ("paises", "Importação"):
        "O Paraguai fornece 75,2% do valor importado e a Argentina 12,7%: a importação é "
        "sobretudo regional.",
    ("municipios", "Exportação"):
        "Paranaguá lidera com 6,9% do valor exportado e São Paulo (4,3%) vem em segundo, à frente de Sorriso "
        "(4,0%). A origem é bem menos concentrada que o destino. O ranking mistura portos, capital e polos produtores porque o município é o da "
        "empresa declarante.",
    ("municipios", "Importação"):
        "Ponta Grossa (11,5%) e Toledo (11,4%), no Paraná, lideram, seguidas de Santa Helena e Céu Azul, "
        "também no Paraná.",
    ("comparacao", None):
        "A importação equivale a 1,2% da exportação (US\\$ 8,2 bi contra US\\$ 661,9 bi). O milho é 54,0% do "
        "valor importado e a soja 36,8%. O algodão só pesou em 2011, quando foi 71% do total do ano "
        "(US\\$ 390 mi); em 2021, o maior ano, o milho respondeu por 64%.",
}
