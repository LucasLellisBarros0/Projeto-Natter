"""Ambiente de teste: sem credenciais, sem internet e sem S3 real."""
import importlib
import io
import logging
import os
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Antes de importar o codigo: load_dotenv nao sobrescreve variaveis ja definidas,
# entao o .env real nunca e usado nos testes.
os.environ.update({
    "AWS_ACCESS_KEY_ID": "ficticio",
    "AWS_SECRET_ACCESS_KEY": "ficticio",
    "AWS_DEFAULT_REGION": "us-east-1",
    "S3_BUCKET": "bucket-de-teste",
    "S3_PREFIX": "teste_comex/",
    "PG_URL": "postgresql+psycopg://x:x@localhost:1/x",
})

import boto3  # noqa: E402
import pytest  # noqa: E402
import requests  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402
from botocore.response import StreamingBody  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402

import config  # noqa: E402
import http_utils  # noqa: E402
import s3_utils  # noqa: E402

PHP = b"<?php\n/** Joomla */"


def csv_com(cabecalho: str) -> bytes:
    """CSV como o da fonte: nomes entre aspas e CRLF."""
    nomes = ";".join(f'"{c}"' for c in cabecalho.split(";"))
    return (nomes + "\r\n" + "1;2;3\r\n").encode()


class Site:
    """Servidor HTTP local. plano[nome] = lista de respostas, uma por pedido."""

    def __init__(self):
        self.plano, self.pedidos, self.padrao = {}, Counter(), {}
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                nome = self.path.rsplit("/", 1)[1]
                n = site.pedidos[nome]
                site.pedidos[nome] += 1
                fila = site.plano.get(nome, [{}])
                r = fila[min(n, len(fila) - 1)]   # a ultima resposta se repete
                if r.get("cai"):
                    self.connection.close()
                    return
                corpo = r.get("corpo", site.padrao.get(nome, csv_com(config.CABECALHO_FATO)))
                self.send_response(r.get("status", 200))
                self.send_header("Content-Length", str(len(corpo) + r.get("faltam", 0)))
                for k, v in r.get("headers", {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(corpo)

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.servidor.server_port}"
        threading.Thread(target=self.servidor.serve_forever, args=(0.02,), daemon=True).start()


class S3Falso:
    """Guarda os objetos em memoria; falha nas proximas `falhas` gravacoes."""

    def __init__(self):
        self.objetos, self.falhas, self.envios, self.corta = {}, 0, 0, False
        self.status_head = None
        self.espelho = None     # pasta local, para o DuckDB ler o "S3"
        self.morre_em = None    # nome de arquivo em que o processo e interrompido

    def gravar(self, key, dados):
        self.objetos[key] = dados
        if self.espelho:
            arq = self.espelho / key
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_bytes(dados)

    def get_object(self, Bucket, Key):
        assert Bucket == "bucket-de-teste"
        if Key not in self.objetos:
            raise ClientError({"Error": {"Code": "NoSuchKey"},
                               "ResponseMetadata": {"HTTPStatusCode": 404}}, "GetObject")
        dados = self.objetos[Key]
        return {"Body": StreamingBody(io.BytesIO(dados), len(dados))}

    def head_object(self, Bucket, Key):
        assert Bucket == "bucket-de-teste"
        if self.status_head or Key not in self.objetos:
            st = self.status_head or 404
            raise ClientError({"Error": {"Code": str(st)},
                               "ResponseMetadata": {"HTTPStatusCode": st}}, "HeadObject")
        return {"ContentLength": len(self.objetos[Key])}

    def upload_file(self, local, bucket, key):
        self.envios += 1
        if self.morre_em and key.endswith(self.morre_em):
            raise KeyboardInterrupt
        if self.falhas:
            self.falhas -= 1
            raise ClientError({"Error": {"Code": "SlowDown"},
                               "ResponseMetadata": {"HTTPStatusCode": 503}}, "PutObject")
        with open(local, "rb") as f:
            dados = f.read()
        self.gravar(key, dados[:-1] if self.corta else dados)


# Credencial de desenvolvimento do docker-compose, publica no repositorio.
SERVIDOR = "postgresql+psycopg://comex:comex@127.0.0.1:5433/"
BANCO_DE_TESTE = "comex_teste"


@pytest.fixture(scope="session")
def banco_de_teste():
    """URL do banco comex_teste (criado se faltar). Nunca usa o banco comex."""
    admin = create_engine(SERVIDOR + "comex", isolation_level="AUTOCOMMIT",
                          connect_args={"connect_timeout": 3})
    try:
        with admin.connect() as c:
            if not c.execute(text("SELECT 1 FROM pg_database WHERE datname = :b"),
                             {"b": BANCO_DE_TESTE}).scalar():
                c.execute(text(f"CREATE DATABASE {BANCO_DE_TESTE}"))
    except OperationalError:
        pytest.skip("PRECISA DO POSTGRESQL: container fora do ar; rode 'docker compose up -d'")
    finally:
        admin.dispose()
    return SERVIDOR + BANCO_DE_TESTE


@pytest.fixture
def site():
    s = Site()
    yield s
    s.servidor.shutdown()
    s.servidor.server_close()


@pytest.fixture
def s3(monkeypatch):
    def proibido(*a, **k):
        raise AssertionError("teste tentou usar o S3 real")
    falso = S3Falso()
    monkeypatch.setattr(boto3, "client", proibido)
    monkeypatch.setattr(s3_utils, "_cliente", lambda: falso)
    return falso


@pytest.fixture
def esperas(monkeypatch):
    """Registra os time.sleep em vez de esperar."""
    lista = []
    monkeypatch.setattr(http_utils.time, "sleep", lista.append)
    return lista


@pytest.fixture
def ambiente(site, s3, esperas, tmp_path, monkeypatch):
    """Config apontando para o servidor local, com anos 2023 a 2026 e so EXP."""
    monkeypatch.setattr(config, "BASE_MUN", site.url + "/mun")
    monkeypatch.setattr(config, "ANO_INICIAL", 2023)
    monkeypatch.setattr(config, "ANO_CORRENTE", 2026)
    monkeypatch.setattr(config, "FLUXOS", {"EXP": "exportacoes"})
    monkeypatch.setattr(config, "DIR_BRUTOS", tmp_path)
    monkeypatch.setattr(config, "DADOS_MESTRES", {
        nome: (site.url + "/tab", cab) for nome, (_, cab) in config.DADOS_MESTRES.items()})
    site.padrao = {nome: csv_com(cab) for nome, (_, cab) in config.DADOS_MESTRES.items()}
    return tmp_path


def _rodar(modulo, monkeypatch, caplog, *args):
    m = importlib.import_module(modulo)
    monkeypatch.setattr(m, "criar_sessao", requests.Session)
    monkeypatch.setattr(m, "configurar_log", lambda: None)
    caplog.set_level(logging.INFO)
    return m.main(*args)


@pytest.fixture
def rodar_01(ambiente, monkeypatch, caplog):
    return lambda *args: _rodar("01_captura_comercio", monkeypatch, caplog, *args)


@pytest.fixture
def rodar_02(ambiente, monkeypatch, caplog):
    return lambda: _rodar("02_captura_dados_mestres", monkeypatch, caplog)
