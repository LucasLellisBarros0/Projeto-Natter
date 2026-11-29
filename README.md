# Pipeline Comex: soja, milho e algodão

> Em construção. As seções abaixo registram o que já foi decidido e verificado.

Pipeline de dados do comércio exterior brasileiro (Comex Stat), por município, de 2010 ao ano mais recente disponível. Descobertas da exploração: [docs/exploracao.md](docs/exploracao.md).

## Fonte e mecanismo de download

Os arquivos são CSVs servidos por HTTP, com URL previsível por fluxo e ano (`EXP_<ano>_MUN.csv` e `IMP_<ano>_MUN.csv`). Dois comportamentos do servidor exigiram tratamento.

**Ano inexistente responde 200.** Em vez de 404, o servidor devolve o código-fonte de uma página PHP. Por isso um ano só é aceito se o arquivo começar com o cabeçalho esperado (`CO_ANO;CO_MES;SH4;...`): HTTP 200 é necessário, mas não basta.

**Por que há um certificado em `certs/`.** O servidor `balanca.mdic.gov.br` não envia o certificado intermediário (AC SERPRO AR46 OV TLS CA 2025). Sem ele a cadeia não fecha e o download falha com `CERTIFICATE_VERIFY_FAILED`; atualizar o `certifi` não resolve. Em vez de desligar a verificação (`verify=False`), o projeto inclui esse certificado, que é público e não é segredo. Ele foi obtido no endereço indicado pelo próprio certificado do site e validado com `openssl verify` contra a GlobalSign Root R46. A verificação usa o pacote completo (raízes do `certifi` mais o intermediário), vale só para esse domínio e exige que a cadeia chegue a uma raiz confiável: não aceitamos cadeia parcial, que o Python 3.13 permite por padrão e com a qual o intermediário sozinho já bastaria. O intermediário vale até 15/10/2030; se a fonte trocar de emissor, o arquivo precisa ser atualizado.

## Decisões de modelagem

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

**Reexecução da captura.** Anos fechados que já estão no bronze são pulados; o ano corrente e o anterior são sempre baixados e sobrescritos, porque a fonte os revisa. Dados mestres e totais são sempre baixados.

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

Cobrem as regras da captura (scripts 01 e 02) com um servidor HTTP local e um S3 falso. Não usam internet nem credenciais e não leem o `.env`.

## Próximos passos

- Derivar o código IBGE do município para mapas e cruzamentos (regra verificada em [docs/exploracao.md](docs/exploracao.md)).

## Validação

FOB, peso e número de linhas dos arquivos de 2010, 2024 e 2026 são idênticos aos totais publicados pela fonte, na exportação e na importação: [docs/conferencia_totais.md](docs/conferencia_totais.md).
