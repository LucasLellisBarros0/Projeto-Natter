"""Manifesto: so uma camada publicada por inteiro passa na conferencia."""
import hashlib
import json

import duckdb
import pytest

import duck
import manifesto
import s3_utils
from manifesto import ManifestoInvalido
from test_silver import bronze, fato, rodar, silver  # noqa: F401  (fixtures)

PREFIXO = "teste_comex/silver/"
MANIFESTO = PREFIXO + "_manifesto.json"


def conferir():
    manifesto.conferir(duck.preparar(duckdb.connect()), "silver", silver.PARQUETS)


def mudar_fonte(bronze):  # noqa: F811
    """Uma nova versao do bronze, que muda fatos e cadastros."""
    for fluxo in ("EXP", "IMP"):
        bronze.fatos[fluxo, 2024].append(fato(2024, "05", "1201", "160", "MT", "5107925", 9, 9))
    bronze.pais.append('"249";"840";"USA";"Estados Unidos";"United States";"E"')
    bronze.mun.append('"4106902";"CURITIBA";"Curitiba";"PR"')
    from test_silver import ncm
    bronze.ncm.append(ncm("100590", "Milho", "Milho"))


def test_publicacao_completa_confere(rodar, s3):  # noqa: F811
    assert rodar() == 0
    conferir()
    itens = json.loads(s3.objetos[MANIFESTO])["arquivos"]
    assert [a["nome"] for a in itens] == [f"{n}.parquet" for n in silver.PARQUETS]
    for a in itens:
        assert a["sha256"] == hashlib.sha256(s3.objetos[PREFIXO + a["nome"]]).hexdigest()
        assert a["executado_em"].endswith("+00:00")
    assert {a["nome"]: a["linhas"] for a in itens} == {
        "exportacoes.parquet": 4, "importacoes.parquet": 4, "sh4.parquet": 2,
        "paises.parquet": 2, "municipios.parquet": 2}


def test_manifesto_e_o_ultimo_envio(rodar, s3, monkeypatch):  # noqa: F811
    ordem = []
    original = s3_utils.enviar
    monkeypatch.setattr(s3_utils, "enviar", lambda l, k: (ordem.append(k), original(l, k)))
    assert rodar() == 0
    assert ordem[-1] == MANIFESTO and len(ordem) == 6


@pytest.mark.parametrize("nome", ["importacoes.parquet", "sh4.parquet", "municipios.parquet",
                                  "_manifesto.json"])
@pytest.mark.parametrize("como", ["processo morre", "rede falha"])
def test_envio_interrompido_e_detectado_e_rodar_de_novo_resolve(
        bronze, rodar, s3, monkeypatch, nome, como):  # noqa: F811
    assert rodar() == 0
    mudar_fonte(bronze)
    if como == "processo morre":
        s3.morre_em = nome
        with pytest.raises(KeyboardInterrupt):
            rodar()
        s3.morre_em = None
    else:
        original = s3.upload_file

        def falha(local, bucket, key):
            if key.endswith(nome):
                s3.falhas = 1
            return original(local, bucket, key)
        with monkeypatch.context() as m:
            m.setattr(s3, "upload_file", falha)
            assert rodar() == 1
    with pytest.raises(ManifestoInvalido, match="inconsistente.*exportacoes.parquet: SHA-256"):
        conferir()
    assert rodar() == 0
    conferir()


def test_interrompido_antes_do_primeiro_envio_mantem_a_versao_anterior(
        bronze, rodar, s3):  # noqa: F811
    assert rodar() == 0
    antes = dict(s3.objetos)
    mudar_fonte(bronze)
    s3.morre_em = "exportacoes.parquet"
    with pytest.raises(KeyboardInterrupt):
        rodar()
    assert s3.objetos == antes
    conferir()


def test_primeira_publicacao_interrompida_fica_sem_manifesto(rodar, s3):  # noqa: F811
    s3.morre_em = "paises.parquet"
    with pytest.raises(KeyboardInterrupt):
        rodar()
    with pytest.raises(ManifestoInvalido, match="não existe"):
        conferir()


def test_um_byte_alterado_e_detectado(rodar, s3):  # noqa: F811
    assert rodar() == 0
    k = PREFIXO + "paises.parquet"
    d = s3.objetos[k]
    s3.gravar(k, d[:10] + bytes([d[10] ^ 1]) + d[11:])
    with pytest.raises(ManifestoInvalido, match="paises.parquet: SHA-256"):
        conferir()


def test_arquivo_ausente_e_detectado(rodar, s3):  # noqa: F811
    assert rodar() == 0
    del s3.objetos[PREFIXO + "sh4.parquet"]
    with pytest.raises(ManifestoInvalido, match="sh4.parquet: não existe"):
        conferir()


def alterar(s3, funcao):
    m = json.loads(s3.objetos[MANIFESTO])
    funcao(m)
    s3.gravar(MANIFESTO, json.dumps(m).encode())


def test_numero_de_linhas_diferente_e_detectado(rodar, s3):  # noqa: F811
    assert rodar() == 0
    alterar(s3, lambda m: m["arquivos"][0].update(linhas=999))
    with pytest.raises(ManifestoInvalido, match="4 linhas, manifesto diz 999"):
        conferir()


def test_manifesto_sem_um_arquivo_e_recusado(rodar, s3):  # noqa: F811
    assert rodar() == 0
    alterar(s3, lambda m: m["arquivos"].pop())
    with pytest.raises(ManifestoInvalido, match="diferem do esperado"):
        conferir()


@pytest.mark.parametrize("conteudo", [b"", b"{", b"[]", b"{}", b'{"arquivos": [{}]}',
                                      b'{"arquivos": null}', b"\xff\xfe"])
def test_manifesto_ilegivel_e_recusado(rodar, s3, conteudo):  # noqa: F811
    assert rodar() == 0
    s3.gravar(MANIFESTO, conteudo)
    with pytest.raises(ManifestoInvalido, match="ilegível"):
        conferir()


def test_mostra_todos_os_problemas_de_uma_vez(rodar, s3):  # noqa: F811
    assert rodar() == 0
    s3.gravar(PREFIXO + "paises.parquet", b"x")
    s3.gravar(PREFIXO + "municipios.parquet", b"y")
    with pytest.raises(ManifestoInvalido, match="municipios.parquet.*paises.parquet"):
        conferir()
