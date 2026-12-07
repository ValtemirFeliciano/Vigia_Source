"""
Testes unitários para o formatador de datas e conversão robusta de formatos.
"""
from datetime import datetime
from bot.pipeline.vigia_worker_core import formatar_data_hora, converter_para_datetime


def test_converter_formato_brasileiro():
    # Caso real relatado pelo usuário: 30/10/2026 00:00
    dt = converter_para_datetime("30/10/2026 00:00")
    assert dt is not None
    assert dt.year == 2026
    assert dt.month == 10
    assert dt.day == 30
    assert dt.hour == 0
    assert dt.minute == 0

    assert formatar_data_hora(iso_str="30/10/2026 00:00") == "30/10/2026 00:00"
    assert formatar_data_hora(iso_str="30/10/2026 21:09:45") == "30/10/2026 21:09"
    assert formatar_data_hora(iso_str="30/10/2026") == "30/10/2026 00:00"


def test_converter_formato_iso():
    dt = converter_para_datetime("2026-10-30T14:33:42Z")
    assert dt is not None
    assert dt.year == 2026
    assert dt.month == 10
    assert dt.day == 30
    assert dt.hour == 14
    assert dt.minute == 33

    assert formatar_data_hora(iso_str="2026-10-30T14:33:42Z") == "30/10/2026 14:33"
    assert formatar_data_hora(iso_str="2026-10-30 14:33:42") == "30/10/2026 14:33"
    assert formatar_data_hora(iso_str="2026-10-30") == "30/10/2026 00:00"


def test_timestamp_epoch():
    # 2026-11-12 ~ timestamp
    ts = 1794490000.0
    res = formatar_data_hora(ts=ts)
    assert "/" in res
    assert ":" in res


def test_casos_nulos_e_vazios():
    assert formatar_data_hora(None, "") == "-"
    assert formatar_data_hora(None, "-") == "-"
    assert formatar_data_hora(None, None) == "-"
    assert converter_para_datetime("") is None
    assert converter_para_datetime("-") is None
