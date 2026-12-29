// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = (process.env.E2E_BASE || 'http://localhost:5055');
const openRowMenu = async (pg, row) => { const d = await pg.$(`${row} details.row-menu`); if (d && !(await d.evaluate(x => x.open))) await pg.click(`${row} details.row-menu > summary`); };
const errs = [];
const d = n => { const x = new Date(); x.setDate(x.getDate()+n); return x.toISOString().slice(0,10); };
(async()=>{
  const b = await chromium.launch();
  const mk = async ()=>{ const p = await (await b.newContext({viewport:{width:1360,height:900}, acceptDownloads:true})).newPage();
    p.on('pageerror', e=>{ if(!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x=>x.accept()); return p; };
  const login = async (p, email, pwd, role)=>{ await p.goto(B); await p.click('#landLoginBtn'); await p.click(`#roleTabs .role-tab[data-role="${role}"]`);
    await p.fill('#f_email', email); await p.fill('#f_password', pwd); await p.click('#authSubmit'); await p.waitForSelector('#screen-app:not(.hidden)'); };
  const o = await mk(); await login(o, 'operador@ridematch.co.mz', 'operador123', 'operador');
  await o.waitForSelector('.dash-grid');
  console.log('1) Painel do Dono abre primeiro:', await o.textContent('#pageTitle'), '|', (await o.textContent('.kpis')).replace(/\s+/g,' ').trim());
  // 2. bloquear datas
  await o.evaluate(()=>setView('vehicles')); await o.waitForSelector('#addVehicleBtn');
  await o.click('table tbody tr:nth-child(2) .row-menu > summary'); await o.click('table tbody tr:nth-child(2) >> text=Datas'); await o.waitForSelector('#bl_save');
  await o.fill('#bl_start', d(50)); await o.dispatchEvent('#bl_start','change'); await o.fill('#bl_end', d(52));
  await o.selectOption('#bl_reason','manutencao'); await o.click('#bl_save'); await o.waitForTimeout(800);
  console.log('2) bloqueio criado:', (await o.textContent('#bl_list')).replace(/\s+/g,' ').trim());
  await o.click('#bl_close');
  // 3. editar o 1.º veículo para "Aprovo cada pedido"
  await o.click('table tbody tr:nth-child(1) .row-menu > summary'); await o.click('table tbody tr:nth-child(1) >> text=Editar'); await o.waitForSelector('#v_res_mode');
  await o.click('#v_res_mode button[data-v="request"]'); await o.click('#v_save'); await o.waitForTimeout(1000);
  const vname = (await o.textContent('table tbody tr:nth-child(1) td:first-child b')).trim();
  console.log('3) modo "Aprovo cada pedido" gravado para', vname);
  // 4. cliente pede esse veículo
  const c = await mk(); await login(c, 'cliente@ridematch.co.mz', 'cliente123', 'cliente');
  await c.evaluate(()=>setView('browse')); await c.waitForSelector('#browseGrid .car-card');
  await c.click(`#browseGrid .car-card:has-text("${vname.split(' ').slice(-1)[0]}") >> text=Reservar`); await c.waitForSelector('#bk_confirm');
  await c.fill('#bk_start', d(30)); await c.dispatchEvent('#bk_start','change'); await c.fill('#bk_end', d(32)); await c.dispatchEvent('#bk_end','change');
  const sem = await c.$('#bk_driver_tabs .role-tab[data-driver="0"]'); if(sem) await sem.click();
  await c.fill('#bk_license','CD123456');
  await c.check('#bk_contract'); await c.click('#bk_confirm'); await c.waitForSelector('#info_close');
  console.log('4) cliente vê:', (await c.textContent('.modal h3')).trim());
  await c.click('#info_close'); await c.waitForTimeout(800);
  const row = await c.textContent('#content tbody tr:first-child');
  console.log('   minhas reservas:', /Aguarda resposta do Dono/.test(row), '| botão Pagar escondido:', !(await c.$('#content tbody tr:first-child button:has-text("Pagar")')));
  // 5. Dono aceita no Painel
  await o.evaluate(()=>setView('dashboard')); await o.waitForSelector('.dash-grid');
  await o.click('.dash-grid >> text=Aceitar'); await o.waitForSelector('#dc_ok'); await o.fill('#dc_note','Levantamento na Av. Julius Nyerere'); await o.click('#dc_ok'); await o.waitForTimeout(800);
  console.log('5) Dono aceitou; pedidos pendentes agora:', (await o.textContent('.kpis .kpi:nth-child(3) b')).trim());
  await o.screenshot({path:`${OUT}/owner-dashboard.png`});
  // 6. cliente paga
  await c.evaluate(()=>setView('mybookings')); await c.waitForSelector('#content tbody tr');
  await c.click('#content tbody tr:first-child button:has-text("Pagar")'); await c.waitForSelector('#pay_submit'); await c.click('#pay_submit'); await c.waitForSelector('#pay_close'); await c.click('#pay_close');
  await c.waitForTimeout(800);
  console.log('6) reserva paga:', (await c.textContent('#content tbody tr:first-child')).includes('Confirmada'));
  // 7. Dono regista inspeção de entrega
  await o.evaluate(()=>setView('bookings')); await o.waitForSelector('#content tbody tr');
  await openRowMenu(o, '#content tbody tr:first-child'); await o.click('#content tbody tr:first-child >> text=Inspeção'); await o.waitForSelector('#in_save');
  await o.fill('#in_km','85240'); await o.selectOption('#in_fuel','cheio'); await o.fill('#in_notes','Risco ligeiro na porta traseira');
  await o.click('#in_save'); await o.waitForTimeout(1000);
  console.log('   erro inspeção:', (await o.textContent('#in_error')).trim());
  console.log('   lista:', (await o.textContent('#insp_list')).replace(/\s+/g,' ').slice(0,200));
  console.log('7) inspeção registada:', /85\D?240/.test(await o.textContent('#insp_list')));
  await o.screenshot({path:`${OUT}/owner-inspection.png`}); await o.click('#in_close');
  // 8. Rentabilidade: despesa + CSV
  await o.evaluate(()=>setView('profitability')); await o.waitForSelector('#addExpenseBtn');
  await o.click('#addExpenseBtn'); await o.waitForSelector('#ex_save');
  await o.selectOption('#ex_cat','combustivel'); await o.fill('#ex_amount','2500'); await o.fill('#ex_notes','Depósito cheio'); await o.click('#ex_save'); await o.waitForTimeout(1000);
  console.log('8) despesa na tabela:', (await o.textContent('#content')).includes('Depósito cheio'));
  const [dl] = await Promise.all([o.waitForEvent('download'), o.click('text=Exportar CSV')]);
  console.log('   CSV descarregado:', dl.suggestedFilename());
  await o.screenshot({path:`${OUT}/owner-profit.png`, fullPage:true});
  // 9. calendário com bloqueio
  await o.evaluate(()=>{ window.__calMonth = null; setView('calendar'); }); await o.waitForTimeout(800);
  console.log('9) calendário com células bloqueadas/pedidos:', await o.$$eval('.cal-cell.blocked, .cal-cell.busy', e=>e.length) > 0);
  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
})().catch(e=>{ console.error('FALHOU', e.message); process.exit(1); });
