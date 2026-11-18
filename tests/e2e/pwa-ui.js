// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright'); const B=(process.env.E2E_BASE || 'http://localhost:5055'); const errs=[];
(async()=>{
  const b = await chromium.launch(); const ctx = await b.newContext({viewport:{width:390,height:844}, isMobile:true, hasTouch:true});
  const p = await ctx.newPage(); p.on('pageerror', e=>{ if(!/gis/.test(e.message)) errs.push(e.message); });
  const m = await fetch(B+'/manifest.webmanifest'); console.log('manifesto:', m.status, m.headers.get('content-type'));
  const sw = await fetch(B+'/sw.js'); console.log('sw.js:', sw.status, sw.headers.get('content-type'), sw.headers.get('service-worker-allowed'));
  await p.goto(B); await p.waitForTimeout(1500);
  const reg = await p.evaluate(async()=>{ const r = await navigator.serviceWorker.ready; return r.active ? r.scope : null; });
  console.log('service worker ativo, âmbito:', reg);
  const cdp = await ctx.newCDPSession(p);
  const man = await cdp.send('Page.getAppManifest');
  console.log('manifesto lido pelo Chrome:', man.errors.length ? man.errors : 'sem erros', '| url:', man.url);
  const inst = await cdp.send('Page.getInstallabilityErrors');
  console.log('erros de instalação:', inst.installabilityErrors.length ? JSON.stringify(inst.installabilityErrors) : 'nenhum (instalável)');
  // sem internet: navegação mostra a página offline
  await ctx.setOffline(true); await p.reload().catch(()=>{}); await p.waitForTimeout(800);
  console.log('offline mostra:', (await p.textContent('h1').catch(()=>'?')));
  await ctx.setOffline(false);
  // pedidos da API nunca vêm da cache
  const cached = await p.evaluate(async()=> (await caches.keys()).length ? (await (await caches.open((await caches.keys())[0])).keys()).map(r=>new URL(r.url).pathname) : []);
  console.log('em cache:', cached);
  await b.close(); console.log('ERROS JS:', errs.length ? errs : 'nenhum');
})().catch(e=>{ console.error('FALHOU', e.message); process.exit(1); });
