// Teste de interface (Playwright). Ver tests/e2e/README.md.
const { chromium } = require('playwright');
const zlib = require('zlib');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots'), B = (process.env.E2E_BASE || 'http://localhost:5055'), errs = [];
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g,' ').trim();
function png(seed){ const w=180,h=180; let x=seed*9301+49297; const rnd=()=> (x=(x*9301+49297)%233280)/233280;
  const raw=Buffer.alloc((w*3+1)*h); for(let i=0;i<raw.length;i++) raw[i]= i%(w*3+1)===0 ? 0 : Math.floor(rnd()*256);
  const crcT=[]; for(let n=0;n<256;n++){ let c=n; for(let k=0;k<8;k++) c = c&1 ? 0xedb88320^(c>>>1) : c>>>1; crcT[n]=c>>>0; }
  const crc=b=>{ let c=0xffffffff; for(const v of b) c=crcT[(c^v)&255]^(c>>>8); return (c^0xffffffff)>>>0; };
  const chunk=(t,d)=>{ const l=Buffer.alloc(4); l.writeUInt32BE(d.length); const td=Buffer.concat([Buffer.from(t),d]); const c=Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l,td,c]); };
  const ihdr=Buffer.alloc(13); ihdr.writeUInt32BE(w,0); ihdr.writeUInt32BE(h,4); ihdr[8]=8; ihdr[9]=2;
  return Buffer.concat([Buffer.from([0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a]), chunk('IHDR',ihdr), chunk('IDAT',zlib.deflateSync(raw)), chunk('IEND',Buffer.alloc(0))]); }
(async()=>{
  const reg = await fetch(B+'/api/auth/register', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name:'Carlos Mondlane',
    email:'carlos.m@exemplo.co.mz', password:'segredo123', role:'operador', phone:'+258 84 123 4567', city:'Maputo', province:'Maputo Cidade',
    owner_type:'individual', bi_number:'110100123456B', license_number:'CD123456'})}).then(r=>r.json());
  const tok = reg.token;
  const v = await fetch(B+'/api/vehicles', {method:'POST', headers:{'Content-Type':'application/json', Authorization:'Bearer '+tok}, body: JSON.stringify({name:'Corolla',
    marca:'Toyota', category:'sedan', plate:'ABC-123-MC', price_per_day:3500, year:2018, location:'Sommerschield', provincia:'Maputo Cidade', cilindrada:'1.6',
    color:'Branco', transmission:'manual', fuel_type:'gasolina', seats:5, traction:'2wd', with_driver:0, description:'Toyota Corolla bem conservado, ideal para a cidade.'})}).then(r=>r.json());
  const b = await chromium.launch(); const p = await (await b.newContext({viewport:{width:1360,height:900}})).newPage();
  p.on('pageerror', e=>{ if(!/gis/.test(e.message)) errs.push(e.message); });
  await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
  await p.fill('#f_email','carlos.m@exemplo.co.mz'); await p.fill('#f_password','segredo123'); await p.click('#authSubmit'); await p.waitForSelector('#screen-app:not(.hidden)');
  await p.evaluate(()=>setView('vehicles')); await p.waitForSelector('#content tbody tr');
  console.log('1) aviso:', await txt(p, '#content .card.notice'));
  await p.click('#content tbody tr >> text=O que falta'); await p.waitForSelector('.publish-steps');
  console.log('2) passos:', await txt(p, '#pc_steps'));
  await p.screenshot({path:`${OUT}/publish-checklist.png`});
  await p.setInputFiles(`#ps_doc_${v.id}`, {name:'bi.png', mimeType:'image/png', buffer:png(9)}); await p.click(`#ps_send_${v.id}`); await p.waitForTimeout(1200);
  console.log('3) depois do BI:', (await txt(p, '#pc_steps')).slice(0, 160));
  await p.click('#pc_photos'); await p.waitForSelector('#ph_upload');
  await p.setInputFiles('#ph_files', [1,2,3].map(i=>({name:`f${i}.png`, mimeType:'image/png', buffer:png(i)}))); await p.click('#ph_upload'); await p.waitForTimeout(1500);
  console.log('4) depois das fotos:', await txt(p, '#publishSteps'));
  await p.click('#ph_close'); await p.waitForTimeout(800);
  console.log('5) aviso desapareceu:', !(await p.$('#content .card.notice')));
  const pub = await fetch(B+'/api/vehicles?public_only=1').then(r=>r.json());
  console.log('6) visível ao público:', pub.some(x=>x.plate==='ABC-123-MC'));
  await b.close(); console.log('ERROS JS:', errs.length ? errs : 'nenhum');
})().catch(e=>{ console.error('FALHOU', e.message); process.exit(1); });
