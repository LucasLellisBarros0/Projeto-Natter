"""Frases de leitura dos graficos.

Numeros do PostgreSQL em 29/11/2026, com o filtro padrao: in natura (sem derivados),
FOB em US$ nominais, as tres culturas, 2010 a out/2026. A frase e fixa e os filtros
mudam: ela so aparece quando o filtro e exatamente este recorte. O ultimo mes da base
faz parte dele: com dados novos as frases somem ate serem revisadas.
"""

RECORTE = {"metrica": "fob", "derivados": False, "culturas": {"Soja", "Milho", "Algodão"},
           "ini": 2010, "fim": 2026, "base_ate": (2026, 10)}


def frase(grafico: str, fluxo: str | None, filtro: dict) -> str | None:
    """A frase do grafico, ou None se o filtro nao for o recorte dela."""
    return FRASES.get((grafico, fluxo)) if filtro == RECORTE else None


# "\\$": sem a barra, o Markdown do Streamlit leria o trecho entre dois $ como formula.
FRASES = {
    ("evolucao", "Exportação"):
        "A soja responde por 77,9% do valor exportado: foi de US\\$ 11,0 bi em 2010 ao pico de "
        "US\\$ 53,2 bi em 2023. Em 2024 o valor caiu 19% com só 3% menos peso, ou seja, a queda foi "
        "principalmente de preço (de US\\$ 523 para US\\$ 435 por t). Em 2026, só até outubro, a soja "
        "soma US\\$ 46,0 bi e já passa os US\\$ 43,5 bi de 2025 inteiro.",
    ("evolucao", "Importação"):
        "A importação oscila de um ano para o outro. O milho saltou de US\\$ 203 mi em 2020 para "
        "US\\$ 734 mi em 2021, o maior valor da série, e recuou a US\\$ 316 mi em 2025. Desde 2024 a soja "
        "está à frente do milho. O algodão teve um pico isolado em 2011 (US\\$ 390 mi) e somou só "
        "US\\$ 2,8 mi em 2025.",
    ("paises", "Exportação"):
        "A China compra 59,8% do valor exportado, cerca de 15 vezes a Espanha, segunda colocada (3,9%). "
        "A concentração vem da soja: 73,5% do valor exportado dela vai para a China. No milho o destino "
        "é mais distribuído, e o maior comprador é o Irã, com 14,9%.",
    ("paises", "Importação"):
        "A importação é sobretudo regional: o Paraguai fornece 75,2% do valor e a Argentina, 12,7%. "
        "Do Paraguai vêm 92,5% da soja e 75,6% do milho importados. A exceção é o algodão: 76,0% vêm "
        "dos Estados Unidos.",
    ("municipios", "Exportação"):
        "Paranaguá (PR) lidera com 6,9% do valor, seguida de São Paulo (4,3%) e Sorriso (MT, 4,0%). "
        "A origem é bem menos concentrada que o destino: os dez primeiros municípios somam 36,1%, menos "
        "que a China sozinha. A lista mistura portos, uma capital e polos produtores porque o município "
        "é o da empresa declarante.",
    ("municipios", "Importação"):
        "Quatro municípios do Paraná lideram: Ponta Grossa (11,5%), Toledo (11,4%), Santa Helena (6,3%) "
        "e Céu Azul (6,2%), que somam 35,5% do valor. Os dez primeiros chegam a 54,4%, mais que na "
        "exportação (36,1%). É coerente com o peso do Paraguai, vizinho do estado, mas o município é o "
        "da empresa declarante, não necessariamente o destino da carga.",
    ("comparacao", None):
        "O milho é 54,0% do valor importado no período, a soja 36,8% e o algodão 9,2%. O maior ano foi "
        "2021 (US\\$ 1,1 bi), com 64% de milho. Só em 2011 o algodão foi a maior parte da importação: "
        "71% do total do ano.",
}
