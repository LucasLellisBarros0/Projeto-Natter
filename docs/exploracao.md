# Exploração dos dados (Fase 1)

Data: 2026-11-28 · Amostra: EXP/IMP 2010, 2024 e 2026, totais de conferência, NCM_SH, PAIS, UF_MUN.
Reproduzir: `python src/00_exploracao.py` (download) e `python src/00b_perguntas.py` (consultas).
Saída das consultas: [exploracao_saida.txt](exploracao_saida.txt). Conferência com os totais oficiais: [conferencia_totais.md](conferencia_totais.md).

| # | Pergunta | Resposta encontrada | Evidência | Impacto no projeto |
|---|---|---|---|---|
| 1 | Colunas reais | NCM_SH: `CO_SH6, NO_SH6_*, CO_SH4, NO_SH4_POR, CO_SH2, NO_SH2_POR, CO_NCM_SECROM, NO_SEC_*`. PAIS: `CO_PAIS, CO_PAIS_ISON3, CO_PAIS_ISOA3, NO_PAIS, NO_PAIS_ING, NO_PAIS_ESP`. UF_MUN: `CO_MUN_GEO, NO_MUN, NO_MUN_MIN, SG_UF`. Fatos de 2010 e 2024 têm as mesmas 8 colunas | `DESCRIBE` | Nomes previstos no plano confirmados |
| 2 | Encoding | Fatos e totais: só ASCII. NCM_SH, PAIS e UF_MUN: não são UTF-8; Latin-1 lê os acentos corretamente | decode + "São Paulo", "Goiânia" | `encoding='latin-1'` nas três auxiliares |
| 3 | Linhas por SH4 no NCM_SH | 6.620 linhas (uma por SH6) para 1.274 SH4; o 1201 tem 3 linhas. Nenhum SH4 tem mais de uma descrição ou SH2 | `GROUP BY CO_SH4` | Join direto triplicaria a soja. `DISTINCT` + `assert` obrigatórios |
| 4 | Formato do SH4 | Sempre texto de 4 dígitos, zeros à esquerda preservados. Todos os SH4 dos fatos estão no cadastro; os 7 do escopo aparecem em EXP e IMP, em 2010 e 2024 | `length()` + anti-join | `lpad` é só proteção |
| 5 | CO_MUN × UF_MUN | Zero códigos sem cadastro e zero divergência de UF nos 4 arquivos. **O código é o da SECEX, não o do IBGE**: SP=34 (IBGE 35), GO=53 (52), MS=52 (50), DF=54 (53) | anti-join + UF da fato = UF do cadastro + prefixo por UF | Join direto com UF_MUN. Não cruzar com tabelas do IBGE sem conversão (ver "Código do município") |
| 6 | CO_PAIS × PAIS | Zero órfãos; 281 códigos únicos. CO_PAIS tem zero à esquerda (`023`); `000` = "Não Definido". O ISO alfa-3 se repete (252 distintos) | anti-join | Join direto. O ISO3 não pode ser chave |
| 7 | Unicidade no grão | Linhas = grãos distintos nos 4 arquivos (ex.: EXP 2024, 1.144.828 = 1.144.828), sem precisar da UF | `COUNT(DISTINCT)` | `GROUP BY` é só proteção; a PK composta é viável |
| 8 | Descrições dos SH4 | Os 7 códigos do escopo conferem com a descrição oficial. 1102, 1103, 1104, 1108 e 1515 contêm SH6 de milho junto com trigo, arroz, aveia, mandioca, linhaça, rícino etc. | NCM_SH por SH6 | Escopo confirmado; derivados de milho ficam fora |
| 9 | Região do bucket | `us-east-1` | `head_bucket` | Igual ao padrão do `.env.example` |
| 10 | Último ano/mês | 2026, até outubro (EXP e IMP). Ano inexistente responde **200** com `text/plain` de 1.420 bytes (código PHP do Joomla), não 404 | GET/HEAD de 2027 e 1996 | Validar o cabeçalho do CSV, não só o status |

