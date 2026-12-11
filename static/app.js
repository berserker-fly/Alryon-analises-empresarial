/* Alryon Análises Empresariais — front-end (sem build). Consome apenas resultados agregados e páginas de linhas. */
(function () {
'use strict';

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { seq: 0, user: null, estado: null, projetos: [], pid: null, meta: null, painel: null, filtros: {}, view: 'projetos', charts: [], tabela: { pagina: 1, busca: '', ordem: null }, chat: [] };

/* ───────────── formatação pt-BR ───────────── */
const nf = (c) => new Intl.NumberFormat('pt-BR', { minimumFractionDigits: c, maximumFractionDigits: c });
function fmt(v, u) {
  if (v === null || v === undefined || (typeof v === 'number' && !isFinite(v))) return '—';
  if (typeof v !== 'number') return esc(v);
  switch (u) {
    case 'moeda': return (v < 0 ? '-R$ ' : 'R$ ') + nf(2).format(Math.abs(v));
    case 'percentual': return nf(1).format(v * 100) + '%';
    case 'inteiro': return nf(0).format(Math.round(v));
    case 'dias': return nf(1).format(v) + ' dias';
    case 'horas': return nf(1).format(v) + ' h';
    default: return Math.abs(v) >= 1000 ? nf(0).format(v) : nf(2).format(v);
  }
}
const fint = (v) => fmt(v, 'inteiro');
const fpct = (v) => fmt(v, 'percentual');
const MESES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
function fper(p, grao) {
  if (!p) return '—';
  const [a, m, d] = p.slice(0, 10).split('-');
  if (grao === 'mes') return `${MESES[+m - 1]}/${a.slice(2)}`;
  return `${d}/${m}/${a}`;
}
function fcel(v, tipo) {
  if (v === null || v === undefined) return '<span class="vazio">vazio</span>';
  if (tipo === 'data' && typeof v === 'string') { const [a, m, d] = v.slice(0, 10).split('-'); return `${d}/${m}/${a}`; }
  if (tipo === 'datahora' && typeof v === 'string') { const [dt, h] = v.split('T'); const [a, m, d] = dt.split('-'); return `${d}/${m}/${a} ${(h || '').slice(0, 5)}`; }
  if (tipo === 'moeda') return fmt(v, 'moeda');
  if (tipo === 'percentual') return fmt(v, 'percentual');
  if (typeof v === 'number') return nf(Number.isInteger(v) ? 0 : 2).format(v);
  return esc(v);
}

/* ───────────── API ───────────── */
async function api(path, opt = {}) {
  const o = { method: opt.method || (opt.body ? 'POST' : 'GET'), headers: {}, credentials: 'same-origin' };
  if (opt.body instanceof FormData) o.body = opt.body;
  else if (opt.body !== undefined) { o.body = JSON.stringify(opt.body); o.headers['Content-Type'] = 'application/json'; }
  const r = await fetch(path, o);
  if (r.status === 401 && !path.startsWith('/api/auth')) { mostrarAuth(); throw new Error('Sessão expirada.'); }
  const ct = r.headers.get('content-type') || '';
  const dados = ct.includes('json') ? await r.json() : await r.text();
  if (!r.ok) throw new Error((dados && dados.detail) ? (typeof dados.detail === 'string' ? dados.detail : JSON.stringify(dados.detail)) : `Erro ${r.status}`);
  return dados;
}
function toast(msg, tipo = '') {
  const t = document.createElement('div'); t.className = 'toast ' + tipo; t.textContent = msg;
  $('#toasts').appendChild(t); setTimeout(() => t.remove(), 6000);
}

/* ───────────── modal ───────────── */
function abrirModal(html, largo) {
  const box = $('#modal-box'); box.className = 'modal' + (largo ? ' wide' : ''); box.innerHTML = html;
  $('#modal').classList.remove('hidden');
  $$('[data-fechar]', box).forEach((b) => b.onclick = fecharModal);
  return box;
}
function fecharModal() { $('#modal').classList.add('hidden'); $('#modal-box').innerHTML = ''; }
$('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal' && !$('#modal-box').dataset.travado) fecharModal(); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#modal-box').dataset.travado) fecharModal(); });

/* ───────────── gráficos ───────────── */
const PALETAS = {
  'esmeralda': ['#10b981', '#38bdf8', '#facc15', '#a78bfa', '#fb7185', '#2dd4bf', '#a3e635', '#f97316', '#60a5fa', '#6ee7b7'],
  'oceano': ['#3b82f6', '#38bdf8', '#f59e0b', '#34d399', '#f472b6', '#a78bfa', '#facc15', '#fb7185', '#22d3ee', '#93c5fd'],
  'por-do-sol': ['#f97316', '#fb7185', '#facc15', '#38bdf8', '#a78bfa', '#34d399', '#f472b6', '#fbbf24', '#60a5fa', '#fdba74'],
  'orquidea': ['#d946ef', '#f472b6', '#22d3ee', '#facc15', '#a3e635', '#818cf8', '#fb923c', '#34d399', '#f9a8d4', '#60a5fa'],
  'grafite': ['#94a3b8', '#38bdf8', '#f59e0b', '#34d399', '#f472b6', '#a78bfa', '#e2e8f0', '#fb7185', '#2dd4bf', '#fde047'],
  'vinho': ['#e11d48', '#fda4af', '#fbbf24', '#2dd4bf', '#a78bfa', '#60a5fa', '#a3e635', '#fb923c', '#f472b6', '#94a3b8'],
  violet: ['#8b5cf6', '#22d3ee', '#f59e0b', '#10b981', '#f472b6', '#60a5fa', '#a3e635', '#fb7185', '#c084fc', '#2dd4bf'],
  cristal: ['#1b8a9e', '#d4af37', '#22d3ee', '#f472b6', '#a3e635', '#fbbf24', '#7c3aed', '#fb7185', '#60a5fa', '#f2d675'],
};
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
function cores() { return PALETAS[document.documentElement.dataset.palette] || PALETAS.violet; }
function baseOpt() {
  const t2 = css('--text2'), b = css('--border');
  return {
    color: cores(), backgroundColor: 'transparent', textStyle: { fontFamily: 'Instrument Sans, Inter, sans-serif', color: t2 },
    grid: { left: 12, right: 18, top: 30, bottom: 8, containLabel: true },
    tooltip: { trigger: 'axis', backgroundColor: css('--surface2'), borderColor: css('--border2'), textStyle: { color: css('--text') }, confine: true },
    legend: { textStyle: { color: t2 }, top: 0, type: 'scroll' },
    xAxis: { axisLine: { lineStyle: { color: b } }, axisLabel: { color: t2, hideOverlap: true }, splitLine: { show: false } },
    yAxis: { axisLine: { show: false }, axisLabel: { color: t2, hideOverlap: true }, splitLine: { lineStyle: { color: b } } },
  };
}
function grafico(el, opt) {
  if (!el) return null;
  const base = baseOpt();
  const o = Object.assign({}, base, opt);
  if (opt.xAxis && !Array.isArray(opt.xAxis)) o.xAxis = Object.assign({}, base.xAxis, opt.xAxis);
  if (opt.yAxis && !Array.isArray(opt.yAxis)) o.yAxis = Object.assign({}, base.yAxis, opt.yAxis);
  if (opt.tooltip) o.tooltip = Object.assign({}, base.tooltip, opt.tooltip);
  const c = echarts.init(el, null, { renderer: 'canvas' });
  c.setOption(o); S.charts.push(c); return c;
}
function limparGraficos() { S.charts.forEach((c) => c.dispose()); S.charts = []; }
window.addEventListener('resize', () => S.charts.forEach((c) => c.resize()));
const axFmt = (u) => (v) => {
  if (u === 'percentual') return nf(0).format(v * 100) + '%';
  const a = Math.abs(v);
  const s = a >= 1e9 ? nf(1).format(v / 1e9) + ' bi' : a >= 1e6 ? nf(1).format(v / 1e6) + ' mi' : a >= 1e3 ? nf(1).format(v / 1e3) + ' mil' : nf(a < 10 && a % 1 ? 1 : 0).format(v);
  return (u === 'moeda' ? 'R$ ' : '') + s;
};

/* ───────────── autenticação ───────────── */
function mostrarAuth() {
  $('#app').classList.add('hidden'); $('#auth').classList.remove('hidden');
  const primeiro = S.estado && !S.estado.tem_usuarios;
  trocarAuth(primeiro ? 'registrar' : 'entrar');
}
function trocarAuth(qual) {
  $$('[data-auth]').forEach((b) => b.classList.toggle('on', b.dataset.auth === qual));
  $('#f-entrar').classList.toggle('hidden', qual !== 'entrar');
  $('#f-registrar').classList.toggle('hidden', qual !== 'registrar');
}
$$('[data-auth]').forEach((b) => b.onclick = () => trocarAuth(b.dataset.auth));
$('#f-entrar').onsubmit = async (e) => {
  e.preventDefault();
  try { await api('/api/auth/entrar', { body: { email: $('#le').value, senha: $('#ls').value } }); await iniciarApp(); }
  catch (err) { toast(err.message, 'err'); }
};
$('#f-registrar').onsubmit = async (e) => {
  e.preventDefault();
  try { await api('/api/auth/registrar', { body: { empresa: $('#re').value, nome: $('#rn').value, email: $('#rm').value, senha: $('#rs').value } }); await iniciarApp(); }
  catch (err) { toast(err.message, 'err'); }
};
$('#btn-sair').onclick = async () => { await api('/api/auth/sair', { body: {} }).catch(() => {}); location.reload(); };

/* ───────────── tema ───────────── */
const pref = JSON.parse(localStorage.getItem('alryon_tema') || '{}');
if (pref.palette) document.documentElement.dataset.palette = pref.palette;
if (pref.mode) document.documentElement.dataset.mode = pref.mode;
$('#sel-palette').value = document.documentElement.dataset.palette;
function salvarTema() { localStorage.setItem('alryon_tema', JSON.stringify({ palette: document.documentElement.dataset.palette, mode: document.documentElement.dataset.mode })); render(); }
$('#sel-palette').onchange = (e) => { document.documentElement.dataset.palette = e.target.value; salvarTema(); };
$('#btn-mode').onclick = () => { const h = document.documentElement; h.dataset.mode = h.dataset.mode === 'dark' ? 'light' : 'dark'; salvarTema(); };

/* ───────────── navegação ───────────── */
$$('#nav [data-v]').forEach((b) => b.onclick = () => irPara(b.dataset.v));
function irPara(v) { S.view = v; render(); window.scrollTo(0, 0); }
function atualizarNav() {
  const pronto = S.meta && S.meta.status === 'pronto';
  const temPlano = S.meta && (S.meta.status === 'aguardando_aprovacao' || S.meta.status === 'pronto');
  $$('#nav .pr').forEach((b) => b.disabled = !pronto);
  $$('#nav .pq').forEach((b) => b.disabled = !temPlano);
  $$('#nav .adm').forEach((b) => b.classList.toggle('hidden', !S.user || S.user.perfil !== 'admin'));
  $$('#nav [data-v]').forEach((b) => b.classList.toggle('active', b.dataset.v === S.view));
  $$('.pr-only').forEach((b) => b.classList.toggle('hidden', !pronto));
  const tags = [];
  if (S.meta && S.pid) {
    const p = S.projetos.find((x) => x.id === S.pid);
    $('#tb-titulo').textContent = p ? p.nome : 'Projeto';
    if (pronto) {
      tags.push(`<span class="tag">${esc(S.meta.setor.nome)}</span>`);
      const r = S.meta.reconciliacao;
      tags.push(`<span class="tag ${r.fecha ? 'tag-ok' : 'tag-err'}" title="${esc(r.equacao)}">${r.fecha ? '✔ Reconciliado' : '✖ Não reconciliado'}</span>`);
      tags.push(`<span class="tag tag-muted">${fint(r.linhas_processadas)} linhas</span>`);
      const nq = S.meta.plano.nota_qualidade.nota;
      tags.push(`<span class="tag ${nq >= 85 ? 'tag-ok' : nq >= 60 ? 'tag-warn' : 'tag-err'}">Qualidade ${nf(0).format(nq)}/100</span>`);
    } else if (S.meta.status === 'aguardando_aprovacao') tags.push('<span class="tag tag-warn">Aguardando aprovação do plano</span>');
  } else $('#tb-titulo').textContent = 'Projetos';
  $('#tb-tags').innerHTML = tags.join('');
}

/* ───────────── início ───────────── */
async function iniciarApp() {
  S.estado = await api('/api/estado');
  if ($('#t-versao')) $('#t-versao').textContent = S.estado.versao ? `Versão ${S.estado.versao}` : '';
  try { S.user = await api('/api/auth/eu'); } catch { S.user = null; }
  if (!S.user) { mostrarAuth(); return; }
  $('#auth').classList.add('hidden'); $('#app').classList.remove('hidden');
  $('#t-org').textContent = S.user.org_nome;
  $('#t-user').textContent = `${S.user.nome} · ${({ admin: 'Administrador', editor: 'Editor', leitor: 'Leitor' })[S.user.perfil]}`;
  await carregarProjetos();
  const ult = localStorage.getItem('alryon_proj_' + S.user.org_id);
  if (ult && S.projetos.some((p) => p.id === ult)) await abrirProjeto(ult); else { S.view = 'projetos'; render(); }
}
async function carregarProjetos() { S.projetos = await api('/api/projetos'); }
async function abrirProjeto(pid, view) {
  S.pid = pid; S.filtros = {}; S.painel = null; S.chat = []; S.tabela = { pagina: 1, busca: '', ordem: null };
  localStorage.setItem('alryon_proj_' + S.user.org_id, pid);
  const d = await api(`/api/projetos/${pid}`);
  S.meta = d.meta;
  if (view) S.view = view;
  else S.view = S.meta.status === 'pronto' ? 'executiva' : S.meta.status === 'aguardando_aprovacao' ? 'plano' : 'projetos';
  if (S.meta.status === 'pronto') await carregarPainel(); else render();
}
async function carregarPainel() {
  render(true);
  try { S.painel = await api(`/api/projetos/${S.pid}/painel`, { body: { filtros: S.filtros } }); }
  catch (e) { toast(e.message, 'err'); }
  render();
}

/* ───────────── upload e tarefas ───────────── */
$('#btn-nova').onclick = () => $('#file').click();
$('#file').onchange = (e) => { if (e.target.files[0]) enviar(e.target.files[0]); e.target.value = ''; };
async function enviar(arquivo) {
  const fd = new FormData(); fd.append('arquivo', arquivo); fd.append('nome', arquivo.name);
  modalProgresso('Enviando arquivo', 0);
  try {
    const xhrRes = await new Promise((res, rej) => {
      const x = new XMLHttpRequest(); x.open('POST', '/api/projetos');
      x.upload.onprogress = (ev) => ev.lengthComputable && atualizarProgresso(`Enviando arquivo (${fint(ev.loaded / 1048576)} de ${fint(ev.total / 1048576)} MB)`, ev.loaded / ev.total * 0.2);
      x.onload = () => { let j; try { j = JSON.parse(x.responseText); } catch { j = {}; } x.status < 300 ? res(j) : rej(new Error(j.detail || `Erro ${x.status}`)); };
      x.onerror = () => rej(new Error('Falha de rede no envio.')); x.send(fd);
    });
    await acompanharJob(xhrRes.job, 0.2);
    await carregarProjetos(); await abrirProjeto(xhrRes.projeto, 'plano');
    toast('Arquivo lido. Revise e aprove o plano de tratamento.', 'ok');
  } catch (e) { fecharTravado(); toast(e.message, 'err'); await carregarProjetos(); render(); }
}
function modalProgresso(etapa, p) {
  const b = abrirModal(`<div class="modal-head"><h3>⚙️ Processando</h3></div><div id="pg-etapa" class="muted">${esc(etapa)}</div>
    <div class="progress"><div id="pg-bar" style="width:${p * 100}%"></div></div><div id="pg-pct" class="small muted">${nf(0).format(p * 100)}%</div>
    <ul id="pg-etapas" class="lista-limpa small muted" style="margin-top:10px"></ul>`);
  b.dataset.travado = '1';
}
function atualizarProgresso(etapa, p, etapas) {
  if (!$('#pg-bar')) return;
  $('#pg-etapa').textContent = etapa; $('#pg-bar').style.width = (p * 100).toFixed(1) + '%'; $('#pg-pct').textContent = nf(0).format(p * 100) + '%';
  if (etapas) $('#pg-etapas').innerHTML = etapas.map((e) => `<li>${e.fim ? '✔' : '…'} ${esc(e.nome)}${e.fim ? ` <span class="tech">(${nf(1).format(e.fim - e.inicio)} s)</span>` : ''}</li>`).join('');
}
function fecharTravado() { delete $('#modal-box').dataset.travado; fecharModal(); }
async function acompanharJob(jid, ini = 0) {
  for (;;) {
    const j = await api(`/api/jobs/${jid}`);
    atualizarProgresso(j.etapa, ini + (1 - ini) * j.progresso, j.etapas);
    if (j.status === 'concluido') { fecharTravado(); return j; }
    if (j.status === 'erro') { fecharTravado(); throw new Error(j.erro || 'Falha no processamento.'); }
    await new Promise((r) => setTimeout(r, 500));
  }
}

/* ───────────── filtros globais ───────────── */
function renderFiltros() {
  const bar = $('#barra-filtros');
  const mostrar = S.meta && S.meta.status === 'pronto' && !['projetos', 'plano', 'admin', 'modelo', 'integracoes'].includes(S.view);
  bar.classList.toggle('hidden', !mostrar);
  if (!mostrar || !S.painel) return;
  const dims = S.painel.dimensoes || [];
  const dc = S.meta.data_principal;
  const per = S.filtros.__periodo || {};
  const chips = Object.entries(S.filtros).filter(([k]) => k !== '__periodo').map(([k, v]) =>
    `<span class="chip">${esc(k)}: ${esc(v.slice(0, 3).join(', '))}${v.length > 3 ? '…' : ''}<button data-rm="${esc(k)}" aria-label="remover filtro">✕</button></span>`).join('');
  bar.innerHTML = `<span class="filter-label">Filtros</span>
    ${dims.map((d) => `<div class="fgrp"><button class="btn btn-xs ${S.filtros[d] ? 'on' : ''}" data-fd="${esc(d)}">${esc(d)} ▾</button></div>`).join('')}
    ${dc ? `<span class="filter-label" style="margin-left:6px">${esc(dc)}</span><input type="date" class="input" id="f-de" style="width:auto;padding:4px 8px" value="${esc(per.de || '')}"><span class="muted small">até</span><input type="date" class="input" id="f-ate" style="width:auto;padding:4px 8px" value="${esc(per.ate || '')}">` : ''}
    ${chips}
    ${Object.keys(S.filtros).length ? '<button class="btn btn-xs btn-danger" id="f-limpar" style="margin-left:auto">✕ Limpar filtros</button>' : ''}`;
  $$('[data-rm]', bar).forEach((b) => b.onclick = () => { delete S.filtros[b.dataset.rm]; carregarPainel(); });
  if ($('#f-limpar')) $('#f-limpar').onclick = () => { S.filtros = {}; carregarPainel(); };
  const per2 = () => { const de = $('#f-de').value, ate = $('#f-ate').value; if (de || ate) S.filtros.__periodo = { coluna: dc, de: de || null, ate: ate || null }; else delete S.filtros.__periodo; carregarPainel(); };
  if ($('#f-de')) { $('#f-de').onchange = per2; $('#f-ate').onchange = per2; }
  $$('[data-fd]', bar).forEach((b) => b.onclick = (e) => abrirDropdown(b.dataset.fd, b.parentElement, e));
}
async function abrirDropdown(dim, cont, ev) {
  ev.stopPropagation();
  $$('.fdd').forEach((x) => x.remove());
  const rk = (S.painel.rankings || []).find((r) => r.dimensao === dim);
  let membros = rk ? rk.itens.filter((i) => !i.outros).map((i) => i.membro) : [];
  if (rk && rk.itens.some((i) => i.outros)) {
    try { const r = await api(`/api/projetos/${S.pid}/sql`, { body: { sql: `SELECT COALESCE(CAST("${dim.replace(/"/g, '""')}" AS VARCHAR), '(vazio)') AS v, COUNT(*) n FROM fato GROUP BY 1 ORDER BY 2 DESC LIMIT 500` } }); if (r.ok) membros = r.linhas.map((l) => l[0]); } catch {}
  }
  const sel = new Set(S.filtros[dim] || []);
  const dd = document.createElement('div'); dd.className = 'fdd';
  dd.innerHTML = `<input class="input" placeholder="Buscar…" style="margin-bottom:6px;padding:5px 8px">` + membros.map((m) => `<label><input type="checkbox" value="${esc(m)}" ${sel.has(m) ? 'checked' : ''}> ${esc(m)}</label>`).join('') +
    `<div class="inline" style="margin-top:6px"><button class="btn btn-xs btn-primary">Aplicar</button><button class="btn btn-xs">Limpar</button></div>`;
  cont.appendChild(dd);
  dd.onclick = (e) => e.stopPropagation();
  $('input.input', dd).oninput = (e) => $$('label', dd).forEach((l) => l.classList.toggle('hidden', !l.textContent.toLowerCase().includes(e.target.value.toLowerCase())));
  const [ap, lp] = $$('button', dd);
  ap.onclick = () => { const v = $$('input[type=checkbox]:checked', dd).map((c) => c.value); if (v.length) S.filtros[dim] = v; else delete S.filtros[dim]; dd.remove(); carregarPainel(); };
  lp.onclick = () => { delete S.filtros[dim]; dd.remove(); carregarPainel(); };
}
document.addEventListener('click', () => $$('.fdd').forEach((x) => x.remove()));
function filtrarPor(dim, membro) {
  if (!membro || membro.startsWith('Outros (')) return;
  S.filtros[dim] = [membro]; toast(`Filtro cruzado: ${dim} = ${membro}`); carregarPainel();
}

/* ───────────── helpers de medidas ───────────── */
const med = (id) => (S.meta.medidas || []).find((m) => m.id === id);
function varTag(atual, anterior, sentido) {
  if (atual == null || anterior == null || anterior === 0) return '';
  const d = (atual - anterior) / Math.abs(anterior);
  const bom = sentido === 'menor_melhor' ? d < 0 : d > 0;
  const cls = Math.abs(d) < 0.005 ? 'neutral' : bom ? 'up' : 'down';
  return `<span class="${cls}">${d > 0 ? '▲' : d < 0 ? '▼' : '■'} ${nf(1).format(Math.abs(d) * 100)}%</span>`;
}
function kpiCard(m, prim) {
  const p = S.painel; const v = p.kpis[m.id];
  const cmp = p.periodos ? `${varTag(p.kpis_atual?.[m.id], p.kpis_anterior?.[m.id], m.sentido)} <span>${esc(p.periodos.rotulo_atual)} vs ${esc(p.periodos.rotulo_anterior)}</span>` : '';
  return `<button class="kpi-card ${prim ? 'prim' : ''}" data-lin="${esc(m.id)}" title="${esc(m.definicao)} — clique para ver fórmula e linhas de origem">
    <div class="kpi-lbl"><span>${esc(m.nome)}</span><span class="tech">ƒx</span></div><div class="kpi-val">${fmt(v, m.unidade)}</div>
    <div class="kpi-sub">${cmp || esc(m.grupo)}</div></button>`;
}
function ligarLinhagem(root) { $$('[data-lin]', root).forEach((b) => b.onclick = () => abrirLinhagem(b.dataset.lin)); }

async function abrirLinhagem(mid, pagina = 1) {
  const b = abrirModal('<div class="empty">Carregando linhagem…</div>', true);
  try {
    const r = await api(`/api/projetos/${S.pid}/linhagem`, { body: { medida: mid, filtros: S.filtros, pagina } });
    const m = r.medida; const L = r.linhas_origem;
    b.innerHTML = `<div class="modal-head"><h3>ƒx ${esc(m.nome)} = ${fmt(r.valor, m.unidade)}</h3><button class="btn btn-xs" data-fechar>✕</button></div>
      <p class="muted" style="margin-bottom:10px">${esc(m.definicao)}</p>
      <div class="inline small" style="margin-bottom:10px"><span class="tag">Colunas: ${esc(m.colunas.join(', ') || 'todas as linhas')}</span>
        <span class="tag tag-muted">Filtros: ${esc(r.filtros.join('; ') || 'nenhum')}</span><span class="tag tag-muted">Unidade: ${esc(m.unidade)}</span></div>
      <div class="tabs">${['sql', 'dax', 'python'].map((k, i) => `<button class="btn btn-xs ${i ? '' : 'on'}" data-tab="${k}">${k.toUpperCase()}</button>`).join('')}<button class="btn btn-xs" id="cp">Copiar</button></div>
      <pre class="code" id="code">${esc(r.sql_completo)}</pre>
      <div class="card-title" style="margin-top:14px">Linhas de origem <span class="card-sub">critério: ${esc(r.criterio_linhas)} · ${fint(L.total)} linha(s) · coluna "Linha" = linha na planilha original</span></div>
      ${tabelaLinhas(L)}
      <div class="pager"><span>Página ${L.pagina} de ${Math.max(1, Math.ceil(L.total / L.por_pagina))}</span><span class="inline">
        <button class="btn btn-xs" id="lp" ${L.pagina <= 1 ? 'disabled' : ''}>‹</button><button class="btn btn-xs" id="ln" ${L.pagina * L.por_pagina >= L.total ? 'disabled' : ''}>›</button></span></div>`;
    const codes = { sql: r.sql_completo, dax: `${m.nome} = ${m.dax}`, python: `import pandas as pd\nd = pd.read_parquet("fato.parquet")  # + filtros: ${r.filtros.join('; ') || 'nenhum'}\nvalor = ${m.python}` };
    $$('[data-tab]', b).forEach((t) => t.onclick = () => { $$('[data-tab]', b).forEach((x) => x.classList.toggle('on', x === t)); $('#code', b).textContent = codes[t.dataset.tab]; });
    $('#cp', b).onclick = () => navigator.clipboard.writeText($('#code', b).textContent).then(() => toast('Copiado.'));
    $$('[data-fechar]', b).forEach((x) => x.onclick = fecharModal);
    $('#lp', b).onclick = () => abrirLinhagem(mid, pagina - 1); $('#ln', b).onclick = () => abrirLinhagem(mid, pagina + 1);
  } catch (e) { b.innerHTML = `<div class="aviso err">${esc(e.message)}</div>`; }
}
function tabelaLinhas(L, ordenavel) {
  const tipos = S.meta.tipos;
  const cols = L.colunas;
  const cab = cols.map((c) => c === '__registro' ? '<th class="tech">Reg.</th>' : c === '__linha' ? '<th class="tech">Linha</th>' :
    `<th class="${ordenavel ? 'sort' : ''}" data-ord="${esc(c)}">${esc(c)}${L.mascaradas.includes(c) ? ' 🔒' : ''}${S.tabela.ordem && S.tabela.ordem.coluna === c ? (S.tabela.ordem.desc ? ' ▼' : ' ▲') : ''}</th>`).join('');
  const corpo = L.linhas.map((r) => '<tr>' + r.map((v, i) => {
    const c = cols[i]; const t = tipos[c] ? (tipos[c].tipo_final || tipos[c].tipo) : (c === 'motivo' ? 'texto' : 'inteiro');
    const num = ['inteiro', 'decimal', 'moeda', 'percentual'].includes(t) && c !== '__registro' && c !== '__linha';
    return `<td class="${num ? 'num' : ''} ${c.startsWith('__') ? 'tech' : ''}" title="${esc(v)}">${c.startsWith('__') ? esc(v) : fcel(v, t)}</td>`;
  }).join('') + '</tr>').join('');
  return `<div class="table-wrap"><table class="t"><thead><tr>${cab}</tr></thead><tbody>${corpo || `<tr><td colspan="${cols.length}" class="empty">Nenhuma linha.</td></tr>`}</tbody></table></div>`;
}
function evidencias(evs) {
  return (evs || []).map((e) => `<span class="ev" ${e.medida ? `data-lin="${esc(e.medida)}"` : ''} title="${esc(e.origem)}">${esc(e.rotulo)}: ${esc(e.texto)}</span>`).join('');
}
function pillNarr(it, cls) {
  const c = it.confianca || {};
  return `<div class="pill ${cls}">${esc(it.texto || it.acao)}${it.estimativa ? ' <span class="tag tag-warn">estimativa</span>' : ''}
    <div class="meta">${evidencias(it.evidencias)}${c.nivel ? `<span class="small conf-${esc(c.nivel)}" title="${esc(c.motivo)}">● confiança ${esc(c.nivel)}</span>` : ''}</div></div>`;
}

/* ───────────── render principal ───────────── */
function render(carregando) {
  limparGraficos();
  atualizarNav();
  renderFiltros();
  const v = $('#view');
  if (carregando && S.meta && S.meta.status === 'pronto' && !['projetos', 'plano', 'admin', 'integracoes'].includes(S.view)) {
    v.innerHTML = '<div class="card empty">⚙️ Calculando no motor de dados…</div>'; return;
  }
  const fn = VIEWS[S.view] || VIEWS.projetos;
  v.dataset.seq = String(++S.seq);
  const meu = v.dataset.seq;
  const erroTela = (e) => {
    console.error(e);
    if (v.dataset.seq !== meu) return;
    v.innerHTML = `<div class="aviso err">Não foi possível montar esta página: ${esc((e && e.message) || e)}. <button class="btn btn-xs" id="tela-de-novo">Tentar de novo</button></div>`;
    $('#tela-de-novo', v).onclick = () => render();
  };
  try {
    const r = fn(v);
    if (r && typeof r.then === 'function') r.then(() => { if (v.dataset.seq === meu) ligarLinhagem(v); }, erroTela);
  } catch (e) { erroTela(e); }
  ligarLinhagem(v);
}

const VIEWS = {};

/* ── Projetos ── */
VIEWS.projetos = (v) => {
  const podeEnviar = S.user.perfil !== 'leitor';
  v.innerHTML = `
  ${podeEnviar ? `<div class="card"><div id="dz" class="dropzone" tabindex="0" role="button" aria-label="Enviar planilha">
    <h2>Arraste sua planilha aqui</h2>
    <p>CSV, TSV, TXT, XLSX (várias abas) e XLS · encoding, separador, cabeçalho real e linhas de total detectados automaticamente · padrão brasileiro (dd/mm/aaaa, R$ 1.234,56)</p>
    <button class="btn btn-primary" type="button">Selecionar arquivo</button></div>
    <div class="guar"><div><strong>Integridade</strong>Nenhum número sem origem. Toda limpeza é proposta e só aplicada com sua aprovação, com registro em log.</div>
    <div><strong>Reconciliação</strong>Linhas lidas = processadas + rejeitadas (com motivo). Totais do painel conferidos com a base.</div>
    <div><strong>Linhagem</strong>Clique em qualquer KPI para ver fórmula, DAX, SQL, Python e as linhas de origem.</div></div></div>` : ''}
  <div class="card"><div class="card-title">Projetos da organização <span class="card-sub">${S.projetos.length} projeto(s)</span></div>
    <div style="display:flex;flex-direction:column;gap:8px">${S.projetos.map((p) => `<div class="proj" data-p="${esc(p.id)}">
      <div><strong>${esc(p.nome)}</strong><div class="small muted">${esc(p.arquivo)} · ${p.linhas != null ? fint(p.linhas) + ' linhas · ' : ''}atualizado ${new Date(p.atualizado * 1000).toLocaleString('pt-BR')}</div></div>
      <span class="tag ${p.status === 'pronto' ? 'tag-ok' : p.status === 'erro' ? 'tag-err' : 'tag-warn'}">${esc({ pronto: 'Pronto', aguardando_aprovacao: 'Aguardando aprovação', processando: 'Processando', erro: 'Erro', recebido: 'Recebido' }[p.status] || p.status)}</span></div>`).join('') || '<div class="empty">Nenhum projeto ainda. Envie uma planilha para começar.</div>'}</div></div>`;
  const dz = $('#dz', v);
  if (dz) {
    dz.onclick = () => $('#file').click(); dz.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') $('#file').click(); };
    dz.ondragover = (e) => { e.preventDefault(); dz.classList.add('over'); }; dz.ondragleave = () => dz.classList.remove('over');
    dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove('over'); if (e.dataTransfer.files[0]) enviar(e.dataTransfer.files[0]); };
  }
  $$('[data-p]', v).forEach((el) => el.onclick = () => abrirProjeto(el.dataset.p));
};

/* ── Plano de tratamento (aprovação) ── */
VIEWS.plano = (v) => {
  const m = S.meta; const ing = m.ingestao; const pl = m.plano; const setor = m.setor_sugerido;
  const editavel = S.user.perfil !== 'leitor';
  const tiposOp = ['texto', 'inteiro', 'decimal', 'moeda', 'percentual', 'data', 'datahora'];
  const perfis = Object.fromEntries(m.perfil.colunas.map((p) => [p.coluna, p]));
  const jaAplicadas = new Set(m.acoes_aplicadas || []);
  const tiposAtuais = m.tipos || pl.tipos;
  const grav = { alta: 'tag-err', media: 'tag-warn', baixa: 'tag-muted', info: 'tag-muted' };
  v.innerHTML = `
  <div><div class="view-title">🧪 Plano de tratamento ${m.status === 'pronto' ? '<span class="tag tag-ok">aprovado</span>' : '<span class="tag tag-warn">aguardando sua aprovação</span>'}</div>
  <div class="view-desc">Nada foi alterado na sua planilha. Abaixo está o que o analista encontrou e o que ele propõe. Marque o que aprova; tudo fica registrado na auditoria.</div></div>
  <div class="grid">
    <div class="card s4"><div class="card-title">Leitura do arquivo</div><ul class="lista-limpa small">
      <li>Formato: <strong>${esc(ing.formato.toUpperCase())}</strong>${ing.encoding ? ` · encoding <strong>${esc(ing.encoding)}</strong>` : ''}${ing.delimitador ? ` · separador <strong>${esc(ing.delimitador === '\t' ? 'TAB' : ing.delimitador)}</strong>` : ''}</li>
      ${ing.aba ? `<li>Aba lida: <strong>${esc(ing.aba)}</strong> de ${ing.abas.length}</li>` : ''}
      <li>Cabeçalho real na linha <strong>${ing.linha_cabecalho}</strong>${ing.linhas_antes_cabecalho.length ? ` (${ing.linhas_antes_cabecalho.length} linha(s) de título ignoradas: <em>${esc(ing.linhas_antes_cabecalho.filter(Boolean).slice(0, 2).join(' / '))}</em>)` : ''}</li>
      <li>Registros lidos: <strong>${fint(ing.registros_lidos)}</strong> · rejeitados pelo leitor: <strong>${fint(ing.rejeitados_leitor_total)}</strong></li>
      <li>Colunas: <strong>${ing.colunas.length}</strong> · tempo de leitura ${nf(1).format(ing.segundos)} s</li>
      ${m.origem_integracao ? `<li>Origem: integração <strong>${esc(m.origem_integracao.nome)}</strong>${m.origem_integracao.tabela ? ` · tabela <strong>${esc(m.origem_integracao.tabela)}</strong>` : ''} · extraído em ${new Date(m.origem_integracao.extraido_em * 1000).toLocaleString('pt-BR')}</li>
      <li>Extração: <span class="tag ${m.origem_integracao.fecha ? 'tag-ok' : 'tag-err'}">${m.origem_integracao.fecha ? 'reconciliada' : 'divergente'}</span> ${esc(m.origem_integracao.equacao)}</li>
      ${(m.origem_integracao.filtros || []).length || m.origem_integracao.periodo ? `<li>Filtros na origem: ${esc([...(m.origem_integracao.filtros || []).map((f) => `${f.campo} ${f.operador} ${f.valor}`), ...(m.origem_integracao.periodo && m.origem_integracao.periodo.campo ? [`${m.origem_integracao.periodo.campo} entre ${m.origem_integracao.periodo.de || 'início'} e ${m.origem_integracao.periodo.ate || 'hoje'}`] : [])].join(' · ') || 'nenhum')}</li>` : ''}` : ''}</ul>
      ${ing.avisos.map((a) => `<div class="aviso" style="margin-top:8px">${esc(a)}</div>`).join('')}
      ${editavel ? `<details style="margin-top:10px"><summary class="small" style="cursor:pointer">Ajustar leitura (aba, cabeçalho, separador)</summary>
        <div style="margin-top:8px">${ing.abas.length > 1 ? `<div class="form-row"><label>Aba</label><select id="rp-aba" class="select">${ing.abas.map((a) => `<option ${a.nome === ing.aba ? 'selected' : ''}>${esc(a.nome)}</option>`).join('')}</select></div>` : ''}
        <div class="form-row"><label>Linha do cabeçalho</label><input id="rp-cab" class="input" type="number" min="1" value="${ing.linha_cabecalho}"></div>
        ${ing.formato === 'csv' ? `<div class="form-row"><label>Separador</label><select id="rp-del" class="select">${[';', ',', '\t', '|'].map((d) => `<option value="${esc(d)}" ${d === ing.delimitador ? 'selected' : ''}>${d === '\t' ? 'TAB' : d}</option>`).join('')}</select></div>
        <label class="small inline"><input type="checkbox" id="rp-comp"> Aceitar linhas com colunas faltando (completadas como vazio)</label>` : ''}
        <button class="btn btn-xs" id="rp-ok" style="margin-top:8px">↻ Reprocessar leitura</button></div></details>` : ''}
    </div>
    <div class="card s4"><div class="card-title">Nota de qualidade</div>
      <div class="big">${nf(1).format(pl.nota_qualidade.nota)}<span class="muted" style="font-size:1rem">/100</span></div>
      <div class="small muted">${esc(pl.nota_qualidade.formula)}</div>
      <ul class="lista-limpa small" style="margin-top:8px">${Object.entries(pl.nota_qualidade.componentes).map(([k, x]) => `<li>${esc(k)}: <strong>${fpct(x)}</strong></li>`).join('')}</ul></div>
    <div class="card s4"><div class="card-title">Setor do negócio</div>
      <div><strong>${esc(setor.nome)}</strong> · confiança <strong class="${setor.confianca >= 0.6 ? 'up' : 'down'}">${fpct(setor.confianca)}</strong></div>
      ${setor.perguntar ? '<div class="aviso" style="margin:8px 0">Confiança baixa: <strong>confirme o setor</strong> para o analista escolher os KPIs certos.</div>' : ''}
      <div class="small muted" style="margin:6px 0">Evidências: ${esc(setor.evidencias.slice(0, 5).join('; ') || 'nenhuma')}</div>
      <select id="ap-setor" class="select" ${editavel ? '' : 'disabled'}>${setor.perguntar ? '<option value="">— escolha o setor —</option>' : ''}
        ${Object.entries(S.estado.setores).map(([k, n]) => `<option value="${k}" ${(!setor.perguntar && k === (m.setor ? m.setor.setor : setor.setor)) ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></div>
  </div>
  <div class="card"><div class="card-title">Ações propostas <span class="card-sub">aplicadas somente se marcadas · pré-marcadas só as estruturais (linhas vazias e de total)</span></div>
    ${pl.acoes.length ? `<div style="display:flex;flex-direction:column;gap:6px">${pl.acoes.map((a) => `<label class="pill acao" style="display:flex;gap:10px;align-items:flex-start;cursor:pointer">
      <input type="checkbox" class="ap-acao" value="${esc(a.id)}" ${(m.status === 'pronto' ? jaAplicadas.has(a.id) : a.padrao) ? 'checked' : ''} ${editavel ? '' : 'disabled'} style="margin-top:3px">
      <span>${esc(a.descricao)} <span class="tag tag-muted">${fint(a.linhas)} linha(s)</span></span></label>`).join('')}</div>` : '<div class="muted">Nenhuma ação de limpeza necessária.</div>'}</div>
  <div class="card"><div class="card-title">Colunas e tipos propostos <span class="card-sub">a conversão de tipo também precisa da sua aprovação; valores que não convertem ficam vazios e são contados</span></div>
    <div class="table-wrap"><table class="t"><thead><tr><th>Coluna</th><th>Tipo proposto</th><th class="num">Preenchidos</th><th class="num">% vazios</th><th class="num">Distintos</th><th class="num">Falhas de conversão</th><th>Exemplos</th><th>Observações</th></tr></thead><tbody>
    ${Object.entries(pl.tipos).map(([c, t]) => { const p = perfis[c]; const atual = tiposAtuais[c] ? tiposAtuais[c].tipo : t.tipo; return `<tr>
      <td><strong>${esc(c)}</strong>${t.padrao ? ` <span class="tag tag-muted">${esc(t.padrao)}</span>` : ''}</td>
      <td><select class="select ap-tipo" data-c="${esc(c)}" data-prop="${esc(t.tipo)}" style="padding:3px 6px;width:auto" ${editavel && t.tipo !== 'vazia' ? '' : 'disabled'}>${(t.tipo === 'vazia' ? ['vazia'] : tiposOp).map((o) => `<option ${o === atual ? 'selected' : ''}>${o}</option>`).join('')}</select>${t.formato ? ` <span class="tech">${esc(t.formato)}</span>` : ''}</td>
      <td class="num">${fint(p.preenchidos)}</td><td class="num">${nf(1).format(p.pct_nulos * 100)}%</td><td class="num">${fint(p.distintos)}</td>
      <td class="num ${t.falhas_conversao ? 'down' : ''}">${t.falhas_conversao != null ? fint(t.falhas_conversao) : '—'}</td>
      <td class="small">${esc(p.top_valores.slice(0, 3).map((x) => x.valor).join(' · '))}</td>
      <td class="wrap small muted">${esc((p.observacoes || []).join(' '))}</td></tr>`; }).join('')}</tbody></table></div></div>
  <div class="card"><div class="card-title">Achados de qualidade <span class="card-sub">${pl.achados.length} achado(s)</span></div>
    ${pl.achados.map((a) => `<div class="pill ${a.gravidade === 'alta' ? 'risco' : ''}"><span class="tag ${grav[a.gravidade] || ''}">${esc(a.gravidade)}</span> ${esc(a.descricao)}${a.sugestao ? ` <em class="muted">${esc(a.sugestao)}</em>` : ''}</div>`).join('') || '<div class="muted">Nenhum achado.</div>'}</div>
  ${editavel ? `<div class="card" style="position:sticky;bottom:10px;z-index:5;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap">
    <div class="small muted">Ao aprovar: as ações marcadas e os tipos escolhidos são aplicados, a base é reconciliada e o analista monta modelo, KPIs, dashboards, diagnósticos e previsões.</div>
    <button class="btn btn-primary" id="ap-ok">✔ Aprovar plano e gerar análise</button></div>` : '<div class="aviso info">Seu perfil é somente leitura: peça a um editor para aprovar o plano.</div>'}`;
  if ($('#rp-ok', v)) $('#rp-ok', v).onclick = async () => {
    const body = { linha_cabecalho: +$('#rp-cab', v).value || null };
    if ($('#rp-aba', v)) body.aba = $('#rp-aba', v).value;
    if ($('#rp-del', v)) { body.delimitador = $('#rp-del', v).value; body.completar_colunas = $('#rp-comp', v).checked; }
    try { modalProgresso('Reprocessando', 0); const r = await api(`/api/projetos/${S.pid}/reprocessar`, { body }); await acompanharJob(r.job); await abrirProjeto(S.pid, 'plano'); }
    catch (e) { fecharTravado(); toast(e.message, 'err'); }
  };
  if ($('#ap-ok', v)) $('#ap-ok', v).onclick = async () => {
    const setorSel = $('#ap-setor', v).value;
    if (setor.perguntar && !setorSel) { toast('Escolha o setor do negócio antes de aprovar.', 'err'); $('#ap-setor', v).focus(); return; }
    const tipos = {};
    $$('.ap-tipo', v).forEach((s) => { if (s.value !== s.dataset.prop) tipos[s.dataset.c] = { tipo: s.value }; });
    const acoes = $$('.ap-acao:checked', v).map((c) => c.value);
    try {
      modalProgresso('Aplicando plano', 0);
      const r = await api(`/api/projetos/${S.pid}/aprovar`, { body: { acoes, tipos, setor: setorSel || null } });
      await acompanharJob(r.job); await carregarProjetos(); await abrirProjeto(S.pid, 'executiva');
      const rec = S.meta.reconciliacao; toast(`Reconciliação: ${rec.equacao} ${rec.fecha ? '✔' : '✖'}`, rec.fecha ? 'ok' : 'err');
    } catch (e) { fecharTravado(); toast(e.message, 'err'); }
  };
};

/* ── Visão Executiva ── */
VIEWS.executiva = (v) => {
  const p = S.painel; if (!p) { v.innerHTML = '<div class="card empty">Sem dados.</div>'; return; }
  const n = p.narrativa; const prim = med(p.primaria); const prad = med(p.primaria_aditiva);
  const kpis = S.meta.medidas.slice(0, 12);
  v.innerHTML = `
  ${!p.consistencia.ok ? '<div class="aviso err">Atenção: uma verificação de consistência falhou. Veja Qualidade e Reconciliação.</div>' : ''}
  ${S.meta.setor.perguntar ? '<div class="aviso">O setor foi classificado com confiança baixa. Ajuste em Modelo e Medidas se necessário.</div>' : ''}
  <div class="card"><div class="card-title">🧠 Resumo do analista <span class="card-sub">${esc(n.aviso)}</span></div>
    <div class="narr">
      <div class="narr-col"><h4>⭐ 3 pontos mais importantes</h4>${n.pontos.map((x) => pillNarr(x, '')).join('')}</div>
      <div class="narr-col"><h4>⚠️ Riscos</h4>${n.riscos.map((x) => pillNarr(x, 'risco')).join('')}</div>
      <div class="narr-col"><h4>🚀 Oportunidades</h4>${n.oportunidades.map((x) => pillNarr(x, 'oport')).join('')}</div>
      <div class="narr-col"><h4>✅ Próximas ações</h4>${n.acoes.slice(0, 5).map((a) => `<div class="pill acao"><strong>#${a.prioridade}</strong> ${esc(a.acao)}<div class="meta"><span class="tag tag-muted">impacto: ${esc(a.impacto_texto)}</span><span class="tag tag-muted">esforço: ${esc(a.esforco)}</span></div></div>`).join('') || '<div class="muted small">Sem ações recomendadas com segurança.</div>'}</div>
    </div></div>
  <div class="kpi-grid">${kpis.map((m) => kpiCard(m, m.primaria)).join('')}</div>
  <div class="grid">
    <div class="card s8"><div class="card-title">${esc(prad.nome)} ao longo do tempo <span class="card-sub">${p.serie ? esc(p.serie.coluna) + ' · ' + esc(p.serie.grao) : ''}${p.serie && p.serie.ultimo_parcial ? ' · ⚠ ' + esc(p.serie.ultimo_parcial.aviso) : ''}</span></div><div class="chart" id="c-serie"></div>${p.serie ? '' : '<div class="empty">Sem coluna de data.</div>'}</div>
    <div class="card s4"><div class="card-title">${esc(p.rankings[0] ? p.rankings[0].dimensao : '')} <span class="card-sub">clique para filtrar</span></div><div class="chart" id="c-pizza"></div></div>
    ${p.rankings.slice(1, 3).map((r, i) => `<div class="card s6"><div class="card-title">${esc(prad.nome)} por ${esc(r.dimensao)} <span class="card-sub">clique para filtrar</span></div><div class="chart" id="c-rk${i}"></div></div>`).join('')}
  </div>
  <div class="card small muted">✔ ${p.consistencia.checks.filter((c) => c.ok).length}/${p.consistencia.checks.length} verificações de consistência (totais do painel = base) · calculado em ${fint(p.tempo_ms)} ms · ${esc(p.filtros_aplicados.join('; ') || 'sem filtros')}</div>`;
  if (p.serie) graficoSerie($('#c-serie', v), p.serie, prad);
  if (p.rankings[0]) graficoPizza($('#c-pizza', v), p.rankings[0], prad);
  p.rankings.slice(1, 3).forEach((r, i) => graficoBarras($(`#c-rk${i}`, v), r, prad));
};

function graficoSerie(el, s, m, extra = {}) {
  const x = s.pontos.map((p) => fper(p.periodo, s.grao));
  const series = [{ name: m.nome, type: s.pontos.length > 60 ? 'line' : 'bar', data: s.pontos.map((p) => p.valor), showSymbol: false, smooth: false, barMaxWidth: 28,
    itemStyle: { borderRadius: [4, 4, 0, 0] }, areaStyle: s.pontos.length > 60 ? { opacity: 0.12 } : undefined }];
  if (extra.mm && s.pontos.some((p) => p.media_movel_3 != null)) series.push({ name: 'Média móvel 3', type: 'line', data: s.pontos.map((p) => p.media_movel_3 ?? null), showSymbol: false, lineStyle: { width: 2, type: 'dashed' } });
  if (extra.acum) series.push({ name: 'Acumulado', type: 'line', yAxisIndex: 1, data: s.pontos.map((p) => p.acumulado ?? null), showSymbol: false });
  grafico(el, { tooltip: { valueFormatter: (v) => fmt(v, m.unidade) }, xAxis: { type: 'category', data: x }, legend: { show: series.length > 1 },
    yAxis: extra.acum ? [{ type: 'value', axisLabel: { formatter: axFmt(m.unidade), color: css('--text2') }, splitLine: { lineStyle: { color: css('--border') } } }, { type: 'value', axisLabel: { formatter: axFmt(m.unidade), color: css('--text2') }, splitLine: { show: false } }] : { type: 'value', axisLabel: { formatter: axFmt(m.unidade) } },
    dataZoom: s.pontos.length > 40 ? [{ type: 'inside' }] : [], series });
}
function graficoBarras(el, r, m, horizontal = true) {
  const itens = r.itens.slice().reverse();
  const c = grafico(el, { tooltip: { trigger: 'item', formatter: (p) => `${esc(p.name)}<br><strong>${fmt(p.value, m.unidade)}</strong><br>${fint(itens[p.dataIndex].linhas)} linhas` },
    grid: { left: 8, right: 30, top: 8, bottom: 8, containLabel: true },
    yAxis: { type: 'category', data: itens.map((i) => i.membro), axisLabel: { width: 130, overflow: 'truncate' }, axisTick: { show: false } }, xAxis: { type: 'value', splitNumber: 4, axisLabel: { formatter: axFmt(m.unidade), hideOverlap: true } },
    series: [{ type: 'bar', data: itens.map((i, k) => ({ value: i.valor, itemStyle: { color: i.outros ? css('--text3') : cores()[0], borderRadius: [0, 4, 4, 0] } })), barMaxWidth: 22,
      label: { show: true, position: 'right', formatter: (p) => axFmt(m.unidade)(p.value), color: css('--text2'), fontSize: 10 } }] });
  if (c) c.on('click', (e) => filtrarPor(r.dimensao, e.name));
}
function graficoPizza(el, r, m) {
  const c = grafico(el, { tooltip: { trigger: 'item', formatter: (p) => `${esc(p.name)}<br><strong>${fmt(p.value, m.unidade)}</strong> (${nf(1).format(p.percent)}%)` }, legend: { bottom: 0, top: 'auto' },
    series: [{ type: 'pie', radius: ['45%', '72%'], center: ['50%', '45%'], itemStyle: { borderColor: css('--surface'), borderWidth: 2, borderRadius: 6 }, label: { show: false },
      data: r.itens.map((i) => ({ name: i.membro, value: i.valor })) }] });
  if (c) c.on('click', (e) => filtrarPor(r.dimensao, e.name));
}

/* ── Tendência ── */
VIEWS.tendencia = (v) => {
  const p = S.painel; const m = med(p.primaria_aditiva);
  if (!p.serie) { v.innerHTML = '<div class="card empty">A base não tem coluna de data: análise de tendência indisponível.</div>'; return; }
  const sm = p.serie_mensal;
  v.innerHTML = `<div class="view-title">📈 Tendência</div>
  <div class="grid">
    <div class="card s12"><div class="card-title">${esc(m.nome)} por mês com média móvel e acumulado <span class="card-sub">${sm.ultimo_parcial ? '⚠ ' + esc(sm.ultimo_parcial.aviso) : ''}</span></div><div class="chart alto" id="t1"></div></div>
    ${p.serie_primaria ? `<div class="card s6"><div class="card-title">${esc(med(p.primaria).nome)} por mês</div><div class="chart" id="t2"></div></div>` : ''}
    ${p.serie_registros ? `<div class="card s6"><div class="card-title">Registros (${esc(p.serie_registros.grao)})</div><div class="chart" id="t3"></div></div>` : ''}
    ${p.mapa_calor ? `<div class="card s6"><div class="card-title">Mapa de calor · ${p.mapa_calor.tipo === 'dia_hora' ? 'dia da semana × hora' : 'dia da semana × mês'}</div><div class="chart" id="t4"></div></div>` : ''}
    <div class="card s12"><div class="card-title">Inteligência de tempo (mês a mês) <span class="card-sub">MoM = vs. mês anterior · YoY = vs. mesmo mês do ano anterior · YTD = acumulado no ano</span></div>
      <div class="table-wrap" style="max-height:360px"><table class="t"><thead><tr><th>Mês</th><th class="num">${esc(m.nome)}</th><th class="num">MoM</th><th class="num">YoY</th><th class="num">YTD</th><th class="num">Média móvel 3</th><th class="num">Acumulado</th><th class="num">Linhas</th></tr></thead><tbody>
      ${sm.pontos.slice().reverse().map((x) => `<tr><td>${fper(x.periodo, 'mes')}${sm.ultimo_parcial && sm.ultimo_parcial.periodo.slice(0, 7) === x.periodo.slice(0, 7) ? ' <span class="tag tag-warn">parcial</span>' : ''}</td><td class="num">${fmt(x.valor, m.unidade)}</td>
        <td class="num">${x.var_anterior != null ? varTag(x.valor, x.valor / (1 + x.var_anterior), m.sentido) : '—'}</td><td class="num">${x.var_ano_anterior != null ? varTag(x.valor, x.valor / (1 + x.var_ano_anterior), m.sentido) : '—'}</td>
        <td class="num">${fmt(x.ytd, m.unidade)}</td><td class="num">${fmt(x.media_movel_3, m.unidade)}</td><td class="num">${fmt(x.acumulado, m.unidade)}</td><td class="num">${fint(x.linhas)}</td></tr>`).join('')}
      </tbody></table></div><div class="small muted" style="margin-top:6px">Linhas sem data: ${fint(sm.sem_data.linhas)} (${fmt(sm.sem_data.valor, m.unidade)}) — incluídas nos totais, fora do gráfico. DAX equivalente em Modelo e Medidas.</div></div>
  </div>`;
  graficoSerie($('#t1', v), sm, m, { mm: true, acum: true });
  if (p.serie_primaria) { const mp = med(p.primaria); graficoSerie($('#t2', v), p.serie_primaria, mp); }
  if (p.serie_registros) graficoSerie($('#t3', v), p.serie_registros, med('registros'));
  if (p.mapa_calor) {
    const h = p.mapa_calor; const vals = h.valores.map((x) => x[2] || 0);
    grafico($('#t4', v), { tooltip: { trigger: 'item', formatter: (q) => `${h.y[q.value[1]]} · ${h.x[q.value[0]]}<br><strong>${fmt(q.value[2], m.unidade)}</strong>` }, grid: { left: 8, right: 8, top: 8, bottom: 50, containLabel: true },
      xAxis: { type: 'category', data: h.x }, yAxis: { type: 'category', data: h.y },
      visualMap: { min: Math.min(...vals), max: Math.max(...vals), calculable: true, orient: 'horizontal', left: 'center', bottom: 0, inRange: { color: [css('--surface3'), cores()[0]] }, textStyle: { color: css('--text2') } },
      series: [{ type: 'heatmap', data: h.valores }] });
  }
};

/* ── Segmentação ── */
VIEWS.segmentacao = (v) => {
  const p = S.painel; const m = med(p.primaria_aditiva);
  const rks = p.rankings_primaria || [];
  const mp = med(p.primaria);
  v.innerHTML = `<div class="view-title">🧩 Segmentação</div><div class="view-desc">Clique em uma barra para aplicar filtro cruzado em todas as páginas.</div>
  <div class="grid">
    ${p.rankings.map((r, i) => `<div class="card s6"><div class="card-title">${esc(m.nome)} por ${esc(r.dimensao)} <span class="card-sub">Σ barras = ${fmt(r.soma_itens, m.unidade)}</span></div><div class="chart" id="sg${i}"></div></div>`).join('')}
    ${rks.map((r, i) => `<div class="card s6"><div class="card-title">${esc(mp.nome)} por ${esc(r.dimensao)}</div><div class="chart" id="sp${i}"></div></div>`).join('')}
    ${p.rankings[0] ? `<div class="card s6"><div class="card-title">Treemap · ${esc(p.rankings[0].dimensao)}</div><div class="chart" id="sgt"></div></div>` : ''}
    ${p.pareto ? `<div class="card s6"><div class="card-title">Curva ABC / Pareto · ${esc(p.pareto.dimensao)} <span class="card-sub">A=${fint(p.pareto.abc.A)} · B=${fint(p.pareto.abc.B)} · C=${fint(p.pareto.abc.C)}</span></div><div class="chart" id="sgp"></div><div class="small muted">${esc(p.pareto.regra)} ${fpct(p.pareto.pct_membros_80)} dos membros = 80% do total.</div></div>` : ''}
    ${p.boxplot && p.boxplot.itens.length ? `<div class="card s6"><div class="card-title">Distribuição de ${esc(p.boxplot.coluna)} por ${esc(p.boxplot.dimensao)} (boxplot)</div><div class="chart" id="sgb"></div></div>` : ''}
    ${p.histograma && p.histograma.bins.length ? `<div class="card s6"><div class="card-title">Histograma · ${esc(p.histograma.coluna)}</div><div class="chart" id="sgh"></div></div>` : ''}
    ${p.dispersao ? `<div class="card s6"><div class="card-title">Dispersão: ${esc(p.dispersao.a)} × ${esc(p.dispersao.b)} <span class="card-sub">r = ${nf(2).format(p.dispersao.r)} · amostra de ${fint(p.dispersao.pontos.length)} pontos</span></div><div class="chart" id="sgd"></div><div class="small muted">${esc(p.correlacoes.aviso)}</div></div>` : ''}
    ${p.correlacoes && p.correlacoes.pares.length ? `<div class="card s6"><div class="card-title">Matriz de correlação (Pearson)</div><div class="chart" id="sgc"></div></div>` : ''}
    ${p.rfm && p.rfm.ok ? `<div class="card s12"><div class="card-title">Segmentação RFM <span class="card-sub">${esc(p.rfm.metodo)}</span></div><div class="table-wrap"><table class="t"><thead><tr><th>Segmento</th><th class="num">Clientes</th><th class="num">Valor</th><th class="num">% do valor</th><th class="num">Recência média (dias)</th><th class="num">Frequência média</th></tr></thead><tbody>
      ${p.rfm.segmentos.map((s) => `<tr><td>${esc(s.segmento)}</td><td class="num">${fint(s.clientes)}</td><td class="num">${fmt(s.valor, 'moeda')}</td><td class="num">${fpct(s.pct_valor)}</td><td class="num">${nf(0).format(s.recencia_media)}</td><td class="num">${nf(1).format(s.frequencia_media)}</td></tr>`).join('')}</tbody></table></div></div>`
      : `<div class="card s12 small muted">RFM: ${esc(p.rfm ? p.rfm.motivo : '')}</div>`}
  </div>`;
  p.rankings.forEach((r, i) => graficoBarras($(`#sg${i}`, v), r, m));
  rks.forEach((r, i) => graficoBarras($(`#sp${i}`, v), r, mp));
  if (p.rankings[0]) { const r = p.rankings[0]; const c = grafico($('#sgt', v), { tooltip: { trigger: 'item', formatter: (q) => `${esc(q.name)}<br>${fmt(q.value, m.unidade)}` },
    series: [{ type: 'treemap', roam: false, nodeClick: false, breadcrumb: { show: false }, label: { color: '#fff' }, itemStyle: { borderColor: css('--surface'), borderWidth: 2, gapWidth: 2 },
      data: r.itens.map((i, k) => ({ name: i.membro, value: i.valor, itemStyle: { color: cores()[k % 10] } })) }] }); if (c) c.on('click', (e) => filtrarPor(r.dimensao, e.name)); }
  if (p.pareto) { const pc = p.pareto.curva; grafico($('#sgp', v), { tooltip: { trigger: 'axis' }, xAxis: { type: 'category', data: pc.map((x) => x.membro), axisLabel: { rotate: 40, width: 80, overflow: 'truncate' } },
    yAxis: [{ type: 'value', axisLabel: { formatter: axFmt(m.unidade), color: css('--text2') }, splitLine: { lineStyle: { color: css('--border') } } }, { type: 'value', max: 1, axisLabel: { formatter: axFmt('percentual'), color: css('--text2') }, splitLine: { show: false } }],
    grid: { left: 8, right: 8, top: 30, bottom: 8, containLabel: true }, legend: { show: true },
    series: [{ name: m.nome, type: 'bar', data: pc.map((x) => x.valor), itemStyle: { borderRadius: [3, 3, 0, 0] } }, { name: '% acumulado', type: 'line', yAxisIndex: 1, data: pc.map((x) => x.acumulado_pct), markLine: { silent: true, data: [{ yAxis: 0.8 }], lineStyle: { color: css('--warn') }, label: { formatter: '80%' } } }] }); }
  if (p.boxplot && p.boxplot.itens.length) grafico($('#sgb', v), { tooltip: { trigger: 'item' }, xAxis: { type: 'category', data: p.boxplot.itens.map((i) => i.membro), axisLabel: { rotate: 20, width: 90, overflow: 'truncate' } }, yAxis: { type: 'value', axisLabel: { formatter: axFmt('') } },
    series: [{ type: 'boxplot', data: p.boxplot.itens.map((i) => i.box), itemStyle: { color: css('--accent-s'), borderColor: cores()[0] } }] });
  if (p.histograma && p.histograma.bins.length) grafico($('#sgh', v), { tooltip: { trigger: 'axis' }, xAxis: { type: 'category', data: p.histograma.bins.map((b) => axFmt('')(b.de)) }, yAxis: { type: 'value' },
    series: [{ type: 'bar', name: 'linhas', data: p.histograma.bins.map((b) => b.n), barCategoryGap: '4%', itemStyle: { color: cores()[1] } }] });
  if (p.dispersao) grafico($('#sgd', v), { tooltip: { trigger: 'item', formatter: (q) => `${esc(p.dispersao.a)}: ${nf(2).format(q.value[0])}<br>${esc(p.dispersao.b)}: ${nf(2).format(q.value[1])}` },
    xAxis: { type: 'value', name: p.dispersao.a, splitLine: { show: false } }, yAxis: { type: 'value', name: p.dispersao.b }, series: [{ type: 'scatter', symbolSize: 5, data: p.dispersao.pontos, itemStyle: { opacity: 0.6 } }] });
  if (p.correlacoes && p.correlacoes.pares.length) { const cols = p.correlacoes.colunas; const d = [];
    cols.forEach((a, i) => cols.forEach((b, j) => { if (i === j) d.push([i, j, 1]); else { const q = p.correlacoes.pares.find((x) => (x.a === a && x.b === b) || (x.a === b && x.b === a)); d.push([i, j, q ? +q.r.toFixed(2) : null]); } }));
    grafico($('#sgc', v), { tooltip: { trigger: 'item', formatter: (q) => `${esc(cols[q.value[0]])} × ${esc(cols[q.value[1]])}: r = ${q.value[2]}` }, grid: { left: 8, right: 8, top: 8, bottom: 50, containLabel: true },
      xAxis: { type: 'category', data: cols, axisLabel: { rotate: 30, width: 80, overflow: 'truncate' } }, yAxis: { type: 'category', data: cols, inverse: true, axisLabel: { width: 90, overflow: 'truncate' } },
      visualMap: { min: -1, max: 1, orient: 'horizontal', left: 'center', bottom: 0, inRange: { color: ['#ef4444', css('--surface3'), cores()[0]] }, textStyle: { color: css('--text2') } },
      series: [{ type: 'heatmap', data: d, label: { show: cols.length <= 7, color: css('--text') } }] }); }
};

/* ── Diagnóstico ── */
VIEWS.diagnostico = (v) => {
  const p = S.painel; const d = p.diagnostico;
  if (!d) { v.innerHTML = '<div class="card"><div class="aviso">Não foi possível concluir com segurança: é preciso uma coluna de data com pelo menos dois meses completos para comparar períodos.</div></div>'; return; }
  const un = d.unidade;
  const bloco = (dec, id) => !dec ? '' : `
    <div class="card s12"><div class="card-title">${esc(dec.medida_decomposta)}: ${esc(dec.rotulo_base)} → ${esc(dec.rotulo_atual)}
      <span class="card-sub">${fmt(dec.valor_base, un)} → ${fmt(dec.valor_atual, un)} · Δ ${fmt(dec.delta, un)}${dec.delta_pct != null ? ` (${nf(1).format(dec.delta_pct * 100)}%)` : ''}${dec.taxa_base != null ? ` · ${esc(med(dec.medida).nome)}: ${fpct(dec.taxa_base)} → ${fpct(dec.taxa_atual)}` : ''}</span></div>
      ${dec.dimensoes.length ? `<div class="inline" style="margin-bottom:8px"><span class="small muted">Dimensão:</span><select class="select" id="${id}-sel" style="width:auto">${dec.dimensoes.map((x, i) => `<option value="${i}">${esc(x.dimensao)} — poder explicativo ${nf(0).format(x.poder_explicativo * 100)}%</option>`).join('')}</select></div>
      <div class="grid"><div class="s7"><div class="chart alto" id="${id}-cas"></div></div><div class="s5"><div id="${id}-tab"></div></div></div>` : '<div class="muted">Sem variação para decompor.</div>'}</div>`;
  v.innerHTML = `<div class="view-title">🔍 Diagnóstico — por que aconteceu</div>
    <div class="view-desc">Decomposição da variação: Δ total = soma dos Δ de cada membro (fecha exatamente). Dimensões ordenadas pelo membro que mais se afasta de uma variação proporcional. ${p.periodos.ultimo_mes_parcial ? 'O último mês está incompleto e foi excluído da comparação.' : ''} A decomposição mostra <strong>onde</strong> a variação ocorreu; a causa de negócio deve ser confirmada.</div>
    <div class="grid">${bloco(d, 'dm')}${bloco(p.diagnostico_yoy, 'dy')}
    ${p.risco_segmento && p.risco_segmento.length ? `<div class="card s12"><div class="card-title">Segmentos com ${esc(med(p.medida_taxa).nome.toLowerCase())} acima da média <span class="card-sub">excesso = casos − taxa geral × linhas do segmento; mín. 30 linhas</span></div>
      <div class="table-wrap"><table class="t"><thead><tr><th>Dimensão</th><th>Membro</th><th class="num">Linhas</th><th class="num">Casos</th><th class="num">Taxa</th><th class="num">Taxa geral</th><th class="num">Excesso de casos</th></tr></thead><tbody>
      ${p.risco_segmento.map((r) => `<tr><td>${esc(r.dimensao)}</td><td><a href="#" data-f="${esc(r.dimensao)}" data-m="${esc(r.membro)}">${esc(r.membro)}</a></td><td class="num">${fint(r.linhas)}</td><td class="num">${fint(r.casos)}</td><td class="num down">${fpct(r.taxa)}</td><td class="num">${fpct(r.taxa_geral)}</td><td class="num">${fint(r.excesso_casos)}</td></tr>`).join('')}</tbody></table></div></div>` : ''}
    </div>`;
  const ligar = (dec, id) => {
    if (!dec || !dec.dimensoes.length) return;
    const desenhar = (i) => {
      const x = dec.dimensoes[i]; let acc = 0; const base = [], val = [], cor = [];
      x.cascata.forEach((c) => { if (c.tipo === 'total') { base.push(0); val.push(c.valor); cor.push(cores()[0]); acc = c.valor; } else { const ini = c.valor >= 0 ? acc : acc + c.valor; base.push(ini); val.push(Math.abs(c.valor)); cor.push(c.valor >= 0 ? '#10b981' : '#ef4444'); acc += c.valor; } });
      S.charts = S.charts.filter((c) => { if (c.getDom().id === `${id}-cas`) { c.dispose(); return false; } return true; });
      grafico($(`#${id}-cas`, v), { tooltip: { trigger: 'axis', formatter: (q) => { const k = q[0].dataIndex; const c = x.cascata[k]; return `${esc(c.rotulo)}<br><strong>${c.tipo === 'delta' && c.valor > 0 ? '+' : ''}${fmt(c.valor, un)}</strong>`; } },
        xAxis: { type: 'category', data: x.cascata.map((c) => c.rotulo), axisLabel: { rotate: 30, width: 90, overflow: 'truncate' } }, yAxis: { type: 'value', axisLabel: { formatter: axFmt(un) } },
        series: [{ type: 'bar', stack: 'w', data: base, itemStyle: { color: 'transparent' }, tooltip: { show: false } }, { type: 'bar', stack: 'w', data: val.map((y, k) => ({ value: y, itemStyle: { color: cor[k], borderRadius: 3 } })) }] });
      $(`#${id}-tab`, v).innerHTML = `<div class="table-wrap" style="max-height:380px"><table class="t"><thead><tr><th>${esc(x.dimensao)}</th><th class="num">${esc(dec.rotulo_base)}</th><th class="num">${esc(dec.rotulo_atual)}</th><th class="num">Δ</th><th class="num">% do Δ</th></tr></thead><tbody>
        ${x.membros.map((mm) => `<tr><td>${esc(mm.membro)}</td><td class="num">${fmt(mm.base, un)}</td><td class="num">${fmt(mm.atual, un)}</td><td class="num ${mm.delta >= 0 ? 'up' : 'down'}">${mm.delta > 0 ? '+' : ''}${fmt(mm.delta, un)}</td><td class="num">${nf(0).format(mm.contribuicao * 100)}%</td></tr>`).join('')}
        ${x.demais.n ? `<tr><td class="muted">Demais (${x.demais.n})</td><td></td><td></td><td class="num">${fmt(x.demais.delta, un)}</td><td></td></tr>` : ''}</tbody></table></div><div class="small ${x.fecha ? 'up' : 'down'}" style="margin-top:6px">${x.fecha ? '✔ Σ Δ membros = Δ total' : '✖ decomposição não fecha'}</div>`;
    };
    $(`#${id}-sel`, v).onchange = (e) => desenhar(+e.target.value); desenhar(0);
  };
  ligar(d, 'dm'); ligar(p.diagnostico_yoy, 'dy');
  $$('[data-f]', v).forEach((a) => a.onclick = (e) => { e.preventDefault(); filtrarPor(a.dataset.f, a.dataset.m); });
};

/* ── Previsão e cenários ── */
VIEWS.previsao = (v) => {
  const p = S.painel; const pr = p.previsao; const m = med(p.primaria_aditiva);
  const taxa = p.medida_taxa ? med(p.medida_taxa) : null;
  v.innerHTML = `<div class="view-title">🔮 Previsão e cenários <span class="tag tag-warn">ESTIMATIVAS — não são fatos</span></div>
  <div class="grid">
    <div class="card s8"><div class="card-title">Previsão de ${esc(m.nome)}</div>${pr.ok ? '<div class="chart alto" id="pv"></div>' : `<div class="aviso">Não foi possível concluir com segurança. ${esc(pr.motivo)}</div>`}</div>
    <div class="card s4"><div class="card-title">Acurácia e limitações</div>${pr.ok ? `
      <div class="inline" style="margin-bottom:8px"><span class="tag ${pr.confiabilidade === 'alta' ? 'tag-ok' : pr.confiabilidade === 'média' ? 'tag-warn' : 'tag-err'}">Confiabilidade ${esc(pr.confiabilidade)}</span><span class="tag tag-muted">horizonte confiável: ${pr.horizonte_confiavel} ${esc(pr.grao)}(s)</span></div>
      <ul class="lista-limpa small"><li>Modelo: ${esc(pr.modelo)}</li><li>MAPE (backtest): <strong>${pr.backtest.mape != null ? fpct(pr.backtest.mape) : '—'}</strong></li><li>MAE: <strong>${fmt(pr.backtest.mae, m.unidade)}</strong> · RMSE: <strong>${fmt(pr.backtest.rmse, m.unidade)}</strong></li><li>${esc(pr.backtest.metodo)}</li>
      ${pr.limitacoes.filter(Boolean).map((l) => `<li class="muted">• ${esc(l)}</li>`).join('')}</ul>
      <div class="table-wrap" style="margin-top:10px"><table class="t"><thead><tr><th>Período</th><th class="num">Previsto</th><th class="num">Mín. 95%</th><th class="num">Máx. 95%</th></tr></thead><tbody>${pr.previsao.map((x) => `<tr><td>${fper(x.periodo, pr.grao)}</td><td class="num">${fmt(x.previsto, m.unidade)}</td><td class="num">${fmt(x.min95, m.unidade)}</td><td class="num">${fmt(x.max95, m.unidade)}</td></tr>`).join('')}</tbody></table></div>` : '<div class="muted small">Regras: mínimo de 24 meses, 52 semanas ou 90 dias contínuos; MAPE de backtest ≤ 50%.</div>'}</div>
    <div class="card s6"><div class="card-title">Simulação "e se" · ${esc(m.nome)}</div>
      <label class="small muted">Variação sobre a previsão/realizado: <strong id="sv">0%</strong></label><input type="range" id="sr" min="-30" max="30" value="0" style="width:100%">
      <div id="so" class="small" style="margin-top:8px"></div></div>
    ${taxa ? `<div class="card s6"><div class="card-title">Simulação "e se" · ${esc(taxa.nome)}</div>
      <label class="small muted">Reduzir em <strong id="cv">2,0</strong> p.p.</label><input type="range" id="cr" min="0" max="10" step="0.5" value="2" style="width:100%"><div id="co" class="small" style="margin-top:8px"></div></div>` : ''}
    <div class="card s12"><div class="card-title">Risco por registro (classificação) <span class="card-sub">gradient boosting · validação cruzada · importância por permutação</span><button class="btn btn-xs" id="btn-risco">▶ Treinar modelo de risco</button></div><div id="risco-out" class="small muted">Treina sob demanda (pode levar alguns segundos). Variáveis que "vazam" o resultado (motivo, data de cancelamento etc.) são excluídas.</div></div>
  </div>`;
  if (pr.ok) {
    const h = pr.historico, f = pr.previsao; const x = h.map((q) => fper(q.periodo, pr.grao)).concat(f.map((q) => fper(q.periodo, pr.grao)));
    const nul = h.map(() => null);
    grafico($('#pv', v), { tooltip: { valueFormatter: (q) => fmt(q, m.unidade) }, legend: { show: true, data: ['Realizado', 'Intervalo 95%', 'Previsto'] }, xAxis: { type: 'category', data: x }, yAxis: { type: 'value', axisLabel: { formatter: axFmt(m.unidade) } }, dataZoom: [{ type: 'inside' }],
      series: [{ name: 'Realizado', type: 'line', data: h.map((q) => q.valor).concat(f.map(() => null)), showSymbol: false },
        { name: 'Mín. 95%', type: 'line', stack: 'ic', data: nul.concat(f.map((q) => q.min95)), lineStyle: { opacity: 0 }, showSymbol: false, tooltip: {} },
        { name: 'Intervalo 95%', type: 'line', stack: 'ic', tooltip: { valueFormatter: () => '' }, data: nul.concat(f.map((q) => q.max95 - q.min95)), lineStyle: { opacity: 0 }, areaStyle: { color: css('--accent-s') }, showSymbol: false },
        { name: 'Previsto', type: 'line', data: nul.slice(0, -1).concat([h[h.length - 1].valor]).concat(f.map((q) => q.previsto)), lineStyle: { type: 'dashed', width: 2 }, symbol: 'circle' }] });
  }
  const base = pr.ok ? pr.previsao.reduce((a, q) => a + q.previsto, 0) : (p.kpis[m.id] || 0);
  const rot = pr.ok ? `soma prevista dos próximos ${pr.previsao.length} ${pr.grao}(s)` : 'total realizado no filtro';
  const sim = () => { const pct = +$('#sr', v).value; $('#sv', v).textContent = pct + '%'; $('#so', v).innerHTML = `Base: ${fmt(base, m.unidade)} (${rot}).<br>Cenário: <strong>${fmt(base * (1 + pct / 100), m.unidade)}</strong> · impacto <strong class="${pct >= 0 ? 'up' : 'down'}">${fmt(base * pct / 100, m.unidade)}</strong>.<br><span class="muted">Fórmula: base × (1 + ${pct}%). Cenário hipotético, não previsão.</span>`; };
  $('#sr', v).oninput = sim; sim();
  if (taxa) {
    const t = p.kpis[taxa.id] || 0; const n = p.kpis.registros || 0;
    const mens = S.meta.medidas.find((x) => x.id.startsWith('soma::') && x.unidade === 'moeda');
    const ticket = mens ? (p.kpis[mens.id] || 0) / (n || 1) : null;
    const simc = () => { const pp = +$('#cr', v).value; $('#cv', v).textContent = nf(1).format(pp);
      const evit = n * pp / 100;
      $('#co', v).innerHTML = `${esc(taxa.nome)} atual: ${fpct(t)} sobre ${fint(n)} registros → cenário: <strong>${fpct(Math.max(0, t - pp / 100))}</strong>.<br>Casos evitados: <strong>${fint(evit)}</strong> (= ${fint(n)} × ${nf(1).format(pp)} p.p.)` +
        (ticket ? `<br>Valor preservado estimado: <strong>${fmt(evit * ticket, 'moeda')}</strong> (casos × média de ${esc(mens.nome)} por registro = ${fmt(ticket, 'moeda')}).` : '') + '<br><span class="muted">Cenário hipotético.</span>'; };
    $('#cr', v).oninput = simc; simc();
  }
  $('#btn-risco', v).onclick = async () => {
    const o = $('#risco-out', v); o.innerHTML = '⚙️ Treinando…';
    try {
      const r = await api(`/api/projetos/${S.pid}/risco`, { body: {} });
      if (!r.ok && !r.auc_cv) { o.innerHTML = `<div class="aviso">Não foi possível concluir com segurança. ${esc(r.motivo)}</div>`; return; }
      o.innerHTML = `<div class="inline" style="margin-bottom:8px"><span class="tag ${r.qualidade === 'boa' ? 'tag-ok' : r.qualidade === 'moderada' ? 'tag-warn' : 'tag-err'}">AUC ${nf(3).format(r.auc_cv)} (${esc(r.qualidade)})</span><span class="tag tag-muted">${fint(r.amostra)} registros · ${fint(r.positivos)} eventos</span><span class="tag tag-warn">${esc(r.rotulo)}</span></div>
        ${r.variaveis_removidas_vazamento.length ? `<div class="aviso" style="margin-bottom:8px">Removidas por vazamento: ${esc(r.variaveis_removidas_vazamento.join(', '))}</div>` : ''}
        ${r.motivo ? `<div class="aviso">${esc(r.motivo)}</div>` : ''}
        <div class="grid"><div class="s5"><div class="chart" id="rk-imp"></div></div><div class="s7">${r.ok ? `<div class="card-title">Maiores riscos entre quem ainda não teve o evento</div><div class="table-wrap" style="max-height:280px"><table class="t"><thead><tr><th>Reg.</th><th class="num">Risco</th>${Object.keys(r.maiores_riscos[0] || {}).filter((k) => !['registro', 'risco'].includes(k)).map((k) => `<th>${esc(k)}</th>`).join('')}</tr></thead><tbody>
        ${r.maiores_riscos.map((x) => `<tr><td class="tech">${x.registro}</td><td class="num down">${fpct(x.risco)}</td>${Object.entries(x).filter(([k]) => !['registro', 'risco'].includes(k)).map(([, y]) => `<td>${fcel(y)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>` : ''}</div></div>
        <div class="small muted">${esc(r.metodo)}</div>`;
      const imp = r.importancias.slice().reverse();
      grafico($('#rk-imp', o), { tooltip: { trigger: 'axis' }, grid: { left: 8, right: 20, top: 8, bottom: 8, containLabel: true }, yAxis: { type: 'category', data: imp.map((i) => i.variavel) }, xAxis: { type: 'value', name: 'Δ AUC' }, series: [{ type: 'bar', data: imp.map((i) => i.importancia), itemStyle: { color: cores()[2], borderRadius: [0, 4, 4, 0] } }] });
    } catch (e) { o.innerHTML = `<div class="aviso err">${esc(e.message)}</div>`; }
  };
};

/* ── Alertas e ações ── */
VIEWS.alertas = (v) => {
  const p = S.painel; const n = p.narrativa; const an = p.anomalias; const m = med(p.primaria_aditiva);
  v.innerHTML = `<div class="view-title">🚨 Alertas e ações (prescritiva)</div>
  <div class="grid">
    <div class="card s12"><div class="card-title">Ações priorizadas <span class="card-sub">prioridade = impacto estimado ÷ esforço · sugestões, não ordens</span></div>
      ${n.acoes.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>#</th><th>Ação</th><th>Impacto estimado</th><th>Esforço</th><th>Evidência</th></tr></thead><tbody>${n.acoes.map((a) => `<tr><td>${a.prioridade}</td><td class="wrap">${esc(a.acao)}</td><td>${esc(a.impacto_texto)}</td><td>${esc(a.esforco)}</td><td class="small muted">${esc(a.evidencia)}</td></tr>`).join('')}</tbody></table></div>` : '<div class="muted">Nenhuma ação recomendada com segurança para os dados atuais.</div>'}</div>
    <div class="card s6"><div class="card-title">Alertas</div>${n.alertas.map((a) => `<div class="pill ${a.gravidade === 'alta' ? 'risco' : 'acao'}"><span class="tag tag-muted">${esc(a.tipo)}</span> ${esc(a.texto)}</div>`).join('') || '<div class="muted">Sem alertas.</div>'}</div>
    <div class="card s6"><div class="card-title">Anomalias em ${esc(m.nome)} <span class="card-sub">${an.ok ? esc(an.metodo) : ''}</span></div>${an.ok ? '<div class="chart" id="an"></div>' : `<div class="aviso">${esc(an.motivo)}</div>`}</div>
  </div>`;
  if (an.ok) {
    const set = new Map(an.anomalias.map((a) => [a.periodo.slice(0, 10), a]));
    grafico($('#an', v), { tooltip: { valueFormatter: (q) => fmt(q, m.unidade) }, xAxis: { type: 'category', data: an.serie.map((q) => fper(q.periodo, an.grao)) }, yAxis: { type: 'value', axisLabel: { formatter: axFmt(m.unidade) } }, dataZoom: [{ type: 'inside' }],
      series: [{ type: 'line', name: m.nome, data: an.serie.map((q) => q.valor), showSymbol: false },
        { type: 'scatter', name: 'Anomalia', symbolSize: 12, itemStyle: { color: '#ef4444' }, data: an.serie.map((q) => set.has(q.periodo.slice(0, 10)) ? q.valor : null) }] });
  }
};

/* ── Detalhe (tabela) ── */
VIEWS.detalhe = async (v) => {
  v.innerHTML = `<div class="card"><div class="card-title">📋 Registros <span class="card-sub">filtros globais aplicados · ordenação e busca no servidor · dados pessoais mascarados (LGPD)</span>
    <span class="inline"><input class="input" id="dbusca" placeholder="Buscar em colunas de texto…" style="width:260px;padding:5px 9px" value="${esc(S.tabela.busca)}">
    ${S.user.perfil === 'admin' ? '<label class="small inline"><input type="checkbox" id="drev"> mostrar dados pessoais (registrado na auditoria)</label>' : ''}
    <button class="btn btn-xs" id="drej">Ver linhas rejeitadas</button></span></div><div id="dtab"><div class="empty">Carregando…</div></div></div>`;
  let rej = false;
  const carregar = async () => {
    try {
      const L = await api(`/api/projetos/${S.pid}/linhas`, { body: { filtros: S.filtros, pagina: S.tabela.pagina, por_pagina: 100, busca: S.tabela.busca || null, ordem: S.tabela.ordem, revelar: $('#drev', v) ? $('#drev', v).checked : false, rejeitadas: rej } });
      const tp = Math.max(1, Math.ceil(L.total / L.por_pagina));
      $('#dtab', v).innerHTML = (rej ? '<div class="aviso info" style="margin-bottom:8px">Linhas rejeitadas pelo plano aprovado (com motivo). Não entram em nenhum cálculo.</div>' : '') + tabelaLinhas(L, !rej) +
        `<div class="pager"><span>${fint(L.total)} linha(s) · página ${L.pagina} de ${fint(tp)}</span><span class="inline"><button class="btn btn-xs" id="dp" ${L.pagina <= 1 ? 'disabled' : ''}>‹ Anterior</button><button class="btn btn-xs" id="dn" ${L.pagina >= tp ? 'disabled' : ''}>Próxima ›</button></span></div>`;
      $('#dp', v).onclick = () => { S.tabela.pagina--; carregar(); }; $('#dn', v).onclick = () => { S.tabela.pagina++; carregar(); };
      $$('th.sort', v).forEach((th) => th.onclick = () => { const c = th.dataset.ord; S.tabela.ordem = S.tabela.ordem && S.tabela.ordem.coluna === c ? { coluna: c, desc: !S.tabela.ordem.desc } : { coluna: c, desc: false }; S.tabela.pagina = 1; carregar(); });
    } catch (e) { $('#dtab', v).innerHTML = `<div class="aviso err">${esc(e.message)}</div>`; }
  };
  let t; $('#dbusca', v).oninput = (e) => { clearTimeout(t); t = setTimeout(() => { S.tabela.busca = e.target.value; S.tabela.pagina = 1; carregar(); }, 350); };
  if ($('#drev', v)) $('#drev', v).onchange = carregar;
  $('#drej', v).onclick = (e) => { rej = !rej; e.target.textContent = rej ? 'Ver linhas processadas' : 'Ver linhas rejeitadas'; S.tabela.pagina = 1; carregar(); };
  carregar();
};

/* ── Qualidade e reconciliação ── */
VIEWS.qualidade = (v) => {
  const m = S.meta; const r = m.reconciliacao; const p = S.painel;
  v.innerHTML = `<div class="view-title">🛡️ Qualidade dos dados e reconciliação</div>
  <div class="grid">
    <div class="card s6"><div class="card-title">Reconciliação de linhas</div><div class="equacao ${r.fecha ? 'up' : 'down'}">${r.fecha ? '✔' : '✖'} ${esc(r.equacao)}</div>
      <ul class="lista-limpa small" style="margin-top:10px">${r.rejeicoes_por_motivo.map((x) => `<li>Rejeitadas — ${esc(x.motivo)}: <strong>${fint(x.linhas)}</strong></li>`).join('') || '<li>Nenhuma linha rejeitada.</li>'}</ul>
      ${m.ingestao.rejeitados_leitor.length ? `<details style="margin-top:8px"><summary class="small">Registros rejeitados na leitura (${fint(m.ingestao.rejeitados_leitor_total)})</summary><div class="table-wrap" style="max-height:220px;margin-top:6px"><table class="t"><thead><tr><th>Linha</th><th>Motivo</th><th>Conteúdo</th></tr></thead><tbody>${m.ingestao.rejeitados_leitor.map((x) => `<tr><td>${x.linha}</td><td class="wrap">${esc(x.motivo)}</td><td>${esc(x.conteudo)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}</div>
    <div class="card s6"><div class="card-title">Totais do painel = base <span class="tag ${p && p.consistencia.ok ? 'tag-ok' : 'tag-err'}">${p && p.consistencia.ok ? 'todas conferem' : 'divergência'}</span></div>
      <ul class="lista-limpa small">${(p ? p.consistencia.checks : []).map((c) => `<li>${c.ok ? '✔' : '✖'} ${esc(c.verificacao)}: esperado ${fmt(c.esperado)} · obtido ${fmt(c.obtido)}</li>`).join('')}</ul></div>
    <div class="card s12"><div class="card-title">Conservação de valores por coluna numérica <span class="card-sub">Σ origem (convertida) = Σ processada + Σ rejeitada</span></div>
      <div class="table-wrap"><table class="t"><thead><tr><th>Coluna</th><th class="num">Σ origem</th><th class="num">Σ processada</th><th class="num">Σ rejeitada</th><th class="num">Diferença</th><th class="num">Valores (origem/processados)</th><th>OK</th></tr></thead><tbody>
      ${r.conservacao_valores.map((s) => `<tr><td>${esc(s.coluna)}</td><td class="num">${fmt(s.soma_origem)}</td><td class="num">${fmt(s.soma_processada)}</td><td class="num">${fmt(s.soma_rejeitada)}</td><td class="num">${nf(6).format(s.diferenca)}</td><td class="num">${fint(s.valores_origem)} / ${fint(s.valores_processados)}</td><td>${s.ok ? '✔' : '✖'}</td></tr>`).join('') || '<tr><td colspan="7" class="empty">Sem colunas numéricas.</td></tr>'}</tbody></table></div>
      ${r.falhas_conversao.length ? `<div class="aviso" style="margin-top:8px">Valores que ficaram vazios por falha de conversão: ${r.falhas_conversao.map((f) => `${esc(f.coluna)} (${fint(f.valores_vazios_por_falha)})`).join(', ')}.</div>` : ''}</div>
    <div class="card s6"><div class="card-title">Tratamentos aplicados (log)</div><ul class="lista-limpa small">${m.log_tratamento.map((l) => `<li>• ${esc(l.descricao)}</li>`).join('') || '<li>Nenhum.</li>'}</ul></div>
    <div class="card s6"><div class="card-title">Achados <span class="card-sub">nota ${nf(1).format(m.plano.nota_qualidade.nota)}/100</span></div>${m.plano.achados.slice(0, 30).map((a) => `<div class="pill ${a.gravidade === 'alta' ? 'risco' : ''} small">[${esc(a.gravidade)}] ${esc(a.descricao)}</div>`).join('')}</div>
    <div class="card s12"><div class="card-title">Perfil das colunas</div><div class="table-wrap"><table class="t"><thead><tr><th>Coluna</th><th>Tipo</th><th>Papel</th><th class="num">% vazios</th><th class="num">Distintos</th><th class="num">Mín. / Máx. tamanho</th><th>Valores mais frequentes</th></tr></thead><tbody>
      ${m.perfil.colunas.map((c) => `<tr><td>${esc(c.coluna)}</td><td>${esc((m.tipos[c.coluna] || {}).tipo_final || c.tipo)}</td><td>${esc((m.papeis[c.coluna] || {}).rotulo || '')}</td><td class="num">${nf(1).format(c.pct_nulos * 100)}%</td><td class="num">${fint(c.distintos)}</td><td class="num">${c.min_len ?? '—'} / ${c.max_len ?? '—'}</td><td class="small">${esc(c.top_valores.slice(0, 4).map((t) => `${t.valor} (${t.n})`).join(' · '))}</td></tr>`).join('')}</tbody></table></div></div>
  </div>`;
};

/* ── Modelo e medidas ── */
VIEWS.modelo = (v) => {
  const m = S.meta; const md = m.modelo; const ed = S.user.perfil !== 'leitor';
  v.innerHTML = `<div class="view-title">🧬 Modelo de dados e biblioteca de medidas</div>
  <div class="grid">
    <div class="card s7"><div class="card-title">Modelo estrela inferido</div><div class="chart alto" id="mg"></div></div>
    <div class="card s5"><div class="card-title">Estrutura</div><ul class="lista-limpa small">
      <li><strong>Fato</strong> — ${fint(md.fato.linhas)} linhas · granularidade: ${esc(md.fato.granularidade)}</li>
      ${md.calendario ? `<li><strong>Calendario</strong> — ${fint(md.calendario.linhas)} dias · ${esc(md.calendario.origem)}</li>` : '<li class="muted">Sem coluna de data: calendário não gerado.</li>'}
      ${md.dimensoes.map((d) => `<li><strong>${esc(d.nome)}</strong> — ${fint(d.linhas)} membros · chave ${esc(d.chave)}${d.atributos.length ? ' · atributos: ' + esc(d.atributos.join(', ')) : ''}</li>`).join('')}
      <li class="muted">Relacionamentos: ${md.relacionamentos.map((r) => esc(`${r.de} → ${r.para} (${r.cardinalidade})`)).join('; ')}</li></ul>
      <div class="form-row" style="margin-top:10px"><label>Setor (define a biblioteca de KPIs)</label><select id="ms" class="select" ${ed ? '' : 'disabled'}>${Object.entries(S.estado.setores).map(([k, n]) => `<option value="${k}" ${k === m.setor.setor ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></div></div>
    <div class="card s12"><div class="card-title">Papéis das colunas <span class="card-sub">ajuste e clique em salvar para recalcular modelo e medidas</span>${ed ? '<button class="btn btn-xs btn-primary" id="mp-ok">Salvar papéis</button>' : ''}</div>
      <div class="table-wrap" style="max-height:340px"><table class="t"><thead><tr><th>Coluna</th><th>Tipo</th><th>Papel</th><th>Motivo</th><th class="num">Distintos</th></tr></thead><tbody>
      ${Object.entries(m.papeis).map(([c, p]) => `<tr><td>${esc(c)}</td><td>${esc(p.tipo)}</td><td><select class="select mp" data-c="${esc(c)}" data-o="${esc(p.papel)}" style="padding:3px 6px;width:auto" ${ed ? '' : 'disabled'}>${Object.entries(S.estado.papeis).map(([k, n]) => `<option value="${k}" ${k === p.papel ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></td><td class="small muted">${esc(p.motivo)}</td><td class="num">${fint(p.distintos)}</td></tr>`).join('')}</tbody></table></div></div>
    <div class="card s12"><div class="card-title">Biblioteca de medidas (${m.medidas.length}) <span class="card-sub">cada medida com definição de negócio e código DAX, SQL e Python equivalentes — o SQL e o Python foram executados e conferidos</span></div>
      ${m.medidas.map((x) => `<details class="pill" style="margin-bottom:6px"><summary style="cursor:pointer"><strong>${esc(x.nome)}</strong> ${x.primaria ? '<span class="tag">principal</span>' : ''} <span class="tag tag-muted">${esc(x.grupo)}</span> <span class="tag tag-muted">${esc(x.unidade)}</span> <span class="small muted">${esc(x.definicao)}</span></summary>
        <div style="margin-top:8px"><div class="small muted">DAX</div><pre class="code">${esc(x.nome)} = ${esc(x.dax)}</pre><div class="small muted">SQL (DuckDB)</div><pre class="code">${esc(x.sql)}</pre><div class="small muted">Python (pandas)</div><pre class="code">${esc(x.python)}</pre></div></details>`).join('')}</div>
    ${Object.keys(m.intel_tempo || {}).length ? `<div class="card s12"><div class="card-title">Inteligência de tempo (DAX) <span class="card-sub">sobre [${esc((med(m.intel_tempo_medida) || {}).nome || '')}] e a tabela Calendario</span></div><pre class="code">${esc(Object.entries(m.intel_tempo).map(([k, d]) => `${k} = ${d}`).join('\n\n'))}</pre></div>` : ''}
  </div>`;
  const nos = [{ name: 'Fato', symbolSize: 80, itemStyle: { color: cores()[0] } }];
  const lig = [];
  if (md.calendario) { nos.push({ name: 'Calendario', symbolSize: 54, itemStyle: { color: cores()[1] } }); lig.push({ source: 'Calendario', target: 'Fato' }); }
  md.dimensoes.forEach((d, i) => { nos.push({ name: d.nome, symbolSize: 44, itemStyle: { color: cores()[(i + 2) % 10] } }); lig.push({ source: d.nome, target: 'Fato' }); });
  grafico($('#mg', v), { tooltip: { trigger: 'item' }, series: [{ type: 'graph', layout: 'force', roam: true, force: { repulsion: 420, edgeLength: 130 }, label: { show: true, color: css('--text'), fontSize: 11 }, edgeSymbol: ['none', 'arrow'], lineStyle: { color: css('--border3'), width: 2 }, data: nos, links: lig.map((l) => ({ ...l, label: { show: true, formatter: 'N:1', color: css('--text3'), fontSize: 9 } })) }] });
  if ($('#mp-ok', v)) $('#mp-ok', v).onclick = async () => {
    const novos = {}; $$('.mp', v).forEach((s) => { if (s.value !== s.dataset.o) novos[s.dataset.c] = s.value; });
    if (!Object.keys(novos).length) { toast('Nenhum papel alterado.'); return; }
    try { await api(`/api/projetos/${S.pid}/papeis`, { body: novos }); toast('Papéis atualizados; medidas recalculadas.', 'ok'); await abrirProjeto(S.pid, 'modelo'); } catch (e) { toast(e.message, 'err'); }
  };
  $('#ms', v).onchange = async (e) => { try { await api(`/api/projetos/${S.pid}/setor`, { body: { setor: e.target.value } }); toast('Setor atualizado; biblioteca de KPIs refeita.', 'ok'); await abrirProjeto(S.pid, 'modelo'); } catch (err) { toast(err.message, 'err'); } };
};

/* ── Chat e SQL ── */
VIEWS.chat = (v) => {
  const ex = ['Qual o total por mês?', `Top 5 ${(S.painel.dimensoes[0] || 'categoria').toLowerCase()} por ${(med(S.painel.primaria_aditiva).nome).toLowerCase()}`, `Por que ${(med(S.painel.primaria).nome).toLowerCase()} caiu?`, 'Quantos registros?'];
  v.innerHTML = `<div class="grid">
    <div class="card s7"><div class="card-title">💬 Chat analítico <span class="card-sub">tradução por regras para consultas no motor; mostra o que entendeu e o SQL</span></div>
      <div class="chat-log" id="clog">${S.chat.map(msgHtml).join('') || '<div class="muted small">Exemplos: ' + ex.map((e) => `<a href="#" class="ex">${esc(e)}</a>`).join(' · ') + '</div>'}</div>
      <form id="cform" class="inline" style="margin-top:10px"><input id="cin" class="input" style="flex:1" placeholder="Pergunte em português…" autocomplete="off"><button class="btn btn-primary">Perguntar</button></form></div>
    <div class="card s5"><div class="card-title">🧮 Console SQL <span class="card-sub">somente SELECT sobre a tabela <code>fato</code> · máx. 1.000 linhas</span></div>
      <textarea id="sqlin" class="input" rows="7" style="font-family:ui-monospace,monospace;font-size:.78rem">SELECT * FROM fato LIMIT 20</textarea>
      <button class="btn btn-xs" id="sqlok" style="margin-top:6px" ${S.user.perfil === 'leitor' ? 'disabled title="Apenas editores"' : ''}>▶ Executar</button><div id="sqlout" style="margin-top:8px"></div></div></div>`;
  const desenharUltimo = () => { const ult = S.chat[S.chat.length - 1]; if (ult && ult.r) desenharResposta(ult.r, $$('.msg.bot', v).pop()); $('#clog', v).scrollTop = 1e9; };
  $$('.ex', v).forEach((a) => a.onclick = (e) => { e.preventDefault(); $('#cin', v).value = a.textContent; $('#cform', v).requestSubmit(); });
  $('#cform', v).onsubmit = async (e) => {
    e.preventDefault(); const q = $('#cin', v).value.trim(); if (!q) return; $('#cin', v).value = '';
    S.chat.push({ q });
    try { const r = await api(`/api/projetos/${S.pid}/chat`, { body: { pergunta: q, filtros: S.filtros } }); S.chat[S.chat.length - 1].r = r; if (r.tipo === 'ir_para') setTimeout(() => irPara(r.pagina), 900); }
    catch (err) { S.chat[S.chat.length - 1].r = { ok: false, texto: err.message, entendido: {} }; }
    $('#clog', v).innerHTML = S.chat.map(msgHtml).join(''); desenharUltimo();
  };
  desenharUltimo();
  $('#sqlok', v).onclick = async () => {
    const o = $('#sqlout', v);
    try { const r = await api(`/api/projetos/${S.pid}/sql`, { body: { sql: $('#sqlin', v).value } });
      o.innerHTML = r.ok ? `<div class="small muted">${fint(r.linhas.length)} linha(s)</div><div class="table-wrap" style="max-height:320px"><table class="t"><thead><tr>${r.colunas.map((c) => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${r.linhas.map((l) => `<tr>${l.map((x) => `<td>${fcel(x)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>` : `<div class="aviso err">${esc(r.erro)}</div>`;
    } catch (e) { o.innerHTML = `<div class="aviso err">${esc(e.message)}</div>`; }
  };
};
function msgHtml(c) {
  const r = c.r;
  return `<div class="msg user">${esc(c.q)}</div>` + (r ? `<div class="msg bot"><div>${r.ok ? '' : '⚠️ '}${esc(r.texto)}</div>
    ${r.entendido && (r.entendido.medida || r.entendido.dimensao || (r.entendido.filtros || []).length) ? `<div class="small muted" style="margin-top:4px">Entendi: medida = ${esc(r.entendido.medida || '—')}${r.entendido.dimensao ? ` · por ${esc(r.entendido.dimensao)}` : ''}${(r.entendido.filtros || []).length ? ` · filtros: ${esc(r.entendido.filtros.join('; '))}` : ''}</div>` : ''}
    <div class="cres"></div>${r.sql ? `<details><summary class="small" style="cursor:pointer">SQL executado</summary><pre class="code">${esc(r.sql)}</pre></details>` : ''}</div>` : '<div class="msg bot muted">…</div>');
}
function desenharResposta(r, el) {
  if (!el || !r.ok) return; const box = $('.cres', el); if (!box) return;
  if (r.tipo === 'ranking') { box.innerHTML = '<div class="chart baixo"></div>'; graficoBarras($('.chart', box), r.dados, r.medida); }
  else if (r.tipo === 'serie') { box.innerHTML = '<div class="chart baixo"></div>'; graficoSerie($('.chart', box), r.dados, r.medida); }
  else if (r.tipo === 'valor') box.innerHTML = `<div class="big" style="font-size:1.6rem">${fmt(r.dados.valor, r.medida.unidade)}</div>`;
  else if (r.tipo === 'diagnostico' && r.dados.dimensoes && r.dados.dimensoes[0]) { const d = r.dados.dimensoes[0];
    box.innerHTML = `<div class="table-wrap" style="margin-top:6px"><table class="t"><thead><tr><th>${esc(d.dimensao)}</th><th class="num">${esc(r.dados.rotulo_base)}</th><th class="num">${esc(r.dados.rotulo_atual)}</th><th class="num">Δ</th></tr></thead><tbody>${d.membros.slice(0, 6).map((m) => `<tr><td>${esc(m.membro)}</td><td class="num">${fmt(m.base, r.dados.unidade)}</td><td class="num">${fmt(m.atual, r.dados.unidade)}</td><td class="num ${m.delta >= 0 ? 'up' : 'down'}">${fmt(m.delta, r.dados.unidade)}</td></tr>`).join('')}</tbody></table></div>`; }
}

/* ── Integrações via token (IXC, API REST) ── */
VIEWS.integracoes = async (v) => {
  v.innerHTML = '<div class="card empty">Carregando…</div>';
  const meu = v.dataset.seq;
  const [cat, lista] = await Promise.all([S.conectores || api('/api/integracoes/conectores'), api('/api/integracoes')]);
  S.conectores = cat;
  if (v.dataset.seq !== meu) return;
  const adm = S.user.perfil === 'admin'; const ed = S.user.perfil !== 'leitor';
  const st = { ok: ['tag-ok', 'Reconciliada'], divergente: ['tag-err', 'Divergente'], erro: ['tag-err', 'Erro'] };
  v.innerHTML = `<div><div class="view-title">🔌 Integrações via token</div>
    <div class="view-desc">Puxe dados direto de outros sistemas (ex.: IXC Provedor) com filtros aplicados na origem. O token fica cifrado no servidor e nunca volta para a tela. Os dados entram pelo mesmo caminho das planilhas: leitura estrita, plano de tratamento com aprovação e reconciliação.</div></div>
    <div class="card"><div class="card-title">Integrações da organização <span class="card-sub">${lista.length}</span>${adm ? '<button class="btn btn-primary btn-xs" id="in-nova" style="margin-left:auto">+ Nova integração</button>' : ''}</div>
    <div style="display:flex;flex-direction:column;gap:8px">${lista.map((it) => `<div class="proj" style="cursor:default">
      <div><strong>${esc(it.nome)}</strong> <span class="tag tag-muted">${esc(cat[it.tipo] ? cat[it.tipo].nome : it.tipo)}</span>
        <div class="small muted">${esc(it.config.url_base)}${it.config.tabela ? ' · tabela ' + esc(it.config.tabela) : ''}${it.config.filtros.length ? ' · ' + it.config.filtros.map((f) => esc(`${f.campo} ${f.operador} ${f.valor}`)).join(', ') : ''}${it.config.periodo && it.config.periodo.campo ? ` · ${esc(it.config.periodo.campo)} ${esc(it.config.periodo.de || '…')} a ${esc(it.config.periodo.ate || '…')}` : ''}</div>
        <div class="small muted">${it.ultima_sync ? `Última sincronização ${new Date(it.ultima_sync * 1000).toLocaleString('pt-BR')} · ${esc((it.ultimo_resumo || {}).equacao || (it.ultimo_resumo || {}).erro || '')}` : 'Nunca sincronizada'}${it.intervalo_horas ? ` · automática a cada ${nf(0).format(it.intervalo_horas)} h` : ''}${it.reaplicar_plano ? ' · reaplica o plano aprovado' : ''}</div></div>
      <div class="inline">${it.ultimo_status ? `<span class="tag ${(st[it.ultimo_status] || ['tag-muted'])[0]}">${esc((st[it.ultimo_status] || [0, it.ultimo_status])[1])}</span>` : ''}
        ${it.projeto_id ? `<button class="btn btn-xs" data-in-abrir="${esc(it.projeto_id)}">Abrir projeto</button>` : ''}
        ${ed ? `<button class="btn btn-xs btn-primary" data-in-sync="${esc(it.id)}" ${it.em_execucao ? 'disabled' : ''}>⟳ Sincronizar</button>` : ''}
        ${adm ? `<button class="btn btn-xs" data-in-edit="${esc(it.id)}">Editar</button><button class="btn btn-xs btn-danger" data-in-del="${esc(it.id)}">Excluir</button>` : ''}</div></div>`).join('') || '<div class="empty">Nenhuma integração. ' + (adm ? 'Clique em “Nova integração”.' : 'Peça a um administrador para cadastrar.') + '</div>'}</div></div>
    <div class="card"><div class="card-title">Como funciona</div><ul class="lista-limpa small">
      <li><strong>IXC Provedor:</strong> no IXC, crie um usuário de API com permissão de leitura nas tabelas desejadas e gere o token. Informe o endereço (https://seu-ixc), o ID desse usuário e o token.</li>
      <li><strong>Filtros na origem:</strong> só os registros que atendem aos filtros e ao período são baixados (o IXC recebe qtype/query/oper e grid_param).</li>
      <li><strong>Reconciliação:</strong> total informado pela API × registros recebidos × ids repetidos entre páginas. Se não fechar, a sincronização fica marcada como divergente.</li>
      <li><strong>Sincronização automática:</strong> opcional (mínimo 1 h). Se “reaplicar plano” estiver ligado, as mesmas ações aprovadas antes são reaplicadas e registradas na auditoria; senão, cada nova carga aguarda aprovação.</li></ul></div>`;
  $$('[data-in-abrir]', v).forEach((b) => b.onclick = async () => { await carregarProjetos(); abrirProjeto(b.dataset.inAbrir); });
  $$('[data-in-sync]', v).forEach((b) => b.onclick = () => sincronizarIntegracao(b.dataset.inSync));
  $$('[data-in-edit]', v).forEach((b) => b.onclick = () => formIntegracao(lista.find((x) => x.id === b.dataset.inEdit)));
  $$('[data-in-del]', v).forEach((b) => b.onclick = async () => { if (!confirm('Excluir esta integração? O projeto já criado é mantido.')) return; await api(`/api/integracoes/${b.dataset.inDel}`, { method: 'DELETE' }); toast('Integração excluída.', 'ok'); render(); });
  if ($('#in-nova', v)) $('#in-nova', v).onclick = () => formIntegracao(null);
};

async function sincronizarIntegracao(iid) {
  modalProgresso('Conectando ao sistema de origem', 0);
  try {
    const r = await api(`/api/integracoes/${iid}/sincronizar`, { body: {} });
    const j = await acompanharJob(r.job);
    await carregarProjetos(); await abrirProjeto(j.projeto);
    toast(S.meta.status === 'pronto' ? 'Dados sincronizados e plano aprovado reaplicado.' : 'Dados extraídos. Revise e aprove o plano de tratamento.', 'ok');
  } catch (e) { fecharTravado(); toast(e.message, 'err'); if (S.view === 'integracoes') render(); }
}

function formIntegracao(it) {
  const cat = S.conectores; const tipo0 = it ? it.tipo : 'ixc'; const c = it ? it.config : { filtros: [], periodo: {} };
  const linhaFiltro = (f = {}) => `<div class="inline fl" style="margin-top:4px"><input class="input f-campo" placeholder="campo (ex.: status)" value="${esc(f.campo || '')}" style="flex:1">
    <select class="select f-op" style="width:auto">${Object.entries(cat.ixc.operadores).map(([k, d]) => `<option value="${esc(k)}" ${k === (f.operador || '=') ? 'selected' : ''}>${esc(d)}</option>`).join('')}</select>
    <input class="input f-val" placeholder="valor" value="${esc(f.valor || '')}" style="flex:1"><button class="btn btn-xs f-rm" type="button">✕</button></div>`;
  const b = abrirModal(`<div class="modal-head"><h3>${it ? 'Editar' : 'Nova'} integração</h3><button class="btn btn-xs" data-fechar>✕</button></div>
    <form id="fi">
    <div class="form-row"><label>Sistema</label><select id="fi-tipo" class="select">${Object.entries(cat).map(([k, x]) => `<option value="${k}" ${k === tipo0 ? 'selected' : ''}>${esc(x.nome)}</option>`).join('')}</select></div>
    <div id="fi-desc" class="small muted" style="margin:-4px 0 8px"></div>
    <div class="form-row"><label>Nome</label><input id="fi-nome" class="input" required value="${esc(it ? it.nome : '')}" placeholder="Ex.: IXC — contratos ativos"></div>
    <div class="form-row"><label id="fi-url-l">Endereço</label><input id="fi-url" class="input" required value="${esc(c.url_base || '')}" placeholder="https://ixc.seuprovedor.com.br"></div>
    <div class="so-ixc"><div class="form-row"><label>Tabela</label><select id="fi-tab" class="select">${cat.ixc.tabelas.map((t) => `<option value="${esc(t.tabela)}" data-data="${esc(t.data || '')}" ${t.tabela === c.tabela ? 'selected' : ''}>${esc(t.nome)} (${esc(t.tabela)})</option>`).join('')}<option value="__outra" ${c.tabela && !cat.ixc.tabelas.some((t) => t.tabela === c.tabela) ? 'selected' : ''}>Outra…</option></select></div>
      <div class="form-row" id="fi-tab-o-r"><label>Nome da tabela</label><input id="fi-tab-o" class="input" value="${esc(c.tabela && !cat.ixc.tabelas.some((t) => t.tabela === c.tabela) ? c.tabela : '')}"></div>
      <div class="form-row"><label>ID do usuário da API</label><input id="fi-uid" class="input" placeholder="${it ? '(mantido — preencha só para trocar)' : 'Ex.: 12'}"></div></div>
    <div class="so-rest"><div class="form-row"><label>Autenticação</label><select id="fi-auth" class="select">${[['bearer', 'Bearer token'], ['basic', 'Basic (usuário + token)'], ['cabecalho', 'Cabeçalho próprio']].map(([k, d]) => `<option value="${k}" ${k === c.autenticacao ? 'selected' : ''}>${d}</option>`).join('')}</select></div>
      <div class="form-row"><label>Cabeçalho / usuário</label><input id="fi-cab" class="input" value="${esc(c.cabecalho || '')}" placeholder="X-Api-Key (cabeçalho) ou usuário (Basic)"></div>
      <div class="form-row"><label>Caminho da lista</label><input id="fi-cam" class="input" value="${esc(c.caminho_registros || '')}" placeholder="ex.: data.items (vazio = raiz)"></div>
      <div class="form-row"><label>Campo do total</label><input id="fi-tot" class="input" value="${esc(c.campo_total || '')}" placeholder="ex.: meta.total (opcional, para reconciliar)"></div>
      <div class="form-row"><label>Paginação</label><select id="fi-pag" class="select">${[['nenhuma', 'Sem paginação'], ['pagina', 'Por página (page/limit)'], ['offset', 'Por deslocamento (offset/limit)']].map(([k, d]) => `<option value="${k}" ${k === c.paginacao ? 'selected' : ''}>${d}</option>`).join('')}</select></div>
      <div class="form-row"><label>Parâmetros de período</label><div class="inline"><input id="fi-pde" class="input" value="${esc(c.param_de || '')}" placeholder="param 'de' (ex.: data_inicio)"><input id="fi-pate" class="input" value="${esc(c.param_ate || '')}" placeholder="param 'até'"></div></div></div>
    <div class="form-row"><label>Token</label><input id="fi-tok" class="input" type="password" autocomplete="new-password" ${it ? 'placeholder="(mantido — preencha só para trocar)"' : 'required'}></div>
    <div class="card-title" style="margin-top:10px">Filtros aplicados na origem</div>
    <div id="fi-fl">${(c.filtros || []).map(linhaFiltro).join('')}</div><button class="btn btn-xs" type="button" id="fi-add" style="margin-top:6px">+ Filtro</button>
    <div class="form-row" style="margin-top:10px"><label>Período</label><div class="inline"><input id="fi-pc" class="input" placeholder="campo de data" value="${esc((c.periodo || {}).campo || '')}" style="flex:1"><input id="fi-de" type="date" class="input" value="${esc((c.periodo || {}).de || '')}"><input id="fi-ate" type="date" class="input" value="${esc((c.periodo || {}).ate || '')}"></div></div>
    <div class="form-row"><label>Limite de registros</label><input id="fi-lim" type="number" min="1" class="input" value="${esc(c.limite || '')}" placeholder="padrão do servidor"></div>
    <div class="form-row"><label>Sincronização automática</label><select id="fi-int" class="select">${[[0, 'Desligada (manual)'], [1, 'A cada 1 hora'], [6, 'A cada 6 horas'], [12, 'A cada 12 horas'], [24, 'Diária']].map(([k, d]) => `<option value="${k}" ${+k === +(it ? it.intervalo_horas : 0) ? 'selected' : ''}>${d}</option>`).join('')}</select></div>
    <label class="small inline"><input type="checkbox" id="fi-rea" ${it && it.reaplicar_plano ? 'checked' : ''}> Reaplicar automaticamente o plano de tratamento já aprovado nas próximas cargas (registrado na auditoria)</label>
    <div id="fi-res" style="margin-top:10px"></div>
    <div class="inline" style="margin-top:12px;justify-content:flex-end"><button class="btn" type="button" id="fi-test">Testar conexão</button><button class="btn btn-primary">Salvar</button></div></form>`, true);
  const tipoSel = $('#fi-tipo', b);
  const atualizar = () => {
    const t = tipoSel.value; $('#fi-desc', b).textContent = cat[t].descricao;
    $$('.so-ixc', b).forEach((e) => e.classList.toggle('hidden', t !== 'ixc')); $$('.so-rest', b).forEach((e) => e.classList.toggle('hidden', t !== 'rest'));
    $('#fi-url-l', b).textContent = t === 'ixc' ? 'Endereço do IXC' : 'URL da API';
    $('#fi-tab-o-r', b).classList.toggle('hidden', $('#fi-tab', b).value !== '__outra');
  };
  tipoSel.onchange = atualizar; $('#fi-tab', b).onchange = () => { atualizar(); const d = $('#fi-tab', b).selectedOptions[0].dataset.data; if (d && !$('#fi-pc', b).value) $('#fi-pc', b).value = d; };
  atualizar();
  const ligarRm = () => $$('.f-rm', b).forEach((x) => x.onclick = () => x.closest('.fl').remove());
  $('#fi-add', b).onclick = () => { $('#fi-fl', b).insertAdjacentHTML('beforeend', linhaFiltro()); ligarRm(); }; ligarRm();
  const coletar = () => {
    const t = tipoSel.value; const tab = $('#fi-tab', b).value === '__outra' ? $('#fi-tab-o', b).value.trim() : $('#fi-tab', b).value;
    const config = { url_base: $('#fi-url', b).value.trim(), filtros: $$('.fl', b).map((l) => ({ campo: $('.f-campo', l).value.trim(), operador: $('.f-op', l).value, valor: $('.f-val', l).value })).filter((f) => f.campo),
      periodo: { campo: $('#fi-pc', b).value.trim(), de: $('#fi-de', b).value, ate: $('#fi-ate', b).value }, limite: +$('#fi-lim', b).value || undefined };
    const segredo = { token: $('#fi-tok', b).value };
    if (t === 'ixc') { config.tabela = tab; segredo.usuario_id = $('#fi-uid', b).value.trim(); }
    else { Object.assign(config, { url: config.url_base, autenticacao: $('#fi-auth', b).value, caminho_registros: $('#fi-cam', b).value.trim(), campo_total: $('#fi-tot', b).value.trim(), paginacao: $('#fi-pag', b).value, param_de: $('#fi-pde', b).value.trim(), param_ate: $('#fi-pate', b).value.trim() });
      if ($('#fi-auth', b).value === 'basic') segredo.usuario = $('#fi-cab', b).value.trim(); else config.cabecalho = $('#fi-cab', b).value.trim(); }
    return { tipo: t, nome: $('#fi-nome', b).value.trim(), config, segredo, intervalo_horas: +$('#fi-int', b).value, reaplicar_plano: $('#fi-rea', b).checked };
  };
  $('#fi-test', b).onclick = async () => {
    const d = coletar(); const res = $('#fi-res', b); res.innerHTML = '<div class="aviso">Testando…</div>';
    try { const r = await api('/api/integracoes/testar', { body: { tipo: d.tipo, config: d.config, segredo: d.segredo, id: it ? it.id : null } });
      res.innerHTML = `<div class="aviso ok">✔ ${esc(r.mensagem)}</div><div class="small muted" style="margin-top:4px">Colunas: ${esc(r.colunas.slice(0, 40).join(', '))}${r.colunas.length > 40 ? '…' : ''}</div>`;
    } catch (e) { res.innerHTML = `<div class="aviso err">${esc(e.message)}</div>`; }
  };
  $('#fi', b).onsubmit = async (e) => {
    e.preventDefault();
    try { await api(it ? `/api/integracoes/${it.id}` : '/api/integracoes', { method: it ? 'PUT' : 'POST', body: coletar() }); fecharModal(); toast('Integração salva. O token foi guardado cifrado.', 'ok'); render(); }
    catch (err) { $('#fi-res', b).innerHTML = `<div class="aviso err">${esc(err.message)}</div>`; }
  };
}

/* ── Administração ── */
VIEWS.admin = async (v) => {
  const meu = v.dataset.seq;
  v.innerHTML = '<div class="view-title">🔐 Usuários, LGPD e auditoria</div><div class="card empty">Carregando usuários e auditoria…</div>';
  // cada parte carrega separada: se uma falhar, as outras aparecem e o erro é mostrado (nunca tela vazia)
  const [rUs, rAu] = await Promise.allSettled([api('/api/usuarios'), api('/api/auditoria')]);
  if (v.dataset.seq !== meu) return;   // o usuário já foi para outra tela
  const falha = (r, oque) => `<div class="aviso err">Não foi possível carregar ${oque}: ${esc((r.reason && r.reason.message) || 'erro desconhecido')}. <button class="btn btn-xs" data-recarregar>Tentar de novo</button></div>`;
  const us = rUs.status === 'fulfilled' && Array.isArray(rUs.value) ? rUs.value : null;
  const au = rAu.status === 'fulfilled' && Array.isArray(rAu.value) ? rAu.value : null;
  const quando = (t) => { const d = new Date(Number(t) * 1000); return isNaN(d) ? '—' : d.toLocaleString('pt-BR'); };
  const perfis = { admin: 'Administrador', editor: 'Editor', leitor: 'Leitor' };
  v.innerHTML = `<div class="view-title">🔐 Usuários, LGPD e auditoria</div><div class="grid">
    <div class="card s6"><div class="card-title">Usuários da organização ${us ? `<span class="card-sub">${us.length}</span>` : ''}</div>
      ${us ? `<div class="table-wrap"><table class="t"><thead><tr><th>Nome</th><th>E-mail</th><th>Perfil</th></tr></thead><tbody>${us.map((u) => `<tr><td>${esc(u.nome)}</td><td>${esc(u.email)}</td><td>${esc(perfis[u.perfil] || u.perfil)}</td></tr>`).join('') || '<tr><td colspan="3" class="empty">Nenhum usuário.</td></tr>'}</tbody></table></div>` : falha(rUs, 'os usuários')}
      <form id="nu" style="margin-top:10px"><div class="small muted" style="margin-bottom:6px">Adicionar usuário — <strong>Leitor</strong> só consulta; <strong>Editor</strong> envia planilhas e aprova planos; <strong>Administrador</strong> também gerencia usuários, integrações e LGPD.</div>
      <div class="inline"><input class="input" id="nun" placeholder="Nome" required style="flex:1"><input class="input" id="nue" type="email" placeholder="E-mail" required style="flex:1"></div>
      <div class="inline" style="margin-top:6px"><input class="input" id="nus" type="password" minlength="8" placeholder="Senha inicial (mín. 8)" required style="flex:1"><select class="select" id="nup" style="width:auto"><option value="leitor">Leitor</option><option value="editor">Editor</option><option value="admin">Administrador</option></select><button class="btn btn-primary">Adicionar</button></div></form></div>
    <div class="card s6"><div class="card-title">LGPD — exclusão sob demanda</div>
      <p class="small muted">Dados pessoais detectados (CPF, CNPJ, e-mail, telefone) são mascarados nas telas; só administradores podem revelá-los e cada revelação é registrada. A exclusão abaixo é definitiva.</p>
      ${S.pid ? '<button class="btn btn-danger" id="lx1" style="margin-top:8px">🗑️ Excluir o projeto atual e todos os seus arquivos</button>' : '<p class="small muted" style="margin-top:8px">Para excluir um projeto específico, abra-o em “Projetos” e volte aqui.</p>'}
      <div class="inline" style="margin-top:10px"><input class="input" id="lxc" placeholder="Digite EXCLUIR" style="width:160px"><button class="btn btn-danger" id="lx2">Excluir TODA a organização</button></div></div>
    <div class="card s12"><div class="card-title">Auditoria ${au ? `<span class="card-sub">últimos ${au.length} evento(s)</span>` : ''}</div>
      ${au ? `<div class="table-wrap" style="max-height:420px"><table class="t"><thead><tr><th>Quando</th><th>Usuário</th><th>Ação</th><th>Projeto</th><th>Detalhe</th></tr></thead><tbody>
      ${au.map((a) => `<tr><td>${quando(a.quando)}</td><td>${esc(a.usuario)}</td><td>${esc(a.acao)}</td><td class="tech">${esc(a.projeto_id || '')}</td><td class="wrap small">${esc(String(a.detalhe ?? '').slice(0, 300))}</td></tr>`).join('') || '<tr><td colspan="5" class="empty">Nenhum evento registrado ainda.</td></tr>'}</tbody></table></div>` : falha(rAu, 'a auditoria')}</div></div>`;
  $$('[data-recarregar]', v).forEach((b) => b.onclick = () => render());
  $('#nu', v).onsubmit = async (e) => { e.preventDefault(); try { await api('/api/usuarios', { body: { nome: $('#nun', v).value, email: $('#nue', v).value, senha: $('#nus', v).value, perfil: $('#nup', v).value } }); toast('Usuário criado.', 'ok'); render(); } catch (err) { toast(err.message, 'err'); } };
  if ($('#lx1', v)) $('#lx1', v).onclick = async () => { if (!confirm('Excluir definitivamente este projeto e seus arquivos?')) return; try { await api(`/api/projetos/${S.pid}`, { method: 'DELETE' }); S.pid = null; S.meta = null; await carregarProjetos(); irPara('projetos'); toast('Projeto excluído.', 'ok'); } catch (err) { toast(err.message, 'err'); } };
  $('#lx2', v).onclick = async () => { if ($('#lxc', v).value !== 'EXCLUIR') { toast('Digite EXCLUIR (em maiúsculas) para confirmar.', 'err'); return; } if (!confirm('Isto apaga TODOS os projetos, usuários e a auditoria da organização. Continuar?')) return; try { await api('/api/organizacao?confirmacao=' + encodeURIComponent($('#lxc', v).value), { method: 'DELETE' }); location.reload(); } catch (err) { toast(err.message, 'err'); } };
};

/* ───────────── exportação ───────────── */
$$('[data-exp]').forEach((b) => b.onclick = async () => {
  const f = b.dataset.exp; b.disabled = true; const txt = b.textContent; b.textContent = '…';
  try {
    const r = await fetch(`/api/projetos/${S.pid}/exportar/${f}`, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ filtros: S.filtros }) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Falha na exportação.');
    const blob = await r.blob(); const cd = r.headers.get('content-disposition') || ''; const nome = (cd.match(/filename="?([^"]+)"?/) || [])[1] || `export.${f}`;
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = nome; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    toast(`Exportado: ${nome}`, 'ok');
  } catch (e) { toast(e.message, 'err'); } finally { b.disabled = false; b.textContent = txt; }
});
$('#btn-pdf').onclick = () => window.print();

iniciarApp().catch((e) => { console.error(e); mostrarAuth(); });
})();
