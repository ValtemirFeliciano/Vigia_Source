# -*- coding: utf-8 -*-
"""
Testes unitários da funcionalidade 'Energia de responsabilidade do cliente' (09/11/2026).
Cobre regras de negócio do FLY, Gatekeeper, Retomada Vivo e Endpoint FastAPI.
"""
import json
import shutil
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest
from fastapi.testclient import TestClient

from bot.models import DecisaoEnergia, TipoEnergia
from bot.integrations.fly_api.fluxo import montar_corpo_liberacao_rfi
from bot.integrations.fly_api.cliente import FlyApi
from bot.pipeline import retomada_vivo as rv
from bot.pipeline.gatekeeper import validar_pasta_site


def test_corpo_do_fly_com_nenhum_e_campos_vazios():
    corpo = montar_corpo_liberacao_rfi(DecisaoEnergia(tipo=TipoEnergia.NENHUM), "30/10/2026")
    assert corpo["tipoEnergiaInstalada"] == "NENHUM"
    assert corpo["liberacaoRfi"] is True
    assert corpo["confirmaAnexoRelatorioFotografico"] is True
    assert corpo["dataRfi"].startswith("2026-10-30")
    for campo in ("unidadeConsumidora", "medidor", "concessionaria", "cedenteEnergia"):
        assert corpo[campo] is None


def test_corpo_bate_com_registro_real_msinp():
    """Liberação RFI salva no MSINP (GET /sci/api/v1/liberacaoRfi/342814):
    O FLY grava NENHUM e omite UC, medidor, concessionária e cedente."""
    gravado = {
        "id": 154941,
        "liberacaoRfi": True,
        "dataRfi": "2026-10-30T03:00:00Z",
        "confirmaAnexoRelatorioFotografico": True,
        "tipoEnergiaInstalada": "NENHUM"
    }
    corpo = montar_corpo_liberacao_rfi(DecisaoEnergia(tipo=TipoEnergia.NENHUM), "30/10/2026")
    assert FlyApi.diferencas_liberacao(corpo, gravado) == {}


def test_gatekeeper_sem_template_bloqueia_e_com_marcador_libera_nenhum(tmp_path):
    p = tmp_path / "30_10_2026_MSSDR001_A_MSINP"
    p.mkdir()
    (p / "RELATÓRIO DE RFI_MSSDR001_ID VIVO_MSINP.pdf").write_bytes(b"%PDF-1.4\n")
    (p / "metadados.json").write_text(json.dumps({"operadora": "VIVO", "site_id": "MSINP"}), encoding="utf-8")

    # Sem template: inválido
    res1 = validar_pasta_site(p)
    assert res1.valido is False
    assert "Falta anexo do template de energia" in res1.motivo_bloqueio

    # Com marcador de responsabilidade cliente: liberado com TipoEnergia.NENHUM
    rv.marcar_responsabilidade_cliente(p, "operador_teste")
    res2 = validar_pasta_site(p)
    assert res2.valido is True
    assert res2.decisao_energia.tipo == TipoEnergia.NENHUM
    assert res2.template_path is None
    assert res2.data_rfi == "30/10/2026"
    assert res2.id_operadora == "MSINP"


def test_marcador_cliente_tem_precedencia_sobre_template(tmp_path):
    p = tmp_path / "30_10_2026_MSSDR001_A_MSINP"
    p.mkdir()
    (p / "RELATÓRIO DE RFI_MSSDR001_ID VIVO_MSINP.pdf").write_bytes(b"%PDF-1.4\n")
    (p / "Template.xlsx").write_bytes(b"PK\x03\x04")
    rv.marcar_responsabilidade_cliente(p)
    res = validar_pasta_site(p)
    assert res.valido is True
    assert res.decisao_energia.tipo == TipoEnergia.NENHUM


def test_retomada_vivo_leva_pasta_marcada_sem_template(tmp_path):
    dir2 = tmp_path / "02_Pendencias"
    dir2.mkdir()
    p = dir2 / "30_10_2026_MSSDR001_A_MSINP"
    p.mkdir()
    (p / "RELATÓRIO DE RFI_MSSDR001_ID VIVO_MSINP.pdf").write_bytes(b"%PDF-1.4\n")
    (p / "metadados.json").write_text(json.dumps({"operadora": "VIVO"}), encoding="utf-8")

    assert rv.pastas_com_template(dir2) == []
    rv.marcar_responsabilidade_cliente(p)
    assert rv.espera_template(p) is True
    assert rv.pastas_com_template(dir2) == [p]


