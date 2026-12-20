"""Modo teste no seu computador (sem PythonAnywhere). Rode com:  python bot.py

Use só para experimentar antes do deploy: enquanto este programa roda, o bot responde daqui.
NUNCA rode com o webhook da nuvem ligado (depois do deploy_pa.py): ele desligaria o bot da nuvem.
As mensagens agendadas (bom dia, domingo etc.) também saem daqui, a cada minuto, enquanto ele estiver aberto.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import Application, ApplicationBuilder, ContextTypes, MessageHandler, filters

from financas.app import Financas
from financas.config import carregar
from financas.db import DB
from financas.rotas import responder, tarefas_devidas

BASE = Path(__file__).parent
TZ = ZoneInfo("America/Sao_Paulo")

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)


def carregar_env() -> None:
    env = BASE / ".env"
    if env.exists():
        for linha in env.read_text(encoding="utf-8").splitlines():
            if "=" in linha and not linha.lstrip().startswith("#"):
                k, v = linha.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


carregar_env()
TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "").strip()


def _fin() -> Financas:
    cfg, ex = carregar(os.environ.get("FINANCAS_CONFIG") or BASE / "config.toml")
    return Financas(cfg, ex, DB(BASE / "financas.db"))


async def _enviar(app: Application, texto: str) -> None:
    try:
        await app.bot.send_message(CHAT_ID, texto, parse_mode="Markdown")
    except BadRequest:
        await app.bot.send_message(CHAT_ID, texto)


async def on_texto(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    chat = str(update.effective_chat.id)
    if not CHAT_ID:
        await update.effective_message.reply_text(
            f"Seu CHAT_ID é {chat}. Coloque CHAT_ID={chat} no .env e abra o bot.py de novo.")
        return
    if chat != CHAT_ID:
        return
    fin = _fin()
    try:
        resposta = responder(fin, update.effective_message.text, datetime.now(TZ).date())
    finally:
        fin.db.close()
    await _enviar(ctx.application, resposta)


async def tick(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    fin = _fin()
    try:
        devidas = tarefas_devidas(fin, datetime.now(TZ))
    finally:
        fin.db.close()
    for _, texto in devidas:
        await _enviar(ctx.application, texto)


def main() -> None:
    if not TOKEN:
        raise SystemExit("Falta TELEGRAM_TOKEN no arquivo .env (veja o README).")
    if os.environ.get("MODO") == "nuvem":
        raise SystemExit("O bot já está no PythonAnywhere (webhook ligado). Abrir este programa o tiraria do ar.")
    app: Application = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(MessageHandler(filters.TEXT, on_texto))
    if CHAT_ID:
        app.job_queue.run_repeating(tick, interval=60, first=5)
    logging.info("Bot rodando no modo teste. Ctrl+C para parar.")
    app.run_polling()


if __name__ == "__main__":
    main()
