// Teste de interface (Playwright): fase E — ecrã Clientes, ficha com notas, frequente, lista negra (o cliente deixa de
// conseguir pedir, com mensagem neutra), empresa cliente com desconto e reserva ao balcão já em nome da empresa.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const iso = n => { const x = new Date(Date.now() + 2 * 3600e3); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();

(async () => {
  const cli = sql("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'");
  const cname = sql(`SELECT name FROM users WHERE id=${cli}`);
  const v = sql("SELECT id FROM vehicles WHERE plate='AAB-505-MP'");
  const price = Number(sql(`SELECT price_per_day FROM vehicles WHERE id=${v}`));
  sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, owner_decision) VALUES (${cli}, ${v}, '${iso(-20)}', '${iso(-17)}', 18000, 'concluida', 0, 'online', 'aceite')`);
  const b = await chromium.launch();
  const mk = async (w, h) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept()); return p; };
  const loginOwner = async p => {
    await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
    await p.fill('#f_email', 'operador@ridematch.co.mz'); await p.fill('#f_password', 'operador123'); await p.click('#authSubmit');
    await p.waitForSelector('.tb-grid');
  };
  const o = await mk(1360, 900);
  await loginOwner(o);

  // 1) Clientes à vista no menu; ficha; nota; frequente
  check(await o.isVisible('#sidebarNav > .navitem[data-view="clients"]'), 'menu: "Clientes" à vista (sem abrir "Mais")');
  await o.click('#sidebarNav .navitem[data-view="clients"]'); await o.waitForSelector('#clTabs');
  const row = `#content tr:has-text("${cname}")`;
  const spent = Number(sql(`SELECT COALESCE(SUM(b.total_price),0) FROM bookings b JOIN vehicles v ON v.id=b.vehicle_id JOIN users u ON u.email='operador@ridematch.co.mz' AND v.owner_id=u.id WHERE b.user_id=${cli} AND b.status IN ('confirmada','em_curso','concluida')`));
  const shown = (await txt(o, row));
  check(shown.replace(/\s/g, '').includes('MT' + String(Math.round(spent))) || shown.includes(new Intl.NumberFormat('pt-PT').format(spent)), `lista: cliente com o gasto na frota (MT ${spent}) — ${shown}`);
  await o.click(`${row} >> text=Ficha`); await o.waitForSelector('.modal.cf');
  await o.click('#cf_note_add'); await o.waitForSelector('#cf_note_err:not(.hidden)');
  check(true, 'nota vazia é recusada');
  await o.fill('#cf_note', 'Prefere levantar no aeroporto. Paga sempre a tempo.'); await o.click('#cf_note_add');
  await o.waitForSelector('.modal.cf >> text=Prefere levantar no aeroporto');
  await o.click('#cf_vip'); await o.waitForSelector('.modal.cf .badge.ok:has-text("Frequente")');
  check(true, 'ficha: nota guardada e cliente marcado como frequente');

  // 2) lista negra
  await o.click('#cf_black'); await o.waitForSelector('#bk_reason');
  await o.fill('#bk_reason', 'mau'); await o.click('#bk_ok');
  await o.waitForSelector('#bk_err:not(.hidden)');
  check((await txt(o, '#bk_err')).length > 5, 'lista negra: motivo curto é recusado');
  await o.fill('#bk_reason', 'Devolveu o carro com danos e não pagou'); await o.click('#bk_ok');
  await o.waitForSelector('.modal.cf .cf-black');
  check((await txt(o, '.modal.cf .cf-black')).includes('Devolveu o carro com danos'), 'ficha: motivo e quem decidiu à vista');
  await o.screenshot({ path: `${OUT}/clientes-ficha.png` });
  await o.click('.modal.cf [data-close]');
  await o.waitForSelector(`${row} .badge.danger:has-text("Lista negra")`);
  const c = await mk(390, 844);
  await c.goto(B); await c.click('#landLoginBtn'); await c.click('#roleTabs .role-tab[data-role="cliente"]');
  await c.fill('#f_email', 'cliente@ridematch.co.mz'); await c.fill('#f_password', 'cliente123'); await c.click('#authSubmit');
  await c.waitForSelector('#screen-app:not(.hidden)');
  const msg = await c.evaluate(async ([vid, s, e]) => { try { await api('/api/bookings', { method: 'POST', body: JSON.stringify({ vehicle_id: +vid, start_date: s, end_date: e, driver_license_number: 'CD123456' }) }); return 'aceite'; } catch (er) { return er.message; } }, [v, iso(60), iso(62)]);
  check(msg.includes('não está a aceitar') && !msg.includes('danos'), 'cliente na lista negra: pedido recusado com mensagem neutra');
  // a equipa vê o aviso na nova reserva
  await o.evaluate(() => setView('bookings')); await o.waitForSelector('.bk-filters');
  await o.evaluate(() => openNewBooking()); await o.waitForSelector('#nb_search');
  await o.fill('#nb_search', cname.split(' ')[0]); await o.waitForSelector('.nb-pick');
  check((await txt(o, '.nb-pick')).includes('Lista negra'), 'nova reserva: a pesquisa mostra "Lista negra"');
  await o.click('.modal [data-close]');

  // 3) tirar da lista negra; empresa cliente com desconto
  await o.evaluate(() => setView('clients')); await o.waitForSelector('#clTabs');
  await o.click(`${row} >> text=Ficha`); await o.waitForSelector('#cf_unblack');
  await o.click('#cf_unblack'); await o.waitForSelector('#cf_black');
  await o.click('.modal.cf [data-close]');
  await o.click('#clTabs [data-t="empresas"]'); await o.waitForSelector('#bcAdd');
  await o.click('#bcAdd'); await o.waitForSelector('#bc_name');
  await o.fill('#bc_name', 'Mozal Serviços, SA'); await o.fill('#bc_nuit', '400555111'); await o.fill('#bc_contact', 'Rita Nhaca');
  await o.selectOption('#bc_terms', '30'); await o.fill('#bc_disc', '10'); await o.click('#bc_ok');
  await o.waitForSelector('#content tr:has-text("Mozal Serviços, SA")');
  check((await txt(o, '#content tr:has-text("Mozal")')).includes('10% desconto · 30 dias'), 'empresa cliente: 10% de desconto, 30 dias');
  await o.click('#clTabs [data-t="todos"]'); await o.waitForSelector(row);
  await o.click(`${row} >> text=Ficha`); await o.waitForSelector('#cf_bc');
  await o.selectOption('#cf_bc', { label: 'Mozal Serviços, SA' }); await o.waitForSelector('.modal.cf .badge:has-text("Mozal")');
  await o.click('.modal.cf [data-close]');
  // reserva ao balcão: empresa e preço com desconto já preenchidos
  await o.evaluate(() => setView('bookings')); await o.waitForSelector('.bk-filters');
  await o.evaluate(() => openNewBooking()); await o.waitForSelector('#nb_search');
  await o.selectOption('#nb_vehicle', v);
  await o.fill('#nb_search', cname.split(' ')[0]); await o.waitForSelector('.nb-pick'); await o.click('.nb-pick');
  check(await o.$eval('#nb_bc', s => s.selectedOptions[0].textContent).then(t => t.includes('Mozal')) && Number(await o.inputValue('#nb_price')) === price * 0.9,
        'nova reserva: empresa escolhida sozinha e preço com 10% de desconto');
  await o.fill('#nb_start', iso(70)); await o.fill('#nb_end', iso(72)); await o.click('#nb_save');
  await o.waitForSelector('#content tr:has-text("Mozal Serviços, SA")');
  check(true, 'reservas: a reserva mostra a empresa cliente');
  await o.screenshot({ path: `${OUT}/clientes-reservas.png` });
  await o.evaluate(() => { window.__clientsTab = 'empresas'; setView('clients'); }); await o.waitForSelector('#content tr:has-text("Mozal")');
  await o.click('#content tr:has-text("Mozal") >> text=Abrir'); await o.waitForSelector('.modal.vf');
  check((await txt(o, '.modal.vf')).includes(cname) && (await txt(o, '.modal.vf')).includes('Condutores'), 'empresa: condutores e reservas no extrato');
  await o.screenshot({ path: `${OUT}/clientes-empresa.png` });

  // 4) telemóvel
  const m = await mk(390, 844);
  await loginOwner(m);
  await m.evaluate(() => { window.__clientsTab = 'todos'; setView('clients'); }); await m.waitForSelector('#clTabs');
  check(!(await m.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'telemóvel: lista de clientes sem deslocamento horizontal');
  await m.evaluate(id => openClientFile(+id), cli); await m.waitForSelector('.modal.cf');
  check(!(await m.evaluate(() => [...document.querySelectorAll('.modal.cf *')].some(e => e.getBoundingClientRect().right > window.innerWidth + 1))), 'telemóvel: ficha do cliente cabe no ecrã');
  await m.screenshot({ path: `${OUT}/clientes-telemovel.png`, fullPage: true });

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
