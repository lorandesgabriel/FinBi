"""Instalador: faz perguntas simples, monta o .env e o config.toml, confere tudo e coloca o bot no ar.

Uso: dê dois cliques no instalar.bat (Windows) ou rode  python instalar.py
Pode parar no meio (Ctrl+C) e rodar de novo: o que já foi respondido fica guardado.
Com tudo pronto, abrir de novo mostra um menu: mudar os números, ligar o banco, colocar no ar.
As senhas ficam só no arquivo .env, neste computador.
"""
from __future__ import annotations

import re
import sys
import tomllib
from datetime import date, timedelta
from pathlib import Path

import requests

import verificar
from financas import engine as e
from financas.pluggy import Pluggy, PluggyErro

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
    for chave in ("renda", "poupanca", "vr", "va", "reserva", "custo_mensal"):
        t = troca(t, chave, f"{dados[chave]:.2f}")
    fixos = "".join(f'"{nome}" = {valor:.2f}\n' for nome, valor in dados["fixos"].items())
    t, n = re.subn(r"(?ms)^\[fixos\]\n.*?\n(?=\s*(?:#|\[))", lambda m: "[fixos]\n" + fixos + "\n", t, count=1)
    assert n == 1, "fixos"
    # O fundo de imprevistos começa no próximo salário: assim o "/inicio 1200" de hoje vale os 1.200 inteiros
    c = e.ciclo_de(hoje, dados["dia"])
    inicio = c.inicio if c.inicio == hoje else e.ciclo_seguinte(c, dados["dia"]).inicio
    t = troca(t, "desde", inicio.isoformat())
    return troca(t, "fgts_data", hoje.isoformat())


def alterar_config(texto: str, renda: float, poupanca: float, fixos: dict[str, float], hoje: date) -> str:
    """Muda só esses três no config.toml da pessoa; o resto (comentários, seções dela) fica como está.
    Os números antigos vão para [[antes]]: os meses que já fecharam não são recalculados."""
    velho = tomllib.loads(texto)
    guardar = float(velho.get("poupanca", 0))
    if (renda, poupanca, fixos) == (velho["renda"], guardar, velho["fixos"]):
        return texto
    linhas, secao, saida = texto.splitlines(), "", []
    if "poupanca" not in velho:
        i = next(i for i, l in enumerate(linhas) if re.match(r"renda\s*=", l))
        linhas.insert(i + 1, "poupanca = 0.00")
    for l in linhas:
        if m := re.match(r"\s*\[+\s*([\w.]+)", l):
            secao = m[1]
            saida.append(l)
            if secao == "fixos":
                saida += [f'"{nome}" = {valor:.2f}' for nome, valor in fixos.items()]
        elif secao == "fixos" and l.strip() and not l.lstrip().startswith("#"):
            continue   # as contas antigas; as novas já entraram logo abaixo do título
        elif not secao and (m := re.match(r"((renda|poupanca)\s*=\s*)[^\s#]+(.*)", l)):
            saida.append(f"{m[1]}{renda if m[2] == 'renda' else poupanca:.2f}{m[3]}")
        else:
            saida.append(l)
    novo = "\n".join(saida).rstrip() + "\n"
    ate = e.ciclo_de(hoje, velho["dia_pagamento"]).inicio
    if all(str(a["ate"]) != ate.isoformat() for a in velho.get("antes", [])):   # 2ª mudança no mês: já guardado
        contas = ", ".join(f'"{n}" = {float(v):.2f}' for n, v in velho["fixos"].items())
        novo += (f"\n# Gravado pelo instalador: números dos meses que começaram antes desta data. Não apague.\n"
                 f"[[antes]]\nate = {ate.isoformat()}\nrenda = {float(velho['renda']):.2f}\n"
                 f"poupanca = {guardar:.2f}\nfixos = {{ {contas} }}\n")
    lido = tomllib.loads(novo)
    if (lido["renda"], lido["poupanca"], lido["fixos"]) != (renda, poupanca, fixos):
        raise ValueError("config.toml com formato inesperado")
    return novo


