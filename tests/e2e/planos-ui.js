// Teste de interface (Playwright): planos configuráveis, Parceiro Fundador e "O meu plano" — sem cobranças.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();

(async () => {
  const b = await chromium.launch();
  const mk = async (w = 1360, h = 900) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x => x.accept()); return p; };

  // Admin: planos no ecrã de faturação
  const a = await mk();
  await a.goto(B + '/admin'); await a.waitForSelector('#f_email');
  await a.fill('#f_email', 'admin@ridematch.co.mz'); await a.fill('#f_password', 'admin123'); await a.click('#authSubmit');
  await a.waitForSelector('#screen-app:not(.hidden)');
  await a.click('#sidebarNav .navitem[data-view="billing"]'); await a.waitForSelector('#plansAdmin table');
  const plans = await txt(a, '#plansAdmin');
  check(plans.includes('Básico') && plans.includes('Profissional') && plans.includes('A definir'), 'admin: planos Básico e Profissional (preço "a definir")');
  check(plans.includes('todos os Donos têm acesso a todas as funcionalidades'), 'admin: aplicação dos planos desligada na validação');
  await a.click('#plansAdmin tr:has-text("Profissional") >> text=Editar'); await a.waitForSelector('#pl_comm');
  await a.fill('#pl_comm', '8'); await a.fill('#pl_price', '2500'); await a.click('#pl_save');
  await a.waitForFunction(() => document.querySelector('#plansAdmin') && document.querySelector('#plansAdmin').textContent.includes('MT 2'));
  check((await txt(a, '#plansAdmin tr:has-text("Profissional")')).includes('8%'), 'admin: comissão do Profissional alterada para 8%');
  await a.screenshot({ path: `${OUT}/planos-admin.png`, fullPage: true });

  // Admin: Parceiro Fundador na lista de Donos
  await a.click('#sidebarNav .navitem[data-view="operators"]'); await a.waitForSelector('#content tbody tr');
  check((await txt(a, '#content thead')).includes('Plano'), 'admin: coluna "Plano" na lista de Donos');
  await a.click('#content tr:has-text("operador@ridematch.co.mz") >> text=Mudar'); await a.waitForSelector('#op_founder');
  await a.check('#op_founder');
  check(await a.$eval('#op_plan', s => s.value) === 'profissional', 'admin: marcar Fundador escolhe o Profissional');
  await a.fill('#op_note', 'Primeira empresa parceira'); await a.click('#op_save');
  await a.waitForFunction(() => document.querySelector('#content tbody') && document.querySelector('#content tbody').textContent.includes('Fundador'));
  check((await txt(a, '#content tr:has-text("operador@ridematch.co.mz")')).includes('Fundador'), 'admin: Dono aparece como Fundador');

  // Dono: "O meu plano"
  const o = await mk(390, 844);
  await o.goto(B); await o.click('#landLoginBtn'); await o.click('#roleTabs .role-tab[data-role="operador"]');
  await o.fill('#f_email', 'operador@ridematch.co.mz'); await o.fill('#f_password', 'operador123'); await o.click('#authSubmit');
  await o.waitForSelector('#screen-app:not(.hidden)');
  const nav = await o.$$eval('#sidebarNav .navitem', e => e.map(x => x.dataset.view));
  check(nav.includes('plan'), 'Dono: menu "O meu plano"');
  await o.evaluate(() => setView('plan')); await o.waitForSelector('.plan-cards');
  const me = await txt(o, '#content');
  check(me.includes('Profissional') && me.includes('Parceiro Fundador'), 'Dono: plano Profissional e selo de Parceiro Fundador');
  check(me.includes('sem mensalidade e sem comissões cobradas'), 'Dono: aviso da fase de validação (sem cobranças)');
  check(me.includes('MT 2 500,00/mês') || me.includes('/mês'), 'Dono: mensalidade futura indicada');
  const overflow = await o.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  check(!overflow, 'Dono (telemóvel): sem deslocamento horizontal da página');
  await o.screenshot({ path: `${OUT}/planos-dono.png`, fullPage: true });
  const notes = await o.evaluate(async () => (await api('/api/notifications')).items.map(n => n.message).join(' | '));
  check(notes.includes('Parceiros Fundadores'), 'Dono: notificação de boas-vindas aos Parceiros Fundadores');

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
