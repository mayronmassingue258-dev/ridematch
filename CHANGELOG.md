# Changelog

## Mudança para o Vercel e correção do "dia de hoje" (Janeiro 2027)

- O site passa a poder correr no **Vercel** (o Render suspendeu a conta). Fotos, documentos e assinaturas ficam
  guardados também na base de dados, porque o Vercel não tem disco permanente; o telemóvel reduz as fotos antes
  de as enviar (poupa dados e respeita o limite de ~4 MB por envio).
- **Corrigido:** entre a meia-noite e as 2h de Maputo o sistema ainda contava o dia anterior (levantamentos do dia,
  prazos, "Não compareceu", calendário). O servidor passa a usar a hora de Moçambique para o "dia de hoje".

## Fase H — Definições da empresa e equipa (Dezembro 2026)

- **Novo ecrã "Definições"** (menu "Mais" do Dono e do administrador da empresa):
  - **Logótipo** da empresa: aparece nas suas faturas e no contrato/documento da reserva em PDF. Fica guardado na base
    de dados (não se perde quando o servidor reinicia).
  - **Filiais** (ex: Aeroporto, Matola): cada carro e cada funcionário pode ficar ligado a uma filial. Em Veículos e
    em Finanças pode ver só uma filial. Desativar uma filial não apaga nada.
  - **Mensagens de WhatsApp**: a empresa escreve os seus textos (reserva confirmada, lembrete de devolução, atraso,
    agradecimento) com campos como {cliente}, {carro}, {devolucao}; pré-visualização ao escrever; erros de escrita
    num campo são apanhados antes de guardar. O botão WhatsApp das reservas passa a usar estes textos.
  - **Registo de atividade**: quem fez o quê na frota (Dono e funcionários), com filtro por pessoa — em linguagem
    simples, com matrículas e n.º de contrato, sem e-mails nem códigos internos.
- **Nova função "Mecânico"** na equipa: vê a frota, regista manutenções e danos e consulta o calendário. Não vê
  reservas, clientes, valores nem definições (o servidor recusa, testado). O gestor de frota também trata de danos.
- Outra empresa não vê nem altera filiais, logótipo, mensagens ou atividade de outra (testado).

## Fase G — Finanças: multas ligadas ao contrato, faltas e vendas por canal (Dezembro 2026)

- **Novo ecrã "Finanças"** (menu "Mais" do Dono): valor reservado, quanto a RideMatch trouxe, o que se perdeu em
  cancelamentos e faltas e **tudo o que está por receber** (taxas, valor em falta na devolução, multas e faturas,
  com os atrasados assinalados). **Vendas por canal** (RideMatch, balcão, telefone, WhatsApp, site, broker…) com
  reservas, dias, valor, média e taxa de perda; períodos rápidos ou à escolha; exportação CSV.
- **Multas ligadas ao contrato:** tipo (trânsito, estacionamento, portagem, combustível, limpeza, atraso, km a mais),
  data da infração — trânsito, estacionamento e portagens só são aceites se forem do período do aluguer —, n.º do auto
  e prazo de pagamento. O cliente vê o n.º do contrato e pode **contestar com motivo**; o Dono **mantém e responde** ou
  **anula** (com motivo) e **regista o pagamento** (dinheiro, M-Pesa, e-Mola, transferência ou descontada da caução,
  que tem de chegar). Tudo fica no histórico da reserva.
- **Faltas com taxa:** nas Tarifas, a percentagem que o cliente paga se não comparecer. Ao marcar "Não compareceu" a
  equipa vê a taxa e pode não a cobrar. Taxas de falta, de cancelamento e o valor em falta na devolução são marcados
  como recebidos ou perdoados (o cliente é avisado).
- Sem cobrança pela plataforma, o cliente já não vê "Pagar multa" (pagaria à RideMatch): paga ao Dono, que regista.
- Outra frota não vê nem mexe em nada disto (testado).

## Fase F — Tarifas e regras do aluguer (Dezembro 2026)

- **Novo ecrã "Tarifas"** (menu "Mais" do Dono): **épocas** (ex: +20 % no fim de ano, −10 % em fevereiro — para toda
  a frota ou um carro; o preço muda por noite dentro das datas), **extras** (cadeira de bebé, GPS, condutor adicional…,
  por dia ou por reserva, com quantidade) e **seguros** opcionais com **franquia**. Ligar e desligar sem apagar.
- **Regras do condutor e cancelamento:** idade mínima, anos de carta, horas de cancelamento grátis e a percentagem a
  pagar depois disso. O cliente vê as regras escritas tal como vão para o contrato.
- **Cliente:** a ficha do carro mostra extras, seguros, épocas e regras; no pedido escolhe extras e seguro e a
  estimativa é feita pelo servidor (a mesma conta da reserva, com a época). Sem motorista, indica a data de nascimento
  e da carta quando a frota o exige — fica guardado no perfil. Antes de cancelar vê se paga alguma coisa.
- **Balcão:** extras e seguro na nova reserva; a época aplica-se sozinha e um preço escrito à mão vale tal e qual.
- **Contrato e fatura:** o contrato ganha as "Condições da frota" (época, extras, seguro com franquia, regras); a
  fatura tem uma linha por extra e seguro. Extras somados no total devido, relatórios, rentabilidade, CSV e PDF.
- Mudar um preço ou desligar um extra não mexe nas reservas já feitas. Outra frota não vê nem altera nada disto (testado).

## Revisão geral — só fica o que funciona (Dezembro 2026)

