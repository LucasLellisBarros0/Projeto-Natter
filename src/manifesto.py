"""Publicacao e conferencia de uma camada com manifesto.

O _manifesto.json e enviado por ultimo, so quando todos os arquivos ja subiram
(mesmo principio do _SUCCESS do Spark/Hadoop). Um envio interrompido deixa o
manifesto antigo descrevendo arquivos que mudaram: os hashes nao batem, e quem for
ler a camada para antes de usar versoes misturadas.
"""
import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import duckdb

import config
import s3_utils
from duck import um
from s3_utils import ObjetoInexistente

log = logging.getLogger("manifesto")

NOME = "_manifesto.json"


class ManifestoInvalido(Exception):
    """A camada no S3 nao corresponde ao manifesto."""


def _sha256_local(arquivo: Path) -> str:
    h = hashlib.sha256()
    with open(arquivo, "rb") as f:
        while bloco := f.read(1024 * 1024):
            h.update(bloco)
    return h.hexdigest()


def publicar(con, camada: str, pasta: Path, nomes: tuple[str, ...]) -> None:
    """PUBLISH: renomeia os .part ja auditados, envia todos e, por ultimo, o manifesto."""
    agora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    arquivos = []
    for nome in nomes:
        destino = pasta / f"{nome}.parquet"
        (pasta / f"{nome}.parquet.part").replace(destino)
        arquivos.append({
            "nome": destino.name,
            "sha256": _sha256_local(destino),
            "linhas": um(con, f"SELECT count(*) FROM read_parquet('{destino.as_posix()}')"),
            "executado_em": agora,
        })
    for item in arquivos:
        key = s3_utils.chave(camada, item["nome"])
        s3_utils.enviar(pasta / item["nome"], key)
        log.info("publicado: %s (%d linhas)", key, item["linhas"])

    local = pasta / NOME
    local.write_text(json.dumps({"camada": camada, "arquivos": arquivos}, indent=2,
                                ensure_ascii=False), encoding="utf-8")
    s3_utils.enviar(local, s3_utils.chave(camada, NOME))
    log.info("manifesto publicado: camada %s consistente", camada)


def conferir(con, camada: str, nomes: tuple[str, ...]) -> None:
    """Confere hash e linhas do que esta no S3. Levanta ManifestoInvalido com tudo o que achou."""
    instrucao = f"rode de novo o script que grava a camada {camada}"
    try:
        manifesto = json.loads(s3_utils.ler(s3_utils.chave(camada, NOME)))
        itens = {a["nome"]: (a["sha256"], a["linhas"]) for a in manifesto["arquivos"]}
    except ObjetoInexistente:
        raise ManifestoInvalido(f"{camada}/{NOME} não existe; {instrucao}") from None
    except (ValueError, KeyError, TypeError):
        raise ManifestoInvalido(f"{camada}/{NOME} ilegível; {instrucao}") from None

    problemas = []
    esperados = {f"{n}.parquet" for n in nomes}
    if set(itens) != esperados:
        problemas.append(f"arquivos do manifesto diferem do esperado: "
                         f"{sorted(set(itens) ^ esperados)}")
    for nome in sorted(esperados & set(itens)):
        sha256, total = itens[nome]
        try:
            if s3_utils.sha256(s3_utils.chave(camada, nome)) != sha256:
                problemas.append(f"{nome}: SHA-256 difere do manifesto")
                continue
            n = um(con, f"SELECT count(*) FROM read_parquet('{config.LAKE}{camada}/{nome}')")
            if n != total:
                problemas.append(f"{nome}: {n} linhas, manifesto diz {total}")
        except ObjetoInexistente:
            problemas.append(f"{nome}: não existe no S3")
        except duckdb.Error as e:
            problemas.append(f"{nome}: ilegível ({type(e).__name__})")
    if problemas:
        raise ManifestoInvalido(f"camada {camada} inconsistente (envio interrompido?): "
                                f"{'; '.join(problemas)}; {instrucao}")
    log.info("camada %s confere com o manifesto (%d arquivos)", camada, len(nomes))
