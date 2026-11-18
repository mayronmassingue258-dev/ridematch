// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots'), B = (process.env.E2E_BASE || 'http://localhost:5055'), errs = [];
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g,' ').trim();
(async()=>{
  const b = await chromium.launch();
  for (const [label, vp] of [['desktop', {width:1360,height:900}], ['mobile', {width:390,height:844}]]) {
    const p = await (await b.newContext({viewport:vp})).newPage();
    p.on('pageerror', e=>{ if(!/gis/.test(e.message)) errs.push(e.message); });
    await p.goto(B); await p.evaluate(()=>enterGuest('smartmatch')); await p.waitForSelector('#sm_text');
    await p.click('.sm-nl-examples .chip[data-i="0"]'); await p.click('#sm_nl_go');
    await p.waitForSelector('.sm-nl-result'); await p.waitForTimeout(1500);
    console.log(`[${label}] entendi:`, await txt(p, '.sm-nl-result'));
    console.log(`[${label}] formulário: passageiros`, await p.inputValue('#sm_passengers'), '| datas', await p.inputValue('#sm_start'), '→', await p.inputValue('#sm_end'),
      '| motorista ativo:', await txt(p, '.seg[data-name="driver"] button.active'));
    console.log(`[${label}] resultados:`, (await txt(p, '#smResults')).slice(0, 140));
    console.log(`[${label}] scroll horizontal:`, await p.evaluate(()=>document.documentElement.scrollWidth > innerWidth));
    await p.screenshot({path:`${OUT}/nl-${label}.png`, fullPage: label==='mobile'});
    await p.fill('#sm_text', 'quero um carro para passear com a família'); await p.press('#sm_text', 'Enter');
    await p.waitForTimeout(1200);
    console.log(`[${label}] pedido incompleto:`, await txt(p, '.sm-nl-missing'), '| destacados:',
      await p.$$eval('#smForm .invalid', e=>e.map(x=>x.id)));
    await p.close();
  }
  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
})().catch(e=>{ console.error('FALHOU', e.message); process.exit(1); });
