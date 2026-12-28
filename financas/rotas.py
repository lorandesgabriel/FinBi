"""Texto do Telegram → resposta. Usado pelo webhook (nuvem)."""
from __future__ import annotations

import difflib
import json
import os
import re
import time
import unicodedata
from datetime import date, datetime, timedelta

from . import engine as e
from .app import AJUDA, Financas

# Estas gravam algo ao gerar o texto (lançam gastos, estornos, salário): gerar de novo vem vazio e o aviso
# se perde. Se o envio falhar, o texto pronto vai para a fila de reenvio em vez de ser gerado outra vez.
TAREFAS_COM_EFEITO = {"banco", "salario_a", "salario_b"}

COMANDOS = {
    "ajuda": lambda f, a, h: AJUDA,
    "hoje": lambda f, a, h: f.texto_hoje(h),
    "salario": lambda f, a, h: f.salario(a, h),
    "salário": lambda f, a, h: f.salario(a, h),
    "gastos": lambda f, a, h: f.texto_gastos(h, a),
    "stress": lambda f, a, h: f.texto_stress(h, a),
    "fds": lambda f, a, h: f.texto_fds(h),
    "ciclo": lambda f, a, h: f.texto_ciclo(h),
    "semana": lambda f, a, h: f.texto_semana(h),
    "pista": lambda f, a, h: f.texto_pista(h),
    "carteira": lambda f, a, h: f.texto_carteira(h),
    "alocar": lambda f, a, h: f.alocar(a, h),
    "liberar": lambda f, a, h: f.alocar(a, h),
    "vr": lambda f, a, h: f.set_carteira(1, a, h),
    "va": lambda f, a, h: f.set_carteira(2, a, h),
    "recat": lambda f, a, h: f.recategorizar(h, a),
    "guardar": lambda f, a, h: f.guardar(a, h),
    "folga": lambda f, a, h: f.folga(a, h),
    "reserva": lambda f, a, h: f.set_reserva(a, h),
    "parcelas": lambda f, a, h: f.texto_parcelas(h),
    "renda": lambda f, a, h: f.renda(a, h),
    "receber": lambda f, a, h: f.texto_receber(a, h),
    "quitar": lambda f, a, h: f.quitar(a),
    "fixos": lambda f, a, h: f.texto_fixos(),
    "desfazer": lambda f, a, h: f.desfazer(),
    "apagar": lambda f, a, h: f.apagar(a),
    "corrigir": lambda f, a, h: f.corrigir(a, h),
    "devolvido": lambda f, a, h: f.devolvido(a, h),
    "conciliar": lambda f, a, h: f.texto_conciliar(h),
    "lancar": lambda f, a, h: f.lancar(a, h),
    "ignorar": lambda f, a, h: f.ignorar(a, h),
    "estorno": lambda f, a, h: f.estorno(a, h),
    "estornos": lambda f, a, h: f.estorno(a, h),
    "real": lambda f, a, h: f.texto_real(h),
    "ape": lambda f, a, h: f.texto_ape(h, a),
    "entrada": lambda f, a, h: f.texto_entrada(h, a),
    "fgts": lambda f, a, h: f.set_fgts(a, h),
    "milhas": lambda f, a, h: f.texto_milhas(h, a),
    "apê": lambda f, a, h: f.texto_ape(h, a),
    "inicio": lambda f, a, h: f.inicio(a, h),
    "início": lambda f, a, h: f.inicio(a, h),
}


# Comandos que sobrescrevem um valor: pedem "sim" antes de gravar (mostrando antes → depois).
CONFIRMAR = ("vr", "va", "reserva", "fgts", "folga")
VALIDADE_PENDENTE = 600  # segundos
SIM = ("sim", "s", "ok", "confirmo", "👍")


# Máximo de argumentos de cada comando (None = livre). Passou disso, o bot avisa em vez de ignorar o resto.
MAX_ARGS = {"ajuda": 0, "hoje": 0, "fds": 0, "ciclo": 0, "semana": 0, "pista": 0, "carteira": 0,
            "recat": 1, "parcelas": 0, "fixos": 0, "desfazer": 0,
            "conciliar": 0, "real": 0, "stress": 1, "gastos": 1, "salario": 1, "salário": 1, "alocar": 2, "liberar": 2, "quitar": 2, "reserva": 1, "fgts": 1, "folga": 1,
            "milhas": 1}


