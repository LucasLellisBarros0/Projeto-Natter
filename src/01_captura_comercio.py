"""Captura EXP/IMP por municipio: site do MDIC -> bronze no S3 (arquivo original).

Regras:
- ano fechado que ja esta no bronze e pulado; os ANOS_SEMPRE_ATUALIZAR mais
  recentes sao sempre baixados e sobrescritos (a fonte revisa);
- "ano AAAA ainda nao disponivel", sem erro: SOMENTE no ano corrente e SOMENTE
  para 404 ou 200 com cabecalho invalido (o servidor responde 200 com uma pagina
  PHP para anos inexistentes);
- qualquer outra coisa (outro codigo HTTP, rede, download incompleto, S3) e FALHA
  em qualquer ano: os demais continuam e o script termina com codigo 1.
"""
import sys

import config
import s3_utils
from captura import (BAIXADO, FALHA, INDISPONIVEL, PULADO, NaoDisponivel, capturar,
                     configurar_log, registrar, resumir, tentar)
from http_utils import criar_sessao


def processar(sessao, fluxo: str, ano: int) -> tuple[str, str]:
    pasta = config.FLUXOS[fluxo]
    nome = f"{fluxo}_{ano}_MUN.csv"
    key = s3_utils.chave("bronze", pasta, nome)
    destino = config.DIR_BRUTOS / pasta / nome
    sempre_atualizar = ano > config.ANO_CORRENTE - config.ANOS_SEMPRE_ATUALIZAR

    if not sempre_atualizar and s3_utils.existe(key):
        return PULADO, "ano fechado, já está no bronze"
    try:
        return BAIXADO, capturar(sessao, f"{config.BASE_MUN}/{nome}", destino, key,
                                 config.CABECALHO_FATO)
    except NaoDisponivel as e:
        if ano == config.ANO_CORRENTE:
            return INDISPONIVEL, f"ano {ano} ainda não disponível ({e})"
        return FALHA, f"ano fechado: {e}"


def main() -> int:
    configurar_log()
    sessao = criar_sessao()
    resultados = []
    for fluxo in config.FLUXOS:
        for ano in range(config.ANO_INICIAL, config.ANO_CORRENTE + 1):
            situacao, detalhe = tentar(processar, sessao, fluxo, ano)
            registrar(f"{fluxo} {ano}", situacao, detalhe)
            resultados.append((f"{fluxo} {ano}", situacao, detalhe))
    return resumir(resultados)


if __name__ == "__main__":
    sys.exit(main())
