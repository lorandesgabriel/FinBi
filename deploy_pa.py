"""Publica o bot no PythonAnywhere e liga o webhook do Telegram.

Uso:
  python deploy_pa.py                 envia o código (o banco só vai se ainda não existir lá)
  python deploy_pa.py --enviar-banco  sobrescreve o banco da nuvem com o local (cuidado!)
  python deploy_pa.py --baixar-banco  baixa o banco da nuvem para financas.db (backup)

Precisa no .env: PA_USERNAME, PA_API_TOKEN (e PA_HOST se a conta for EU).
"""
from __future__ import annotations

import secrets
import sys
from datetime import date
from pathlib import Path

import requests

import verificar

BASE = Path(__file__).parent
ENV = BASE / ".env"
PASTA = "financas-bot"
ARQUIVOS = ["webapp.py", "config.toml", "financas/__init__.py", "financas/engine.py",
            "financas/db.py", "financas/config.py", "financas/app.py", "financas/rotas.py",
            "financas/pluggy.py", "financas/conciliacao.py", "financas/apartamento.py", "financas/backup.py", "financas/carteira.py",
            "financas/financiamento.py", "financas/milhas.py", "financas/reembolsos.py", "financas/recebimentos.py"]


def ler_env() -> dict[str, str]:
    env = {}
    for linha in ENV.read_text(encoding="utf-8-sig").splitlines():
        if "=" in linha and not linha.lstrip().startswith("#"):
            k, v = linha.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def gravar_env(env: dict[str, str]) -> None:
    ENV.write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")


def main() -> None:
    """Falha de internet vira uma frase: o erro completo do Python mostraria o endereço com o token do bot."""
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")  # sem isto o Windows quebra nos emojis
    try:
        _deploy()
    except requests.RequestException as erro:
        resp = getattr(erro, "response", None)
        codigo = f" (código {resp.status_code})" if resp is not None else ""
        sys.exit(f"❌ A conexão falhou no meio do envio{codigo}. Confira a internet e rode de novo: pode repetir sem medo.")