def test_marcador_cliente_nao_libera_tim_nem_bloqueio_proprio(tmp_path):
    dir2 = tmp_path / "02_Pendencias"
    dir2.mkdir()

    # Caso 1: TIM
    p_tim = dir2 / "30_10_2026_TIM001_SN-TIM1"
    p_tim.mkdir()
    (p_tim / "metadados.json").write_text(json.dumps({"operadora": "TIM"}), encoding="utf-8")
    rv.marcar_responsabilidade_cliente(p_tim)
    assert rv.espera_template(p_tim) is False

    # Caso 2: Vivo com outro bloqueio (.sem_frente_no_fly.txt)
    p_frente = dir2 / "30_10_2026_MSSDR001_A_MSINP2"
    p_frente.mkdir()
    (p_frente / "metadados.json").write_text(json.dumps({"operadora": "VIVO"}), encoding="utf-8")
    (p_frente / ".sem_frente_no_fly.txt").write_text("bloqueio", encoding="utf-8")
    rv.marcar_responsabilidade_cliente(p_frente)
    assert rv.espera_template(p_frente) is False


def test_endpoint_energia_responsabilidade_cliente(tmp_path, monkeypatch):
    """Testa o endpoint FastAPI /vigia/energia-responsabilidade-cliente."""
    import os
    import app.main as app_main
    from bot.pipeline import vigia_worker_core as vwc

    fila_root = tmp_path / "fila_processamento"
    d_ent = fila_root / "01_Entrada"
    d_pen = fila_root / "02_Pendencias"
    d_pro = fila_root / "03_Pronto_para_Envio"
    d_con = fila_root / "04_Concluidos"
    for d in (d_ent, d_pen, d_pro, d_con):
        d.mkdir(parents=True)

    monkeypatch.setattr(vwc, "FILA_ROOT", fila_root)
    monkeypatch.setattr(vwc, "DIR_ENTRADA", d_ent)
    monkeypatch.setattr(vwc, "DIR_PENDENCIAS", d_pen)
    monkeypatch.setattr(vwc, "DIR_PRONTO", d_pro)
    monkeypatch.setattr(vwc, "DIR_CONCLUIDOS", d_con)
    monkeypatch.setattr(vwc, "FILAS_ORDENADAS", [(d_con, "04_Concluidos"), (d_pro, "03_Pronto_para_Envio"), (d_pen, "02_Pendencias"), (d_ent, "01_Entrada")])
    monkeypatch.setattr(app_main, "FILA_ROOT", fila_root)
    monkeypatch.setattr(app_main, "DIR_ENTRADA", d_ent)
    monkeypatch.setattr(app_main, "DIR_PENDENCIAS", d_pen)

    # Cria pasta Vivo com pendência de template em 02_Pendencias
    nome_pasta = "30_10_2026_MSSDR001_A_MSINP"
    p_site = d_pen / nome_pasta
    p_site.mkdir()
    (p_site / "RELATÓRIO DE RFI_MSSDR001_ID VIVO_MSINP.pdf").write_bytes(b"%PDF-1.4\n")
    (p_site / ".sem_template_energia.txt").write_text("Falta template", encoding="utf-8")
    (p_site / ".aguardando_template.txt").write_text("assinatura", encoding="utf-8")
    (p_site / "metadados.json").write_text(json.dumps({"operadora": "VIVO", "site_id": "MSINP"}), encoding="utf-8")

    fly_disparado = []
    monkeypatch.setattr(app_main, "_disparar_fly_background", lambda p: fly_disparado.append(p.name))

    client = TestClient(app_main.app)
    resp = client.post("/vigia/energia-responsabilidade-cliente", json={"pasta_nome": nome_pasta, "usuario": "tester"})

    assert resp.status_code == 200
    dados = resp.json()
    assert dados["status"] == "SANADO"

    # Confirma que a pasta saiu de 02 e foi para 01
    assert not p_site.exists()
    p_entrada = d_ent / nome_pasta
    assert p_entrada.exists()
    assert (p_entrada / rv.MARCADOR_CLIENTE).exists()
    assert not (p_entrada / ".sem_template_energia.txt").exists()
    assert not (p_entrada / ".aguardando_template.txt").exists()
    assert fly_disparado == [nome_pasta]


