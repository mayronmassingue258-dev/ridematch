// Teste de interface (Playwright) da fase de validação: faturação DESLIGADA. Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const showMore = pg => pg.evaluate(() => document.querySelector('#sidebarNav .nav-more')?.classList.remove('collapsed'));
const errs = [];
const d = n => { const x = new Date(); x.setDate(x.getDate() + n); return x.toISOString().slice(0, 10); };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };

(async () => {
  const b = await chromium.launch();
  const mk = async () => { const p = await (await b.newContext({ viewport: { width: 1360, height: 900 } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x => x.accept()); return p; };
  const login = async (p, email, pwd, role, path = '') => { await p.goto(B + path);
    if (!path) { await p.click('#landLoginBtn'); await p.click(`#roleTabs .role-tab[data-role="${role}"]`); } else await p.waitForSelector('#f_email');
    await p.fill('#f_email', email); await p.fill('#f_password', pwd); await p.click('#authSubmit'); await p.waitForSelector('#screen-app:not(.hidden)'); await p.waitForTimeout(500); };

  // cliente: reserva = pedido ao Dono, sem pagamento pela plataforma
  const c = await mk(); await login(c, 'cliente@ridematch.co.mz', 'cliente123', 'cliente');
  await c.evaluate(() => setView('browse')); await c.waitForSelector('#browseGrid .car-card');
  check((await txt(c, '#browseGrid')).includes('Particular verificado'), 'anúncio do Dono verificado mostra o selo');
  await c.click('#browseGrid .car-card >> text=Reservar'); await c.waitForSelector('#bk_confirm');
  check((await txt(c, '#bk_confirm')) === 'Enviar pedido ao Dono', 'botão da reserva diz "Enviar pedido ao Dono"');
  await c.fill('#bk_start', d(60)); await c.dispatchEvent('#bk_start', 'change'); await c.fill('#bk_end', d(62)); await c.dispatchEvent('#bk_end', 'change');
  const sem = await c.$('#bk_driver_tabs .role-tab[data-driver="0"]'); if (sem) await sem.click();
  await c.fill('#bk_license', 'CD123456').catch(() => {});
  await c.check('#bk_contract'); await c.click('#bk_confirm'); await c.waitForSelector('#info_close');
  check((await txt(c, '.modal')).includes('combinado diretamente com o Dono'), 'mensagem: pagamento combinado diretamente com o Dono');
  await c.click('#info_close'); await c.waitForTimeout(700);
  const row = await txt(c, '#content tbody tr:first-child');
  check(row.includes('Aguarda confirmação do Dono') && !(await c.$('#content tbody tr:first-child button:has-text("Pagar")')),
    'minhas reservas: aguarda confirmação, sem botão Pagar');

  // Dono: confirma no painel; sem carteira nem pagamentos no menu
  const o = await mk(); await login(o, 'operador@ridematch.co.mz', 'operador123', 'operador');
  const nav = await o.$$eval('#sidebarNav .navitem', e => e.map(x => x.dataset.view));
  check(!nav.includes('wallet') && !nav.includes('payments'), 'menu do Dono sem "A minha carteira" e "Pagamentos"');
  await o.waitForSelector('.dash-grid');
  check((await txt(o, '.kpis')).includes('Receita registada'), 'painel: "Receita registada" (não "Recebido")');
  await o.click('.dash-grid >> text=Confirmar'); await o.waitForSelector('#dc_ok');
  check((await txt(o, '#dc_ok')) === 'Confirmar reserva', 'janela de decisão diz "Confirmar reserva"');
  await o.click('#dc_ok'); await o.waitForTimeout(900);
  await c.evaluate(() => setView('mybookings')); await c.waitForSelector('#content tbody tr');
  check((await txt(c, '#content tbody tr:first-child')).includes('Confirmada'), 'cliente vê a reserva confirmada');
  await o.evaluate(() => setView('profitability')); await o.waitForSelector('#addExpenseBtn');
  check((await txt(o, '#content table thead')).includes('Comissão estimada'), 'rentabilidade: "Comissão estimada (não cobrada)"');
  await o.screenshot({ path: `${OUT}/billing-off-profitability.png` });

  // Admin: ecrã de faturação e ativação bloqueada
  const a = await mk(); await login(a, 'admin@ridematch.co.mz', 'admin123', 'admin', '/admin');
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="billing"]'); await a.waitForSelector('#content .card');
  const adm = await txt(a, '#content');
  check(adm.includes('Não ativada') && adm.includes('bloqueada no servidor'), 'admin: faturação "Não ativada" e ativação bloqueada');
  await a.screenshot({ path: `${OUT}/billing-admin.png` });
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="operators"]'); await a.waitForSelector('#content tbody tr');
  check((await txt(a, '#content thead')).includes('Selo'), 'admin: coluna "Selo" na lista de Donos');

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