- Robô de verificação: todos os ecrãs de cada perfil (cliente, Dono, gestor de frota, operador de reservas, motorista,
  Admin), no computador e no telemóvel, com clique em cada botão. Sem erros de JavaScript, sem falhas do servidor e sem
  textos estragados ("undefined", "NaN").
- Corrigido: o Painel mostrava ao operador de reservas um link para "Manutenção", a que não tem acesso. Um ecrã sem
  permissão já não abre, mesmo por um link.
- Retirado enquanto a cobrança pela plataforma não estiver ativa (os dados ficam guardados): **Cupões** (o desconto
  sairia do bolso do Dono e o limite de utilizações não contava — o servidor também os ignora), **Pagamentos** e
  **Levantamentos** do Admin (ficavam sempre vazios) e **Saldo RideMatch** do Dono (só dizia "ainda não ativo").
- Página Veículos arrumada: Ficha, estado e um menu "Mais ⋯" (editar, fotos, datas, documentos, inspeções, GPS) em
  vez de oito botões empilhados.

## Fase E — Clientes (Dezembro 2026)

- **Novo ecrã "Clientes"** (no menu principal do Dono): quem já alugou na frota, com alugueres concluídos, faltas,
  cancelamentos, valor reservado e última reserva; pesquisa e filtros (frequentes, de empresas, lista negra).
  O contacto só aparece depois de haver uma reserva confirmada, como nas reservas.
- **Ficha do cliente:** historial na frota, danos, avaliação na RideMatch e **notas da equipa** (com autor e data;
  só quem escreveu ou o responsável apaga). Abre-se também a partir do nome na lista de reservas.
- **Frequente (VIP)** e **lista negra** com motivo obrigatório: o cliente na lista negra deixa de conseguir pedir
  carros dessa frota (vê só "não está a aceitar pedidos", sem o motivo) e a equipa é avisada se tentar fazer-lhe uma
  reserva ao balcão. As reservas existentes não são canceladas sozinhas. Fica registado quem decidiu e quando.
- **Empresas clientes (B2B):** NUIT, morada, contacto, **desconto combinado** e **prazo de pagamento**. Os condutores
  ficam ligados à empresa; na nova reserva a empresa e o preço com desconto aparecem sozinhos; a **fatura sai em
  nome da empresa** com o prazo combinado; extrato com condutores, reservas e valor por receber.
- **Privacidade:** notas, marcas e empresas clientes são só da frota que as criou — nem o cliente nem outras empresas
  as veem (testado). Carros inativos deixaram de aparecer na nova reserva e na troca de carro.

## Fase D — Frota (Dezembro 2026)

- **Ficha do veículo** (Veículos → Ficha): fotos, km, estado, planos e histórico de manutenção, danos com fotos,
  documentos e validade, datas bloqueadas, últimas reservas e — para quem vê as finanças — faturado no ano,
  despesas, resultado estimado e dias alugado. Atalhos para registar dano, manutenção, bloquear, editar e inativar.
- **Estado "Inativo"** (vendido, avariado, sem documentos…): o carro some do site, não se aluga no balcão e não conta
  para a mensalidade; o histórico fica guardado e pode ser reativado. Não se inativa um carro com reservas por cumprir.
- **Danos:** registar à mão (zona, gravidade, fotos, reserva e valor cobrado ao cliente) e acompanhar a reparação
  (por reparar → em reparação → reparado, com custo, que pode ir direto para as despesas do carro). Ao **entregar o
  carro**, a vistoria mostra os danos que ele já tem, para não serem atribuídos ao cliente seguinte.
- **Planos de manutenção:** "a cada X km ou Y meses, o que chegar primeiro" (sugestões prontas: óleo, revisão,
  pneus, travões, seguro, inspeção), para um ou vários carros de uma vez. A RideMatch calcula a próxima e **avisa
  a equipa** 30 dias ou 1 000 km antes e quando passa do prazo. "Já fiz" regista a manutenção e recomeça a contagem.
- **Calendário:** tocar num dia livre bloqueia o carro (oficina, uso pessoal…); tocar num dia bloqueado desbloqueia.
- **Segurança:** tudo validado no servidor; nenhuma empresa vê ou altera a frota, danos ou planos de outra (testado).

## Fase C — Faturas (Dezembro 2026)

Sem gateway de pagamentos: as faturas dizem **para onde** pagar e o dinheiro vai diretamente para quem fatura.

- **Dono → cliente:** em Reservas → Mais ⋯ → **Emitir fatura**. As linhas vêm preenchidas (dias de aluguer, desconto,
  motorista, entrega e os extras do fecho no balcão) e podem ser editadas; a caução não entra. A fatura leva os
  **dados de pagamento do Dono** (M-Pesa, e-Mola, banco), NUIT, IVA (sem / incluído / a acrescer, 16% por defeito)
  e prazo. PDF profissional e botão para **enviar por WhatsApp** com o total e onde pagar.
- **Novo ecrã "Faturas"** (em Mais): por receber, em atraso, pedidos de fatura dos clientes, filtros; **Recebi**
  (M-Pesa, e-Mola, banco, numerário, POS) e **Anular** com motivo. Uma fatura paga não se anula; emitida não se edita.
- **Cliente:** **Pedir fatura** (em nome da empresa, com NUIT) e **descarregar o PDF** em Minhas reservas.
- **RideMatch → empresas:** recibo automático de cada carregamento de saldo confirmado; **faturas de mensalidade**
  por escalão da frota, emitidas pelo Admin (só com a faturação ativa); a empresa paga nas contas da RideMatch,
  regista a referência em "Já paguei" e o **Admin confirma** no extrato.
