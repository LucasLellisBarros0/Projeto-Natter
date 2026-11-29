"""Unico ponto de acesso ao S3. So opera dentro do prefixo individual."""
import hashlib
import logging
import time
from functools import lru_cache
from pathlib import Path

import boto3
from boto3.exceptions import Boto3Error
from botocore.exceptions import BotoCoreError, ClientError

from config import AWS_REGION, S3_BUCKET, S3_PREFIX

log = logging.getLogger(__name__)

TENTATIVAS = 3
ESPERA_BASE = 2  # segundos: 2, 4, ...


class FalhaS3(Exception):
    """O S3 nao respondeu ou recusou a operacao."""


class FalhaEnvio(FalhaS3):
    """Falha ao consultar ou enviar, esgotadas as tentativas."""


class FalhaLeitura(FalhaS3):
    """Falha ao ler um objeto."""


class ObjetoInexistente(FalhaLeitura):
    """O objeto nao existe."""


@lru_cache(maxsize=1)
def _cliente():
    # Credenciais vem do ambiente (.env); nunca aparecem no codigo.
    return boto3.client("s3", region_name=AWS_REGION)


def chave(*partes: str) -> str:
    """Monta a chave completa do objeto, sempre dentro do prefixo individual."""
    segmentos = [s for parte in partes for s in parte.split("/")]
    if not segmentos or any(s in ("", ".", "..") for s in segmentos):
        raise ValueError(f"chave invalida: {partes}")
    return S3_PREFIX + "/".join(segmentos)


def _exigir_prefixo(key: str) -> None:
    if not key.startswith(S3_PREFIX):
        raise ValueError("chave fora do prefixo individual")


def existe(key: str) -> bool:
    """True se o objeto existe. Le so os metadados (head_object)."""
    _exigir_prefixo(key)
    try:
        _cliente().head_object(Bucket=S3_BUCKET, Key=key)
        return True
    except ClientError as e:
        # So 404 e "nao existe". 403 ou outro erro sobe, para nao virar arquivo novo.
        if e.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            return False
        raise FalhaEnvio(e.response["Error"]["Code"]) from e
    except BotoCoreError as e:
        raise FalhaEnvio(type(e).__name__) from e


def _blocos(key: str, tamanho: int = 1024 * 1024):
    """Le o objeto em blocos, sem carregar tudo na memoria."""
    _exigir_prefixo(key)
    try:
        corpo = _cliente().get_object(Bucket=S3_BUCKET, Key=key)["Body"]
        yield from corpo.iter_chunks(tamanho)
    except ClientError as e:
        if e.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            raise ObjetoInexistente(key) from e
        raise FalhaLeitura(e.response["Error"]["Code"]) from e
    except (BotoCoreError, OSError) as e:
        raise FalhaLeitura(type(e).__name__) from e


def ler(key: str) -> bytes:
    return b"".join(_blocos(key))


def sha256(key: str) -> str:
    """SHA-256 dos bytes que estao no S3 (o ETag nao serve: muda em envio por partes)."""
    h = hashlib.sha256()
    for bloco in _blocos(key):
        h.update(bloco)
    return h.hexdigest()


def _enviar_uma_vez(local: Path, key: str) -> None:
    _cliente().upload_file(str(local), S3_BUCKET, key)
    no_s3 = _cliente().head_object(Bucket=S3_BUCKET, Key=key)["ContentLength"]
    if no_s3 != local.stat().st_size:
        raise OSError(f"tamanho no S3 ({no_s3}) difere do local ({local.stat().st_size})")


def enviar(local: Path, key: str) -> None:
    """Envia o arquivo sem alteracao e confere o tamanho gravado. Ate 3 tentativas."""
    _exigir_prefixo(key)
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            return _enviar_uma_vez(local, key)
        except (ClientError, BotoCoreError, Boto3Error, OSError) as e:
            # So o tipo do erro: a mensagem do boto pode trazer dados da conta.
            motivo = type(e).__name__
            if isinstance(e, ClientError):
                motivo = e.response["Error"]["Code"]
            log.warning("envio %d/%d falhou: %s (%s)", tentativa, TENTATIVAS, local.name, motivo)
            if tentativa == TENTATIVAS:
                raise FalhaEnvio(motivo) from e
            time.sleep(ESPERA_BASE * 2 ** (tentativa - 1))
