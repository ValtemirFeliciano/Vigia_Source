/* Dados de exemplo: substitui a API do worker (mesmos endpoints e mesmos contratos do servidor) para o painel rodar sem o senjo.
   Os POSTs validam o corpo como o Pydantic do main_remoto.py: campo faltando → 422 com "detail" igual ao FastAPI.
   window.__mockStats conta as chamadas por endpoint (conferir os intervalos 60 s / 30 s / 3 s). */
(function () {
  const agora = new Date();
  const p2 = (n) => String(n).padStart(2, '0');
  const fmt = (d) => `${p2(d.getDate())}/${p2(d.getMonth() + 1)}/${d.getFullYear()} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
  const menos = (min) => new Date(agora.getTime() - min * 60000);
  let semente = 7;
  const rnd = () => { semente = (semente * 9301 + 49297) % 233280; return semente / 233280; };
  const pick = (arr) => arr[Math.floor(rnd() * arr.length)];

  const ETAPAS = ['01_Entrada', '02_Pendencias', '03_Pronto_para_Envio', '04_Concluidos'];
  const NOME_ETAPA = { '01_Entrada': '01 · Entrada', '02_Pendencias': '02 · Pendências', '03_Pronto_para_Envio': '03 · Pronto Envio', '04_Concluidos': '04 · Concluídos' };

  // [operadora, id operadora, id winity, município, situação, etapa (formato curto), detalhe, minutos atrás, fila]
  const fixos = [
    ['VIVO', 'SP4GU', 'SPSPL168_COLLO1', 'São Paulo/SP', 'Em andamento', 'FLY', 'Liberação RFI salva e SP4GU_RFI_V001.pdf baixado', 12, '01_Entrada'],
    ['VIVO', 'MSINP', 'MSSDR001_A', 'Sidrolândia/MS', 'Erro', 'Entrada', 'Falta anexo do Template de Energia (.xlsx) - Único impeditivo para o FLY', 38, '02_Pendencias'],
    ['TIM', 'SN-CGM9J5', 'MSCMP009_B', 'Bataguassu/MS', 'Concluído', 'DocuSign', 'Envelope enviado (NDD Gerado Automaticamente)', 64, '04_Concluidos'],
    ['VIVO', 'MTW27', 'MTRSR003_B', 'Rondonópolis/MT', 'Concluído', 'DocuSign', 'Envelope enviado: NOTIFICAÇÃO DE CONCLUSÃO DE OBRA', 95, '04_Concluidos'],
    ['TIM', 'SN-BBGMK4', 'MTBRX001_COLLO1', 'Barra do Garças/MT', 'Aguardando', 'Sytex/NDD', 'COLLO fora do Sytex: aguardando [NDD] ou PPI na pasta', 140, '03_Pronto_para_Envio'],
    ['VIVO', 'PAMJ5', 'PAMJX004_A', 'Moju/PA', 'Aguardando', 'Entrada', 'Falta template de energia (.xlsx)', 210, '02_Pendencias'],
    ['VIVO', 'SP0EN', 'SPCMP099_A', 'Campinas/SP', 'Erro', 'Entrada', 'Falta template de energia (.xlsx)', 220, '02_Pendencias'],
    ['TIM', 'SN-TMEN1', 'MTBRX099_A', 'Cuiabá/MT', 'Erro', 'Entrada', 'Falta planilha NDD', 225, '02_Pendencias'],
    ['VIVO', 'MALBA', 'MALSX030_B', 'São Luís/MA', 'Aguardando', 'DocuSign', 'Já lançado no FLY (Revisar RFI): aguardando Elaborar Kit', 260, '03_Pronto_para_Envio'],
    ['TIM', 'SN-AQSOM7', 'RORQM001_COLLO2', 'Ariquemes/RO', 'Em andamento', 'Sytex/NDD', 'NDD Gerado (Conferir): ID TIM do PPI diferente do e-mail', 300, '03_Pronto_para_Envio'],
    ['VIVO', 'SP0VO', 'SPCMP011_B', 'Campinas/SP', 'Erro', 'FLY', 'Sem acesso ao portal FLY (VPN): nova tentativa no próximo ciclo', 340, '01_Entrada'],
    ['VIVO', 'BAJTY', 'BARTR001_A', 'Jequié/BA', 'Concluído', 'DocuSign', 'Envelope assinado pela Vivo', 420, '04_Concluidos'],
    ['TIM', 'SN-NAADI4', 'MSNVL006_A', 'Nova Alvorada do Sul/MS', 'Concluído', 'DocuSign', 'Envelope enviado', 515, '04_Concluidos'],
    ['VIVO', 'MTW73', 'MTRSR070_B', 'Rondonópolis/MT', 'Aguardando', 'Entrada', 'Sem frente no FLY (Assinar FCU Sharing)', 600, '01_Entrada'],
    ['VIVO', 'SP0JA', 'SPCMP023_A', 'Campinas/SP', 'Concluído', 'DocuSign', 'Envelope enviado', 720, '04_Concluidos'],
    ['TIM', 'SN-SRRSI5', 'RSSUI002_A', 'Santa Rosa/RS', 'Em andamento', 'DocuSign', 'Rascunho criado (modo seguro)', 800, '03_Pronto_para_Envio'],
  ];
  const cidades = ['Cuiabá/MT', 'Campo Grande/MS', 'Goiânia/GO', 'Belém/PA', 'Salvador/BA', 'Londrina/PR', 'Ribeirão Preto/SP', 'Dourados/MS', 'Sinop/MT', 'Imperatriz/MA', 'Porto Velho/RO', 'Passo Fundo/RS'];
  const extras = [];
  for (let i = 0; i < 70; i++) {
    const op = rnd() < 0.62 ? 'VIVO' : 'TIM';
    const uf = pick(['MT', 'MS', 'GO', 'PA', 'BA', 'PR', 'SP', 'MA', 'RO', 'RS']);
    const idw = `${uf}${pick(['CBA', 'CGR', 'GYN', 'BEL', 'SSA', 'LDN', 'RPO', 'DOU', 'SNP', 'IMP'])}${p2(Math.floor(rnd() * 90) + 1).padStart(3, '0')}_${pick(['A', 'B', 'COLLO1'])}`;
    const ido = op === 'VIVO' ? `${uf}${String.fromCharCode(65 + Math.floor(rnd() * 26))}${String.fromCharCode(65 + Math.floor(rnd() * 26))}${Math.floor(rnd() * 9)}` : `SN-${Math.floor(rnd() * 2e9).toString(36).toUpperCase().slice(0, 6)}`;
    const sit = rnd() < 0.68 ? 'Concluído' : pick(['Aguardando', 'Em andamento', 'Aguardando', 'Erro']);
    const etapa = sit === 'Concluído' ? 'DocuSign' : pick(['FLY', 'DocuSign', 'Entrada']);
    const fila = sit === 'Concluído' ? '04_Concluidos' : sit === 'Erro' ? '02_Pendencias' : etapa === 'DocuSign' ? '03_Pronto_para_Envio' : '01_Entrada';
    extras.push([op, ido, idw, pick(cidades), sit, etapa, sit === 'Concluído' ? 'Envelope enviado' : 'Aguardando próxima etapa', 900 + Math.floor(rnd() * 44 * 1440), fila]);
  }
  const todos = fixos.concat(extras);
  const nomePasta = (s) => `05_11_2026_${s[2]}_${s[1]}`;

  // estado mutável: pasta → { etapa, arquivos }
  const arqsBase = {
    '01_Entrada': [{ nome: 'RELATÓRIO DE RFI_REV00.pdf', tamanho_kb: 3452 }, { nome: 'Template Medidor de Energia.xlsx', tamanho_kb: 986 }, { nome: 'SP4GU_RFI_V001.pdf', tamanho_kb: 412 }],
    // marcadores reais do senjo em 02 (retomada_vivo.py + gatekeeper do main.py)
    '02_Pendencias': [{ nome: 'RELATÓRIO DE RFI_REV00.pdf', tamanho_kb: 3452 }, { nome: '.aguardando_template.txt', tamanho_kb: 0 }, { nome: '.sem_template_energia.txt', tamanho_kb: 0.1 }],
    '03_Pronto_para_Envio': [{ nome: 'RELATÓRIO DE RFI_REV00.pdf', tamanho_kb: 3452 }, { nome: 'Template Medidor de Energia.xlsx', tamanho_kb: 986 }, { nome: 'SP4GU_RFI_V001.pdf', tamanho_kb: 412 }, { nome: '.aguardando_elaborar_kit_docusign_bloqueado.txt', tamanho_kb: 0.1 }],
    '04_Concluidos': [{ nome: 'RELATÓRIO DE RFI_REV00.pdf', tamanho_kb: 3452 }, { nome: 'Template Medidor de Energia.xlsx', tamanho_kb: 986 }, { nome: 'SP4GU_RFI_V001.pdf', tamanho_kb: 412 }, { nome: '.docusign_envelope.txt', tamanho_kb: 0.2 }],
  };
  // igual ao listar_arquivos_pasta do main_remoto.py: TODO ".*.txt" vem com is_bloqueio=true (inclusive a liberação do Elaborar Kit)
  const ehBloqueio = (n) => (n.startsWith('.') && n.endsWith('.txt')) || n.toLowerCase().includes('bloqueado');
  const MARCADOR_KIT = '.aguardando_elaborar_kit_docusign_bloqueado.txt', LIBERADO_KIT = '.elaborar_kit_conferido.txt';
  // padrões que de fato seguram o DocuSign (pasta_apta_docusign + MARCADOR_KIT)
  const seguraDocu = (n) => n === MARCADOR_KIT || /^\.(conferir_.*_bloqueado|sem_.*_bloqueado|rfi_de_outro_site_bloqueado|pendencia_.*|bloqueado_.*)\.txt$/.test(n);
  const pastas = {};
  const arq = (nome, kb) => ({ nome, tamanho_kb: kb, is_bloqueio: ehBloqueio(nome), mtime: fmt(menos(30)) });
  const criarPasta = (nome, etapa, comArquivos) => {
    pastas[nome] = { etapa, arquivos: comArquivos ? arqsBase[etapa].map((a) => arq(a.nome, a.tamanho_kb)) : [] };
  };

  // histórico no formato do servidor (vigia_worker_core.construir_historico_tabela): etapa "01 · Entrada"… com pasta_nome e etapa_pasta;
  // metade das linhas fica no formato curto antigo ("FLY", "DocuSign") para testar os dois
  const historico = todos.map((s, i) => {
    const pasta = nomePasta(s);
    criarPasta(pasta, s[8], i < fixos.length || i % 3 === 0);
    return {
      id: String(i + 1), operadora: s[0], id_operadora: s[1], site_id: s[1], id_winity: i === 20 ? '-' : s[2], municipio_uf: i === 21 ? '' : s[3],
      situacao: s[4], etapa_atual: i % 2 === 0 ? NOME_ETAPA[s[8]] : s[5], ultimo_detalhe: s[6], data_hora: fmt(menos(s[7])),
      pasta_nome: pasta, etapa_pasta: s[8], assunto: `RELATÓRIO DE RFI_${s[2]}_ID ${s[0]}_${s[1]}`,
    };
  });

  pastas['05_11_2026_MALSX030_B_MALBA'].arquivos = arqsBase['03_Pronto_para_Envio'].filter((a) => a.nome !== MARCADOR_KIT).map((a) => arq(a.nome, a.tamanho_kb)).concat([arq(LIBERADO_KIT, 0.1), arq('.docusign_falhou.txt', 0.2)]);
  historico[3].envelope_id = '3f9c2a1e-7b4d-4c8e-9a10-5d2e6f7a8b9c';
  // SP4GU em 01 antes de 'Liberar RFI' (marcador real do executar_fly_site)
  { const sp = Object.keys(pastas).find((n) => n.endsWith('_SP4GU')); if (sp) pastas[sp].arquivos.push(arq('.sem_frente_no_fly.txt', 0.3)); }
  { const tm = Object.keys(pastas).find((n) => n.endsWith('_SN-TMEN1')); if (tm) pastas[tm].arquivos = [arq('.sem_ndd_docusign_bloqueado.txt', 0.1)]; }
  {
    const msinp = Object.keys(pastas).find((n) => n.endsWith('_MSINP'));
    if (msinp) {
      pastas[msinp].arquivos = [
        arq('RELATÓRIO DE RFI_ID WINITY_MSSDR001_A_BTS_ID VIVO_MSINP_SIDROLÂNDIA-MS_Rev00.pdf', 4802.8),
        arq('.aguardando_template.txt', 0.1),
        arq('.sem_template_energia.txt', 0.1),
        arq('metadados.json', 1.0)
      ];
    }
  }
  // contrato do construir_dashboard_dados: arquivos = [{ nome, tamanho_kb }]
  const construirDashboard = () => {
    const out = {}; ETAPAS.forEach((e) => (out[e] = []));
    Object.entries(pastas).forEach(([nome, p]) => out[p.etapa].push({ pasta_nome: nome, arquivos: p.arquivos.map((a) => ({ nome: a.nome, tamanho_kb: a.tamanho_kb })) }));
    return { pastas: out, timestamp: new Date().toISOString() };
  };
  const moverPasta = (nome, destino, situacao, detalhe) => {
    pastas[nome].etapa = destino;
    // como o docusign_motor_api: envelope enviado grava .docusign_envelope.txt na pasta
    if (destino === '04_Concluidos' && !pastas[nome].arquivos.some((a) => a.nome === '.docusign_envelope.txt')) pastas[nome].arquivos.push(arq('.docusign_envelope.txt', 0.2));
    const h = historico.find((x) => x.pasta_nome === nome);
    if (h) { h.etapa_pasta = destino; h.etapa_atual = NOME_ETAPA[destino]; if (situacao) h.situacao = situacao; if (detalhe) h.ultimo_detalhe = detalhe; h.data_hora = fmt(new Date()); }
  };

  const eventos = [
    { data_hora: fmt(menos(64)), etapa: 'Entrada', status: 'Submissão recebida pelo n8n', detalhe: 'RELATÓRIO DE RFI_SPSPL168_COLLO1_ID VIVO_SP4GU' },
    { data_hora: fmt(menos(50)), etapa: 'Gatekeeper', status: 'Template aprovado (DEFINITIVA)', detalhe: 'Titular Telefônica · UC e medidor preenchidos' },
    { data_hora: fmt(menos(31)), etapa: 'FLY', status: 'Liberar RFI: liberação salva e conferida', detalhe: 'Data RFI 05/11/2026' },
    { data_hora: fmt(menos(30)), etapa: 'FLY', status: 'RFI gerado e baixado', detalhe: 'SP4GU_RFI_V001.pdf' },
    { data_hora: fmt(menos(12)), etapa: 'FLY', status: 'Tarefa completada → Aceitar Site', detalhe: 'DocuSign aguarda Elaborar Kit' },
  ];
  const origens = [['OK', 'FLY-API', 'VIVO', 'Tarefa completada. Etapa agora: Aceitar Site (SP4GU)'],
    ['INFO', 'N8N', '', 'Ciclo do vigia: 3 e-mails lidos, 1 submissão nova'],
    ['WARN', 'CONFERIR-KIT', 'VIVO', 'MSINP ainda em Aceitar Site: DocuSign segurado'],
    ['INFO', 'TRIAGEM', 'TIM', 'RORQM001_COLLO2 → 03_Pronto_para_Envio (COLLO, sem Sytex)'],
    ['OK', 'DOCUSIGN', 'TIM', 'Envelope enviado para MSCMP009_B (status: sent)'],
    ['ERRO', 'FLY-API', 'VIVO', 'SP0VO: ERR_CONNECTION_TIMED_OUT em fly.vivo.com.br (VPN)'],
    ['INFO', 'RETOMADA-VIVO', 'VIVO', 'Template colocado em 02: PAMJX004_A volta para 01'],
    ['OK', 'NDD-FORGE', 'TIM', 'NDD gerada e conferida: [NDD] WINITY_SN-CGM9J5.xlsx']];
  let seq = 0;
  const criarLog = (nivel, origem, operadora, mensagem) => { seq += 1; return { id: 'log_' + seq, timestamp: new Date().toLocaleTimeString('pt-BR'), nivel, origem, operadora: operadora || '', mensagem }; };
  const novoLog = () => { const o = origens[seq % origens.length]; return criarLog(o[0], o[1], o[2], o[3]); };
  const logsIniciais = Array.from({ length: 16 }, novoLog);
  const filaLogs = []; // logs gerados pelas ações (saem na próxima leitura incremental)
  const registrar = (nivel, origem, operadora, msg) => filaLogs.push(criarLog(nivel, origem, operadora, msg));
  const etapasFly = { SP4GU: 'Aceitar Site', MSINP: 'Aceitar Site', MTW73: 'Assinar FCU Sharing', MALBA: 'Revisar RFI', BAMPE: 'Elaborar Kit', PAMJ5: 'Liberar RFI', SP0VO: 'Validar Projeto Básico' };

  // Exemplo "vivo": a cada leitura pode chegar uma submissão nova ou um site sair de 03 para 04
  const novos = [['VIVO', 'GOAPR', 'GOAPR012_A', 'Aparecida de Goiânia/GO'], ['TIM', 'SN-KX7QP2', 'MTCBA044_B', 'Cuiabá/MT'], ['VIVO', 'BAFSA', 'BAFSA003_A', 'Feira de Santana/BA'],
    ['VIVO', 'PRLDN', 'PRLDN021_COLLO1', 'Londrina/PR'], ['TIM', 'SN-R2D9LM', 'MSDOU008_A', 'Dourados/MS'], ['VIVO', 'MAIMP', 'MAIMP015_B', 'Imperatriz/MA']];
  let leituras = 0;
  function movimentar() {
    leituras += 1;
    if (leituras < 2) return;
    if (leituras % 2 === 0 && novos.length) {
      const n = novos.shift();
      const pasta = `09_11_2026_${n[2]}_${n[1]}`;
      criarPasta(pasta, '01_Entrada', false);
      historico.unshift({ id: 'n' + leituras, operadora: n[0], id_operadora: n[1], site_id: n[1], id_winity: n[2], municipio_uf: n[3],
        situacao: 'Em andamento', etapa_atual: NOME_ETAPA['01_Entrada'], ultimo_detalhe: 'Submissão nova recebida pelo n8n: triagem em andamento', data_hora: fmt(new Date()),
        pasta_nome: pasta, etapa_pasta: '01_Entrada', assunto: `RELATÓRIO DE RFI_${n[2]}_ID ${n[0]}_${n[1]}` });
      registrar('INFO', 'TRIAGEM', n[0], `Submissão nova: ${pasta} → 01_Entrada`);
    } else if (leituras % 4 === 1) {
      const apta = Object.keys(pastas).find((nome) => nome.startsWith('09_11_2026_') && pastas[nome].etapa === '03_Pronto_para_Envio' && !pastas[nome].arquivos.some((a) => seguraDocu(a.nome)));
      if (apta) { moverPasta(apta, '04_Concluidos', 'Concluído', 'Envelope enviado agora'); registrar('OK', 'DOCUSIGN', '', `Envelope enviado: ${apta} → 04_Concluidos`); }
    }
  }

  window.__mockStats = {};
  window.__mockPayloads = [];
  const conta = (k) => { window.__mockStats[k] = (window.__mockStats[k] || 0) + 1; };
  // atraso de rede como no senjo (Tailnet): sem ele o mock respondia no mesmo tick e escondia o bug do animarNumero travado em 0.
  // Ajustável pelo E2E com window.__MOCK_ATRASO_MS (antes de carregar a página).
  const atraso = () => { const a = Number(window.__MOCK_ATRASO_MS); return Number.isFinite(a) && a >= 0 ? a : 60 + Math.floor(Math.random() * 120); };
  const resp = (dados, status = 200) => new Promise((ok) => setTimeout(() => ok(new Response(JSON.stringify(dados), { status, headers: { 'Content-Type': 'application/json' } })), atraso()));
  const erro = (status, detail) => resp({ detail }, status);
  // igual ao 422 do FastAPI/Pydantic quando falta campo obrigatório ou o tipo não bate
  const exigir = (corpo, campos) => {
    const det = [];
    for (const [c, tipo] of Object.entries(campos)) {
      if (corpo[c] === undefined || corpo[c] === null) det.push({ type: 'missing', loc: ['body', c], msg: 'Field required' });
      else if (typeof corpo[c] !== tipo) det.push({ type: tipo + '_type', loc: ['body', c], msg: `Input should be a valid ${tipo}` });
    }
    return det.length ? erro(422, det) : null;
  };

  let ativo = true;
  const PERFIS = ['vivo_tim_ndd', 'vivo_tim', 'vivo', 'tim'];
  const MODOS_DOCU = ['direto', 'sem_enviar', 'interativo'];
  let config = { perfil: 'vivo_tim_ndd', caixa: 'oficial', docu: 'direto', ndd: 'autonomo', elaborar_kit: true, intervalo_min: 2, horas_retroativas: 36 };
  let mockFlyCreds = {
    usuario: '81034935',
    senha_configurada: true,
    senha_tamanho: 19,
    fonte: 'arquivo',
    atualizado_em: '12/11/2026 11:20:00'
  };

  window.fetch = function (url, opts) {
    const u = String(url);
    const metodo = (opts && opts.method) || 'GET';
    const post = metodo === 'POST';
    const caminho = u.split('?')[0];
    let corpo = {};
    if (post && opts.body) { try { corpo = JSON.parse(opts.body); } catch (e) { return erro(422, [{ type: 'json_invalid', loc: ['body'], msg: 'JSON decode error' }]); } }
    const chave = metodo + ' ' + caminho.replace(/\/(arquivos|linha-tempo|consultar-estagio)\/.*/, '/$1/{x}');
    conta(chave);
    if (post) window.__mockPayloads.push({ url: caminho, corpo: Object.assign({}, corpo, corpo.conteudo_base64 ? { conteudo_base64: `<${corpo.conteudo_base64.length} chars base64>` } : {}) });

    if (caminho.endsWith('/vigia/status')) {
      if (post) {
        const e = exigir(corpo, { ligar: 'boolean' }); if (e) return e;
        ativo = corpo.ligar; registrar('INFO', 'VIGIA', '', 'Status do Vigia alterado para: ' + (ativo ? 'LIGADO' : 'DESLIGADO'));
        return resp({ ativo, sucesso: true, status: ativo ? 'LIGADO' : 'DESLIGADO' });
      }
      return resp({ ativo, sucesso: true });
    }
    if (caminho.endsWith('/vigia/dashboard-dados')) { movimentar(); return resp(construirDashboard()); }
    if (caminho.endsWith('/vigia/historico-tabela')) return resp(historico);
    if (caminho.endsWith('/vigia/config')) {
      if (post) {
        if (corpo.perfil !== undefined && !PERFIS.includes(corpo.perfil)) return erro(422, `Mock: perfil "${corpo.perfil}" não é aceito pelo worker (${PERFIS.join(', ')})`);
        if (corpo.docu !== undefined && !MODOS_DOCU.includes(corpo.docu)) return erro(422, `Mock: docu "${corpo.docu}" não é aceito pelo worker (${MODOS_DOCU.join(', ')})`);
        const limpo = Object.assign({}, corpo); delete limpo.ids_processados; delete limpo.data_corte_iso;
        config = Object.assign({}, config, limpo);
        config.horas_retroativas = Math.max(1, parseInt(config.horas_retroativas, 10) || 36);
        registrar('INFO', 'CONFIG', '', `Configurações atualizadas: perfil=${config.perfil}, NDD=${config.ndd}, DocuSign=${config.docu}, JanelaRetroativa=${config.horas_retroativas}h`);
        return resp({ status: 'SUCESSO', config });
      }
      return resp(Object.assign({}, config, { data_corte_iso: new Date(Date.now() - config.horas_retroativas * 3600000).toISOString().slice(0, 19) + 'Z', ids_processados: ['AAMkAD-exemplo-1', 'AAMkAD-exemplo-2'] }));
    }
    if (caminho.endsWith('/vigia/fly-credenciais')) {
      if (post) {
        const u = (corpo.usuario || '').trim();
        const p = (corpo.senha || '').trim();
        if (!u) return erro(422, 'Mock: O campo usuário não pode ser vazio.');
        mockFlyCreds.usuario = u;
        if (p) {
          mockFlyCreds.senha_configurada = true;
          mockFlyCreds.senha_tamanho = p.length;
        }
        mockFlyCreds.fonte = 'arquivo';
        mockFlyCreds.atualizado_em = new Date().toLocaleDateString('pt-BR') + ' ' + new Date().toLocaleTimeString('pt-BR');
        registrar('INFO', 'CONFIG', '', `Credenciais do FLY atualizadas para usuário '${mockFlyCreds.usuario}' (fonte: arquivo)`);
        return resp(Object.assign({ status: 'SUCESSO' }, mockFlyCreds));
      }
      return resp(Object.assign({}, mockFlyCreds));
    }
    if (caminho.endsWith('/vigia/testar-login-fly')) {
      const u = (corpo.usuario || '').trim() || mockFlyCreds.usuario;
      const p = (corpo.senha || '').trim();
      if (!u) return erro(422, 'Mock: Informe o usuário do FLY para testar.');
      if (!p && !mockFlyCreds.senha_configurada) return erro(422, 'Mock: Nenhuma senha informada ou configurada para o FLY.');
      if (p.includes('invalida') || p.includes('errada') || u.includes('invalido')) {
        registrar('AVISO', 'FLY-AUTH', `Teste de login FLY falhou para '${u}': Nome de usuário ou senha inválida.`);
        return resp({ sucesso: false, mensagem: 'Keycloak Vivo recusou o login: Nome de usuário ou senha inválida.' });
      }
      registrar('INFO', 'FLY-AUTH', `Teste de login FLY concluído com SUCESSO para '${u}'`);
      return resp({ sucesso: true, mensagem: `Login no portal FLY autenticado com sucesso para o usuário ${u}!` });
    }
    if (caminho.endsWith('/health')) return resp({ status: 'ONLINE', status_code: 200, latency_ms: 150 + Math.floor(Math.random() * 60), portal: 'https://fly.vivo.com.br' });
    if (caminho.endsWith('/vigia/logs')) {
      if (!u.includes('desde_id')) return resp({ logs: logsIniciais, total: logsIniciais.length });
      // igual ao obter_logs do servidor: desde_id fora do buffer → devolve as últimas de novo (o painel precisa descartar repetidas)
      const desde = decodeURIComponent((u.split('desde_id=')[1] || '').split('&')[0]);
      if (!/^log_\d+$/.test(desde) || Number(desde.slice(4)) > seq) return resp({ logs: logsIniciais, total: logsIniciais.length });
      const saida = filaLogs.splice(0);
      if (Math.random() < 0.55) saida.push(novoLog());
      return resp({ logs: saida });
    }
    if (caminho.endsWith('/vigia/varredura-manual')) {
      const d = construirDashboard().pastas;
      const msg = `Status Filas: 01_Entrada (${d['01_Entrada'].length}) | 02_Pendencias (${d['02_Pendencias'].length}) | 03_Pronto_Envio (${d['03_Pronto_para_Envio'].length}) | 04_Concluidos (${d['04_Concluidos'].length})`;
      registrar('INFO', 'OPERADOR', '', 'Varredura solicitada sob demanda via Terminal Web.');
      registrar('INFO', 'VIGIA-DAEMON', '', 'Webhook do n8n acionado para varredura imediata de e-mails.');
      registrar('OK', 'VIGIA-DAEMON', '', msg);
      return resp({ status: 'SUCESSO', mensagem: msg });
    }
    if (caminho.includes('/vigia/linha-tempo/')) { const nome = decodeURIComponent(caminho.split('/vigia/linha-tempo/')[1]); return resp({ pasta: nome, eventos: pastas[nome] ? eventos : [] }); }
    if (caminho.includes('/vigia/arquivos/')) {
      const nome = decodeURIComponent(caminho.split('/vigia/arquivos/')[1]);
      const p = pastas[nome];
      if (!p) return erro(404, 'Pasta não encontrada');
      return resp({ pasta_nome: nome, etapa: p.etapa, arquivos: p.arquivos });
    }
    if (caminho.endsWith('/vigia/anexar-arquivo')) {
      const e = exigir(corpo, { etapa: 'string', pasta_nome: 'string', nome_arquivo: 'string', conteudo_base64: 'string' }); if (e) return e;
      if (!ETAPAS.includes(corpo.etapa)) return erro(400, 'Etapa invalida');
      const p = pastas[corpo.pasta_nome];
      if (!p || p.etapa !== corpo.etapa) return erro(404, 'Pasta nao encontrada');
      if (!corpo.conteudo_base64) return erro(400, 'Falha ao decodificar ou salvar o arquivo anexado');
      const kb = Math.round((corpo.conteudo_base64.length * 3 / 4) / 102.4) / 10;
      p.arquivos = p.arquivos.filter((a) => a.nome !== corpo.nome_arquivo).concat([{ nome: corpo.nome_arquivo, tamanho_kb: kb, is_bloqueio: false, mtime: fmt(new Date()) }]);
      registrar('INFO', 'OPERADOR', '', `Arquivo ${corpo.nome_arquivo} anexado na pasta ${corpo.pasta_nome}.`);
      if (corpo.etapa === '02_Pendencias' && /\.xlsx$/i.test(corpo.nome_arquivo)) {
        p.arquivos = p.arquivos.filter((a) => !a.is_bloqueio);
        moverPasta(corpo.pasta_nome, '01_Entrada', 'Em andamento', 'Pendência sanada pelo painel: FLY acionado');
        registrar('OK', 'GATEKEEPER', '', `Site ${corpo.pasta_nome} sanado, movido para 01_Entrada e acionando FLY!`);
        return resp({ status: 'SANADO', mensagem: 'Arquivo anexado e site movido para 01_Entrada' });
      }
      if (corpo.etapa === '03_Pronto_para_Envio' && corpo.nome_arquivo.toUpperCase().startsWith('[NDD]')) p.arquivos = p.arquivos.filter((a) => a.nome !== '.sem_ndd_docusign_bloqueado.txt');
      return resp({ status: 'ANEXADO', mensagem: `Arquivo ${corpo.nome_arquivo} salvo em ${corpo.etapa}` });
    }
    if (caminho.endsWith('/vigia/energia-responsabilidade-cliente') || caminho.endsWith('/vigia/energia-cliente')) {
      const e = exigir(corpo, { pasta_nome: 'string' }); if (e) return e;
      const p = pastas[corpo.pasta_nome];
      if (!p) return erro(404, 'Pasta nao encontrada');
      if (p.etapa !== '02_Pendencias') return erro(409, `A pasta está em ${p.etapa}. Ação permitida apenas para pastas em 02_Pendencias por falta de template.`);
      const h = historico.find((x) => x.pasta_nome === corpo.pasta_nome);
      if (h && h.operadora !== 'VIVO') return erro(400, 'Energia de responsabilidade do cliente é permitida apenas para operadora VIVO');
      p.arquivos = p.arquivos.filter((a) => !a.nome.startsWith('.sem_') && !a.nome.startsWith('.aguardando_')).concat([arq('.energia_responsabilidade_cliente.txt', 0.1)]);
      moverPasta(corpo.pasta_nome, '01_Entrada', 'Em andamento', 'Energia: responsabilidade do cliente — site movido para 01 e acionando FLY');
      registrar('OK', 'OPERADOR', 'VIVO', `Site ${corpo.pasta_nome} liberado como energia do cliente (Tipo = Nenhum)! Movido para 01_Entrada e acionando FLY!`);
      if (corpo.pasta_nome.includes('MSINP')) {
        setTimeout(() => {
          if (pastas[corpo.pasta_nome] && pastas[corpo.pasta_nome].etapa === '01_Entrada') {
            pastas[corpo.pasta_nome].arquivos = pastas[corpo.pasta_nome].arquivos
              .filter((a) => a.nome !== '.sem_frente_no_fly.txt')
              .concat([arq('.sem_rfi_docusign_bloqueado.txt', 0.1), arq(MARCADOR_KIT, 0.1)]);
            moverPasta(corpo.pasta_nome, '03_Pronto_para_Envio', 'Aguardando', "Já lançado no FLY — aguardando estágio 'Elaborar Kit' (atual: 'Aceitar Site')");
            registrar('INFO', 'FLY', 'VIVO', `Site MSINP: Já lançado no FLY — aguardando estágio 'Elaborar Kit' (atual: 'Aceitar Site'). Movido para 03_Pronto_para_Envio.`);
          }
        }, 600);
      }
      return resp({ status: 'SANADO', mensagem: `Site ${corpo.pasta_nome} liberado com energia do cliente. Movido para 01_Entrada e FLY acionado!` });
    }
    if (caminho.endsWith('/vigia/conferir-elaborar-kit')) {
      const liberados = [];
      const aguardando = [];
      Object.entries(pastas).forEach(([nome, p]) => {
        if (p.etapa === '03_Pronto_para_Envio' && (p.arquivos.some((a) => a.nome === MARCADOR_KIT) || p.arquivos.some((a) => a.nome === '.sem_rfi_docusign_bloqueado.txt'))) {
          p.arquivos = p.arquivos.filter((a) => a.nome !== MARCADOR_KIT && a.nome !== '.sem_rfi_docusign_bloqueado.txt');
          if (!p.arquivos.some((x) => /RFI_V\d+/i.test(x.nome))) {
            const nomeRfi = nome.includes('MSINP') ? 'MSSDR001_A_MSINP_RFI_V001.pdf' : 'SP4GU_RFI_V001.pdf';
            p.arquivos.push(arq(nomeRfi, 412));
          }
          if (!p.arquivos.some((x) => x.nome === LIBERADO_KIT)) p.arquivos.push(arq(LIBERADO_KIT, 0.1));
          moverPasta(nome, '03_Pronto_para_Envio', 'Em andamento', "Estágio 'Elaborar Kit' atingido — RFI baixado dos anexos e liberado para DocuSign");
          registrar('OK', 'CONFERIR-KIT', 'VIVO', `Site ${nome} atingiu 'Elaborar Kit' e RFI validado. DOCUSIGN LIBERADO!`);
          liberados.push(nome);
        }
      });
      return resp({ liberados, aguardando, erros: [] });
    }
    if (caminho.endsWith('/vigia/excluir-arquivo')) {
      const e = exigir(corpo, { pasta_nome: 'string', nome_arquivo: 'string' }); if (e) return e;
      const p = pastas[corpo.pasta_nome];
      if (!p) return erro(404, 'Pasta não encontrada');
      const a = p.arquivos.find((x) => x.nome === corpo.nome_arquivo);
      if (!a) return erro(404, 'Arquivo não encontrado na pasta');
      p.arquivos = p.arquivos.filter((x) => x !== a);
      if (a.nome === MARCADOR_KIT && p.etapa === '03_Pronto_para_Envio' && !p.arquivos.some((x) => x.nome === LIBERADO_KIT)) {
        p.arquivos = p.arquivos.filter((x) => x.nome !== '.sem_rfi_docusign_bloqueado.txt');
        if (!p.arquivos.some((x) => /RFI_V\d+/i.test(x.nome))) {
          const nomeRfi = corpo.pasta_nome.includes('MSINP') ? 'MSSDR001_A_MSINP_RFI_V001.pdf' : 'SP4GU_RFI_V001.pdf';
          p.arquivos.push(arq(nomeRfi, 412));
        }
        p.arquivos.push(arq(LIBERADO_KIT, 0.1));
        moverPasta(corpo.pasta_nome, '03_Pronto_para_Envio', 'Em andamento', "Estágio 'Elaborar Kit' atingido — RFI baixado dos anexos e liberado para DocuSign");
      }
      registrar('INFO', 'OPERADOR', '', a.is_bloqueio ? `Bloqueio manual '${a.nome}' removido na pasta ${corpo.pasta_nome}.` : `Arquivo '${a.nome}' excluído na pasta ${corpo.pasta_nome}.`);
      return resp({ status: 'SUCESSO', mensagem: `Arquivo '${a.nome}' excluído com sucesso.` });
    }
    if (caminho.endsWith('/vigia/executar-docusign')) {
      // no servidor real pasta_nome é opcional e, vazio, dispara TODOS_APTOS: o mock recusa para pegar esse bug
      if (!corpo.pasta_nome) return erro(400, 'Mock: pasta_nome ausente (no servidor isso dispararia o DocuSign de TODAS as pastas aptas)');
      const modo = String(corpo.modo || config.docu || 'direto').toLowerCase();
      if (!MODOS_DOCU.includes(modo)) return erro(422, `Mock: modo "${modo}" inválido`);
      const p = pastas[corpo.pasta_nome];
      registrar('INFO', 'DOCUSIGN', corpo.operadora, `Disparando DocuSign para ${corpo.pasta_nome} (modo=${modo}, elaborar_kit=${config.elaborar_kit})...`);
      if (!p || p.etapa !== '03_Pronto_para_Envio') {
        registrar('WARN', 'DOCUSIGN', corpo.operadora, `Retorno DocuSign ${corpo.pasta_nome}: pasta não está em 03_Pronto_para_Envio`);
        return resp({ status: 'FALHA', modo, elaborar_kit: config.elaborar_kit, returncode: 1, saida: `Aviso: pasta ${corpo.pasta_nome} não está em 03_Pronto_para_Envio\n` });
      }
      if (!config.elaborar_kit) p.arquivos = p.arquivos.filter((a) => a.nome !== MARCADOR_KIT);
      const bloq = p.arquivos.find((a) => seguraDocu(a.nome));
      if (bloq) {
        registrar('WARN', 'DOCUSIGN', corpo.operadora, `Retorno DocuSign ${corpo.pasta_nome}: bloqueado por ${bloq.nome}`);
        return resp({ status: 'FALHA', modo, elaborar_kit: config.elaborar_kit, returncode: 2, saida: `Processando ${corpo.pasta_nome}\nBloqueado: marcador ${bloq.nome}\n` });
      }
      if (modo !== 'direto') {
        if (!p.arquivos.some((a) => a.nome === '.docusign_rascunho.txt')) p.arquivos.push(arq('.docusign_rascunho.txt', 0.1));
        registrar('OK', 'DOCUSIGN', corpo.operadora, `Rascunho DocuSign criado (modo ${modo}, sem enviar) para ${corpo.pasta_nome}!`);
        return resp({ status: 'SUCESSO', modo, elaborar_kit: config.elaborar_kit, returncode: 0, saida: 'Rascunho criado\n' });
      }
      moverPasta(corpo.pasta_nome, '04_Concluidos', 'Concluído', 'Envelope enviado pelo painel');
      registrar('OK', 'DOCUSIGN', corpo.operadora, `DocuSign enviado com sucesso para ${corpo.pasta_nome}!`);
      return resp({ status: 'SUCESSO', modo, elaborar_kit: config.elaborar_kit, returncode: 0, saida: 'Processamento do DocuSign concluído com sucesso\n04_Concluidos\n' });
    }
    if (caminho.endsWith('/vigia/executar-lote')) {
      const e = exigir(corpo, { operadora: 'string', sites: 'object' }); if (e) return e;
      if (!Array.isArray(corpo.sites) || corpo.sites.some((s) => !s || typeof s.id_winity !== 'string' || typeof s.id_operadora !== 'string'))
        return erro(422, [{ type: 'missing', loc: ['body', 'sites', 0, 'id_operadora'], msg: 'Field required' }]);
      const op = String(corpo.operadora || 'VIVO').trim().toUpperCase(), et = String(corpo.etapa || 'pastas').trim().toLowerCase();
      if (!['VIVO', 'TIM'].includes(op)) return erro(400, `Operadora '${corpo.operadora}' fora do lote (só VIVO ou TIM).`);
      if (!['buscar', 'pastas', 'fly', 'docusign'].includes(et)) return erro(400, `Etapa '${corpo.etapa}' inválida (use: buscar, pastas, fly, docusign).`);
      registrar('INFO', 'LOTE', op, `Lote de ${corpo.sites.length} site(s) ${op} iniciado (etapa: ${et}).`);
      const resultados = corpo.sites.map((s) => {
        const w = s.id_winity.trim().toUpperCase(), o = s.id_operadora.trim().toUpperCase();
        const base = { id_winity: w, id_operadora: o, operadora: op, status: '', etapa: '', pasta: '', email: '', anexos_salvos: [], ndd: '', avisos: [] };
        if (!w || !o) return Object.assign(base, { status: 'ERRO', avisos: ['ID Winity e ID da operadora são obrigatórios'] });
        if (/^NAOEXISTE/.test(w)) return Object.assign(base, { status: 'NÃO ENCONTRADO', avisos: ['nenhum e-mail de RFI com este código na caixa'] });
        const existente = Object.keys(pastas).find((n) => n.includes(w) && pastas[n].etapa === '04_Concluidos');
        if (existente) return Object.assign(base, { status: 'PULADO (já concluído)', pasta: existente, etapa: '04_Concluidos' });
        const email = `RELATÓRIO DE RFI_${w}_ID ${op}_${o}`;
        const anexos = op === 'VIVO' ? ['Template_Medidor_de_Energia.xlsx', 'RELATÓRIO DE RFI_REV00.pdf'] : ['PPI.pdf', 'RELATÓRIO DE RFI_REV00.pdf'];
        if (et === 'buscar') return Object.assign(base, { status: 'ENCONTRADO (só busca)', email, anexos_salvos: [] });
        const etapa = op === 'VIVO' ? '01_Entrada' : '03_Pronto_para_Envio';
        const pasta = `09_11_2026_${w}_${o}`;
        if (!pastas[pasta]) { pastas[pasta] = { etapa, arquivos: anexos.map((n) => arq(n, 512)) }; }
        const r = Object.assign(base, { status: 'PASTA PRONTA', pasta, etapa, email, anexos_salvos: anexos });
        if (op === 'TIM' && (et === 'fly' || et === 'docusign')) r.ndd = 'gerada (conferência)';
        if (op === 'VIVO' && /^PAMJX/.test(w)) r.avisos.push('sem template de energia pelo nome (o gatekeeper confere pelo conteúdo; sem template vai para 02)');
        registrar(r.status === 'PASTA PRONTA' ? 'OK' : 'INFO', 'LOTE', op, `${w}: ${r.status}`);
        return r;
      });
      const contagem = {}; resultados.forEach((r) => (contagem[r.status] = (contagem[r.status] || 0) + 1));
      const em_segundo_plano = ['fly', 'docusign'].includes(et) ? resultados.filter((r) => r.status === 'PASTA PRONTA').map((r) => r.pasta) : [];
      return resp({ operadora: op, etapa: et, total: resultados.length, contagem, em_segundo_plano, resultados,
        observacao: "No servidor não há modo interativo: o DocuSign segue o 'Modo DocuSign' das Configurações." });
    }
    if (caminho.includes('/fly/consultar-estagio/')) {
      const sigla = decodeURIComponent(caminho.split('/fly/consultar-estagio/')[1]);
      if (/^ERRO/i.test(sigla)) return erro(500, 'Page.goto: net::ERR_CONNECTION_TIMED_OUT at https://fly.vivo.com.br (VPN)');
      if (/^(ZZZZ|NAOEXISTE)/i.test(sigla)) return resp({ site_id: sigla, encontrado: false, estagio: 'NÃO ENCONTRADO', pronto_docusign: false, acao: 'CONFERIR', mensagem: `Processo do site ${sigla} não localizado no FLY` });
      const estagio = etapasFly[sigla.toUpperCase()] || 'Elaborar Kit';
      const pronto = ['Elaborar Kit', 'Validar Kit', 'Concluído'].includes(estagio);
      const tem_rfi = pronto || estagio === 'Revisar RFI' || estagio === 'Aceitar Site';
      return resp({ site_id: sigla, sigla_encontrada: sigla.toUpperCase(), encontrado: true, estagio, status_processo: 'Em andamento', workflow: 'WF-RFI-2026-0' + (400 + sigla.length * 7),
        acao_recomendada: pronto ? 'ENVIAR' : estagio === 'Liberar RFI' ? 'LIBERAR_RFI' : 'AGUARDAR',
        pronto_docusign: pronto && tem_rfi, tem_rfi_anexado: tem_rfi, nome_rfi: tem_rfi ? `${sigla.toUpperCase()}_RFI_V001.pdf` : null,
        detalhe: pronto ? 'Já lançado no FLY e em Elaborar Kit: o DocuSign pode sair.' : 'Ainda não chegou em Elaborar Kit: o DocuSign espera.' });
    }
    return erro(404, 'Mock: endpoint não simulado: ' + metodo + ' ' + caminho);
  };
})();