- **Segurança:** números seguidos sem duplicados mesmo com pedidos simultâneos; a fatura guarda uma fotografia dos
  dados (mudar o perfil não altera faturas antigas); só o responsável da conta muda os dados de pagamento; nenhuma
  empresa ou cliente vê faturas de outros (testado). Nova permissão de equipa "faturas" (gestor de frota e operador
  de reservas incluídos; motorista não).

## Roteiro de mensagens comemorativas (Dezembro 2026)

- **Desligado** a pedido: a lista de datas está vazia (o mecanismo fica pronto para voltar a usar).

- Legendas de felicitação que aparecem **sozinhas** na altura certa, sem ser preciso mexer no site: por cima do título
  da página inicial e numa faixa no topo do ecrã de veículos (o cliente pode fechar; não volta a aparecer nesse período).
- Roteiro: Ano Novo com o ano que começa (27 dez – 3 jan), Dia dos Heróis (3 fev), Dia da Mulher
  Moçambicana (7 abr), Dia do Trabalhador (1 mai), Independência (25 jun), Dia da Vitória (7 set), Forças Armadas
  (25 set) e Dia da Paz (4 out). Fora destas datas não aparece nada. Lista editável em `FESTIVE_SCHEDULE`.

## Página inicial com fotografia de fundo (Dezembro 2026)

- Título da página inicial sobre uma fotografia real (cliente à janela de um carro): no computador a foto ocupa o lado
  direito e funde-se num fundo azul-escuro onde fica o texto em branco; no telemóvel a foto fica em cima (cara visível)
  e o texto por baixo. Versões leves da foto (~100 KB no telemóvel, ~175 KB no computador).
- Barra do topo da página inicial sempre sólida (legível por cima da foto).

## Simplificação para o lançamento (Dezembro 2026)

- **Menu do Dono mais simples:** Painel, Veículos, Reservas e Calendário à vista; o resto (rentabilidade, IA,
  manutenção, multas, mensagens, equipa, saldo, plano…) num grupo **"Mais"** que abre sozinho quando se está num
  desses ecrãs e se lembra se ficou aberto.
- **Reservas sem excesso de botões:** à vista só a ação do momento (Confirmar/Recusar, Entregar carro, Receber carro)
  e o WhatsApp; o resto num menu **"Mais ⋯"** (ações perigosas a vermelho). Motoristas da equipa mantêm tudo à vista.
- **Cliente no telemóvel:** navegação **em baixo**, com ícones, como numa app; topo numa só linha.
- O aviso "Instalar a app" fica acima da barra e desaparece sozinho; secções da página inicial nunca ficam invisíveis.
- Ecrãs vazios de reservas dizem o que fazer a seguir, com botão.

## WhatsApp simples — mensagens prontas (Dezembro 2026)

- Botão **WhatsApp** que abre a conversa no telemóvel/computador com a mensagem já escrita (sem custos, sem API):
  - **Dono → cliente**, em cada reserva e no painel de hoje: confirmação e lembrete do levantamento (data, hora,
    local, "traga o BI e a carta"), lembrete da devolução, aviso de atraso e agradecimento com pedido de avaliação.
  - **Cliente → Dono**, em "Minhas reservas": "WhatsApp do Dono" com o número da reserva.
- O contacto só aparece **depois de a reserva estar confirmada** (dos dois lados), para o negócio não sair da
  plataforma antes de tempo. O envio automático (API do WhatsApp Business, paga) fica para mais tarde.

## Preparação para o lançamento — desempenho e segurança (Dezembro 2026)

- **Fotos reduzidas ao enviar:** cada foto fica com uma versão até 1600 px (ficha do carro) e uma miniatura de 640 px
  (cartões), em JPEG progressivo — uma foto de telemóvel de 4 MB passa a ~200–300 KB (e ~40 KB nos cartões).
  As fotos das vistorias também são reduzidas. A deteção de fotos repetidas usa a impressão digital do original.
- **Contacto do cliente protegido:** num pedido vindo da RideMatch, o Dono só vê o telefone e o email do cliente
  depois de o confirmar (também no contrato) — reduz o risco de levar o negócio para fora da plataforma.
- **Assinaturas em pasta privada:** a assinatura do cliente deixa de ficar numa pasta pública; só é lida para gerar o
  PDF da reserva.
- **Bibliotecas atualizadas** com correções de segurança: PyJWT 2.15.1 (tokens de sessão) e Werkzeug 3.1.9.
  Pillow (fotos) passa a estar declarada explicitamente.
- **Teste de carga** (gunicorn como no Render, 4 CPU): 200 utilizadores em simultâneo sem pausas, ~950 pedidos/s,
  0 erros, 95% das respostas abaixo de 0,4 s.

## Saldo pré-pago RideMatch — comissão sem gateway de pagamentos (Dezembro 2026)

- **Como funciona:** o Dono transfere (M-Pesa, e-Mola ou banco) para as contas da RideMatch e regista a referência;
  um Admin confirma no extrato e o valor entra no saldo; quando uma reserva **vinda da RideMatch** é concluída, a
  comissão do plano sai do saldo. Saldo baixo → aviso; saldo esgotado → os carros deixam de aparecer e de receber
  pedidos **novos** pela RideMatch até carregar (reservas já feitas e a gestão da frota continuam).
- **Só paga o que a RideMatch trouxe:** reservas online e, durante 1 ano, reservas diretas (balcão/telefone/WhatsApp)
  de um cliente que chegou pela RideMatch. Clientes próprios do Dono não pagam comissão.
