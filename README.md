# FinBi: suas finanças no Telegram

Um bot pessoal que responde a uma pergunta: **quanto posso gastar hoje?**

Você diz quanto ganha e quais são suas contas fixas (aluguel, luz, internet...). O bot tira os fixos,
as parcelas e uma reserva para imprevistos, e divide o resto pelos dias até o próximo salário, com mais
peso no fim de semana. Economizou num dia? A sobra passa para o seguinte. Estourou? O bot espalha a
diferença pelos próximos meses, sem drama.

Para registrar um gasto, você só manda uma mensagem: `35 bar`, `uber 22,50`, `ontem 80 mercado`.

> **Versão beta.** Feita para uso pessoal e testada por pouca gente. Cada pessoa instala a sua cópia:
> o bot é só seu, roda numa conta grátis sua e os seus dados não passam por ninguém.

## O que ele faz

- **Valor do dia** (`/hoje`) e mensagem de bom dia às 8h com quanto você tem.
- **Fim de semana** (`/fds`): quanto sobra para sexta, sábado e domingo.
- **Resumo da semana e do mês** (`/semana`, `/ciclo`), com gastos por categoria.
- **Vale-refeição e vale-alimentação** em carteiras separadas (`vr 45 almoço`, `va 80 mercado`).
- **Fundo de imprevistos**: multa, conserto e afins (`multa 130`) saem de um fundo, não do seu dia.
- **Quem te deve** (`150 bar -50 ana`, `/receber`, `/quitar`).
- **Pista de segurança** (`/pista`): quantos meses você aguenta sem salário.
- **Meta de imóvel** (opcional, `/ape`, `/entrada`; ligue a seção `[apartamento]` do `config.toml`): quando dá para pagar a entrada, inclusive pelo Minha Casa Minha Vida.
- **Leitura do banco** (opcional, com a Pluggy): o bot lê o extrato, lança o que você esqueceu e acha o salário quando cai.
- **Apple Pay** (opcional, iPhone): compras por aproximação são lançadas sozinhas.

Dá para escrever do seu jeito: `gastei 40 no mercado`, `12/01 30 farmácia`, `quanto posso gastar hoje?`.
Mande `/ajuda` para ver tudo.

## Quanto custa

Nada. Usa só serviços grátis: Telegram, PythonAnywhere (plano grátis), cron-job.org e, se quiser, a
Pluggy (leitura do banco, via MeuPluggy). A única chatice: **o PythonAnywhere grátis precisa ser renovado
com um clique uma vez por mês** (o bot te avisa antes).

---

## Como instalar

Leva uns 30 minutos e não precisa saber programar. Pelo caminho, você cria duas contas grátis:
**PythonAnywhere**, onde o bot mora, e **cron-job.org**, que o acorda.

### 1. Baixar

