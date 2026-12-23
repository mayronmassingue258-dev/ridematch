// Teste de interface (Playwright): operação diária — painel "Hoje" (atrasos, levantamentos com hora, carros livres)
// e reservas (filtros, reserva manual pelo balcão, alterar datas, trocar carro, histórico), no computador e telemóvel.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const openRowMenu = async (pg, row) => { const d = await pg.$(`${row} details.row-menu`); if (d && !(await d.evaluate(x => x.open))) await pg.click(`${row} details.row-menu > summary`); };
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const iso = n => { const x = new Date(Date.now() + 2 * 3600e3); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();

(async () => {
  const cli = sql("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'");
  const v1 = sql("SELECT id FROM vehicles WHERE plate='AAB-505-MP'"), v2 = sql("SELECT id FROM vehicles WHERE plate='AAB-606-MP'");
  sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, return_time, source) VALUES (${cli}, ${v1}, '${iso(-4)}', '${iso(-1)}', 15000, 'em_curso', 0, '10:00', 'online')`);
  sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, pickup_time, source, owner_decision) VALUES (${cli}, ${v2}, '${iso(0)}', '${iso(2)}', 15000, 'confirmada', 0, '14:30', 'telefone', 'aceite')`);

  const b = await chromium.launch();
  const mk = async (w, h) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept('')); return p; };
  const p = await mk(1360, 900);
  await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
  await p.fill('#f_email', 'operador@ridematch.co.mz'); await p.fill('#f_password', 'operador123'); await p.click('#authSubmit');
  await p.waitForSelector('.tb-grid');
  const dash = await txt(p, '#content');
  check(dash.includes('Devoluções atrasadas') && (await txt(p, '.tb-alert')).includes('1 dia de atraso'), 'painel: devolução atrasada em destaque');
  check((await txt(p, '.tb-grid .tb-day')).includes('14:30') && dash.includes('Amélia'), 'painel: levantamento de hoje com hora e cliente');
  check(dash.includes('Disponíveis agora') && /SUV|Minibus|Sedan|Pick-up/.test(await txt(p, '.tb-grid')), 'painel: carros disponíveis por categoria');
  check((await txt(p, '.kpis')).includes('Ocupação desta semana'), 'painel: ocupação da semana e receita do mês');
  await p.screenshot({ path: `${OUT}/operacao-painel.png`, fullPage: true });

  // reserva manual pelo balcão
  await p.evaluate(() => setView('bookings')); await p.waitForSelector('.bk-filters');
  await p.click('text=+ Nova reserva'); await p.waitForSelector('#nb_save');
  await p.selectOption('#nb_source', 'whatsapp');
  await p.selectOption('#nb_vehicle', { label: await p.$eval('#nb_vehicle option:has-text("AAB-303-MP")', o => o.textContent) });
  await p.fill('#nb_start', iso(30)); await p.fill('#nb_end', iso(33));
  await p.fill('#nb_name', 'Cliente do Balcão'); await p.fill('#nb_phone', '84 555 0301');
  check((await txt(p, '#nb_total')).includes('3 dias'), 'nova reserva: mostra dias e total');
  await p.click('#nb_save'); await p.waitForFunction(() => !document.querySelector('#nb_save'));
  await p.waitForSelector('.bk-filters');
  await p.click('.chip-btn:has-text("Confirmadas")'); await p.waitForSelector('.chip-btn.active:has-text("Confirmadas")');
  const row = await txt(p, '#content tr:has-text("Cliente do Balcão")');
  check(row.includes('WhatsApp') && row.includes('Confirmada'), 'reservas: reserva manual confirmada, com a origem WhatsApp');
  // alterar datas (prolongar) e trocar o carro
  await openRowMenu(p, '#content tr:has-text("Cliente do Balcão")'); await p.click('#content tr:has-text("Cliente do Balcão") >> text=Alterar datas'); await p.waitForSelector('#cp_end');
  await p.fill('#cp_end', iso(35)); await p.click('#cp_save'); await p.waitForFunction(() => !document.querySelector('#cp_save'));
  await p.waitForSelector('#content tr:has-text("Cliente do Balcão")');
  check((await txt(p, '#content tr:has-text("Cliente do Balcão")')).includes('5 dias'), 'alterar datas: prolongado para 5 dias');
  await openRowMenu(p, '#content tr:has-text("Cliente do Balcão")'); await p.click('#content tr:has-text("Cliente do Balcão") >> text=Trocar carro'); await p.waitForSelector('#cv_save');
  await p.selectOption('#cv_vehicle', { label: await p.$eval('#cv_vehicle option:has-text("AAB-404-MP")', o => o.textContent) });
  await p.click('#cv_save'); await p.waitForFunction(() => !document.querySelector('#cv_save'));
  await p.waitForSelector('#content tr:has-text("Cliente do Balcão")');
  check((await txt(p, '#content tr:has-text("Cliente do Balcão")')).includes('AAB-404-MP'), 'trocar carro: reserva passou para AAB-404-MP');
  await openRowMenu(p, '#content tr:has-text("Cliente do Balcão")'); await p.click('#content tr:has-text("Cliente do Balcão") >> text=Histórico'); await p.waitForSelector('.modal');
  const hist = await txt(p, '.modal');
  check(hist.includes('Carro trocado') && hist.includes('Datas alteradas') && hist.includes('Reserva criada pela equipa'), 'histórico da reserva');
  await p.screenshot({ path: `${OUT}/operacao-reservas.png` });

  // telemóvel
  const m = await mk(390, 844);
  await m.goto(B); await m.click('#landLoginBtn'); await m.click('#roleTabs .role-tab[data-role="operador"]');
  await m.fill('#f_email', 'operador@ridematch.co.mz'); await m.fill('#f_password', 'operador123'); await m.click('#authSubmit');
  await m.waitForSelector('.tb-grid');
  check(!(await m.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'telemóvel: painel sem deslocamento horizontal');
  await m.screenshot({ path: `${OUT}/operacao-painel-telemovel.png`, fullPage: true });

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
