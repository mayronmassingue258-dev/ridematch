// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const showMore = pg => pg.evaluate(() => document.querySelector('#sidebarNav .nav-more')?.classList.remove('collapsed'));
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots'), B = (process.env.E2E_BASE || 'http://localhost:5055'), errs = [];
const d = n => { const x = new Date(); x.setDate(x.getDate()+n); return x.toISOString().slice(0,10); };
const api = async (path, body, tok, method) => { const r = await fetch(B+path, {method: method || (body?'POST':'GET'),
  headers: {'Content-Type':'application/json', ...(tok?{Authorization:'Bearer '+tok}:{})}, body: body?JSON.stringify(body):undefined});
  const j = await r.json().catch(()=>null); if(!r.ok) throw new Error(path+' '+r.status+' '+JSON.stringify(j)); return j; };
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();
(async()=>{
  const reg = await api('/api/auth/register', {name:'Sara Nhantumbo', email:'sara@frotasul.co.mz', password:'segredo123', role:'operador',
    phone:'+258 84 777 0001', city:'Maputo', owner_type:'company', company:{legal_name:'Frota Sul, Lda', nuit:'400123456',
    representative_name:'Sara Nhantumbo', representative_contact:'+258 84 777 0001', province:'Maputo Cidade'}});
  const oid = reg.user.id;
  const vid = sql(`INSERT INTO vehicles (owner_id,name,category,plate,price_per_day,location,provincia,marca,cilindrada,color,transmission,fuel_type,seats,traction,year,description,with_driver,driver_fee_per_day,approval_status) VALUES (${oid},'Quantum','minibus','FSL-100-MC',7000,'Baixa','Maputo Cidade','Toyota','2.8','Branco','manual','diesel',15,'2wd',2022,'Minibus da empresa para transferes.',1,1500,'approved') RETURNING id`).split('\n')[0];
  sql(`INSERT INTO vehicle_photos (vehicle_id,url) VALUES (${vid},'data:image/png;base64,AA==')`);
  const b = await chromium.launch();
  const mk = async ()=>{ const p = await (await b.newContext({viewport:{width:1360,height:900}})).newPage();
    p.on('pageerror', e=>{ if(!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x=>x.accept()); return p; };
  const login = async (p, email, pwd, role)=>{ await p.goto(B); await p.click('#landLoginBtn'); await p.click(`#roleTabs .role-tab[data-role="${role}"]`);
    await p.fill('#f_email', email); await p.fill('#f_password', pwd); await p.click('#authSubmit'); await p.waitForSelector('#screen-app:not(.hidden)'); await p.waitForTimeout(600); };
  const navs = p => p.$$eval('#sidebarNav .navitem', e=>e.map(x=>x.textContent.trim()));
  const o = await mk(); await login(o, 'sara@frotasul.co.mz', 'segredo123', 'operador');
  console.log('1) Dono (empresa) menu:', (await navs(o)).join(', '));
  await showMore(o); await o.click('#sidebarNav .navitem[data-view="team"]'); await o.waitForSelector('#addMemberBtn');
  const add = async (name, email, role)=>{ await o.click('#addMemberBtn'); await o.waitForSelector('#tm_save');
    await o.fill('#tm_name', name); await o.fill('#tm_email', email); await o.fill('#tm_phone_num', '847771111');
    await o.selectOption('#tm_role', role); const pwd = await o.inputValue('#tm_pwd'); await o.click('#tm_save');
    await o.waitForSelector('#info_close'); const txt = (await o.textContent('.modal')).replace(/\s+/g,' '); await o.click('#info_close'); await o.waitForTimeout(500);
    return [pwd, txt]; };
  // validação local: senha fraca
  await o.click('#addMemberBtn'); await o.fill('#tm_name','Ana Bila'); await o.fill('#tm_email','ana@frotasul.co.mz'); await o.fill('#tm_phone_num','847772222'); await o.fill('#tm_pwd','123'); await o.click('#tm_save');
  console.log('2) senha fraca bloqueada:', (await o.textContent('#tm_error')).trim(), '| destacado:', await o.$eval('#tm_pwd', e=>e.classList.contains('invalid')));
  await o.click('#tm_cancel');
  const [pDrv, msg] = await add('Carlos Motorista', 'carlos@frotasul.co.mz', 'motorista');
  console.log('3) motorista criado — modal:', msg.slice(0, 120));
  const [pRes] = await add('Rita Reservas', 'rita@frotasul.co.mz', 'operador_reservas');
  console.log('   tabela equipa:', (await o.$$eval('#content tbody tr', r=>r.map(x=>x.querySelector('td').textContent.trim()))).join(', '));
  await o.screenshot({path:`${OUT}/team.png`});
  // cliente reserva com motorista e paga
  const cli = (await api('/api/auth/login', {email:'cliente@ridematch.co.mz', password:'cliente123', role:'cliente'})).token;
  const bk = await api('/api/bookings', {vehicle_id:Number(vid), start_date:d(10), end_date:d(12), with_driver:1, accept_contract:true}, cli);
  await api('/api/payments', {booking_id:bk.id, method:'mpesa'}, cli);
  // Dono atribui o motorista na lista de reservas
  await o.evaluate(()=>setView('bookings')); await o.waitForSelector('#content tbody tr');
  await o.selectOption('#content tbody tr select[title="Motorista da equipa"]', {label:'Carlos Motorista'}); await o.waitForTimeout(1200);
  console.log('4) motorista atribuído — selecionado:', await o.$eval('#content tbody tr select[title="Motorista da equipa"]', s=>s.selectedOptions[0].textContent));
  await o.screenshot({path:`${OUT}/team-assign.png`});
  // Motorista entra
  const dr = await mk(); await login(dr, 'carlos@frotasul.co.mz', pDrv, 'operador');
  console.log('5) motorista menu:', (await navs(dr)).join(', '), '| título:', await dr.textContent('#pageTitle'));
  await dr.waitForSelector('#content tbody tr');
  const row = (await dr.textContent('#content tbody tr')).replace(/\s+/g,' ');
  console.log('   viagem visível:', row.includes('Quantum'), '| sem Cancelar/Comprovativo:', !/Cancelar|Comprovativo/.test(row), '| Iniciar viagem:', row.includes('Iniciar viagem'));
  await dr.evaluate(()=>setView('profile')); await dr.waitForSelector('#me_save');
  console.log('   perfil simples da equipa:', (await dr.textContent('#content .notice')).replace(/\s+/g,' ').trim());
  await dr.screenshot({path:`${OUT}/team-driver.png`});
  // Operador de reservas
  const rs = await mk(); await login(rs, 'rita@frotasul.co.mz', pRes, 'operador');
  console.log('6) reservas menu:', (await navs(rs)).join(', '));
  await rs.waitForSelector('.kpis'); console.log('   KPI de receita escondido:', !(await rs.textContent('.kpis')).includes('Recebido'));
  await rs.evaluate(()=>setView('vehicles')); await rs.waitForSelector('#content tbody tr');
  console.log('   sem Adicionar/Editar veículo:', !(await rs.$('#addVehicleBtn')) && !(await rs.$('#content button:has-text("Editar")')));
  // Dono suspende a Rita
  await o.evaluate(()=>setView('team')); await o.waitForSelector('#content tbody tr');
  await o.click('#content tbody tr:has-text("Rita Reservas") >> text=Suspender'); await o.waitForTimeout(800);
  console.log('7) estado da Rita:', (await o.textContent('#content tbody tr:has-text("Rita Reservas")')).includes('Suspenso'));
  const rs2 = await mk(); await login(rs2, 'rita@frotasul.co.mz', pRes, 'operador');
  console.log('   menu da Rita suspensa:', (await navs(rs2)).join(', '));
  // Dono particular não vê "Equipa"
  const ind = await mk(); await login(ind, 'operador@ridematch.co.mz', 'operador123', 'operador');
  console.log('8) Dono particular tem Equipa no menu:', (await navs(ind)).includes('Equipa'), '| tem Perfil / Cadastro:', (await navs(ind)).includes('Perfil / Cadastro'));
  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
})().catch(e=>{ console.error('FALHOU', e.message); process.exit(1); });
