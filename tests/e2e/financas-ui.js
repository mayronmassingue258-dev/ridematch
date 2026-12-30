// Teste de interface (Playwright): fase G — taxa de falta nas Tarifas, "Não compareceu" com taxa, multa ligada ao
// contrato (data fora do aluguer recusada), contestação do cliente e resposta do Dono, pagamento registado e o ecrã
// Finanças (vendas por canal, por receber, faltas, CSV).
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const digits = s => s.replace(/[^\d]/g, '');
const iso = n => { const x = new Date(Date.now() + 2 * 3600e3); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();

(async () => {
  const cli = sql("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'");
  const v = sql("SELECT id FROM vehicles WHERE plate='AAB-505-MP'");
  const ins = (s, e, st, src, total) => sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, owner_decision, deposit_amount) VALUES (${cli}, ${v}, '${s}', '${e}', ${total}, '${st}', 0, '${src}', 'aceite', 3000) RETURNING id`).split('\n')[0];
  const done = ins(iso(-12), iso(-9), 'concluida', 'online', 18000);
  const today = ins(iso(0), iso(2), 'confirmada', 'telefone', 12000);
  const b = await chromium.launch();
  const mk = async (w, h) => { const ctx = await b.newContext({ viewport: { width: w, height: h }, acceptDownloads: true }); const p = await ctx.newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept()); return p; };
  const login = async (p, role, email, pw) => {
    await p.goto(B); await p.click('#landLoginBtn'); await p.click(`#roleTabs .role-tab[data-role="${role}"]`);
    await p.fill('#f_email', email); await p.fill('#f_password', pw); await p.click('#authSubmit');
    await p.waitForSelector('#screen-app:not(.hidden)');
  };
  const o = await mk(1360, 900);
  await login(o, 'operador', 'operador@ridematch.co.mz', 'operador123'); await o.waitForSelector('.tb-grid');

  // 1) taxa de falta nas Tarifas
  await o.evaluate(() => setView('tariffs')); await o.waitForSelector('#tp_noshow');
  await o.fill('#tp_noshow', '30'); await o.click('#tp_save');
  await o.waitForSelector('#tp_preview li:has-text("não comparecer")');
  check(true, 'tarifas: taxa de falta de 30% guardada e explicada ao cliente');

  // 2) Não compareceu com taxa
  await o.evaluate(id => markNoShow(+id), today); await o.waitForSelector('#ns_fee');
  check(digits(await txt(o, '.modal')).includes('3600'), 'falta: a janela mostra a taxa (30% de MT 12 000 = MT 3 600)');
  await o.fill('#ns_note', 'Liguei duas vezes, não atendeu'); await o.click('#ns_ok');
  await o.waitForSelector('.bk-filters');
  check(sql(`SELECT status||'|'||cancellation_fee||'|'||fee_status FROM bookings WHERE id=${today}`) === 'no_show|3600|pendente', 'falta: reserva fechada com taxa por receber');

  // 3) multa ligada ao contrato
  await o.evaluate(() => setView('fines')); await o.waitForSelector('#addFineBtn');
  check(await o.evaluate(() => navItemsFor('operador').some(([k]) => k === 'finance')), 'menu: "Finanças" existe para o Dono');
  await o.click('#addFineBtn'); await o.waitForSelector('#fn_kind');
  await o.selectOption('#fn_booking', done); await o.selectOption('#fn_kind', 'transito');
  check((await txt(o, '#fn_hint')).includes('período do aluguer'), 'multa: o formulário mostra o período do contrato');
  await o.evaluate(d => { document.querySelector('#fn_occ').min = ''; document.querySelector('#fn_occ').value = d; }, iso(-20));
  await o.fill('#fn_reason', 'Excesso de velocidade na EN1'); await o.fill('#fn_amount', '2500'); await o.fill('#fn_ref', 'PRM 4471');
  await o.click('#fn_save'); await o.waitForSelector('#fn_err:not(.hidden)');
  check((await txt(o, '#fn_err')).includes('fora do aluguer'), 'multa: data fora do aluguer é recusada');
  await o.fill('#fn_occ', iso(-10)); await o.click('#fn_save');
  await o.waitForSelector(`#content tr:has-text("RM-${String(done).padStart(6, '0')}")`);
  check((await txt(o, '#content tbody')).includes('PRM 4471'), 'multa registada com contrato e referência');

  // 4) cliente: vê a multa e a taxa de falta; contesta
  const c = await mk(1360, 900);
  await login(c, 'cliente', 'cliente@ridematch.co.mz', 'cliente123');
  await c.evaluate(() => setView('myfines')); await c.waitForSelector('#content table');
  const page = await txt(c, '#content');
  check(page.includes(`RM-${String(done).padStart(6, '0')}`) && page.includes('Taxa de falta') && !page.includes('Pagar multa'),
        'cliente: multa com contrato, taxa de falta à vista e sem botão de pagar (pagamento direto ao Dono)');
  await c.click('#content button:has-text("Contestar")'); await c.waitForSelector('#cf_reason');
  await c.fill('#cf_reason', 'não'); await c.click('#cfn_ok'); await c.waitForSelector('#cfn_err:not(.hidden)');
  await c.fill('#cf_reason', 'Nesse dia o carro ficou parado no hotel.'); await c.click('#cfn_ok');
  await c.waitForSelector('#content .badge:has-text("Contestada")');
  check(true, 'cliente: contestação exige motivo e fica "Contestada"');
  await c.screenshot({ path: `${OUT}/financas-cliente.png`, fullPage: true });

  // 5) Dono responde e regista o pagamento
  await o.evaluate(() => { window.__finesTab = 'contestada'; setView('fines'); }); await o.waitForSelector('#content .fn-note');
  await o.click('#content button:has-text("Manter e responder")'); await o.waitForSelector('#fd_note');
  await o.fill('#fd_note', 'Auto PRM 4471 com fotografia, às 14h20.'); await o.click('#fd_ok');
  await o.waitForSelector('#fnTabs');
  await o.evaluate(() => { window.__finesTab = 'abertas'; setView('fines'); }); await o.waitForSelector('#content button:has-text("Registar pagamento")');
  await o.click('#content button:has-text("Registar pagamento")'); await o.waitForSelector('#fp_method');
  await o.selectOption('#fp_method', 'caucao'); await o.click('#fp_ok');
  await o.waitForSelector('.modal-backdrop', { state: 'detached' }).catch(() => {});
  await o.evaluate(() => { window.__finesTab = 'paga'; setView('fines'); }); await o.waitForSelector('#content .badge:has-text("Paga")');
  check((await txt(o, '#content tbody')).includes('Descontada da caução'), 'multa paga, descontada da caução (MT 2 500 ≤ caução MT 3 000)');
  await o.screenshot({ path: `${OUT}/financas-multas.png` });

  // 6) Finanças
  await o.evaluate(() => { window.__finKey = '90'; setView('finance'); }); await o.waitForSelector('.fin-kpis');
  const ch = await txt(o, '.fin-table');
  check(ch.includes('Telefone') && ch.includes('RideMatch (online)'), 'finanças: vendas por canal (online e telefone)');
  const recBox = await txt(o, '#content .card:has(h3:has-text("Por receber"))');
  check(recBox.includes('Taxa de falta') && digits(recBox).includes('3600'), 'finanças: a taxa de falta aparece em "Por receber"');
  check((await txt(o, '#content .card:has(h3:has-text("Faltas no período"))')).includes('Por receber'), 'finanças: lista de faltas com o estado da taxa');
  await o.screenshot({ path: `${OUT}/financas-ecra.png`, fullPage: true });
  const [dl] = await Promise.all([o.waitForEvent('download'), o.click('#finCsv')]);
  check(/vendas-por-canal/.test(dl.suggestedFilename()), 'finanças: CSV de vendas por canal descarrega');
  await o.click('#content tr:has-text("Taxa de falta") >> text=Recebido'); await o.waitForSelector('#sc_method');
  await o.selectOption('#sc_method', 'mpesa'); await o.click('#sc_ok');
  await o.waitForSelector('.fin-kpis');
  await o.waitForFunction(() => !/Taxa de falta/.test([...document.querySelectorAll('#content .card')].find(c => /Por receber/.test(c.querySelector('h3')?.textContent || ''))?.textContent || ''));
  check(sql(`SELECT fee_status||'|'||fee_method FROM bookings WHERE id=${today}`) === 'paga|mpesa', 'finanças: taxa recebida (M-Pesa) sai de "Por receber"');

  // 7) telemóvel
  const m = await mk(390, 844);
  await login(m, 'operador', 'operador@ridematch.co.mz', 'operador123');
  await m.evaluate(() => { window.__finKey = '90'; setView('finance'); }); await m.waitForSelector('.fin-kpis');
  check(!(await m.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'telemóvel: Finanças sem deslocamento horizontal');
  await m.screenshot({ path: `${OUT}/financas-telemovel.png`, fullPage: true });
  await m.evaluate(() => setView('fines')); await m.waitForSelector('#fnTabs');
  check(!(await m.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'telemóvel: Multas sem deslocamento horizontal');

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
