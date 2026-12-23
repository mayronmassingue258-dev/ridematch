// Teste de interface (Playwright): RideMatch AI (Gemini simulado por tests/e2e/mockgemini.py) — resumo, preços,
// pergunta à IA, limite diário do plano e estado da IA no Admin.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const showMore = pg => pg.evaluate(() => document.querySelector('#sidebarNav .nav-more')?.classList.remove('collapsed'));
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();

(async () => {
  const b = await chromium.launch();
  const mk = async (w, h) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x => x.accept()); return p; };

  const o = await mk(1360, 900);
  await o.goto(B); await o.click('#landLoginBtn'); await o.click('#roleTabs .role-tab[data-role="operador"]');
  await o.fill('#f_email', 'operador@ridematch.co.mz'); await o.fill('#f_password', 'operador123'); await o.click('#authSubmit');
  await o.waitForSelector('#screen-app:not(.hidden)');
  check((await o.$$eval('#sidebarNav .navitem', e => e.map(x => x.dataset.view))).includes('assistant'), 'Dono: menu "RideMatch AI"');
  await o.evaluate(() => setView('assistant')); await o.waitForSelector('.ai-grid');
  const page = await txt(o, '#content');
  check(page.includes('Ligada · Google Gemini'), 'estado: Gemini ligado');
  check(page.includes('Últimos 7 dias') && page.includes('Próximos 7 dias'), 'resumo da semana com números do sistema');
  check(page.includes('Recomendações de preço') && (await o.$$('#content table tbody tr')).length > 0, 'tabela de recomendações de preço');
  await o.click('.chip-btn >> nth=0'); await o.waitForSelector('.ai-answer .ai-src');
  const ans = await txt(o, '#ai_answer');
  check(ans.includes('Resposta da RideMatch AI') && ans.includes('Resumo da IA de teste') && /AAB-\d{3}-MP/.test(ans),
    'pergunta: resposta da IA com os dados da frota');
  check((await txt(o, '#ai_quota')) === '1 de 5 perguntas hoje', 'contador do limite diário do plano');
  await o.screenshot({ path: `${OUT}/ai-dono.png`, fullPage: true });
  for (let i = 0; i < 4; i++) { await o.fill('#ai_q', `Pergunta ${i}?`); await o.click('#ai_send'); await o.waitForFunction(() => !document.querySelector('#ai_send').disabled); }
  await o.fill('#ai_q', 'Mais uma pergunta?'); await o.click('#ai_send'); await o.waitForFunction(() => !document.querySelector('#ai_send').disabled);
  const last = await txt(o, '#ai_answer');
  check(last.includes('Indicadores calculados pelo sistema') && last.includes('limite diário'), 'acima do limite: resposta com regras e aviso');

  // telemóvel
  const m = await mk(390, 844);
  await m.goto(B); await m.click('#landLoginBtn'); await m.click('#roleTabs .role-tab[data-role="operador"]');
  await m.fill('#f_email', 'operador@ridematch.co.mz'); await m.fill('#f_password', 'operador123'); await m.click('#authSubmit');
  await m.waitForSelector('#screen-app:not(.hidden)');
  await m.evaluate(() => setView('assistant')); await m.waitForSelector('.ai-grid');
  check(!(await m.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'telemóvel: sem deslocamento horizontal');
  await m.screenshot({ path: `${OUT}/ai-dono-mobile.png`, fullPage: true });

  // Admin: estado e consumo
  const a = await mk(1360, 900);
  await a.goto(B + '/admin'); await a.waitForSelector('#f_email');
  await a.fill('#f_email', 'admin@ridematch.co.mz'); await a.fill('#f_password', 'admin123'); await a.click('#authSubmit');
  await a.waitForSelector('#screen-app:not(.hidden)');
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="billing"]'); await a.waitForSelector('#aiAdmin .kpis');
  const adm = await txt(a, '#aiAdmin');
  check(adm.includes('Google Gemini') && adm.includes('Pedidos hoje'), 'admin: estado da IA e consumo');

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
