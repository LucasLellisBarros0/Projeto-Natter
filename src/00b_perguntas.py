"""Fase 1: responde as perguntas de exploracao com DuckDB (arquivos locais)."""
import sys

import duckdb

sys.stdout.reconfigure(encoding="utf-8")
D = "dados/exploracao"
con = duckdb.connect()

OPC = "delim=';', header=true, quote='\"', all_varchar=true"
for nome, arq, enc in [  # extra: ver P1 (aspas do NCM_SH)
    ("exp24", "EXP_2024_MUN", "utf-8"), ("imp24", "IMP_2024_MUN", "utf-8"),
    ("exp10", "EXP_2010_MUN", "utf-8"), ("imp10", "IMP_2010_MUN", "utf-8"),
    ("tot_exp", "EXP_TOTAIS_CONFERENCIA_MUN", "utf-8"),
    ("tot_imp", "IMP_TOTAIS_CONFERENCIA_MUN", "utf-8"),
    ("ncm", "NCM_SH", "latin-1"), ("pais", "PAIS", "latin-1"), ("mun", "UF_MUN", "latin-1"),
]:
    extra = ", strict_mode=false, escape='\"'" if nome == 'ncm' else ''
    con.execute(f"CREATE TABLE {nome} AS SELECT * FROM "
                f"read_csv('{D}/{arq}.csv', {OPC}, encoding='{enc}'{extra})")

FATOS = ["exp10", "exp24", "imp10", "imp24"]
ESCOPO = "('1201','1005','5201','2304','1507','5202','5203')"
MISTOS = "('1102','1103','1104','1108','1515')"


def q(titulo, sql):
    print(f"\n# {titulo}")
    print(con.execute(sql).df().to_string(index=False, max_colwidth=90))


def titulo(t):
    print(f"\n{'=' * 70}\n{t}")


titulo("P1 colunas")
for t in ["exp10", "exp24", "imp24", "ncm", "pais", "mun", "tot_exp"]:
    print(t, [c[0] for c in con.execute(f"DESCRIBE {t}").fetchall()],
          con.execute(f"SELECT count(*) FROM {t}").fetchall()[0][0], "linhas")
titulo("P2 acentos com latin-1")
q("municipios", "SELECT * FROM mun WHERE NO_MUN_MIN ILIKE 'são paulo' OR NO_MUN_MIN='Goiânia'")

titulo("P3 linhas por SH4")
q("total", "SELECT count(*) linhas, count(DISTINCT CO_SH6) sh6, count(DISTINCT CO_SH4) sh4 FROM ncm")
q("1201", "SELECT CO_SH6, NO_SH6_POR, CO_SH4, NO_SH4_POR, CO_SH2 FROM ncm WHERE CO_SH4='1201'")
q("SH4 com mais de 1 combinacao de atributos no nivel SH4", """
  SELECT CO_SH4, count(DISTINCT (NO_SH4_POR, CO_SH2, NO_SH2_POR)) n FROM ncm GROUP BY 1 HAVING n > 1""")
q("nulos", "SELECT count(*) FILTER (CO_SH4 IS NULL) sh4, count(*) FILTER (NO_SH4_POR IS NULL) ds FROM ncm")

titulo("P4 formato SH4")
for t in FATOS:
    q(t, f"SELECT length(SH4) tam, count(*) n, count(*) FILTER (SH4 LIKE '0%') com_zero FROM {t} GROUP BY 1")
    q(f"{t} SH4 fora do cadastro", f"""SELECT f.SH4, count(*) n, sum(VL_FOB::BIGINT) fob FROM {t} f
      ANTI JOIN (SELECT DISTINCT CO_SH4 FROM ncm) n ON f.SH4 = n.CO_SH4 GROUP BY 1""")
    q(f"{t} escopo", f"SELECT SH4, count(*) n, sum(VL_FOB::BIGINT)/1e6 fob_mi, sum(KG_LIQUIDO::BIGINT)/1e9 mi_t "
      f"FROM {t} WHERE SH4 IN {ESCOPO} GROUP BY 1 ORDER BY 3 DESC")
q("tam no NCM_SH", "SELECT length(CO_SH4) tam, count(*) n FROM ncm GROUP BY 1")

titulo("P5 municipio")
q("unicidade UF_MUN", "SELECT count(*) n, count(DISTINCT CO_MUN_GEO) d FROM mun")
for t in FATOS:
    q(t + " UFs com codigos sem cadastro (todos os produtos)", f"""
      SELECT f.SG_UF_MUN uf, count(DISTINCT f.CO_MUN) codigos,
        count(DISTINCT f.CO_MUN) FILTER (m.CO_MUN_GEO IS NULL) sem_cadastro,
        sum(VL_FOB::BIGINT) FILTER (m.CO_MUN_GEO IS NULL)/1e6 fob_mi_sem
      FROM {t} f LEFT JOIN mun m ON f.CO_MUN = m.CO_MUN_GEO
      GROUP BY 1 HAVING sem_cadastro > 0 ORDER BY 3 DESC""")
    q(t + " UF da fato x UF do cadastro divergentes", f"""
      SELECT f.SG_UF_MUN uf_fato, m.SG_UF uf_cad, left(f.CO_MUN,2) pref, count(*) n, sum(VL_FOB::BIGINT)/1e6 fob_mi
      FROM {t} f JOIN mun m ON f.CO_MUN = m.CO_MUN_GEO WHERE f.SG_UF_MUN <> m.SG_UF GROUP BY ALL ORDER BY 4 DESC LIMIT 12""")
