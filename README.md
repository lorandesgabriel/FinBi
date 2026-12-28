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
  Mande `/vr 350` ou `/va 280` com o saldo do app do cartão: daí em diante o que sobra passa para o mês seguinte.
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

1. Instale o [Python](https://www.python.org/downloads/) (3.11 ou mais novo). O instalador atual abre uma janela
   preta com perguntas em inglês. Responda **y** (sim) e aperte Enter em cada uma:
   - *long paths* (caminhos longos): **y**. O Windows pede permissão de administrador; vale depois de reiniciar, mas
     não precisa reiniciar agora;
   - *add … directory to your PATH* (achar o Python pelo nome): **y**;
   - *install CPython now* (instalar o Python em si): **y**. É a mais importante.

   Se aparecer o instalador antigo, com botões, marque **Add python.exe to PATH** e clique em **Install Now**.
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
3. **Seus números:** salário, dia do pagamento, contas fixas, quanto quer guardar por mês e vales.

**Sobre guardar:** o bot não mexe no seu dinheiro. Se você disser R$ 300, ele só tira R$ 300 do que mostra para gastar; quem
transfere para a poupança é você. Os **imprevistos** (R$ 100 por mês) são outra coisa: um fundo para multa ou conserto.

Errou ou fechou a janela? Abra de novo: ele continua de onde parou. As senhas ficam só no arquivo `.env`, no seu computador.

### 3. Ligar as mensagens automáticas

O bot já responde, mas o plano grátis não manda mensagem sozinho (o bom dia das 8h, por exemplo). Quem faz isso é o cron-job.org:

1. Crie uma conta grátis em [cron-job.org](https://cron-job.org).
2. **Create cronjob** → em URL, cole o endereço que está no arquivo `CRON_URL.txt` (o instalador criou na pasta).
3. Em **Execution schedule**, escolha **Every 15 minutes** e salve.

O `CRON_URL.txt` é secreto: não mande para ninguém.

### 4. Primeiras mensagens

No Telegram, mande `/inicio 1200`, trocando 1200 pelo que você tem livre até o próximo salário (já separando as contas que
faltam pagar). Conte como se hoje você ainda não tivesse gastado nada ([por quê](#contou-duas-vezes)). Depois é só:

- `35 bar` para anotar um gasto;
- `hoje` para saber quanto dá para gastar;
- `desfazer` se errou.

### 5. Renovar todo mês (importante)

No plano grátis, o site do PythonAnywhere **desliga depois de um mês** se ninguém renovar. O bot avisa antes. Para renovar:

1. Entre no PythonAnywhere → aba **Web** → **Run until 1 month from today**.
2. Abra o `instalar.bat` e escolha **Colocar no ar**, para o bot saber a nova data.

Se esquecer e o site vencer, renove do mesmo jeito e confira no cron-job.org se a tarefa continua ativa.

### Mudar alguma coisa depois

Abra o **`instalar.bat`** de novo. Com o bot já configurado, ele mostra um menu:

1. **Mudar salário, contas ou quanto guardar.** Enter mantém o que já está. Os meses que já fecharam não são recalculados.
2. **Ligar o banco** (opcional, [explicado abaixo](#ler-o-extrato-do-banco-pluggy--meupluggy)).
3. **Colocar no ar.** Envia as mudanças. Sem isso, o bot continua com os números antigos.

Usou `/inicio` neste mês? Mande de novo depois de mudar os números, com o que você tinha livre no começo do dia.

O resto (vales, peso do fim de semana, parcelas, lembretes) fica no `config.toml`: abra no Bloco de Notas, mude, salve e escolha
**Colocar no ar**. Se houver erro, ele diz a linha e não envia nada.

### Atualizar para uma versão nova

Seus gastos ficam na nuvem e não são apagados.

1. Baixe o ZIP novo e extraia numa **pasta nova**. Não apague a antiga ainda.
2. Copie da pasta antiga para a nova só estes dois arquivos: **`.env`** e **`config.toml`**.
3. Abra o `instalar.bat` da pasta nova. Ele deve dizer "O seu bot já está configurado": escolha **Colocar no ar**.
4. Mande `hoje` ao bot. Se os números estiverem certos, pode apagar a pasta antiga.

## Instalar com ajuda de uma IA

Travou, ou prefere companhia? Se a sua IA abre pastas do computador (Claude Code, Cursor, Codex), abra a pasta do bot nela. Se for só
um chat, anexe os arquivos `README.md` e `AGENTS.md`. Aí cole:

> Quero instalar o FinBi, um bot de finanças no Telegram. Leia o AGENTS.md e o README.md e me guie um passo de cada vez, em
> linguagem simples, esperando eu confirmar. Não sei programar. Não me peça senhas nem tokens: eu colo direto no instalador.

⚠️ **Nunca cole na conversa** o seu `.env`, o `CRON_URL.txt` nem um token, mesmo que a IA peça.

## Se algo der errado

| O que acontece | O que fazer |
|---|---|
| O bot não responde | Veja se o site venceu (passo 5). Depois, abra o `instalar.bat` e escolha **Colocar no ar** |
| Ele responde "Seu CHAT_ID é…" | Copie o número, abra o `instalar.bat` de novo, cole quando ele pedir e coloque no ar |
| O bom dia não chega | Confira no cron-job.org se a tarefa está ativa e a cada 15 minutos |
| Mudei os números e nada mudou | Falta **Colocar no ar**, no `instalar.bat`. Se já fez, mande `/inicio` de novo |
| O valor do dia parece errado | Mande `/inicio` com o que você tinha livre no começo do dia. Veja também [Contou duas vezes?](#contou-duas-vezes) |

### Contou duas vezes?

O `/inicio` vale desde o começo do dia em que você manda, então os gastos **desse mesmo dia** são descontados dele. Exemplo: você
tinha R$ 1.200, gastou R$ 50 no almoço e só depois mandou `/inicio 1150`. O almoço já saiu dos R$ 1.150; se ele for lançado, à mão ou
pelo banco, sai de novo. O bot avisa quando já descontou gastos lançados hoje.

- O jeito certo: mandar `/inicio 1200`, o valor de antes do almoço, e deixar o almoço ser lançado.
- Já mandou 1150? Então ignore o almoço quando ele aparecer no `/conciliar` (`/ignorar` e o número dele), ou apague se já foi lançado
  (`/apagar` e o número que aparece no `/gastos`).

Gastos de dias anteriores ao `/inicio` não têm esse problema: o bot nem busca no banco.

---

## Opcionais

### Ler o extrato do banco (Pluggy + MeuPluggy)

O bot pode ler (só ler, nunca mexer) as transações do seu banco pelo Open Finance. Às 20h ele lança o que você esqueceu, e
também acha o depósito do salário. Para ver na hora, mande `/conciliar`: ele lista o que falta e diz o que responder. Compra
parcelada nova ele não lança sozinho: espera você decidir.

1. Crie uma conta em [meu.pluggy.ai](https://meu.pluggy.ai) e conecte o seu banco (você autoriza no app do banco).
2. Crie uma conta em [dashboard.pluggy.ai](https://dashboard.pluggy.ai) e abra a aplicação de demonstração (**Demo**). Lá estão
   o **Client ID** e o **Client Secret**.
3. Ainda no dashboard: **Demo → Conectar Conta → MeuPluggy**, e entre com a conta do passo 1. Aparece o **Item ID**.
   Tem de ser esse: o código que aparece no endereço do meu.pluggy.ai **não** serve.
4. Abra o `instalar.bat`, escolha **Ligar o banco** e cole os três. Ele testa na hora e diz se funcionou. Depois, **Colocar no ar**.

**"Você tem 15 dias restantes no seu trial".** O dashboard mostra isso e um botão "Falar com Vendas". Você não precisa pagar nem
falar com ninguém para instalar. Numa conta usada com este bot, o trial acabou no começo de novembro de 2026 e a leitura
continuava funcionando no fim de dezembro. É o que observamos, não uma garantia da Pluggy. Por segurança, conecte o banco antes
de o trial acabar e não desconecte depois.

**O que ele olha.** Só o que **sai** da conta e do cartão, mais o depósito do salário. Ele não usa o seu saldo, então dinheiro
parado na poupança não entra na conta. Outro banco só precisa ser ligado se você paga coisas por ele.

**O que pode entrar errado:**

- **Transferência para uma conta sua.** Normalmente é ignorada, mas às vezes a Pluggy não reconhece que a conta é sua e ela
  aparece como gasto.
- **Conta fixa** (aluguel, academia) paga por esse banco: já foi descontada do mês e pode aparecer de novo como gasto.

Nos dois casos, mande `/desfazer` logo em seguida, que apaga o último lançamento. Se já lançou outra coisa depois, veja o número em
`/gastos` e mande `/apagar` com ele. Ele não lança de novo. Para nunca perguntar sobre uma conta fixa, ponha um trecho do nome que
aparece no extrato em `ignorar`, na seção `[conciliacao]` do `config.toml`.

O extrato chega sozinho, com até um dia de atraso (não dá para forçar). A autorização do banco vence, normalmente em 12 meses:
ponha a data em `[pluggy] vence`, no `config.toml`, e o bot avisa antes.

### Lançar compras do Apple Pay sozinho (iPhone)

1. No iPhone, app **Atalhos → Automação → Nova automação → Carteira** (quando tocar um cartão). Escolha
   os cartões e marque **Executar imediatamente**.
2. Ação **Obter Conteúdo do URL**:
   - URL: `https://SEU_USUARIO.pythonanywhere.com/atalho/registrar`
   - Método: **POST**
   - Cabeçalho: `X-Token` = o valor de `TASKS_TOKEN` do seu `.env` (criado quando você coloca no ar)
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

Roda o bot no seu computador enquanto a janela estiver aberta. **Use só antes de colocar no ar pela primeira vez**:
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
- **Livre do ciclo** = renda − fixos − parcelas − fundo de imprevistos − o que você quer guardar − devolução de estouros antigos.
- O livre é dividido pelos dias com os **pesos** de cada dia da semana.
- **Sobrou na semana?** Uma parte (`[carrego] percentual`) segue para a semana seguinte; o resto vira **sobra guardada**. Ela
  aparece no `/hoje`, mas ainda não está no valor do dia. Para usar: `/liberar` (divide até o próximo salário), `/liberar 50` (só uma
  parte) ou `/liberar semana` (só até domingo). `/alocar` é o nome antigo e continua funcionando.
- **Estourou o ciclo?** A diferença é devolvida em partes nos próximos ciclos (`[arrocho] ciclos`), sem cheque especial.
- **Dinheiro extra** (`/renda 800 freela`) fica fora do dia a dia; com `bonus` no fim (`/renda 300 freela bonus`), soma ao ciclo.
- **Dinheiro para viver** fora do valor do dia (presente, reembolso): `/folga 140`.

## Arquivos

| Arquivo | Para quê |
|---|---|
| `instalar.bat`, `instalar.py` | O instalador e o menu de mudanças |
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
- O bot só responde ao seu `CHAT_ID`; o webhook e o cron usam senhas aleatórias, criadas quando você coloca no ar.
- A Pluggy só tem permissão de leitura: o bot não faz Pix nem pagamento.
- Se algum token vazar (ex.: você colou num chat), troque: `/revoke` no BotFather, novo token da API no
  PythonAnywhere, apague `WEBHOOK_SECRET` e `TASKS_TOKEN` do `.env` e coloque no ar de novo (atualize a URL no cron-job.org
  e o `X-Token` do atalho).

## Licença

MIT: pode usar, copiar e modificar à vontade, mantendo o aviso de autoria. Veja o arquivo [LICENSE](LICENSE).
