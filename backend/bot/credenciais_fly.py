"""
Gestão centralizada e persistente das credenciais do Portal FLY (Vivo).

Permite consultar e atualizar usuário/senha em tempo de execução via API/Painel Web,
com persistência em arquivo JSON (/data/db/fly_credenciais.json) e fallback
automático para variáveis de ambiente (FLY_USER / FLY_PASS).
"""
import os
import sys
import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Tuple, Optional, Dict, Any

DIR_DB = Path(os.environ.get("VIGIA_DIR_DB", "/data/db"))
ARQUIVO_FLY_CREDS = Path(os.environ.get("VIGIA_FLY_CREDS_PATH", str(DIR_DB / "fly_credenciais.json")))
ARQUIVO_FLY_STORAGE_STATE = Path(os.environ.get("VIGIA_FLY_STATE_PATH", str(DIR_DB / "fly_storage_state.json")))
ARQUIVO_FLY_AUTH_BLOQUEIO = Path(os.environ.get("VIGIA_FLY_BLOQUEIO_PATH", str(DIR_DB / "fly_auth_bloqueio.json")))

_CREDS_LOCK = threading.Lock()


def _escrever_json_seguro(caminho: Path, dados: Dict[str, Any]) -> None:
    """Escreve JSON de forma atômica com permissão 0600 em POSIX."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = caminho.with_suffix(f".tmp.{threading.get_ident()}")
    try:
        tmp_path.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
        if os.name == "posix":
            try:
                os.chmod(tmp_path, 0o600)
            except Exception:
                pass
        os.replace(str(tmp_path), str(caminho))
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass
        raise


def obter_bloqueio_auth_fly() -> Optional[Dict[str, Any]]:
    """Retorna o registro de bloqueio por credencial inválida do FLY, ou None se liberado."""
    with _CREDS_LOCK:
        if not ARQUIVO_FLY_AUTH_BLOQUEIO.exists():
            return None
        try:
            dados = json.loads(ARQUIVO_FLY_AUTH_BLOQUEIO.read_text(encoding="utf-8"))
            if isinstance(dados, dict) and dados.get("bloqueado"):
                return dados
        except Exception:
            return None
        return None


def marcar_bloqueio_auth_fly(motivo: str) -> Dict[str, Any]:
    """Persiste trava de autenticação do FLY até atualização da senha em Configurações."""
    dados = {
        "bloqueado": True,
        "motivo": str(motivo or "Credenciais inválidas ou senha expirada no Keycloak.")[:400],
        "bloqueado_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
    }
    with _CREDS_LOCK:
        _escrever_json_seguro(ARQUIVO_FLY_AUTH_BLOQUEIO, dados)
    return dados


def limpar_bloqueio_auth_fly() -> None:
    """Remove a trava de autenticação do FLY."""
    with _CREDS_LOCK:
        ARQUIVO_FLY_AUTH_BLOQUEIO.unlink(missing_ok=True)


def obter_storage_state_fly() -> Optional[str]:
    """Retorna o caminho do storage_state do FLY se existir e for JSON válido."""
    with _CREDS_LOCK:
        if not ARQUIVO_FLY_STORAGE_STATE.exists():
            return None
        try:
            dados = json.loads(ARQUIVO_FLY_STORAGE_STATE.read_text(encoding="utf-8"))
            if isinstance(dados, dict) and "cookies" in dados:
                return str(ARQUIVO_FLY_STORAGE_STATE)
        except Exception:
            pass
        return None


def salvar_storage_state_fly(context) -> None:
    """Persiste cookies/storage do contexto Playwright de forma atômica com chmod 600."""
    with _CREDS_LOCK:
        ARQUIVO_FLY_STORAGE_STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = ARQUIVO_FLY_STORAGE_STATE.with_suffix(f".tmp.{threading.get_ident()}")
        try:
            context.storage_state(path=str(tmp_path))
            if os.name == "posix":
                try:
                    os.chmod(tmp_path, 0o600)
                except Exception:
                    pass
            os.replace(str(tmp_path), str(ARQUIVO_FLY_STORAGE_STATE))
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass


def limpar_storage_state_fly() -> None:
    """Apaga o storage_state salvo do FLY (ex.: troca de senha/usuário ou falha de auth)."""
    with _CREDS_LOCK:
        ARQUIVO_FLY_STORAGE_STATE.unlink(missing_ok=True)


def obter_credenciais_fly() -> Tuple[str, str]:
    """Retorna (usuario, senha) ativos do FLY.

    Precedência:
    1. Arquivo persistente (/data/db/fly_credenciais.json)
    2. Variáveis de ambiente (FLY_USER, FLY_PASS)
    """
    with _CREDS_LOCK:
        if ARQUIVO_FLY_CREDS.exists():
            try:
                dados = json.loads(ARQUIVO_FLY_CREDS.read_text(encoding="utf-8"))
                u = str(dados.get("usuario") or "").strip()
                s = str(dados.get("senha") or "").strip()
                if u and s:
                    return u, s
                # Se só um estiver preenchido no arquivo, completa com env
                env_u = str(os.environ.get("FLY_USER") or "").strip()
                env_s = str(os.environ.get("FLY_PASS") or "").strip()
                return u or env_u, s or env_s
            except Exception as e:
                sys.stderr.write(f"[CREDS-FLY] Erro ao ler {ARQUIVO_FLY_CREDS}: {e}\n")

        # Fallback para ambiente
        u = str(os.environ.get("FLY_USER") or "").strip()
        s = str(os.environ.get("FLY_PASS") or "").strip()
        return u, s


def obter_info_credenciais_fly() -> Dict[str, Any]:
    """Retorna metadados seguros sobre as credenciais do FLY.
    NUNCA expõe a senha em texto puro."""
    with _CREDS_LOCK:
        usuario = ""
        tem_senha = False
        tamanho_senha = 0
        fonte = "nenhuma"
        atualizado_em = None

        if ARQUIVO_FLY_CREDS.exists():
            try:
                dados = json.loads(ARQUIVO_FLY_CREDS.read_text(encoding="utf-8"))
                usuario = str(dados.get("usuario") or "").strip()
                senha = str(dados.get("senha") or "").strip()
                if senha:
                    tem_senha = True
                    tamanho_senha = len(senha)
                atualizado_em = dados.get("atualizado_em")
                if usuario or tem_senha:
                    fonte = "arquivo"
            except Exception as e:
                sys.stderr.write(f"[CREDS-FLY] Erro ao obter info de {ARQUIVO_FLY_CREDS}: {e}\n")

        if not usuario:
            usuario = str(os.environ.get("FLY_USER") or "").strip()
            if usuario and fonte == "nenhuma":
                fonte = "env"

        if not tem_senha:
            env_s = str(os.environ.get("FLY_PASS") or "").strip()
            if env_s:
                tem_senha = True
                tamanho_senha = len(env_s)
                if fonte == "nenhuma":
                    fonte = "env"

        return {
            "usuario": usuario,
            "senha_configurada": tem_senha,
            "senha_tamanho": tamanho_senha,
            "fonte": fonte,
            "atualizado_em": atualizado_em,
        }


def salvar_credenciais_fly(usuario: str, senha: Optional[str] = None) -> Dict[str, Any]:
    """Salva de forma atômica usuário e senha em ARQUIVO_FLY_CREDS.

    Se `senha` for vazia ou None, preserva a senha atualmente configurada (no arquivo ou no env).
    Atualiza também as variáveis de ambiente em tempo de execução para os.environ.
    Garante permissão 600 em sistemas Unix/Linux.
    Retorna obter_info_credenciais_fly().
    """
    usuario_limpo = str(usuario or "").strip()
    senha_limpa = str(senha or "").strip() if senha is not None else ""

    with _CREDS_LOCK:
        u_atual, s_atual = "", ""
        if ARQUIVO_FLY_CREDS.exists():
            try:
                dados_atuais = json.loads(ARQUIVO_FLY_CREDS.read_text(encoding="utf-8"))
                u_atual = str(dados_atuais.get("usuario") or "").strip()
                s_atual = str(dados_atuais.get("senha") or "").strip()
            except Exception:
                pass

        if not s_atual:
            s_atual = str(os.environ.get("FLY_PASS") or "").strip()
        if not u_atual:
            u_atual = str(os.environ.get("FLY_USER") or "").strip()

        # Se não digitou usuário, mantém o atual
        final_user = usuario_limpo or u_atual
        # Se não digitou senha, mantém a atual
        final_pass = senha_limpa or s_atual

        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        dados_salvar = {
            "usuario": final_user,
            "senha": final_pass,
            "atualizado_em": agora,
            "atualizado_por": "painel_web",
        }

        _escrever_json_seguro(ARQUIVO_FLY_CREDS, dados_salvar)

        if senha_limpa or (final_user and u_atual and final_user != u_atual):
            for arq in (ARQUIVO_FLY_STORAGE_STATE, ARQUIVO_FLY_AUTH_BLOQUEIO if senha_limpa else None):
                if arq is not None and arq.exists():
                    try:
                        arq.unlink()
                    except Exception:
                        pass

        # Sincroniza ambiente em memória
        if final_user:
            os.environ["FLY_USER"] = final_user
        if final_pass:
            os.environ["FLY_PASS"] = final_pass

    return obter_info_credenciais_fly()
