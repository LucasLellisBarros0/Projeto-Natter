"""Nucleo comum da captura (scripts 01 e 02): baixa, valida, renomeia e envia."""
import logging
import sys
from pathlib import Path

import s3_utils
from http_utils import FalhaRede, baixar
from s3_utils import FalhaEnvio

log = logging.getLogger("captura")

BAIXADO, PULADO, INDISPONIVEL, FALHA = "baixado", "pulado", "indisponivel", "falha"


class NaoDisponivel(Exception):
    """404, ou 200 com conteudo que nao e o CSV esperado."""


def cabecalho_valido(arquivo: Path, esperado: str) -> bool:
    """A primeira linha e exatamente o cabecalho esperado? (aspas ignoradas)"""
    with open(arquivo, "rb") as f:
        primeira = f.readline(2000)
    return primeira.decode("latin-1").strip().replace('"', "") == esperado


def capturar(sessao, url: str, destino: Path, key: str, cabecalho: str) -> str:
    """Leva um arquivo do site ao bronze. So o que passa por tudo chega ao S3."""
    parcial = destino.with_name(destino.name + ".part")
    if baixar(sessao, url, parcial) == 404:
        raise NaoDisponivel("HTTP 404")
    if not cabecalho_valido(parcial, cabecalho):
        parcial.unlink()
        raise NaoDisponivel("HTTP 200 com cabeçalho inválido")
    parcial.replace(destino)   # so agora recebe o nome definitivo
    s3_utils.enviar(destino, key)
    return f"{destino.stat().st_size / 1e6:.2f} MB -> {key}"


def tentar(funcao, *args) -> tuple[str, str]:
    """Executa uma captura e traduz o erro em (situacao, detalhe), sem interromper."""
    try:
        return funcao(*args)
    except NaoDisponivel as e:
        return FALHA, str(e)
    except FalhaRede as e:
        return FALHA, f"rede: {e}"
    except FalhaEnvio as e:
        return FALHA, f"S3: {e}"
    except OSError as e:
        return FALHA, f"disco: {type(e).__name__}"


def configurar_log() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s",
                        datefmt="%H:%M:%S", stream=sys.stdout)
    logging.getLogger("botocore").setLevel(logging.WARNING)


def registrar(nome: str, situacao: str, detalhe: str) -> None:
    nivel = logging.WARNING if situacao == FALHA else logging.INFO
    log.log(nivel, "%s %s: %s", nome, situacao.upper(), detalhe)


def resumir(resultados: list[tuple[str, str, str]]) -> int:
    """Mostra o resumo, repete as falhas e devolve o codigo de saida (0 ou 1)."""
    def contar(s):
        return sum(r[1] == s for r in resultados)

    log.info("RESUMO: %d baixados, %d pulados, %d ainda não disponíveis, %d falhas",
             contar(BAIXADO), contar(PULADO), contar(INDISPONIVEL), contar(FALHA))
    for nome, situacao, detalhe in resultados:
        if situacao == FALHA:
            log.warning("FALHA %s: %s", nome, detalhe)
    return 1 if contar(FALHA) else 0
