// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots'), B = (process.env.E2E_BASE || 'http://localhost:5055'), errs = [];
const showMore = pg => pg.evaluate(() => document.querySelector('#sidebarNav .nav-more')?.classList.remove('collapsed'));
const openRowMenu = async (pg, row) => { const d = await pg.$(`${row} details.row-menu`); if (d && !(await d.evaluate(x => x.open))) await pg.click(`${row} details.row-menu > summary`); };
const d = n => { const x = new Date(); x.setDate(x.getDate()+n); return x.toISOString().slice(0,10); };
const PNG = Buffer.concat([Buffer.from([0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a]), Buffer.alloc(12000, 48)]);
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g,' ').trim();
(async()=>{
  const b = await chromium.launch();
  const mk = async ()=>{ const p = await (await b.newContext({viewport:{width:1360,height:900}})).newPage();
    p.on('pageerror', e=>{ if(!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x=>x.accept()); return p; };
  const login = async (p, email, pwd, role, path='')=>{ await p.goto(B+path); if(!path){ await p.click('#landLoginBtn'); await p.click(`#roleTabs .role-tab[data-role="${role}"]`); }
    else await p.waitForSelector('#f_email');
    await p.fill('#f_email', email); await p.fill('#f_password', pwd); await p.click('#authSubmit'); await p.waitForSelector('#screen-app:not(.hidden)'); await p.waitForTimeout(500); };
  // 1. Dono envia livrete e seguro do 1.º veículo
  const o = await mk(); await login(o, 'operador@ridematch.co.mz', 'operador123', 'operador');
  await o.evaluate(()=>setView('vehicles')); await o.waitForSelector('#content tbody tr');
  const vname = (await o.textContent('#content tbody tr:nth-child(1) td:first-child b')).trim();
  await o.click('#content tbody tr:nth-child(1) .row-menu > summary'); await o.click('#content tbody tr:nth-child(1) >> text=Documentos'); await o.waitForSelector('#vdoc_send');
  await o.selectOption('#vdoc_type', 'seguro'); await o.setInputFiles('#vdoc_file', {name:'seguro.png', mimeType:'image/png', buffer:PNG}); await o.click('#vdoc_send');
  console.log('1) seguro sem validade bloqueado:', (await txt(o, '#vdoc_error')), '| destacado:', await o.$eval('#vdoc_exp', e=>e.classList.contains('invalid')));
  await o.fill('#vdoc_exp', d(300)); await o.click('#vdoc_send'); await o.waitForTimeout(900);
  await o.selectOption('#vdoc_type', 'livrete'); await o.fill('#vdoc_number', 'LV-998877'); await o.setInputFiles('#vdoc_file', {name:'livrete.png', mimeType:'image/png', buffer:PNG});
  await o.click('#vdoc_send'); await o.waitForTimeout(900);
  console.log('   documentos:', await txt(o, '#vd_docs'));
  await o.screenshot({path:`${OUT}/trust-docs.png`}); await o.click('.modal [data-close]');
  // 2. Admin verifica na fila
  const a = await mk(); await login(a, 'admin@ridematch.co.mz', 'admin123', 'admin', '/admin');
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="verifications"]'); await a.waitForSelector('#content tbody tr');
  console.log('2) fila do Admin:', (await a.$$('#content tbody tr')).length, 'documentos');
  while(await a.$('#content tbody tr button:has-text("Verificar")')){ await a.click('#content tbody tr button:has-text("Verificar")'); await a.waitForTimeout(700); }
  await a.screenshot({path:`${OUT}/trust-admin-docs.png`});
  // 3. Cliente vê os selos e reserva com contrato
  const c = await mk(); await login(c, 'cliente@ridematch.co.mz', 'cliente123', 'cliente');
  await c.evaluate(()=>setView('browse')); await c.waitForSelector('#browseGrid .car-card');
  const word = vname.split(' ').slice(-1)[0];
  await c.click(`#browseGrid .car-card:has-text("${word}") h3`); await c.waitForSelector('.modal .trust-row');
  console.log('3) selos na ficha:', await txt(c, '.modal .trust-row'), '| historial:', (await txt(c, '.modal .rep-box')).slice(0, 90));
  console.log('   número do livrete exposto:', (await c.textContent('.modal')).includes('LV-998877'));
  await c.screenshot({path:`${OUT}/trust-vehicle.png`});
  await c.click('.modal >> text=Reservar'); await c.waitForSelector('#bk_confirm');
  await c.fill('#bk_start', d(40)); await c.dispatchEvent('#bk_start','change'); await c.fill('#bk_end', d(42)); await c.dispatchEvent('#bk_end','change');
  const sem = await c.$('#bk_driver_tabs .role-tab[data-driver="0"]'); if(sem) await sem.click();
  await c.fill('#bk_license','CD123456').catch(()=>{});
  await c.click('#bk_confirm'); await c.waitForTimeout(400);
  console.log('4) sem aceitar contrato:', await txt(c, '#bk_error'));
  await c.click('#bk_contract + span a'); await c.waitForSelector('.contract-text');
  console.log('   modelo do contrato abre:', (await txt(c, '.modal .contract-text')).slice(0, 60));
  await c.click('.modal-backdrop:last-child [data-close]');
  await c.check('#bk_contract'); await c.click('#bk_confirm'); await c.waitForSelector('#pay_submit'); await c.click('#pay_submit'); await c.waitForSelector('#pay_close'); await c.click('#pay_close');
  await c.waitForTimeout(800);
  // 5. Dono: contrato, viagem, inspeção com acessórios, conclui e avalia o cliente
  await o.evaluate(()=>setView('bookings')); await o.waitForSelector('#content tbody tr');
  const row = `#content tbody tr:has-text("${d(40).slice(8,10).replace(/^0/,'')}")`;
  const myRow = '#content tbody tr:first-child';
  await openRowMenu(o, `${myRow}`); await o.click(`${myRow} >> text=Contrato`); await o.waitForSelector('.contract-text');
  console.log('5) contrato no Dono:', (await txt(o, '.modal .sub')).slice(0, 70), '| tem a matrícula:', /[A-Z]{3}-\d{3}-[A-Z]{2}/.test(await o.textContent('.contract-text')));
  await o.screenshot({path:`${OUT}/trust-contract.png`}); await o.click('.modal [data-close]');
  await openRowMenu(o, `${myRow}`); await o.click(`${myRow} >> text=Iniciar viagem`); await o.waitForTimeout(900);
  await openRowMenu(o, `${myRow}`); await o.click(`${myRow} >> text=Inspeção`); await o.waitForSelector('#in_save');
  await o.fill('#in_km','40100'); await o.selectOption('#in_fuel','cheio');
  for(const k of ['pneu_sobressalente','macaco','triangulo','colete']) await o.check(`#in_acc input[value="${k}"]`);
  await o.fill('#in_damages','Risco na porta traseira'); await o.click('#in_save'); await o.waitForTimeout(900);
  await o.click('#in_type button[data-v="devolucao"]'); await o.fill('#in_km','40420'); await o.selectOption('#in_fuel','1/2');
  for(const k of ['pneu_sobressalente','macaco','colete']) await o.check(`#in_acc input[value="${k}"]`);
  await o.click('#in_save'); await o.waitForTimeout(900);
  console.log('   inspeções:', (await txt(o, '#insp_list')).slice(0, 160));
  await o.click('#in_close');
  await openRowMenu(o, `${myRow}`); await o.click(`${myRow} >> text=Concluir`); await o.waitForTimeout(900);
  await openRowMenu(o, `${myRow}`); await o.click(`${myRow} >> text=Avaliar cliente`); await o.waitForSelector('#cr_send');
  await o.click('#cr_stars button[data-n="2"]'); await o.click('#cr_send'); await o.waitForTimeout(300);
  console.log('6) 2★ sem comentário:', await txt(o, '#cr_error'));
  await o.fill('#cr_comment', 'Devolveu com meio depósito e sem o triângulo'); await o.click('#cr_send'); await o.waitForTimeout(900);
  await openRowMenu(o, `${myRow}`); await o.click(`${myRow} >> text=Historial do cliente`); await o.waitForSelector('.modal .rep-box');
  console.log('   historial do cliente:', (await txt(o, '.modal .rep-box')).slice(0, 120)); await o.click('.modal [data-close]');
  // 6. Cliente contesta a inspeção de devolução e a avaliação
  await c.evaluate(()=>setView('mybookings')); await c.waitForSelector('#content tbody tr');
  console.log('7) botão inspeções:', (await txt(c, '#content tbody tr:first-child button.solid-primary')));
  await c.click('#content tbody tr:first-child >> text=Inspeções'); await c.waitForSelector('#insp_list .insp-item');
  await c.click('#insp_list .insp-item:nth-child(1) >> text=Confirmo'); await c.waitForTimeout(900);
  await c.click('#insp_list .insp-item:nth-child(2) >> text=Não está correto'); await c.waitForSelector('#ir_send');
  await c.fill('#ir_note', 'Entreguei o triângulo ao Dono na devolução.'); await c.click('#ir_send'); await c.waitForTimeout(1000);
  console.log('   respostas:', (await txt(c, '#insp_list')).match(/(Confirmada|Contestada) pelo cliente/g));
  await c.click('#in_close');
  await c.click('#content tbody tr:first-child >> text=Contrato'); await c.waitForSelector('.op-grid');
  console.log('   resumo da operação:', (await txt(c, '.modal')).match(/Comparação:[^.]*/)[0]);
  await c.screenshot({path:`${OUT}/trust-operation.png`}); await c.click('.modal [data-close]');
  await c.evaluate(()=>setView('profile')); await c.waitForSelector('#me_rep .rep-box');
  console.log('8) reputação do cliente:', (await txt(c, '#me_rep .rep-box')).slice(0, 100));
  await c.click('#me_rep >> text=Contestar'); await c.waitForSelector('#ap_send');
  await c.fill('#ap_reason', 'O triângulo foi devolvido, está nas fotos da devolução.'); await c.click('#ap_send'); await c.waitForTimeout(1000);
  console.log('   as minhas contestações:', (await txt(c, '#me_rep')).match(/Em análise/) ? 'Em análise' : 'não aparece');
  // 7. Cliente avalia; Dono responde e contesta
  await c.evaluate(()=>setView('mybookings')); await c.waitForSelector('#content tbody tr');
  await c.click('#content tbody tr:first-child >> text=Avaliar'); await c.waitForSelector('#rv_save');
  await c.click('#rv_stars button[data-n="3"]'); await c.fill('#rv_comment', 'Carro bom mas entrega atrasada'); await c.click('#rv_save'); await c.waitForTimeout(900);
  await o.evaluate(()=>setView('reviews')); await o.waitForSelector('#content tbody tr');
  await o.click('#content tbody tr:first-child >> text=Responder'); await o.waitForSelector('#rr_send');
  await o.fill('#rr_text', 'Obrigado! Já reforçámos os horários de entrega.'); await o.click('#rr_send'); await o.waitForTimeout(900);
  console.log('9) resposta do Dono na tabela:', (await txt(o, '#content tbody tr:first-child')).includes('reforçámos'));
  await o.screenshot({path:`${OUT}/trust-reviews.png`});
  // 8. Admin decide a contestação e abre o modelo de contrato
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="appeals"]'); await a.waitForSelector('#content .maint-row');
  await a.click('#content button:has-text("Aceitar")'); await a.waitForSelector('#ra_send');
  await a.fill('#ra_text', 'As fotos da devolução mostram o triângulo.'); await a.click('#ra_send'); await a.waitForTimeout(900);
  console.log('10) contestação decidida:', (await txt(a, '#content .maint-row')).includes('Aceite'));
  await a.screenshot({path:`${OUT}/trust-appeals.png`});
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="contract"]'); await a.waitForSelector('#ct_body');
  await a.fill('#ct_body', (await a.inputValue('#ct_body')) + ' {{inexistente}}'); await a.click('#ct_save'); await a.waitForTimeout(500);
  console.log('    modelo com campo falso:', await txt(a, '#ct_error'));
  // 9. Dono: perfil com reputação e avaliações
  await o.evaluate(()=>setView('profile')); await o.waitForSelector('#ownAppeals');
  console.log('11) reputação do Dono no perfil:', (await txt(o, '.rep-box')).slice(0, 80));
  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
})().catch(e=>{ console.error('FALHOU', e.message); process.exit(1); });