1. Instale o [Python](https://www.python.org/downloads/) (3.11 ou mais novo). Na primeira tela, marque
   **Add python.exe to PATH**.
2. Aqui no GitHub: botão verde **Code → Download ZIP**.
3. Clique com o botão direito no ZIP → **Extrair tudo**. Não abra os arquivos de dentro do ZIP.

### 2. Rodar o instalador

**Windows:** dois cliques em **`instalar.bat`**. Se o Windows avisar que não conhece o arquivo, clique em
**Mais informações → Executar assim mesmo**.

**Mac/Linux:** abra o Terminal na pasta e rode:

```
python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt && .venv/bin/python instalar.py
```

Ele explica cada passo, confere se deu certo e coloca o bot no ar:

1. **Telegram:** você cria o bot com o @BotFather e cola o token.
2. **PythonAnywhere:** você cria a conta e cola o usuário e o API token.
3. **Seus números:** salário, dia do pagamento, contas fixas e vales.

Errou ou fechou a janela? Abra de novo: ele continua de onde parou. As senhas ficam só no arquivo `.env`, no seu computador.

### 3. Ligar as mensagens automáticas

O bot já responde, mas o plano grátis não manda mensagem sozinho (o bom dia das 8h, por exemplo). Quem faz isso é o cron-job.org:

1. Crie uma conta grátis em [cron-job.org](https://cron-job.org).
2. **Create cronjob** → em URL, cole o endereço que está no arquivo `CRON_URL.txt` (o instalador criou na pasta).
3. Em **Execution schedule**, escolha **Every 15 minutes** e salve.

O `CRON_URL.txt` é secreto: não mande para ninguém.

### 4. Primeiras mensagens

No Telegram, mande `/inicio 1200`, trocando 1200 pelo que você tem livre até o próximo salário (já separando as contas que
faltam pagar). Depois é só:

- `35 bar` para anotar um gasto;
- `hoje` para saber quanto dá para gastar;
- `desfazer` se errou.

### 5. Renovar todo mês (importante)

No plano grátis, o site do PythonAnywhere **desliga depois de um mês** se ninguém renovar. O bot avisa antes. Para renovar:

1. Entre no PythonAnywhere → aba **Web** → **Run until 1 month from today**.
2. Rode o deploy de novo (veja abaixo), para o bot saber a nova data.

Se esquecer e o site vencer, renove do mesmo jeito e confira no cron-job.org se a tarefa continua ativa.

### Mudar alguma coisa depois

Salário novo, conta nova? Abra o `config.toml` no Bloco de Notas, mude o valor e salve. Depois, na pasta do bot, clique com
o botão direito → **Abrir no Terminal** e rode:

```powershell
.venv\Scripts\python.exe deploy_pa.py
```

Ele confere os arquivos antes e, se houver erro, diz a linha e não envia nada. Para só conferir, use `verificar.py` no lugar
de `deploy_pa.py`. No Mac/Linux, troque `.venv\Scripts\python.exe` por `.venv/bin/python`.

## Instalar com ajuda de uma IA

Travou, ou prefere companhia? Se a sua IA abre pastas do computador (Claude Code, Cursor, Codex), abra a pasta do bot nela. Se for só
um chat, anexe os arquivos `README.md` e `AGENTS.md`. Aí cole:

> Quero instalar o FinBi, um bot de finanças no Telegram. Leia o AGENTS.md e o README.md e me guie um passo de cada vez, em
> linguagem simples, esperando eu confirmar. Não sei programar. Não me peça senhas nem tokens: eu colo direto no instalador.

⚠️ **Nunca cole na conversa** o seu `.env`, o `CRON_URL.txt` nem um token, mesmo que a IA peça.

## Se algo der errado

| O que acontece | O que fazer |
|---|---|
| O bot não responde | Rode o `verificar.py`. Se estiver tudo certo, veja se o site venceu (passo 5) |
| Ele responde "Seu CHAT_ID é…" | Coloque o número em `CHAT_ID=` no arquivo `.env` e rode o deploy de novo |
| O bom dia não chega | Confira no cron-job.org se a tarefa está ativa e a cada 15 minutos |
| Mudei o `config.toml` e nada mudou | Falta rodar o deploy |
| O valor do dia parece errado | Mande `/inicio` com o que você tem livre hoje |

---

## Opcionais

### Ler o extrato do banco (Pluggy + MeuPluggy)

O bot pode ler (só ler, nunca mexer) as transações do seu banco pelo Open Finance. Com isso ele mostra
o que você gastou e não lançou (`/conciliar`), lança sozinho às 20h, acha o depósito do salário e lê a fatura
do cartão.

1. Crie uma conta em [meu.pluggy.ai](https://meu.pluggy.ai) e conecte o seu banco (é o Open Finance oficial:
   você autoriza no app do banco).
2. Crie uma conta em [dashboard.pluggy.ai](https://dashboard.pluggy.ai). Use a aplicação de demonstração
   (**Demo**): copie o **Client ID** e o **Client Secret** para o `.env` (`PLUGGY_CLIENT_ID`, `PLUGGY_CLIENT_SECRET`).
3. Ainda no dashboard, em **Demo → Conectar Conta**, escolha o conector **MeuPluggy** e faça login com a
   conta do passo 1. Cada banco conectado vira um **Item ID**: copie e cole em `PLUGGY_ITEM_IDS`
   (separados por vírgula). O id que aparece no endereço do meu.pluggy.ai **não** serve.
4. Rode o deploy de novo e mande `/conciliar`.

   (No `.env`, tire o `# ` do começo das três linhas `PLUGGY_`, se houver.)

Dicas: o MeuPluggy atualiza sozinho, com até um dia de atraso (não dá para forçar). Coisas que já estão em
`[fixos]` (aluguel, academia) vão na lista `[conciliacao].ignorar` do `config.toml`. A autorização do banco
vence (normalmente em 12 meses): ponha a data em `[pluggy] vence` e o bot avisa antes.

### Lançar compras do Apple Pay sozinho (iPhone)

1. No iPhone, app **Atalhos → Automação → Nova automação → Carteira** (quando tocar um cartão). Escolha
   os cartões e marque **Executar imediatamente**.
2. Ação **Obter Conteúdo do URL**:
   - URL: `https://SEU_USUARIO.pythonanywhere.com/atalho/registrar`
   - Método: **POST**
   - Cabeçalho: `X-Token` = o valor de `TASKS_TOKEN` do seu `.env` (criado pelo deploy)
   - Corpo da solicitação: **JSON**, com os campos `valor` (Valor da transação), `comercio` (Comerciante)
     e, se quiser, `cartao` (Nome do cartão).
3. Faça uma compra por aproximação: o bot responde com "📲 Apple Pay".

Para testar se o iPhone chega ao bot, abra `https://SEU_USUARIO.pythonanywhere.com/atalho/ping` no Safari:
deve aparecer `pong`. Cartões de vale (VR/VA) com "Alimentação" ou "Refeição" no nome saem da carteira certa.
Só o Apple Pay é automático: Pix, débito e cartão físico você manda à mão (ou a Pluggy pega).

### Testar no computador antes de subir

```powershell
.venv\Scripts\python.exe bot.py
```

Roda o bot no seu computador enquanto a janela estiver aberta. **Use só antes do primeiro deploy**:
depois que o webhook está ligado, abrir o `bot.py` tira o bot da nuvem do ar.

### Usar os comandos pelo computador

`nuvem.py` manda comandos para o seu bot na nuvem e mostra a resposta, sem abrir o Telegram:

```powershell
.venv\Scripts\python.exe nuvem.py "/hoje"
```

Para baixar uma cópia dos seus dados da nuvem: `.venv\Scripts\python.exe deploy_pa.py --baixar-banco`.

---

## Como o dinheiro é dividido

- **Ciclo** = de um salário ao outro (dia do pagamento até a véspera do seguinte; se cair no fim de semana, vale a sexta anterior).
- **Livre do ciclo** = renda − fixos − parcelas − fundo de imprevistos − poupança (se houver) − devolução de estouros antigos.
- O livre é dividido pelos dias com os **pesos** de cada dia da semana.
- **Sobrou na semana?** Uma parte (`[carrego] percentual`) segue para a semana seguinte; o resto fica "a alocar" e você decide com `/alocar`.
- **Estourou o ciclo?** A diferença é devolvida em partes nos próximos ciclos (`[arrocho] ciclos`), sem cheque especial.
- **Dinheiro extra** (`/renda 800 freela`) fica fora do dia a dia; com `bonus` no fim (`/renda 300 freela bonus`), soma ao ciclo.
- **Dinheiro para viver** fora do valor do dia (presente, reembolso): `/folga 140`.

## Arquivos

| Arquivo | Para quê |
|---|---|
| `instalar.bat`, `instalar.py` | O instalador |
| `verificar.py` | Confere o seu `config.toml` e o seu `.env` |
| `AGENTS.md` | Guia para uma IA te ajudar |
| `config.exemplo.toml` | Modelo do seu `config.toml`, com explicação de cada campo |
| `financas/engine.py` | As contas (funções puras, testáveis) |
| `financas/app.py` | As respostas do bot |
| `financas/rotas.py` | Comandos e mensagens agendadas |
| `webapp.py` | O site que recebe o Telegram, o cron e o Apple Pay |
| `deploy_pa.py` | Sobe tudo para o PythonAnywhere |
| `tests/` | Testes (usam `tests/config_teste.toml`, fictício) |

## Segurança e privacidade

- Seus segredos ficam no `.env` e os seus números no `config.toml`, os dois fora do git.
- O bot só responde ao seu `CHAT_ID`; o webhook e o cron usam senhas aleatórias criadas no deploy.
- A Pluggy só tem permissão de leitura: o bot não faz Pix nem pagamento.
- Se algum token vazar (ex.: você colou num chat), troque: `/revoke` no BotFather, novo token da API no
  PythonAnywhere, apague `WEBHOOK_SECRET` e `TASKS_TOKEN` do `.env` e rode o deploy (atualize a URL no cron-job.org
  e o `X-Token` do atalho).

## Licença

MIT: pode usar, copiar e modificar à vontade, mantendo o aviso de autoria. Veja o arquivo [LICENSE](LICENSE).
