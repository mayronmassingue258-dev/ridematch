// Teste de interface (Playwright): gestão empresarial — calendário mês/semana/dia, conflitos, alertas e PDF.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const iso = n => { const x = new Date(); x.setDate(x.getDate() + n); return `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`; };
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();

(async () => {
  // dados: uma reserva confirmada amanhã e um bloqueio forçado por cima (conflito); um veículo parado há 40 dias
  const veh = sql("SELECT id FROM vehicles WHERE plate='AAB-707-MP'");
  const cli = sql("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'");
  sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, owner_decision) VALUES (${cli}, ${veh}, '${iso(1)}', '${iso(3)}', 12000, 'confirmada', 0, 'aceite')`);
  sql(`INSERT INTO vehicle_blocks (vehicle_id, start_date, end_date, reason) VALUES (${veh}, '${iso(2)}', '${iso(4)}', 'manutencao')`);
  sql(`UPDATE vehicles SET approved_at='${iso(-40)} 10:00:00' WHERE plate='AAB-606-MP'`);

  const b = await chromium.launch();
  const p = await (await b.newContext({ viewport: { width: 1360, height: 900 }, acceptDownloads: true })).newPage();
  p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); });
  await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
  await p.fill('#f_email', 'operador@ridematch.co.mz'); await p.fill('#f_password', 'operador123'); await p.click('#authSubmit');
  await p.waitForSelector('.dash-grid');
  check((await txt(p, '.kpis')).includes('Ocupação desta semana') && (await txt(p, '.kpis')).includes('do mês'), 'painel: ocupação da semana e receita do mês');
  const alerts = await txt(p, '.alerts-card');
  check(alerts.includes('Veículo parado') && alerts.includes('40 dias'), 'painel: alerta "Veículo parado" com os dias reais');
  await p.screenshot({ path: `${OUT}/gestao-dashboard.png` });

  // abre o calendário nas datas da reserva (amanhã pode já ser outra semana ou outro mês)
  await p.evaluate(([m, day]) => { window.__calView = 'month'; window.__calMonth = m; window.__calDate = day; setView('calendar'); }, [iso(2).slice(0, 7), iso(1)]);
  await p.waitForSelector('.cal-table');
  check((await txt(p, '#content')).includes('conflito'), 'calendário: aviso de conflito (reserva em dias bloqueados)');
  await p.click('#calViews button[data-v="week"]'); await p.waitForSelector('.cal-week');
  check((await p.$$('.cal-week thead th')).length === 8, 'semana: 7 dias + coluna dos veículos');
  check((await txt(p, '.cal-week')).includes('Levantamento'), 'semana: mostra o levantamento de amanhã');
  await p.screenshot({ path: `${OUT}/gestao-semana.png`, fullPage: true });
  await p.click(`.cal-week thead th[data-day="${iso(1)}"]`); await p.waitForSelector('.cal-day-events');
  const day = await txt(p, '#content');
  check(day.includes('Levantamento') && day.includes('Amélia'), 'dia: lista o levantamento com o cliente');
  await p.screenshot({ path: `${OUT}/gestao-dia.png`, fullPage: true });

  await p.evaluate(() => setView('profitability')); await p.waitForSelector('#addExpenseBtn');
  const [dl] = await Promise.all([p.waitForEvent('download'), p.click('text=Relatório PDF')]);
  const path = await dl.path(); const head = require('fs').readFileSync(path).subarray(0, 5).toString();
  check(dl.suggestedFilename().endsWith('.pdf') && head === '%PDF-', `PDF descarregado (${dl.suggestedFilename()})`);
  await dl.saveAs(`${OUT}/relatorio-rentabilidade.pdf`);

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
