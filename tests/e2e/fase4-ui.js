// Teste de interface (Playwright): experiência avançada — descrição com IA (Gemini simulado), importação CSV,
// histórico de inspeções e documento da reserva em PDF.
const { chromium } = require('playwright');
const { execSync } = require('child_process');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const iso = n => { const x = new Date(); x.setDate(x.getDate() + n); return x.toISOString().slice(0, 10); };
const sql = q => execSync(`psql -qtA ${process.env.E2E_DATABASE_URL} -c "${q}"`).toString().trim();

const CSV = 'marca;modelo;matricula;categoria;cor;tracao;transmissao;combustivel;cilindrada;lugares;portas;ano;preco_dia;provincia;local;malas;carga_kg;com_motorista;preco_motorista_dia;descricao\n'
  + 'Toyota;Corolla;AFE-111-MP;Sedan;Branco;2WD;Automática;Gasolina;1.8;5;4;2019;3500;Maputo Cidade;Polana, Maputo;2;;não;;Corolla automático, limpo e revisto. Não é permitido fumar.\n'
  + 'Nissan;Navara;AFE-222-MP;Avião;Preto;4x4;Manual;Diesel;2.5;5;4;2018;6000;Maputo Cidade;Matola;;1000;não;;Pick-up robusta para obras e viagens longas.\n';

(async () => {
  // dados: reserva confirmada com inspeções de entrega e devolução
  const veh = sql("SELECT id FROM vehicles WHERE plate='AAB-505-MP'");
  const cli = sql("SELECT id FROM users WHERE email='cliente@ridematch.co.mz'");
  const bid = sql(`INSERT INTO bookings (user_id, vehicle_id, start_date, end_date, total_price, status, with_driver, owner_decision) VALUES (${cli}, ${veh}, '${iso(-5)}', '${iso(-2)}', 18000, 'concluida', 0, 'aceite') RETURNING id`).split('\n')[0];
  sql(`INSERT INTO inspections (booking_id, type, odometer, fuel_level, damages, photos, accessories) VALUES (${bid}, 'entrega', 52000, 'cheio', NULL, '[]', '[\\"macaco\\"]')`);
  sql(`INSERT INTO inspections (booking_id, type, odometer, fuel_level, damages, photos, accessories, customer_response) VALUES (${bid}, 'devolucao', 52480, '1/2', 'Risco no para-choques traseiro', '[]', '[]', 'contestada')`);

  const b = await chromium.launch();
  const p = await (await b.newContext({ viewport: { width: 1360, height: 900 }, acceptDownloads: true })).newPage();
  p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x => x.accept());
  await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
  await p.fill('#f_email', 'operador@ridematch.co.mz'); await p.fill('#f_password', 'operador123'); await p.click('#authSubmit');
  await p.waitForSelector('#screen-app:not(.hidden)');

  // 1) descrição com IA no formulário
  await p.evaluate(() => setView('vehicles')); await p.waitForSelector('#addVehicleBtn');
  await p.click('#addVehicleBtn'); await p.waitForSelector('#v_ai_desc');
  await p.selectOption('#v_marca', 'Toyota'); await p.fill('#v_name', 'Hiace'); await p.fill('#v_seats', '14');
  await p.click('#v_ai_desc'); await p.waitForSelector('#v_ai_box .ai-src');
  const desc = await p.inputValue('#v_desc');
  check(desc.includes('IA de teste') && (await txt(p, '#v_ai_box')).includes('RideMatch AI'), 'formulário: descrição escrita pela IA');
  check((await txt(p, '#v_ai_box')).includes('Usar Minibus'), 'formulário: sugere a categoria Minibus para 14 lugares');
  await p.screenshot({ path: `${OUT}/fase4-descricao-ia.png` });
  await p.click('#v_cancel');

  // 2) importação CSV
  await p.click('text=Importar CSV'); await p.waitForSelector('#im_file');
  await p.setInputFiles('#im_file', { name: 'frota.csv', mimeType: 'text/csv', buffer: Buffer.from(CSV) });
  await p.click('#im_check'); await p.waitForSelector('#im_result table');
  const res = await txt(p, '#im_result');
  check(res.includes('1 veículo(s) prontos') && res.includes('categoria:'), 'importação: verifica antes e mostra o erro por coluna');
  await p.screenshot({ path: `${OUT}/fase4-importacao.png` });
  await p.click('#im_check'); await p.waitForFunction(() => document.querySelector('#content') && document.querySelector('#content').textContent.includes('AFE-111-MP'));
  check((await txt(p, '#content tr:has-text("AFE-111-MP")')).includes('Não publicado'), 'importação: veículo criado e por publicar (faltam fotos)');

  // 3) histórico de inspeções
  await p.click('#content tr:has-text("AAB-505-MP") .row-menu > summary'); await p.click('#content tr:has-text("AAB-505-MP") >> text=Inspeções'); await p.waitForSelector('.insp-list');
  const hist = await txt(p, '.modal');
  check(hist.includes('Devolução') && hist.includes('Risco no para-choques') && hist.includes('Contestada pelo cliente') && hist.includes('52 480 km'),
    'histórico de inspeções do veículo (km, danos e contestação)');
  await p.screenshot({ path: `${OUT}/fase4-inspecoes.png` });
  await p.click('.modal [data-close]');

  // 4) documento da reserva em PDF
  await p.evaluate(id => openContract(id), Number(bid)); await p.waitForSelector('#ct_pdf');
  const [dl] = await Promise.all([p.waitForEvent('download'), p.click('#ct_pdf')]);
  const head = require('fs').readFileSync(await dl.path()).subarray(0, 5).toString();
  check(head === '%PDF-' && dl.suggestedFilename().startsWith('reserva_RM-'), `documento da reserva em PDF (${dl.suggestedFilename()})`);
  await dl.saveAs(`${OUT}/documento-reserva.pdf`);

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
