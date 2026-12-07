"""Lote de sites do servidor (senjo) com as MESMAS regras dos lotes locais (FLY_Lote/VIVO e FLY_Lote/TIM).

Para cada site da lista (ID Winity + ID operadora):
  1. procura os e-mails de RFI na caixa (assunto com o código Winity base ou o ID da operadora, todas as pastas);
  2. escolhe a SUBMISSÃO mais recente (sem RE/RES/ENC/FW/FWD/[EXTERNO]/RETIFICANDO); sem submissão, o e-mail mais
     recente com template (Vivo) ou com anexo (TIM);
  3. completa com anexos de outros e-mails da mesma conversa o que faltar
     (Vivo: template de energia e relatório de RFI; TIM: [NDD] e PPI);
  4. monta a pasta `{dd_mm_aaaa}_{ID Winity}_{ID operadora}` (data = envio do especialista) com metadados completos:
     Vivo em 01_Entrada (pasta em 02 volta para 01; 01/03 reaproveita); TIM em 03_Pronto_para_Envio (01/02 vão para 03);
     site já em 04_Concluidos é pulado;
  5. TIM (etapa ppi/ndd): PPI anexado, senão Sytex (candidato da planilha ou o concluído mais recente; COLLO nunca
     consulta o Sytex) e NDD Forge conforme a configuração (manual / conferência / autônomo).
A lista manda: os IDs e a operadora da lista valem sobre os do e-mail.
FLY e DocuSign NÃO são chamados aqui: o main.py do worker dispara as funções que já existem (FLY em background,
DocuSign automático conforme o "Modo DocuSign" do painel e as travas do run_docusign.py).

Sem dependência de FastAPI, Outlook ou do main.py: testável localmente (tests/test_lote_servidor.py).
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Callable, Dict, List, Optional, Protocol, Tuple

from bot.pipeline.email_parser import EmailRFIParser

# --------------------------------------------------------------------------- regras de assunto/arquivo
RE_RESPOSTA = re.compile(r"^\s*(\[EXTERNO\]\s*)?(RE|RES|ENC|FW|FWD|RESPOSTA|REPLY|RETIFICANDO)\s*:", re.IGNORECASE)
IGNORAR_ASSUNTO = ("CONCLUÍDO:", "CONCLUIDO:", "COMPLETED:", "CARTA_COMPARTILHAMENTO", "CARTA DE COMPARTILHAMENTO",
                   "DOCUSIGN", "VISUALIZOU", "RECIBO DE ENTREGA", "RESPOSTA AUTOMÁTICA", "AUTOMATIC REPLY")
# E-mail de outra operadora do mesmo código Winity fica de fora, a não ser que cite o ID da lista
RE_OUTRA_DE_VIVO = re.compile(r"(?<![A-Z])CLARO(?![A-Z])|ID[\s_\-]*TIM(?![A-Z])|_TIM_")
RE_OUTRA_DE_TIM = re.compile(r"(?<![A-Z])CLARO(?![A-Z])|ID[\s_\-]*VIVO(?![A-Z])")
RE_COLLO = re.compile(r"(?<![A-Z])COLL?O\d*(?![A-Z])")
RE_PPI = re.compile(r"(?<![A-Z])PPI(?![A-Z])|PROJETO EXECUTIVO")
IMAGENS = (".png", ".jpg", ".jpeg", ".gif", ".bmp")
TERMOS_IMAGEM_ASSINATURA = ("image00", "signature", "logo", "banner", "assinatura", "outlook")
MARCADOR_SEM_NDD = ".sem_ndd_docusign_bloqueado.txt"
MARCADORES_PENDENCIA_TEMPLATE = (".aguardando_template.txt", ".sem_template_energia.txt", ".pendencia_gatekeeper.txt")
ETAPAS = ("01_Entrada", "02_Pendencias", "03_Pronto_para_Envio", "04_Concluidos")


@dataclass
class SiteLote:
    id_winity: str
    id_operadora: str
    operadora: str  # VIVO | TIM
    base: str = ""
    candidato: str = ""
    collo: bool = False


@dataclass
class EmailLote:
    id: str
    assunto: str
    recebido: Optional[datetime]
    conversa: str = ""
    remetente: str = ""
    anexos: List[Tuple[str, int, bool]] = field(default_factory=list)  # (nome, tamanho, inline)


@dataclass
class AnexoLote:
    nome: str
    conteudo: bytes


@dataclass
class ResultadoLote:
    site: SiteLote
    status: str = ""
    pasta: Optional[Path] = None
    etapa: str = ""
    avisos: List[str] = field(default_factory=list)
    email: str = ""
    anexos_salvos: List[str] = field(default_factory=list)
    ndd: str = ""

    def resumo(self) -> dict:
        return {"id_winity": self.site.id_winity, "id_operadora": self.site.id_operadora, "operadora": self.site.operadora,
                "status": self.status, "etapa": self.etapa, "pasta": self.pasta.name if self.pasta else "",
                "email": self.email, "anexos_salvos": self.anexos_salvos, "ndd": self.ndd, "avisos": self.avisos}


class FonteEmails(Protocol):
    def buscar(self, termos: List[str]) -> List[EmailLote]: ...
    def baixar_anexos(self, email: EmailLote, nomes: List[str]) -> List[AnexoLote]: ...


# --------------------------------------------------------------------------- funções puras
def base_winity(codigo: str) -> str:
    """Código sem letra do candidato e sem COLLO: MSRTD010_B -> MSRTD010; PRLND003_COLLO1 -> PRLND003."""
    return re.sub(r"_?(COL{1,2}O\d*)(_[A-Z])?$|_[A-Z]$", "", codigo or "")


def normalizar_site(id_winity: str, id_operadora: str, operadora: str) -> SiteLote:
    original = (id_winity or "").strip().upper()
    w = EmailRFIParser.extrair_id_winity_assunto(original) or original  # MGRVR001COLLO1 -> MGRVR001_COLLO1, MTNVM05 -> MTNVM005
    letra = re.search(r"_([A-Z])$", original)
    if letra and not w.endswith(letra.group(0)):  # o extrator perde a letra em CECRX002COLLO_A: a lista manda
        w = f"{w}{letra.group(0)}"
    op = (operadora or "VIVO").strip().upper()
    m = re.search(r"_([A-Z])$", w)
    return SiteLote(id_winity=w, id_operadora=(id_operadora or "").strip().upper(), operadora=op,
                    base=base_winity(w), candidato=m.group(1) if m else "", collo=bool(RE_COLLO.search(w)))


def eh_resposta(assunto: str) -> bool:
    return bool(RE_RESPOSTA.match(assunto or ""))


def eh_template(nome: str) -> bool:
    return EmailRFIParser.eh_template_energia(nome or "")


def eh_relatorio_rfi(nome: str) -> bool:
    n = (nome or "").upper()
    return n.endswith(".PDF") and "RFI" in n


def eh_ndd(nome: str) -> bool:
    return (nome or "").upper().startswith("[NDD]")


def eh_ppi(nome: str) -> bool:
    n = (nome or "").upper()
    return n.endswith((".PDF", ".ZIP", ".RAR", ".7Z")) and bool(RE_PPI.search(n))


def eh_imagem_assinatura(nome: str, tamanho: int = 0, inline: bool = False) -> bool:
    n = (nome or "").lower()
    if not n.endswith(IMAGENS):
        return False
    return inline or tamanho < 15 * 1024 or any(t in n for t in TERMOS_IMAGEM_ASSINATURA)


def email_do_site(email: EmailLote, site: SiteLote) -> bool:
    """É e-mail de RFI deste site (assunto com o código base ou o ID da operadora) e não é notificação nem outra operadora."""
    a = (email.assunto or "").upper()
    if "RFI" not in a or any(t in a for t in IGNORAR_ASSUNTO):
        return False
    if site.base not in a and site.id_operadora not in a:
        return False
    outra = RE_OUTRA_DE_VIVO if site.operadora == "VIVO" else RE_OUTRA_DE_TIM
    return not (outra.search(a) and site.id_operadora not in a)


def _nomes(email: EmailLote) -> List[str]:
    return [n for n, tam, inl in email.anexos if not eh_imagem_assinatura(n, tam, inl)]


def escolher_email(emails: List[EmailLote], site: SiteLote) -> Tuple[Optional[EmailLote], List[str]]:
    """Submissão mais recente; sem ela, o mais recente com template (Vivo) ou com anexo (TIM)."""
    ordenados = sorted(emails, key=lambda e: e.recebido or datetime.min, reverse=True)
    submissoes = [e for e in ordenados if not eh_resposta(e.assunto)]
    if submissoes:
        return submissoes[0], []
    if site.operadora == "VIVO":
        alternativos = [e for e in ordenados if any(eh_template(n) for n in _nomes(e))]
        if not alternativos:
            return None, ["nenhuma submissão de RFI nem e-mail com template encontrado"]
    else:
        alternativos = [e for e in ordenados if _nomes(e)]
        if not alternativos:
            return None, ["nenhuma submissão de RFI encontrada"]
    return alternativos[0], [f"sem submissão original; usado o e-mail '{alternativos[0].assunto[:60]}'"]


def anexos_do_lote(escolhido: EmailLote, emails: List[EmailLote], site: SiteLote) -> Tuple[List[Tuple[EmailLote, str]], List[str]]:
    """(e-mail, nome) de cada anexo a baixar: os do e-mail escolhido + o que faltar vindo da mesma conversa."""
    pares, nomes, avisos = [], set(), []
    for n in _nomes(escolhido):
        if n not in nomes:
            nomes.add(n)
            pares.append((escolhido, n))
    if site.operadora == "VIVO":
        criterios = {"template": eh_template, "relatório de RFI": eh_relatorio_rfi}
    else:
        criterios = {"[NDD]": eh_ndd, "PPI": eh_ppi}
    faltam = {k: f for k, f in criterios.items() if not any(f(n) for n in nomes)}
    if faltam and escolhido.conversa:
        outros = sorted((e for e in emails if e.id != escolhido.id and e.conversa == escolhido.conversa),
                        key=lambda e: e.recebido or datetime.min, reverse=True)
        for rotulo, criterio in list(faltam.items()):
            for outro in outros:
                achado = next((n for n in _nomes(outro) if criterio(n) and n not in nomes), None)
                if achado:
                    nomes.add(achado)
                    pares.append((outro, achado))
                    avisos.append(f"{rotulo} '{achado}' veio de outro e-mail da conversa")
                    break
    return pares, avisos


def data_br(dt: Optional[datetime]) -> str:
    return dt.strftime("%d/%m/%Y") if dt else ""


def nome_pasta(site: SiteLote, recebido: Optional[datetime]) -> str:
    ids = f"{site.id_winity}_{site.id_operadora}" if site.id_winity else site.id_operadora
    return f"{recebido:%d_%m_%Y}_{ids}" if recebido else ids


def _pasta_bate_com_site(pasta: Path, site: SiteLote) -> bool:
    """Exige compatibilidade entre ambos os IDs (Winity + Operadora) quando conhecidos."""
    nome = pasta.name.upper()
    id_win_pasta, id_op_pasta = "", ""
    meta_p = pasta / "metadados.json"
    if meta_p.exists():
        try:
            m = json.loads(meta_p.read_text(encoding="utf-8"))
            id_win_pasta = str(m.get("id_winity") or m.get("id_detentora") or "").strip().upper()
            id_op_pasta = str(m.get("id_operadora") or m.get("id_vivo") or m.get("site_id") or "").strip().upper()
        except Exception:
            pass
    if site.base and id_win_pasta and site.base not in id_win_pasta and id_win_pasta not in site.base:
        return False
    if site.id_operadora and id_op_pasta and site.id_operadora != id_op_pasta:
        return False
    if site.base and site.base in nome:
        return True
    if site.id_operadora and nome.endswith("_" + site.id_operadora):
        return not site.base or not id_win_pasta or site.base in id_win_pasta or id_win_pasta in site.base
    return False


def localizar_pasta_existente(fila: Path, site: SiteLote) -> Tuple[str, Optional[Path]]:
    """Pasta do site em 01-04 (compatível com os IDs do site), a mais recente primeiro.
    Ordem 04 -> 03 -> 01 -> 02, como o lote local."""
    for etapa in ("04_Concluidos", "03_Pronto_para_Envio", "01_Entrada", "02_Pendencias"):
        d = fila / etapa
        if not d.exists():
            continue
        for p in sorted((x for x in d.iterdir() if x.is_dir()), key=lambda x: x.stat().st_mtime, reverse=True):
            if _pasta_bate_com_site(p, site):
                return etapa, p
    return "", None


def decidir_destino(etapa_existente: str, operadora: str) -> Tuple[str, str]:
    """(ação, etapa de destino). Ação: PULAR | MOVER | REUSAR | CRIAR."""
    alvo = "01_Entrada" if operadora == "VIVO" else "03_Pronto_para_Envio"
    if etapa_existente == "04_Concluidos":
        return "PULAR", etapa_existente
    if not etapa_existente:
        return "CRIAR", alvo
    if operadora == "VIVO":
        return ("MOVER", alvo) if etapa_existente == "02_Pendencias" else ("REUSAR", etapa_existente)
    return ("REUSAR", etapa_existente) if etapa_existente == alvo else ("MOVER", alvo)


def _destino_livre(pasta: Path) -> Path:
    """Nunca sobrescreve: nome repetido ganha _AAAAMMDD_HHMMSS (regra das filas)."""
    if not pasta.exists():
        return pasta
    return pasta.with_name(f"{pasta.name}_{datetime.now():%Y%m%d_%H%M%S}")


def salvar_anexos(pasta: Path, anexos: List[AnexoLote]) -> List[str]:
    """Grava os anexos que ainda não existem na pasta (não sobrescreve; nome sem caminho)."""
    pasta.mkdir(parents=True, exist_ok=True)
    salvos = []
    for a in anexos:
        nome = Path(a.nome or "").name.strip()
        if not nome or nome in (".", "..") or (pasta / nome).exists():
            continue
        tmp = pasta / f".{nome}.tmp"
        tmp.write_bytes(a.conteudo)
        tmp.replace(pasta / nome)
        salvos.append(nome)
    return salvos


def montar_metadados(site: SiteLote, email: EmailLote, nomes_anexos: List[str], pasta: Path,
                     existentes: Optional[dict] = None) -> dict:
    municipio, uf = EmailRFIParser.extrair_municipio_uf(email.assunto or "")
    meta = dict(existentes or {})
    meta.update({
        "site_id": site.id_operadora,
        "nome_pasta": pasta.name,
        "operadora": site.operadora,
        "id_operadora": site.id_operadora,
        "id_winity": site.id_winity,
        "id_detentora": site.id_winity,
        "data_aprovacao_rfi": data_br(email.recebido),  # data em que o especialista enviou (regra de 06/11/2026)
        "municipio": municipio or meta.get("municipio", ""),
        "uf": uf or meta.get("uf", ""),
        "tipo_ressalva": "SUBMISSAO",
        "anexos": sorted(set(meta.get("anexos", [])) | set(nomes_anexos)),
        "email_assunto": email.assunto,
        "email_id": email.id,
        "remetente": email.remetente,
        "origem": f"lote de sites no servidor ({datetime.now():%d/%m/%Y %H:%M})",
    })
    if site.operadora == "VIVO":
        meta["id_vivo"] = site.id_operadora
        meta["template_energia"] = next((n for n in sorted(meta["anexos"]) if eh_template(n)), meta.get("template_energia"))
    else:
        meta["id_tim"] = site.id_operadora
    return meta


def _ler_json(caminho: Path) -> dict:
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _gravar_json(caminho: Path, dados: dict) -> None:
    tmp = caminho.with_name(caminho.name + ".tmp")
    tmp.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(caminho)


def tem_ndd(pasta: Path) -> bool:
    return any(f.is_file() and eh_ndd(f.name) and not f.name.startswith(("~", ".")) for f in pasta.iterdir())


# --------------------------------------------------------------------------- preparar cada site
MOTIVO_SEM_TEMPLATE = "Falta anexo do Template de Energia (.xlsx) - Único impeditivo para o FLY"
ACAO_SEM_TEMPLATE = "Cobrar emissor pelo envio do template de medição/energia (ou colocar o template na pasta em 02)"


def _template_valido_gatekeeper(pasta: Path) -> bool:
    """Mesmo critério do vigia: o gatekeeper confere o template pelo conteúdo."""
    from bot.pipeline import retomada_vivo
    return retomada_vivo.template_valido(pasta)


def _mandar_para_pendencias_sem_template(pasta: Path, fila: Path, meta: dict) -> Path:
    """Vivo sem template: 02_Pendencias com .sem_template_energia.txt + .aguardando_template.txt (retomada automática
    quando o template chegar na pasta). Igual à triagem do vigia; nunca sobrescreve."""
    destino = _destino_livre(fila / "02_Pendencias" / pasta.name)
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(pasta), str(destino))
    meta = dict(meta)
    meta.update({"tipo_pendencia": "ENERGIA", "motivo_bloqueio": MOTIVO_SEM_TEMPLATE, "acao_recomendada": ACAO_SEM_TEMPLATE,
                 "nome_pasta": destino.name})
    _gravar_json(destino / "metadados.json", meta)
    (destino / ".sem_template_energia.txt").write_text(MOTIVO_SEM_TEMPLATE, encoding="utf-8")
    from bot.pipeline import retomada_vivo
    retomada_vivo.marcar_espera(destino)
    return destino


def preparar_site(site: SiteLote, fonte: FonteEmails, fila: Path, so_buscar: bool = False,
                  validar_template: Optional[Callable[[Path], bool]] = None) -> ResultadoLote:
    """Busca o e-mail do site e monta/completa a pasta. Nunca apaga pasta nem sobrescreve arquivo.
    Vivo sem template válido (gatekeeper, pelo conteúdo) vai para 02_Pendencias aguardando o template."""
    res = ResultadoLote(site=site)
    if site.operadora not in ("VIVO", "TIM"):
        res.status = "ERRO"
        res.avisos.append(f"operadora '{site.operadora}' fora de escopo do lote (só VIVO ou TIM)")
        return res
    if not site.id_winity or not site.id_operadora:
        res.status = "ERRO"
        res.avisos.append("ID Winity e ID da operadora são obrigatórios")
        return res

    etapa_exist, pasta_exist = localizar_pasta_existente(fila, site)
    acao, etapa_alvo = decidir_destino(etapa_exist, site.operadora)
    if acao == "PULAR":
        res.status, res.pasta, res.etapa = "PULADO (já concluído)", pasta_exist, etapa_exist
        return res

    termos = [t for t in dict.fromkeys([site.base, site.id_operadora]) if t]
    emails = [e for e in fonte.buscar(termos) if email_do_site(e, site)]
    escolhido, avisos = escolher_email(emails, site) if emails else (None, ["nenhum e-mail de RFI encontrado"])
    res.avisos += avisos
    if escolhido is None:
        res.status = "NÃO ENCONTRADO"
        if pasta_exist:
            res.avisos.append(f"existe pasta em {etapa_exist}: {pasta_exist.name}")
        return res
    res.email = escolhido.assunto
    pares, avisos_anexos = anexos_do_lote(escolhido, emails, site)
    res.avisos += avisos_anexos
    nomes = [n for _, n in pares]
    ids_assunto = EmailRFIParser.extrair_ids_assunto(escolhido.assunto)
    id_assunto = ids_assunto.get("id_vivo" if site.operadora == "VIVO" else "id_tim") or ""
    if id_assunto and id_assunto.upper() != site.id_operadora:
        res.avisos.append(f"ID {site.operadora} no assunto = {id_assunto}; vale o da lista ({site.id_operadora})")
    if site.operadora == "VIVO" and not any(eh_template(n) for n in nomes):
        res.avisos.append("sem template de energia pelo nome (o gatekeeper confere pelo conteúdo; sem template vai para 02)")
    if so_buscar:
        res.status = "ENCONTRADO (só busca)"
        res.etapa = etapa_exist
        res.pasta = pasta_exist
        res.anexos_salvos = nomes
        return res

    # Pasta: cria, reaproveita ou move (nunca apaga; nome repetido ganha sufixo)
    if acao == "CRIAR":
        pasta = _destino_livre(fila / etapa_alvo / nome_pasta(site, escolhido.recebido))
        pasta.mkdir(parents=True)
    elif acao == "MOVER":
        pasta = _destino_livre(fila / etapa_alvo / pasta_exist.name)
        pasta.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(pasta_exist), str(pasta))
        res.avisos.append(f"pasta movida de {etapa_exist} para {etapa_alvo}")
        if site.operadora == "VIVO":
            for m in MARCADORES_PENDENCIA_TEMPLATE:  # volta ao FLY; se ainda faltar template o gatekeeper devolve a 02
                (pasta / m).unlink(missing_ok=True)
    else:
        pasta = pasta_exist
        res.avisos.append(f"pasta existente reaproveitada em {etapa_exist}: {pasta.name}")

    # Baixa só o que falta na pasta
    ja_existem = {f.name for f in pasta.iterdir() if f.is_file()}
    por_email: Dict[str, Tuple[EmailLote, List[str]]] = {}
    for em, n in pares:
        if n not in ja_existem:
            por_email.setdefault(em.id, (em, []))[1].append(n)
    for em, faltando in por_email.values():
        res.anexos_salvos += salvar_anexos(pasta, fonte.baixar_anexos(em, faltando))

    meta = montar_metadados(site, escolhido, nomes, pasta, _ler_json(pasta / "metadados.json"))
    _gravar_json(pasta / "metadados.json", meta)

    if site.operadora == "VIVO" and pasta.parent.name == "01_Entrada":
        valida = validar_template or _template_valido_gatekeeper
        if not valida(pasta):
            pasta = _mandar_para_pendencias_sem_template(pasta, fila, meta)
            res.avisos.append("sem template de energia válido: pasta em 02_Pendencias aguardando o template "
                              "(colocar o .xlsx na pasta retoma o FLY sozinho)")

    if site.operadora == "TIM":
        if tem_ndd(pasta):
            (pasta / MARCADOR_SEM_NDD).unlink(missing_ok=True)
        elif not (pasta / MARCADOR_SEM_NDD).exists():
            texto = ("Site COLLO/COLO - Fora do Sytex. Requer NDD manual (ou PPI anexado para o NDD Forge)."
                     if site.collo else "Lote de sites: aguardando a planilha [NDD] (PPI do Sytex + NDD Forge).")
            (pasta / MARCADOR_SEM_NDD).write_text(texto, encoding="utf-8")

    res.status, res.pasta, res.etapa = "PASTA PRONTA", pasta, pasta.parent.name
    return res


# --------------------------------------------------------------------------- TIM: PPI + NDD
def preparar_ndd_tim(res: ResultadoLote, modo_ndd: str = "conferencia",
                     baixar_ppi: Optional[Callable] = None, gerar_ndd: Optional[Callable] = None,
                     escolher_pdf_ppi: Optional[Callable] = None) -> None:
    """Igual ao lote TIM local, sem perguntas: PPI da pasta, senão Sytex (candidato da lista; sem letra, o concluído
    mais recente; COLLO nunca consulta). NDD Forge: manual (não gera) / conferencia (segura) / autonomo."""
    site, pasta = res.site, res.pasta
    if not pasta or site.operadora != "TIM":
        return
    if tem_ndd(pasta):
        res.ndd = "já existia na pasta"
        return
    if escolher_pdf_ppi is None:
        from bot.integrations.ndd_forge.esteira import escolher_pdf_ppi
    if gerar_ndd is None:
        from bot.integrations.ndd_forge import gerar_ndd_na_pasta_site as gerar_ndd
    _extrair_compactados(pasta)
    pdf = escolher_pdf_ppi(pasta)
    if not pdf and site.collo:
        try:
            from bot.integrations.sharepoint_ppi import buscar_ppi_collo_sharepoint
            res_sp = buscar_ppi_collo_sharepoint(site.id_winity, site.id_operadora, pasta)
            if res_sp.encontrado and res_sp.caminho_local:
                pdf = res_sp.caminho_local
                res.avisos.append(f"SharePoint: PPI COLLO baixado ({res_sp.nome_arquivo})")
            else:
                res.ndd = "manual (COLLO sem PPI anexado)"
                res.avisos.append(f"COLLO: {res_sp.motivo or 'não está no Sytex e sem PPI no SharePoint'}; NDD manual")
                return
        except Exception as e_sp:
            res.ndd = "manual (COLLO sem PPI anexado)"
            res.avisos.append(f"COLLO: erro ao buscar PPI no SharePoint ({e_sp}); NDD manual")
            return
    if not pdf:
        if baixar_ppi is None:
            from bot.integrations.sytex.baixar_ppi import baixar_ppi
        try:
            r = baixar_ppi(codigo_site=site.base, candidato=site.candidato or None, destino=str(pasta), extrair_arquivo=True)
        except Exception as e:
            res.ndd = "pendente (erro no Sytex)"
            res.avisos.append(f"erro no Sytex: {e}")
            return
        if not r.get("ok"):
            res.ndd = "pendente (PPI não disponível no Sytex)"
            res.avisos.append(f"PPI não disponível no Sytex: {r.get('erro') or 'sem arquivo'}")
            (pasta / MARCADOR_SEM_NDD).write_text(f"Aguardando PPI no Sytex: {r.get('erro') or 'sem arquivo'}", encoding="utf-8")
            return
        res.avisos += [f"Sytex: {a}" for a in r.get("avisos", [])]
        if not site.candidato and r.get("ppis"):
            res.avisos.append(f"sem candidato na lista: usado o PPI mais recente (candidato {(r['ppis'][0].get('candidato') or '?').upper()})")
        pdf = next((Path(p) for ppi in r.get("ppis", []) for p in (ppi.get("pdfs") or [ppi.get("arquivo", "")])
                    if p and str(p).lower().endswith(".pdf") and Path(p).exists()), None) or escolher_pdf_ppi(pasta)
        if not pdf:
            res.ndd = "pendente (PPI do Sytex sem PDF)"
            res.avisos.append("PPI do Sytex sem PDF")
            return
    modo = (modo_ndd or "conferencia").strip().lower()
    if modo == "manual":
        res.ndd = "manual (NDD Forge desligado na configuração); PPI na pasta"
        return
    from bot.pipeline.vigia_worker_core import formatar_data_rfi_br
    meta = _ler_json(pasta / "metadados.json")
    data_rfi_br = formatar_data_rfi_br(meta.get("data_aprovacao_rfi") or meta.get("data_envio") or "") or None
    dec = gerar_ndd(pasta, Path(pdf), tipo="collo" if site.collo else "bts", id_tim=site.id_operadora,
                    id_parceira=site.id_winity, data_rfi=data_rfi_br,
                    autonomo=(modo == "autonomo"), ao_logar=None)
    if not dec.gerado:
        ia_fora = bool(getattr(getattr(dec, "resultado", None), "ia_indisponivel", False))
        res.ndd = "pendente (Gemini indisponível)" if ia_fora else "falhou"
        res.avisos.append(f"NDD Forge: {dec.erro}" + (" — rode o lote de novo mais tarde" if ia_fora else ""))
        return
    (pasta / MARCADOR_SEM_NDD).unlink(missing_ok=True)
    res.ndd = "gerada e liberada (autônomo)" if dec.liberar_docusign else "gerada, em conferência"
    if not dec.liberar_docusign:
        res.avisos += [m for m in dec.motivos_conferencia if not m.startswith("Modo conferência")]


def _extrair_compactados(pasta: Path) -> None:
    """PPI que veio como .zip/.rar/.7z no e-mail: extrai numa subpasta com o mesmo nome (igual à retomada TIM)."""
    for arq in sorted(pasta.glob("*")):
        if arq.is_file() and arq.suffix.lower() in (".zip", ".rar", ".7z") and not arq.with_suffix("").exists():
            try:
                from bot.integrations.sytex.baixar_ppi import extrair
                extrair(str(arq), str(arq.with_suffix("")))
            except Exception:
                continue


# --------------------------------------------------------------------------- fonte: Microsoft Graph
class FonteGraph:
    """Lê a caixa pelo Microsoft Graph (client credentials, só leitura). Credenciais: arquivo JSON com tenant_id,
    client_id e client_secret (env AZURE_GRAPH_JSON ou ~/.winity/azure_graph.json). Nunca imprime segredos."""

    BASE = "https://graph.microsoft.com/v1.0"

    def __init__(self, caixa: str = "especialista@empresa.example", credenciais: Optional[Path] = None,
                 sessao=None, max_por_termo: int = 250):
        import requests
        self.caixa = caixa
        self.credenciais = Path(credenciais or os.environ.get("AZURE_GRAPH_JSON") or Path.home() / ".winity" / "azure_graph.json")
        self.http = sessao or requests.Session()
        self.max_por_termo = max_por_termo
        self._token, self._expira = "", 0.0

    @staticmethod
    def disponivel(credenciais: Optional[Path] = None) -> bool:
        arq = Path(credenciais or os.environ.get("AZURE_GRAPH_JSON") or Path.home() / ".winity" / "azure_graph.json")
        cfg = _ler_json(arq) if arq.exists() else {}
        return all(cfg.get(c) for c in ("tenant_id", "client_id", "client_secret"))

    def _tok(self) -> str:
        if self._token and time.time() < self._expira - 60:
            return self._token
        cfg = _ler_json(self.credenciais)
        r = self.http.post(f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/token", data={
            "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
            "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"}, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"Graph: falha ao obter token (HTTP {r.status_code})")
        d = r.json()
        self._token, self._expira = d["access_token"], time.time() + int(d.get("expires_in", 3600))
        return self._token

    def _get(self, url: str, params: Optional[dict] = None) -> dict:
        for tentativa in range(3):
            r = self.http.get(url, params=params, headers={"Authorization": f"Bearer {self._tok()}"}, timeout=60)
            if r.status_code in (429, 503, 504) and tentativa < 2:
                time.sleep(int(r.headers.get("Retry-After", 5)))
                continue
            if r.status_code != 200:
                raise RuntimeError(f"Graph: HTTP {r.status_code} em {url.split('?')[0].replace(self.BASE, '')}")
            return r.json()
        return {}

    def buscar(self, termos: List[str]) -> List[EmailLote]:
        vistos: Dict[str, EmailLote] = {}
        for termo in termos:
            url = f"{self.BASE}/users/{self.caixa}/messages"
            params = {"$search": f'"{termo}"', "$top": 50,
                      "$select": "id,subject,receivedDateTime,conversationId,hasAttachments,from"}
            lidos = 0
            while url and lidos < self.max_por_termo:
                d = self._get(url, params)
                params = None  # o nextLink já traz os parâmetros
                for m in d.get("value", []):
                    lidos += 1
                    if m["id"] in vistos or "RFI" not in (m.get("subject") or "").upper():
                        continue
                    recebido = None
                    if m.get("receivedDateTime"):
                        recebido = datetime.fromisoformat(m["receivedDateTime"].replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=-3))).replace(tzinfo=None)
                    em = EmailLote(id=m["id"], assunto=m.get("subject") or "", recebido=recebido,
                                   conversa=m.get("conversationId") or "",
                                   remetente=((m.get("from") or {}).get("emailAddress") or {}).get("address", ""))
                    if m.get("hasAttachments"):
                        lista = self._get(f"{self.BASE}/users/{self.caixa}/messages/{m['id']}/attachments",
                                          {"$select": "name,size,isInline"})
                        em.anexos = [(a.get("name") or "", int(a.get("size") or 0), bool(a.get("isInline")))
                                     for a in lista.get("value", []) if "fileAttachment" in (a.get("@odata.type") or "")]
                    vistos[m["id"]] = em
                url = d.get("@odata.nextLink")
        return list(vistos.values())

    def baixar_anexos(self, email: EmailLote, nomes: List[str]) -> List[AnexoLote]:
        d = self._get(f"{self.BASE}/users/{self.caixa}/messages/{email.id}/attachments")
        alvo = set(nomes)
        return [AnexoLote(nome=a["name"], conteudo=base64.b64decode(a.get("contentBytes") or ""))
                for a in d.get("value", [])
                if "fileAttachment" in (a.get("@odata.type") or "") and a.get("name") in alvo and a.get("contentBytes")]


# --------------------------------------------------------------------------- lote inteiro
def executar_lote(sites: List[dict], operadora: str, fonte: FonteEmails, fila: Path, so_buscar: bool = False,
                  ao_logar: Optional[Callable[[str, str, str], None]] = None) -> List[ResultadoLote]:
    """Prepara as pastas de todos os sites (sem FLY/DocuSign). ao_logar(nivel, mensagem, site_id)."""
    log = ao_logar or (lambda *a: None)
    resultados, vistos = [], set()
    for item in sites:
        site = normalizar_site(item.get("id_winity", ""), item.get("id_operadora", ""), operadora)
        if (site.id_winity, site.id_operadora) in vistos:
            continue
        vistos.add((site.id_winity, site.id_operadora))
        try:
            res = preparar_site(site, fonte, fila, so_buscar=so_buscar)
        except Exception as e:
            res = ResultadoLote(site=site, status="ERRO", avisos=[f"{type(e).__name__}: {e}"])
        nivel = {"PASTA PRONTA": "OK", "ERRO": "ERRO", "NÃO ENCONTRADO": "WARN"}.get(res.status, "INFO")  # só busca / pulado = INFO
        log(nivel, f"Lote {site.id_winity}/{site.id_operadora}: {res.status}"
            + (f" ({res.etapa}/{res.pasta.name})" if res.pasta else "")
            + (f" — {'; '.join(res.avisos)}" if res.avisos else ""), site.id_operadora)
        resultados.append(res)
    return resultados
