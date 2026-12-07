"""
Módulo de Integração Sytex para download automático de PPI (Projeto Executivo).
Utiliza o CLI sytex autenticado no computador e descompacta arquivos via 7-Zip.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Dict, Any, Optional, List

NOME_TAREFA = "PPI"
NOME_DOCUMENTO = "PPI"

SETE_ZIP_PADRAO = [
    r"C:\Program Files\7-Zip\7z.exe",
    r"C:\Program Files (x86)\7-Zip\7z.exe",
]

SYTEX_PADRAO = [
    os.path.expanduser(r"~\.local\bin\sytex.exe"),
    os.path.expanduser(r"~\.local\bin\sytex"),
]


class ErroSytex(Exception):
    pass


def normalizar(texto: str) -> str:
    """Minúsculas, sem acento e sem espaços nas pontas, para comparar nomes."""
    texto = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in texto if not unicodedata.combining(c)).strip().lower()


def obter_executavel_sytex() -> Optional[str]:
    """Localiza o binário do sytex: SYTEX_EXE (.env), PATH ou os locais padrão de instalação."""
    if os.environ.get("SYTEX_EXE") and os.path.isfile(os.environ["SYTEX_EXE"]):
        return os.environ["SYTEX_EXE"]
    exe = shutil.which("sytex")
    if exe:
        return exe
    for caminho in SYTEX_PADRAO:
        if os.path.isfile(caminho):
            return caminho
    return None


def sytex(*args) -> Any:
    """Executa o CLI do Sytex e devolve o JSON da resposta."""
    exe = obter_executavel_sytex()
    if not exe:
        raise ErroSytex("CLI 'sytex' não encontrado no PATH nem em ~/.local/bin.")
    for tentativa in range(3):
        proc = subprocess.run(
            [exe, *args, "--output", "json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # Saída vazia com erro: o sytex.exe estava sendo trocado (sytex update); visto em 23/10/2026 no MSCMP009_B
        if proc.returncode == 0 or proc.stdout.strip() or proc.stderr.strip():
            break
        time.sleep(5)
    try:
        dados = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        raise ErroSytex(f"Resposta inválida do Sytex: {proc.stdout[:300]} {proc.stderr[:300]}")
    if proc.returncode != 0 or (isinstance(dados, dict) and "error" in dados):
        erro = dados.get("error", {}) if isinstance(dados, dict) else {}
        raise ErroSytex(erro.get("message") or proc.stderr.strip()
                        or f"O Sytex CLI saiu com código {proc.returncode} sem mensagem (atualizando ou sem login?).")
    return dados


def buscar_sites(codigo: str) -> List[Dict[str, Any]]:
    """Busca sites (candidatos) cujo código ou nome corresponde ao informado."""
    termo = codigo.strip().upper()
    termo_base = re.sub(r"[_-][A-Z]$", "", termo)

    dados = sytex("sites", "search", "--query", termo_base)
    resultados = dados.get("results", [])
    if not resultados and termo != termo_base:
        dados = sytex("sites", "search", "--query", termo)
        resultados = dados.get("results", [])

    # 1. Correspondência exata por código (testando termo_base e termo)
    por_codigo = [r for r in resultados if (r.get("code") or "").upper() in (termo, termo_base)]
    if por_codigo:
        return por_codigo
    # 2. Correspondência exata por nome (ex: BACTI -> BABRR002 ou SN-SRRSI9)
    por_nome = [r for r in resultados if (r.get("name") or "").upper() in (termo, termo_base)]
    if por_nome:
        return por_nome
    # 3. Correspondência parcial se não houver exata
    return [
        r for r in resultados
        if termo_base in (r.get("code") or "").upper() or termo_base in (r.get("name") or "").upper()
    ]


def buscar_tarefas_ppi(ids_sites: List[str]) -> List[Dict[str, Any]]:
    filtros = ["tasks", "list", "--sites", ",".join(ids_sites), "--fields", "id,code,name,status.name,sites,_web_url,finish_date,_when_last_edit"]
    dados = sytex(*filtros, "--limit", "100")
    tarefas = dados.get("results", [])
    if (dados.get("count") or 0) > len(tarefas):
        dados = sytex(*filtros, "--all")
        if isinstance(dados, dict) and dados.get("spilled_to"):
            with open(dados["spilled_to"], encoding="utf-8") as f:
                dados = json.load(f)
        tarefas = dados.get("results", []) if isinstance(dados, dict) else dados
    return [t for t in tarefas if normalizar(t.get("name")) == normalizar(NOME_TAREFA)]


def ordenar_mais_recente_completada(tarefas: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Ordena as tarefas PPI: primeiro as Completed, da conclusão mais recente para a mais antiga;
    depois as não concluídas (Open, On hold...), da última edição mais recente para a mais antiga.
    """
    def chave(t):
        completada = normalizar((t.get("status") or {}).get("name")) == "completed"
        data = (t.get("finish_date") if completada else t.get("_when_last_edit")) or ""
        # finish_date pode vir só com o dia: a última edição desempata conclusões no mesmo dia
        return (completada, str(data).replace("T", " "), str(t.get("_when_last_edit") or ""))
    return sorted(tarefas, key=chave, reverse=True)


