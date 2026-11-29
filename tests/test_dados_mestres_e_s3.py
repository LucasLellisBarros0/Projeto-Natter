"""Regras do script 02 e protecao do prefixo no S3."""
import pytest

import config
import s3_utils
from conftest import PHP


def test_captura_os_cinco_arquivos(rodar_02, s3, caplog):
    assert rodar_02() == 0
    assert set(s3.objetos) == {f"teste_comex/bronze/dados_mestres/{n}" for n in (
        "NCM_SH.csv", "PAIS.csv", "UF_MUN.csv",
        "EXP_TOTAIS_CONFERENCIA_MUN.csv", "IMP_TOTAIS_CONFERENCIA_MUN.csv")}


def test_sempre_baixa_de_novo(rodar_02, site):
    assert rodar_02() == 0
    assert rodar_02() == 0
    assert set(site.pedidos.values()) == {2}


@pytest.mark.parametrize("resposta", [
    {"corpo": PHP}, {"status": 404, "corpo": b"x"}, {"status": 403}, {"faltam": 9}], ids=str)
@pytest.mark.parametrize("nome", ["PAIS.csv", "NCM_SH.csv", "IMP_TOTAIS_CONFERENCIA_MUN.csv"])
def test_qualquer_problema_e_falha_e_preserva_o_bronze(rodar_02, s3, site, caplog, nome, resposta):
    assert rodar_02() == 0
    antes = dict(s3.objetos)
    site.plano[nome] = [resposta]
    caplog.clear()
    assert rodar_02() == 1
    assert s3.objetos == antes
    assert "4 baixados" in caplog.text
    assert f"FALHA {nome}" in caplog.text[caplog.text.index("RESUMO"):]
    assert "ainda não disponível (" not in caplog.text


def test_cabecalho_de_outro_arquivo_e_recusado(rodar_02, s3, site):
    site.plano["PAIS.csv"] = [{"corpo": site.padrao["UF_MUN.csv"]}]
    assert rodar_02() == 1
    assert "teste_comex/bronze/dados_mestres/PAIS.csv" not in s3.objetos


@pytest.mark.parametrize("partes", [("../x.csv",), ("/x",), ("a//b",), ("",), (), ("a", "..", "b")])
def test_chave_nao_sai_do_prefixo(partes):
    with pytest.raises(ValueError):
        s3_utils.chave(*partes)


def test_operacoes_recusam_chave_de_outro_prefixo(s3, tmp_path):
    with pytest.raises(ValueError):
        s3_utils.existe("outra-pessoa_comex/x.csv")
    arq = tmp_path / "x.csv"
    arq.write_bytes(b"x")
    with pytest.raises(ValueError):
        s3_utils.enviar(arq, "outra-pessoa_comex/x.csv")
    assert s3.objetos == {}


def test_usa_configuracao_ficticia():
    assert config.S3_PREFIX == "teste_comex/" and config.S3_BUCKET == "bucket-de-teste"