- **Segurança:** o saldo é sempre a soma de um livro de movimentos que só cresce (nunca um número editável);
  carregamentos só contam depois de confirmados por um Admin; a mesma referência não pode ser usada duas vezes;
  cada reserva só gera uma comissão (garantido pela base de dados); bónus e ajustes do Admin exigem motivo e ficam
  no registo de auditoria; reservas já pagas pela plataforma não voltam a pagar.
- **Desligado por defeito:** só atua com a faturação **ativa** (que exige autorização no servidor) **e** o saldo
  pré-pago ligado pelo Admin. Até lá, o Dono vê apenas a explicação de como vai funcionar.
- Admin: dados de pagamento da RideMatch, aviso de saldo baixo, carregamentos por confirmar/rejeitar e, na lista de
  Donos, botão "Saldo" para ver o histórico e lançar bónus/ajustes.

**Base de dados (aditiva):** tabelas `credit_ledger` e `credit_topups`; chaves `prepaid_credit`,
`ridematch_payment_details` e `credit_low_balance` em `app_meta`.

## Fotos dos carros — galeria deslizável (Dezembro 2026)

- Cartões dos carros com foto maior (4:3) que ocupa todo o topo e **desliza com o dedo** para ver as outras fotos
  (até 8), com pontos indicadores e setas no computador.
- Ficha do carro com **galeria grande** (deslizar natural, contador "2/6", miniaturas) e **ecrã inteiro** ao tocar
  numa foto (deslizar, setas do teclado, Esc para fechar). Sem bibliotecas externas: o deslizar é o do próprio
  telemóvel, rápido e suave.

## Entrega e devolução ao balcão — fase B (Dezembro 2026)

- **Entregar carro (check-out):** documentos do condutor conferidos (BI/passaporte, carta e validade — carta que
  caduca antes do fim do aluguer é recusada), vistoria (km, combustível em botões grandes, acessórios, danos, fotos
  pela câmara), **assinatura do contrato no ecrã** com o dedo e **caução recebida** (valor, forma e referência).
- **Receber carro (check-in):** vistoria de devolução comparada com a entrega e **extras calculados sozinhos** —
  atraso (com tolerância), km a mais (km incluídos por dia), combustível em falta (por 1/4 de depósito), danos e
  outros extras; **acerto da caução** (retida / a devolver / valor ainda em falta) e **fecho do contrato**.
- **Regras de devolução** por frota (tolerância, km por dia, preço por km, preço por 1/4 de depósito), ajustáveis em
  cada devolução e guardáveis como padrão.
- Os **danos** ficam registados no carro e no cliente responsável; o PDF da reserva passa a incluir a assinatura e o
  fecho do contrato.
- Botões "Entregar" e "Receber" no painel de hoje e nas reservas; desenhado para tablet e telemóvel.

**Base de dados (aditiva):** colunas de entrega/devolução em `bookings`; tabelas `damages` e `owner_settings`.

## Operação diária de Rent-a-Car — fase A (Dezembro 2026)

**Painel "o que tenho hoje?"**
- Devoluções **atrasadas** em destaque (dias de atraso, ou hora de devolução já passada).
- Levantamentos e devoluções de **hoje e amanhã**, com hora, cliente, telefone (toque para ligar) e carro.
- Levantamentos que não aconteceram (data passada sem iniciar a viagem), com botão "Não compareceu".
- **Carros disponíveis agora por categoria**; indicadores rápidos: **ocupação da semana** e **receita do mês**.

**Reservas**
- Filtros por estado (pendente, confirmada, em curso, concluída, cancelada, **não compareceu**) e por **origem**.
- **Nova reserva** feita pela equipa (balcão, telefone, WhatsApp, site/widget, broker): fica logo confirmada,
  com horas de levantamento/devolução, preço por dia e caução editáveis e notas internas. O cliente pode ser um já
  conhecido desta frota (pesquisa por nome/telefone) ou novo, mesmo sem email nem conta na RideMatch.
- **Trocar o carro** atribuído (mantém o valor combinado ou recalcula), **alterar datas** (prolongar/encurtar com o
  mesmo preço por dia), **no-show** (liberta o carro) e valor a devolver ao cancelar.
- **Origem** de cada reserva (as feitas na plataforma ficam "online") e **histórico** de alterações por reserva.
- Tudo protegido pelo bloqueio por veículo: duas pessoas nunca ficam com o mesmo carro nas mesmas datas.

**Base de dados (aditiva):** colunas `bookings.source`, `pickup_time`, `return_time`, `created_by`, `internal_notes`,
`refund_amount`, `no_show_at`; `users.created_by_owner`; novo estado `no_show`; tabela `booking_events`.

## Preparação para o lançamento (Novembro 2026)

- **Reservas em simultâneo:** bloqueio por veículo na base de dados (PostgreSQL) à volta de "verificar datas →
  gravar" — em reservas, mudança de datas, confirmação pelo Dono e bloqueios de datas. Se duas pessoas pedirem o
  mesmo carro para as mesmas datas ao mesmo tempo, só uma fica com ele; a outra recebe "já está reservado".
  Também evita que dois membros da equipa confirmem o mesmo pedido em duplicado.
- **Telemóvel:** as tabelas (veículos, reservas, Donos, clientes, pagamentos…) passam a cartões legíveis;
  os botões Mês/Semana/Dia do calendário deixaram de ficar cortados.
- **Textos coerentes com a fase sem cobranças:** página inicial, Reservas e Multas já não prometem pagamento pela
  plataforma enquanto a faturação estiver desligada (os textos antigos voltam sozinhos quando for ativada).
