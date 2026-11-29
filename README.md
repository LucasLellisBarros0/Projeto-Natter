# Pipeline Comex: soja, milho e algodão

Pipeline de dados do comércio exterior brasileiro (Comex Stat), por município, de 2010 ao mês mais recente disponível. Baixa os CSVs oficiais, guarda o bruto no S3, trata com DuckDB em camadas (bronze, silver e gold), carrega um modelo estrela no PostgreSQL e mostra os resultados num app Streamlit. O que foi descoberto antes de programar está em [docs/exploracao.md](docs/exploracao.md).

```mermaid
flowchart LR
    MDIC["Site do MDIC<br/>CSV por fluxo e ano"]
    subgraph S3["Data lake no S3"]
        direction LR
        B["<b>Bronze</b><br/>CSV original"]
        S["<b>Silver</b><br/>Parquet tipado<br/>todos os produtos"]
        G["<b>Gold</b><br/>modelo estrela<br/>soja, milho, algodão"]
    end
    PG[("PostgreSQL<br/>5 tabelas")]
    APP["App Streamlit"]
    MDIC -- "01 e 02<br/>requests" --> B
    B -- "03<br/>DuckDB" --> S
    S -- "04<br/>DuckDB" --> G
    G -- "05<br/>SQLAlchemy" --> PG
    PG -- "SQL" --> APP
```

Os números 01 a 05 são os scripts de [src/](src/). O padrão é ELT: o dado é extraído, carregado cru no bronze e só depois transformado. Assim, um erro de regra se corrige a partir do bronze, sem baixar tudo de novo.

| Camada | Pergunta que responde | Onde |
|---|---|---|
| Bronze | O que a fonte entregou? | S3, CSV idêntico ao original |
| Silver | Qual é o dado correto e tipado? | S3, Parquet |
| Gold | Qual é o recorte do negócio? | S3, Parquet em modelo estrela |
| Serving | De onde o app lê? | PostgreSQL |

