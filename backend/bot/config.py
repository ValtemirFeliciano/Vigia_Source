"""
Configurações globais e mapeamento de seletores para o Portal FLY real e simulador.
"""
import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
    PROJECT_ROOT = Path(__file__).resolve().parent.parent
    load_dotenv(PROJECT_ROOT / ".env")
except Exception:
    pass

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

from bot.credenciais_fly import (
    obter_credenciais_fly,
    obter_info_credenciais_fly,
    salvar_credenciais_fly,
    ARQUIVO_FLY_CREDS,
)

# Constantes dinâmicas via módulo (mantidas para compatibilidade com código legado)
FLY_LIVE_URL = os.getenv("FLY_LIVE_URL", "https://fly.vivo.com.br/panel/sci-fcu/list")
# Motor do FLY em produção: "tela" (cliques, bot/pages/fly_page.py) ou "api" (bot/integrations/fly_api).
# O mock local sempre usa a tela.
FLY_MOTOR = os.getenv("FLY_MOTOR", "tela").strip().lower()
# Regra da Vivo (anunciada em 26/10/2026, valendo): o DocuSign só sai quando o site estiver em
# 'Elaborar Kit' no FLY (ou depois). Ligada, a pasta espera em 03 e o vigia confere o estágio pela API
# a cada FLY_CONFERIR_KIT_MIN minutos (bot/pipeline/espera_elaborar_kit.py). Desligada = fluxo antigo.
# Padrão LIGADO desde 30/10/2026: o .env não vai para o OneDrive e o lote de outra máquina enviou sem a regra.
DOCUSIGN_SO_EM_ELABORAR_KIT = os.getenv("DOCUSIGN_SO_EM_ELABORAR_KIT", "true").strip().lower() in ("1", "true", "sim", "s", "yes")
FLY_CONFERIR_KIT_MIN = int(os.getenv("FLY_CONFERIR_KIT_MIN", "30") or 30)


def __getattr__(name: str):
    """Permite resolução dinâmica de FLY_USER e FLY_PASS sem reiniciar o container."""
    if name == "FLY_USER":
        u, _ = obter_credenciais_fly()
        return u
    if name == "FLY_PASS":
        _, p = obter_credenciais_fly()
        return p
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")