- Plurais corretos ("1 reserva", "1 Dono registado").
- Revisão de todos os ecrãs dos três perfis (80 ecrãs, computador e telemóvel): sem erros de JavaScript, sem
  erros do servidor e sem páginas mais largas do que o ecrã.

## Modelo comercial híbrido: particulares por percentagem, empresas por mensalidade (Novembro 2026)

- **Particulares:** só percentagem por reserva concluída (plano Básico), sem mensalidade.
- **Empresas:** plano **Empresa** (antigo "Profissional") — mensalidade conforme o tamanho da frota (escalões
  configuráveis: por defeito 1–5, 6–20 e 21+ veículos, preços "a definir") + uma percentagem pequena só nas
  reservas que vêm da RideMatch (4% por defeito, se ainda não estava definida).
- **Uma empresa pequena pode escolher** ficar só com a percentagem (Básico), em "O meu plano". Um particular não
  pode ter o plano de empresas.
- **Particular com muitos veículos** (mais de 4, configurável) é assinalado na lista de Donos e vê um aviso para
  passar a conta de empresa — nada é bloqueado.
- Contas de empresa sem plano escolhido passam a usar o plano Empresa por defeito.
- Continua tudo **sem cobranças** na fase de validação.

**Base de dados (aditiva):** colunas `plans.billing_model`, `plans.audience`, `plans.price_tiers`; chaves
`plans_hybrid_model` e `particular_max_vehicles` em `app_meta`. A coluna antiga `plans.monthly_price` fica, sem uso.
Textos e nomes dos planos só são atualizados se o Admin não os tiver alterado.

## Correção — diagnóstico da RideMatch AI (Novembro 2026)

- Admin → *Faturação e planos*: botão **"Testar ligação"** e a **última falha** da IA com o motivo explicado
  (chave inválida, API não ativada, limite gratuito atingido, modelo indisponível…), sem nunca mostrar a chave.
- Se o modelo do Gemini configurado deixar de existir, a plataforma tenta automaticamente outro modelo Flash.
- Ligação ao Gemini por IPv4 primeiro (6 s por endereço) e diagnóstico por etapa: o teste diz se falhou o DNS, a
  ligação ou a resposta da Google, em vez de apenas "demorou demasiado".
- O resumo da semana deixou de juntar o número de reservas e o valor sem vírgula.
- Base de dados (aditiva): coluna `ai_usage.error`.

## Experiência avançada (Novembro 2026)

- **Documento da reserva em PDF:** contrato aceite + inspeções de entrega e devolução (com fotos) + comparação
  (km percorridos, combustível, acessórios em falta). Disponível para o cliente, o Dono e o Admin, no ecrã do
  contrato. A nota sobre a validade jurídica vai no documento — gerar um PDF não lhe dá validade por si só.
- **Histórico de inspeções por veículo** (todas as reservas): km, combustível, danos, fotos e resposta do cliente.
- **Ajuda na publicação:** botão "✨ Escrever com IA" no formulário do veículo — descrição criada só com os dados
  preenchidos (Gemini/Claude; sem IA, uma descrição base), sugestão de categoria e dicas do que falta.
  Usa a quota de IA do plano.
- **Importação de veículos por CSV** (modelo descarregável, cabeçalhos em português): verifica todas as linhas
  antes de criar, mostra o erro por coluna e os valores aceites; os veículos importados ficam por publicar até
  terem fotos.

## RideMatch AI — assistente de gestão (Novembro 2026)

- Novo menu **RideMatch AI** para o Dono: resumo da semana, **recomendações de preço** (mediana de veículos
  semelhantes publicados + ocupação dos últimos 30 dias, com botão "Aplicar") e **perguntas** sobre a frota.
- O backend calcula todos os números; a IA só explica e recomenda, com instruções para nunca inventar valores.
  A IA recebe apenas os dados da frota de quem pergunta, sem dados pessoais de clientes.
- **Camada de fornecedores** (`services/ai_provider.py`): **Google Gemini** (por defeito, nível gratuito) ou
  Claude, escolhidos por variáveis de ambiente. A pesquisa por texto do SmartMatch também passa a usar o Gemini.
- Sem chave, sem quota ou com falha do fornecedor, o assistente responde com os indicadores calculados pelo sistema.
- Limites de IA por plano (Básico 5/dia, Profissional 30/dia, configuráveis) e registo de uso; o Admin vê pedidos,
  tokens e falhas em *Faturação e planos*.

## Planos e arquitetura comercial (Novembro 2026)

Tudo preparado para a monetização futura, **sem cobrar nada e sem bloquear nenhuma funcionalidade** na fase de
validação.

- **Planos configuráveis** no Admin (*Faturação e planos*): Básico e Profissional criados por defeito, e
  possibilidade de criar outros. Cada plano tem mensalidade futura (por defeito "a definir"), comissão futura,
  funcionalidades incluídas, limites de IA por dia e por mês e limite de veículos. Nenhum preço fica fixo no código.
- **Parceiros Fundadores:** o Admin marca um Dono como Fundador (passa ao Profissional sem custo), com nota e
  histórico; o Dono recebe uma notificação. Nova coluna "Plano" na lista de Donos.
- **"O meu plano"** para o Dono: plano atual, selo de Fundador, uso da RideMatch AI e comparação dos planos, com o
  aviso claro de que nada é cobrado na fase de validação.
