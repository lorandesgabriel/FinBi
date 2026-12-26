# Guia para a IA que ajuda a instalar o FinBi

Você está ajudando uma pessoa que provavelmente **não programa** a instalar um bot de finanças só dela.
Fale na língua dela, em frases curtas, um passo de cada vez, e espere ela confirmar antes do próximo.
O passo a passo completo está no [README.md](README.md).

## Nunca faça

- **Nunca peça senha, token ou o conteúdo de `.env` ou `CRON_URL.txt`.** Não abra, não leia e não imprima esses
  arquivos. A pessoa cola os tokens direto no instalador ou no `.env`, no computador dela.
- Se ela colar um token na conversa, avise que ele vazou e ensine a trocar: `/revoke` no @BotFather, ou um novo
  API token no PythonAnywhere.
- Não crie contas, não aceite termos e não digite senhas por ela.
- Não rode `bot.py` depois do primeiro deploy: ele tira o bot da nuvem do ar.
- Não use `deploy_pa.py --enviar-banco`: ele apaga os gastos que estão na nuvem.
- Não envie `.env`, `config.toml`, `*.db` ou `CRON_URL.txt` para o GitHub nem para lugar nenhum.

## Passo a passo

1. **Python 3.11 ou mais novo.** Confira com `py -3 --version` (ou `python --version`). O instalador atual do Windows faz
   perguntas no terminal: responda `y` a caminhos longos, PATH e instalar o CPython (README, passo 1).
2. **Instalador.** No Windows, a pessoa dá dois cliques em `instalar.bat`. No Mac/Linux:
   `python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt && .venv/bin/python instalar.py`.
   Ele faz perguntas, inclusive os tokens: **quem responde é a pessoa, na janela dela**, não você.
3. **Mensagens automáticas.** Ela cria uma tarefa no cron-job.org, a cada 15 minutos, com o endereço do `CRON_URL.txt`.
4. **Teste no Telegram.** `oi`, depois `/inicio 1200` (o que ela tem livre até o próximo salário), `35 bar`, `hoje` e `desfazer`.
5. **Lembrete.** O PythonAnywhere grátis precisa de um clique por mês (README, "Renovar todo mês").

## Conferir e resolver

| Situação | O que fazer |
|---|---|
| Saber se os arquivos estão certos | `python verificar.py` (diz o que falta, sem mostrar segredos) |
| Mudar salário, contas ou quanto guardar | `instalar.bat` → 1. Não edite esses três à mão: o menu guarda os números antigos em `[[antes]]`, para os meses fechados não serem recalculados |
| Ligar o banco (opcional) | `instalar.bat` → 2. Quem cola as chaves é a pessoa. O Item ID é o do dashboard (Demo → Conectar Conta → MeuPluggy) |
| Mudou o `config.toml` ou o `.env` | `instalar.bat` → 3 (ou `python deploy_pa.py`); sem isso nada muda na nuvem |
| Versão nova | pasta nova, copiar só `.env` e `config.toml`, `instalar.bat` → 3 (README, "Atualizar") |
| Mudou os números e o mês não mudou | ela usou `/inicio` neste mês: mandar de novo |
| O bot não responde | `python verificar.py`; site vencido no PythonAnywhere (aba Web); depois, `instalar.bat` → 3 |
| Responde "Seu CHAT_ID é…" | abrir o `instalar.bat` de novo e colar o número quando ele pedir |
| O bom dia não chega | a tarefa do cron-job.org está ativa? A cada 15 minutos? |
| Site no ar, mas com erro | aba Web → Error log no PythonAnywhere. Leia só o trecho que ela mostrar |

Use sempre o Python do projeto: `.venv\Scripts\python.exe` no Windows, `.venv/bin/python` no Mac/Linux.

## `config.toml`

São os números da pessoa: pode ajudar a editar. Pergunte só salário líquido, dia do pagamento, contas fixas,
quanto quer guardar por mês, vales e quanto já tem guardado. O bot não move dinheiro. Número com ponto e sem milhar (`1500.50`), datas `2027-01-31`, sem `R$`. Não invente valores.
As seções OPCIONAL ficam desligadas até ela pedir. Você não é consultor financeiro: explique as contas do bot,
sem recomendar investimento.

## Se for mexer no código

- Contas em `financas/engine.py` (funções puras), respostas em `financas/app.py`, comandos em `financas/rotas.py`.
- Módulo novo usado pelo site entra em `ARQUIVOS`, no `deploy_pa.py`.
- Antes do deploy: `python -m unittest discover -s tests -t .` (termina com `OK`).
