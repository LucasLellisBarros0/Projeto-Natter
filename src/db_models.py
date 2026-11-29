"""Modelo estrela no PostgreSQL (SQLAlchemy Core): tipos, chaves e restricoes."""
from sqlalchemy import (BigInteger, CheckConstraint, Column, ForeignKey, Index, Integer,
                        MetaData, SmallInteger, String, Table, Text)

metadata = MetaData()

# Codigo com zero a esquerda e texto; VARCHAR(n) limita o maximo e o CHECK exige o formato.
dim_ncm = Table(
    "dim_ncm", metadata,
    Column("co_sh4", String(4), primary_key=True),
    Column("no_sh4", Text, nullable=False),
    Column("co_sh2", String(2), nullable=False),
    Column("no_sh2", Text, nullable=False),
    Column("cultura", String(20)),
    Column("categoria", String(20)),
    CheckConstraint("co_sh4 ~ '^[0-9]{4}$'", name="ck_dim_ncm_sh4"),
    CheckConstraint("co_sh2 = left(co_sh4, 2)", name="ck_dim_ncm_sh2"),
    CheckConstraint("cultura IN ('Soja', 'Milho', 'Algodão')", name="ck_dim_ncm_cultura"),
    CheckConstraint("categoria IN ('in natura', 'derivado')", name="ck_dim_ncm_categoria"),
    CheckConstraint("(cultura IS NULL) = (categoria IS NULL)", name="ck_dim_ncm_escopo"),
)

dim_paises = Table(
    "dim_paises", metadata,
    Column("co_pais", String(3), primary_key=True),
    Column("no_pais", Text, nullable=False),
    Column("no_pais_ing", Text),
    Column("sigla_iso3", String(3)),   # nao e unica na fonte
    CheckConstraint("co_pais ~ '^[0-9]{3}$'", name="ck_dim_paises_codigo"),
)

dim_municipios = Table(
    "dim_municipios", metadata,
    # autoincrement=False: o codigo vem da fonte (SECEX); nunca e gerado pelo banco.
    Column("co_mun", Integer, primary_key=True, autoincrement=False),
    Column("no_mun", Text, nullable=False),
    Column("sg_uf", String(2), nullable=False),
    CheckConstraint("sg_uf ~ '^[A-Z]{2}$'", name="ck_dim_municipios_uf"),
)


def _fato(nome: str) -> Table:
    t = Table(
        nome, metadata,
        Column("co_ano", SmallInteger, primary_key=True, autoincrement=False),
        Column("co_mes", SmallInteger, primary_key=True, autoincrement=False),
        Column("co_sh4", String(4), ForeignKey("dim_ncm.co_sh4"), primary_key=True),
        Column("co_pais", String(3), ForeignKey("dim_paises.co_pais"), primary_key=True),
        Column("co_mun", Integer, ForeignKey("dim_municipios.co_mun"), primary_key=True,
               autoincrement=False),
        Column("kg_liquido", BigInteger, nullable=False),
        Column("vl_fob", BigInteger, nullable=False),
        CheckConstraint("co_ano >= 2010", name=f"ck_{nome}_ano"),
        CheckConstraint("co_mes BETWEEN 1 AND 12", name=f"ck_{nome}_mes"),
        CheckConstraint("kg_liquido >= 0 AND vl_fob >= 0", name=f"ck_{nome}_medidas"),
    )
    # A PK comeca por ano: estes indices servem os filtros e as FKs das outras chaves.
    for coluna in ("co_sh4", "co_pais", "co_mun"):
        Index(f"ix_{nome}_{coluna}", t.c[coluna])
    return t


fato_exportacoes = _fato("fato_exportacoes")
fato_importacoes = _fato("fato_importacoes")

DIMENSOES = (dim_ncm, dim_paises, dim_municipios)
FATOS = (fato_exportacoes, fato_importacoes)
TABELAS = DIMENSOES + FATOS   # ordem de carga: as FKs exigem o cadastro antes