- **Comissão por plano:** as estimativas usam a comissão individual do Dono, senão a do plano, senão a geral.
- **Aplicação dos planos** (funcionalidades e limite de veículos por plano) só pode ser ligada com a faturação
  **ativa**; desligar a faturação desliga-a automaticamente. Até lá, todos têm acesso a tudo.
- **Limites de IA por plano** e registo de utilização por Dono (`ai_usage`), prontos para a RideMatch AI.

**Base de dados (aditiva):** tabelas `plans`, `plan_changes`, `ai_usage`; colunas de plano em `users`
(ver DATABASE.md). Nenhum dado existente é alterado: todos os Donos começam no Básico.

## Gestão empresarial (Novembro 2026)

**Calendário da frota**
- Vistas **mês, semana e dia**. A semana mostra levantamentos e devoluções por veículo; o dia lista os
  levantamentos, devoluções e veículos livres, com o cliente e o contacto.
- **Conflitos** detetados no servidor: reservas sobrepostas, reserva em dias bloqueados e veículo em manutenção
  com reserva ativa — aparecem como aviso no topo do calendário.

**Painel com indicadores reais**
- Ocupação dos últimos 30 dias (com a tendência face aos 30 dias anteriores), receita registada/bruta,
  disponíveis hoje e em viagem, pedidos à espera.
- **Alertas** calculados com dados reais: pedidos à espera há horas, veículo parado há 14+ dias, queda de
  ocupação, cancelamentos pelo Dono ou pelos clientes, avaliações negativas sem resposta, documentos a expirar e
  manutenção nos próximos 7 dias — cada um com um botão para resolver.

**Relatórios em PDF**
- "Relatório PDF" (rentabilidade) e "Reservas (PDF)" na página de rentabilidade, com os mesmos números do ecrã
  e do CSV. A comissão aparece como estimativa enquanto a faturação estiver desligada.

**Técnico:** novos `services/alerts.py` e `services/reports_pdf.py`; dependência `reportlab`; endpoints
`/api/owner/alerts`, `/api/owner/reports/profitability.pdf` e `/bookings.pdf` com permissões verificadas no
servidor (cada empresa só vê os seus dados). Sem alterações à base de dados.

## Fase de validação — sem cobranças e selo real (Novembro 2026)

**Faturação global (desligada por defeito)**
- Novo estado global da faturação (`app_meta.billing_status`: não ativada / preparada / ativa / suspensa),
  gerido no Admin em *Faturação e planos*. Ativar cobranças exige `BILLING_ACTIVATION_ALLOWED=1` no servidor e a
  frase de confirmação — configurar a PaySuite ou um modo de pagamento não ativa nada sozinho.
- Com a faturação desligada: todas as reservas são pedidos que o Dono **confirma**; o cliente combina o pagamento
  e a caução **diretamente com o Dono**; os pagamentos pela plataforma são recusados; "A minha carteira" e
  "Pagamentos" saem do menu do Dono; o painel mostra "receita registada"; a rentabilidade e o CSV mostram a
  comissão apenas como **estimativa (não cobrada)**, separada da comissão cobrada.
- Reservas antigas à espera de pagamento podem ser confirmadas pelo Dono.

**Selo de identidade**
- "Dono/Empresa verificada" só aparece depois de um Admin confirmar a identidade (botão "Dar selo" ou aprovação
  do BI / registo da empresa). O registo completo continua a permitir publicar. Nova coluna "Selo" no Admin.
- Migração: o selo mantém-se apenas para quem já tinha uma verificação feita por um Admin.

**Outros**
- A lista de Donos do Admin deixou de devolver campos internos de recuperação de senha.
- Testes de ponta a ponta e de interface passam a estar no repositório (`tests/e2e/`, ver o README).

**Base de dados (aditiva):** colunas `users.identity_verified_at` e `users.identity_verified_by`; chave
`billing_status` em `app_meta`.

## Logótipo novo (Novembro 2026)

- Logótipo RideMatch no cabeçalho, ecrã de entrada, menu, topo do cliente e rodapé, com versão própria para o
  modo escuro e só o ícone em ecrãs estreitos (`static/brand/`).
- Ícones da app instalada (PWA), favicon e ícone do iPhone gerados a partir do novo ícone.

## PWA — instalar a RideMatch no telemóvel (Novembro 2026)

- A RideMatch pode ser instalada no ecrã inicial (Android: "Instalar aplicação"; iPhone: Safari → Partilhar →
  "Adicionar ao ecrã principal"); abre em ecrã inteiro com o ícone da RideMatch.
- Botão "Instalar app" no topo e aviso discreto no canto (pode ser fechado); instruções próprias para iPhone.
- Service worker seguro: a interface vem sempre da rede (sem versões antigas presas), nunca guarda dados da API;
  sem internet mostra uma página "Sem ligação".
- Ficheiros: `static/manifest.webmanifest`, `static/sw.js`, `static/offline.html`, `static/icons/`.

## GPS — teste de ligação e diagnóstico do telemóvel (Novembro 2026)

- A janela de configuração do telemóvel gera o endereço de teste (`/api/gps/osmand?id=…&teste=1`, não grava posições),
  tem o botão "Testar agora" e mostra o estado ao vivo: à espera da app, contacto sem posição GPS, ou ligado.
- `GET /api/gps/devices/<id>/diagnostics`: últimos contactos recebidos (sem coordenadas); o Admin vê também tentativas
  com identificadores desconhecidos. Cada contacto fica registado nos logs do servidor (identificador mascarado).
