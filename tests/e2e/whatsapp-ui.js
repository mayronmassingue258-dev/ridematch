// Teste de interface (Playwright): botões de WhatsApp (abrem a conversa com a mensagem já escrita) — Dono → cliente
// numa reserva confirmada e no painel; cliente → Dono só depois de confirmada.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const iso = n => { const x = new Date(Date.now() + 2 * 3600e3); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();

(async () => {
  const cli = sql("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'");
  const v = sql("SELECT id FROM vehicles WHERE plate='AAB-505-MP'"), v2 = sql("SELECT id FROM vehicles WHERE plate='AAB-606-MP'");
  sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, pickup_time, source, owner_decision) VALUES (${cli}, ${v}, '${iso(0)}', '${iso(2)}', 12000, 'confirmada', 0, '10:30', 'online', 'aceite')`);
  sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, owner_decision) VALUES (${cli}, ${v2}, '${iso(20)}', '${iso(22)}', 12000, 'pendente', 0, 'online', 'aguarda')`);
  const b = await chromium.launch();
  const mk = async () => { const p = await (await b.newContext({ viewport: { width: 1360, height: 900 } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); return p; };
  const o = await mk();
  await o.goto(B); await o.click('#landLoginBtn'); await o.click('#roleTabs .role-tab[data-role="operador"]');
  await o.fill('#f_email', 'operador@ridematch.co.mz'); await o.fill('#f_password', 'operador123'); await o.click('#authSubmit');
  await o.waitForSelector('.tb-grid');
  const dashHref = await o.getAttribute('.tb-row .wa-btn', 'href');
  check(dashHref && dashHref.startsWith('https://wa.me/258840000003?text=') && decodeURIComponent(dashHref).includes('10:30'), 'painel: WhatsApp ao cliente com a hora do levantamento');
  await o.evaluate(() => setView('bookings')); await o.waitForSelector('.bk-filters');
  const hrefs = await o.$$eval('#content tbody tr', rows => rows.map(r => ({ t: r.textContent, h: r.querySelector('.wa-btn')?.getAttribute('href') || null })));
  const conf = hrefs.find(r => r.t.includes('Confirmada')), pend = hrefs.find(r => r.t.includes('Pendente'));
  check(conf && conf.h && decodeURIComponent(conf.h).includes('está confirmada') && decodeURIComponent(conf.h).includes('BI e a carta'), 'reservas: mensagem de confirmação pronta a enviar');
  check(pend && !pend.h && pend.t.includes('Contacto visível depois de confirmar'), 'pedido pendente: sem WhatsApp nem contacto do cliente');
  const c = await mk();
  await c.goto(B); await c.click('#landLoginBtn'); await c.click('#roleTabs .role-tab[data-role="cliente"]');
  await c.fill('#f_email', 'cliente@ridematch.co.mz'); await c.fill('#f_password', 'cliente123'); await c.click('#authSubmit');
  await c.waitForSelector('#screen-app:not(.hidden)');
  await c.evaluate(() => setView('mybookings')); await c.waitForSelector('#content tbody tr');
  const cl = await c.$$eval('#content tbody tr', rows => rows.map(r => ({ t: r.textContent, h: r.querySelector('.wa-btn')?.getAttribute('href') || null })));
  check(cl.some(r => r.t.includes('Confirmada') && r.h && r.h.startsWith('https://wa.me/258840000002')), 'cliente: "WhatsApp do Dono" numa reserva confirmada');
  check(cl.filter(r => r.t.includes('Aguarda confirmação')).every(r => !r.h), 'cliente: sem contacto do Dono enquanto não confirmar');
  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
