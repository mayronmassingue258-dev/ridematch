// Teste de interface (Playwright): fase D — ficha do veículo, registo e reparação de um dano, plano de manutenção com
// "Já fiz", bloqueio e desbloqueio tocando no calendário, inativar e reativar um carro (some do site).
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
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC', 'base64');

(async () => {
  const vid = sql("SELECT id FROM vehicles WHERE plate='AAB-505-MP'");
  sql(`UPDATE vehicles SET odometer_km=59200 WHERE id=${vid}`);
  const b = await chromium.launch();
  const mk = async (w, h) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept()); return p; };
  const login = async p => {
    await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
    await p.fill('#f_email', 'operador@ridematch.co.mz'); await p.fill('#f_password', 'operador123'); await p.click('#authSubmit');
    await p.waitForSelector('.tb-grid');
  };
  const o = await mk(1360, 900);
  await login(o);

  // 1) plano de manutenção (sugestão pronta) e "Já fiz"
  await o.evaluate(() => setView('maintenance')); await o.waitForSelector('#addPlanBtn');
  check(!!(await o.$('#planCta')), 'Manutenção: convite para criar o primeiro plano');
  await o.click('#addPlanBtn'); await o.waitForSelector('#pl_type');
  check(await o.inputValue('#pl_km') === '10000' && await o.inputValue('#pl_mo') === '6', 'plano: óleo sugere 10 000 km ou 6 meses');
  await o.click('#pl_ok');
  check((await txt(o, '#pl_error')).includes('Escolha pelo menos um veículo'), 'plano: sem carro escolhido é recusado');
  await o.click('#pl_all');
  check(await o.isHidden('#pl_lastkm'), 'plano para vários carros: sem o campo de km (cada carro tem os seus)');
  await o.click('#pl_all'); await o.$$eval('.pl-vehicles input', xs => xs.forEach(x => { x.checked = false; x.dispatchEvent(new Event('change')); }));
  await o.check(`.pl-vehicles input[value="${vid}"]`);
  await o.fill('#pl_last', iso(-30)); await o.fill('#pl_lastkm', '50000');
  await o.click('#pl_ok'); await o.waitForSelector('text=Planos');
  const row = `#content tr:has-text("AAB-505-MP")`;
  check((await txt(o, row)).includes('Está a chegar') && (await txt(o, row)).includes('faltam 800 km'), 'plano: RAV4 "a chegar" — faltam 800 km');
  await o.click('#content .maint-row:has-text("RAV4") >> text=Já fiz');
  check(await o.inputValue('#mt_type') === 'troca_oleo' && await o.inputValue('#mt_done') === iso(0), '"Já fiz": tipo e data de hoje preenchidos');
  await o.fill('#mt_km', '59300'); await o.fill('#mt_cost', '3500'); await o.click('#mt_save');
  await o.waitForSelector(`${row}:has-text("Em dia")`);
  check((await txt(o, row)).includes("69 300"), "depois de registar: próxima aos 69 300 km");
  await o.screenshot({ path: `${OUT}/frota-manutencao.png`, fullPage: true });

  // 2) ficha do veículo + dano com foto + reparação
  await o.evaluate(() => setView('vehicles')); await o.waitForSelector('#content tbody tr');
  await o.click(`#content tr:has-text("AAB-505-MP") >> text=Ficha`); await o.waitForSelector('.modal.vf');
  check((await txt(o, '.modal.vf')).includes('59 300 km') && (await txt(o, '.modal.vf')).includes('Troca de óleo'), 'ficha: km e plano de manutenção');
  check((await txt(o, '.modal.vf .vf-kpis')).includes('Faturado em'), 'ficha: dinheiro do ano para quem vê as finanças');
  await o.click('#vf_dmg'); await o.waitForSelector('#dm_desc');
  await o.click('#dm_ok');
  check(!(await o.$eval('#dm_error', e => e.classList.contains('hidden'))), 'dano: sem descrição é recusado');
  await o.fill('#dm_desc', 'Risco no para-choques traseiro'); await o.selectOption('#dm_part', 'traseira'); await o.selectOption('#dm_sev', 'medio');
  await o.setInputFiles('#dm_photos', { name: 'risco.png', mimeType: 'image/png', buffer: PNG });
  await o.click('#dm_ok'); await o.waitForSelector('.modal.vf .badge.danger:has-text("por reparar")');
  check((await txt(o, '.modal.vf')).includes('Risco no para-choques traseiro') && !!(await o.$('.modal.vf .vf-thumbs img')), 'ficha: dano registado com foto');
  await o.screenshot({ path: `${OUT}/frota-ficha.png` });
  await o.click('.modal.vf [data-dmg]'); await o.waitForSelector('#du_st');
  await o.selectOption('#du_st', 'reparado'); await o.fill('#du_cost', '2800'); await o.click('#du_ok');
  await o.waitForSelector('.modal.vf .badge.ok:has-text("Reparado")');
  check(sql(`SELECT COUNT(*) FROM vehicle_expenses WHERE vehicle_id=${vid} AND amount=2800 AND category='manutencao'`) === '1', 'reparado: custo lançado nas despesas do carro');
  await o.click('.modal.vf [data-close]');

  // 3) calendário: tocar num dia livre bloqueia, tocar no bloqueado desbloqueia
  const day = iso(1) <= iso(0).slice(0, 8) + '31' && iso(1).slice(0, 7) === iso(0).slice(0, 7) ? iso(1) : iso(0);
  await o.evaluate(() => { window.__calView = 'month'; window.__calMonth = null; setView('calendar'); }); await o.waitForSelector('.cal-table');
  await o.click(`.cal-cell[data-cv="${vid}"][data-ci="${day}"]`); await o.waitForSelector('#cq_ok');
  await o.selectOption('#cq_r', 'manutencao'); await o.fill('#cq_n', 'Oficina'); await o.click('#cq_ok');
  await o.waitForSelector(`.cal-cell.blocked[data-cv="${vid}"][data-ci="${day}"]`);
  check(true, 'calendário: dia bloqueado com um toque');
  await o.click(`.cal-cell.blocked[data-cv="${vid}"][data-ci="${day}"]`); await o.waitForSelector('#cq_del');
  await o.click('#cq_del'); await o.waitForSelector(`.cal-cell:not(.blocked)[data-cv="${vid}"][data-ci="${day}"]`);
  check(true, 'calendário: desbloqueado com outro toque');

  // 4) inativar e reativar
  const pub = () => JSON.parse(execSync(`curl -s ${B}/api/vehicles`).toString()).some(v => String(v.id) === vid);
  check(pub(), 'antes: carro visível no site');
  await o.evaluate(() => setView('vehicles')); await o.waitForSelector('#content tbody tr');
  await o.selectOption(`#content tr:has-text("AAB-505-MP") select`, 'inativo'); await o.waitForSelector('#ia_reason');
  await o.selectOption('#ia_reason', 'avariado'); await o.click('#ia_ok');
  await o.waitForSelector(`#content tr:has-text("AAB-505-MP") .badge:has-text("Inativo")`);
  check(!pub(), 'inativo: deixa de aparecer no site');
  await o.click(`#content tr:has-text("AAB-505-MP") >> text=Ficha`); await o.waitForSelector('#vf_act');
  check((await txt(o, '.modal.vf')).includes('Avariado / parado'), 'ficha: mostra o motivo');
  await o.click('#vf_act'); await o.waitForSelector('#vf_inact');
  check(pub(), 'reativado: volta ao site');
  await o.click('.modal.vf [data-close]');

  // 5) telemóvel: a ficha cabe no ecrã
  const m = await mk(390, 844);
  await login(m);
  await m.evaluate(id => openVehicleFile(+id), vid); await m.waitForSelector('.modal.vf');
  check(!(await m.evaluate(() => [...document.querySelectorAll('.modal.vf *')].some(e => e.getBoundingClientRect().right > window.innerWidth + 1))), 'telemóvel: ficha sem sair do ecrã');
  await m.screenshot({ path: `${OUT}/frota-ficha-telemovel.png`, fullPage: true });

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