def _pendente(fin: Financas, texto: str, hoje: date) -> tuple[str | None, str]:
    """Se há uma troca esperando confirmação: 'sim' executa; 'não' cancela; qualquer outra coisa também
    cancela (e a mensagem segue normal, com um aviso). Devolve (resposta pronta ou None, aviso)."""
    bruto = fin.db.opcao("pendente")
    if not bruto:
        return None, ""
    fin.db.set_opcao("pendente", "")
    p = json.loads(bruto)
    palavra = texto.lower().strip(" .!")
    if time.time() - p["t"] > VALIDADE_PENDENTE:
        return ("⌛ A troca expirou (passou de 10 min) e nada foi gravado. Mande o comando de novo.", "") \
            if palavra in SIM else (None, "")
    if palavra in SIM:
        return COMANDOS[p["cmd"]](fin, p["args"], hoje), ""
    if palavra in ("não", "nao", "n", "cancelar"):
        return "↩️ Troca cancelada, nada foi gravado.", ""
    return None, "↩️ A troca que estava esperando *sim* foi cancelada (nada gravado).\n\n"


def responder(fin: Financas, texto: str, hoje: date, pode_confirmar: bool = True) -> str:
    """pode_confirmar=False: mensagens automáticas (Apple Pay) não respondem nem cancelam uma troca pendente."""
    texto = (texto or "").strip()
    aviso = ""
    if pode_confirmar:
        r, aviso = _pendente(fin, texto, hoje)
        if r is not None:
            return r
    if not pode_confirmar:   # Apple Pay: "valor loja", nunca conversa
        return fin.registrar(texto, hoje, frase=False) or _nao_entendi(texto)
    return aviso + _responder(fin, texto, hoje)


def _responder(fin: Financas, texto: str, hoje: date) -> str:
    if texto.startswith("/"):
        partes = texto.split()
        cmd = partes[0][1:].split("@")[0].lower()
        if cmd == "start":
            return fin.boas_vindas(hoje)
        if cmd == "va" and len(partes) > 1 and partes[1].lower() == "meses":
            return fin.va_meses(partes[2:], hoje)
        if cmd == "va" and len(partes) > 1 and partes[1].lower() == "usar":
            return fin.va_usar(partes[2:], hoje)
        if cmd in ("vr", "va") and len(partes) > 2:
            # "/vr 15 almoço" é um gasto na carteira, não o acerto de saldo ("/vr 266,28")
            return fin.registrar(texto[1:], hoje) or "Não entendi 🤔 Tente `vr 15 almoço`"
        limite = MAX_ARGS.get(cmd)
        if cmd == "folga" and len(partes) > 1 and partes[1][:1] == "-":
            limite = None  # "/folga -60 almoço" aceita a descrição
        elif cmd in CONFIRMAR:
            limite = 1
        if limite is not None and len(partes) - 1 > limite:
            sobra = " ".join(partes[1 + limite:])
            return f"Sobrou argumento: `{sobra}`. Nada foi feito; veja /ajuda para o formato de `/{cmd}`."
        if cmd in CONFIRMAR and (previa := fin.previa_troca(cmd, partes[1:], hoje)):
            fin.db.set_opcao("pendente", json.dumps({"cmd": cmd, "args": partes[1:], "t": time.time()}))
            return previa
        if fn := COMANDOS.get(cmd):
            return fn(fin, partes[1:], hoje)
        parecido = FRASES.get(cmd) or next(iter(difflib.get_close_matches(cmd, COMANDOS, 1, 0.7)), None)
        dica = f" Era /{parecido}?" if parecido else ""
        return f"Não conheço esse comando.{dica} A lista completa está em /ajuda"
    return _conversa(fin, texto, hoje) or fin.registrar(texto, hoje) or _nao_entendi(texto)


# Jeito de gente falar → comando. Só vale para mensagem sem número (com número é gasto) e que só consulta,
# fora o "desfazer", que é o mesmo do botão de sempre.
FRASES = {
    "help": "ajuda", "menu": "ajuda", "comandos": "ajuda", "como funciona": "ajuda", "socorro": "ajuda",
    "saldo": "hoje", "quanto": "hoje", "quanto tenho": "hoje", "quanto tenho hoje": "hoje", "quanto sobrou": "hoje",
    "quanto posso gastar": "hoje", "quanto posso gastar hoje": "hoje", "quanto eu posso gastar hoje": "hoje",
    "quanto posso gastar hj": "hoje", "quanto da pra gastar hoje": "hoje", "quanto da pra gastar": "hoje",
    "gasto": "gastos", "extrato": "gastos", "o que gastei": "gastos", "o que gastei hoje": "gastos",
    "quanto gastei": "gastos", "quanto gastei hoje": "gastos",
    "desfaz": "desfazer", "apagar ultimo": "desfazer", "apaga o ultimo": "desfazer", "apaga": "desfazer",
    "fim de semana": "fds", "final de semana": "fds", "quanto tenho pro fim de semana": "fds",
    "mes": "ciclo", "resumo": "ciclo", "resumo do mes": "ciclo", "resumo da semana": "semana",
    "contas": "fixos",
}
SEM_BARRA = ("ajuda", "hoje", "gastos", "desfazer", "fds", "semana", "ciclo", "fixos", "parcelas", "pista", "receber")
OLA = {"oi", "ola", "oie", "opa", "eai", "e ai", "bom dia", "boa tarde", "boa noite", "comecar", "iniciar"}
OBRIGADO = {"obrigado", "obrigada", "valeu", "vlw", "brigado", "brigada", "show", "beleza", "blz", "top", "tks"}


