"""Versão nuvem (PythonAnywhere): Flask recebe o webhook do Telegram e o cron externo.

Rotas:
  POST /telegram     webhook do Telegram (protegido pelo header secreto)
  GET  /tasks/tick   cron externo a cada 15 min (?token=TASKS_TOKEN)
  GET  /             health check
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from flask import Flask, abort, request

from financas import backup
from financas.app import Financas
from financas.config import carregar
from financas.db import DB
from financas.engine import parse_valor
from financas.pluggy import Pluggy
from financas.rotas import TAREFAS_COM_EFEITO, aviso_saude, marcar_tick, responder, tarefas_devidas

BASE = Path(__file__).parent
TZ = ZoneInfo("America/Sao_Paulo")


def _carregar_env() -> None:
    env = BASE / ".env"
    if env.exists():
        for linha in env.read_text(encoding="utf-8").splitlines():
            if "=" in linha and not linha.lstrip().startswith("#"):
                k, v = linha.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_carregar_env()
TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
TASKS_TOKEN = os.environ.get("TASKS_TOKEN", "")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024  # nenhuma rota precisa de mais que isso


@app.after_request
def _cabecalhos(resp):
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp
log = logging.getLogger("financas")


def _fin() -> Financas:
    cfg, ex = carregar(os.environ.get("FINANCAS_CONFIG") or BASE / "config.toml")
    return Financas(cfg, ex, DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db"),
                    banco=Pluggy.do_ambiente())


def _post(url: str, payload: dict) -> requests.Response:
    """O proxy do PythonAnywhere às vezes devolve 503 ao falar com o Telegram: tenta de novo."""
    for tentativa in range(3):
        try:
            return requests.post(url, json=payload, timeout=15)
        except requests.RequestException:
            if tentativa == 2:
                raise
            time.sleep(1 + tentativa)
    raise RuntimeError("inalcançável")


def _registrar_falha(motivo: str, avisar: bool = False) -> None:
    """Guarda a falha/acesso negado no banco (opcoes 'erro_envio:<data-hora>') para dar para ler depois,
    já que o log do PythonAnywhere é difícil de consultar. Mantém só as últimas 30. Sem segredos.
    avisar=True: também deixa uma pendência ('falha_nao_avisada') que o próximo envio bem-sucedido
    transforma em aviso no Telegram (não dá para avisar enquanto o próprio Telegram está fora)."""
    try:
        db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
        try:
            agora = datetime.now(TZ).isoformat(timespec='seconds')
            db.set_opcao(f"erro_envio:{agora}", motivo[:300])
            if avisar and not db.opcao("falha_nao_avisada"):  # guarda a primeira: é o início do problema
                db.set_opcao("falha_nao_avisada", f"{agora[11:16]} · {motivo[:120]}")
            db.con.execute("DELETE FROM opcoes WHERE chave LIKE 'erro_envio:%' AND chave NOT IN "
                           "(SELECT chave FROM opcoes WHERE chave LIKE 'erro_envio:%' "
                           "ORDER BY chave DESC LIMIT 30)")
            db.con.commit()
        finally:
            db.close()
    except Exception:
        log.exception("Não consegui gravar a falha no banco")


def _avisar_falha_pendente() -> None:
    """Depois de um envio que deu certo: se houve falha antes, conta uma vez (o aviso não se repete nem
    gera outro aviso se ele mesmo falhar: a pendência é apagada antes de tentar)."""
    try:
        db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
        try:
            pend = db.opcao("falha_nao_avisada")
            if not pend:
                return
            db.apagar_opcao("falha_nao_avisada")
        finally:
            db.close()
    except Exception:
        return
    enviar(f"⚠️ Houve falha ao enviar mensagem do bot (a partir das {pend}). "
           "Se faltou algum aviso ou gasto seu, confira os lançamentos do dia; as mensagens agendadas são reenviadas sozinhas.",
           _aviso=True)


def _guardar_para_reenvio(texto: str) -> None:
    """Resposta que não saiu (ProxyError etc.): fica na fila (opcoes 'reenviar:<data-hora>') e sai no
    próximo envio que der certo ou no tick de 15 min. Mantém só as últimas 5."""
    try:
        db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
        try:
            agora = datetime.now(TZ).isoformat(timespec="seconds")
            db.set_opcao(f"reenviar:{agora}", texto[:3500])
            db.con.execute("DELETE FROM opcoes WHERE chave LIKE 'reenviar:%' AND chave NOT IN "
                           "(SELECT chave FROM opcoes WHERE chave LIKE 'reenviar:%' ORDER BY chave DESC LIMIT 5)")
            db.con.commit()
        finally:
            db.close()
    except Exception:
        log.exception("Não consegui guardar a resposta para reenvio")


def _fila_pendente() -> list[tuple[str, str]]:
    """(chave, texto) das respostas guardadas, da mais antiga para a mais nova."""
    try:
        db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
        try:
            return db.con.execute("SELECT chave, valor FROM opcoes WHERE chave LIKE 'reenviar:%' "
                                  "ORDER BY chave").fetchall()
        finally:
            db.close()
    except Exception:
        return []


def _limpar_fila(chaves: list[str]) -> None:
    try:
        db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
        try:
            for chave in chaves:
                db.apagar_opcao(chave)
        finally:
            db.close()
    except Exception:
        log.exception("Não consegui limpar a fila de reenvio")


def _atrasada(chave: str, texto: str) -> str:
    return f"⏳ Resposta atrasada (das {chave.split('T')[-1][:5]}):\n{texto}"


def reenviar_pendentes() -> int:
    """Manda as respostas que ficaram na fila, na ordem. A chave é apagada antes de tentar: se o
    reenvio falhar, enviar() guarda de novo (sem laço). Devolve quantas tentou."""
    fila = _fila_pendente()
    _limpar_fila([c for c, _ in fila])
    for chave, texto in fila:
        if not enviar(_atrasada(chave, texto), _reenvio=True):
            break  # Telegram ainda fora: o resto espera o próximo tick
    return len(fila)


def _markdown_seguro(texto: str) -> bool:
    """No Markdown do Telegram, * _ ` sem par fazem a mensagem inteira ser recusada. Na resposta direta
    do webhook não há como saber da recusa, então só usamos Markdown quando os pares fecham."""
    return all(texto.count(c) % 2 == 0 for c in "*_`") and "[" not in texto


def _caber(texto: str, limite: int = 4000) -> str:
    """Acima de 4096 o Telegram recusa a mensagem inteira (emoji conta 2). Corta no fim de uma linha e diz que cortou."""
    def tamanho(t: str) -> int:
        return len(t.encode("utf-16-le")) // 2
    if tamanho(texto) <= limite:
        return texto
    texto = texto.encode("utf-16-le")[:limite * 2].decode("utf-16-le", "ignore")
    corte = texto.rfind("\n")
    return (texto[:corte] if corte > limite // 2 else texto) + "\n… (cortei aqui: a mensagem ficou grande demais)"


def _inline(texto: str) -> dict:
    """Resposta direta ao webhook: o Telegram executa o sendMessage que vem no corpo do HTTP.
    Não abre conexão de saída, então não passa pelo proxy do PythonAnywhere que dá ProxyError.
    Se houver respostas atrasadas na fila, vão junto (e saem da fila)."""
    fila = _fila_pendente()
    partes = [_atrasada(c, t) for c, t in fila]
    if partes and len("\n\n".join(partes + [texto])) <= 3800:
        _limpar_fila([c for c, _ in fila])
        texto = "\n\n".join(partes + [texto])
    texto = _caber(texto)
    corpo = {"method": "sendMessage", "chat_id": CHAT_ID, "text": texto}
    if _markdown_seguro(texto):
        corpo["parse_mode"] = "Markdown"
    return corpo


def enviar(texto: str, _aviso: bool = False, _guardar: bool = True, _reenvio: bool = False) -> bool:
    """Nunca levanta erro: se o envio falhar, o gasto já foi gravado e uma 500 faria o
    Telegram reenviar a mensagem e duplicar o gasto. Resposta que falha vai para a fila de reenvio
    (_guardar=False para as agendadas que o tick pode gerar de novo sozinho)."""
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    texto = _caber(texto)
    try:
        r = _post(url, {"chat_id": CHAT_ID, "text": texto, "parse_mode": "Markdown"})
        if r.status_code == 400:  # Markdown inválido → manda texto puro
            r = _post(url, {"chat_id": CHAT_ID, "text": texto})
    except requests.RequestException as e:
        log.error("Não consegui falar com o Telegram: %s", type(e).__name__)
        _registrar_falha(f"sem conexão com o Telegram: {type(e).__name__}", avisar=not _aviso)
        if _guardar and not _aviso:
            _guardar_para_reenvio(texto)
        return False
    if not r.ok:
        log.error("Telegram respondeu %s: %s", r.status_code, r.text[:200])
        _registrar_falha(f"Telegram respondeu {r.status_code}: {r.text[:200]}", avisar=not _aviso)
        if _guardar and not _aviso and r.status_code >= 500:
            _guardar_para_reenvio(texto)
    elif not _aviso and not _reenvio:
        reenviar_pendentes()
        _avisar_falha_pendente()
    return r.ok


def _enviar_arquivo(caminho: Path, legenda: str) -> bool:
    try:
        with open(caminho, "rb") as f:
            r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendDocument", timeout=30,
                              data={"chat_id": CHAT_ID, "caption": legenda}, files={"document": f})
    except requests.RequestException as e:
        log.error("Não consegui enviar o backup: %s", type(e).__name__)
        return False
    return r.ok


def _backup(db: DB, agora: datetime) -> None:
    """Cópia diária (últimas 14 em backups/) depois das 3h; aos domingos manda a cópia para o
    seu Telegram, que fica fora do PythonAnywhere. Idempotente por dia; só avisa se der erro."""
    dia = agora.date()
    if agora.hour < 3:
        return
    chave, chave_tg = f"backup:{dia.isoformat()}", f"backup_tg:{dia.isoformat()}"
    try:
        if not db.opcao(chave):
            arq = backup.copiar(db.con, BASE / "backups", dia)
            n = backup.conferir(arq)
            db.set_opcao(chave, f"{n} gastos")
        if dia.weekday() == 6 and not db.opcao(chave_tg):
            arq = BASE / "backups" / f"{backup.PREFIXO}{dia.isoformat()}.db"
            if _enviar_arquivo(arq, f"💾 Backup semanal {dia.strftime('%d/%m/%Y')} ({db.opcao(chave)})"):
                db.set_opcao(chave_tg, "1")
    except Exception as e:  # nunca derruba o tick; avisa uma vez por dia
        log.exception("Falha no backup")
        if not db.opcao(f"backup_erro:{dia.isoformat()}"):
            db.set_opcao(f"backup_erro:{dia.isoformat()}", type(e).__name__)
            enviar(f"⚠️ O backup do banco falhou ({type(e).__name__}). Vale olhar o PythonAnywhere.")


def _negar(rota: str):
    """Acesso sem credencial válida: registra (sem o valor tentado) e responde 403."""
    _registrar_falha(f"acesso negado em {rota} (ip {request.headers.get('X-Forwarded-For', request.remote_addr)})")
    abort(403)


def _igual(a: str, b: str) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(a, b)


@app.get("/")
def health():
    return "ok"


@app.post("/telegram")
def telegram():
    if not _igual(request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), WEBHOOK_SECRET):
        _negar("/telegram")
    upd = request.get_json(silent=True) or {}
    editada = "message" not in upd and "edited_message" in upd
    msg = upd.get("message") or upd.get("edited_message")
    if msg and not CHAT_ID and msg.get("chat", {}).get("id"):
        # instalação nova: o dono ainda não pôs o CHAT_ID no .env. Responde o número uma vez por mensagem.
        return {"method": "sendMessage", "chat_id": msg["chat"]["id"],
                "text": f"Seu CHAT_ID é {msg['chat']['id']}. Copie esse número, abra o instalar.bat de novo no "
                        "computador e cole quando ele pedir. Até lá, o bot não registra nada."}
    if not msg or str(msg.get("chat", {}).get("id")) != CHAT_ID or "text" not in msg:
        return "ignorado"
    fin = _fin()
    try:
        # o Telegram reenvia a mesma atualização se demorarmos a responder: sem isso o gasto duplicava.
        # Guarda os últimos ids vistos, não o maior: depois de uma semana sem mensagens o Telegram recomeça a
        # numeração, e se ela recomeçasse mais baixa o bot ignoraria tudo em silêncio.
        uid = upd.get("update_id")
        if isinstance(uid, int):
            vistos = json.loads(fin.db.opcao("updates_vistos") or "[]")
            if uid in vistos:
                return "duplicado"
            fin.db.set_opcao("updates_vistos", json.dumps((vistos + [uid])[-100:]))
        if editada:  # reprocessar uma edição lançaria o gasto de novo
            resposta = ("✏️ Não reprocesso mensagens editadas (duplicaria o gasto). "
                        "O lançamento original continua valendo.")
        else:
            try:
                resposta = responder(fin, msg["text"], datetime.now(TZ).date())
                resposta += aviso_saude(fin.db, datetime.now(TZ))
            except Exception as erro:  # 500 faria o Telegram reenviar e o gasto poderia duplicar
                log.exception("Erro ao responder")
                _registrar_falha(f"erro ao processar mensagem: {type(erro).__name__}")  # só o tipo: a mensagem pode ter segredos
                resposta = (f"⚠️ Deu erro ao processar ({type(erro).__name__}). Pode ser que o lançamento tenha sido "
                            "gravado: confira os lançamentos do dia antes de mandar de novo.")
    finally:
        fin.db.close()
    return _inline(resposta)


