"""Captura EXP/IMP por municipio: site do MDIC -> bronze no S3 (arquivo original).

Regras:
- ano fechado que ja esta no bronze e pulado; os ANOS_SEMPRE_ATUALIZAR mais
  recentes sao sempre baixados e sobrescritos (a fonte revisa);
- --ano AAAA: alem do normal, baixa de novo esses anos fechados (revisao antiga da
  fonte, apontada pelo script 03). Se falhar, o bronze fica como estava;
- "ano AAAA ainda nao disponivel", sem erro: SOMENTE no ano corrente e SOMENTE
  para 404 ou 200 com cabecalho invalido (o servidor responde 200 com uma pagina
  PHP para anos inexistentes);
- qualquer outra coisa (outro codigo HTTP, rede, download incompleto, S3) e FALHA
  em qualquer ano: os demais continuam e o script termina com codigo 1.
"""
import argparse
import sys

import config
import s3_utils
from captura import (BAIXADO, FALHA, INDISPONIVEL, PULADO, NaoDisponivel, capturar,
                     configurar_log, registrar, resumir, tentar)
from http_utils import criar_sessao


def processar(sessao, fluxo: str, ano: int, forcar: bool = False) -> tuple[str, str]:
    pasta = config.FLUXOS[fluxo]
    nome = f"{fluxo}_{ano}_MUN.csv"
    key = s3_utils.chave("bronze", pasta, nome)
    destino = config.DIR_BRUTOS / pasta / nome
    sempre_atualizar = ano > config.ANO_CORRENTE - config.ANOS_SEMPRE_ATUALIZAR

    if not (sempre_atualizar or forcar) and s3_utils.existe(key):
        return PULADO, "ano fechado, já está no bronze"
    try:
        return BAIXADO, capturar(sessao, f"{config.BASE_MUN}/{nome}", destino, key,
                                 config.CABECALHO_FATO)
    except NaoDisponivel as e:
        if ano == config.ANO_CORRENTE:
            return INDISPONIVEL, f"ano {ano} ainda não disponível ({e})"
        return FALHA, f"ano fechado: {e}"


def main(anos=()) -> int:
    configurar_log()
    sessao = criar_sessao()
    resultados = []
    for fluxo in config.FLUXOS:
        for ano in range(config.ANO_INICIAL, config.ANO_CORRENTE + 1):
            situacao, detalhe = tentar(processar, sessao, fluxo, ano, ano in anos)
            registrar(f"{fluxo} {ano}", situacao, detalhe)
            resultados.append((f"{fluxo} {ano}", situacao, detalhe))
    return resumir(resultados)


def ler_anos(argv=None) -> list[int]:
    """Anos do --ano. Um ano fora da serie para aqui, antes de qualquer download."""
    parser = argparse.ArgumentParser(description="Captura EXP/IMP por municipio para o bronze.")
    parser.add_argument("--ano", type=int, nargs="+", default=[], metavar="AAAA",
                        help="anos fechados a baixar de novo, alem dos recentes")
    anos = parser.parse_args(argv).ano
    fora = [a for a in anos if not config.ANO_INICIAL <= a <= config.ANO_CORRENTE]
    if fora:
        parser.error(f"--ano: {fora} fora da serie {config.ANO_INICIAL}-{config.ANO_CORRENTE}")
    return anos


if __name__ == "__main__":
    sys.exit(main(ler_anos()))