def _conversa(fin: Financas, texto: str, hoje: date) -> str | None:
    """Mensagem sem número e sem barra: consulta em linguagem comum. None = não é nada disso."""
    if re.search(r"\d", texto):
        return None
    limpo = "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")
    limpo = " ".join(re.findall(r"[a-z]+", limpo))
    if limpo in OLA:
        return fin.boas_vindas(hoje)
    if limpo in OBRIGADO:
        return "Por nada! 🙂"
    if limpo in ("sim", "nao", "ok"):
        return "Não há nada esperando confirmação agora. 🙂"
    cmd = limpo if limpo in SEM_BARRA else FRASES.get(limpo)
    return COMANDOS[cmd](fin, [], hoje) if cmd else None


def _nao_entendi(texto: str) -> str:
    palavras = re.findall(r"[^\W\d_]+", texto)
    if 1 <= len(palavras) <= 3 and not re.search(r"[\d?]", texto):
        nome = " ".join(palavras)[:30]
        return f"Quanto foi? Mande o valor junto, assim: `{nome} 35`"
    return ("Não entendi 🤔 Para anotar um gasto, mande o valor e o quê: `35 bar`.\n"
            "Para saber quanto tem, mande `hoje`. O resto está em /ajuda")


# ---------------------------------------------------------------- agenda

def _milhas_semestre(fin: Financas, hoje: date) -> bool:
    """1ª segunda de junho e de dezembro: lembrar de comparar o cartão de milhas com as alternativas."""
    mc = fin.ex.milhas
    return bool(mc and mc.revisao_semestral) and hoje.month in (6, 12) and hoje.weekday() == 0 and hoje.day <= 7


def _janela_salario(fin: Financas, hoje: date) -> bool:
    """Dias em volta do início do ciclo (dia do pagamento) em que o bot procura o depósito do salário."""
    antes, depois = fin.ex.salario_janela
    c = e.ciclo_de(hoje, fin.cfg_base.dia_pagamento)
    prox = e.ciclo_seguinte(c, fin.cfg_base.dia_pagamento)
    return (hoje - c.inicio).days <= depois or (prox.inicio - hoje).days <= antes


def _site_expira() -> date | None:
    """Validade do site grátis do PythonAnywhere, gravada pelo deploy_pa.py no .env da nuvem."""
    try:
        return date.fromisoformat(os.environ.get("SITE_EXPIRA", "").strip())
    except ValueError:
        return None


def _avisar_renovacao(hoje: date) -> bool:
    # Sem validade conhecida, lembra no dia 10 (o site grátis vence uma vez por mês).
    expira = _site_expira()
    if expira is None or expira < hoje:  # desconhecida ou velha (renovou sem deploy depois)
        return hoje.day == 10
    return (expira - hoje).days in (7, 3, 1, 0)


def _validade_texto() -> str:
    expira = _site_expira()
    return expira.strftime("%d/%m") if expira else "meados do mês"


TICK_PARADO = timedelta(hours=3)  # o cron chama a cada 15 min: 3 h sem tick é tarefa desativada, não atraso


def marcar_tick(db, agora: datetime) -> None:
    db.set_opcao("tick_ultimo", agora.replace(tzinfo=None).isoformat(timespec="minutes"))


