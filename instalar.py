"""Instalador: faz perguntas simples, monta o .env e o config.toml, confere tudo e coloca o bot no ar.

Uso: dê dois cliques no instalar.bat (Windows) ou rode  python instalar.py
Pode parar no meio (Ctrl+C) e rodar de novo: o que já foi respondido fica guardado.
As senhas ficam só no arquivo .env, neste computador.
"""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

import requests

import verificar
from financas import engine as e

BASE = Path(__file__).parent


# ---------------------------------------------------------------- config.toml (funções puras)

def montar_config(modelo: str, dados: dict, hoje: date) -> str:
    """Troca os valores do config.exemplo.toml pelas respostas, mantendo os comentários."""
    def troca(texto: str, chave: str, valor) -> str:
        novo, n = re.subn(rf"(?m)^({chave}\s*=\s*)[^\s#]+", lambda m: m[1] + str(valor), texto, count=1)
        assert n == 1, chave
        return novo

    t = modelo
    t = troca(t, "dia_pagamento", dados["dia"])
    for chave in ("renda", "vr", "va", "reserva", "custo_mensal"):
        t = troca(t, chave, f"{dados[chave]:.2f}")
    fixos = "".join(f'"{nome}" = {valor:.2f}\n' for nome, valor in dados["fixos"].items())
    t, n = re.subn(r"(?ms)^\[fixos\]\n.*?\n(?=\s*(?:#|\[))", lambda m: "[fixos]\n" + fixos + "\n", t, count=1)
    assert n == 1, "fixos"
    # O fundo de imprevistos começa no próximo salário: assim o "/inicio 1200" de hoje vale os 1.200 inteiros
    c = e.ciclo_de(hoje, dados["dia"])
    inicio = c.inicio if c.inicio == hoje else e.ciclo_seguinte(c, dados["dia"]).inicio
    t = troca(t, "desde", inicio.isoformat())
    return troca(t, "fgts_data", hoje.isoformat())


def ler_conta(texto: str) -> tuple[str, float] | None:
    """'aluguel 1.200' ou 'R$ 90 luz' → ('aluguel', 1200.0)."""
    toks = [t for t in texto.replace('"', "").replace("\\", "").split() if t.lower() not in ("r$", "reais")]
    i = next((i for i in range(len(toks) - 1, -1, -1) if (e.parse_valor(toks[i]) or 0) > 0), None)
    nome = " ".join(t for j, t in enumerate(toks) if j != i).strip(" :-=").lower()
    return (nome, e.parse_valor(toks[i])) if i is not None and nome else None


# ---------------------------------------------------------------- perguntas

def perguntar(texto: str, padrao: str = "") -> str:
    return input(f"{texto}{f' [{padrao}]' if padrao else ''}: ").strip().strip('"') or padrao


def sim(texto: str) -> bool:
    while True:
        r = input(f"{texto} (s/n): ").strip().lower()
        if r in ("s", "sim", "n", "nao", "não"):
            return r.startswith("s")
        print("  Responda s (sim) ou n (não).")


def dinheiro(texto: str, padrao: float | None = None) -> float:
    while True:
        r = perguntar(texto, "" if padrao is None else f"{padrao:.0f}").lower().replace("r$", "").strip()
        v = e.parse_valor(r)
        if v is not None and v >= 0:
            return v
        print("  Não entendi. Escreva só o número, por exemplo 1200 ou 1.200,50.")


def dia_do_mes(texto: str) -> int:
    while True:
        r = perguntar(texto)
        if r.isdigit() and 1 <= int(r) <= 31:
            return int(r)
        print("  Escreva um dia do mês, de 1 a 31.")


