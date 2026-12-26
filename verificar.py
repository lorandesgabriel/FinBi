"""Confere se o SEU .env e o SEU config.toml estão certos, e diz em português o que falta.

Uso:  python verificar.py            confere tudo, inclusive se os tokens funcionam (precisa de internet)
      python verificar.py --offline  confere só os arquivos
Nunca mostra senhas nem tokens. O deploy roda a parte offline sozinho antes de enviar.
"""
from __future__ import annotations

import re
import sys
import tomllib
from datetime import date
from pathlib import Path

BASE = Path(__file__).parent
ERRO, AVISO, OK = "❌", "⚠️", "✅"
INSTALADOR = "instalar.bat" if sys.platform == "win32" else "instalar.py"
OBRIGATORIAS = ("dia_pagamento", "renda", "fixos", "pesos")
SECOES = {"fixos", "fixos_mudancas", "pesos", "imprevistos", "carrego", "arrocho", "alerta", "seguranca", "espelho",
          "plr", "apartamento", "conciliacao", "pluggy", "milhas", "categorias", "lembretes", "ferias", "parcelas",
          "satelite", "antes"}


def ler_env(caminho: Path) -> dict[str, str]:
    env = {}
    for linha in caminho.read_text(encoding="utf-8-sig").splitlines():
        if "=" in linha and not linha.lstrip().startswith("#"):
            k, v = linha.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def _arquivo(base: Path, nome: str, modelo: str) -> tuple[str, str] | None:
    if (base / nome).exists():
        return None
    if (base / f"{nome}.txt").exists():
        return ERRO, f"O arquivo se chama {nome}.txt, mas tem de ser {nome} (sem o .txt no fim). Renomeie."
    return ERRO, f"Falta o arquivo {nome}. Rode o instalador (python instalar.py) ou copie o {modelo} para {nome}."


def checar_env(base: Path = BASE) -> list[tuple[str, str]]:
    if falta := _arquivo(base, ".env", ".env.example"):
        return [falta]
    env, r = ler_env(base / ".env"), []
    if not re.fullmatch(r"\d{6,}:[\w-]{30,}", env.get("TELEGRAM_TOKEN", "")):
        r.append((ERRO, "TELEGRAM_TOKEN: falta ou está incompleto. É o texto que o @BotFather manda, "
                        "com números, dois-pontos e letras, sem espaços nem aspas."))
    user = env.get("PA_USERNAME", "")
    if not user or user.startswith("seu_usuario"):
        r.append((ERRO, "PA_USERNAME: falta o seu usuário do PythonAnywhere."))
    elif not re.fullmatch(r"\w+", user):
        r.append((ERRO, "PA_USERNAME: é o nome de usuário do PythonAnywhere, não o e-mail nem o endereço do site."))
    if not re.fullmatch(r"[0-9a-fA-F]{30,}", env.get("PA_API_TOKEN", "")):
        r.append((ERRO, "PA_API_TOKEN: falta ou está incompleto. Fica no PythonAnywhere, em Account → API Token."))
    chat = env.get("CHAT_ID", "")
    if not chat:
        r.append((AVISO, "CHAT_ID vazio: depois do deploy, mande 'oi' ao bot. Ele responde o seu número; "
                         f"abra o {INSTALADOR} de novo e cole o número."))
    elif not re.fullmatch(r"-?\d+", chat):
        r.append((ERRO, "CHAT_ID: tem de ser só números (não é o seu @usuario)."))
    pluggy = [k for k in ("PLUGGY_CLIENT_ID", "PLUGGY_CLIENT_SECRET", "PLUGGY_ITEM_IDS") if env.get(k)]
    if 0 < len(pluggy) < 3:
        r.append((AVISO, "Pluggy pela metade: preencha as três linhas PLUGGY_ ou deixe as três vazias."))
    return r or [(OK, ".env preenchido")]


