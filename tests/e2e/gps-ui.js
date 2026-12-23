// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const fs = require('fs');
const showMore = pg => pg.evaluate(() => document.querySelector('#sidebarNav .nav-more')?.classList.remove('collapsed'));
const LEAF = process.env.LEAFLET_DIR || '';   // pasta dist do leaflet@1.9.4 (opcional: sem ela o mapa não carrega offline)
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots'), B = (process.env.E2E_BASE || 'http://localhost:5055'), errs = [];
const SECRET = 'segredo-traccar-ui-123';
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g,' ').trim();
const ts = m => new Date(Date.now() + m*60000).toISOString();
const d = n => { const x = new Date(); x.setDate(x.getDate()+n); return x.toISOString().slice(0,10); };
const api = async (path, body, tok, method) => { const r = await fetch(B+path, {method: method || (body?'POST':'GET'),
  headers: {'Content-Type':'application/json', ...(tok?{Authorization:'Bearer '+tok}:{})}, body: body?JSON.stringify(body):undefined});
  return [r.status, await r.json().catch(()=>null)]; };
const traccar = (uid, lat, lng, m) => api('/api/integrations/traccar/positions?token='+SECRET, {position:{latitude:lat, longitude:lng, speed:25, course:10, fixTime:ts(m), valid:true}, device:{id:1, uniqueId:uid}});
(async()=>{
  const b = await chromium.launch();
  const mk = async (vp={width:1360,height:900})=>{ const ctx = await b.newContext({viewport:vp});
    if(LEAF) await ctx.route(/cdnjs\.cloudflare\.com\/ajax\/libs\/leaflet\/1\.9\.4\/leaflet\.min\.(js|css)/, r=> r.fulfill({body: fs.readFileSync(LEAF + (r.request().url().endsWith('.js') ? '/leaflet.js' : '/leaflet.css')),
      contentType: r.request().url().endsWith('.js') ? 'application/javascript' : 'text/css'}));
    await ctx.route(/tile\.openstreetmap\.org/, r=> r.fulfill({status: 204, body: ''}));
    const p = await ctx.newPage(); p.on('pageerror', e=>{ if(!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x=>x.accept()); return p; };
  const login = async (p, email, pwd, role, path='')=>{ await p.goto(B+path); if(!path){ await p.click('#landLoginBtn'); await p.click(`#roleTabs .role-tab[data-role="${role}"]`); } else await p.waitForSelector('#f_email');
    await p.fill('#f_email', email); await p.fill('#f_password', pwd); await p.click('#authSubmit'); await p.waitForSelector('#screen-app:not(.hidden)'); await p.waitForTimeout(400); };
  const o = await mk(); await login(o, 'operador@ridematch.co.mz', 'operador123', 'operador');
  await showMore(o); await o.click('#sidebarNav .navitem[data-view="location"]'); await o.waitForSelector('#gpsDevices .maint-row, #gpsDevices p');
  console.log('1) ecrã:', await txt(o, '.sectionhead h2'), '| mapa Leaflet:', !!(await o.$('#vehicleMap.leaflet-container')), '| linhas:', (await o.$$('#locBody tr')).length);
  // associar rastreador ao 1.º veículo
  await o.click('#gpsDevices + details summary'); await o.selectOption('#dv_provider', 'traccar'); await o.fill('#dv_identifier', 'ab'); await o.click('#dv_save');
  console.log('2) IMEI inválido:', await txt(o, '#dv_error'));
  const vehicleLabel = await o.$eval('#dv_vehicle', s=> s.selectedOptions[0].textContent);
  await o.fill('#dv_identifier', '868555000111222'); await o.fill('#dv_name', 'Rastreador frota'); await o.click('#dv_save'); await o.waitForTimeout(900);
  console.log('   associado:', (await txt(o, '#gpsDevices')).slice(0, 110));
  // posições reais do Traccar (trajeto Maputo -> Matola)
  const path = [[-25.9692,32.5732],[-25.9660,32.5400],[-25.9640,32.5000],[-25.9622,32.4589]];
  for(let i=0;i<path.length;i++) console.log('   traccar', i, JSON.stringify((await traccar('868555000111222', ...path[i], i - 4))[1]));
  // zona: clicar no mapa (centro de Maputo) e criar
  await o.click('#zoneAdd summary'); await o.fill('#gz_name', 'Baixa de Maputo'); await o.fill('#gz_radius', '3');
  await o.click('#gz_save'); console.log('3) zona sem centro:', await txt(o, '#gz_error'));
  await o.click('#gz_usecar'); await o.waitForTimeout(200);
  console.log('   centro escolhido:', await o.inputValue('#gz_center'), '| círculo no mapa:', !!(await o.$('#vehicleMap path.leaflet-interactive')));
  await o.selectOption('#gz_vehicle', {index: 1}); await o.click('#gz_usecar'); await o.click('#gz_save'); await o.waitForTimeout(900);
  console.log('   zonas:', await txt(o, '#gpsZones'));
  // sinal: entra na zona e depois sai
  await o.waitForTimeout(500);
  const cen = (await o.inputValue('#gz_center')) || '';
  console.log('   posição dentro', JSON.stringify((await traccar('868555000111222', -25.9700, 32.5850, 1))[1]));
  console.log('   posição fora', JSON.stringify((await traccar('868555000111222', -25.80, 32.40, 2))[1]));
  await o.evaluate(()=>setView('location')); await o.waitForSelector('#gpsAlerts .maint-row, #gpsAlerts p'); await o.waitForTimeout(700);
  console.log('4) alertas:', await txt(o, '#gpsAlerts'));
  console.log('   tabela:', (await txt(o, '#locBody tr:first-child')).slice(0, 120));
  await o.screenshot({path:`${OUT}/gps-fleet.png`, fullPage:true});
  // trajeto
  await o.click('#locBody tr:first-child >> text=Trajeto'); await o.waitForSelector('#tk_summary .rep-facts, #tk_summary p'); await o.waitForTimeout(600);
  console.log('5) trajeto:', await txt(o, '#tk_summary'), '| linha no mapa:', !!(await o.$('#tk_map path.leaflet-interactive')));
  await o.screenshot({path:`${OUT}/gps-track.png`}); await o.click('.modal [data-close]');
  // telemóvel no carro com a app Traccar Client
  await o.click('#gpsDevices + details summary').catch(()=>{});
  await o.selectOption('#dv_vehicle', {index: 1}); await o.selectOption('#dv_provider', 'telemovel'); await o.click('#dv_save');
  await o.waitForSelector('.setup-steps');
  const ident = (await o.textContent('.setup-row b.mono')).trim();
  console.log('8) instruções da app:', ident.slice(0,3), '| URL:', (await o.textContent('.setup-row:nth-of-type(2) b')).trim());
  await o.waitForTimeout(800); console.log('   estado inicial:', (await o.textContent('#pt_diag')).replace(/\s+/g,' ').trim().slice(0,90));
  await o.click('#pt_test'); await o.waitForTimeout(1000); console.log('   testar agora:', (await o.textContent('#pt_test_result')).replace(/\s+/g,' ').trim().slice(0,90));
  const r = await api('/api/gps/osmand', {device_id: ident, location: {timestamp: ts(3), coords: {latitude: -25.95, longitude: 32.60, speed: 6, heading: 0, accuracy: 6}}});
  console.log('   app envia posição:', JSON.stringify(r));
  await o.waitForTimeout(6000); console.log('   estado depois:', (await o.textContent('#pt_diag')).replace(/\s+/g,' ').trim().slice(0,90));
  await o.screenshot({path:`${OUT}/gps-phone-setup.png`}); await o.click('.modal [data-close]');
  // admin: instruções do Traccar sem o segredo
  const a = await mk(); await login(a, 'admin@ridematch.co.mz', 'admin123', 'admin', '/admin');
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="location"]'); await a.waitForSelector('#gpsSetup h3');
  const setup = await txt(a, '#gpsSetup');
  console.log('6) admin Traccar:', setup.slice(0, 120), '| segredo exposto:', setup.includes(SECRET));
  // telemóvel (versão estreita)
  const m = await mk({width:390, height:844}); await login(m, 'operador@ridematch.co.mz', 'operador123', 'operador');
  await m.evaluate(()=>setView('location')); await m.waitForSelector('#gpsZones .maint-row');
  console.log('7) telemóvel sem scroll horizontal:', !(await m.evaluate(()=>document.documentElement.scrollWidth > innerWidth)));
  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
})().catch(e=>{ console.error('FALHOU', e.message); process.exit(1); });
