"""Configuracao unica do pipeline: variaveis do .env, URLs, anos e escopo."""
import os
import re
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

S3_BUCKET = os.environ["S3_BUCKET"]
S3_PREFIX = os.environ["S3_PREFIX"]
AWS_REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
PG_URL = os.getenv("PG_URL")

# Sem prefixo valido o pipeline nem comeca: nada pode ser gravado fora dele.
if not re.fullmatch(r"[a-z0-9-]+_comex/", S3_PREFIX):
    raise SystemExit("S3_PREFIX invalido no .env: use o formato <primeironome>_comex/")

BASE_MUN = "https://balanca.mdic.gov.br/balanca/bd/comexstat-bd/mun"
BASE_TAB = "https://balanca.mdic.gov.br/balanca/bd/tabelas"

ANO_INICIAL = 2010
ANO_CORRENTE = date.today().year   # nunca fixar o ano final
ANOS_SEMPRE_ATUALIZAR = 2          # ano corrente e o anterior: a fonte revisa

# fluxo na URL -> pasta no bronze
FLUXOS = {"EXP": "exportacoes", "IMP": "importacoes"}

CABECALHO_FATO = "CO_ANO;CO_MES;SH4;CO_PAIS;SG_UF_MUN;CO_MUN;KG_LIQUIDO;VL_FOB"

# arquivo -> (URL base, cabecalho esperado, confirmado na exploracao)
_CAB_TOTAIS = "ARQUIVO;CO_ANO;KG_LIQUIDO;VL_FOB;NUMERO_LINHAS"
DADOS_MESTRES = {
    "NCM_SH.csv": (BASE_TAB, "CO_SH6;NO_SH6_POR;NO_SH6_ESP;NO_SH6_ING;CO_SH4;NO_SH4_POR;"
                   "NO_SH4_ESP;NO_SH4_ING;CO_SH2;NO_SH2_POR;NO_SH2_ESP;NO_SH2_ING;"
                   "CO_NCM_SECROM;NO_SEC_POR;NO_SEC_ESP;NO_SEC_ING"),
    "PAIS.csv": (BASE_TAB, "CO_PAIS;CO_PAIS_ISON3;CO_PAIS_ISOA3;NO_PAIS;NO_PAIS_ING;NO_PAIS_ESP"),
    "UF_MUN.csv": (BASE_TAB, "CO_MUN_GEO;NO_MUN;NO_MUN_MIN;SG_UF"),
    "EXP_TOTAIS_CONFERENCIA_MUN.csv": (BASE_MUN, _CAB_TOTAIS),
    "IMP_TOTAIS_CONFERENCIA_MUN.csv": (BASE_MUN, _CAB_TOTAIS),
}

DIR_BRUTOS = RAIZ / "dados" / "brutos"   # fora do Git

LAKE = f"s3://{S3_BUCKET}/{S3_PREFIX}"
BRONZE, SILVER, GOLD = f"{LAKE}bronze/", f"{LAKE}silver/", f"{LAKE}gold/"

ARQUIVOS_SILVER = ("exportacoes", "importacoes", "sh4", "paises", "municipios")
ARQUIVOS_GOLD = ("fato_exportacoes", "fato_importacoes", "dim_ncm", "dim_paises", "dim_municipios")

# Escopo de produtos: SH4 -> (cultura, categoria)
SH4_ESCOPO = {
    "1201": ("Soja", "in natura"),
    "1005": ("Milho", "in natura"),
    "5201": ("Algodão", "in natura"),
    "2304": ("Soja", "derivado"),
    "1507": ("Soja", "derivado"),
    "5202": ("Algodão", "derivado"),
    "5203": ("Algodão", "derivado"),
}
