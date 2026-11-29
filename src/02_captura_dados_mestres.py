"""Captura cadastros e totais de conferencia: site do MDIC -> bronze/dados_mestres.

Sempre baixa e sobrescreve (arquivos pequenos, que a fonte pode revisar). Aqui nao
existe "ainda nao disponivel": sao arquivos permanentes, entao 404, cabecalho
diferente do esperado, rede ou S3 sao sempre FALHA (codigo de saida 1).
"""
import sys

import config
import s3_utils
from captura import BAIXADO, capturar, configurar_log, registrar, resumir, tentar
from http_utils import criar_sessao


def processar(sessao, nome: str, base: str, cabecalho: str) -> tuple[str, str]:
    key = s3_utils.chave("bronze", "dados_mestres", nome)
    destino = config.DIR_BRUTOS / "dados_mestres" / nome
    return BAIXADO, capturar(sessao, f"{base}/{nome}", destino, key, cabecalho)


def main() -> int:
    configurar_log()
    sessao = criar_sessao()
    resultados = []
    for nome, (base, cabecalho) in config.DADOS_MESTRES.items():
        situacao, detalhe = tentar(processar, sessao, nome, base, cabecalho)
        registrar(nome, situacao, detalhe)
        resultados.append((nome, situacao, detalhe))
    return resumir(resultados)


if __name__ == "__main__":
    sys.exit(main())