@app.get("/atalho/ping")
def atalho_ping():
    """Teste de conexão do iPhone: abra no Safari ou use 'Obter Conteúdo do URL' (GET). Sem token, sem dados."""
    _marcar_atalho("ping")
    return "pong"


def _marcar_atalho(resultado: str) -> None:
    """Guarda quando o iPhone chegou ao servidor pela última vez (opcoes 'atalho_ultimo'), para depurar."""
    try:
        db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
        try:
            db.set_opcao("atalho_ultimo", f"{datetime.now(TZ).isoformat(timespec='seconds')} {resultado}")
        finally:
            db.close()
    except Exception:  # depuração nunca derruba o registro do gasto
        pass


def _cartao_do_atalho(nome) -> tuple[str, str, str]:
    """Nome do cartão na Carteira (ex.: "Itaú Visa Gold", "Ticket Alimentação") →
    (código gravado no gasto, rótulo do aviso, carteira: "va", "vr" ou "").
    Cartão desconhecido não grava código, mas o aviso mostra o nome que veio do iPhone."""
    palavras = re.findall(r"[^\W_]+", str(nome).lower().replace("ú", "u"))
    junto = " ".join(palavras)
    if "alimenta" in junto:                       # Ticket Alimentação: sai do VA, não do valor do dia
        return "", "Ticket Alimentação (VA)", "va"
    if "restaurante" in junto or "refei" in junto:
        return "", "Ticket Restaurante (VR)", "vr"
    if "latam" in palavras:
        return "latam", "LATAM", ""
    if "nubank" in palavras or "nu" in palavras:
        return "nubank", "Nubank", ""
    if "itau" in palavras:
        return "itau", "Itaú", ""
    return "", junto[:30], ""