- Aviso quando o endereço configurado (`PUBLIC_BASE_URL`) não corresponde ao site aberto.
- Base de dados: colunas `gps_devices.last_contact_at` e `last_contact_note` (migração aditiva).

## GPS — telemóvel no carro como rastreador (Novembro 2026)

- Suporte à app gratuita **Traccar Client** (Android/iOS) sem servidor Traccar: `GET/POST /api/gps/osmand`
  (protocolo OsmAnd, com parâmetros ou JSON). Envia a posição em segundo plano, com o ecrã desligado.
- Em Localização → Dispositivos GPS, "Telemóvel no carro" gera um identificador aleatório (funciona como chave) e
  mostra os passos para configurar a app; dispositivos desativados deixam de ser aceites.
- "Partilhar GPS" no browser mantém o ecrã ligado enquanto partilha (Wake Lock).

## Correção — mapa vazio (Novembro 2026)

- O mapa (OpenStreetMap) ficava vazio/cinzento: o site não enviava a origem nos pedidos de mapa
  (`Referrer-Policy: same-origin`) e as regras do OpenStreetMap bloqueiam pedidos sem ela. Passa a
  `strict-origin-when-cross-origin` (só o endereço do site, nunca a página) e usa `tile.openstreetmap.org`.
- O mapa ajusta-se ao tamanho do ecrã; mensagem clara quando o mapa não carrega ou ainda não há posições.
- Aviso de "posição aproximada" quando a precisão é fraca (partilha a partir de um computador ou com o GPS desligado).

## Correção — veículos registados que não apareciam (Novembro 2026)

- Painel "O que falta" em Veículos e no ecrã de fotos: passos para o anúncio aparecer (3 fotos reais, foto do BI /
  registo da empresa, cadastro), com envio do documento ali mesmo; aviso no topo de Veículos.
- Notificação ao Dono com o motivo quando regista um veículo que ainda não pode ser publicado, e quando o anúncio
  fica em revisão pela equipa.
- O Admin deixa de poder "aprovar" um veículo sem fotos (ficava aprovado mas invisível, sem aviso).
- `GET /api/vehicles/<id>/publish-status`.

## RideMatch 2.0 — Fase 5: GPS (Novembro 2026)

**Novo**
- Histórico de posições, com filtro de pontos repetidos e retenção configurável.
- Dispositivos GPS associados a veículos (IMEI / Identifier do Traccar), com estado online/offline.
- Entrada de posições do Traccar (`POST /api/integrations/traccar/positions`, protegida por segredo partilhado).
- Zonas circulares com alertas de entrada/saída para a equipa e histórico de alertas.
- Trajeto por período no mapa, com distância, duração e velocidade máxima a partir dos pontos reais.
- Ecrã Localização renovado (mapa da frota, sinal atrasado, dispositivos, zonas, alertas; instruções Traccar no Admin).
- O cliente vê o percurso da sua viagem no mapa da reserva.

**Correções**
- A posição enviada pelo telemóvel passa a ser validada (antes aceitava qualquer valor).

**Base de dados (migração automática, só aditiva):** tabelas `gps_devices`, `gps_positions`, `geofences`,
`geofence_states`, `geofence_events`. A última posição continua em `vehicles.lat/lng`.

**Testes:** +7 de lógica GPS e +7 de integração (Traccar, zonas, trajetos, privacidade, retenção).

## RideMatch 2.0 — Fase 4: SmartMatch com pedido escrito (Novembro 2026)

**Novo**
- Caixa "Descreva o que precisa" no SmartMatch: o pedido em português é convertido em critérios, mostrados
  em "Entendi: …" com os pressupostos assumidos, e a pesquisa corre com o mesmo motor de regras.
- Interpretador por regras em português (sempre ativo): números por extenso, datas relativas e intervalos,
  fim de semana, cidades → província, origem/destino, motorista, malas, toneladas/kg, 4x4, orçamento por dia.
- IA opcional (API da Anthropic) com saída JSON estruturada, fallback automático do modelo em caso de recusa,
  limites de uso por IP e por dia, e regresso às regras em qualquer falha.
- `GET /api/config` indica `ai_enabled`; `POST /api/smartmatch/interpret` (aberto a visitantes).

**Dependências:** `anthropic==2.8.0` (só é usada com `ANTHROPIC_API_KEY`).

**Base de dados:** sem alterações (apenas novos valores em `smartmatch_requests.source`).

**Testes:** +12 do interpretador (sem rede, IA simulada) e +2 de integração.

## RideMatch 2.0 — Fase 3: RideMatch Trust (Novembro 2026)

**Novo**
- Documentos do veículo (livrete, seguro, inspeção periódica) com validade, verificados um a um pelo Admin
  numa fila de verificação; motivo de rejeição visível para o Dono.
- Selos públicos no anúncio (Dono/Empresa verificada, Matrícula confirmada, Seguro válido, Inspeção em dia)
  que desaparecem quando a validade passa; avisos ao Dono 30 dias antes e no dia.
- Reputação do Dono e do cliente calculada só com dados reais (sem percentagens abaixo de 3 casos).
- Avaliações com "Reserva verificada", nome abreviado, resposta pública do Dono; avaliação do cliente pelo Dono.
- Contestações (verificação, documento, avaliação, avaliação de cliente, caução retida) decididas pelo Admin.
- Inspeções com acessórios e danos; o cliente confirma ou contesta cada inspeção.
- Contrato digital: aceite obrigatório ao reservar, modelo configurável e versionado no Admin, resumo da
  operação (km, combustível, acessórios em falta) e impressão/PDF.

