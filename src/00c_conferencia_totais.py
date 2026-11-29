"""Fase 1: compara os arquivos anuais com os totais oficiais do MDIC.

Gera docs/conferencia_totais.md. Compara FOB, peso e numero de linhas,
com inteiros exatos. Termina com codigo 1 se houver divergencia.
"""
import sys
from pathlib import Path

import duckdb

D = "dados/exploracao"
OPC = "delim=';', header=true, all_varchar=true"
con = duckdb.connect()
linhas, divergencias = [], 0


def br(n):
    return f"{n:,}".replace(",", ".")


for fluxo in ("EXP", "IMP"):
    for ano in (2010, 2024, 2026):
        arquivo = f"{fluxo}_{ano}_MUN.csv"
        calc = con.execute(
            f"SELECT sum(VL_FOB::BIGINT), sum(KG_LIQUIDO::BIGINT), count(*) "
            f"FROM read_csv('{D}/{arquivo}', {OPC})").fetchall()[0]
        ofic = con.execute(
            f"SELECT VL_FOB::BIGINT, KG_LIQUIDO::BIGINT, NUMERO_LINHAS::BIGINT "
            f"FROM read_csv('{D}/{fluxo}_TOTAIS_CONFERENCIA_MUN.csv', {OPC}) "
            f"WHERE ARQUIVO = ?", [arquivo]).fetchall()[0]
        for medida, c, o in zip(("FOB (US$)", "Peso (kg)", "Linhas"), calc, ofic):
            c, o = int(c), int(o)
            divergencias += c != o
            linhas.append(f"| {arquivo} | {medida} | {br(c)} | {br(o)} | {br(c - o)} |")

Path("docs/conferencia_totais.md").write_text(
    "# Conferência com os totais oficiais\n\n"
    "Todos os produtos. Calculado: soma do arquivo anual no DuckDB. Oficial: "
    "`*_TOTAIS_CONFERENCIA_MUN.csv`, publicado pelo MDIC.\n"
    "2026 é parcial (até outubro) e pode ser revisado pela fonte. "
    "Arquivos baixados em 28/11/2026.\n\n"
    "Reproduzir: `python src/00_exploracao.py` e `python src/00c_conferencia_totais.py`.\n\n"
    "| Arquivo | Medida | Calculado | Oficial | Diferença |\n|---|---|---:|---:|---:|\n"
    + "\n".join(linhas) + f"\n\nDivergências: {divergencias}.\n", encoding="utf-8")
print(f"{len(linhas)} comparacoes, {divergencias} divergencias -> docs/conferencia_totais.md")
sys.exit(1 if divergencias else 0)