def checar_config(base: Path = BASE, hoje: date | None = None) -> list[tuple[str, str]]:
    if falta := _arquivo(base, "config.toml", "config.exemplo.toml"):
        return [falta]
    texto = (base / "config.toml").read_text(encoding="utf-8-sig")
    try:
        raw = tomllib.loads(texto)
    except tomllib.TOMLDecodeError as erro:
        m = re.search(r"line (\d+)", str(erro))
        onde, trecho = "", ""
        if m:
            n = int(m[1])
            linhas = texto.splitlines()
            onde = f" na linha {n}"
            trecho = f"\n   → {linhas[n - 1].strip()[:80]}" if n <= len(linhas) else ""
        return [(ERRO, f"config.toml: não consegui ler{onde}.{trecho}\n"
                       "   Causas comuns: vírgula em número (escreva 1500.50, sem ponto de milhar), aspas que "
                       "faltam em texto ou a mesma linha repetida.")]
    faltam = [k for k in OBRIGATORIAS if k not in raw]
    if faltam:
        return [(ERRO, f"config.toml: falta {', '.join(faltam)}. Compare com o config.exemplo.toml.")]
    r = []
    dia, renda = raw["dia_pagamento"], raw["renda"]
    if not isinstance(dia, int) or not 1 <= dia <= 31:
        r.append((ERRO, "dia_pagamento: tem de ser um dia do mês, de 1 a 31."))
    if not isinstance(renda, (int, float)) or renda <= 0:
        r.append((ERRO, "renda: escreva só o número, sem aspas e sem R$ (ex.: 3200.00)."))
    for nome, v in raw["fixos"].items():
        if not isinstance(v, (int, float)):
            r.append((ERRO, f"[fixos] {nome}: escreva só o número, sem aspas e sem R$ (ex.: 90.00)."))
    for s in raw:
        if isinstance(raw[s], (dict, list)) and s not in SECOES and s != "creditos_adiantados":
            r.append((AVISO, f"[{s}]: não conheço essa seção e vou ignorá-la. Erro de digitação?"))
    if r and any(n == ERRO for n, _ in r):
        return r
    try:
        from financas.config import carregar
        from financas.app import Financas
        from financas.db import DB
        from financas import engine as e
        cfg, ex = carregar(base / "config.toml")
        db = DB(":memory:")
        try:
            c = e.ciclo_de(hoje or date.today(), cfg.dia_pagamento)
            seguinte = e.ciclo_seguinte(c, cfg.dia_pagamento)
            p = Financas(cfg, ex, db).plano(seguinte.inicio)
        finally:
            db.close()
    except KeyError as erro:
        return r + [(ERRO, f"config.toml: falta {erro}. Compare com o config.exemplo.toml.")]
    except (TypeError, ValueError, AttributeError) as erro:
        return r + [(ERRO, f"config.toml: há um valor no formato errado ({erro}). Números sem aspas; "
                           "datas como 2027-01-31.")]
    if p.livre <= 0:
        return r + [(ERRO, f"As contas não fecham: sobra {e.brl(p.livre)} por mês para gastar. "
                           "Confira o salário (renda), as contas ([fixos]) e quanto quer guardar (poupanca).")]
    cota = {d.weekday(): e.cota(cfg, p, d) for d in p.dias()}
    linhas = [("  Salário", cfg.renda, ""), ("− Contas fixas", cfg.total_fixos_em(seguinte), "")]
    if p.parcelas:
        linhas.append(("− Parcelas", p.parcelas, ""))
    linhas.append(("− Guardar", cfg.poupanca_em(seguinte), "o bot só desconta; quem transfere é você"))
    if p.imprevisto:
        linhas.append(("− Imprevistos", p.imprevisto, f"multa, conserto… até juntar {e.brl(ex.imprevisto_meta)}"))
    linhas.append(("= Para gastar", p.livre, ""))
    r.append((OK, "config.toml lido. Confira se faz sentido, num mês inteiro:\n"
                  + "".join(f"   {n:<15}{e.brl(v):>13}{f'  ({nota})' if nota else ''}\n" for n, v, nota in linhas) +
                  f"   Dá uns {e.brl(cota[1])} numa terça e {e.brl(cota[5])} num sábado."))
    exemplo = base / "config.exemplo.toml"
    if exemplo.exists():
        modelo = tomllib.loads(exemplo.read_text(encoding="utf-8-sig"))
        if raw["renda"] == modelo["renda"] and raw["fixos"] == modelo["fixos"]:
            r.append((AVISO, "A renda e os fixos ainda são os do exemplo. Troque pelos seus."))
    return r


def checar_online(base: Path = BASE) -> list[tuple[str, str]]:
    """Os tokens funcionam? Erro de rede vira aviso; o texto do erro não aparece (o endereço tem o token)."""
    import requests
    env, r = ler_env(base / ".env"), []
    try:
        j = requests.get(f"https://api.telegram.org/bot{env['TELEGRAM_TOKEN']}/getMe", timeout=15).json()
        r.append((OK, f"Telegram: o bot é o @{j['result']['username']}") if j.get("ok") else
                 (ERRO, "Telegram: o token não foi aceito. Copie de novo da conversa com o @BotFather."))
    except (requests.RequestException, ValueError):
        r.append((AVISO, "Telegram: não consegui conectar para conferir o token. Tente de novo em um minuto."))
    host, user = env.get("PA_HOST") or "www.pythonanywhere.com", env["PA_USERNAME"]
    try:
        s = requests.get(f"https://{host}/api/v0/user/{user}/webapps/", timeout=15,
                         headers={"Authorization": f"Token {env['PA_API_TOKEN']}"}).status_code
        if s == 200:
            r.append((OK, f"PythonAnywhere: entrei na conta {user}"))
        elif s in (401, 403, 404):
            r.append((ERRO, "PythonAnywhere: usuário ou token não foi aceito. Confira os dois. "
                            "Se a sua conta é da Europa, preencha também PA_HOST=eu.pythonanywhere.com."))
        else:
            r.append((AVISO, f"PythonAnywhere: respondeu {s}. Tente de novo em um minuto."))
    except requests.RequestException:
        r.append((AVISO, "PythonAnywhere: não consegui conectar para conferir. Tente de novo em um minuto."))
    return r


def tem_erro(resultado: list[tuple[str, str]]) -> bool:
    return any(n == ERRO for n, _ in resultado)


def mostrar(resultado: list[tuple[str, str]]) -> None:
    for nivel, texto in resultado:
        print(f"{nivel} {texto}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    env, cfg = checar_env(), checar_config()
    mostrar(env + cfg)
    online = []
    if "--offline" not in sys.argv and not tem_erro(env):
        online = checar_online()
        mostrar(online)
    if tem_erro(env + cfg + online):
        sys.exit("\nCorrija os itens com ❌ e rode de novo.")
    print(f"\n👍 Tudo certo. Para enviar ao bot, abra o {INSTALADOR} e escolha Colocar no ar.")


if __name__ == "__main__":
    main()
