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
- **Meta de imóvel** (opcional, `/ape`, `/entrada`): quando dá para pagar a entrada, inclusive pelo Minha Casa Minha Vida.
- **Leitura do banco** (opcional, com a Pluggy): o bot lê o extrato, lança o que você esqueceu e acha o salário quando cai.
- **Apple Pay** (opcional, iPhone): compras por aproximação são lançadas sozinhas.

Mande `/ajuda` para ver todos os comandos.

## Quanto custa

Nada. Usa só serviços grátis: Telegram, PythonAnywhere (plano grátis), cron-job.org e, se quiser, a
Pluggy (leitura do banco, via MeuPluggy). A única chatice: **o PythonAnywhere grátis precisa ser renovado
com um clique uma vez por mês** (o bot te avisa antes).

---

## Como instalar

Você vai precisar de um computador com **Python 3.11 ou mais novo** e uns 40 minutos. Não precisa saber
programar: é seguir os passos. Os comandos abaixo são para o **PowerShell** do Windows; no Mac/Linux,
troque `.venv\Scripts\python.exe` por `.venv/bin/python`.

### 0. Baixar o projeto

1. Baixe o projeto do GitHub (botão verde **Code → Download ZIP**) e descompacte numa pasta, por exemplo `C:\projetos\FinBi`.
2. Abra o PowerShell nessa pasta e rode:

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

3. Copie os dois arquivos de exemplo:

```powershell
Copy-Item .env.example .env
```

```powershell
Copy-Item config.exemplo.toml config.toml
```

O `.env` guarda as senhas e o `config.toml` guarda os seus números. **Os dois ficam só no seu computador**
(o `.gitignore` já impede que eles vão para o GitHub). Nunca mande esses arquivos para ninguém.

### 1. Criar o bot no Telegram

1. No Telegram, abra uma conversa com **@BotFather** e mande `/newbot`.
2. Escolha um nome (ex.: "Minhas Finanças") e um usuário terminado em `bot` (ex.: `minhasfinancas_ana_bot`).
3. O BotFather responde com um **token** (algo como `123456:ABC...`). Abra o `.env` no Bloco de Notas e cole
   depois de `TELEGRAM_TOKEN=`.
4. Deixe `CHAT_ID=` vazio por enquanto: o bot vai te dizer o número no passo 4.

### 2. Criar a conta no PythonAnywhere (onde o bot fica ligado)

1. Crie uma conta grátis em [pythonanywhere.com](https://www.pythonanywhere.com) (plano **Beginner**).
   O seu usuário vira o endereço do bot: `https://SEU_USUARIO.pythonanywhere.com`.
2. Lá dentro, vá em **Account → API Token** e clique em **Create a new API token**.
3. No `.env`, preencha `PA_USERNAME=` com o seu usuário e `PA_API_TOKEN=` com o token.
   (Se a sua conta for da Europa, `eu.pythonanywhere.com`, tire o `#` da linha `PA_HOST`.)

### 3. Preencher o `config.toml`

Abra o `config.toml` e troque os valores de exemplo pelos seus. Cada linha tem um comentário explicando.
O mínimo:

- `dia_pagamento` e `renda` (o salário líquido que cai na conta);
- `[fixos]`: suas contas do mês (os nomes são livres);
- `vr` e `va` (use 0 se não tiver);
- `[seguranca]`: quanto você tem guardado e quanto custa um mês da sua vida.

As seções marcadas como **OPCIONAL** podem ser apagadas. Os **pesos** (`[pesos]`) dizem quanto cada dia
da semana vale: o padrão dá mais dinheiro para sexta, sábado e domingo. Se preferir todos iguais, ponha 1.0
em todos.

Antes de subir, confira se está tudo certo rodando os testes (devem terminar com `OK`):

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

### 4. Subir o bot (deploy)

```powershell
$env:PYTHONUTF8=1; .venv\Scripts\python.exe deploy_pa.py
```

O programa envia o código, cria o site no PythonAnywhere, liga o Telegram ao site (webhook) e grava
um arquivo `CRON_URL.txt` com um endereço secreto (é usado no passo 5).

Agora mande qualquer mensagem para o seu bot no Telegram. Como o `CHAT_ID` ainda está vazio, ele responde
**"Seu CHAT_ID é 123456789"**. Copie esse número para o `.env` (`CHAT_ID=123456789`) e rode o deploy de novo.
A partir daí o bot só responde a você.

Se o seu mês já começou, conte ao bot onde você está:
`/inicio restante 1200` (tenho R$ 1.200 livres até o próximo salário) ou `/inicio gastei 2100`.

### 5. Ligar as mensagens automáticas (cron-job.org)

O PythonAnywhere grátis não agenda tarefas sozinho, então um serviço de fora "cutuca" o bot a cada 15 minutos.

1. Crie uma conta grátis em [cron-job.org](https://cron-job.org).
2. **Create cronjob** → em URL, cole o endereço que está no `CRON_URL.txt`.
3. Em **Execution schedule**, escolha **Every 15 minutes**. Salve.

Pronto: o bom dia das 8h, o resumo de domingo às 21h e os outros avisos passam a chegar.
O `CRON_URL.txt` é secreto (quem tiver o endereço consegue disparar o bot): não compartilhe.

### 6. Renovar todo mês (importante)

No plano grátis, o site do PythonAnywhere **desliga depois de um mês** se ninguém renovar. O bot avisa
7, 3 e 1 dia antes. Para renovar:

1. Entre no PythonAnywhere → aba **Web**.
2. Clique em **Run until 1 month from today**.
3. Rode o deploy de novo (passo 4) para o bot saber a nova data.

Se esquecer e o site vencer, o bot para e o cron-job.org pode desativar a tarefa depois de várias falhas.
Depois de renovar, entre no cron-job.org e confira se a tarefa está ativa.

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
$env:PYTHONUTF8=1; .venv\Scripts\python.exe nuvem.py "/hoje"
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
