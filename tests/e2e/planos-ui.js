// Teste de interface (Playwright): modelo híbrido — particulares só percentagem, empresas mensalidade por frota +
// percentagem pequena (ou só percentagem, se escolherem), Parceiro Fundador e "O meu plano". Sem cobranças.
const { chromium } = require('playwright');
const OUT = process.env.E2E_OUT || require('path').join(__dirname, 'shots');
const B = process.env.E2E_BASE || 'http://localhost:5055';
const showMore = pg => pg.evaluate(() => document.querySelector('#sidebarNav .nav-more')?.classList.remove('collapsed'));
const errs = [];
let failed = 0;
const check = (ok, label) => { console.log(`${ok ? 'OK  ' : 'FALHA'} ${label}`); if (!ok) failed++; };
const txt = async (p, sel) => (await p.textContent(sel)).replace(/\s+/g, ' ').trim();
const COMPANY = { name: 'Helena Frotas', email: 'helena@frotasplanos.co.mz', password: 'segredo123', role: 'operador',
  phone: '+258 84 555 0072', city: 'Maputo', owner_type: 'company',
  company: { legal_name: 'Frotas Planos, Lda', nuit: '400765472', representative_name: 'Helena Frotas',
    representative_contact: '+258 84 555 0072', province: 'Maputo Cidade' } };

(async () => {
  const b = await chromium.launch();
  const mk = async (w = 1360, h = 900) => { const p = await (await b.newContext({ viewport: { width: w, height: h } })).newPage();
    p.on('pageerror', e => { if (!/gis/.test(e.message)) errs.push(e.message); }); p.on('dialog', x => x.accept()); return p; };
  const ownerLogin = async (p, email, pwd) => { await p.goto(B); await p.click('#landLoginBtn'); await p.click('#roleTabs .role-tab[data-role="operador"]');
    await p.fill('#f_email', email); await p.fill('#f_password', pwd); await p.click('#authSubmit'); await p.waitForSelector('#screen-app:not(.hidden)'); };

  // conta de empresa nova (registo pela API)
  const reg = await (await b.newContext()).request.post(B + '/api/auth/register', { data: COMPANY });
  check(reg.status() === 201, 'registo de uma conta de empresa');

  // Admin: planos no ecrã de faturação
  const a = await mk();
  await a.goto(B + '/admin'); await a.waitForSelector('#f_email');
  await a.fill('#f_email', 'admin@ridematch.co.mz'); await a.fill('#f_password', 'admin123'); await a.click('#authSubmit');
  await a.waitForSelector('#screen-app:not(.hidden)');
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="billing"]'); await a.waitForSelector('#plansAdmin table');
  const plans = await txt(a, '#plansAdmin');
  check(plans.includes('Básico') && plans.includes('por reserva concluída · sem mensalidade'), 'admin: Básico só com percentagem');
  check(plans.includes('Empresa') && plans.includes('Mensalidade por frota') && plans.includes('1–5 veículos'), 'admin: Empresa com mensalidade por escalões de frota');
  await a.click('#plansAdmin tr:has-text("Mensalidade por frota") >> text=Editar'); await a.waitForSelector('#pl_tiers_box');
  check(await a.$eval('#pl_tiers_box', e => !e.classList.contains('hidden')), 'admin: editor dos escalões visível para planos com mensalidade');
  const prices = await a.$$('.pl_tprice'); await prices[0].fill('1500'); await prices[1].fill('4000'); await prices[2].fill('9000');
  await a.fill('#pl_comm', '3'); await a.click('#pl_save');
  await a.waitForFunction(() => /1\s?500/.test(document.querySelector('#plansAdmin')?.textContent || ''));
  check(/MT 1\s?500\/mês/.test(await txt(a, '#plansAdmin')) && (await txt(a, '#plansAdmin')).includes('3% nas reservas da RideMatch'),
    'admin: escalões e percentagem do plano Empresa guardados');
  await a.screenshot({ path: `${OUT}/planos-admin.png`, fullPage: true });

  // Admin: lista de Donos — particular com muitos carros e Fundador na empresa
  await showMore(a); await a.click('#sidebarNav .navitem[data-view="operators"]'); await a.waitForSelector('#content tbody tr');
  check((await txt(a, '#content tr:has-text("operador@ridematch.co.mz")')).includes('Particular com 7 veículos'), 'admin: particular com 7 veículos assinalado');
  await a.click('#content tr:has-text("helena@frotasplanos.co.mz") >> text=Mudar'); await a.waitForSelector('#op_founder');
  check(await a.$eval('#op_plan', s => s.value) === 'profissional', 'admin: empresa começa no plano Empresa');
  await a.check('#op_founder'); await a.fill('#op_note', 'Primeira empresa parceira'); await a.click('#op_save');
  await a.waitForFunction(() => [...document.querySelectorAll('#content tbody tr')].some(r => r.textContent.includes('helena@') && r.textContent.includes('Fundador')));
  check(true, 'admin: empresa marcada como Parceiro Fundador');

  // Empresa: "O meu plano" (telemóvel) e escolher só percentagem
  const e = await mk(390, 844);
  await ownerLogin(e, COMPANY.email, COMPANY.password);
  await e.evaluate(() => setView('plan')); await e.waitForSelector('.plan-cards');
  const me = await txt(e, '#content');
  check(me.includes('Empresa') && me.includes('Parceiro Fundador') && /MT 1\s?500\/mês/.test(me) && me.includes('3% só nas reservas'),
    'empresa: plano Empresa com mensalidade do 1.º escalão + 3%');
  check(me.includes('sem qualquer cobrança') && me.includes('Escolher este plano'), 'empresa: aviso de validação e opção de mudar');
  check(!(await e.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), 'empresa (telemóvel): sem deslocamento horizontal');
  await e.screenshot({ path: `${OUT}/planos-empresa.png`, fullPage: true });
  await e.click('text=Escolher este plano'); await e.waitForFunction(() => document.querySelector('.plan-card.current')?.textContent.includes('Básico'));
  check((await txt(e, '.plan-card.current')).includes('por reserva concluída'), 'empresa: escolheu ficar só com a percentagem (Básico)');

  // Particular: só o Básico e aviso de muitos veículos
  const o = await mk(390, 844);
  await ownerLogin(o, 'operador@ridematch.co.mz', 'operador123');
  await o.evaluate(() => setView('plan')); await o.waitForSelector('.plan-cards');
  const pm = await txt(o, '#content');
  check((await o.$$('.plan-card')).length === 1 && pm.includes('por reserva concluída') && !pm.includes('/mês'), 'particular: só o Básico (percentagem, sem mensalidade)');
  check(pm.includes('Tem 7 veículos') && pm.includes('conta de empresa'), 'particular: aviso para passar a conta de empresa');
  await o.screenshot({ path: `${OUT}/planos-particular.png`, fullPage: true });

  await b.close();
  console.log('ERROS JS:', errs.length ? errs : 'nenhum');
  process.exit(failed || errs.length ? 1 : 0);
})().catch(e => { console.error('FALHOU', e.message); process.exit(1); });