_CHAVES_CARTAO = ("cartao", "cartão", "card", "cartao_nome", "nome_cartao")


def _campo_cartao(dados) -> str:
    """O nome do cartão, venha no campo 'cartao' ou com outra grafia ('Cartão', 'card')."""
    for chave, valor in dados.items():
        if str(chave).strip().lower() in _CHAVES_CARTAO and str(valor).strip():
            return str(valor)
    return ""


def _registrar_atalho(dados, cartao: str, resultado: str) -> None:
    """Guarda as últimas 30 chamadas do iPhone (opcoes 'atalho_log'): hora, cartão como veio, loja, valor e
    os nomes dos campos. Serve para ver o que o Atalho manda de verdade, sem perguntar. Nunca guarda o token."""
    try:
        db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
        try:
            log_ = json.loads(db.opcao("atalho_log") or "[]")
            log_.append({"t": datetime.now(TZ).isoformat(timespec="seconds"), "cartao": cartao[:60],
                         "comercio": str(dados.get("comercio", ""))[:60], "valor": str(dados.get("valor", ""))[:20],
                         "campos": sorted(str(k)[:20] for k in dados if str(k).lower() != "token")[:12],
                         "resultado": resultado})
            db.set_opcao("atalho_log", json.dumps(log_[-30:], ensure_ascii=False))
        finally:
            db.close()
    except Exception:  # depuração nunca derruba o registro do gasto
        pass


