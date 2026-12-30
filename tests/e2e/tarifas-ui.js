// Teste de interface (Playwright): fase F — ecrã Tarifas (época, extra, seguro, regras), o cliente vê tudo na ficha do
// carro, escolhe extras e seguro, a estimativa vem do servidor com a época, a idade mínima é verificada e a reserva
// guarda os extras; a equipa vê os extras na lista e no balcão; um preço escrito à mão ignora a época.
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
  const v = sql("SELECT id FROM vehicles WHERE plate='AAB-505-MP'");
  const price = Number(sql(`SELECT price_per_day FROM vehicles WHERE id=${v}`));
  const b = await chromium.launch();
  const mk = async (w, h) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', d => d.accept()); return p; };
  const login = async (p, role, email, pw) => {
    await p.goto(B); await p.click('#landLoginBtn'); await p.click(`#roleTabs .role-tab[data-role="${role}"]`);
    await p.fill('#f_email', email); await p.fill('#f_password', pw); await p.click('#authSubmit');
    await p.waitForSelector('#screen-app:not(.hidden)');
  };
  const o = await mk(1360, 900);
  await login(o, 'operador', 'operador@ridematch.co.mz', 'operador123'); await o.waitForSelector('.tb-grid');

  // 1) Ecrã Tarifas
  await o.evaluate(() => setView('tariffs')); await o.waitForSelector('#tfAddSeason');
  check(await o.evaluate(() => navItemsFor('operador').some(([k]) => k === 'tariffs')), 'menu: "Tarifas" existe para o Dono');
  await o.click('#tfAddSeason'); await o.waitForSelector('#se_name');
  await o.fill('#se_name', 'Época alta'); await o.fill('#se_start', iso(40)); await o.fill('#se_end', iso(30)); await o.fill('#se_pct', '20');
  await o.click('#se_ok'); await o.waitForSelector('.modal #se_err:not(.hidden)');
  check(true, 'época: fim antes do início é recusado');
  await o.fill('#se_start', iso(30)); await o.fill('#se_end', iso(40)); await o.click('#se_ok');
  await o.waitForSelector('#content tr:has-text("Época alta")');
  check((await txt(o, '#content tr:has-text("Época alta")')).includes('+20%'), 'época criada: +20%, toda a frota');
  await o.click('#tfAddExtra'); await o.waitForSelector('#ex_name');
  await o.fill('#ex_name', 'Cadeira de bebé'); await o.fill('#ex_price', '150'); await o.fill('#ex_max', '2'); await o.click('#ex_ok');
  await o.waitForSelector('#content tr:has-text("Cadeira de bebé")');
  await o.click('#tfAddIns'); await o.waitForSelector('#ex_excess');
  await o.fill('#ex_name', 'Todos os riscos'); await o.fill('#ex_price', '500'); await o.fill('#ex_excess', '20000'); await o.click('#ex_ok');
  await o.waitForSelector('#content tr:has-text("Todos os riscos")');
  check((await txt(o, '#content tr:has-text("Todos os riscos")')).includes('Franquia'), 'seguro criado com franquia');
  await o.fill('#tp_age', '23'); await o.fill('#tp_lic', '2'); await o.fill('#tp_hours', '48'); await o.fill('#tp_fee', '50'); await o.click('#tp_save');
  await o.waitForSelector('#tp_preview li');
  check((await txt(o, '#tp_preview')).includes('23 anos'), 'regras guardadas e mostradas como o cliente as vê');
  await o.screenshot({ path: `${OUT}/tarifas-ecra.png`, fullPage: true });

  // 2) Cliente: ficha do carro e pedido com extras e seguro
  const c = await mk(1360, 900);
  await login(c, 'cliente', 'cliente@ridematch.co.mz', 'cliente123');
  await c.evaluate(id => openVehicleDetail(+id), v); await c.waitForSelector('.vd-terms');
  const terms = await txt(c, '.vd-terms');
  check(terms.includes('Cadeira de bebé') && terms.includes('franquia') && terms.includes('Época alta'), 'ficha do carro: extras, seguro, regras e época à vista');
  await c.click('#vd_book'); await c.waitForSelector('#bk_terms .bk-extra');
  if (await c.$('#bk_driver_tabs')) await c.click('#bk_driver_tabs [data-driver="0"]');
  await c.fill('#bk_start', iso(31)); await c.dispatchEvent('#bk_start', 'change');
  await c.fill('#bk_end', iso(33)); await c.dispatchEvent('#bk_end', 'change');
  const ex = sql("SELECT id FROM rental_extras WHERE name='Cadeira de bebé'");
  await c.check(`#bk_terms input[type=checkbox][value="${ex}"]`); await c.selectOption(`#bk_terms select[data-qty="${ex}"]`, '2');
  await c.check('#bk_terms input[name=bk_ins]:not([value=""])');
  const rental = 2 * price * 1.2, extras = 2 * 150 * 2 + 2 * 500;
  await c.waitForFunction(() => /Época/.test(document.querySelector('#bk_estimate').textContent) && /Seguro/.test(document.querySelector('#bk_estimate').textContent));
  const est = await txt(c, '#bk_estimate');
  check(digits(est).includes(String(rental)) && est.includes('Cadeira de bebé × 2') && est.includes('Época alta +20%'), `estimativa: época +20% (MT ${rental}) e extras — ${est}`);
  await c.screenshot({ path: `${OUT}/tarifas-pedido.png`, fullPage: true });
  if (!(await c.inputValue('#bk_license'))) await c.fill('#bk_license', 'CD123456');
  await c.fill('#bk_birth', iso(-365 * 20)); await c.fill('#bk_licdate', '2010-01-01');
  await c.check('#bk_contract'); await c.click('#bk_confirm');
  await c.waitForSelector('#bk_error:not(.hidden)');
  check((await txt(c, '#bk_error')).includes('23'), 'condutor com 20 anos: pedido recusado (idade mínima 23)');
  await c.fill('#bk_birth', '1990-05-10'); await c.click('#bk_confirm');
  await c.waitForSelector('.modal >> text=Pedido enviado ao Dono');
  const bk = sql(`SELECT id||'|'||extras_amount||'|'||COALESCE(season_note,'') FROM bookings WHERE vehicle_id=${v} AND start_date='${iso(31)}' ORDER BY id DESC LIMIT 1`).split('|');
  check(Number(bk[1]) === extras && bk[2].includes('+20%'), `reserva guardada: extras MT ${bk[1]}, ${bk[2]}`);

  // 3) Equipa: extras e época na lista de reservas
  await o.evaluate(() => setView('bookings')); await o.waitForSelector('.bk-filters');
  const row = await txt(o, '#content tbody tr:has-text("AAB-505-MP"):has-text("inclui extras")').catch(() => '');
  check(row.includes('inclui extras') && row.includes('Época'), 'reservas: a linha mostra "inclui extras" e "Época"');
  // cancelamento: o cliente vê o custo antes (fora das 48 h não custa nada)
  await c.click('.modal .btn-primary').catch(() => {});
  await c.evaluate(id => openCancelBooking(+id, false), bk[0]); await c.waitForSelector('#cb_fee .notice-soft');
  check((await txt(c, '#cb_fee')).includes('não tem custo'), 'cancelar: o cliente vê que não tem custo e a regra das 48 horas');
  await c.click('#cb_close');

  // 4) Balcão: extras e época; preço escrito à mão ignora a época
  await o.evaluate(() => openNewBooking()); await o.waitForSelector('#nb_extras');
  await o.selectOption('#nb_vehicle', v);
  await o.fill('#nb_start', iso(35)); await o.fill('#nb_end', iso(37)); await o.dispatchEvent('#nb_end', 'input');
  await o.check(`#nb_extras input[value="${ex}"]`);
  await o.waitForFunction(() => /extras/.test(document.querySelector('#nb_total').textContent));
  const nt = await txt(o, '#nb_total');
  check(nt.includes('Época alta') && digits(nt).includes(String(rental)), `balcão: época aplicada sozinha — ${nt}`);
  await o.fill('#nb_price', String(price)); await o.dispatchEvent('#nb_price', 'input');
  await o.waitForFunction(() => /à mão/.test(document.querySelector('#nb_price_hint').textContent));
  await o.fill('#nb_name', 'Cliente Balcão'); await o.fill('#nb_phone', '84 765 4321'); await o.click('#nb_save');
  await o.waitForSelector('#content tr:has-text("Cliente Balcão")');
  const cb = sql(`SELECT total_price||'|'||extras_amount FROM bookings WHERE vehicle_id=${v} AND start_date='${iso(35)}' ORDER BY id DESC LIMIT 1`).split('|');
  check(Number(cb[0]) === 2 * price && Number(cb[1]) === 300, `balcão: preço à mão MT ${cb[0]} (sem época) + extra MT ${cb[1]}`);
  await o.screenshot({ path: `${OUT}/tarifas-reservas.png` });

  // 5) Telemóvel
  const m = await mk(390, 844);
  await login(m, 'operador', 'operador@ridematch.co.mz', 'operador123');
  await m.evaluate(() => setView('tariffs')); await m.waitForSelector('#tp_save');
  check(!(await m.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'telemóvel: Tarifas sem deslocamento horizontal');
  await m.screenshot({ path: `${OUT}/tarifas-telemovel.png`, fullPage: true });
  const mc = await mk(390, 844);
  await login(mc, 'cliente', 'cliente@ridematch.co.mz', 'cliente123');
  await mc.evaluate(id => openVehicleDetail(+id), v); await mc.waitForSelector('.vd-terms');
  await mc.click('#vd_book'); await mc.waitForSelector('#bk_terms .bk-extra');
  check(!(await mc.evaluate(() => [...document.querySelectorAll('.modal *')].some(e => e.getBoundingClientRect().right > window.innerWidth + 1))), 'telemóvel: pedido com extras cabe no ecrã');
  await mc.screenshot({ path: `${OUT}/tarifas-pedido-telemovel.png`, fullPage: true });

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
