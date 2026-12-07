"""E2E headless do painel novo (painel_vigia_novo_visual.html com mock.js). Uso: python e2e_painel.py <arquivo.html>"""
import sys, re, json, time
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
from pathlib import Path
from playwright.sync_api import sync_playwright

HTML = Path(sys.argv[1]).resolve()
TMP = Path(__file__).parent / "tmp_upload"
TMP.mkdir(exist_ok=True)
XLSX = TMP / "Template Medidor de Energia.xlsx"; XLSX.write_bytes(b"PK\x03\x04" + b"x" * 4000)
PDF = TMP / "PPI_SP4GU.pdf"; PDF.write_bytes(b"%PDF-1.4\n" + b"y" * 3000 + b"\n%%EOF")
TXT = TMP / "nota.txt"; TXT.write_text("nao pode")

resultados, erros_console = [], []


def check(nome, cond, det=""):
    resultados.append((nome, bool(cond), det))
    print(("  OK   " if cond else "  FALHA") + f" {nome}" + (f"  [{det}]" if det and not cond else ""))


with sync_playwright() as pw:
    nav = pw.chromium.launch(headless=True)
    ctx = nav.new_context(viewport={"width": 1600, "height": 1000})
    pg = ctx.new_page()
    pg.on("dialog", lambda d: d.accept())
    pg.on("pageerror", lambda e: erros_console.append("pageerror: " + str(e)))

    def no_console(m):
        t = m.text
        if m.type == "error" or (m.type == "warning" and ("Alpine" in t or "Expression" in t)):
            erros_console.append(f"{m.type}: {t}")
    pg.on("console", no_console)

    pg.goto(HTML.as_uri())
    pg.wait_for_function("window.Alpine && document.querySelectorAll('tr.linha').length > 0", timeout=30000)
    pg.wait_for_timeout(800)

    def D(expr):
        return pg.evaluate(f"(() => {{ const d = Alpine.$data(document.querySelector('[x-data]')); return {expr}; }})()")

    def toast():
        pg.wait_for_function("Alpine.$data(document.querySelector('[x-data]')).aviso !== ''", timeout=8000)
        return D("[d.aviso, d.avisoErro]")

    def limpa_toast():
        D("(d.aviso = '', 0)")

    def ir(aba):
        if D("d.gaveta"):
            pg.keyboard.press("Escape"); pg.wait_for_timeout(350)
        D(f"(d.irPara('{aba}'), 0)"); pg.wait_for_timeout(250)

    def abrir_site(texto):
        ir("visao"); D("(d.limparTodosFiltros(), d.gaveta = false, d.pastaAberta = '', 0)")
        pg.fill("input[placeholder^='Site, ID Winity']", texto); pg.wait_for_timeout(200)
        pg.locator("tr.linha", has_text=texto).first.click()
        pg.wait_for_function(f"Alpine.$data(document.querySelector('[x-data]')).pastaAberta.includes('{texto}')", timeout=8000)
        pg.wait_for_timeout(300)

    print("== Carga / topo")
    check("histórico carregado", D("d.historico.length") >= 80, D("d.historico.length"))
    check("health ONLINE com latência", re.search(r"\d+ms", pg.inner_text("#pill-health")), pg.inner_text("#pill-health"))
    D("(d.health = { status: 'DEGRADED', status_code: 503 }, 0)"); pg.wait_for_timeout(100)
    check("health DEGRADED exibido", "DEGRADED 503" in pg.inner_text("#pill-health"), pg.inner_text("#pill-health"))
    D("(d.carregarHealth(), 0)"); pg.wait_for_timeout(300)
    ativo0 = D("d.ativo")
    pg.click("header button[title*='vigia']"); t = toast(); limpa_toast()
    check("desligar/ligar vigia (POST ligar)", D("d.ativo") != ativo0 and D("window.__mockPayloads.slice(-1)[0].corpo.ligar") == (not ativo0), t)
    pg.click("header button[title*='vigia']"); toast(); limpa_toast()
    check("vigia volta ao estado original", D("d.ativo") == ativo0)
    pg.click("header button.btn-pri"); t = toast(); limpa_toast()
    check("Ciclo agora → varredura-manual", t[0] == "Ciclo disparado" and D("window.__mockStats['POST /vigia/varredura-manual']") >= 1, t)

    print("== Tabela: colunas, busca, filtros rápidos")
    ths = [x.strip() for x in pg.locator("table.tabela thead th").all_inner_texts()]
    check("8 colunas sem ID Cliente duplicado", ths == ['DATA', 'OPERADORA', 'SITE', 'ID WINITY', 'MUNICÍPIO', 'PROGRESSO', 'SITUAÇÃO', 'ÚLTIMO DETALHE', ''], ths)
    check("célula Município renderizada", pg.locator("tr.linha td:nth-child(5)").first.inner_text().strip() not in ("", "undefined"))
    pg.fill("input[placeholder^='Site, ID Winity']", "SN-CGM9J5"); pg.wait_for_timeout(200)
    check("busca por ID operadora (TIM)", D("d.filtrados.length") == 1 and D("d.filtrados[0].id_winity") == "MSCMP009_B")
    pg.fill("input[placeholder^='Site, ID Winity']", "rondonopolis"); pg.wait_for_timeout(200)
    check("busca sem acento por município", D("d.filtrados.length") >= 2 and D("d.filtrados.every(h => /Rondon/.test(h.municipio_uf))"))
    pg.fill("input[placeholder^='Site, ID Winity']", "RELATÓRIO DE RFI_SPSPL168"); pg.wait_for_timeout(200)
    check("busca pelo assunto", D("d.filtrados.length") == 1)
    pg.fill("input[placeholder^='Site, ID Winity']", "")
    for op in ("TIM", "VIVO"):
        pg.locator("#tabela-sites .seg button", has_text=re.compile("^" + ("TIM" if op == "TIM" else "Vivo") + "$")).click(); pg.wait_for_timeout(150)
        check(f"filtro operadora {op}", D(f"d.filtrados.length > 0 && d.filtrados.every(h => h.operadora === '{op}')"))
    pg.locator("#tabela-sites .seg button", has_text=re.compile("^Todas$")).click()
    for sit in ("Concluído", "Aguardando", "Em andamento", "Erro"):
        pg.select_option("#tabela-sites select", sit); pg.wait_for_timeout(120)
        check(f"filtro situação {sit}", D(f"d.filtrados.length > 0 && d.filtrados.every(h => h.situacao === '{sit}')"))
    check("botão Limpar filtros visível", pg.locator("#tabela-sites button", has_text="Limpar filtros").is_visible())
    pg.locator("#tabela-sites button", has_text="Limpar filtros").click(); pg.wait_for_timeout(150)
    check("Limpar filtros zera tudo", D("d.filtrados.length === d.historico.length && !d.filtroSit && !d.busca"))

    print("== Ordenação por cabeçalho")
    cols = D("d.colunas.map(c => c.campo)")
    for i, c in enumerate(cols):
        rot = pg.locator("table.tabela thead th .th-rot").nth(i)
        rot.click(); pg.wait_for_timeout(180)
        d1 = D("d.ordem.dir"); ok1 = D(f"d.ordem.campo === '{c}'")
        vals = D(f"d.filtrados.map(h => d.valorCelula(h, '{c}'))")
        ordenado = D(f"(() => {{ const v = d.filtrados.map(h => d.valorCelula(h, '{c}')); const k = d.ordem.dir === 'asc' ? 1 : -1; for (let i = 1; i < v.length; i++) if (d.comparar('{c}', v[i-1], v[i], k) > 0) return false; return true; }})()")
        n_antes = D("d.filtrados.length")
        rot.click(); pg.wait_for_timeout(180)
        d2 = D("d.ordem.dir")
        estavel = D(f"""(() => {{ const v = d.filtrados; const k = d.ordem.dir === 'asc' ? 1 : -1; const pos = new Map(d.historico.map((h, i) => [h.id, i]));
            for (let i = 1; i < v.length; i++) {{ const r = d.comparar('{c}', d.valorCelula(v[i-1], '{c}'), d.valorCelula(v[i], '{c}'), k); if (r > 0 || (r === 0 && pos.get(v[i-1].id) > pos.get(v[i].id))) return false; }} return true; }})()""")
        integro = D("new Set(d.filtrados.map(h => h.id)).size === d.historico.length && d.filtrados.length === d.historico.length")
        check(f"ordenar {c} ({d1}→{d2}) estável e sem perder itens", ok1 and ordenado and d2 != d1 and estavel and integro and n_antes == D("d.filtrados.length"))
        rot.click(); pg.wait_for_timeout(250)
        natural = D("d.ordem.campo === null && d.filtrados.map(h => h.id).join() === d.historico.map(h => h.id).join()")
        seta = pg.locator("table.tabela thead th").nth(i).locator(".seta").is_visible()
        check(f"ordenar {c} 3º clique volta à ordem da esteira (sem seta)", natural and not seta)

    print("== Filtros estilo Excel (todas as colunas)")
    for i, c in enumerate(cols):
        funil = pg.locator("table.tabela thead th button.funil").nth(i)
        funil.click(); pg.wait_for_timeout(250)
        vis = pg.locator(".filtro-pop").is_visible() and D("d.posicaoMenu.pronto")
        valores = D("d.valoresVisiveisFiltro")
        check(f"[{c}] popup abre com {len(valores)} valores", vis and len(valores) >= 1 and D(f"d.menuFiltroAberto === '{c}'"))
        pg.locator(".filtro-pop label.fp-v").first.locator("input").click(); pg.wait_for_timeout(120)
        check(f"[{c}] desmarcar tudo → 0 linhas", D("d.filtrados.length") == 0 and D(f"d.colunaTemFiltroAtivo('{c}')"))
        alvo = valores[0]
        pg.fill(".filtro-pop input[type=text]", alvo[:12]); pg.wait_for_timeout(150)
        pg.locator(".filtro-pop label.fp-v").first.locator("input").click(); pg.wait_for_timeout(120)
        check(f"[{c}] pesquisar + selecionar resultados", D("d.filtrados.length") > 0 and D(f"d.filtrados.every(h => d.valorCelula(h, '{c}').toLowerCase().includes({json.dumps(alvo[:12].lower())}))"))
        pg.fill(".filtro-pop input[type=text]", ""); pg.wait_for_timeout(100)
        check(f"[{c}] caixa 'Selecionar tudo' parcial", D("d.estadoSelecionarTudo") in ("parcial", "todos"))
        pg.locator(".filtro-pop button", has_text="Limpar filtro desta coluna").click(); pg.wait_for_timeout(100)
        check(f"[{c}] limpar filtro da coluna", not D(f"d.colunaTemFiltroAtivo('{c}')") and D("d.filtrados.length === d.historico.length"))
        val2 = D("d.valoresVisiveisFiltro[0]")
        pg.locator(".filtro-pop label.fp-v").nth(1).locator("input").click(); pg.wait_for_timeout(100)
        check(f"[{c}] desmarcar 1 valor exclui só ele", D(f"d.filtrados.every(h => d.valorCelula(h, '{c}') !== {json.dumps(val2)})") and D("d.filtrados.length") > 0)
        pg.locator(".filtro-pop .fp-op", has_text=re.compile("Z a A|Mais novos")).click(); pg.wait_for_timeout(150)
        check(f"[{c}] ordenar desc pelo popup e fechar", D(f"d.ordem.campo === '{c}' && d.ordem.dir === 'desc'") and not D("d.menuFiltroAberto"))
        funil.click(); pg.wait_for_timeout(200)
        pg.locator(".filtro-pop .fp-op", has_text=re.compile("A a Z|Mais antigos")).click(); pg.wait_for_timeout(150)
        check(f"[{c}] ordenar asc pelo popup", D(f"d.ordem.campo === '{c}' && d.ordem.dir === 'asc'"))
        funil.click(); pg.wait_for_timeout(150); pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
        check(f"[{c}] Esc fecha popup", not D("d.menuFiltroAberto"))
        D("(d.limparTodosFiltros(), 0)")
    D("(d.filtrosExcel = { operadora: ['TIM'] }, 0)"); pg.wait_for_timeout(100)
    check("funil marcado quando coluna filtrada", "on" in (pg.locator("table.tabela thead th button.funil").nth(1).get_attribute("class") or ""))
    D("(d.limparTodosFiltros(), 0)")
    n0 = pg.locator("tr.linha").count()
    pg.locator("button", has_text="Mostrar mais").click(); pg.wait_for_timeout(200)
    check("Mostrar mais (+20)", pg.locator("tr.linha").count() == n0 + 20, (n0, pg.locator("tr.linha").count()))
    check("limite padrão 15 linhas", n0 == 15 and D("d.LIMITE_PADRAO") == 15, n0)
    total = D("d.filtrados.length")
    check("rodapé 'Mostrando X de Y sites'", pg.locator("#rodape-tabela").inner_text().startswith(f"Mostrando {n0 + 20} de {total} sites"), pg.locator("#rodape-tabela").inner_text())
    pg.locator("#tabela-sites button", has_text="Mostrar todos").click(); pg.wait_for_timeout(250)
    check("Mostrar todos exibe todas as linhas", pg.locator("tr.linha").count() == total and not pg.locator("#tabela-sites button", has_text="Mostrar mais").is_visible(), (pg.locator("tr.linha").count(), total))
    # com tudo à mostra, ordenar não pode sumir com nenhum site
    for c in cols:
        D(f"(d.ordenarPor('{c}', 'desc'), 0)"); pg.wait_for_timeout(60)
        ids_tela = pg.evaluate("[...document.querySelectorAll('tr.linha td:nth-child(3)')].map(td => td.textContent.trim()).sort().join()")
        check(f"[{c}] ordenado com Mostrar todos: nenhum site some da tela", ids_tela == D("d.historico.map(h => h.site_id).sort().join()"))
    pg.locator("#tabela-sites button", has_text="Mostrar menos").click(); pg.wait_for_timeout(250)
    check("Mostrar menos volta a 15", pg.locator("tr.linha").count() == 15 and pg.locator("#tabela-sites button", has_text="Mostrar todos").is_visible())
    D("(d.ordenarPor('site_id'), d.limite = 60, 0)")
    pg.locator("table.tabela thead th .th-rot").nth(0).click(); pg.wait_for_timeout(100)
    D("(d.busca = 'x', 0)"); pg.wait_for_timeout(100)
    D("(d.limparTodosFiltros(), 0)"); pg.wait_for_timeout(150)
    check("Limpar filtros também zera ordenação e limite", D("d.ordem.campo === null && d.limite === 15") and pg.locator("tr.linha").count() == 15
          and D("d.filtrados.map(h => h.id).join() === d.historico.map(h => h.id).join()"))

    print("== Visão geral")
    for per in ("30 dias", "14 dias", "7 dias", "Desde o início"):
        pg.locator("section:visible .seg button", has_text=per).first.click(); pg.wait_for_timeout(150)
    check("períodos do gráfico", D("d.periodo") == "tudo")
    pg.locator("button.group", has_text="Erro").first.click(); pg.wait_for_timeout(200)
    check("legenda da rosca filtra situação", D("d.filtroSit") == "Erro")
    D("(d.limparTodosFiltros(), 0)")
    check("KPIs numéricos", D("d.kpis.every(k => Number.isFinite(k.valor))"))

    print("== Números animados com API lenta (regressão: travava tudo em 0)")
    # página nova com a API respondendo 450 ms depois: o x-effect roda primeiro com 0 → 0 e depois com o valor real
    pg2 = ctx.new_page()
    pg2.on("pageerror", lambda e: erros_console.append("pageerror(lenta): " + str(e)))
    pg2.add_init_script("window.__MOCK_ATRASO_MS = 450")
    pg2.goto(HTML.as_uri())
    pg2.wait_for_function("window.Alpine && document.querySelectorAll('tr.linha').length > 0", timeout=30000)
    pg2.wait_for_timeout(2600)  # > 1400 ms da 1ª animação + atraso
    tela = pg2.evaluate("""(() => { const d = Alpine.$data(document.querySelector('[x-data]'));
      const kpi = [...document.querySelectorAll('[data-num=kpi]')].map(e => e.textContent.trim());
      const filas = [...document.querySelectorAll('[data-num=fila]')].map(e => e.textContent.trim());
      const pct = document.querySelector('[data-num=pct]').textContent.trim();
      return { kpi, kpiEsp: d.kpis.map(k => String(k.valor)), filas, filasEsp: d.filas.map(f => String((d.pastas[f.chave] || []).length)), pct, pctEsp: d.pctConcluido + '%' }; })()""")
    check("KPIs mostram o valor da API (não 0)", tela["kpi"] == tela["kpiEsp"] and any(v != "0" for v in tela["kpi"]), tela)
    check("contadores das filas = API", tela["filas"] == tela["filasEsp"] and any(v != "0" for v in tela["filas"]), tela)
    check("% da rosca = API", tela["pct"] == tela["pctEsp"] and tela["pct"] != "0%", tela)
    # unidade: 0 → 0 e, 50 ms depois, 0 → 12; depois troca no meio da animação (12 → 30 → 7)
    r = pg2.evaluate("""() => new Promise((ok) => { const el = document.createElement('div'); el.textContent = '0'; document.body.appendChild(el);
      animarNumero(el, 0, '%'); const sem = !el._raf && el.textContent === '0%';
      setTimeout(() => animarNumero(el, 12, '%'), 50);
      setTimeout(() => { const a = el.textContent; animarNumero(el, 30); setTimeout(() => animarNumero(el, 7), 200);
        setTimeout(() => ok({ sem, a, fim: el.textContent, raf: el._raf }), 1500); }, 1700); })""")
    check("animarNumero 0→0 escreve na hora, sem laço de rAF", r["sem"], r)
    check("animarNumero 0→12 termina em 12", r["a"] == "12%", r)
    check("animarNumero trocado no meio termina no último alvo", r["fim"] == "7" and not r["raf"], r)
    pg2.close()

    print("== Fluxo das filas: cartão filtra a tabela, chip abre a pasta")
    ir("visao"); D("(d.limparTodosFiltros(), 0)")
    pg.locator(".fila-card[data-fila='02_Pendencias']").click(); pg.wait_for_timeout(200)
    check("cartão 02 filtra a tabela pela fila", D("d.filtroFila") == "02_Pendencias" and D("d.filtrados.length > 0 && d.filtrados.every(h => h.etapa_pasta === '02_Pendencias')")
          and pg.locator("#pill-fila").is_visible(), D("d.filtrados.length"))
    check("filtro de fila conta em Limpar filtros", D("d.temFiltroAtivo()"))
    pg.locator(".fila-card[data-fila='02_Pendencias']").click(); pg.wait_for_timeout(150)
    check("clicar de novo tira o filtro", D("d.filtroFila") == "")
    chip = pg.locator(".fila-card[data-fila='03_Pronto_para_Envio'] button.chip-fila[data-pasta]").first
    alvo = chip.get_attribute("data-pasta")
    chip.click()
    pg.wait_for_function("Alpine.$data(document.querySelector('[x-data]')).pastaAberta !== ''", timeout=8000); pg.wait_for_timeout(200)
    check("chip abre a gaveta da pasta", D("d.gaveta") and D("d.pastaAberta") == alvo and D("d.filtroFila") == "", (alvo, D("d.pastaAberta")))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    mais = pg.locator(".fila-card button.chip-fila:not([data-pasta])").filter(has_text=re.compile(r"^\+\d+$"))
    if mais.count():
        fila_mais = mais.first.evaluate("e => e.closest('.fila-card').dataset.fila")
        mais.first.click(); pg.wait_for_timeout(200)
        check("chip +N filtra a fila na tabela", D("d.filtroFila") == fila_mais, fila_mais)
        D("(d.limparTodosFiltros(), 0)")
    D("(d.abrirPasta('99_99_9999_PASTA_SN-XYZ1', '01_Entrada'), 0)"); pg.wait_for_timeout(400)
    check("pasta sem linha no histórico abre gaveta mínima", D("d.gaveta") and D("d.siteSel.site_id") == "SN-XYZ1" and D("d.siteSel.operadora") == "TIM")
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)

    print("== Gaveta: MSINP ciclo completo (02 -> Energia Cliente -> 01 -> FLY Aceitar Site -> 03 -> Elaborar Kit -> 04)")
    abrir_site("MSINP")
    check("MSINP inicia em 02_Pendencias", D("d.etapaPasta") == "02_Pendencias" and "02_Pendencias" in pg.inner_text("#gav-pasta"))
    check("botão energia cliente visível para MSINP em 02", pg.locator("#btn-energia-cliente").is_visible())

    # Clica em Responsabilidade do Cliente -> Move para 01_Entrada
    pg.locator("#btn-energia-cliente").click(); t = toast(); limpa_toast(); pg.wait_for_timeout(200)
    check("clique energia cliente moveu para 01_Entrada", D("d.etapaPasta") == "01_Entrada")

    # Worker do FLY processa MSINP e avança para 03_Pronto_para_Envio (Aceitar Site)
    pg.wait_for_timeout(700)
    abrir_site("MSINP")
    check("MSINP avançou no FLY para 03_Pronto_para_Envio", D("d.etapaPasta") == "03_Pronto_para_Envio")
    check("gaveta mostra ID Cliente", "Cliente MSINP" in pg.inner_text("#gav-ids"))
    check("gaveta mostra pasta + fila", "05_11_2026_MSSDR001_A_MSINP" in pg.inner_text("#gav-pasta") and "03_Pronto_para_Envio" in pg.inner_text("#gav-pasta"))
    check("gaveta mostra assunto", pg.locator("#gav-assunto").is_visible())
    check("linha do tempo carregada", D("d.linhaTempo.length") >= 2)
    btn = pg.locator("#btn-docusign")
    check("DocuSign travado pelo Elaborar Kit", btn.is_disabled() and "Bloqueado" in btn.inner_text(), btn.inner_text())
    kit = pg.locator(".arq[data-nome='.aguardando_elaborar_kit_docusign_bloqueado.txt']")
    check("marcador do kit = bloqueio / botão Liberar", kit.get_attribute("data-tipo") == "bloqueio" and kit.locator("button").inner_text() == "Liberar")
    kit.locator("button").click(); t = toast(); limpa_toast(); pg.wait_for_timeout(300)
    lib = pg.locator(".arq[data-nome='.elaborar_kit_conferido.txt']")
    check("liberação gravada e classificada como liberação (não bloqueio)", t[0] == "Bloqueio removido" and lib.count() == 1 and lib.get_attribute("data-tipo") == "liberacao", t)
    check("DocuSign liberado após remover bloqueio", btn.is_enabled() and "Enviar ao DocuSign" in btn.inner_text(), btn.inner_text())
    btn.click(); t = toast(); pg.wait_for_timeout(300)
    corpo = D("window.__mockPayloads.filter(p => p.url === '/vigia/executar-docusign').slice(-1)[0].corpo")
    check("envio direto DocuSign OK", t == ["DocuSign enviado", False], t)
    check("payload DocuSign completo", corpo == {"pasta_nome": "05_11_2026_MSSDR001_A_MSINP", "operadora": "VIVO", "motor": "api", "headless": True, "modo": "direto"}, corpo)
    check("pasta foi para 04 e botão trava", D("d.etapaPasta") == "04_Concluidos" and "Já concluído" in btn.inner_text(), btn.inner_text())
    limpa_toast()

    print("== Gaveta: MALBA já liberado + marcadores informativos + modo interativo")
    ir("config"); pg.locator("button", has_text="Interativo").click(); pg.locator("button", has_text="Salvar alterações").click(); t = toast(); limpa_toast()
    check("salvar modo interativo", D("d.config.docu") == "interativo" and "interativo" in t[0], t)
    abrir_site("MALBA")
    check("liberação do kit não trava o botão", pg.locator(".arq[data-nome='.elaborar_kit_conferido.txt']").get_attribute("data-tipo") == "liberacao" and pg.locator("#btn-docusign").is_enabled())
    check(".docusign_falhou.txt = informativo", pg.locator(".arq[data-nome='.docusign_falhou.txt']").get_attribute("data-tipo") == "info")
    check("botão mostra rascunho (interativo)", "rascunho" in pg.locator("#btn-docusign").inner_text().lower())
    pg.locator("#btn-docusign").click(); t = toast(); limpa_toast(); pg.wait_for_timeout(300)
    check("DocuSign interativo → rascunho", t == ["Rascunho DocuSign criado (modo interativo)", False] and pg.locator(".arq[data-nome='.docusign_rascunho.txt']").count() == 1, t)
    inf = pg.locator(".arq[data-nome='.docusign_falhou.txt']")
    inf.locator("button").click(); t = toast(); limpa_toast(); pg.wait_for_timeout(300)
    check("remover marcador informativo", t[0] == "Marcador removido" and pg.locator(".arq[data-nome='.docusign_falhou.txt']").count() == 0, t)
    ir("config"); pg.locator("button", has_text="Enviar direto").click(); pg.locator("button", has_text="Salvar alterações").click(); toast(); limpa_toast()
    check("volta modo direto", D("d.config.docu") == "direto")

    print("== Energia de responsabilidade do cliente (somente Vivo na fila 02)")
    abrir_site("SN-TMEN1")
    check("botão energia cliente oculto para TIM em 02", not pg.locator("#btn-energia-cliente").is_visible())
    abrir_site("MSINP")
    check("botão energia cliente oculto para Vivo concluído", not pg.locator("#btn-energia-cliente").is_visible())
    abrir_site("SP0EN")
    check("botão energia cliente visível para Vivo em 02 (SP0EN)", pg.locator("#btn-energia-cliente").is_visible())
    box_docu = pg.locator("#btn-docusign").bounding_box()
    box_ener = pg.locator("#btn-energia-cliente").bounding_box()
    check("botão energia cliente posicionado abaixo do botão roxo (#btn-docusign)", box_ener["y"] > box_docu["y"] + box_docu["height"] - 5, f"y_ener={box_ener['y']}, y_docu={box_docu['y']}")
    pg.locator("#btn-energia-cliente").click(); t = toast(); limpa_toast(); pg.wait_for_timeout(300)
    p_ener = D("window.__mockPayloads.filter(p => p.url === '/vigia/energia-responsabilidade-cliente').slice(-1)[0].corpo")
    check("clique energia cliente sanou e moveu para 01_Entrada", ("energia do cliente" in t[0].lower() or "responsabilidade" in t[0].lower()) and D("d.etapaPasta") == "01_Entrada", t)
    check("payload energia cliente (pasta/operadora)", p_ener["pasta_nome"].endswith("SP0EN") and p_ener["operadora"] == "VIVO", p_ener)
    check("marcador .energia_responsabilidade_cliente.txt listado", pg.locator(".arq[data-nome='.energia_responsabilidade_cliente.txt']").count() == 1)
    check("botão energia cliente oculto após mover para 01", not pg.locator("#btn-energia-cliente").is_visible())

    print("== Upload .xlsx (02 → sanado) e .pdf, exclusão")
    abrir_site("PAMJ5")
    check("pasta em 02", D("d.etapaPasta") == "02_Pendencias")
    for nome in (".aguardando_template.txt", ".sem_template_energia.txt"):
        m = pg.locator(f".arq[data-nome='{nome}']")
        check(f"{nome} = pendência de template de energia", m.count() == 1 and m.get_attribute("data-tipo") == "pendencia"
              and "template de energia" in m.inner_text() and "informativo" not in m.inner_text(), m.inner_text() if m.count() else "ausente")
    check("DocuSign travado fora da fila 03", pg.locator("#btn-docusign").is_disabled() and "Só na fila 03" in pg.locator("#btn-docusign").inner_text())
    pg.set_input_files("aside input[type=file]", str(XLSX)); t = toast(); limpa_toast(); pg.wait_for_timeout(300)
    up = D("window.__mockPayloads.filter(p => p.url === '/vigia/anexar-arquivo').slice(-1)[0].corpo")
    check("upload .xlsx sanou pendência", t[0].startswith("Pendência sanada") and D("d.etapaPasta") == "01_Entrada", t)
    check("payload upload (etapa/pasta/nome/base64)", up["etapa"] == "02_Pendencias" and up["pasta_nome"].endswith("PAMJ5") and up["nome_arquivo"] == XLSX.name and "base64" in up["conteudo_base64"], up)
    check("xlsx listado na pasta", pg.locator(f".arq[data-nome='{XLSX.name}']").count() == 1)
    abrir_site("SP4GU")
    m = pg.locator(".arq[data-nome='.sem_frente_no_fly.txt']")
    check(".sem_frente_no_fly.txt = aguardando Liberar RFI", m.count() == 1 and m.get_attribute("data-tipo") == "pendencia" and "Liberar RFI" in m.inner_text(), m.inner_text() if m.count() else "ausente")
    pg.set_input_files("aside input[type=file]", str(PDF)); t = toast(); limpa_toast(); pg.wait_for_timeout(300)
    check("upload .pdf anexado", "PPI_SP4GU.pdf" in t[0] and pg.locator(".arq[data-nome='PPI_SP4GU.pdf']").count() == 1, t)
    check("tamanho/mtime do arquivo exibidos", "KB" in pg.locator(".arq[data-nome='PPI_SP4GU.pdf']").inner_text())
    pg.set_input_files("aside input[type=file]", str(TXT)); t = toast(); limpa_toast()
    check("upload .txt recusado", t[1] is True and ".xlsx" in t[0], t)
    pg.locator(".arq[data-nome='PPI_SP4GU.pdf'] button").click(); t = toast(); limpa_toast(); pg.wait_for_timeout(300)
    check("excluir arquivo", t[0] == "Arquivo excluído" and pg.locator(".arq[data-nome='PPI_SP4GU.pdf']").count() == 0, t)
    check("DocuSign travado em 01", pg.locator("#btn-docusign").is_disabled())

    print("== Gaveta: marcador de envelope em 04")
    sig04 = D("(d.historico.find(h => h.etapa_pasta === '04_Concluidos' && h.pasta_nome) || {}).site_id")
    abrir_site(sig04)
    m = pg.locator(".arq[data-nome='.docusign_envelope.txt']")
    check(".docusign_envelope.txt = envelope já enviado", m.count() == 1 and m.get_attribute("data-tipo") == "info" and "Envelope DocuSign já enviado" in m.inner_text(), (sig04, m.inner_text() if m.count() else "ausente"))
    print("== Gaveta: envelope_id, FLY, estados vazios")
    abrir_site("MTW27")
    check("envelope_id exibido", "3f9c2a1e" in pg.inner_text("#gav-envelope"))
    pg.locator("#btn-gav-fly").click(); pg.wait_for_function("!Alpine.$data(document.querySelector('[x-data]')).fly.carregando", timeout=8000); pg.wait_for_timeout(200)
    check("botão FLY da gaveta consulta com sigla + detentora", D("d.aba") == "fly" and D("d.fly.consultado") == "MTW27" and D("d.fly.det") == "MTRSR003_B" and pg.locator("#fly-resultado").is_visible())
    abrir_site("SN-CGM9J5")
    check("botão FLY desabilitado para TIM", pg.locator("#btn-gav-fly").is_disabled())
    D("(d.historico.unshift({ id: 'x1', operadora: 'VIVO', site_id: 'SEMPASTA', id_winity: 'XXXX001_A', id_operadora: 'SEMPASTA', municipio_uf: '-', situacao: 'Erro', etapa_atual: '02 · Pendências', ultimo_detalhe: '', data_hora: '09/11/2026 10:00', pasta_nome: 'nao_existe', etapa_pasta: '02_Pendencias' }), 0)")
    ir("visao"); D("(d.limparTodosFiltros(), 0)"); pg.fill("input[placeholder^='Site, ID Winity']", "SEMPASTA"); pg.wait_for_timeout(200)
    pg.locator("tr.linha", has_text="SEMPASTA").first.click(); pg.wait_for_timeout(600)
    check("pasta inexistente: estados vazios + DocuSign travado", pg.locator("#gav-tl-vazia").is_visible() and "não encontrada" in pg.inner_text("#gav-arq-vazia") and pg.locator("#btn-docusign").is_disabled())
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    check("Esc fecha a gaveta", not D("d.gaveta"))
    D("(d.historico.shift(), d.limparTodosFiltros(), 0)")

    print("== Lote VIVO e TIM")
    ir("lote")
    for op in ("VIVO", "TIM"):
        pg.locator("section:visible .seg button", has_text=re.compile("^" + ("Vivo" if op == "VIVO" else "TIM") + "$")).first.click()
        for et, rot in (("buscar", "Só procurar"), ("pastas", "Criar pastas"), ("fly", "Até o FLY"), ("docusign", "Até o DocuSign")):
            pg.locator("button.opcao", has_text=rot).click()
            texto = ("SPSPL168_COLLO1, SP4GU\nPAMJX004_A, PAMJ5\nMTRSR003_B, MTW27\nNAOEXISTE001, ZZZZ9\nSOID001_A" if op == "VIVO"
                     else "MTBRX001_COLLO1; SN-BBGMK4\nMSCMP009_B\tSN-CGM9J5\nNAOEXISTE002, SN-ZZZ")
            pg.fill("textarea", texto); pg.wait_for_timeout(100)
            if op == "VIVO":
                check(f"[{op}/{et}] aviso de linha sem ID", pg.locator("#lote-sem-id").is_visible() and "SOID001_A" in pg.inner_text("#lote-sem-id"))
            pg.locator("button", has_text="Executar lote").click()
            pg.wait_for_function("!Alpine.$data(document.querySelector('[x-data]')).lote.rodando", timeout=10000); pg.wait_for_timeout(250)
            body = D("window.__mockPayloads.filter(p => p.url === '/vigia/executar-lote').slice(-1)[0].corpo")
            r = D("d.lote.resultado")
            sts = [x["status"] for x in r["resultados"]]
            check(f"[{op}/{et}] payload", body["operadora"] == op and body["etapa"] == et and len(body["sites"]) == len(texto.split("\n")), body)
            check(f"[{op}/{et}] resultados renderizados", pg.locator(".lote-item").count() == len(sts) and r["etapa"] == et, sts)
            check(f"[{op}/{et}] observação exibida", "modo interativo" in pg.inner_text("#lote-observacao"))
            check(f"[{op}/{et}] NÃO ENCONTRADO com classe de erro", "st-err" in pg.locator(".lote-item", has_text="NÃO ENCONTRADO").locator(".st").get_attribute("class"))
            pills = pg.locator("#lote-resultado").locator("xpath=ancestor::div[contains(@class,'card')]").locator(".pill").all_inner_texts()
            check(f"[{op}/{et}] contagem do servidor", all(any(f"{k} · {v}" in p for p in pills) for k, v in r["contagem"].items()), (pills, r["contagem"]))
            if et in ("fly", "docusign"):
                check(f"[{op}/{et}] em segundo plano exibido", len(r["em_segundo_plano"]) > 0 and pg.locator("#lote-segundo-plano").is_visible())
            else:
                check(f"[{op}/{et}] sem segundo plano", not pg.locator("#lote-segundo-plano").is_visible())
            if et == "buscar":
                check(f"[{op}/{et}] status só busca", "ENCONTRADO (só busca)" in sts)
            else:
                check(f"[{op}/{et}] pasta/fila exibidas", pg.locator(".lote-item .lote-pasta").first.is_visible() and pg.locator(".lote-item .lote-etapa").first.is_visible())
            if op == "VIVO":
                check(f"[{op}/{et}] PULADO amarelo e ERRO vermelho", "st-warn" in pg.locator(".lote-item", has_text="PULADO").locator(".st").get_attribute("class")
                      and "st-err" in pg.locator(".lote-item", has_text="SOID001_A").locator(".st").get_attribute("class"))
            if op == "TIM" and et in ("fly", "docusign"):
                check(f"[{op}/{et}] NDD exibida", pg.locator(".lote-item .lote-ndd").first.is_visible())
            limpa_toast()
    D("(d.lote.operadora = 'CLARO', 0)"); pg.fill("textarea", "A, B"); pg.locator("button", has_text="Executar lote").click()
    pg.wait_for_function("!Alpine.$data(document.querySelector('[x-data]')).lote.rodando", timeout=10000); t = toast(); limpa_toast()
    check("lote com erro 400 mostra detail", t[1] and "fora do lote" in t[0], t)
    D("(d.lote.operadora = 'VIVO', 0)")
    pg.fill("textarea", ""); pg.wait_for_timeout(100)
    check("Executar lote desabilitado sem sites", pg.locator("button", has_text="Executar lote").is_disabled())

    print("== Consulta FLY")
    ir("fly")

    def consulta(sigla, det=""):
        pg.fill("input[placeholder^='Sigla Vivo']", sigla); pg.fill("input[placeholder^='ID detentora']", det)
        pg.locator("form button").click()
        pg.wait_for_function("!Alpine.$data(document.querySelector('[x-data]')).fly.carregando", timeout=8000); pg.wait_for_timeout(250)
    consulta("bampe", "baslv010")
    check("encontrado e pronto (sigla em maiúsculas)", pg.locator("#fly-resultado").is_visible() and "Liberado para DocuSign" in pg.inner_text("#fly-resultado") and D("d.idxFly") == 8)
    check("id_detentora enviado", D("window.__mockStats['GET /fly/consultar-estagio/{x}']") >= 1)
    check("ação recomendada exibida", "ENVIAR" in pg.inner_text("#fly-acao"))
    check("RFI anexado exibido", "BAMPE_RFI_V001.pdf" in pg.inner_text("#fly-resultado"))
    consulta("MTW73")
    check("sem RFI → aviso", pg.locator("#fly-sem-rfi").is_visible() and "DocuSign aguardando" in pg.inner_text("#fly-resultado"))
    consulta("SP0VO")
    check("estágio fora da régua exibido", "Validar Projeto Básico" in pg.inner_text("#fly-estagio") and "fora da régua" in pg.inner_text("#fly-estagio"))
    consulta("ZZZZ9")
    check("encontrado=false → cartão não encontrado", pg.locator("#fly-nao-encontrado").is_visible() and not pg.locator("#fly-resultado").is_visible()
          and "não localizado" in pg.inner_text("#fly-nao-encontrado") and "CONFERIR" in pg.inner_text("#fly-nao-encontrado"))
    consulta("ERRO1"); t = toast(); limpa_toast()
    check("HTTP 500 → cartão de erro + aviso", pg.locator("#fly-erro").is_visible() and "500" in pg.inner_text("#fly-erro") and t[1], t)
    pg.locator("section:visible button.chip", has_text="MALBA").click()
    pg.wait_for_function("!Alpine.$data(document.querySelector('[x-data]')).fly.carregando", timeout=8000); pg.wait_for_timeout(200)
    check("atalho de sigla", D("d.fly.r.estagio") == "Revisar RFI" and not pg.locator("#fly-erro").is_visible())

    print("== Configurações")
    ir("config")
    for pid in D("d.perfis.map(p => p.id)"):
        pg.locator("button.opcao", has_text=D(f"d.perfis.find(p => p.id === '{pid}').nome")).first.click()
        check(f"perfil {pid}", D("d.config.perfil") == pid)
    check("perfil 'triagem' (não suportado pelo worker) removido", "triagem" not in D("d.perfis.map(p => p.id)"))
    for nome, mid in (("Só rascunho", "sem_enviar"), ("Interativo", "interativo"), ("Enviar direto", "direto")):
        pg.locator("button", has_text=nome).first.click(); check(f"modo DocuSign {mid}", D("d.config.docu") == mid)
    for nome, nid in (("Manual", "manual"), ("Autônomo", "autonomo"), ("Conferência", "conferencia")):
        pg.locator(".seg button", has_text=nome).first.click(); check(f"NDD {nid}", D("d.config.ndd") == nid)
    ek = D("d.config.elaborar_kit"); pg.locator("button.troca").click(); check("toggle Elaborar Kit", D("d.config.elaborar_kit") == (not ek))
    opts = pg.locator("#cfg-caixa option").evaluate_all("o => o.map(x => x.value)")
    check("caixa: oficial/pessoal/outra/teste", all(x in opts for x in ("oficial", "pessoal", "outra", "teste")), opts)
    for cx in ("pessoal", "outra", "teste", "oficial"):
        pg.select_option("#cfg-caixa", cx); check(f"caixa {cx}", D("d.config.caixa") == cx)
    pg.select_option("#cfg-caixa", "teste")
    pg.fill("label:has-text('Intervalo') input", "5"); pg.fill("label:has-text('Horas retroativas') input", "48")
    pg.locator("button", has_text="Salvar alterações").click(); t = toast(); limpa_toast()
    cfg = D("window.__mockPayloads.filter(p => p.url === '/vigia/config').slice(-1)[0].corpo")
    check("salvar config: payload completo", cfg["perfil"] == "tim" and cfg["docu"] == "direto" and cfg["ndd"] == "conferencia" and cfg["caixa"] == "teste"
          and cfg["intervalo_min"] == 5 and cfg["horas_retroativas"] == 48 and cfg["elaborar_kit"] == (not ek) and "ids_processados" not in cfg, cfg)
    D("(d.carregar(), 0)"); pg.wait_for_timeout(500)
    check("config persistida após recarregar", D("d.config.caixa") == "teste" and D("d.config.horas_retroativas") == 48)
    pg.evaluate("fetch('/vigia/config', { method: 'POST', body: JSON.stringify({ caixa: 'especialista@empresa.example' }) })"); pg.wait_for_timeout(100)
    D("(d.carregar(), 0)"); pg.wait_for_timeout(500)
    check("caixa desconhecida preservada", "especialista@empresa.example" in pg.locator("#cfg-caixa option").evaluate_all("o => o.map(x => x.value)") and pg.locator("#cfg-caixa").input_value() == "especialista@empresa.example")
    D("(d.config.elaborar_kit = true, d.config.caixa = 'oficial', 0)"); pg.locator("button", has_text="Salvar alterações").click(); toast(); limpa_toast()
    pg.fill("label:has-text('Horas retroativas') input", "0"); pg.locator("button", has_text="Salvar alterações").click(); toast(); limpa_toast()
    check("horas inválidas → 36", D("d.config.horas_retroativas") == 36)

    print("== Credenciais FLY (Vivo)")
    check("card credenciais FLY visível", pg.locator("#card-fly-credenciais").is_visible())
    check("campo usuário preenchido", pg.locator("#cfg-fly-user").input_value() != "")
    check("campo senha tipo password inicial", pg.locator("#cfg-fly-pass").get_attribute("type") == "password")

    # Toggle visibilidade da senha
    pg.locator("#card-fly-credenciais button[title='Ver senha']").click(); pg.wait_for_timeout(100)
    check("toggle ver senha -> text", pg.locator("#cfg-fly-pass").get_attribute("type") == "text")
    pg.locator("#card-fly-credenciais button[title='Ocultar senha']").click(); pg.wait_for_timeout(100)
    check("toggle ocultar senha -> password", pg.locator("#cfg-fly-pass").get_attribute("type") == "password")

    # Teste de Login (sucesso no mock)
    pg.locator("#btn-testar-fly").click()
    pg.wait_for_function("!Alpine.$data(document.querySelector('[x-data]')).flyCreds.testando", timeout=5000)
    check("teste login sucesso status", D("d.flyCreds.statusTeste") == "sucesso")

    # Teste de Login (falha quando senha contém 'invalida')
    pg.fill("#cfg-fly-pass", "senha_invalida")
    pg.locator("#btn-testar-fly").click()
    pg.wait_for_function("!Alpine.$data(document.querySelector('[x-data]')).flyCreds.testando", timeout=5000)
    check("teste login erro status", D("d.flyCreds.statusTeste") == "erro")

    # Salvar novas credenciais
    limpa_toast()
    pg.fill("#cfg-fly-user", "novo_gestor_fly")
    pg.fill("#cfg-fly-pass", "NovaSenha@2026")
    pg.locator("#btn-salvar-fly").click()
    pg.wait_for_function("!Alpine.$data(document.querySelector('[x-data]')).flyCreds.salvando", timeout=5000)
    t = toast(); limpa_toast()
    check("salvar credenciais fly toast", "salvas" in t[0].lower() and not t[1])
    check("usuário atualizado no Alpine", D("d.flyCreds.usuario") == "novo_gestor_fly")
    check("senha limpa do campo por segurança", pg.locator("#cfg-fly-pass").input_value() == "")
    D("(d.config.perfil = 'xpto', 0)"); pg.locator("button", has_text="Salvar alterações").click(); t = toast(); limpa_toast()
    check("perfil inválido bloqueia salvar", t[1] and "perfil" in t[0])
    D("(d.config.perfil = 'vivo_tim_ndd', 0)")

    print("== Temas")
    for tema in ("winity", "claro", "ambar", "grafite", "violeta"):
        pg.locator("button.opcao", has_text=D(f"d.temas.find(t => t.id === '{tema}').nome")).first.click(); pg.wait_for_timeout(250)
        check(f"tema {tema}", pg.evaluate("document.documentElement.dataset.acento") == tema and pg.evaluate("localStorage.getItem('vigia_tema')") == tema)
        ir("visao"); pg.wait_for_timeout(250); ir("config")
    pg.locator("button.opcao", has_text="Âmbar").first.click(); pg.reload()
    pg.wait_for_function("window.Alpine && document.querySelectorAll('tr.linha').length > 0", timeout=30000)
    check("tema persiste após recarregar", pg.evaluate("document.documentElement.dataset.acento") == "ambar")
    D("(d.trocarAcento('violeta'), 0)")

    print("== Terminal")
    ir("terminal"); pg.wait_for_timeout(300)
    check("logs iniciais", D("d.logs.length") >= 16 and pg.locator(".term-l").count() >= 16)
    check("contador X de Y", re.search(r"\d+ de \d+ linhas", pg.inner_text("#term-contagem")))
    for o, rot in (("VIVO", "Vivo"), ("TIM", "TIM")):
        pg.locator("section:visible .seg button", has_text=re.compile("^" + rot + "$")).last.click(); pg.wait_for_timeout(100)
        check(f"terminal operadora {o}", D(f"d.logsFiltrados.length > 0 && d.logsFiltrados.every(l => l.operadora === '{o}')"))
    pg.locator("section:visible .seg button", has_text=re.compile("^Tudo$")).click()
    for n in ("OK", "INFO", "WARN", "ERRO"):
        pg.locator("section:visible .seg button", has_text=re.compile("^" + n + "$")).click(); pg.wait_for_timeout(100)
        check(f"terminal nível {n}", D(f"d.logsFiltrados.length > 0 && d.logsFiltrados.every(l => l.nivel === '{n}')"))
    pg.locator("section:visible .seg button", has_text=re.compile("^Todos$")).click()
    pg.fill("input[placeholder='grep…']", "sp0vo"); pg.wait_for_timeout(100)
    check("grep case-insensitive", D("d.logsFiltrados.length > 0 && d.logsFiltrados.every(l => /sp0vo/i.test(l.mensagem))"))
    pg.fill("input[placeholder='grep…']", "zzzz-nada"); pg.wait_for_timeout(100)
    check("grep sem resultado → estado vazio", pg.locator("#term-vazio").is_visible() and "filtro" in pg.inner_text("#term-vazio"))
    pg.fill("input[placeholder='grep…']", "")
    pg.locator("button", has_text="Checar filas agora").click(); t = toast(); limpa_toast(); pg.wait_for_timeout(300)
    check("Checar filas agora", t[0].startswith("Filas checadas") and D("d.logs.some(l => /Status Filas/.test(l.mensagem))"), t)
    pg.locator("button", has_text="Pausar").click(); n_antes = D("d.logs.length")
    pg.wait_for_function("Alpine.$data(document.querySelector('[x-data]')).pendentes.length > 0", timeout=20000)
    check("pausado acumula pendentes", D("d.logs.length") == n_antes and "Retomar" in pg.locator("button", has_text="Retomar").inner_text() and "pausado" in pg.inner_text("#term-contagem"))
    pend = D("d.pendentes.length"); pg.locator("button", has_text="Retomar").click(); pg.wait_for_timeout(150)
    check("retomar despeja pendentes", D("d.logs.length") >= n_antes + pend and D("d.pendentes.length") == 0)
    for _ in range(10): D("d.logs.push({ id: 'f' + Math.random(), timestamp: '00:00:00', nivel: 'INFO', origem: 'TESTE', operadora: '', mensagem: 'linha de enchimento' })")
    pg.wait_for_timeout(200)
    pg.evaluate("(() => { const t = Alpine.$data(document.querySelector('[x-data]')).$refs.term; t.scrollTop = 0; t.dispatchEvent(new Event('scroll')); })()"); pg.wait_for_timeout(200)
    check("rolar para cima desliga auto-rolagem", not D("d.autoScroll") and pg.locator("button.ir-fim").is_visible())
    pg.locator("button.ir-fim").click(); pg.wait_for_timeout(300)
    check("Ir para o fim", D("d.autoScroll") and pg.evaluate("(() => { const t = Alpine.$data(document.querySelector('[x-data]')).$refs.term; return t.scrollHeight - t.scrollTop - t.clientHeight < 40; })()"))
    pg.locator("button", has_text="Auto-rolagem").click(); check("toggle auto-rolagem off", not D("d.autoScroll"))
    pg.locator("button", has_text="Rolagem livre").click(); check("toggle auto-rolagem on", D("d.autoScroll"))
    pg.locator("section:visible button", has_text=re.compile("^\\s*Copiar")).click(); t = toast(); limpa_toast()
    check("copiar logs", "linhas copiadas" in t[0] and not t[1], t)
    pg.locator("section:visible button", has_text="Limpar").click(); pg.wait_for_timeout(100)
    check("limpar terminal", D("d.logs.length") == 0 and pg.locator("#term-vazio").is_visible() and "Aguardando" in pg.inner_text("#term-vazio"))
    pg.wait_for_function("Alpine.$data(document.querySelector('[x-data]')).logs.length > 0", timeout=20000)
    check("stream continua após limpar (desde_id)", D("d.logs.length") > 0)
    ir("visao"); pg.locator("button", has_text=re.compile("^Terminal$")).click(); pg.wait_for_timeout(200)
    check("atalho Atividade → Terminal", D("d.aba") == "terminal")

    print("== Logs: desde_id fora do buffer não duplica")
    antes = D("d.logs.length")
    pg.evaluate("(async () => { const d = Alpine.$data(document.querySelector('[x-data]')); d.termPausado = false; d.ultimoLog = 'log_99999999'; await d.buscarLogs(); await d.buscarLogs(); })()")
    pg.wait_for_timeout(300)
    check("sem ids repetidos no terminal", D("new Set(d.logs.map(l => l.id)).size === d.logs.length"), (antes, D("d.logs.length")))
    print("== Intervalos de polling")
    st = D("window.__mockStats")
    check("polling de logs ativo (3 s)", st.get("GET /vigia/logs", 0) >= 5, st)

    nav.close()

falhas = [r for r in resultados if not r[1]]
print(f"\n{len(resultados) - len(falhas)}/{len(resultados)} verificações OK · {len(erros_console)} erro(s) de console")
for e in erros_console[:30]:
    print("  CONSOLE:", e)
for f in falhas:
    print("  FALHA:", f[0], f[2])
sys.exit(1 if falhas or erros_console else 0)
