// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = (process.env.E2E_BASE || 'http://localhost:5055');
const errs = [];
const d = n => { const x = new Date(); x.setDate(x.getDate()+n); return x.toISOString().slice(0,10); };
(async()=>{
  const b = await chromium.launch();
  const mk = async (mobile)=>{ const p = await (await b.newContext(mobile?{viewport:{width:390,height:844},isMobile:true}:{viewport:{width:1360,height:900}})).newPage();
    p.on('pageerror', e=>{ if(!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x=>x.accept()); return p; };
  const p = await mk(false);
  // 1. visitante abre o SmartMatch a partir da página inicial (sem conta)
  await p.goto(B); await p.click('#heroSmartBtn'); await p.waitForSelector('#smForm');
  console.log('1) visitante no SmartMatch, botão:', await p.textContent('#logoutBtnClient'));
  await p.screenshot({path:`${OUT}/sm-form.png`});
  await p.click('#smSubmit'); await p.waitForTimeout(200);
  console.log('   sem finalidade ->', await p.textContent('#sm_error'));
  // 2. o pedido do exemplo: 8 funcionários, bagagem, motorista
  await p.click('.sm-purpose[data-v="grupo"]');
  await p.fill('#sm_passengers','8'); await p.fill('#sm_luggage','8');
  await p.fill('#sm_start', d(15)); await p.dispatchEvent('#sm_start','change'); await p.fill('#sm_end', d(17));
  await p.fill('#sm_destination','Xai-Xai');
  await p.click('.seg[data-name="driver"] button[data-v="com"]');
  await p.click('#smSubmit'); await p.waitForSelector('.sm-summary');
  const titles = await p.$$eval('#smResults .sm-card h3', els=>els.map(e=>e.textContent.trim()));
  console.log('2) recomendações:', titles, '| resumo:', (await p.textContent('.sm-summary')).replace(/\s+/g,' ').trim());
  console.log('   justificação:', (await p.$$eval('#smResults .sm-card:first-of-type .sm-reasons li', els=>els.map(e=>e.textContent))));
  await p.screenshot({path:`${OUT}/sm-results.png`, fullPage:true});
  // 3. ver detalhes: calendário de disponibilidade
  await p.click('#smResults .sm-card >> text=Ver detalhes'); await p.waitForSelector('.mini-cal');
  console.log('3) ficha com calendário:', (await p.$$eval('.mc-grid span.free', e=>e.length)) > 0, '| botão:', await p.textContent('#vd_book'));
  await p.screenshot({path:`${OUT}/sm-detail.png`});
  // 4. reservar como visitante -> pede login -> continua a reserva
  await p.click('#vd_book'); await p.waitForSelector('#screen-auth:not(.hidden)');
  console.log('4) pediu login, botão voltar:', await p.isVisible('#authBack'));
  await p.fill('#f_email','cliente@ridematch.co.mz'); await p.fill('#f_password','cliente123'); await p.click('#authSubmit');
  await p.waitForSelector('#bk_confirm', {timeout:8000});
  console.log('   reserva retomada: datas', await p.inputValue('#bk_start'), '->', await p.inputValue('#bk_end'),
              '| com motorista ativo:', await p.$eval('#bk_driver_tabs .role-tab[data-driver="1"]', e=>e.classList.contains('active')));
  await p.check('#bk_contract'); await p.click('#bk_confirm'); await p.waitForSelector('#pay_submit'); await p.click('#pay_submit'); await p.waitForSelector('#pay_close'); await p.click('#pay_close');
  await p.waitForTimeout(800);
  console.log('5) minhas reservas contém Hiace:', (await p.textContent('#content')).includes('Hiace'));
  // 6. visitante: lista de veículos sem conta
  const g = await mk(false); await g.goto(B); await g.click('#heroBrowseBtn'); await g.waitForSelector('#browseGrid .car-card');
  console.log('6) frota sem conta:', (await g.$$('#browseGrid .car-card')).length, 'veículos');
  // 7. Dono regista um autocarro com bagagem
  const o = await mk(false); await o.goto(B); await o.click('#landLoginBtn'); await o.click('#roleTabs .role-tab[data-role="operador"]');
  await o.fill('#f_email','operador@ridematch.co.mz'); await o.fill('#f_password','operador123'); await o.click('#authSubmit');
  await o.waitForSelector('#screen-app:not(.hidden)'); await o.evaluate(()=>setView('vehicles')); await o.click('#addVehicleBtn'); await o.waitForSelector('#v_save');
  await o.fill('#v_name','Coaster'); await o.fill('#v_plate','acd 300 mc'); await o.selectOption('#v_cat','autocarro'); await o.selectOption('#v_traction','2wd');
  await o.selectOption('#v_color','Branco'); await o.fill('#v_cilindrada','4.0'); await o.fill('#v_price','15000'); await o.fill('#v_year','2019');
  await o.selectOption('#v_provincia','Maputo Cidade'); await o.fill('#v_location','Maputo'); await o.fill('#v_seats','10'); await o.fill('#v_luggage','25');
  await o.fill('#v_desc','Autocarro para excursões e transporte de pessoal, com ar condicionado.');
  await o.click('#v_save'); await o.waitForTimeout(800);
  console.log('7) autocarro com 10 lugares recusado:', await o.textContent('#v_error'), '| campo destacado:', await o.$eval('#v_seats', e=>e.classList.contains('invalid')));
  await o.fill('#v_seats','30'); await o.click('#v_save'); await o.waitForTimeout(1200);
  console.log('   com 30 lugares gravado, janela de fotos:', await o.isVisible('#ph_upload'));
  // 8. telemóvel
  const m = await mk(true); await m.goto(B); await m.click('#heroSmartBtn'); await m.waitForSelector('#smForm');
  await m.screenshot({path:`${OUT}/sm-mobile.png`});
  console.log('8) telemóvel sem scroll horizontal:', !(await m.evaluate(()=>document.documentElement.scrollWidth > window.innerWidth+1)));
  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
})().catch(e=>{ console.error('FALHOU', e); process.exit(1); });
