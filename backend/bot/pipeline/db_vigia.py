"""
Módulo de Banco de Dados SQLite para o Vigia n8n & Painel Web.
Armazena histórico de e-mails, rastreamento de sites na esteira e logs de eventos.
"""
import os
import sqlite3
import json
from pathlib import Path
from datetime import datetime
from typing import Optional, List, Dict, Any

DB_PATH = Path(os.environ.get("VIGIA_DB_PATH", "/data/db/historico_vigia.db"))


def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db():
    conn = get_connection()
    try:
        cur = conn.cursor()
        # 1. Tabela de E-mails
        cur.execute("""
        CREATE TABLE IF NOT EXISTS emails_triagem (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            internet_message_id TEXT UNIQUE,
            conversation_id TEXT,
            remetente TEXT,
            assunto TEXT,
            data_envio TEXT,
            operadora TEXT,
            site_id TEXT,
            id_winity TEXT,
            status_email TEXT,
            decisao_triagem TEXT,
            pasta_criada TEXT,
            motivo_descarte TEXT,
            data_criacao DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """)

        # 2. Tabela de Sites na Esteira
        cur.execute("""
        CREATE TABLE IF NOT EXISTS sites_esteira (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id TEXT,
            id_winity TEXT,
            operadora TEXT,
            pasta_atual TEXT,
            etapa_esteira TEXT, -- '01_Entrada', '02_Pendencias', '03_Pronto_para_Envio', '04_Concluidos'
            estagio_fly TEXT,
            pronto_docusign INTEGER DEFAULT 0,
            marcadores TEXT, -- JSON com lista de arquivos marcadores
            situacao TEXT,
            dados_energia TEXT, -- JSON com dados de energia
            ultima_atualizacao DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(site_id, operadora)
        );
        """)

        # 3. Tabela de Eventos / Log
        cur.execute("""
        CREATE TABLE IF NOT EXISTS eventos_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id TEXT,
            operadora TEXT,
            etapa TEXT,
            tipo_evento TEXT, -- 'INFO', 'AVISO', 'ERRO', 'SUCESSO'
            descricao TEXT,
            detalhes_json TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """)
        conn.commit()
    finally:
        conn.close()


def obter_email_processado(internet_message_id: str) -> Optional[Dict[str, Any]]:
    msg_id = (internet_message_id or "").strip()
    if not msg_id:
        return None
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM emails_triagem WHERE internet_message_id = ?",
            (msg_id,),
        )
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def email_ja_processado(internet_message_id: str) -> bool:
    return obter_email_processado(internet_message_id) is not None


def marcar_email_reprocessavel(internet_message_id: str) -> None:
    msg_id = (internet_message_id or "").strip()
    if not msg_id:
        return
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE emails_triagem SET decisao_triagem = 'LIBERADO_REPROCESSO' WHERE internet_message_id = ?",
            (msg_id,),
        )
        conn.commit()
    finally:
        conn.close()


def remover_email_processado(internet_message_id: str) -> None:
    marcar_email_reprocessavel(internet_message_id)