@app.post("/atalho/registrar")
def atalho_registrar():
    """Atalho do iPhone (automação de transação do Apple Pay) → registra o gasto.
    Corpo JSON: {"valor": "35,50", "comercio": "IFOOD", "cartao": "itau"} (cartao é opcional).
    Com "vr": "true" o gasto sai da carteira VR (Ticket), não do valor do dia.
    O token vai no header X-Token ou no campo "token" (não na URL, para não cair em log)."""
    dados = request.get_json(silent=True) or request.form or {}
    token = request.headers.get("X-Token", "") or str(dados.get("token", ""))
    if not _igual(token, TASKS_TOKEN):
        _negar("/atalho/registrar")
    valor = str(dados.get("valor", "")).strip().replace("R$", "").replace(" ", "").replace("\xa0", "")
    # "vr", "va" e "ontem" no nome da loja mudariam a carteira ou a data do gasto
    comercio = " ".join(p for p in re.findall(r"[^\W\d_][\w'-]*", str(dados.get("comercio", "")))
                        if p.lower() not in ("vr", "va", "ontem")) or "apple pay"
    nome_cartao = _campo_cartao(dados)
    codigo, rotulo, carteira = _cartao_do_atalho(nome_cartao)
    v = parse_valor(valor)
    if v is None or v <= 0:
        _marcar_atalho(f"valor inválido ({valor[:12]!r})")
        _registrar_atalho(dados, nome_cartao, "valor inválido")
        return {"erro": "valor inválido"}, 400
    if str(dados.get("vr", "")).strip().lower() in ("1", "true", "sim", "vr"):
        carteira = "vr"
    texto = f"{carteira + ' ' if carteira else ''}{valor} {comercio}{f' cartao:{codigo}' if codigo else ''}"
    fin = None
    try:
        fin = _fin()
        resposta = responder(fin, texto, datetime.now(TZ).date(), pode_confirmar=False)
        resposta += aviso_saude(fin.db, datetime.now(TZ))
    except Exception as erro:  # compra em vale não passa pelo banco: se sumisse aqui, ninguém mais a traria
        log.exception("Erro no Apple Pay")
        _registrar_falha(f"erro no Apple Pay: {type(erro).__name__}")
        _registrar_atalho(dados, nome_cartao, f"erro {type(erro).__name__}")
        enviar(f"⚠️ Apple Pay: deu erro ao lançar {valor} em {comercio} ({type(erro).__name__}). "
               "Confira os lançamentos do dia: pode não ter entrado.")
        return {"erro": "falha ao registrar"}, 500
    finally:
        if fin:
            fin.db.close()
    sem_cartao = "" if nome_cartao else "\n(o iPhone não mandou o cartão: saiu do valor do dia)"
    enviar(f"📲 Apple Pay{f' · {rotulo}' if rotulo else ''}\n{resposta}{sem_cartao}")
    _marcar_atalho("ok")
    _registrar_atalho(dados, nome_cartao, "ok")
    return {"ok": True}