## Outras checagens

- **Totais de conferência:** FOB, kg e número de linhas idênticos aos oficiais em 2010, 2024 e 2026, EXP e IMP: 18 comparações, 0 divergências ([detalhe](conferencia_totais.md)).
- **Volume no escopo:** EXP 17.517 linhas em 2024 (6.850 em 2010); IMP 677 (548). A carga completa no PostgreSQL deve ficar na casa de 200 mil linhas.
- **Medidas:** nenhum valor negativo ou não inteiro em 2010 e 2024. Há linhas com `kg = 0` e com `FOB = 0`.
- **Peso zero com valor (`kg = 0` e `FOB > 0`), observação de qualidade:**

| Arquivo | Linhas (todos os produtos) | FOB dessas linhas (US$) | Linhas no escopo | FOB no escopo (US$) |
|---|---:|---:|---:|---:|
| EXP 2010 | 42.944 | 340.162.236 | 4 | 2.528 |
| EXP 2024 | 79.342 | 86.953.966 | 169 | 29.441 |
| EXP 2026 (até out.) | 72.383 | 163.750.295 | 108 | 17.944 |
| IMP 2010 | 85.857 | 1.624.325.332 | 2 | 68 |
| IMP 2024 | 185.579 | 1.240.202.116 | 5 | 36.424 |
| IMP 2026 (até out.) | 164.064 | 897.644.281 | 9 | 1.083 |

No escopo o efeito é desprezível (US$ 29 mil em US$ 67,3 bi na exportação de 2024). Hipótese, não confirmada pela fonte: peso abaixo de 1 kg arredondado para zero. As linhas são mantidas, para o total continuar batendo com o oficial, e o preço médio usa `NULLIF(kg, 0)`.

- **Códigos especiais:** EX (exterior, 93) e ND (não declarado, 99) existem em UF_MUN como municípios; em EXP 2024 há 47 linhas, nenhuma no escopo.
- `HEAD` funciona e `Last-Modified` vem preenchido: habilita a melhoria futura de baixar só o que mudou.

## Perfil do bronze completo (2010 a out/2026)

Feito antes de desenhar silver e gold, sobre 15.416.883 linhas de exportação e 25.160.479 de importação:

- Zero nulos, zero códigos fora do formato, zero grãos repetidos, zero órfãos (país, município, SH4) e zero divergências de UF.
- Um FOB negativo: importação de out/2026, SH4 8308, país 249, Curitiba (4106902), US$ -1, peso 0. Fora do escopo.
- Maior peso em uma linha: 24.030.871.000 kg (exportação). No escopo, 2.386.702.473 kg, acima do limite de `INTEGER` (2.147.483.647).
- Escopo: 221.524 linhas de exportação (US$ 809,2 bi) e 10.236 de importação (US$ 9,1 bi).
- UF `EX` (exterior) e `ND` (não declarado): 14 linhas do escopo na exportação (US$ 8,2 mi), nenhuma na importação. São códigos válidos da fonte.
- Descrições no limite de 255 caracteres: 92 SH4 na própria descrição e 2 capítulos (34 e 94); somados, 99 SH4, nenhum no escopo. Outros 32 SH4 têm 254 caracteres e podem estar cortados também.
- 109 linhas do NCM_SH têm espaços nas pontas das descrições; o silver aplica `trim`.

## Código do município: SECEX, não IBGE

- `UF_MUN.csv` tem só 4 colunas (`CO_MUN_GEO`, `NO_MUN`, `NO_MUN_MIN`, `SG_UF`): **não há coluna com o código IBGE**. A `dim_municipios` fica apenas com o código SECEX.
- As duas codificações diferem só no prefixo de 4 UFs:

| UF | SECEX | IBGE |
|---|---|---|
| SP | 34 | 35 |
| MS | 52 | 50 |
| GO | 53 | 52 |
| DF | 54 | 53 |