def perguntar_config() -> dict:
    print("\n💰 Agora o seu dinheiro. Pode arredondar: dá para mudar tudo depois.\n")
    dados = {"renda": dinheiro("Quanto cai na sua conta por mês (salário líquido)?"),
             "dia": dia_do_mes("Em que dia do mês cai?"), "fixos": {}}
    print("\nSuas contas fixas do mês: aluguel, luz, internet, celular, academia, streaming…")
    print("Uma por linha, com o valor. Exemplo:  aluguel 1200")
    print("Aperte Enter sem escrever nada quando acabar.")
    while True:
        r = input("  conta: ").strip()
        if not r:
            break
        conta = ler_conta(r)
        if not conta:
            print("  Escreva o nome e o valor, por exemplo:  luz 90")
            continue
        dados["fixos"][conta[0]] = conta[1]
        total = sum(dados["fixos"].values())
        print(f"    ✓ {conta[0]}: {e.brl(conta[1])} (total {e.brl(total)}; sobram {e.brl(dados['renda'] - total)})")
    print()
    dados["vr"] = dinheiro("Vale-refeição por mês (0 se não tiver)?", 0)
    dados["va"] = dinheiro("Vale-alimentação por mês (0 se não tiver)?", 0)
    dados["reserva"] = dinheiro("Quanto você tem guardado hoje (0 se nada)?", 0)
    total = sum(dados["fixos"].values())
    dados["custo_mensal"] = max(1.0, round(total + 0.6 * max(0.0, dados["renda"] - total), -1))
    return dados


# ---------------------------------------------------------------- senhas

