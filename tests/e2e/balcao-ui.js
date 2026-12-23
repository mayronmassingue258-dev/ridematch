// Teste de interface (Playwright, tablet): entrega com documentos, vistoria, assinatura no ecrã e caução;
// devolução com extras calculados (km, combustível, dano), acerto da caução e fecho do contrato.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const iso = n => { const x = new Date(Date.now() + 2 * 3600e3); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };

(async () => {
  const b = await chromium.launch();
  const p = await (await b.newContext({ viewport: { width: 820, height: 1180 }, hasTouch: true })).newPage();
  p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept());
  await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
  await p.fill('#f_email', 'operador@ridematch.co.mz'); await p.fill('#f_password', 'operador123'); await p.click('#authSubmit');
  await p.waitForSelector('#screen-app:not(.hidden)');
  // regras da frota + reserva de balcão que começa hoje
  const bid = await p.evaluate(async ([s, e]) => {
    await api('/api/owner/rental-rules', { method: 'PUT', body: JSON.stringify({ km_per_day: 100, extra_km_fee: 10, fuel_fee_per_quarter: 500 }) });
    const v = (await api('/api/vehicles')).find(x => x.plate === 'AAB-303-MP');
    return (await api('/api/owner/bookings', { method: 'POST', body: JSON.stringify({ vehicle_id: v.id, start_date: s, end_date: e, source: 'balcao',
      deposit_amount: 10000, customer: { name: 'Teresa Balcão', phone: '+258 84 555 0401', license_number: 'CD445566' } }) })).id;
  }, [iso(0), iso(2)]);

  await p.evaluate(() => setView('dashboard')); await p.waitForSelector('.tb-grid');
  check((await txt(p, '.tb-grid')).includes('Teresa Balcão'), 'painel: levantamento de hoje com botão de entrega');
  await p.click(`.tb-row:has-text("Teresa Balcão") >> text=Entregar`); await p.waitForSelector('#co_save');
  await p.click('#co_save');
  check((await txt(p, '#co_error')).length > 0, 'entrega: sem documentos conferidos não avança');
  await p.fill('#co_id', 'BI 110100445566C'); await p.fill('#co_lexp', iso(800)); await p.check('#co_docs');
  await p.fill('#co_km', '50000'); await p.click('#co_fuel button[data-v="cheio"]');
  await p.check('#co_acc input[value="macaco"]'); await p.check('#co_acc input[value="triangulo"]');
  const sig = await p.$('#co_sig'); const box = await sig.boundingBox();
  await p.mouse.move(box.x + 30, box.y + 100); await p.mouse.down();
  for (let i = 0; i < 12; i++) await p.mouse.move(box.x + 40 + i * 25, box.y + 60 + (i % 2) * 50);
  await p.mouse.up();
  await p.selectOption('#co_dep_m', 'mpesa'); await p.fill('#co_dep_ref', 'MPX123');
  await p.screenshot({ path: `${OUT}/balcao-entrega.png`, fullPage: true });
  await p.click('#co_save'); await p.waitForFunction(() => !document.querySelector('#co_save'));
  let row = await p.evaluate(async id => (await api('/api/bookings')).find(x => x.id === id), bid);
  check(row.status === 'em_curso' && row.signature_path && row.deposit_method === 'mpesa', 'entrega: carro entregue, assinatura e caução registadas');

  // devolução
  await p.evaluate(() => setView('bookings')); await p.waitForSelector('.bk-filters');
  await p.click(`#content tr:has-text("Teresa Balcão") >> text=Receber carro`); await p.waitForSelector('#ci_save');
  await p.fill('#ci_when', `${iso(2)}T12:00`);
  await p.fill('#ci_km', '50400'); await p.click('#ci_fuel button[data-v="1/2"]'); await p.check('#ci_acc input[value="macaco"]');
  await p.click('#ci_add_dmg');
  const inputs = await p.$$('.ck-line input'); await inputs[0].fill('Risco no guarda-lamas'); await inputs[1].fill('2000');
  await p.waitForFunction(() => document.querySelector('#ci_calc')?.textContent.includes('Total de extras'));
  await p.waitForTimeout(600);
  const calc = await txt(p, '#ci_calc');
  check(calc.includes('Quilómetros a mais') && calc.includes('Combustível em falta') && calc.includes('Risco no guarda-lamas'), 'devolução: extras calculados (km, combustível, dano)');
  check(/Total de extras\s?MT 5\s?000/.test(calc) && /devolver ao cliente\s?MT 5\s?000/.test(calc), 'devolução: caução — retém 5 000, devolve 5 000');
  await p.screenshot({ path: `${OUT}/balcao-devolucao.png`, fullPage: true });
  await p.click('#ci_save'); await p.waitForFunction(() => !document.querySelector('#ci_save'));
  row = await p.evaluate(async id => (await api('/api/bookings')).find(x => x.id === id), bid);
  check(row.status === 'concluida' && row.deposit_retained === 5000 && row.contract_closed_at, 'devolução: contrato fechado e caução acertada');
  await p.evaluate(async () => api('/api/owner/rental-rules', { method: 'PUT', body: JSON.stringify({ km_per_day: null, extra_km_fee: 0, fuel_fee_per_quarter: 0 }) }));

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
