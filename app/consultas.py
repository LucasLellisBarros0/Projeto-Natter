"""Consultas do app: SQL ja agregado no PostgreSQL, sempre com parametros.

Nome de tabela e de coluna so vem dos dicionarios abaixo, nunca do usuario.
"""
import pandas as pd
from sqlalchemy import bindparam, text

TABELA = {"Exportação": "fato_exportacoes", "Importação": "fato_importacoes"}
COLUNA = {"fob": "vl_fob", "kg": "kg_liquido"}

# As dimensoes tem uma linha por chave: estes joins nao multiplicam valores.
BASE = """FROM {tabela} f
JOIN dim_ncm n ON n.co_sh4 = f.co_sh4
{extra}
WHERE n.cultura IN :culturas AND n.categoria IN :categorias
  AND f.co_ano BETWEEN :ini AND :fim"""

MEDIDAS = """CAST(COALESCE(SUM(f.vl_fob), 0) AS BIGINT) AS fob,
       CAST(COALESCE(SUM(f.kg_liquido), 0) AS BIGINT) AS kg"""


def _executar(engine, sql: str, **parametros) -> pd.DataFrame:
    listas = [bindparam(k, expanding=True) for k, v in parametros.items() if isinstance(v, (list, tuple))]
    comando = text(sql).bindparams(*listas)
    parametros = {k: list(v) if isinstance(v, tuple) else v for k, v in parametros.items()}
    with engine.connect() as conn:
        r = conn.execute(comando, parametros)
        return pd.DataFrame(r.fetchall(), columns=list(r.keys()))


def _base(fluxo: str, extra: str = "") -> str:
    return BASE.format(tabela=TABELA[fluxo], extra=extra)


def ultimo_periodo(engine) -> tuple[int, int, int]:
    """(primeiro ano, ultimo ano, ultimo mes do ultimo ano), considerando os dois fluxos."""
    df = _executar(engine, """
        WITH m AS (SELECT co_ano, co_mes FROM fato_exportacoes
                   UNION SELECT co_ano, co_mes FROM fato_importacoes)
        SELECT (SELECT MIN(co_ano) FROM m) AS ini, (SELECT MAX(co_ano) FROM m) AS fim,
               (SELECT MAX(co_mes) FROM m WHERE co_ano = (SELECT MAX(co_ano) FROM m)) AS mes""")
    return int(df.ini[0]), int(df.fim[0]), int(df.mes[0])


def resumo(engine, fluxo, **filtros) -> pd.Series:
    return _executar(engine, f"SELECT {MEDIDAS} {_base(fluxo)}", **filtros).iloc[0]


def preco_por_cultura(engine, fluxo, **filtros) -> pd.DataFrame:
    """Preco medio (US$/t) ponderado pelo volume, SEMPRE so in natura, qualquer que seja o filtro.

    FOB total / peso total. NULLIF: ha linhas com peso zero.
    """
    filtros = {**filtros, "categorias": ("in natura",)}
    return _executar(engine, f"""
        SELECT n.cultura,
               CAST(SUM(f.vl_fob) * 1000.0 / NULLIF(SUM(f.kg_liquido), 0) AS DOUBLE PRECISION) AS preco
        {_base(fluxo)} GROUP BY n.cultura""", **filtros)


def total_ate_mes(engine, fluxo, ano: int, mes: int, culturas, categorias) -> pd.Series:
    """Total de janeiro ate o mes: compara anos pelos mesmos meses."""
    return _executar(engine, f"SELECT {MEDIDAS} {_base(fluxo)} AND f.co_mes <= :mes",
                     culturas=culturas, categorias=categorias, ini=ano, fim=ano, mes=mes).iloc[0]


def evolucao(engine, fluxo, **filtros) -> pd.DataFrame:
    return _executar(engine, f"""
        SELECT f.co_ano AS ano, n.cultura, {MEDIDAS}
        {_base(fluxo)} GROUP BY f.co_ano, n.cultura ORDER BY 1, 2""", **filtros)


def por_ano(engine, fluxo, **filtros) -> pd.DataFrame:
    return _executar(engine, f"""
        SELECT f.co_ano AS ano, {MEDIDAS}
        {_base(fluxo)} GROUP BY f.co_ano ORDER BY 1""", **filtros)


def top_paises(engine, fluxo, metrica: str, **filtros) -> pd.DataFrame:
    return _executar(engine, f"""
        SELECT p.no_pais AS nome, {MEDIDAS}
        {_base(fluxo, "JOIN dim_paises p ON p.co_pais = f.co_pais")}
        GROUP BY p.co_pais, p.no_pais ORDER BY SUM(f.{COLUNA[metrica]}) DESC, 1 LIMIT 10""", **filtros)


JOIN_MUN = "JOIN dim_municipios m ON m.co_mun = f.co_mun"


def top_municipios(engine, fluxo, metrica: str, **filtros) -> pd.DataFrame:
    """Sem EX (exterior) e ND (nao declarado), que nao sao municipios: ver fora_do_ranking."""
    return _executar(engine, f"""
        SELECT m.no_mun || ' (' || m.sg_uf || ')' AS nome, {MEDIDAS}
        {_base(fluxo, JOIN_MUN)} AND m.sg_uf NOT IN ('EX', 'ND')
        GROUP BY m.co_mun, m.no_mun, m.sg_uf
        ORDER BY SUM(f.{COLUNA[metrica]}) DESC, 1 LIMIT 10""", **filtros)


def fora_do_ranking(engine, fluxo, **filtros) -> pd.DataFrame:
    return _executar(engine, f"""
        SELECT m.sg_uf AS uf, COUNT(*) AS linhas, {MEDIDAS}
        {_base(fluxo, JOIN_MUN)} AND m.sg_uf IN ('EX', 'ND')
        GROUP BY m.sg_uf ORDER BY 1""", **filtros)