**Conteúdo:** [Instalação](#instalação) · [Execução](#execução-nesta-ordem) · [Estrutura](#estrutura-do-repositório-e-do-s3) · [Fonte](#fonte-e-mecanismo-de-download) · [Silver](#camada-silver-bronze--silver) · [Gold](#camada-gold-silver--gold) · [PostgreSQL](#carga-no-postgresql-gold--serving) · [App](#app-streamlit) · [Manifesto](#manifesto-prova-de-que-a-camada-está-consistente) · [Modelagem](#decisões-de-modelagem) · [Reexecução e erros](#reexecução-e-tratamento-de-erros) · [Testes](#testes) · [Validação](#validação) · [Limitações](#limitações) · [Próximos passos](#próximos-passos)

## Instalação

Pré-requisitos: **Python 3.11 ou mais novo** (testado no 3.13 e no 3.14), Docker, cerca de 4 GB livres em disco e credenciais AWS com acesso de leitura e escrita ao prefixo.

```powershell
python -m venv .venv
.venv\Scripts\activate          # Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # Linux/Mac: cp. Depois, preencher
docker compose up -d            # PostgreSQL 16 em 127.0.0.1:5433
```

As dependências diretas têm versão fixa, a testada. A exceção é o `certifi`, com versão mínima: é a lista de certificados raiz, que precisa receber atualizações.

### AWS e variáveis de ambiente

Toda a configuração fica no `.env`, que o Git ignora. Nenhuma credencial aparece no código, nos logs ou neste repositório.

| Variável | Conteúdo |
|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Credenciais recebidas |
| `AWS_DEFAULT_REGION` | `us-east-1`, a região do bucket |
| `S3_BUCKET` | Nome do bucket |
| `S3_PREFIX` | `<primeironome>_comex/`, com a barra no fim |
| `PG_URL` | Conexão com o PostgreSQL; a do exemplo já funciona com o `docker-compose.yml` |

O pipeline não começa se o prefixo não tiver esse formato, e o código recusa qualquer escrita fora dele. Para testar o acesso:

```powershell
python src/testar_credenciais.py   # grava e lê um objeto de 2 bytes no prefixo
python src/testar_postgres.py
```

### PostgreSQL

A porta é a 5433 (a 5432 costuma estar ocupada), só é acessível da própria máquina, e a senha do `docker-compose.yml` é apenas de desenvolvimento. Use `127.0.0.1` na `PG_URL`, e não `localhost`: a porta só é publicada em IPv4, e na máquina de desenvolvimento `localhost` tentava IPv6 antes e levava 10 s para conectar.

## Execução (nesta ordem)

```powershell
python src/01_captura_comercio.py        # site -> bronze
python src/02_captura_dados_mestres.py   # site -> bronze
python src/03_bronze_para_silver.py      # bronze -> silver
python src/04_silver_para_gold.py        # silver -> gold
python src/05_carga_postgres.py          # gold -> PostgreSQL
streamlit run app/streamlit_app.py       # app em http://localhost:8501
```

Cada script depende só da saída do anterior, pode ser rodado de novo e termina com código 1 se algo falhar.

A primeira execução baixa cerca de 2 GB de CSV. Nas seguintes, só o ano corrente, o anterior e os dados mestres.

## Estrutura do repositório e do S3

```
├── src/
│   ├── 01_captura_comercio.py       EXP/IMP por município -> bronze
│   ├── 02_captura_dados_mestres.py  cadastros e totais oficiais -> bronze
│   ├── 03_bronze_para_silver.py     tipagem e auditoria
│   ├── 04_silver_para_gold.py       escopo e modelo estrela
│   ├── 05_carga_postgres.py         carga em transação única
│   ├── config.py, captura.py, http_utils.py, s3_utils.py,
│   │   duck.py, auditoria.py, manifesto.py, db_models.py
│   └── 00*.py, testar_*.py          exploração inicial e testes de acesso
├── app/       app Streamlit
├── tests/     testes automáticos
├── docs/      exploração e conferência com os totais oficiais
├── certs/     certificado intermediário do site do MDIC
└── dados/     cópias locais (fora do Git)
```

Data lake, dentro do prefixo individual (tamanhos de 28/11/2026):

```
<bucket>/<primeironome>_comex/
├── bronze/                              CSV original, 2,0 GB
│   ├── exportacoes/    EXP_2010_MUN.csv … EXP_2026_MUN.csv   (17 arquivos)
│   ├── importacoes/    IMP_2010_MUN.csv … IMP_2026_MUN.csv   (17 arquivos)
│   └── dados_mestres/  NCM_SH.csv, PAIS.csv, UF_MUN.csv,
│                       EXP_TOTAIS_CONFERENCIA_MUN.csv, IMP_TOTAIS_CONFERENCIA_MUN.csv
├── silver/                              Parquet, 262 MB
│   ├── exportacoes, importacoes, sh4, paises, municipios  (.parquet)
│   └── _manifesto.json
└── gold/                                Parquet, 2 MB
    ├── fato_exportacoes, fato_importacoes, dim_ncm, dim_paises, dim_municipios  (.parquet)
    └── _manifesto.json
```

O S3 não tem pastas: o caminho é a chave do objeto.

## Fonte e mecanismo de download

Os arquivos são CSVs servidos por HTTP, com URL previsível por fluxo e ano (`EXP_<ano>_MUN.csv` e `IMP_<ano>_MUN.csv`). Dois comportamentos do servidor exigiram tratamento.

**Ano inexistente responde 200.** Em vez de 404, o servidor devolve o código-fonte de uma página PHP. Por isso um ano só é aceito se o arquivo começar com o cabeçalho esperado (`CO_ANO;CO_MES;SH4;...`): HTTP 200 é necessário, mas não basta.

**Por que há um certificado em `certs/`.** O servidor `balanca.mdic.gov.br` não envia o certificado intermediário (AC SERPRO AR46 OV TLS CA 2025). Sem ele a cadeia não fecha e o download falha com `CERTIFICATE_VERIFY_FAILED`; atualizar o `certifi` não resolve. Em vez de desligar a verificação (`verify=False`), o projeto inclui esse certificado, que é público e não é segredo. Ele foi obtido no endereço indicado pelo próprio certificado do site e validado com `openssl verify` contra a GlobalSign Root R46. A verificação usa o pacote completo (raízes do `certifi` mais o intermediário), vale só para esse domínio e exige que a cadeia chegue a uma raiz confiável: não aceitamos cadeia parcial, que o Python 3.13 permite por padrão e com a qual o intermediário sozinho já bastaria. O intermediário vale até 15/10/2030; se a fonte trocar de emissor, o arquivo precisa ser atualizado.

## Camada silver (bronze → silver)

`python src/03_bronze_para_silver.py` lê o bronze do S3 com DuckDB e publica cinco Parquets em `silver/`: `exportacoes` (15,4 milhões de linhas), `importacoes` (25,2 milhões), `sh4`, `paises` e `municipios`.

**Fiel à fonte.** O silver tem todos os produtos e nenhuma regra de negócio: só tipa, padroniza e reduz o cadastro SH a uma linha por SH4. Até um FOB de US$ -1 (importação de out/2026, SH4 8308, fora do escopo) é mantido, com aviso, para o total continuar igual ao oficial. A regra de negócio fica no gold, que proíbe negativos com interrupção no script 04 e CHECK no PostgreSQL.

**Conversão rigorosa.** No DuckDB, `CAST('1.5' AS BIGINT)` devolve 2 e `lpad('12345', 4, '0')` devolve `1234`, sem erro. Por isso cada valor é conferido com regex antes de converter, e um valor fora do formato interrompe o script.

**Write-audit-publish.** O Parquet é gravado localmente (write), o próprio arquivo gravado é auditado (audit) e só depois enviado ao S3 (publish). O motivo: a credencial não tem `s3:DeleteObject`, então um arquivo ruim no S3 não poderia ser removido. Se qualquer verificação falha, nada é enviado e o script termina com código 1. Um envio interrompido no meio é detectado pelo manifesto (abaixo).

| Interrompe | Só avisa |
|---|---|
| FOB, kg ou linhas diferentes dos totais oficiais de cada ano | Valores negativos |
| Anos diferentes dos oficiais, ou buraco na série | Peso zero com FOB maior que zero |
| Código ou número fora do formato, nulo, mês inválido | |
| Grão repetido (ano, mês, SH4, país, município) | |
| Cadastro com chave repetida, campo obrigatório vazio, linha perdida ou coluna deslocada | |

**Ordenação e row group pruning.** Os fatos são gravados ordenados por `co_sh4` e `co_ano`. O Parquet guarda o mínimo e o máximo de cada coluna por bloco (row group). Com o filtro empurrado para a leitura (predicate pushdown), o DuckDB descarta, sem ler, os blocos cujo intervalo não contém o código procurado. Para os 7 SH4 do escopo, só 6 de 126 blocos da exportação e 4 de 205 da importação podem conter dados.

**Reexecução.** O silver é recriado por inteiro. Duas execuções sobre o mesmo bronze geraram arquivos idênticos (SHA-256).

## Camada gold (silver → gold)

`python src/04_silver_para_gold.py` confere o manifesto do silver, filtra o escopo e publica o modelo estrela em `gold/`, com o mesmo write-audit-publish.

```
                    dim_ncm
                  PK co_sh4
                      │ 1
                      │ N
 dim_paises 1 ── N  FATOS  N ── 1 dim_municipios
 PK co_pais    fato_exportacoes    PK co_mun
               fato_importacoes
   grão: ano + mês + SH4 + país + município
```

| Tabela | Linhas (até out/2026) |
|---|---:|
| `fato_exportacoes` | 221.524 |
| `fato_importacoes` | 10.236 |
| `dim_ncm` | 1.274 |
| `dim_paises` | 281 |
| `dim_municipios` | 5.570 |

**Escopo.** A fato é filtrada por SH4 com `SEMI JOIN`, que não pode multiplicar linhas. As dimensões vão inteiras; `cultura` e `categoria` só são preenchidas no escopo.

| SH4 | Descrição na fonte | Cultura | Categoria |
|---|---|---|---|
| 1201 | Soja, mesmo triturada | Soja | in natura |
| 2304 | Tortas e outros resíduos sólidos da extração do óleo de soja | Soja | derivado |
| 1507 | Óleo de soja e respectivas fracções, mesmo refinados, mas não quimicamente modificados | Soja | derivado |
| 1005 | Milho | Milho | in natura |
| 5201 | Algodão, não cardado nem penteado | Algodão | in natura |
| 5202 | Desperdícios de algodão (incluídos os desperdícios de fios e fiapos) | Algodão | derivado |
| 5203 | Algodão cardado ou penteado | Algodão | derivado |

**SH4 e NCM.** A NCM tem 8 dígitos e é uma árvore: NCM 1201.90.00 (soja, exceto para semeadura) → SH6 1201.90 → SH4 1201 → capítulo 12. A base por município só informa o SH4, então a NCM exata não é conhecida e não foi estimada. O nome `dim_ncm` é mantido, com chave `co_sh4`.

Derivados de milho (1102, 1103, 1104, 1108, 1515) ficam fora: cada um desses SH4 mistura milho com outros produtos, e a base municipal não tem o SH6 para separar.

**FOB ou peso negativo no escopo interrompe o script. É o comportamento esperado.** A mensagem lista cada linha (`co_ano`, `co_mes`, `co_sh4`, `co_pais`, `co_mun`, `vl_fob` e `kg_liquido`) para investigação, e o gold anterior continua no S3. O script não decide sozinho se é estorno ou erro da fonte. A busca é feita no silver, antes do `SUM`, porque depois de somado um negativo some dentro de um positivo.

**Códigos sem cadastro.** Hoje não há nenhum. Se surgir, o país ou município ganha uma linha "Não identificado (código X)", com aviso e o FOB envolvido, e o total se mantém. O município usa a UF da própria fato (`ND` se houver mais de uma). Uma UF inteira sem cadastro interrompe: indicaria diferença de codificação.

| Interrompe | Só avisa |
|---|---|
| Silver não confere com o manifesto | Código sem cadastro isolado |
| Negativo no escopo | SH4 do escopo sem linhas em um fluxo |
| Linhas, FOB ou kg do gold diferentes do silver no escopo | Peso zero com FOB maior que zero |
| **Soma com joins diferente da soma sem joins** | Município `EX` ou `ND` (válidos na fonte, mantidos) |
| Chave primária repetida, nulo, chave estrangeira sem par | |
| SH4 do escopo fora do cadastro; UF da fato diferente do cadastro | |
| `cultura`/`categoria` diferentes do escopo configurado | |

**Reexecução.** O gold é recriado por inteiro; duas execuções geraram Parquets idênticos (SHA-256).

## Carga no PostgreSQL (gold → serving)

`python src/05_carga_postgres.py` confere o manifesto do gold, lê os Parquets do S3 com DuckDB e carrega as cinco tabelas com SQLAlchemy ([src/db_models.py](src/db_models.py)).

**Uma única transação.** Criar as tabelas (se faltarem), `TRUNCATE`, inserir dimensões e depois fatos em lotes de 10.000, validar e só então `COMMIT`. A validação roda **antes** do `COMMIT`: qualquer problema faz `ROLLBACK` e o banco fica como estava. Quem consulta nunca vê uma carga pela metade.

| Coluna das fatos | Tipo | Restrições |
|---|---|---|
| `co_ano` | SMALLINT | PK; `>= 2010` |
| `co_mes` | SMALLINT | PK; 1 a 12 |
| `co_sh4` | VARCHAR(4) | PK; FK → `dim_ncm` |
| `co_pais` | VARCHAR(3) | PK; FK → `dim_paises` |
| `co_mun` | INTEGER | PK; FK → `dim_municipios` |
| `kg_liquido` | BIGINT | `>= 0` |
| `vl_fob` | BIGINT | `>= 0` |

Tudo `NOT NULL`. `BIGINT` porque uma linha do escopo tem 2.386.702.473 kg, acima do limite do `INTEGER`. A chave primária composta recusa duplicatas. As dimensões têm CHECK de formato dos códigos e das categorias, e o código do município vem da fonte, nunca é gerado pelo banco.

**Validação, 44 verificações na carga atual:** linhas de cada tabela; linhas, FOB e kg de cada fato por ano (gold no DuckDB × PostgreSQL); conteúdo das dimensões; soma com joins igual à soma sem joins.

**Estrutura antiga.** `create_all` não altera tabelas existentes. Se o banco tiver colunas, chaves ou restrições diferentes do modelo, o script para, diz quais e sugere:

```powershell
python src/05_carga_postgres.py --recriar
```

Essa opção apaga e recria as cinco tabelas, só quando pedida e na mesma transação: se a carga falhar, as tabelas antigas voltam. O `DROP` é sem `CASCADE`, então, se algo depender delas (uma view, por exemplo), o banco recusa em vez de apagar junto. Outras tabelas não são tocadas.

**Reexecução.** Duas cargas seguidas deram o mesmo conteúdo (MD5 de todas as linhas, ordenadas pela chave):

| Tabela | Linhas | FOB (US$) | Peso (kg) | MD5 nas duas cargas |
|---|---:|---:|---:|---|
| `fato_exportacoes` | 221.524 | 809.176.361.276 | 2.014.161.981.648 | `8cacee9046dffb99d6199f80ad623ec5` |
| `fato_importacoes` | 10.236 | 9.065.313.011 | 32.957.300.456 | `5106ca04fd465dd74b7012fc60ba5228` |
| `dim_ncm` | 1.274 | | | `761a10ee5abbeb8fb109da4877d326ab` |
| `dim_paises` | 281 | | | `a1d2e9b0ff1b71c270ae974a59845a95` |
| `dim_municipios` | 5.570 | | | `e6b35f782e372b76dcd121c8fdd60edf` |

Valores de 28/11/2026; mudam quando a fonte publica ou revisa meses.

## App Streamlit

`streamlit run app/streamlit_app.py` abre o app em `http://localhost:8501`. Ele lê **somente o PostgreSQL**. Extensões que reescrevem as cores da página, como o Dark Reader, podem esconder os gráficos: desligue-as para esse endereço.

| Arquivo | Papel |
|---|---|
| [app/streamlit_app.py](app/streamlit_app.py) | Tela, filtros e gráficos |
| [app/consultas.py](app/consultas.py) | SQL, sempre agregado no banco |
| [app/leituras.py](app/leituras.py) | Frases de leitura e o recorte a que se referem |

**Filtros:** fluxo, cultura, derivados (desligado por padrão), período e métrica (US$ FOB ou peso).

**Consultas.** Agregam no banco (`GROUP BY`, `LIMIT 10`) e recebem os filtros como parâmetros (`bindparam(expanding=True)` nas listas), nunca por texto concatenado; nomes de tabela e coluna vêm de dicionários fixos. A conexão fica em `st.cache_resource` e os resultados em `st.cache_data` por 10 minutos.

**Decisões de leitura**

- **Preço médio:** FOB total dividido pelo peso total do período, isto é, ponderado pelo volume, em US$ nominais. É mostrado por cultura e só com produtos in natura, mesmo com derivados ligados. Uma média que misturasse culturas, ou grão com farelo e óleo, mudaria só por mudar a composição da cesta (efeito composição).
- **Ano parcial:** aparece como ponto solto e vazado na evolução e como barra esmaecida na importação, com o rótulo "(jan–mês)". A variação compara os mesmos meses do ano anterior; contra o ano inteiro, apareceria uma queda falsa.
- **Exportação × importação:** a importação equivale a 1,2% da exportação (in natura, FOB, 2010 a out/2026) e sumiria num gráfico de mesma escala. Por isso há uma frase com a razão e um gráfico só da importação, empilhado por cultura. Não há eixo duplo, que sugere relações que não existem.
- **Municípios:** é o domicílio fiscal da empresa declarante, não o local de produção. `EX` (exterior) e `ND` (não declarado) ficam fora do ranking, com nota, e dentro dos totais.
- **Participação (%):** sobre o total do fluxo no filtro, incluindo `EX` e `ND`.
- **Frases de leitura:** são fixas e só aparecem quando o filtro, e o último mês da base, são exatamente os do recorte delas.
- **Cores:** cada cultura e cada fluxo tem cor fixa, conferida para daltonismo nos temas claro e escuro. Todo gráfico tem uma tabela equivalente.

## Manifesto: prova de que a camada está consistente

Uma camada são vários arquivos, e o S3 não os troca todos de uma vez. Se a rede cair no meio do envio, sobrariam versões misturadas. Por isso cada camada tem um `_manifesto.json` com nome, SHA-256, número de linhas e data/hora da execução de cada arquivo. Ele é enviado **por último, só quando tudo deu certo**: hashes batendo provam que a camada está consistente. É o mesmo princípio do `_SUCCESS` do Spark/Hadoop.

Quem lê a camada confere antes os bytes que estão no S3 (SHA-256) e o número de linhas. Se algo não bate, o script para e diz quais arquivos e o que rodar de novo.

| Onde o envio parou | O que fica no S3 | Conferência |
|---|---|---|
| Antes do primeiro arquivo | Versão anterior inteira, com o manifesto dela | Aprova |
| No meio dos arquivos, ou antes do manifesto | Arquivos novos com o manifesto antigo | Recusa |
| Na primeira publicação da camada | Arquivos sem manifesto | Recusa |

O hash não é o ETag do S3, que em envio por partes não corresponde ao conteúdo. A conferência acontece no início: não protege contra alguém regravar a camada enquanto ela é lida.

## Decisões de modelagem

### Tipos de código

Código com zero à esquerda é texto (SH4, país); código sem zero à esquerda pode ser inteiro (município, menor valor 1100015). Como inteiro, o país `023` viraria `23`.

### Uma linha por SH4

O cadastro SH traz uma linha por SH6 (6.620). A soja (1201) tem três, e um join direto triplicaria seus valores. Medido no gold: juntar o cadastro cru levaria o FOB exportado do escopo de US$ 809,2 bi para US$ 1,97 trilhão, sem nenhum erro. O silver reduz o cadastro a 1.274 linhas, uma por SH4, e interrompe se sobrar repetição.

### Código do município: SECEX, não IBGE

`co_mun` é o código usado pela SECEX, o mesmo do cadastro `UF_MUN.csv`, que não traz o código IBGE. As codificações diferem no prefixo de quatro UFs. Exemplo: **52 é MS na SECEX e GO no IBGE**.

| UF | SECEX | IBGE |
|---|---|---|
| SP | 34 | 35 |
| MS | 52 | 50 |
| GO | 53 | 52 |
| DF | 54 | 53 |

Não cruze `co_mun` com tabelas do IBGE sem conversão e não deduza a UF pelo prefixo: use `sg_uf`.

### Preço médio e peso zero

Há registros com peso zero e FOB maior que zero. No escopo são poucos (169 linhas e US$ 29 mil na exportação de 2024). São mantidos, para os totais baterem com os oficiais, e o preço médio usa `NULLIF(kg_liquido, 0)`.

## Reexecução e tratamento de erros

**O pipeline é idempotente:** sobre a mesma fonte, rodar de novo produz o mesmo resultado.

| Etapa | Ao rodar de novo | Se falhar no meio |
|---|---|---|
| Captura | Pula anos fechados já no bronze; atualiza o ano corrente, o anterior e os dados mestres | O download parcial fica em `.part` e é refeito; não vai para o S3 |
| Silver e gold | Recriados por inteiro | Nada é enviado antes da auditoria; envio interrompido é recusado pelo manifesto |
| PostgreSQL | `TRUNCATE` e carga na mesma transação | `ROLLBACK`: os dados anteriores continuam |

**Reexecução da captura.** Anos fechados que já estão no bronze são pulados; o ano corrente e o anterior são sempre baixados e sobrescritos, porque a fonte os revisa. Dados mestres e totais são sempre baixados.

**Revisão de um ano antigo.** O script 03 a percebe, porque o FOB, o peso ou as linhas deixam de bater com os totais oficiais, e diz o que rodar:

```powershell
python src/01_captura_comercio.py --ano 2015   # um ou mais anos, além dos recentes
python src/02_captura_dados_mestres.py
```

O ano é baixado nos dois fluxos. Se o download falhar, o arquivo que já está no bronze não é tocado.

**Tratamento de erros.** A regra lista o que é aceitável; todo o resto é falha. Um arquivo com problema nunca vai para o S3, e os demais continuam.

| Situação | Ano corrente | Ano fechado |
|---|---|---|
| HTTP 200 com cabeçalho inválido, ou HTTP 404 | "ano AAAA ainda não disponível", sem erro | FALHA |
| Qualquer outra resposta (403, 429, 5xx, outras), download incompleto ou falha de rede, após 3 tentativas | FALHA | FALHA |
| Falha ao enviar ao S3, após 3 tentativas | FALHA | FALHA |

- Cada FALHA gera um aviso, é repetida no resumo final e faz o script terminar com código 1, depois do resumo, para que um agendador perceba.
- Download incompleto: chegam menos bytes que o `Content-Length`.
- 429: espera o `Retry-After` antes de tentar de novo (30 s se não vier). Se o servidor pedir mais de 10 minutos, o arquivo é marcado como FALHA sem insistir.
- Dados mestres e totais são permanentes: 404 ou cabeçalho inválido é sempre FALHA.

## Testes

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

Cobrem as regras da captura (scripts 01 e 02), com um servidor HTTP local e um S3 falso, do silver e do gold (scripts 03 e 04), com um bronze em miniatura, do manifesto, com envios interrompidos, da carga (script 05), num PostgreSQL real, e do app, com `streamlit.testing.v1.AppTest`: 120 combinações de filtros, indicadores e gráficos comparados com consultas diretas ao banco e frases só no recorte certo. Não usam internet nem credenciais AWS e não leem o `.env`. Os da carga e do app usam o banco `comex_teste`, criado no container do `docker-compose.yml`, e nunca tocam no banco `comex`.

Sem o container, os testes que precisam do PostgreSQL são **pulados, não aprovados**: o resumo do pytest mostra `skipped` e, com `-rs` (já ligado no `pytest.ini`), o motivo `PRECISA DO POSTGRESQL`. Para rodar todos: `docker compose up -d`.

## Validação

FOB, peso e número de linhas do silver são conferidos com os totais publicados pela fonte, para todos os anos, a cada execução do script 03 (102 comparações, nenhuma divergência). O gold foi comparado, linha a linha, com os CSVs originais filtrados e agregados de forma independente: nenhuma diferença. Na exploração, a conferência de 2010, 2024 e 2026 está em [docs/conferencia_totais.md](docs/conferencia_totais.md).

## Limitações

**Dos dados**

- **Ano corrente parcial.** A base vai até o último mês publicado (out/2026 na última carga). Comparar 2026 com um ano inteiro mostraria uma queda falsa; o app marca o ano parcial e compara os mesmos meses.
- **Município fiscal, não produtor.** É o domicílio da empresa declarante: uma trading de São Paulo "exporta" soja de Mato Grosso. O ranking de municípios não mede produção.
- **Dólares nominais.** O FOB não é corrigido pela inflação, o que limita a comparação entre 2010 e 2026. O peso não tem esse problema, e o preço médio (US$/t) ajuda a separar preço de volume.
- **Derivados de milho fora do escopo.** O SH4 deles mistura milho com outros produtos. O milho está, portanto, subestimado em relação a soja e algodão quando os derivados são incluídos.
- **Fonte revisa meses recentes.** Os números mudam entre execuções; a captura sempre baixa de novo os dois últimos anos. Se a fonte revisar um ano mais antigo, a conferência com os totais oficiais (script 03) percebe e interrompe, e a mensagem indica o comando para baixar de novo aquele ano (`--ano`).
- **Descrições cortadas.** 99 SH4 têm descrição cortada no limite de 255 caracteres na própria fonte: 92 na descrição do SH4 e outros 7 só na do capítulo. Nenhum do escopo é afetado.

**Do projeto**

- **Execução manual e local.** Não há agendador nem alerta, e o app roda na própria máquina.
- **Recarga completa.** Silver, gold e PostgreSQL são refeitos por inteiro. É simples e seguro no volume atual (221 mil linhas de exportação no banco), mas não escalaria indefinidamente.
- **Frases de leitura fixas.** Somem quando chega um mês novo, até serem revisadas.
- **Versões indiretas.** Só as dependências diretas têm versão fixa; as indiretas são resolvidas na instalação.
- O objeto `_teste_conexao.txt` (2 bytes, teste de credenciais) permanece no prefixo porque a credencial não pode apagar objetos. Está fora das pastas das camadas.

## Próximos passos

- Orquestração (Airflow, Prefect ou cron), com alerta quando um script termina com código 1.
- Baixar só o que mudou, comparando o `Last-Modified`, que a fonte informa.
- Particionar silver e gold por ano e recarregar só os anos alterados (upsert incremental).
- Views agregadas no PostgreSQL, se o volume crescer.
- Carga com tabelas auxiliares e troca de nomes (swap), para não travar o app durante a recarga: hoje o `TRUNCATE` bloqueia as consultas até o `COMMIT`, cerca de 20 s.
- Migrações com Alembic, no lugar de `--recriar`, quando o modelo mudar.
- Derivar o código IBGE do município para mapas e cruzamentos (regra verificada em [docs/exploracao.md](docs/exploracao.md)).