def aviso_saude(db, agora: datetime) -> str:
    """Linha(s) para o fim das respostas do bot quando algo vai tirá-lo do ar ou já tirou os avisos.
    Quando o site vence, o cron-job.org desativa a tarefa depois das falhas e os avisos param
    sem ninguém notar. A resposta a um gasto (webhook) continua saindo nesse caso, por isso
    o alerta vai nela. Vazio se está tudo bem."""
    agora = agora.replace(tzinfo=None)
    linhas = []
    ultimo = db.opcao("tick_ultimo")
    parado = None
    if ultimo:
        try:
            t = datetime.fromisoformat(ultimo)
            if agora - t > TICK_PARADO:
                parado = t.strftime("%d/%m às %Hh%M")
        except ValueError:
            pass
    elif (d := db.ultimo_enviado()) and (agora.date() - d).days > 1:  # antes de existir a marca do tick
        parado = d.strftime("%d/%m")
    if parado:
        linhas.append(f"⚠️ Os avisos automáticos (bom dia, 20h, domingo) estão parados desde {parado}. "
                      "Quase sempre é o cron-job.org que desativou a tarefa: entre lá e reative.")
    expira = _site_expira()
    if expira and 0 <= (expira - agora.date()).days <= 3:
        quando = "hoje" if expira == agora.date() else f"em {expira.strftime('%d/%m')}"
        linhas.append(f"🔁 O site do bot vence {quando}: PythonAnywhere → aba *Web* → *Run until 1 month from "
                      "today*.")
    return ("\n\n" + "\n".join(linhas)) if linhas else ""


def tarefas_devidas(fin: Financas, agora: datetime) -> list[tuple[str, str]]:
    """Mensagens agendadas que já deveriam ter saído hoje e ainda não saíram.
    Chamado a cada ~15 min pelo cron externo; idempotente por dia."""
    hoje = agora.date()
    wd = hoje.weekday()  # 0 = segunda
    janela_salario = _janela_salario(fin, hoje)
    agenda = [
        ("manha", 8, True, lambda: "☀️ Bom dia!\n\n" + fin.texto_hoje(hoje)),
        ("sexta", 12, wd == 4, lambda: fin.texto_fds(hoje)),
        ("segunda", 9, wd == 0, lambda: fin.registrar_semana_silencioso(hoje)),
        ("plr", 10, True, lambda: fin.texto_plr(hoje)),
        ("fgts", 9, wd == 0, lambda: fin.texto_lembrete_fgts(hoje)),
        # janela do pagamento: procura o depósito do salário no banco (achado, não consulta mais)
        ("salario_a", 9, janela_salario, lambda: fin.detectar_salario(hoje)),
        ("salario_b", 14, janela_salario, lambda: fin.detectar_salario(hoje)),
        ("banco", 20, True, lambda: fin.texto_conciliar(hoje, automatico=True)),
        ("milhas_semestre", 10, _milhas_semestre(fin, hoje), lambda: (
            "✈️ Hora da revisão semestral do cartão: comparar o programa de milhas com cashback e outros "
            "cartões usando o seu gasto real dos últimos meses.")),
        # 21h: depois da conciliação das 20h, para olhar os gastos já lançados
        ("fds_pesado", 21, wd in (4, 5), lambda: fin.texto_alerta_fds(hoje)),
        ("domingo", 21, wd == 6, lambda: fin.texto_domingo(hoje)),
        ("projecao", 21, True, lambda: fin.texto_projecao(hoje)),
        ("renovar", 10, _avisar_renovacao(hoje), lambda: (
            "🔁 O site do bot vence em " + _validade_texto() + ": entre no PythonAnywhere → aba *Web* → botão "
            "*Run until 1 month from today*. Sem isso o bot para de funcionar.")),
        ("pluggy_vence", 10, bool(fin.ex.pluggy_vence) and
         (fin.ex.pluggy_vence - hoje) in (timedelta(days=30), timedelta(days=7)), lambda: (
            f"🔑 A autorização da Pluggy vence em {fin.ex.pluggy_vence.strftime('%d/%m/%Y')}. "
            "Sem ela, o bot para de ler o banco (conciliação, milhas). "
            "É preciso renovar antes; *não desconecte* os bancos até lá.")),
    ]
    # [[lembretes]] do config.toml: avisos de data única (decidir o 13º, cancelar uma assinatura...)
    agenda += [(f"lembrete:{l.nome}", l.hora, hoje == l.data, (lambda l=l: "🔔 " + l.texto))
               for l in fin.ex.lembretes]
    devidas = []
    for nome, hora, hoje_sim, gerar in agenda:
        chave = f"enviado:{nome}:{hoje.isoformat()}"
        if not hoje_sim or agora.hour < hora or fin.db.opcao(chave):
            continue
        fin.db.set_opcao(chave, "1")
        try:
            texto = gerar()
        except Exception as erro:
            # uma mensagem com bug não pode derrubar o tick nem as outras; a marca fica (sem tentar de novo
            # a cada 15 min) e o aviso sai uma vez, com o tipo do erro (sem detalhes: podem ter segredos)
            fin.db.set_opcao(f"erro_tarefa:{nome}:{hoje.isoformat()}", type(erro).__name__)
            devidas.append((f"erro:{nome}", f"⚠️ A mensagem agendada '{nome}' falhou hoje ({type(erro).__name__})."))
            continue
        if texto:
            devidas.append((nome, texto))
    return devidas