def gravar_env(env: dict[str, str]) -> None:
    (BASE / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")


def _api(token: str, metodo: str, **dados) -> dict:
    """Chamada ao Telegram. Erro de rede vira {}, sem mostrar o endereço (ele contém o token)."""
    try:
        return requests.post(f"https://api.telegram.org/bot{token}/{metodo}", json=dados, timeout=20).json()
    except (requests.RequestException, ValueError):
        return {}


def passo_telegram(env: dict[str, str]) -> None:
    print("\n🤖 Passo 1 de 3: o bot no Telegram\n")
    bot = _api(env["TELEGRAM_TOKEN"], "getMe") if env.get("TELEGRAM_TOKEN") else {}
    if not bot.get("ok"):
        print("1. No Telegram, procure por @BotFather (tem o selo azul) e mande  /newbot")
        print("2. Escolha um nome e depois um usuário que termine em bot.")
        print("3. Ele responde com um token, parecido com 123456789:AAxxxx. Copie inteiro.\n")
    while not bot.get("ok"):
        token = re.sub(r"\s", "", perguntar("Cole o token aqui (botão direito do mouse cola)"))
        if not re.fullmatch(r"\d{6,}:[\w-]{30,}", token):
            print("  Isso não parece um token completo. Copie tudo, inclusive os números e os dois-pontos.")
            continue
        bot = _api(token, "getMe")
        if bot.get("ok"):
            env["TELEGRAM_TOKEN"] = token
            gravar_env(env)
        else:
            print("  O Telegram não aceitou (ou a internet falhou). Confira e tente de novo.")
    usuario = bot["result"]["username"]
    print(f"✅ Bot encontrado: @{usuario}")
    if env.get("CHAT_ID"):
        return
    print(f"\nAgora o bot precisa saber quem é o dono. Abra  https://t.me/{usuario}  e mande  oi")
    while not env.get("CHAT_ID"):
        input("Depois de mandar, aperte Enter aqui… ")
        resp = _api(env["TELEGRAM_TOKEN"], "getUpdates")
        pessoas = {}
        for u in resp.get("result") or []:
            chat = (u.get("message") or {}).get("chat") or {}
            if chat.get("type") == "private":
                pessoas[chat["id"]] = " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
        for cid, nome in pessoas.items():
            if sim(f"Recebi uma mensagem de {nome or 'alguém sem nome'}. É você?"):
                env["CHAT_ID"] = str(cid)
                gravar_env(env)
                print("✅ Pronto: o bot só vai responder a você.")
                break
        else:
            if resp.get("error_code") == 409:   # já há um site ligado a este bot: ele mesmo responde o número
                print("Este bot já está ligado a um site. Depois do envio, mande 'oi': ele responde o seu número.")
                return
            if not sim("Não achei a sua mensagem. Tentar de novo?"):
                print("Tudo bem: depois do envio, mande 'oi' ao bot e ele responde o seu número.")
                return


def passo_pythonanywhere(env: dict[str, str]) -> None:
    print("\n☁️ Passo 2 de 3: a casa do bot na internet (PythonAnywhere)\n")

    def estado() -> str:
        return next((t for n, t in verificar.checar_online(BASE) if t.startswith("PythonAnywhere") and n == verificar.OK), "")

    if env.get("PA_USERNAME") and env.get("PA_API_TOKEN") and (ok := estado()):
        print(f"✅ {ok}")
        return
    print("1. Crie uma conta grátis (plano Beginner) em  https://www.pythonanywhere.com")
    print("2. Lá dentro, clique em Account (no alto, à direita) → API Token → Create a new API token.\n")
    while True:
        env["PA_USERNAME"] = perguntar("Seu nome de usuário no PythonAnywhere (não é o e-mail)")
        env["PA_API_TOKEN"] = re.sub(r"\s", "", perguntar("Cole o API token"))
        if not re.fullmatch(r"\w+", env["PA_USERNAME"]) or not re.fullmatch(r"[0-9a-fA-F]{30,}", env["PA_API_TOKEN"]):
            print("  O usuário só tem letras e números, e o token é um código comprido. Confira os dois.\n")
            continue
        for host in ("", "eu.pythonanywhere.com"):   # tenta a conta normal e depois a europeia
            env.pop("PA_HOST", None)
            if host:
                env["PA_HOST"] = host
            gravar_env(env)
            if ok := estado():
                print(f"✅ {ok}")
                return
        env.pop("PA_HOST", None)
        gravar_env(env)
        print("  O PythonAnywhere não aceitou (ou a internet falhou). Confira os dois e tente de novo.\n")


def passo_config(hoje: date) -> None:
    print("\n📋 Passo 3 de 3: os seus números")
    destino = BASE / "config.toml"
    if destino.exists():
        if not verificar.tem_erro(verificar.checar_config(BASE)):
            verificar.mostrar(verificar.checar_config(BASE))
        if sim("\nVocê já tem um config.toml. Quer continuar com ele?"):
            return
        antigo = BASE / f"config.antigo-{hoje.isoformat()}.toml"
        n = 2
        while antigo.exists():
            antigo, n = BASE / f"config.antigo-{hoje.isoformat()}-{n}.toml", n + 1
        destino.rename(antigo)
        print(f"Guardei o anterior em {antigo.name}.")
    modelo = (BASE / "config.exemplo.toml").read_text(encoding="utf-8-sig")
    while True:
        dados = perguntar_config()
        if dados["renda"] <= sum(dados["fixos"].values()):
            print("\n⚠️ As contas fixas passam do salário, então não sobra nada para dividir. Vamos rever os números.")
            continue
        destino.write_text(montar_config(modelo, dados, hoje), encoding="utf-8")
        print()
        verificar.mostrar(verificar.checar_config(BASE, hoje))
        if sim("\nFaz sentido?"):
            return
        print("Sem problema, vamos de novo.")


def main() -> None:
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    print("👋 Vou montar o seu bot de finanças. Leva uns 20 minutos, e dá para parar e voltar depois.")
    print("   As senhas ficam só neste computador, no arquivo .env. Não mande esse arquivo para ninguém.")
    env = verificar.ler_env(BASE / ".env") if (BASE / ".env").exists() else {}
    env = {k: v for k, v in env.items() if v and not v.startswith(("cole_aqui", "seu_usuario"))}
    try:
        passo_telegram(env)
        passo_pythonanywhere(env)
        passo_config(date.today())
        if not sim("\n🚀 Tudo pronto. Colocar o bot no ar agora?"):
            print(f"Quando quiser: abra o instalador de novo ou rode  {verificar.PYTHON} deploy_pa.py")
            return
        import deploy_pa
        deploy_pa.main()
    except (KeyboardInterrupt, EOFError):
        print("\n\nParei aqui. Rode o instalador de novo para continuar: as senhas aceitas ficaram guardadas.")


if __name__ == "__main__":
    main()
