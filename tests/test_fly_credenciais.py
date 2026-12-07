"""
Testes unitários e de integração para a gestão de credenciais do Portal FLY (Vivo).
"""
import os
import json
import pytest
from pathlib import Path
from fastapi.testclient import TestClient

from app.main import app
from bot.credenciais_fly import (
    obter_credenciais_fly,
    obter_info_credenciais_fly,
    salvar_credenciais_fly,
    ARQUIVO_FLY_CREDS,
)


@pytest.fixture(autouse=True)
def limpar_credenciais_temporarias(tmp_path, monkeypatch):
    """Garante isolamento de testes apontando VIGIA_FLY_CREDS_PATH para tmp_path."""
    teste_creds = tmp_path / "fly_credenciais_teste.json"
    monkeypatch.setattr("bot.credenciais_fly.ARQUIVO_FLY_CREDS", teste_creds)
    monkeypatch.setenv("FLY_USER", "usuario_env_default")
    monkeypatch.setenv("FLY_PASS", "senha_env_default")
    yield teste_creds
    if teste_creds.exists():
        teste_creds.unlink()


def test_obter_credenciais_fallback_env(limpar_credenciais_temporarias):
    u, s = obter_credenciais_fly()
    assert u == "usuario_env_default"
    assert s == "senha_env_default"

    info = obter_info_credenciais_fly()
    assert info["usuario"] == "usuario_env_default"
    assert info["senha_configurada"] is True
    assert info["fonte"] == "env"
    assert "senha" not in info  # NUNCA expor senha


def test_salvar_credenciais_atomico(limpar_credenciais_temporarias):
    info = salvar_credenciais_fly("81034935", "SenhaSecreta123!")
    assert info["usuario"] == "81034935"
    assert info["senha_configurada"] is True
    assert info["senha_tamanho"] == len("SenhaSecreta123!")
    assert info["fonte"] == "arquivo"
    assert "senha" not in info

    u, s = obter_credenciais_fly()
    assert u == "81034935"
    assert s == "SenhaSecreta123!"

    # Verifica arquivo salvo em disco
    assert limpar_credenciais_temporarias.exists()
    dados = json.loads(limpar_credenciais_temporarias.read_text(encoding="utf-8"))
    assert dados["usuario"] == "81034935"
    assert dados["senha"] == "SenhaSecreta123!"


def test_salvar_preserva_senha_se_vazia(limpar_credenciais_temporarias):
    salvar_credenciais_fly("81034935", "SenhaInicial!")
    # Agora atualiza só o usuário, deixando senha vazia
    info = salvar_credenciais_fly("novo_usuario", "")
    assert info["usuario"] == "novo_usuario"
    assert info["senha_configurada"] is True

    u, s = obter_credenciais_fly()
    assert u == "novo_usuario"
    assert s == "SenhaInicial!"  # Senha antiga preservada


def test_api_get_fly_credenciais_segura(limpar_credenciais_temporarias):
    client = TestClient(app)
    resp = client.get("/vigia/fly-credenciais")
    assert resp.status_code == 200
    dados = resp.json()
    assert "usuario" in dados
    assert "senha_configurada" in dados
    assert "senha" not in dados  # Segurança crítica: senha nunca devolvida


def test_api_post_fly_credenciais_sucesso(limpar_credenciais_temporarias):
    client = TestClient(app)
    resp = client.post("/vigia/fly-credenciais", json={"usuario": "admin_fly", "senha": "NovaSenha999*"})
    assert resp.status_code == 200
    dados = resp.json()
    assert dados["status"] == "SUCESSO"
    assert dados["usuario"] == "admin_fly"
    assert dados["senha_configurada"] is True
    assert "senha" not in dados

    u, s = obter_credenciais_fly()
    assert u == "admin_fly"
    assert s == "NovaSenha999*"


def test_api_post_fly_credenciais_validacao(limpar_credenciais_temporarias):
    client = TestClient(app)
    resp = client.post("/vigia/fly-credenciais", json={"usuario": ""})
    assert resp.status_code == 422