**Correções**
- O menu "Avaliações" do Dono e do Admin não abria (ficava em "A carregar…"): agora tem ecrã próprio.
- As avaliações públicas deixaram de mostrar o nome completo do cliente.
- O perfil do Dono deixou de devolver campos internos de recuperação de senha.
- Ver documentos no Admin passa a enviar a chave da página de administração.

**Mudança de comportamento:** criar uma reserva pela API exige `accept_contract: true`.

**Base de dados (migração automática, só aditiva):** tabelas `appeals`, `customer_reviews`, `contract_templates`;
novas colunas em `documents`, `reviews`, `inspections` e `bookings` (ver DATABASE.md). As avaliações existentes
ficam "publicada"; as reservas antigas mostram o contrato como "anterior ao contrato digital".

**Testes:** +8 de integração (`tests/test_trust_api.py`).

## RideMatch 2.0 — Fase 2B: RideMatch Business (Novembro 2026)

**Novo**
- Equipas para Donos do tipo empresa: menu *Equipa* para criar funcionários (senha temporária),
  mudar a função e suspender/reativar o acesso.
- Funções com permissões verificadas no servidor: Administrador da empresa, Gestor de frota,
  Operador de reservas e Motorista. O menu e os botões adaptam-se à função.
- Atribuição de motoristas às reservas com motorista (sem sobreposição de viagens; o motorista é notificado).
- Vista "As minhas viagens" para motoristas: só as viagens que lhe foram atribuídas, com inspeções, chat e GPS
  do veículo dessa viagem.
- A equipa recebe as notificações de novas reservas, cancelamentos e mensagens dos clientes.

**Segurança**
- Todas as rotas de Dono passaram a usar a frota da empresa (`fleet_owner_id`) e uma regra de permissão por
  endpoint; o servidor não arranca se faltar uma regra.
- Os funcionários não aparecem na lista de Donos do administrador; o motorista não vê pagamentos,
  comprovativos, receitas nem a carteira.

**Base de dados (migração automática, só aditiva):** tabela `business_members`; coluna `bookings.assigned_driver_id`.

**Testes:** +10 de integração (funções, permissões, motoristas, suspensão, isolamento entre empresas).

## RideMatch 2.0 — Fase 2A: RideMatch Owner (Novembro 2026)

**Novo**
- Painel do Dono (primeiro ecrã): disponíveis hoje, em viagem, pedidos por responder, levantamentos e
  devoluções da semana, manutenções previstas, recebido no mês.
- Modo de reserva por veículo: "Reserva imediata" ou "Aprovo cada pedido" (aceitar/recusar com mensagem;
  pagamento só depois de aceite; pedidos sem resposta caducam em 24 h).
- Bloqueio de datas por veículo, respeitado na pesquisa, SmartMatch, reservas e calendários.
- Inspeções de entrega/devolução na interface (km, combustível, danos, fotos), visíveis para o cliente.
- Rentabilidade por veículo (utilização, receita, comissão, líquido, despesas, resultado estimado),
  registo de despesas e exportação CSV de reservas e rentabilidade.
- Calendário de ocupação com pedidos pendentes e dias bloqueados.

**Base de dados (migração automática, só aditiva):** tabelas `vehicle_blocks` e `vehicle_expenses`;
colunas `vehicles.reservation_mode`, `vehicles.odometer_km`, `bookings.owner_decision`,
`bookings.owner_decided_at`, `bookings.owner_decision_note`.

**Testes:** +9 de indicadores de frota e +8 de integração (aprovação de pedidos, bloqueios, despesas,
rentabilidade, CSV, painel, inspeções, isolamento entre Donos).

## RideMatch 2.0 — Fase 1: SmartMatch (Novembro 2026)

**Novo**
- SmartMatch: formulário guiado "Encontrar veículo" com recomendações reais, pontuação de compatibilidade
  e justificação de cada sugestão; secção "possivelmente adequados" para dados não indicados pelo Dono;
  sugestões concretas quando não há resultados.
- Motor de recomendação independente (`services/recommendation.py`) com regras obrigatórias e pesos
  configuráveis (`SMARTMATCH_WEIGHTS`).
- Pesquisa e SmartMatch sem conta (modo visitante); o login só é pedido ao reservar e a reserva continua
  depois do login com as datas e o motorista já preenchidos.
- Calendário de disponibilidade na ficha do veículo (`GET /api/vehicles/<id>/availability`).
- Categorias Minibus/Hiace e Autocarro/Coaster; campos opcionais de bagagem e carga útil no veículo.
- Filtro "lugares (mínimo)" na pesquisa (`min_seats`).
- Testes automáticos no repositório (`tests/`, pytest): 24 do motor + 8 de integração.

**Correções**
- Privacidade: a API pública deixou de enviar a posição GPS dos veículos (publicado antes desta fase).
- Validação: mais de 15 lugares obriga a categoria Minibus/Autocarro; autocarro 16–80 e minibus 8–35 lugares.

**Base de dados (migração automática, só aditiva)**
- `vehicles.luggage_capacity`, `vehicles.cargo_capacity_kg` (novas colunas, opcionais).
- Tabela `smartmatch_requests`.
- Restrição de categorias atualizada (minibus, autocarro). Nenhum dado é apagado ou alterado.

**Ainda não incluído (próximas fases)**
- Fase 2B: funcionários de empresa com permissões e atribuição de motoristas.
- Fase 3: documentos de veículo com validade, reputação, contestação, contratos digitais.
- Fase 4: SmartMatch por conversa (IA), usando o mesmo motor.
- Fase 5: integração GPS (Traccar).