def listar_emails_processados(limite: int = 500) -> List[Dict[str, Any]]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
        SELECT internet_message_id, decisao_triagem, pasta_criada
        FROM emails_triagem
        WHERE internet_message_id IS NOT NULL AND internet_message_id != ''
        ORDER BY id DESC
        LIMIT ?
        """, (limite,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def registrar_email(dados: Dict[str, Any]) -> int:
    msg_id = (dados.get("internet_message_id") or "").strip() or None
    payload = {
        "internet_message_id": msg_id,
        "conversation_id": dados.get("conversation_id") or "",
        "remetente": dados.get("remetente") or "",
        "assunto": dados.get("assunto") or "",
        "data_envio": dados.get("data_envio") or "",
        "operadora": dados.get("operadora") or "",
        "site_id": dados.get("site_id") or "",
        "id_winity": dados.get("id_winity") or "",
        "status_email": dados.get("status_email") or "",
        "decisao_triagem": dados.get("decisao_triagem") or "",
        "pasta_criada": dados.get("pasta_criada"),
        "motivo_descarte": dados.get("motivo_descarte"),
    }
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO emails_triagem (
            internet_message_id, conversation_id, remetente, assunto, data_envio,
            operadora, site_id, id_winity, status_email, decisao_triagem, pasta_criada, motivo_descarte
        ) VALUES (
            :internet_message_id, :conversation_id, :remetente, :assunto, :data_envio,
            :operadora, :site_id, :id_winity, :status_email, :decisao_triagem, :pasta_criada, :motivo_descarte
        )
        ON CONFLICT(internet_message_id) DO UPDATE SET
            conversation_id = excluded.conversation_id,
            remetente = excluded.remetente,
            assunto = excluded.assunto,
            data_envio = excluded.data_envio,
            operadora = excluded.operadora,
            site_id = excluded.site_id,
            id_winity = excluded.id_winity,
            status_email = excluded.status_email,
            decisao_triagem = excluded.decisao_triagem,
            pasta_criada = excluded.pasta_criada,
            motivo_descarte = excluded.motivo_descarte
        """, payload)
        conn.commit()
        return cur.lastrowid or 0
    finally:
        conn.close()


def registrar_evento(site_id: str, operadora: str, etapa: str, tipo: str, descricao: str, detalhes: Optional[dict] = None):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO eventos_log (site_id, operadora, etapa, tipo_evento, descricao, detalhes_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """, (site_id, operadora, etapa, tipo, descricao, json.dumps(detalhes or {}, ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()


def atualizar_site_esteira(site_id: str, operadora: str, **kwargs):
    conn = get_connection()
    try:
        cur = conn.cursor()
        agora = datetime.now().isoformat()
        if "marcadores" in kwargs and isinstance(kwargs["marcadores"], (list, tuple)):
            kwargs["marcadores"] = json.dumps(list(kwargs["marcadores"]), ensure_ascii=False)
        cur.execute("SELECT id FROM sites_esteira WHERE site_id = ? AND operadora = ?", (site_id, operadora))
        existe = cur.fetchone()
        if existe:
            campos = [f"{k} = :{k}" for k in kwargs.keys()]
            campos.append("ultima_atualizacao = :agora")
            params = {**kwargs, "site_id": site_id, "operadora": operadora, "agora": agora, "ultima_atualizacao": agora}
            cur.execute(f"UPDATE sites_esteira SET {', '.join(campos)} WHERE site_id = :site_id AND operadora = :operadora", params)
        else:
            cols = ["site_id", "operadora", "ultima_atualizacao"] + list(kwargs.keys())
            placeholders = [f":{c}" for c in cols]
            params = {**kwargs, "site_id": site_id, "operadora": operadora, "agora": agora, "ultima_atualizacao": agora}
            cur.execute(f"INSERT INTO sites_esteira ({', '.join(cols)}) VALUES ({', '.join(placeholders)})", params)
        conn.commit()
    finally:
        conn.close()


def obter_historico_tabela(limite: int = 200) -> List[Dict[str, Any]]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
        SELECT 
            id,
            data_criacao,
            operadora,
            site_id,
            id_winity,
            assunto,
            remetente,
            status_email,
            decisao_triagem,
            pasta_criada,
            motivo_descarte
        FROM emails_triagem
        ORDER BY id DESC
        LIMIT ?
        """, (limite,))
        rows = [dict(r) for r in cur.fetchall()]
        return rows
    finally:
        conn.close()


def obter_metricas() -> Dict[str, Any]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT count(*) FROM emails_triagem")
        total_emails = cur.fetchone()[0]
        
        cur.execute("SELECT operadora, count(*) FROM emails_triagem GROUP BY operadora")
        por_operadora = dict(cur.fetchall())
        
        cur.execute("SELECT etapa_esteira, count(*) FROM sites_esteira GROUP BY etapa_esteira")
        por_etapa = dict(cur.fetchall())
        
        return {
            "total_emails": total_emails,
            "por_operadora": por_operadora,
            "por_etapa": por_etapa
        }
    finally:
        conn.close()