q("prefixo por UF: fatos", "SELECT SG_UF_MUN uf, string_agg(DISTINCT left(CO_MUN,2), ',') prefixos FROM exp24 GROUP BY 1 ORDER BY 1")
q("prefixo por UF: cadastro", "SELECT SG_UF uf, string_agg(DISTINCT left(CO_MUN_GEO,2), ',') prefixos, count(*) n FROM mun GROUP BY 1 ORDER BY 1")
q("conhecidos", "SELECT * FROM mun WHERE NO_MUN_MIN IN ('Sorriso','Rio Verde','São Paulo','Jundiaí','Dourados','Brasília')")

titulo("P6 pais")
q("unicidade", "SELECT count(*) n, count(DISTINCT CO_PAIS) d, count(*) FILTER (NO_PAIS IS NULL) nulos, count(DISTINCT CO_PAIS_ISOA3) iso FROM pais")
for t in FATOS:
    q(t + " orfaos", f"SELECT f.CO_PAIS, count(*) n, sum(VL_FOB::BIGINT) fob FROM {t} f ANTI JOIN pais p USING (CO_PAIS) GROUP BY 1")

titulo("P7 grao")
for t in FATOS:
    q(t, f"""SELECT count(*) linhas, count(DISTINCT (CO_ANO,CO_MES,SH4,CO_PAIS,CO_MUN)) grao,
      count(DISTINCT (CO_ANO,CO_MES,SH4,CO_PAIS,CO_MUN,SG_UF_MUN)) grao_uf FROM {t}""")
    q(t + " repetidos: amostra", f"""SELECT * FROM {t} SEMI JOIN (SELECT CO_ANO,CO_MES,SH4,CO_PAIS,CO_MUN FROM {t}
      GROUP BY ALL HAVING count(*)>1 LIMIT 2) USING (CO_ANO,CO_MES,SH4,CO_PAIS,CO_MUN)""")
    q(t + " medidas suspeitas", f"""SELECT count(*) FILTER (try_cast(VL_FOB AS BIGINT) IS NULL) fob_ruim,
      count(*) FILTER (try_cast(KG_LIQUIDO AS BIGINT) IS NULL) kg_ruim, count(*) FILTER (VL_FOB::BIGINT<0) neg,
      count(*) FILTER (KG_LIQUIDO::BIGINT=0) kg_zero, count(*) FILTER (VL_FOB::BIGINT=0) fob_zero,
      min(CO_MES) m0, max(CO_MES) m1 FROM {t}""")

titulo("Peso zero")
for t in FATOS:
    q(t, f"""SELECT count(*) FILTER (kg = 0 AND fob > 0) kg0_fob, sum(fob) FILTER (kg = 0 AND fob > 0)::BIGINT fob_kg0,
      count(*) FILTER (esc AND kg = 0 AND fob > 0) escopo_kg0_fob, sum(fob) FILTER (esc AND kg = 0 AND fob > 0)::BIGINT escopo_fob_kg0
      FROM (SELECT KG_LIQUIDO::BIGINT kg, VL_FOB::BIGINT fob, SH4 IN {ESCOPO} esc FROM {t})""")

titulo("P8 descricoes")
q("escopo", f"SELECT DISTINCT CO_SH4, NO_SH4_POR FROM ncm WHERE CO_SH4 IN {ESCOPO} ORDER BY 1")
q("SH6 do escopo", f"SELECT CO_SH4, CO_SH6, NO_SH6_POR FROM ncm WHERE CO_SH4 IN {ESCOPO} ORDER BY 2")
q("mistos", f"SELECT CO_SH4, CO_SH6, NO_SH6_POR FROM ncm WHERE CO_SH4 IN {MISTOS} ORDER BY 2")

titulo("Bonus: conferencia e tamanho")
for t, tot, arq in [("exp10","tot_exp","EXP_2010"),("exp24","tot_exp","EXP_2024"),("imp10","tot_imp","IMP_2010"),("imp24","tot_imp","IMP_2024")]:
    q(arq, f"""SELECT c.VL_FOB::BIGINT - sum(f.VL_FOB::BIGINT) dif_fob, c.KG_LIQUIDO::BIGINT - sum(f.KG_LIQUIDO::BIGINT) dif_kg,
      c.NUMERO_LINHAS::BIGINT - count(*) dif_linhas, count(*) FILTER (SH4 IN {ESCOPO}) linhas_escopo
      FROM {t} f, {tot} c WHERE c.ARQUIVO = '{arq}_MUN.csv' GROUP BY c.VL_FOB, c.KG_LIQUIDO, c.NUMERO_LINHAS""")
q("totais ultimos anos", "SELECT * FROM tot_exp ORDER BY CO_ANO DESC LIMIT 3")