def ids_no_texto(texto: str) -> list[str]:
    """Os Item IDs (8-4-4-4-12) dentro do que foi colado, sem repetir."""
    achados = re.findall(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", texto.lower())
    return list(dict.fromkeys(achados))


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
        r = perguntar(texto, "" if padrao is None else f"{padrao:.2f}".replace(".00", "").replace(".", ",")).lower().replace("r$", "").strip()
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


def perguntar_contas(renda: float, fixos: dict[str, float]) -> dict[str, float]:
    fixos = dict(fixos)
    print("\nSuas contas fixas do mês: aluguel, luz, internet, celular, academia, streaming…")
    if fixos:
        for nome, valor in fixos.items():
            print(f"    • {nome}: {e.brl(valor)}")
        print("Para mudar ou incluir, escreva a conta e o valor:  luz 95")
        print("Para tirar:  tirar luz")
    else:
        print("Uma por linha, com o valor. Exemplo:  aluguel 1200")
    print("Aperte Enter sem escrever nada quando acabar.")
    while r := input("  conta: ").strip():
        if m := re.match(r"(?i)(?:tirar|apagar|remover)\s+(.+)", r):
            nome = next((n for n in fixos if n.lower() == m[1].strip().lower()), None)
            if nome is None:
                print("  Não achei essa conta. Escreva o nome igual ao da lista.")
                continue
            del fixos[nome]
            print(f"    ✓ tirei {nome}")
        elif conta := ler_conta(r):
            nome = next((n for n in fixos if n.lower() == conta[0]), conta[0])
            fixos[nome] = conta[1]
            print(f"    ✓ {nome}: {e.brl(conta[1])}")
        else:
            print("  Escreva o nome e o valor, por exemplo:  luz 90")
            continue
        total = sum(fixos.values())
        print(f"      total {e.brl(total)}; sobram {e.brl(renda - total)}")
    return fixos


def perguntar_guardar(sobra: float, padrao: float) -> float:
    """`sobra` = salário menos contas fixas e imprevistos."""
    print("\n🐷 Quanto você quer guardar por mês? O bot não mexe no seu dinheiro: ele só tira esse valor do que")
    print("   mostra para gastar. Quem transfere para a poupança é você.")
    while True:
        v = dinheiro("Quanto guardar por mês (0 se nada)?", padrao)
        if v < sobra:
            return v
        print(f"  Assim não sobra nada para gastar. Depois das contas e dos imprevistos, você tem {e.brl(sobra)}: "
              "escolha menos que isso.")


def perguntar_numeros(imprevistos: float, renda: float | None = None, poupanca: float = 0,
                      fixos: dict[str, float] | None = None) -> tuple[float, float, dict[str, float]]:
    """(salário, quanto guardar, contas). Com valores atuais, Enter mantém."""
    fixos = fixos or {}
    while True:
        renda = dinheiro("Quanto cai na sua conta por mês (salário líquido)?", renda)
        fixos = perguntar_contas(renda, fixos)
        sobra = round(renda - sum(fixos.values()) - imprevistos, 2)
        if sobra > 0:
            break
        print(f"\n⚠️ As contas fixas ({e.brl(sum(fixos.values()))}) mais {e.brl(imprevistos)} para imprevistos passam do "
              "salário: não sobra nada para dividir. Vamos rever os números.\n")
    return renda, perguntar_guardar(sobra, poupanca), fixos


def perguntar_config(imprevistos: float) -> dict:
    print("\n💰 Agora o seu dinheiro. Pode arredondar: dá para mudar tudo depois.\n")
    dados = {"dia": dia_do_mes("Em que dia do mês cai o seu salário?")}
    dados["renda"], dados["poupanca"], dados["fixos"] = perguntar_numeros(imprevistos)
    if imprevistos:
        print(f"\n🧯 Além disso, separo {e.brl(imprevistos)} por mês para imprevistos (multa, conserto). Não é a sua poupança.")
    print()
    dados["vr"] = dinheiro("Vale-refeição por mês (0 se não tiver)?", 0)
    dados["va"] = dinheiro("Vale-alimentação por mês (0 se não tiver)?", 0)
    dados["reserva"] = dinheiro("Quanto você já tem guardado hoje (0 se nada)?", 0)
    total = sum(dados["fixos"].values())
    dados["custo_mensal"] = max(1.0, round(total + 0.6 * max(0.0, dados["renda"] - total - dados["poupanca"]), -1))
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
                print("Este bot já está no ar: ele mesmo respondeu o seu número no Telegram (\"Seu CHAT_ID é…\").")
                while not re.fullmatch(r"-?\d+", numero := perguntar("Cole só o número aqui (Enter deixa para depois)")):
                    if not numero:
                        return
                    print("  É só o número, sem letras.")
                env["CHAT_ID"] = numero
                gravar_env(env)
                return
            if not sim("Não achei a sua mensagem. Tentar de novo?"):
                print("Tudo bem: depois do envio, mande 'oi' ao bot. Ele responde o seu número; abra o instalador de novo e cole.")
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


def guardar_copia(texto: str, hoje: date) -> None:
    antigo, n = BASE / f"config.antigo-{hoje.isoformat()}.toml", 2
    while antigo.exists():
        antigo, n = BASE / f"config.antigo-{hoje.isoformat()}-{n}.toml", n + 1
    antigo.write_text(texto, encoding="utf-8")
    print(f"Guardei o anterior em {antigo.name}.")


def passo_config(hoje: date) -> bool:
    """False = a pessoa preferiu corrigir à mão um config.toml com erro."""
    print("\n📋 Passo 3 de 3: os seus números")
    destino = BASE / "config.toml"
    if destino.exists():
        achados = verificar.checar_config(BASE)
        verificar.mostrar(achados)
        if verificar.tem_erro(achados):
            if not sim("\nQuer responder as perguntas de novo? (guardo uma cópia do arquivo atual)"):
                print("Então corrija o config.toml e abra o instalador de novo.")
                return False
        elif sim("\nVocê já tem os seus números. Quer continuar com eles?"):
            return True
        guardar_copia(destino.read_text(encoding="utf-8-sig"), hoje)
    modelo = (BASE / "config.exemplo.toml").read_text(encoding="utf-8-sig")
    imprevistos = float(tomllib.loads(modelo)["imprevistos"]["por_ciclo"])
    while True:
        destino.write_text(montar_config(modelo, perguntar_config(imprevistos), hoje), encoding="utf-8")
        print()
        verificar.mostrar(verificar.checar_config(BASE, hoje))
        if sim("\nFaz sentido?"):
            return True
        print("Sem problema, vamos de novo.")


# ---------------------------------------------------------------- menu (bot já instalado)

def mudar_numeros(hoje: date) -> bool:
    """True = mudou."""
    destino = BASE / "config.toml"
    texto = destino.read_text(encoding="utf-8-sig")
    raw = tomllib.loads(texto)
    imprevistos = float(raw.get("imprevistos", {}).get("por_ciclo", 0))
    print("\n💰 Aperte Enter para deixar um valor como está.\n")
    renda, poupanca, fixos = perguntar_numeros(imprevistos, raw["renda"], raw.get("poupanca", 0), raw["fixos"])
    try:
        novo = alterar_config(texto, renda, poupanca, fixos, hoje)
    except (ValueError, StopIteration):
        print("\nNão consegui mudar sozinho: o seu config.toml está num formato diferente. Nada foi alterado.")
        return False
    if novo == texto:
        print("\nNada mudou.")
        return False
    destino.write_text(novo, encoding="utf-8")
    achados = verificar.checar_config(BASE, hoje)
    print()
    verificar.mostrar(achados)
    if verificar.tem_erro(achados) or not sim("\nFaz sentido?"):
        destino.write_text(texto, encoding="utf-8")
        print("Deixei como estava antes.")
        return False
    guardar_copia(texto, hoje)
    print("Os meses que já fecharam não mudam. Se você usou /inicio neste mês, mande de novo, com o que você tinha livre no começo de hoje:")
    print("sem isso, a mudança só aparece no próximo salário.")
    return True


def ligar_banco(env: dict[str, str], hoje: date) -> bool:
    """Pede as chaves da Pluggy, testa lendo de verdade e só então grava. True = ligou."""
    print("\n🏦 Ligar o banco (opcional). O bot só lê: não faz Pix, não paga, não move nada.\n")
    print("1. Em  https://meu.pluggy.ai  crie a conta e conecte o seu banco.")
    print("2. Em  https://dashboard.pluggy.ai  crie a conta e abra a aplicação Demo: lá estão o Client ID e o Client Secret.")
    print("3. No mesmo dashboard: Demo → Conectar Conta → MeuPluggy, e entre com a conta do passo 1. Aparece o Item ID.")
    print("   ⚠️ O código que aparece no endereço do meu.pluggy.ai NÃO serve.")
    print("O aviso de trial do dashboard não pede pagamento para isto (veja o README).\n")
    tem = all(env.get(k) for k in ("PLUGGY_CLIENT_ID", "PLUGGY_CLIENT_SECRET", "PLUGGY_ITEM_IDS"))
    dica = " (Enter mantém o atual)" if tem else ""
    while True:
        cid = re.sub(r"\s", "", perguntar(f"Cole o Client ID{dica}")) or (env["PLUGGY_CLIENT_ID"] if tem else "")
        sec = re.sub(r"\s", "", perguntar(f"Cole o Client Secret{dica}")) or (env["PLUGGY_CLIENT_SECRET"] if tem else "")
        colado = perguntar(f"Cole o Item ID (mais de um banco: separe com vírgula){dica}")
        itens = ids_no_texto(colado)
        atuais = [i.strip() for i in env.get("PLUGGY_ITEM_IDS", "").split(",") if i.strip()] if tem else []
        if not colado:
            itens = atuais
        elif itens and atuais and sim("Somar aos bancos que já estão ligados? (n = trocar)"):
            itens = list(dict.fromkeys(atuais + itens))
        if cid and sec and itens:
            print("Testando a leitura…")
            try:
                contas, gastos = Pluggy(cid, sec, itens).testar(hoje - timedelta(days=30))
                if contas:
                    env.update(PLUGGY_CLIENT_ID=cid, PLUGGY_CLIENT_SECRET=sec, PLUGGY_ITEM_IDS=",".join(itens))
                    gravar_env(env)
                    print(f"✅ Funcionou: li {contas} conta(s) ou cartão(ões) e {gastos} gasto(s) dos últimos 30 dias.")
                    return True
                print("  As chaves funcionam, mas não veio nenhuma conta. Confira se o banco aparece conectado no meu.pluggy.ai.")
            except PluggyErro as erro:
                print(f"  Não deu certo: {erro}.")
                if "login" not in str(erro) and "falar com" not in str(erro):
                    print("  As chaves passaram, então o problema é o Item ID. Use o do dashboard, não o do meu.pluggy.ai.")
        elif not itens:
            print("  Não achei um Item ID. Ele é comprido, com letras, números e traços.")
        else:
            print("  Faltou o Client ID ou o Client Secret.")
        if not sim("Tentar de novo?"):
            print("Tudo bem, nada foi alterado.")
            return False


def colocar_no_ar() -> None:
    import deploy_pa
    deploy_pa.main()
    print(f"\nPara mudar os números ou ligar o banco, abra o {verificar.INSTALADOR} de novo.")


def menu(hoje: date) -> None:
    pendente = False
    while True:
        env = verificar.ler_env(BASE / ".env")   # relido a cada volta: nunca grava por cima de uma chave nova
        ligado = bool(env.get("PLUGGY_ITEM_IDS"))
        print("\nO que você quer fazer?")
        print("  1. Mudar salário, contas ou quanto guardar")
        print(f"  2. {'Trocar ou somar um banco (já está ligado)' if ligado else 'Ligar o banco'}")
        print("  3. Colocar no ar (envia as mudanças ou a versão nova)")
        print("  4. Sair")
        r = perguntar("Número")
        if r == "3":
            return colocar_no_ar()
        if r == "4":
            if pendente:
                print("⚠️ As mudanças estão só no seu computador. Para valer, abra de novo e escolha 3.")
            return
        if r not in ("1", "2"):
            print("  Escreva 1, 2, 3 ou 4.")
            continue
        if mudar_numeros(hoje) if r == "1" else ligar_banco(env, hoje):
            pendente = True
            if sim("\n🚀 Colocar no ar agora? Só depois disso o bot passa a usar a mudança."):
                return colocar_no_ar()


def configurado(env: dict[str, str]) -> bool:
    return bool(env.get("CHAT_ID")) and not verificar.tem_erro(verificar.checar_env(BASE) + verificar.checar_config(BASE))


def main() -> None:
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    env = verificar.ler_env(BASE / ".env") if (BASE / ".env").exists() else {}
    env = {k: v for k, v in env.items() if v and not v.startswith(("cole_aqui", "seu_usuario"))}
    try:
        if configurado(env):
            print("👋 O seu bot já está configurado.")
            return menu(date.today())
        print("👋 Vou montar o seu bot de finanças. Leva uns 20 minutos, e dá para parar e voltar depois.")
        print("   As senhas ficam só neste computador, no arquivo .env. Não mande esse arquivo para ninguém.")
        passo_telegram(env)
        passo_pythonanywhere(env)
        if not passo_config(date.today()):
            return
        if not sim("\n🚀 Tudo pronto. Colocar o bot no ar agora?"):
            print(f"Quando quiser, abra o {verificar.INSTALADOR} de novo.")
            return
        colocar_no_ar()
    except (KeyboardInterrupt, EOFError):
        print("\n\nParei aqui. Abra o instalador de novo para continuar: o que já foi aceito ficou guardado.")


if __name__ == "__main__":
    main()
