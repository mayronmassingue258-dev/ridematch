// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const BASE = (process.env.E2E_BASE || 'http://localhost:5055');
const errors = [];
(async () => {
  require('fs').mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch();
  const mk = async (mobile) => {
    const ctx = await browser.newContext(mobile ? { viewport: { width: 390, height: 844 }, isMobile: true } : { viewport: { width: 1360, height: 900 } });
    const page = await ctx.newPage();
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    page.on('console', m => { if (m.type() === 'error' && !/tile\.openstreetmap|ERR_|Failed to load resource/.test(m.text())) errors.push('console: ' + m.text()); });
    page.on('dialog', d => d.accept());
    return page;
  };
  const login = async (page, url, email, pwd, role) => {
    await page.goto(url);
    if (await page.isVisible('#landLoginBtn')) await page.click('#landLoginBtn');
    if (role) await page.click(`#roleTabs .role-tab[data-role="${role}"]`).catch(() => {});
    await page.fill('#f_email', email); await page.fill('#f_password', pwd);
    await page.click('#authSubmit');
    await page.waitForSelector('#screen-app:not(.hidden)', { timeout: 8000 }).catch(async e=>{ console.log('LOGIN ERRO:', await page.textContent('#authError'), await page.$eval('#signupOnly', x=>x.className)); throw e; });
  };
  const visitAll = async (page, prefix) => {
    const views = await page.$$eval('[data-view]', els => [...new Set(els.map(e => e.dataset.view))]);
    for (const v of views) {
      await page.evaluate(v => setView(v), v);
      await page.waitForTimeout(700);
      const txt = await page.textContent('#content');
      if (/Erro|Dados inválidos|undefined|NaN/.test(txt)) errors.push(`${prefix}/${v}: texto suspeito -> ${txt.match(/.{0,60}(Erro|Dados inválidos|undefined|NaN).{0,60}/)[0]}`);
      await page.screenshot({ path: `${OUT}/${prefix}-${v}.png`, fullPage: false });
    }
    return views;
  };

  // landing
  let page = await mk(false);
  await page.goto(BASE); await page.waitForTimeout(1500);
  await page.screenshot({ path: `${OUT}/landing.png` });
  const heroHidden = await page.$eval('#heroStats', e => e.classList.contains('hidden'));
  console.log('hero stats visible:', !heroHidden, await page.textContent('#heroStats'));

  // registo exigente: campo errado fica destacado
  await page.click('#landSignupBtn').catch(()=>{});
  await page.goto(BASE); await page.click('#landSignupBtn');
  await page.fill('#f_name', 'Ana'); await page.fill('#f_email', 'ana@gmail.com'); await page.fill('#f_password', 'abc12345');
  await page.fill('#f_phone_num', '84 123 4567');
  await page.click('#authSubmit'); await page.waitForTimeout(300);
  console.log('nome curto destacado:', await page.$eval('#f_name', e=>e.classList.contains('invalid')), '|', await page.textContent('#authError'));
  await page.fill('#f_name', 'Ana Machava'); await page.fill('#f_phone_num', '91 123 4567');
  await page.click('#authSubmit'); await page.waitForTimeout(300);
  console.log('telefone destacado:', await page.$eval('#f_phone_num', e=>e.classList.contains('invalid')), '|', await page.textContent('#authError'));
  await page.click('#roleTabs .role-tab[data-role="operador"]');
  await page.fill('#f_phone_num', '84 123 4567'); await page.fill('#f_city', 'Matola');
  await page.type('#f_bi', '1101 0012 3456 b'); 
  console.log('BI normalizado:', await page.inputValue('#f_bi'));
  await page.screenshot({ path: `${OUT}/registo-dono.png`, fullPage: true });
  console.log('botão Google visível:', await page.isVisible('#googleWrap'));
  await page.goto(BASE);

  // cliente: reservar e pagar
  await login(page, BASE, 'cliente@ridematch.co.mz', 'cliente123', 'cliente');
  await page.waitForSelector('#browseGrid .car-card', { timeout: 8000 });
  const cards = await page.$$('#browseGrid .car-card');
  console.log('cards:', cards.length);
  await cards[cards.length - 1].click();
  await page.waitForSelector('#vd_book'); await page.screenshot({ path: `${OUT}/cliente-detalhe.png` });
  await page.click('#vd_book');
  const d = n => { const x = new Date(); x.setDate(x.getDate() + n); return x.toISOString().slice(0, 10); };
  const off = 100 + Math.floor(Math.random()*200); await page.fill('#bk_start', d(off)); await page.dispatchEvent('#bk_start', 'change');
  await page.fill('#bk_end', d(off+3)); await page.dispatchEvent('#bk_end', 'change');
  const tabs = await page.$('#bk_driver_tabs .role-tab[data-driver="0"]'); if (tabs) await tabs.click();
  await page.fill('#bk_license', 'MZ-CD-19283').catch(() => {});
  console.log('estimate:', await page.textContent('#bk_estimate'));
  await page.screenshot({ path: `${OUT}/cliente-reserva.png` });
  await page.check('#bk_contract'); await page.click('#bk_confirm');
  await page.waitForSelector('#pay_submit'); await page.screenshot({ path: `${OUT}/cliente-pagamento.png` });
  await page.click('#pay_submit');
  await page.waitForSelector('#pay_close', { timeout: 8000 });
  await page.click('#pay_close'); await page.waitForTimeout(800);
  await visitAll(page, 'cliente');
  await page.evaluate(() => setView('mybookings')); await page.waitForTimeout(600);
  console.log('mybookings:', (await page.textContent('#content')).slice(0, 200).replace(/\s+/g, ' '));
  await page.evaluate(() => logout());

  // dono
  await login(page, BASE, 'operador@ridematch.co.mz', 'operador123', 'operador');
  await visitAll(page, 'dono');
  await page.evaluate(() => setView('fines')); await page.waitForTimeout(600);
  await page.click('#addFineBtn'); await page.waitForTimeout(300);
  await page.screenshot({ path: `${OUT}/dono-multa.png` });
  await page.evaluate(() => logout());

  // admin
  page = await mk(false);
  await login(page, BASE + '/admin', 'admin@ridematch.co.mz', 'admin123');
  await visitAll(page, 'admin');

  // mobile cliente
  page = await mk(true);
  await page.goto(BASE); await page.waitForTimeout(1200);
  await page.screenshot({ path: `${OUT}/mobile-landing.png`, fullPage: false });
  await login(page, BASE, 'cliente@ridematch.co.mz', 'cliente123', 'cliente');
  await page.waitForTimeout(1200);
  await page.screenshot({ path: `${OUT}/mobile-browse.png` });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  console.log('mobile horizontal overflow:', overflow);

  await browser.close();
  console.log('\nERROS:', errors.length); errors.forEach(e => console.log(' -', e));
})().catch(e => { console.error('FALHOU', e); process.exit(1); });
