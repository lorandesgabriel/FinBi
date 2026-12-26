r"""Manda comandos do bot para a nuvem como se fossem seus, e imprime a resposta (sem passar pelo Telegram).

Uso:  .venv\Scripts\python.exe nuvem.py "/hoje" "/va 500" sim
Cada argumento é uma mensagem, na ordem (comandos que pedem confirmação precisam de "sim" logo depois).
Lê CHAT_ID, WEBHOOK_SECRET e PA_USERNAME do .env; não imprime segredos. Mexe no banco da nuvem de verdade.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path



def _env() -> None:
    for linha in (Path(__file__).parent / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in linha and not linha.lstrip().startswith("#"):
            k, v = linha.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"'))


def _url() -> str:
    """https://SEU_USUARIO.pythonanywhere.com/telegram (ou .eu.), a partir do PA_USERNAME do .env."""
    user = os.environ["PA_USERNAME"]
    eu = os.environ.get("PA_HOST", "").startswith("eu.")
    return f"https://{user}.{'eu.' if eu else ''}pythonanywhere.com/telegram"


def enviar(texto: str) -> str:
    corpo = json.dumps({"message": {"chat": {"id": int(os.environ["CHAT_ID"])}, "text": texto}}).encode()
    req = urllib.request.Request(_url(), corpo, {"Content-Type": "application/json",
                                              "X-Telegram-Bot-Api-Secret-Token": os.environ["WEBHOOK_SECRET"]})
    bruto = urllib.request.urlopen(req, timeout=60).read().decode()
    try:
        return json.loads(bruto).get("text", bruto)
    except ValueError:
        return bruto


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    _env()
    for msg in sys.argv[1:]:
        try:
            print(f">> {msg}\n{enviar(msg)}\n")
        except urllib.error.HTTPError as erro:
            dica = (" O site pode ter vencido (PythonAnywhere grátis vence todo mês): na aba Web do "
                    "PythonAnywhere, clique em 'Run until 1 month from today'; depois, abra o instalar.bat e escolha Colocar no ar.") if erro.code == 404 else ""
            sys.exit(f"A nuvem respondeu {erro.code}.{dica}")
