"""Sessao HTTP e download do site do MDIC, com verificacao de SSL sempre ligada.

O servidor balanca.mdic.gov.br nao envia o certificado intermediario
(AC SERPRO AR46 OV TLS CA 2025), por isso o requests falha com
CERTIFICATE_VERIFY_FAILED. Em vez de verify=False, juntamos as raizes do certifi
com esse intermediario (publico, em certs/), que foi validado com
`openssl verify` contra a GlobalSign Root R46 e vale ate 15/10/2030.
"""
import logging
import ssl
import time
from email.utils import parsedate_to_datetime
from pathlib import Path

import certifi
import requests
from requests.adapters import HTTPAdapter

log = logging.getLogger(__name__)

BLOCO = 1024 * 1024
TIMEOUT = 120
TENTATIVAS = 3
ESPERA_BASE = 2        # segundos: 2, 4, ...
ESPERA_429 = 30        # 429 sem Retry-After valido
ESPERA_MAXIMA = 600    # acima disso, desiste em vez de travar

INTERMEDIARIO = Path(__file__).resolve().parent.parent / "certs" / "ac_serpro_intermediario.pem"


class _AdapterMDIC(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        ctx = ssl.create_default_context(cafile=certifi.where())
        ctx.load_verify_locations(cafile=INTERMEDIARIO)
        # O Python 3.13 aceita por padrao uma cadeia que para no intermediario.
        # Desligamos isso: a cadeia tem de chegar a uma raiz do certifi.
        ctx.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
        kwargs["ssl_context"] = ctx
        return super().init_poolmanager(*args, **kwargs)


def criar_sessao() -> requests.Session:
    s = requests.Session()
    # So o dominio do MDIC usa o certificado extra.
    s.mount("https://balanca.mdic.gov.br/", _AdapterMDIC())
    return s


class FalhaRede(Exception):
    """Qualquer coisa que nao seja 200 completo ou 404."""

    def __init__(self, motivo: str, espera: float | None = None):
        super().__init__(motivo)
        self.espera = espera   # segundos pedidos pelo servidor (429)


def segundos_retry_after(valor: str | None) -> float:
    """Le Retry-After em segundos ou em data HTTP; sem valor valido, usa o padrao."""
    if valor:
        if valor.strip().isdigit():
            return float(valor)
        try:
            return max(0.0, parsedate_to_datetime(valor).timestamp() - time.time())
        except (TypeError, ValueError):
            pass
    return ESPERA_429


def _baixar_uma_vez(sessao: requests.Session, url: str, parcial: Path) -> int:
    # identity: com gzip, Content-Length seria o tamanho comprimido.
    cabecalhos = {"Accept-Encoding": "identity"}
    with sessao.get(url, stream=True, timeout=TIMEOUT, headers=cabecalhos) as r:
        if r.status_code == 404:
            return 404
        if r.status_code == 429:
            raise FalhaRede("HTTP 429", segundos_retry_after(r.headers.get("Retry-After")))
        if r.status_code != 200:
            raise FalhaRede(f"HTTP {r.status_code}")
        recebidos = 0
        with open(parcial, "wb") as f:   # "wb": cada tentativa recomeca do zero
            for bloco in r.iter_content(BLOCO):
                f.write(bloco)
                recebidos += len(bloco)
        esperado = r.headers.get("Content-Length")
        if esperado is not None and recebidos < int(esperado):
            raise FalhaRede(f"incompleto: {recebidos} de {esperado} bytes")
        return 200


def baixar(sessao: requests.Session, url: str, parcial: Path) -> int:
    """Baixa url para o arquivo .part. Devolve 200 (gravado) ou 404 (nada gravado).

    Lista do que e aceitavel, nao do que e falha: qualquer outra resposta, erro de
    conexao ou download incompleto e repetido ate TENTATIVAS vezes e vira FalhaRede.
    Nao julga o conteudo: a pagina de erro com 200 e barrada pelo cabecalho.
    """
    parcial.parent.mkdir(parents=True, exist_ok=True)
    nome = url.rsplit("/", 1)[1]
    for tentativa in range(1, TENTATIVAS + 1):
        espera = ESPERA_BASE * 2 ** (tentativa - 1)
        try:
            return _baixar_uma_vez(sessao, url, parcial)
        except (requests.RequestException, FalhaRede) as e:
            parcial.unlink(missing_ok=True)
            motivo = type(e).__name__
            if isinstance(e, FalhaRede):
                motivo = str(e)
                if e.espera is not None:
                    espera = e.espera
            log.warning("tentativa %d/%d falhou: %s (%s)", tentativa, TENTATIVAS, nome, motivo)
            if espera > ESPERA_MAXIMA:
                # Insistir antes do prazo desrespeitaria o servidor; esperar travaria tudo.
                raise FalhaRede(f"{motivo}, espera pedida de {espera:.0f} s") from e
            if tentativa == TENTATIVAS:
                raise FalhaRede(motivo) from e
            time.sleep(espera)
    raise AssertionError("inalcancavel")
