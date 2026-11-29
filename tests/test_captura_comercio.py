"""Regras do script 01, com servidor local e S3 falso."""
import importlib
import time
from email.utils import formatdate

import pytest

import config
import http_utils
from conftest import PHP

ANOS = (2023, 2024, 2025, 2026)


def nome(ano):
    return f"EXP_{ano}_MUN.csv"


def chave(ano):
    return f"teste_comex/bronze/exportacoes/{nome(ano)}"


def conferir_falha(ano, s3, caplog, ambiente):
    """Nao foi ao S3, os outros foram, e a falha se repete depois do resumo."""
    assert set(s3.objetos) == {chave(a) for a in ANOS if a != ano}
    depois = caplog.text[caplog.text.index("RESUMO"):]
    assert f"FALHA EXP {ano}" in depois
    assert not list(ambiente.rglob("*.part"))


def test_tudo_certo_preserva_o_arquivo(rodar_01, s3, site, caplog):
    assert rodar_01() == 0
    assert set(s3.objetos) == {chave(a) for a in ANOS}
    assert s3.objetos[chave(2023)].startswith(b'"CO_ANO";"CO_MES"')
    assert "4 baixados" in caplog.text


@pytest.mark.parametrize("resposta", [{"corpo": PHP}, {"status": 404, "corpo": b"x"}])
def test_ano_corrente_ainda_nao_disponivel(rodar_01, s3, site, caplog, resposta):
    site.plano[nome(2026)] = [resposta]
    assert rodar_01() == 0
    assert "ano 2026 ainda não disponível" in caplog.text
    assert "1 ainda não disponíveis, 0 falhas" in caplog.text
    assert chave(2026) not in s3.objetos
    assert site.pedidos[nome(2026)] == 1


@pytest.mark.parametrize("resposta", [
    {"corpo": PHP}, {"status": 404, "corpo": b"x"}, {"corpo": b'"CO_ANO";"CO_MES"\r\n'},
    {"corpo": b""}])
def test_ano_fechado_invalido_e_falha(rodar_01, s3, site, caplog, ambiente, resposta):
    site.plano[nome(2023)] = [resposta]
    assert rodar_01() == 1
    conferir_falha(2023, s3, caplog, ambiente)


@pytest.mark.parametrize("ano", [2023, 2026])
@pytest.mark.parametrize("resposta", [
    {"status": 403}, {"status": 429}, {"status": 400}, {"status": 410}, {"status": 418},
    {"status": 500}, {"status": 503}, {"status": 201}, {"status": 206},
    {"faltam": 50}, {"cai": True}], ids=str)
def test_qualquer_outra_resposta_e_falha(rodar_01, s3, site, caplog, ambiente, ano, resposta):
    # O corpo e um CSV valido: o que reprova e a resposta, nao o conteudo.
    site.plano[nome(ano)] = [resposta]
    assert rodar_01() == 1
    conferir_falha(ano, s3, caplog, ambiente)
    assert site.pedidos[nome(ano)] == 3
    assert "0 ainda não disponíveis, 1 falhas" in caplog.text


@pytest.mark.parametrize("ruim", [{"status": 503}, {"faltam": 50}, {"cai": True}, {"status": 429}],
                         ids=str)
def test_recupera_na_segunda_tentativa(rodar_01, s3, site, ruim):
    site.plano[nome(2024)] = [ruim, {}]
    assert rodar_01() == 0
    assert chave(2024) in s3.objetos
    assert site.pedidos[nome(2024)] == 2


def test_429_respeita_retry_after_em_segundos(rodar_01, site, esperas):
    site.plano[nome(2024)] = [{"status": 429, "headers": {"Retry-After": "7"}}, {}]
    assert rodar_01() == 0
    assert esperas == [7]


def test_429_respeita_retry_after_em_data(rodar_01, site, esperas):
    data = formatdate(time.time() + 40, usegmt=True)
    site.plano[nome(2024)] = [{"status": 429, "headers": {"Retry-After": data}}, {}]
    assert rodar_01() == 0
    assert len(esperas) == 1 and 30 <= esperas[0] <= 41


@pytest.mark.parametrize("headers", [{}, {"Retry-After": "abc"}, {"Retry-After": "-5"}])
def test_429_sem_retry_after_valido_usa_o_padrao(rodar_01, site, esperas, headers):
    site.plano[nome(2024)] = [{"status": 429, "headers": headers}, {}]
    assert rodar_01() == 0
    assert esperas == [http_utils.ESPERA_429]