@app.get("/tasks/saude")
def saude():
    """Para o deploy_pa.py conferir se o cron está chamando o tick (só datas, nada pessoal)."""
    if not _igual(request.headers.get("X-Token", ""), TASKS_TOKEN):
        _negar("/tasks/saude")
    fin = _fin()
    try:
        ultimo = fin.db.ultimo_enviado()
        return {"tick_ultimo": fin.db.opcao("tick_ultimo"), "ultimo_enviado": ultimo.isoformat() if ultimo else None,
                "aviso": aviso_saude(fin.db, datetime.now(TZ)).strip()}
    finally:
        fin.db.close()


@app.get("/tasks/tick")
def tick():
    # header X-Token é o preferido (não vai para o log de acesso); ?token= segue valendo
    token = request.headers.get("X-Token", "") or request.args.get("token", "")
    if not _igual(token, TASKS_TOKEN):
        _negar("/tasks/tick")
    fin = _fin()
    hoje = datetime.now(TZ).date().isoformat()
    try:
        marcar_tick(fin.db, datetime.now(TZ))
        reenviar_pendentes()
        devidas = tarefas_devidas(fin, datetime.now(TZ))
        enviados = []
        for nome, texto in devidas:
            com_efeito = nome in TAREFAS_COM_EFEITO
            if enviar(texto, _guardar=com_efeito):  # com efeito: se falhar, o texto pronto fica na fila
                enviados.append(nome)
            elif not com_efeito:  # falhou: desfaz a marca para o próximo tick (15 min) gerar de novo
                fin.db.apagar_opcao(f"enviado:{nome}:{hoje}")
        _backup(fin.db, datetime.now(TZ))
    finally:
        fin.db.close()
    return {"enviados": enviados}