def documento_ppi(id_tarefa: str) -> Optional[Dict[str, Any]]:
    dados = sytex(
        "task-documents", "list", "--task", str(id_tarefa), "--limit", "100",
        "--fields", "_doc_req__name,document.id,document.code,document.name,document.status.name",
    )
    for td in dados.get("results", []):
        doc = td.get("document")
        nome = td.get("_doc_req__name") or (doc or {}).get("name")
        if doc and normalizar(nome) == normalizar(NOME_DOCUMENTO):
            return doc
    return None


def candidato_da_tarefa(tarefa: Dict[str, Any], ids_sites: List[str]):
    for s in tarefa.get("sites") or []:
        if isinstance(s, dict) and str(s.get("id")) in ids_sites:
            return s.get("code_suffix") or "", str(s.get("id"))
    return "", ""


def achar_7zip() -> Optional[str]:
    exe = shutil.which("7z")
    if exe:
        return exe
    for caminho in SETE_ZIP_PADRAO:
        if os.path.isfile(caminho):
            return caminho
    return None


def extrair(arquivo: str, pasta_saida: str) -> List[str]:
    """Extrai .rar/.zip/.7z com o 7-Zip ou unar e devolve a lista de PDFs extraídos."""
    os.makedirs(pasta_saida, exist_ok=True)
    sucesso = False
    erro_msg = ""
    unar_exe = shutil.which("unar")

    # 1. Tenta unar primeiro se for .rar (suporte a RAR5 no Linux)
    if unar_exe and arquivo.lower().endswith(".rar"):
        proc = subprocess.run([unar_exe, "-f", "-o", pasta_saida, arquivo], capture_output=True, text=True, errors="replace")
        if proc.returncode == 0:
            sucesso = True
        else:
            erro_msg = proc.stderr.strip() or proc.stdout.strip()[-300:]

    # 2. Tenta 7-Zip se unar não foi usado ou se não era .rar
    if not sucesso:
        exe = achar_7zip()
        if exe:
            proc = subprocess.run(
                [exe, "x", "-y", f"-o{pasta_saida}", arquivo],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode == 0:
                sucesso = True
            else:
                erro_msg = proc.stderr.strip() or proc.stdout.strip()[-300:]

    # 3. Fallback para unar se 7z falhou
    if not sucesso and unar_exe:
        proc = subprocess.run([unar_exe, "-f", "-o", pasta_saida, arquivo], capture_output=True, text=True, errors="replace")
        if proc.returncode == 0:
            sucesso = True
        else:
            erro_msg = proc.stderr.strip() or proc.stdout.strip()[-300:]

    if not sucesso:
        raise RuntimeError(f"Falha ao extrair ({arquivo}): {erro_msg or 'Nenhum descompactador disponível'}")

    pdfs = []
    for raiz, _, arquivos in os.walk(pasta_saida):
        for a in arquivos:
            if a.lower().endswith(".pdf"):
                caminho = os.path.abspath(os.path.join(raiz, a))
                if os.path.getsize(caminho) > 0:
                    pdfs.append(caminho)
    return sorted(pdfs)


def normalizar_codigo_site(codigo: str) -> str:
    """
    Prepara o código Winity para a busca no Sytex:
    - remove a letra do candidato (MSRTD010_B -> MSRTD010); o candidato do e-mail não é usado,
      vale sempre a tarefa PPI completada mais recente;
    - o código Winity tem 8 caracteres (5 letras + 3 dígitos): se vier com menos dígitos,
      completa com zeros (MTNVM05 -> MTNVM005).
    Códigos em outro formato (ex.: ID TIM SN-SRRSI9) passam sem alteração.
    """
    codigo = re.sub(r"[_-][A-Z]$", "", (codigo or "").strip().upper())
    curto = re.fullmatch(r"([A-Z]{5})(\d{1,2})", codigo)
    if curto:
        codigo = curto.group(1) + curto.group(2).zfill(3)
    return codigo


def baixar_ppi(codigo_site: str, candidato: Optional[str] = None, destino: Optional[str] = None, extrair_arquivo: bool = True, apenas_mais_recente: bool = True) -> Dict[str, Any]:
    """
    Localiza e baixa o PPI de um site no Sytex.
    Por padrão baixa só o PPI da tarefa Completed concluída mais recentemente
    (apenas_mais_recente=False baixa de todas as tarefas PPI, como antes).
    Retorna um dicionário estruturado com os dados do arquivo e a lista de PDFs extraídos.
    """
    codigo_site = normalizar_codigo_site(codigo_site)
    candidato = (candidato or "").strip().upper() or None

    destino = os.path.abspath(destino or os.path.join("ppi", codigo_site))
    resultado = {"ok": False, "site": codigo_site, "candidato_pedido": candidato, "ppis": [], "avisos": []}

    sites = buscar_sites(codigo_site)
    if not sites:
        resultado["erro"] = f"Site {codigo_site} não encontrado no Sytex."
        return resultado
    ids_sites = [str(s["id"]) for s in sites]
    resultado["nome_site"] = sites[0].get("name")

    tarefas = buscar_tarefas_ppi(ids_sites)
    if not tarefas:
        resultado["erro"] = f"Nenhuma tarefa '{NOME_TAREFA}' encontrada para o site {codigo_site}."
        return resultado

    # Ordem: Completed com conclusão mais recente primeiro; depois as não concluídas.
    # Com apenas_mais_recente, para no primeiro PPI baixado (se a mais recente não tiver arquivo, tenta a próxima).
    for tarefa in ordenar_mais_recente_completada(tarefas):
        if apenas_mais_recente and resultado["ppis"]:
            break
        letra, id_site = candidato_da_tarefa(tarefa, ids_sites)
        if candidato and letra.upper() != candidato:
            continue
        item = {
            "candidato": letra,
            "site_id": id_site,
            "tarefa": tarefa.get("code"),
            "status_tarefa": (tarefa.get("status") or {}).get("name"),
            "link_tarefa": tarefa.get("_web_url"),
            "conclusao_tarefa": tarefa.get("finish_date"),
        }
        doc = documento_ppi(tarefa["id"])
        if not doc:
            resultado["avisos"].append(f"{tarefa.get('code')} (candidato {letra}): tarefa sem documento PPI.")
            continue
        item["documento"] = doc.get("code")
        item["status_documento"] = (doc.get("status") or {}).get("name")

        pasta = os.path.join(destino, letra) if not candidato and letra else destino
        os.makedirs(pasta, exist_ok=True)
        try:
            baixado = sytex("file-documents", "download", str(doc["id"]), "--to", pasta)
        except ErroSytex as e:
            resultado["avisos"].append(f"{tarefa.get('code')} (candidato {letra}): PPI sem arquivo ({e}).")
            continue
        item["arquivo"] = os.path.abspath(baixado.get("path") or os.path.join(pasta, baixado.get("filename", "")))
        item["tamanho_bytes"] = baixado.get("size_bytes")

        if extrair_arquivo:
            if item["arquivo"].lower().endswith(".pdf"):
                item["pdfs"] = [item["arquivo"]]
            else:
                try:
                    nome_base = os.path.splitext(os.path.basename(item["arquivo"]))[0]
                    item["pdfs"] = extrair(item["arquivo"], os.path.join(pasta, nome_base))
                except RuntimeError as e:
                    resultado["avisos"].append(str(e))
        if normalizar(item["status_tarefa"]) != "completed":
            resultado["avisos"].append(f"{tarefa.get('code')} (candidato {letra}): PPI de tarefa NÃO concluída (status {item['status_tarefa']}).")
        resultado["ppis"].append(item)

    if not resultado["ppis"]:
        quem = f" (candidato {candidato})" if candidato else ""
        resultado["erro"] = f"Nenhum PPI com arquivo encontrado para {codigo_site}{quem}."
    resultado["ok"] = bool(resultado["ppis"])
    return resultado


def main():
    parser = argparse.ArgumentParser(description="Baixa o PPI de um site no Sytex.")
    parser.add_argument("site", help="Código do site no Sytex (ID Winity), ex.: BABRR002")
    parser.add_argument("--candidato", help="Letra do candidato (A, B, C...). Sem ela, considera todos os candidatos.")
    parser.add_argument("--destino", help="Pasta onde salvar. Padrão: ./ppi/<SITE>")
    parser.add_argument("--extrair", action="store_true", default=True, help="Extrai .rar/.zip com 7-Zip e lista os PDFs.")
    parser.add_argument("--todos", action="store_true", help="Baixa o PPI de todas as tarefas PPI (padrão: só a Completed mais recente).")
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        resultado = baixar_ppi(args.site, args.candidato, args.destino, args.extrair, apenas_mais_recente=not args.todos)
    except ErroSytex as e:
        print(json.dumps({"ok": False, "site": args.site, "erro": str(e)}, ensure_ascii=False, indent=2))
        sys.exit(2)
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    sys.exit(0 if resultado["ok"] else 1)


if __name__ == "__main__":
    main()
