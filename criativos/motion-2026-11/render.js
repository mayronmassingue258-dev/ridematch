const { chromium } = require('playwright');
(async()=>{const b=await chromium.launch();const p=await b.newPage({viewport:{width:1080,height:1920}});
await p.goto('file://'+process.cwd()+'/motion.html');await p.waitForLoadState('networkidle');await p.evaluate(()=>document.fonts.ready);
const FPS=30,N=Math.round(36.4*FPS);
for(let i=0;i<N;i++){await p.evaluate(t=>render(t),i/FPS);await p.screenshot({path:`frames/f${String(i).padStart(4,'0')}.jpg`,type:'jpeg',quality:94});}
await b.close();})();
