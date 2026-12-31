// Teste de interface (Playwright): fase H — Definições da empresa (logótipo, filiais, mensagens de WhatsApp,
// registo de atividade), filial nos carros e na equipa, filtro por filial, e a função Mecânico (sem reservas nem dinheiro).
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const path = require('path'), fs = require('fs');
const OUT = process.env.E2E_OUT || path.join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [], bad = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();
const api = async (u, body, tok, method) => { const r = await fetch(B + u, { method: method || (body ? 'POST' : 'GET'),
  headers: { 'Content-Type': 'application/json', ...(tok ? { Authorization: 'Bearer ' + tok } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const j = await r.json().catch(() => null); if (!r.ok) throw new Error(u + ' ' + r.status + ' ' + JSON.stringify(j)); return j; };

(async () => {
  const reg = await api('/api/auth/register', { name: 'Lúcia Mabunda', email: 'lucia@frotanorte.co.mz', password: 'segredo123', role: 'operador',
    phone: '+258 84 888 0001', city: 'Maputo', owner_type: 'company', company: { legal_name: 'Frota Norte, Lda', nuit: '400888111',
      representative_name: 'Lúcia Mabunda', representative_contact: '+258 84 888 0001', province: 'Maputo Cidade' } });
  const oid = reg.user.id, tok = reg.token;
  const car = (name, plate) => sql(`INSERT INTO vehicles (owner_id,name,marca,category,plate,price_per_day,location,provincia,approval_status,status) VALUES (${oid},'${name}','Toyota','sedan','${plate}',3000,'Maputo','Maputo Cidade','approved','disponivel') RETURNING id`).split('\n')[0];
  const v1 = car('Corolla', 'FNT-101-MC'), v2 = car('Vitz', 'FNT-202-MC');
  const cli = sql("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'");
  sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, source, owner_decision, pickup_location) VALUES (${cli}, ${v1}, CURRENT_DATE + 3, CURRENT_DATE + 5, 6000, 'confirmada', 0, 'telefone', 'aceite', 'Aeroporto')`);
  await api('/api/business/members', { name: 'Paulo Oficina', email: 'paulo@frotanorte.co.mz', phone: '+258 84 888 0002', role: 'mecanico', password: 'oficina123' }, tok);

  const b = await chromium.launch();
  const mk = async (w, h) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept());
    p.on('response', r => { if (r.url().includes('/api/') && r.status() === 403) bad.push(r.url()); }); return p; };
  const login = async (p, email, pw) => {
    await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
    await p.fill('#f_email', email); await p.fill('#f_password', pw); await p.click('#authSubmit');
    await p.waitForSelector('#screen-app:not(.hidden)'); await p.waitForTimeout(500);
  };
  const o = await mk(1360, 900);
  await login(o, 'lucia@frotanorte.co.mz', 'segredo123');
  check(await o.evaluate(() => navItemsFor('operador').some(([k]) => k === 'settings')), 'menu: "Definições" existe para a empresa');
  await o.evaluate(() => setView('settings')); await o.waitForSelector('#stAddBranch');

  // 1) logótipo
  const png = path.join(OUT, 'logo-teste.png');
  execSync(`${process.env.PYTHON || 'python3'} -c "from PIL import Image; Image.new('RGB', (300, 100), (20, 80, 200)).save('${png}')"`);
  await o.setInputFiles('#stLogo', png); await o.waitForSelector('#stLogoImg');
  check(await o.$eval('#stLogoImg', i => i.complete && i.naturalWidth > 0), 'logótipo: carregado e visível nas Definições');

  // 2) filiais
  const addBranch = async (name, city) => { await o.click('#stAddBranch'); await o.waitForSelector('#br_ok');
    await o.fill('#br_name', name); await o.fill('#br_city', city); await o.click('#br_ok'); await o.waitForSelector(`#content td:has-text("${name}")`); };
  await o.click('#stAddBranch'); await o.waitForSelector('#br_ok'); await o.fill('#br_name', 'Aeroporto'); await o.click('#br_ok');
  await o.waitForSelector('#br_err:not(.hidden)');
  check(await o.$eval('#br_city', e => e.classList.contains('invalid')), 'filial: sem cidade é recusada e o campo fica destacado');
  await o.click('.modal [data-close]');
  await addBranch('Aeroporto', 'Maputo'); await addBranch('Matola', 'Matola');
  check((await txt(o, '#content table')).includes('Matola'), 'filiais: duas filiais criadas');

  // 3) mensagem de WhatsApp personalizada com pré-visualização
  await o.fill('#tpl_confirmada', 'Olá {cliente}! O {carro} fica pronto no {local_levantamento}. {empresa}');
  check((await txt(o, '.st-tpl[data-key="confirmada"] .st-prev-txt')).startsWith('Olá Ana! O Toyota Hilux'), 'mensagens: pré-visualização com dados de exemplo');
  await o.fill('#tpl_obrigado', 'Obrigado {clinte}!'); await o.click('[data-save="obrigado"]');
  await o.waitForSelector('#tpl_err_obrigado:not(.hidden)');
  check((await txt(o, '#tpl_err_obrigado')).includes('{clinte}'), 'mensagens: campo desconhecido é recusado com explicação');
  await o.click('[data-save="confirmada"]'); await o.waitForSelector('.st-tpl[data-key="confirmada"] .badge.ok');
  check(true, 'mensagens: modelo "confirmada" guardado (Personalizada)');
  const wa = await o.evaluate(async () => { const r = await api('/api/bookings'); const bk = (r.items || r).find(x => x.status === 'confirmada'); return ownerWaText(bk); });
  check(/^Olá Amélia! O Corolla \(FNT-101-MC\) fica pronto no Aeroporto\. Frota Norte/.test(wa), 'WhatsApp: a reserva usa o texto da empresa — ' + wa);
  await o.screenshot({ path: `${OUT}/definicoes.png`, fullPage: true });

  // 4) filial nos carros e filtro
  await o.evaluate(() => setView('vehicles')); await o.waitForSelector('#vehBranches');
  const bid = sql(`SELECT id FROM branches WHERE owner_id=${oid} AND name='Matola'`);
  await o.evaluate(([v]) => openVehicleBranch(+v, null, 'Vitz'), [v2]); await o.waitForSelector('#vb_sel');
  await o.selectOption('#vb_sel', bid); await o.click('#vb_ok'); await o.waitForSelector('#content .badge:has-text("Matola")');
  await o.click('#vehBranches .chip-btn:has-text("Matola")'); await o.waitForSelector('#vehBranches .chip-btn.active:has-text("Matola")');
  const rows = await o.$$eval('#content tbody tr', r => r.map(x => x.textContent));
  check(rows.length === 1 && rows[0].includes('FNT-202-MC'), 'veículos: o filtro da filial Matola mostra só o Vitz');
  await o.click('#vehBranches .chip-btn:has-text("Todas")');

  // 5) equipa: Mecânico e filial
  await o.evaluate(() => setView('team')); await o.waitForSelector('#addMemberBtn');
  const tt = await txt(o, '#content table');
  check(tt.includes('Mecânico') && tt.includes('Oficina: vê a frota'), 'equipa: função Mecânico com explicação');
  await o.selectOption('#content select[aria-label="Filial"]', bid); await o.waitForTimeout(700);
  check(sql("SELECT b.name FROM business_members m JOIN branches b ON b.id=m.branch_id JOIN users u ON u.id=m.user_id WHERE u.email='paulo@frotanorte.co.mz'") === 'Matola', 'equipa: mecânico ligado à filial Matola');

  // 6) finanças por filial
  await o.evaluate(() => setView('finance')); await o.waitForSelector('#finBranch');
  check(true, 'finanças: escolha da filial disponível');

  // 7) Mecânico: só oficina
  const m = await mk(1360, 900); bad.length = 0;
  await login(m, 'paulo@frotanorte.co.mz', 'oficina123');
  const nav = await m.evaluate(() => navItemsFor('operador').map(([k]) => k));
  check(!nav.some(k => ['bookings', 'finance', 'settings', 'clients', 'fines', 'team', 'wallet'].includes(k)) && nav.includes('vehicles') && nav.includes('maintenance') && !nav.includes('tariffs'),
    'mecânico: menu só com frota/manutenção/calendário — ' + nav.join(','));
  for (const k of nav.filter(k => k !== 'profile')) { await m.evaluate(v => setView(v), k); await m.waitForTimeout(700); }
  await m.evaluate(() => setView('vehicles')); await m.waitForSelector('#content tbody tr');
  await m.evaluate(v => openVehicleFile(+v), v1); await m.waitForSelector('#vf_dmg');
  check(!(await m.$('#vf_edit')) && !(await txt(m, '.modal')).includes('Amélia'), 'mecânico: na ficha regista danos mas não edita nem vê clientes');
  await m.click('#vf_dmg'); await m.waitForSelector('.modal textarea, .modal input');
  await m.screenshot({ path: `${OUT}/mecanico.png` });
  check(bad.length === 0, 'mecânico: nenhum pedido recusado (403) ao navegar' + (bad.length ? ' — ' + bad.join(' ') : ''));

  // 8) registo de atividade
  await o.evaluate(() => setView('settings')); await o.waitForSelector('#stActivity .st-act');
  const act = await txt(o, '#stActivity');
  check(act.includes('Paulo Oficina'), 'atividade: mostra o que o mecânico fez');
  check(act.includes('Criou uma filial'), 'atividade: mostra a criação das filiais');

  // 9) telemóvel
  const t = await mk(390, 844);
  await login(t, 'lucia@frotanorte.co.mz', 'segredo123');
  await t.evaluate(() => setView('settings')); await t.waitForSelector('#stAddBranch');
  check(!(await t.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'telemóvel: Definições sem deslocamento horizontal');
  await t.screenshot({ path: `${OUT}/definicoes-telemovel.png`, fullPage: true });

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