def test_msinp_ciclo_completo_aceitar_site_e_elaborar_kit(tmp_path, monkeypatch):
    """Simulação completa do ciclo do MSINP solicitada pelo usuário:
    02_Pendencias (energia cliente) -> 01_Entrada -> FLY (detecta Aceitar Site / POS)
    -> 03_Pronto_para_Envio (bloqueado sem RFI) -> FLY (Elaborar Kit / anexo baixado) -> Liberado para DocuSign!"""
    import app.main as app_main
    from bot.pipeline import vigia_worker_core as vwc
    from contextlib import contextmanager

    fila_root = tmp_path / "fila_processamento"
    d_ent = fila_root / "01_Entrada"
    d_pen = fila_root / "02_Pendencias"
    d_pro = fila_root / "03_Pronto_para_Envio"
    d_con = fila_root / "04_Concluidos"
    for d in (d_ent, d_pen, d_pro, d_con):
        d.mkdir(parents=True)

    monkeypatch.setattr(vwc, "FILA_ROOT", fila_root)
    monkeypatch.setattr(vwc, "DIR_ENTRADA", d_ent)
    monkeypatch.setattr(vwc, "DIR_PENDENCIAS", d_pen)
    monkeypatch.setattr(vwc, "DIR_PRONTO", d_pro)
    monkeypatch.setattr(vwc, "DIR_CONCLUIDOS", d_con)
    monkeypatch.setattr(vwc, "FILAS_ORDENADAS", [(d_con, "04_Concluidos"), (d_pro, "03_Pronto_para_Envio"), (d_pen, "02_Pendencias"), (d_ent, "01_Entrada")])
    monkeypatch.setattr(app_main, "FILA_ROOT", fila_root)
    monkeypatch.setattr(app_main, "DIR_ENTRADA", d_ent)
    monkeypatch.setattr(app_main, "DIR_PENDENCIAS", d_pen)
    monkeypatch.setattr(app_main, "DIR_PRONTO", d_pro)

    app_main.db.init_db()

    nome_pasta = "30_10_2026_MSSDR001_A_MSINP"
    p_site = d_pen / nome_pasta
    p_site.mkdir()
    (p_site / "RELATÓRIO DE RFI_MSSDR001_ID VIVO_MSINP.pdf").write_bytes(b"%PDF-1.4\n")
    (p_site / ".sem_template_energia.txt").write_text("Falta template", encoding="utf-8")
    (p_site / ".aguardando_template.txt").write_text("aguardando", encoding="utf-8")
    (p_site / "metadados.json").write_text(json.dumps({"operadora": "VIVO", "site_id": "MSINP", "id_winity": "MSSDR001_A"}), encoding="utf-8")

    # 1. Operador marca responsabilidade do cliente
    monkeypatch.setattr(app_main, "_disparar_fly_background", lambda p: None)
    client = TestClient(app_main.app)
    r1 = client.post("/vigia/energia-responsabilidade-cliente", json={"pasta_nome": nome_pasta})
    assert r1.status_code == 200
    p_ent_pasta = d_ent / nome_pasta
    assert p_ent_pasta.exists()
    assert (p_ent_pasta / rv.MARCADOR_CLIENTE).exists()

    # 2. Executa FLY quando o processo já está em 'Aceitar Site'
    mock_api = MagicMock()
    mock_api.localizar.return_value = ("MSINP", [{
        "workflowId": "siteNovoSharingWorkflow",
        "taskName": "Aceitar Site",
        "status": "em andamento",
        "id": 342814,
        "processInstanceId": "proc_msinp_123"
    }])
    mock_api.anexos.return_value = []
    mock_api.liberacao_rfi.return_value = {"liberacaoRfi": True}

    @contextmanager
    def mock_sessao(headless=True):
        yield mock_api

    monkeypatch.setattr(app_main, "sessao_fly_docker", mock_sessao)

    r2 = app_main.executar_fly_site(app_main.ExecutarFlyRequest(pasta_site=str(p_ent_pasta)))
    assert r2["status"] == "POS_LIBERAR_RFI"
    assert r2["estagio"] == "Aceitar Site"

    # Confirma que foi para 03_Pronto_para_Envio com os marcadores de kit e sem RFI
    p_pro_pasta = d_pro / nome_pasta
    assert p_pro_pasta.exists()
    assert (p_pro_pasta / app_main.MARCADOR_KIT).exists()
    assert (p_pro_pasta / app_main.MARCADOR_SEM_RFI).exists()
    # Sem o RFI da Vivo, DocuSign está travado
    assert not app_main.pasta_apta_docusign(p_pro_pasta)

    # 3. O processo avança no FLY para 'Elaborar Kit' e o RFI é disponibilizado nos anexos
    mock_api.localizar.return_value = ("MSINP", [{
        "workflowId": "siteNovoSharingWorkflow",
        "taskName": "Elaborar Kit",
        "status": "em andamento",
        "id": 342814,
        "processInstanceId": "proc_msinp_123"
    }])

    def mock_garantir_rfi(api, proc_id, pasta, site_id):
        (pasta / "MSSDR001_A_MSINP_RFI_V001.pdf").write_bytes(b"%PDF-1.4\nconteudo")
        return True

    monkeypatch.setattr(app_main, "garantir_rfi", mock_garantir_rfi)

    # Executa conferência do Elaborar Kit
    r3 = app_main.conferir_elaborar_kit()
    assert nome_pasta in r3["liberados"]

    # Marcadores removidos, liberado_kit gravado e RFI presente
    assert not (p_pro_pasta / app_main.MARCADOR_KIT).exists()
    assert not (p_pro_pasta / app_main.MARCADOR_SEM_RFI).exists()
    assert (p_pro_pasta / app_main.LIBERADO_KIT).exists()
    assert (p_pro_pasta / "MSSDR001_A_MSINP_RFI_V001.pdf").exists()

    # Agora a pasta está 100% apta para envio no DocuSign!
    assert app_main.pasta_apta_docusign(p_pro_pasta)