def test_429_com_espera_longa_desiste_sem_insistir(rodar_01, s3, site, esperas, caplog, ambiente):
    site.plano[nome(2026)] = [{"status": 429, "headers": {"Retry-After": "3600"}}]
    assert rodar_01() == 1
    assert site.pedidos[nome(2026)] == 1 and esperas == []
    conferir_falha(2026, s3, caplog, ambiente)


def test_reexecucao_pula_fechados_e_rebaixa_os_dois_recentes(rodar_01, site, caplog):
    assert rodar_01() == 0
    site.pedidos.clear()
    caplog.clear()
    assert rodar_01() == 0
    assert "2 baixados, 2 pulados" in caplog.text
    assert set(site.pedidos) == {nome(2025), nome(2026)}


# --------------------------------------------------------------- --ano

@pytest.mark.parametrize("anos, baixados", [([2023], {2023, 2025, 2026}),
                                            ([2023, 2024], {2023, 2024, 2025, 2026}),
                                            ([2026], {2025, 2026})], ids=str)
def test_ano_forcado_e_baixado_alem_dos_recentes(rodar_01, s3, site, anos, baixados):
    assert rodar_01() == 0
    site.pedidos.clear()
    novo = s3.objetos[chave(2023)] + b"4;5;6\r\n"          # a fonte revisou 2023
    site.plano[nome(2023)] = [{"corpo": novo}]
    assert rodar_01(anos) == 0
    assert {a for a in ANOS if site.pedidos[nome(a)]} == baixados
    assert (s3.objetos[chave(2023)] == novo) == (2023 in anos)


@pytest.mark.parametrize("resposta", [{"corpo": PHP}, {"status": 404}, {"status": 503},
                                      {"faltam": 50}], ids=str)
def test_ano_forcado_que_falha_mantem_o_bronze(rodar_01, s3, site, caplog, resposta):
    assert rodar_01() == 0
    antes = dict(s3.objetos)
    site.plano[nome(2023)] = [resposta]
    caplog.clear()
    assert rodar_01([2023]) == 1
    assert s3.objetos == antes
    assert "FALHA EXP 2023" in caplog.text[caplog.text.index("RESUMO"):]


def test_ano_forcado_baixa_os_dois_fluxos(rodar_01, s3, site, monkeypatch):
    monkeypatch.setattr(config, "FLUXOS", {"EXP": "exportacoes", "IMP": "importacoes"})
    assert rodar_01() == 0
    site.pedidos.clear()
    assert rodar_01([2023]) == 0
    assert site.pedidos["EXP_2023_MUN.csv"] == site.pedidos["IMP_2023_MUN.csv"] == 1


def test_argumento_ano(ambiente):
    ler = importlib.import_module("01_captura_comercio").ler_anos
    assert ler([]) == [] and ler(["--ano", "2023", "2024"]) == [2023, 2024]
    assert ler(["--ano", "2026"]) == [2026]


@pytest.mark.parametrize("argv", [["--ano", "2022"], ["--ano", "2027"], ["--ano", "2023", "2027"],
                                  ["--ano", "abc"], ["--ano"]], ids=str)
def test_ano_invalido_para_antes_de_baixar(ambiente, site, argv):
    ler = importlib.import_module("01_captura_comercio").ler_anos
    with pytest.raises(SystemExit) as e:
        ler(argv)
    assert e.value.code == 2 and not site.pedidos


def test_ano_corrente_invalido_nao_apaga_o_que_ja_estava_no_bronze(rodar_01, s3, site):
    assert rodar_01() == 0
    antes = dict(s3.objetos)
    site.plano[nome(2026)] = [{"corpo": PHP}]
    site.pedidos.clear()
    assert rodar_01() == 0
    assert s3.objetos == antes


def test_envio_recupera_na_terceira_tentativa(rodar_01, s3):
    s3.falhas = 2
    assert rodar_01() == 0
    assert len(s3.objetos) == 4 and s3.envios == 6


def test_envio_que_persiste_em_falhar_e_falha(rodar_01, s3, caplog, ambiente):
    s3.falhas = 3   # esgota as tentativas do primeiro ano
    assert rodar_01() == 1
    conferir_falha(2023, s3, caplog, ambiente)
    assert "S3: SlowDown" in caplog.text


def test_tamanho_diferente_no_s3_e_falha(rodar_01, s3, caplog):
    s3.corta = True
    assert rodar_01() == 1
    assert "4 falhas" in caplog.text


def test_sem_permissao_no_head_nao_vira_arquivo_novo(rodar_01, s3, site, caplog):
    s3.status_head = 403
    assert rodar_01() == 1
    assert "FALHA EXP 2023: S3: 403" in caplog.text
    assert site.pedidos[nome(2023)] == 0
