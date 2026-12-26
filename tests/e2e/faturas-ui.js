// Teste de interface (Playwright): faturas — o cliente pede a fatura, o Dono indica onde lhe pagam, emite a fatura
// (linhas preenchidas, editáveis), envia por WhatsApp, marca como paga; o cliente descarrega o PDF.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const fs = require('fs');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const iso = n => { const x = new Date(Date.now() + 2 * 3600e3); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();
const year = new Date(Date.now() + 2 * 3600e3).getUTCFullYear();

(async () => {
  const cli = sql("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'");
  const v = sql("SELECT id FROM vehicles WHERE plate='AAB-505-MP'");
  sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, driver_fee_amount, status, with_driver, source, owner_decision) VALUES (${cli}, ${v}, '${iso(3)}', '${iso(6)}', 18000, 4500, 'confirmada', 1, 'online', 'aceite')`);
  const b = await chromium.launch();
  const mk = async (w, h) => { const p = await (await b.newContext({ viewport: { width: w, height: h }, acceptDownloads: true })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept('')); return p; };
  const pdfOf = async (p, click) => { const [dl] = await Promise.all([p.waitForEvent('download'), click()]);
    const f = await dl.path(); return { name: dl.suggestedFilename(), head: fs.readFileSync(f).slice(0, 4).toString() }; };

  // 1) cliente pede a fatura em nome da empresa
  const c = await mk(390, 844);
  await c.goto(B); await c.click('#landLoginBtn'); await c.click('#roleTabs .role-tab[data-role="cliente"]');
  await c.fill('#f_email', 'cliente@ridematch.co.mz'); await c.fill('#f_password', 'cliente123'); await c.click('#authSubmit');
  await c.waitForSelector('#screen-app:not(.hidden)');
  await c.evaluate(() => setView('mybookings')); await c.waitForSelector('text=Pedir fatura');
  await c.click('text=Pedir fatura');
  await c.fill('#ir_name', 'Cliente Empresa, Lda'); await c.fill('#ir_nuit', '12'); await c.click('#ir_ok');
  check((await txt(c, '#ir_error')).includes('9 dígitos'), 'cliente: NUIT inválido é recusado antes de enviar');
  await c.fill('#ir_nuit', '400111222'); await c.click('#ir_ok');
  await c.waitForSelector('text=Fatura pedida ao Dono');
  check(true, 'cliente: pedido de fatura enviado');

  // 2) Dono: vê o pedido na reserva, indica os dados de pagamento e emite
  const o = await mk(1360, 900);
  await o.goto(B); await o.click('#landLoginBtn'); await o.click('#roleTabs .role-tab[data-role="operador"]');
  await o.fill('#f_email', 'operador@ridematch.co.mz'); await o.fill('#f_password', 'operador123'); await o.click('#authSubmit');
  await o.waitForSelector('.tb-grid');
  await o.evaluate(() => setView('bookings')); await o.waitForSelector('.bk-filters');
  const row = '#content tr:has-text("Cliente pediu fatura")';
  check(!!(await o.$(row)), 'Dono: reserva marcada "Cliente pediu fatura"');
  await o.click(`${row} >> text=Emitir fatura`); await o.waitForSelector('#if_lines');
  check((await txt(o, '.modal')).includes('Ainda não indicou onde o cliente lhe paga'), 'Dono: aviso de que faltam os dados de pagamento');
  await o.click('#if_prof'); await o.waitForSelector('#bp_mpn');
  await o.fill('#bp_mpn', 'abc'); await o.click('#bp_save');
  await o.waitForSelector('#bp_error:not(.hidden)');
  check((await txt(o, '#bp_error')).length > 5, 'dados de pagamento: número inválido é recusado');
  await o.fill('#bp_mpn', '84 123 4567'); await o.fill('#bp_mpt', 'Mário Operador'); await o.fill('#bp_due', '5'); await o.click('#bp_save');
  await o.waitForSelector('#if_lines');
  check(await o.inputValue('#if_name') === 'Cliente Empresa, Lda' && await o.inputValue('#if_nuit') === '400111222', 'fatura: nome e NUIT pedidos pelo cliente já preenchidos');
  const lines = await o.$$eval('#if_lines [data-k="description"]', xs => xs.map(x => x.value));
  check(lines.length === 2 && lines[0].startsWith('Aluguer') && lines[1] === 'Serviço de motorista', 'fatura: linhas do aluguer e do motorista preenchidas');
  check((await txt(o, '#if_tot')).includes('MT 22 500'), 'fatura: total MT 22 500');
  await o.click('#if_add');
  const last = await o.$$('#if_lines .inv-line:not(.head)');
  const inputs = await last[last.length - 1].$$('input');
  await inputs[0].fill('Cadeira de bebé'); await inputs[1].fill('3'); await inputs[2].fill('150');
  check((await txt(o, '#if_tot')).includes('MT 22 950'), 'fatura: linha nova soma ao total na hora');
  await o.screenshot({ path: `${OUT}/fatura-emitir.png` });
  await o.click('#if_ok'); await o.waitForSelector('#dn_pdf');
  const done = await txt(o, '.modal');
  check(done.includes(`FT ${year}/0001`) && done.includes('MT 22 950'), `fatura FT ${year}/0001 emitida`);
  const wa = decodeURIComponent(await o.getAttribute('.modal .wa-btn', 'href') || '');
  check(wa.startsWith('https://wa.me/258840000003') && wa.includes('M-Pesa 84 123 4567') && wa.includes(`FT ${year}/0001`), 'WhatsApp ao cliente com o total e onde pagar');
  const pdf = await pdfOf(o, () => o.click('#dn_pdf'));
  check(pdf.head === '%PDF' && pdf.name.includes(`${year}-0001`), 'Dono: PDF da fatura descarregado');
  await o.click('.modal [data-close]');

  // 3) Dono: ecrã Faturas — por receber e marcar como paga
  await o.evaluate(() => setView('invoices')); await o.waitForSelector('.kpis');
  check((await txt(o, '.kpis')).includes('MT 22 950'), 'Faturas: MT 22 950 por receber');
  await o.click(`#content tr:has-text("FT ${year}/0001") >> text=Recebi`);
  await o.selectOption('#mp_m', 'mpesa'); await o.fill('#mp_ref', 'MP8A7B'); await o.click('#mp_ok');
  await o.waitForSelector(`#content tr:has-text("FT ${year}/0001") .badge.ok`);
  check((await txt(o, '.kpis')).includes('MT 0'), 'Faturas: paga — nada por receber');
  await o.screenshot({ path: `${OUT}/faturas-dono.png`, fullPage: true });

  // 4) cliente descarrega a fatura
  await c.evaluate(() => setView('mybookings')); await c.waitForSelector('text=Fatura (paga)');
  const cpdf = await pdfOf(c, () => c.click('text=Fatura (paga)'));
  check(cpdf.head === '%PDF', 'cliente: descarrega a fatura paga');
  check(!(await c.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'cliente (telemóvel): sem deslocamento horizontal');
  await c.screenshot({ path: `${OUT}/fatura-cliente.png`, fullPage: true });

  // 5) telemóvel: formulário da fatura cabe no ecrã
  const m = await mk(390, 844);
  await m.goto(B); await m.click('#landLoginBtn'); await m.click('#roleTabs .role-tab[data-role="operador"]');
  await m.fill('#f_email', 'operador@ridematch.co.mz'); await m.fill('#f_password', 'operador123'); await m.click('#authSubmit');
  await m.waitForSelector('.tb-grid');
  const bid2 = sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, owner_decision) VALUES (${cli}, ${v}, '${iso(30)}', '${iso(32)}', 12000, 'confirmada', 0, 'balcao', 'aceite') RETURNING id`).split('\n')[0];
  await m.evaluate(id => openInvoiceForm(+id), bid2); await m.waitForSelector('#if_lines');
  check(!(await m.evaluate(() => [...document.querySelectorAll('.modal *')].some(e => e.getBoundingClientRect().right > window.innerWidth + 1))), 'Dono (telemóvel): formulário da fatura sem sair do ecrã');
  await m.screenshot({ path: `${OUT}/fatura-telemovel.png` });

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
