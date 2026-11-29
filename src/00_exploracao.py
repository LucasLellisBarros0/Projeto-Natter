"""Fase 1: baixa a amostra de arquivos para dados/exploracao/ (fora do Git)."""
from datetime import date
from pathlib import Path

import requests

from http_utils import criar_sessao

BASE_MUN = "https://balanca.mdic.gov.br/balanca/bd/comexstat-bd/mun"
BASE_TAB = "https://balanca.mdic.gov.br/balanca/bd/tabelas"
DESTINO = Path("dados/exploracao")
SESSAO = criar_sessao()

ARQUIVOS = [
    f"{BASE_MUN}/EXP_2024_MUN.csv",
    f"{BASE_MUN}/IMP_2024_MUN.csv",
    f"{BASE_MUN}/EXP_2010_MUN.csv",
    f"{BASE_MUN}/IMP_2010_MUN.csv",
    f"{BASE_MUN}/EXP_2026_MUN.csv",
    f"{BASE_MUN}/IMP_2026_MUN.csv",
    f"{BASE_MUN}/EXP_TOTAIS_CONFERENCIA_MUN.csv",
    f"{BASE_MUN}/IMP_TOTAIS_CONFERENCIA_MUN.csv",
    f"{BASE_TAB}/NCM_SH.csv",
    f"{BASE_TAB}/PAIS.csv",
    f"{BASE_TAB}/UF_MUN.csv",
]


def baixar(url: str) -> None:
    """Baixa em blocos de 1 MB para .part e renomeia so quando termina."""
    destino = DESTINO / url.rsplit("/", 1)[1]
    if destino.exists():
        print(f"ja existe  {destino.name}")
        return
    parcial = destino.with_name(destino.name + ".part")
    with SESSAO.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(parcial, "wb") as f:
            for bloco in r.iter_content(1024 * 1024):
                f.write(bloco)
    parcial.replace(destino)
    print(f"baixado    {destino.name}  {destino.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    DESTINO.mkdir(parents=True, exist_ok=True)
    for url in ARQUIVOS:
        try:
            baixar(url)
        except requests.RequestException as e:
            print(f"ERRO       {url}: {type(e).__name__}: {e}")
    print("\nDisponibilidade por ano (pergunta 10):")
    for ano in range(date.today().year - 1, date.today().year + 2):
        for fluxo in ("EXP", "IMP"):
            url = f"{BASE_MUN}/{fluxo}_{ano}_MUN.csv"
            try:
                r = SESSAO.head(url, timeout=30, allow_redirects=True)
                print(fluxo, ano, r.status_code, r.headers.get("Last-Modified"),
                      r.headers.get("Content-Length"), r.headers.get("Content-Type"))
            except requests.RequestException as e:
                print(fluxo, ano, f"ERRO {type(e).__name__}: {e}")