def _deploy() -> None:
    if not ENV.exists():
        sys.exit("Falta o arquivo .env: copie o .env.example para .env e preencha (veja o README).")
    if not (BASE / "config.toml").exists() and "--baixar-banco" not in sys.argv:
        sys.exit("Falta o config.toml: copie o config.exemplo.toml para config.toml e coloque os seus números.")
    if "--baixar-banco" not in sys.argv:
        print("🔎 Conferindo os seus arquivos…")
        achados = verificar.checar_env(BASE) + verificar.checar_config(BASE)
        verificar.mostrar(achados)
        if verificar.tem_erro(achados):
            sys.exit("\nNada foi enviado. Corrija os itens com ❌ e rode de novo.")
    env = ler_env()
    user, token = env.get("PA_USERNAME", ""), env.get("PA_API_TOKEN", "")
    if not user or not token:
        sys.exit("Falta PA_USERNAME e/ou PA_API_TOKEN no .env (veja o README, passo do PythonAnywhere)")
    host = env.get("PA_HOST", "www.pythonanywhere.com")
    dominio = f"{user}.eu.pythonanywhere.com" if host.startswith("eu.") else f"{user}.pythonanywhere.com"
    api = f"https://{host}/api/v0/user/{user}"
    s = requests.Session()
    s.headers["Authorization"] = f"Token {token}"
    remoto = f"/home/{user}/{PASTA}"

    if "--baixar-banco" in sys.argv:
        r = s.get(f"{api}/files/path{remoto}/financas.db")
        r.raise_for_status()
        (BASE / "financas.db").write_bytes(r.content)
        print("✅ Banco da nuvem salvo em financas.db")
        return

    # segredos do webhook e do cron
    for k in ("WEBHOOK_SECRET", "TASKS_TOKEN"):
        env.setdefault(k, secrets.token_urlsafe(24))
    env["MODO"] = "nuvem"
    # validade do site grátis: vai para o .env da nuvem, e o bot lembra de renovar antes (rotas._avisar_renovacao)
    r = s.get(f"{api}/webapps/{dominio}/")
    if r.ok and r.json().get("expiry"):
        env["SITE_EXPIRA"] = r.json()["expiry"][:10]
        dias = (date.fromisoformat(env["SITE_EXPIRA"]) - date.today()).days
        aviso = "  ⚠️ RENOVE: aba Web → 'Run until 1 month from today' e, depois, repita este envio" if dias <= 7 else ""
        print(f"📅 Site válido até {env['SITE_EXPIRA']} ({dias} dias){aviso}")
    gravar_env(env)

    # Só um 404 diz que o banco não existe lá. Tratar uma falha passageira como "não existe" mandaria a cópia
    # velha daqui por cima dos gastos da nuvem. Confere antes de enviar qualquer coisa.
    codigo = s.get(f"{api}/files/path{remoto}/financas.db").status_code
    if codigo not in (200, 404):
        dica = " Confira o PA_API_TOKEN." if codigo in (401, 403) else " Costuma ser passageiro: espere um pouco e rode de novo."
        sys.exit(f"Não consegui conferir se os seus gastos já estão na nuvem (código {codigo}). Nada foi enviado.{dica}")
    banco_existe = codigo == 200

    def enviar(caminho_remoto: str, conteudo: bytes) -> None:
        r = s.post(f"{api}/files/path{caminho_remoto}", files={"content": conteudo})
        if r.status_code not in (200, 201):
            sys.exit(f"Erro enviando {caminho_remoto}: {r.status_code} {r.text[:200]}")

    print("📤 Enviando código…")
    for a in ARQUIVOS:
        enviar(f"{remoto}/{a}", (BASE / a).read_bytes())
    env_nuvem = "".join(f"{k}={v}\n" for k, v in env.items() if not k.startswith("PA_"))
    enviar(f"{remoto}/.env", env_nuvem.encode())

    if (BASE / "financas.db").exists() and (not banco_existe or "--enviar-banco" in sys.argv):
        print("📤 Enviando banco de dados…")
        enviar(f"{remoto}/financas.db", (BASE / "financas.db").read_bytes())

    print("🌐 Configurando o site…")
    existentes = s.get(f"{api}/webapps/")
    existentes.raise_for_status()
    if dominio not in {w.get("domain_name") for w in existentes.json()}:
        for versao in ("python313", "python312", "python311"):
            r = s.post(f"{api}/webapps/", data={"domain_name": dominio, "python_version": versao})
            if r.ok:
                print(f"   site criado ({versao})")
                break
        else:
            sys.exit(f"Erro criando o site: {r.status_code} {r.text[:300]}")
    wsgi = (f"import sys\npath = '{remoto}'\nif path not in sys.path:\n    sys.path.insert(0, path)\n"
            "from webapp import app as application\n")
    enviar(f"/var/www/{dominio.replace('.', '_')}_wsgi.py", wsgi.encode())
    r = s.post(f"{api}/webapps/{dominio}/reload/")
    if not r.ok:
        sys.exit(f"Erro recarregando: {r.status_code} {r.text[:200]}")

    saude = requests.get(f"https://{dominio}/", timeout=30)
    if saude.text.strip() != "ok":
        sys.exit(f"O site não respondeu 'ok' ({saude.status_code}). Veja o error log na aba Web do PythonAnywhere.")
    print("   site no ar ✅")

    print("🤖 Ligando o webhook do Telegram…")
    r = requests.post(f"https://api.telegram.org/bot{env['TELEGRAM_TOKEN']}/setWebhook", json={
        "url": f"https://{dominio}/telegram",
        "secret_token": env["WEBHOOK_SECRET"],
        "allowed_updates": ["message", "edited_message"],
    }, timeout=30)
    if not r.json().get("ok"):
        sys.exit(f"Erro no webhook: {r.text[:200]}")
    print("   webhook ligado ✅")

    # o cron-job.org desativa a tarefa depois de falhas seguidas (acontece quando o site vence): conferir se o tick roda
    r = requests.get(f"https://{dominio}/tasks/saude", headers={"X-Token": env["TASKS_TOKEN"]}, timeout=30)
    if r.ok:
        j = r.json()
        if j.get("tick_ultimo"):
            print(f"⏱️ Mensagens automáticas: última checagem {j['tick_ultimo']} · último envio {j.get('ultimo_enviado') or 'ainda nenhum'}")
        if j.get("aviso"):
            print("   ⚠️ " + j["aviso"].replace("\n", "\n   ⚠️ "))

    cron = f"https://{dominio}/tasks/tick?token={env['TASKS_TOKEN']}"
    (BASE / "CRON_URL.txt").write_text(cron + "\n", encoding="utf-8")
    print("\n🎉 O bot está no ar!")
    if not env.get("CHAT_ID"):
        print(f"👉 Mande 'oi' ao bot: ele responde o seu número. Aí abra o {verificar.INSTALADOR} de novo e cole o número.")
    if not (r.ok and r.json().get("tick_ultimo")):
        print("👉 Falta ligar as mensagens automáticas (bom dia às 8h): em https://cron-job.org, crie uma tarefa a cada\n"
              "   15 minutos com o endereço que está no arquivo CRON_URL.txt. Esse endereço é secreto: não compartilhe.")


if __name__ == "__main__":
    main()