- Verificado em 28/11/2026 contra a lista oficial da API de localidades do IBGE: trocando esses prefixos, os 5.568 municípios do cadastro (sem EX e ND) existem no IBGE; 5.532 nomes são iguais (ignorando acentos, maiúsculas e pontuação) e 36 diferem. Lidos um a um: 24 são variações de grafia (ex.: Parati/Paraty) e 12 têm nome diferente (ex.: Campo de Santana/Tacima, Augusto Severo/Campo Grande). Nesses 36 o par foi feito pelo código.
- **Regra de conversão SECEX → IBGE (não implementada):** trocar os 2 primeiros dígitos, SP 34→35, MS 52→50, GO 53→52, DF 54→53, e manter os outros 5. As demais UFs não mudam; EX (93) e ND (99) não têm código IBGE. Aplicar pela UF ou numa única passada: em sequência, 54→53→52 transformaria DF em GO.
- Sem a troca, os 970 municípios dessas UFs não encontram par. Nenhum código de 7 dígitos dessas UFs aponta para outro município, mas deduzir a UF pelo prefixo daria resultado errado (52 é MS na SECEX e GO no IBGE).
- Três municípios do IBGE não estão no cadastro: Aroeiras do Itaim (PI), Figueirão (MS) e Boa Esperança do Norte (MT).

## Problemas encontrados e tratamento

1. **SSL:** o servidor não envia o certificado intermediário (AC SERPRO AR46 OV TLS CA 2025); atualizar o `certifi` não resolve. Sem `verify=False`: o intermediário, público e validado com `openssl verify` contra a GlobalSign Root R46, está em `certs/` e é usado só para esse domínio (`src/http_utils.py`). A verificação usa o pacote completo, 113 raízes do `certifi` mais o intermediário (114), e exige a cadeia até a raiz: a "cadeia parcial", ligada por padrão no Python 3.13, foi desligada, porque com ela o intermediário sozinho já bastava. Testes sem a cadeia parcial: só `certifi` falha, só o intermediário falha, os dois juntos funcionam; certificados vencido, autoassinado e de outro domínio são recusados. Vale até 15/10/2030; o do site vence em abr/2027 e, se a SERPRO trocar de intermediário, o arquivo precisa ser atualizado.
2. **Aspas no NCM_SH:** 1.356 linhas têm aspas internas e a 441012 as traz sem escape, o que quebra a leitura estrita. Usamos `strict_mode=false, escape='"'`. Conferido contra um parser independente: 6.620 linhas nos dois; 3 diferem, só em colunas de descrição do SH6 (441012, 870895, 950300). Nos códigos SH6, SH4 e SH2 e nas descrições de SH4 e SH2 há 0 diferenças. Contagem bruta: 6.621 quebras de linha menos o cabeçalho = 6.620, sem linhas em branco. As 13 linhas dos 7 SH4 do escopo são idênticas ao bruto nas 16 colunas, sem cortes nem deslocamentos.
3. **Porta 5432 ocupada** na máquina de desenvolvimento: o PostgreSQL foi mapeado para 5433.

## Decisões revisadas

- **Ano inexistente:** "404 = ano não publicado" não funciona nesta fonte, que responde 200 com uma página PHP. Um ano só é aceito se o arquivo começar com o cabeçalho esperado; senão não vai para o S3. A regra final de tratamento está no README ("Reexecução e tratamento de erros").
- **Códigos sem cadastro:** nenhum órfão na amostra; o tratamento "Não identificado" permanece como proteção para os demais anos.

## Observações para o README e a entrevista

- Exportação 2024 (escopo): soja US$ 42,9 bi, farelo US$ 9,7 bi, milho US$ 8,2 bi, algodão US$ 5,2 bi, óleo de soja US$ 1,3 bi.
- Farelo e óleo somam cerca de US$ 11 bi em 2024: excluir derivados muda a leitura da soja, o que justifica o filtro no app.
- Importação do escopo é pequena perto da exportação: cerca de US$ 0,7 bi em 2024.