@dataclass
class Selectors:
    # Tela de Login (Keycloak / SSO Vivo)
    input_login_user: str = "#username, input[name='username'], input[placeholder*='usuário'], #usuario, input[type='text']"
    input_login_pass: str = "#password, input[name='password'], input[type='password']"
    btn_login_entrar: str = "#kc-login, button:has-text('Entrar'), input[value='Entrar'], button[type='submit']"

    # Menu lateral
    menu_sci_fcu: str = "#menu-sci-fcu, li:has-text('SCI/FCU'), a:has-text('SCI/FCU'), div:has-text('SCI/FCU')"
    submenu_gestao_sci_fcu: str = "#submenu-gestao-sci-fcu, li:has-text('Gestão de SCI/FCU'), a:has-text('Gestão de SCI/FCU'), li:has-text('Gestao de SCI/FCU')"

    # Filtros de listagem
    btn_filtros: str = "button[label='Filtros'], button:text-is('Filtros'), #btn-filtros, button:has-text('Filtros')"
    filter_panel: str = "#filter-panel, .filter-panel, div:has(input[placeholder*='UFSigla'])"
    btn_limpar_filtro: str = ".btn-filtro button:has-text('Limpar'), button[label='Limpar'], button:text-is('Limpar'), #btn-limpar-filtro"
    input_filtro_site_id: str = "input[placeholder='UFSigla'], input[placeholder*='UFSigla'], .p-float-label:has-text('UFSigla') input, .form-group:has-text('UFSigla') input, div:has(> label:has-text('UFSigla')) input, span:has(> label:has-text('UFSigla')) input, input[id*='ufSigla'], input[formcontrolname*='ufSigla'], #filtro-site-id"
    input_filtro_id_detentora: str = "input[placeholder='ID Detentora'], input[placeholder*='ID Detentora'], .p-float-label:has-text('ID Detentora') input, .form-group:has-text('ID Detentora') input, div:has(> label:has-text('ID Detentora')) input, span:has(> label:has-text('ID Detentora')) input, input[id*='idDetentora'], input[formcontrolname*='idDetentora'], #filtro-id-detentora"
    select_filtro_fluxo: str = "#filtro-fluxo, .form-group:has-text('Fluxo de trabalho') select, p-multiselect:has-text('Workflow')"
    btn_aplicar_filtro: str = ".btn-filtro button:has-text('Filtro'), .btn-filtro button:has-text('Filtrar'), button[label='Filtrar'], button[label='Filtro'], button:text-is('Filtro'), button:text-is('Filtrar'), #btn-aplicar-filtro"

    # Tabela de Resultados
    tabela_sites: str = "#tabela-sites-body, tbody.p-datatable-tbody, tbody"
    FLUXO_PADRAO: str = "Compartilhamento do Site Novo"
    ESTAGIO_PADRAO: str = "Liberar RFI"

    @staticmethod
    def seletor_linha_site(site_id: str = "", fluxo: str = "Compartilhamento do Site Novo", estagio: str = "Liberar RFI") -> str:
        # Atende tanto ao simulador local quanto ao FLY real da Vivo ("Site Novo Sharing" / "Compartilhamento do Site Novo" e "Liberar RFI").
        # Todos os seletores exigem o site: como a lista é unida por vírgula, um seletor sem o site
        # faria o .first pegar a linha de outro site que estivesse antes na tabela.
        seletores = [
            f'tr[data-site-id="{site_id}"][data-fluxo="{fluxo}"][data-estagio="{estagio}"]',
            f'tr:has-text("{site_id}"):has-text("{estagio}"):has-text("{fluxo}")',
            f'tr:has-text("{site_id}"):has-text("{estagio}"):has-text("Site Novo")',
            f'tr:has-text("{site_id}"):has-text("{estagio}")',
        ]
        return ", ".join(seletores)

    @staticmethod
    def seletor_tres_pontos(site_id: str = "", fluxo: str = "Compartilhamento do Site Novo", estagio: str = "Liberar RFI") -> str:
        return (
            f'button:has(i.pi-ellipsis-h), '
            f'button:has(i[class*="ellipsis"]), '
            f'tr:has-text("{estagio}") button:has(i.pi-ellipsis-h), '
            f'tr:has-text("{estagio}") td:last-child button, '
            f'tr[data-site-id="{site_id}"][data-fluxo="{fluxo}"][data-estagio="{estagio}"] .dots-btn, '
            f'tr:has-text("{fluxo}"):has-text("{estagio}") button:has-text("...")'
        )

    @staticmethod
    def seletor_btn_editar(site_id: str = "", fluxo: str = "Compartilhamento do Site Novo", estagio: str = "Liberar RFI") -> str:
        return (
            f'.p-menuitem-link:has-text("Editar"), '
            f'.p-menu button:has-text("Editar"), '
            f'button:has-text("Editar"), '
            f'.dropdown-item:has-text("Editar"), '
            f'span:has-text("Editar"), '
            f'a:has-text("Editar")'
        )

    # Tela de Edição
    view_edicao: str = "#view-edicao, :has-text('DADOS DO PROCESSO'), :has-text('DADOS DA SCI'), .process-box"
    btn_apropriar: str = "div.buttons-bar button:has-text('Apropriar'), button:has-text('Apropriar'):visible, #btn-apropriar, button:text-is('Apropriar')"
    btn_desapropriar: str = "div.buttons-bar button:has-text('Desapropriar'), button:has-text('Desapropriar'):visible, button:text-is('Desapropriar')"
    btn_salvar_topo: str = "div.buttons-bar button:has-text('Salvar'), button:has-text('Salvar'):visible, #btn-salvar-topo"
    btn_completar: str = "div.buttons-bar button:has-text('Completar Tarefa'), button:has-text('Completar Tarefa'):visible, #btn-completar"
    btn_gerar_rfi_doc: str = "div.buttons-bar button:has-text('Gerar RFI Doc'), button:has-text('Gerar RFI Doc'):visible, #btn-gerar-rfi-doc"

    # Seção Liberação RFI
    header_liberacao_rfi: str = (
        "p-accordiontab[header='LIBERAÇÃO RFI'] a.p-accordion-header-link, "
        ".liberacaoRfi a.p-accordion-header-link, "
        "#header-liberacao-rfi"
    )
    content_liberacao_rfi: str = (
        "p-accordiontab[header='LIBERAÇÃO RFI'] [role='region'], "
        ".liberacaoRfi .p-toggleable-content, "
        "#content-liberacao-rfi"
    )
    select_liberacao_rfi: str = (
        ".liberacaoRfi p-dropdown[formcontrolname='liberacaoRfi'], "
        ".liberacaoRfi p-dropdown[inputid='liberacaoRfi'], "
        "p-dropdown[formcontrolname='liberacaoRfi'], "
        "#select-liberacao-rfi"
    )
    input_data_rfi: str = (
        "p-calendar[formcontrolname='dataRfi'] input, "
        ".liberacaoRfi #dateformat, "
        "#input-data-rfi"
    )
    btn_abrir_calendario_rfi: str = (
        "p-calendar[formcontrolname='dataRfi'] button.p-datepicker-trigger, "
        "p-calendar[formcontrolname='dataRfi'] button, "
        ".liberacaoRfi button.p-datepicker-trigger, "
        ".liberacaoRfi .p-calendar-button, "
        "p-calendar[formcontrolname='dataRfi'] .pi-calendar"
    )
    painel_calendario_rfi: str = (
        ".p-datepicker:visible, "
        ".p-calendar-panel:visible, "
        "div[class*='p-datepicker']:visible"
    )
    check_relatorio_fotografico: str = (
        ".liberacaoRfi p-checkbox[formcontrolname='confirmaAnexoRelatorioFotografico'] .p-checkbox-box, "
        ".liberacaoRfi p-checkbox, "
        "#check-relatorio-fotografico"
    )
    select_tipo_energia: str = (
        ".liberacaoRfi p-dropdown[formcontrolname='tipoEnergiaInstalada'], "
        ".liberacaoRfi p-dropdown[inputid='tipoEnergiaInstalada'], "
        "p-dropdown[formcontrolname='tipoEnergiaInstalada'], "
        "#select-tipo-energia"
    )
    input_uc: str = (
        "input[formcontrolname='unidadeConsumidora'], "
        "#unidadeConsumidora, "
        "input[formcontrolname='numeroUc'], "
        "input[formcontrolname='uc'], "
        ".liberacaoRfi input[placeholder*='UC'], "
        "#input-uc"
    )
    input_medidor: str = (
        "input[formcontrolname='medidor'], "
        "#medidor, "
        ".liberacaoRfi input[placeholder*='Medidor'], "
        "#input-medidor"
    )
    input_concessionaria: str = (
        "input[formcontrolname='concessionaria'], "
        "#concessionaria, "
        ".liberacaoRfi input[placeholder*='Concessionária'], "
        "#input-concessionaria"
    )
    input_cedente: str = (
        "input[formcontrolname='cedenteEnergia'], "
        "#cedenteEnergia, "
        ".liberacaoRfi #cedenteEnergia, "
        "#input-cedente"
    )
    btn_salvar_secao_rfi: str = (
        "#liberacao-sci-fcu_save, "
        ".liberacaoRfi button#liberacao-sci-fcu_save, "
        "#btn-salvar-secao-rfi, "
        ".liberacaoRfi button:has-text('Salvar')"
    )

    # Seção Anexos
    header_anexos: str = (
        "p-accordiontab[header='ANEXOS'] a.p-accordion-header-link, "
        "p-accordiontab[header='ANEXOS'] a[role='tab'], "
        "p-accordiontab.anexos a.p-accordion-header-link, "
        "#header-anexos"
    )
    content_anexos: str = (
        "p-accordiontab[header='ANEXOS'] [role='region'], "
        "p-accordiontab[header='ANEXOS'] .p-toggleable-content, "
        "p-accordiontab.anexos [role='region'], "
        "#content-anexos"
    )
    btn_novo_anexo: str = (
        "#sci-anexos_novo, "
        "#btn-novo-anexo, "
        "p-accordiontab[header='ANEXOS'] button#sci-anexos_novo, "
        "p-accordiontab[header='ANEXOS'] button:has-text('Novo'), "
        "button:text-is('Novo')"
    )
    modal_anexos: str = (
        "p-dialog:has(p-fileupload), "
        "p-dialog:not([style*='display: none']), "
        "#modal-anexos, "
        "div[role='dialog']:has(p-fileupload)"
    )
    btn_selecionar_arquivo: str = (
        ".p-fileupload-choose, "
        "span:has-text('Escolher Arquivo'), "
        "button:has-text('Escolher Arquivo'), "
        "#btn-selecionar-arquivo"
    )
    input_file_hidden: str = (
        "p-fileupload input[type='file'], "
        ".p-fileupload-choose input[type='file'], "
        "#input-file-hidden, "
        "input[type='file']"
    )
    btn_carregar_anexo: str = (
        "p-fileupload button:has-text('Upload'), "
        "button:has-text('Upload'), "
        "button:text-is('Upload'), "
        "#btn-carregar-anexo, "
        "p-dialog button:has-text('Upload')"
    )
    btn_fechar_modal_anexos: str = (
        ".p-dialog-header-close, "
        "p-dialog button[aria-label='Close'], "
        ".p-dialog .pi-times, "
        "#btn-fechar-modal-anexo, "
        "#btn-fechar-modal-anexos, "
        ".modal-close"
    )


