// Teste de interface (Playwright): saldo pré-pago — Admin liga e indica as contas, Dono sem saldo vê o aviso e
// regista um carregamento, Admin confirma, saldo entra; com a faturação desligada a página só explica.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const showMore = pg => pg.evaluate(() => document.querySelector('#sidebarNav .nav-more')?.classList.remove('collapsed'));
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();

(async () => {
  const b = await chromium.launch();
  const mk = async (w, h) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept('')); return p; };
  const a = await mk(1360, 900);
  await a.goto(B + '/admin'); await a.waitForSelector('#f_email');
  await a.fill('#f_email', 'admin@ridematch.co.mz'); await a.fill('#f_password', 'admin123'); await a.click('#authSubmit');
  await a.waitForSelector('#screen-app:not(.hidden)');
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="billing"]'); await a.waitForSelector('#creditAdmin .card');
  await a.click('text=Ligar saldo pré-pago'); await a.waitForSelector('#creditAdmin .badge.ok');
  await a.fill('#cp_mpn', '84 000 1111'); await a.fill('#cp_mpt', 'RideMatch Lda'); await a.click('#cp_save');
  await a.waitForTimeout(600);
  check((await txt(a, '#creditAdmin')).includes('Ativo'), 'admin: saldo pré-pago ligado (faturação ativa)');

  const o = await mk(390, 844);
  await o.goto(B); await o.click('#landLoginBtn'); await o.click('#roleTabs .role-tab[data-role="operador"]');
  await o.fill('#f_email', 'operador@ridematch.co.mz'); await o.fill('#f_password', 'operador123'); await o.click('#authSubmit');
  await o.waitForSelector('.tb-grid');
  check((await txt(o, '#content')).includes('Saldo RideMatch esgotado'), 'Dono: aviso de saldo esgotado no painel');
  await o.evaluate(() => setView('credit')); await o.waitForSelector('.credit-hero');
  const page = await txt(o, '#content');
  check(page.includes('84 000 1111') && page.includes('RideMatch Lda'), 'Dono: vê as contas da RideMatch para transferir');
  await o.fill('#tp_amount', '3000'); await o.fill('#tp_ref', 'MPX55TEST'); await o.click('#tp_send');
  await o.waitForSelector('text=À espera de confirmação');
  check((await txt(o, '.credit-amount')).includes('MT 0'), 'Dono: saldo só entra depois da confirmação');
  check(!(await o.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'Dono (telemóvel): sem deslocamento horizontal');
  await o.screenshot({ path: `${OUT}/saldo-dono.png`, fullPage: true });

  await showMore(a); await a.click('#sidebarNav .navitem[data-view="billing"]'); await a.waitForSelector('#creditAdmin .card');
  await a.click('#creditAdmin tr:has-text("MPX55TEST") >> text=Confirmar'); await a.waitForTimeout(900);
  await a.waitForSelector('#creditAdmin tr:has-text("MPX55TEST") .badge.ok');
  check(true, 'admin: carregamento confirmado');
  await a.screenshot({ path: `${OUT}/saldo-admin.png`, fullPage: true });

  await o.evaluate(() => setView('credit')); await o.waitForSelector('.credit-hero');
  check(/MT 3\s?000/.test(await txt(o, '.credit-amount')) && (await txt(o, '#content')).includes('Carregamento'), 'Dono: saldo de MT 3 000 e movimento no histórico');

  // com a faturação desligada, a página só explica como vai funcionar
  sql("UPDATE app_meta SET value='nao_ativada' WHERE key='billing_status'");
  await o.evaluate(() => setView('credit')); await o.waitForSelector('.how-list');
  check((await txt(o, '#content')).includes('Ainda não ativo'), 'faturação desligada: saldo não ativo, só a explicação');
  sql("UPDATE app_meta SET value='ativa' WHERE key='billing_status'");

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