# URLs de ambiente
DEFAULT_MOCK_PORT = 8765
FLY_MOCK_URL = os.getenv("FLY_MOCK_URL", f"http://localhost:{DEFAULT_MOCK_PORT}")

# Timeouts
DEFAULT_TIMEOUT_MS = 20000
SLOW_MO_MS = 350

# Configurações do DocuSign
DOCUSIGN_URL = os.getenv("DOCUSIGN_URL", "https://account.docusign.com")
DOCUSIGN_USER = os.getenv("DOCUSIGN_USER", "especialista@empresa.example")
DOCUSIGN_PASS = os.getenv("DOCUSIGN_PASS", "")
# Motor do envio: "api" (API do site pela sessão do navegador) ou "tela" (cliques). Ver docs/MAPEAMENTO_DOCUSIGN_2026-10-16.md
DOCUSIGN_MOTOR = os.getenv("DOCUSIGN_MOTOR", "api")
DOCUSIGN_ACCOUNT_ID = os.getenv("DOCUSIGN_ACCOUNT_ID", "00000000-0000-0000-0000-000000000000")


@dataclass
class DocuSignSelectors:
    # 1. Login DocuSign
    input_email: str = "input[data-qa='username'], input[type='email'], #username, input[name='email'], input[placeholder*='e-mail']"
    btn_avancar_email: str = "button[data-qa='submit-username'], button:has-text('Continuar'), button:has-text('Avançar'), button:has-text('Next'), button[type='submit']"
    input_senha: str = "input[data-qa='password'], input[type='password'], #password, input[name='password']"
    btn_entrar: str = "button[data-qa='submit-password'], button:has-text('Efetuar login'), button:has-text('Entrar'), button:has-text('Log In'), button[type='submit']"

    # 2. Navegação em Modelos
    menu_modelos: str = "a[data-qa='header-NAV_TEMPLATES-tab'], nav a:has-text('Modelos'), a:has-text('Modelos'), a[href*='/templates'], a:has-text('Templates')"
    input_busca_modelos: str = "input[data-qa='template-search-input'], input[placeholder*='Pesquisar meus modelos'], input[placeholder*='Pesquisar'], input[type='search']"
    btn_usar_modelo: str = "button[data-qa='template-action-use'], button:has-text('Usar'), button:has-text('Use'), a:has-text('Usar')"

    # 3. Preparação do Envelope
    btn_upload_documento: str = "button:has-text('Fazer upload'), button:has-text('Upload'), button[data-qa='upload-btn']"
    input_file_envelope: str = "input[data-qa='upload-file-input']"
    input_assunto_envelope: str = "input[data-qa='email-subject-input'], input[aria-label*='Assunto'], #email-subject, input[name='emailSubject'], input[data-qa*='subject']"
    btn_avancar_preparacao: str = "button[data-qa='footer-next-button'], button:has-text('Avançar'), button:has-text('Next'), button.btn-primary:has-text('Avançar')"

    # 4. Canvas de Assinatura (Tagging)
    btn_rubrica: str = "button[data-qa='tag-initial'], div[data-qa*='initial'], button:has-text('Rubrica'), button:has-text('Initial'), [data-qa='standard-field-initial']"
    dropdown_destinatario: str = "button[data-qa='recipient-selector'], div[data-qa='recipient-selector'], select[data-qa='recipient-select'], .recipient-selector"
    canvas_pagina_2: str = ".page-container[data-page-number='2'], div[data-qa='page-2'], div.page[data-page-num='2'], .page-image-container"
    btn_enviar: str = "button[data-qa='footer-send-button'], button:has-text('Enviar'), button:has-text('Send'), button.btn-primary:has-text('Enviar')"

