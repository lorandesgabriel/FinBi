"""Recebimentos: o que amigos te devem (passagem, ingresso no seu cartão) e quando pagaram.

O dinheiro que volta de amigo nunca é renda: só quita a dívida dele. O gasto da parte do amigo também não
pesa no seu dia quando lançado como `100 jantar -50 joão`. Misturado em `Financas` (ver app.py).

Comandos:
  /receber                              lista quem deve, com prazo
  /receber 150 ana passagem ate 02/12   registra (o prazo é opcional)
  /quitar 3 · /quitar 3 50              pagou tudo · pagou uma parte
O /conciliar procura Pix recebidos com o nome da pessoa e dá baixa sozinho.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, timedelta

from . import engine as e
from .pluggy import PluggyErro

_DATA = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?$")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]", " ", s.lower())


def _d(d: date) -> str:
    return d.strftime("%d/%m")


def _data(tok: str, hoje: date) -> date | None:
    m = _DATA.match(tok)
    if not m:
        return None
    dia, mes = int(m.group(1)), int(m.group(2))
    ano = int(m.group(3)) if m.group(3) else hoje.year
    ano += 2000 if ano < 100 else 0
    try:
        d = date(ano, mes, dia)
    except ValueError:
        return None
    if not m.group(3) and d < hoje - timedelta(days=60):   # "02/01" em dezembro = ano que vem
        d = date(ano + 1, mes, dia)
    return d


def ler_pedido(args: list[str], hoje: date) -> tuple[float, str, str, date | None] | None:
    """'150 ana passagem ate 02/12' → (150, 'ana', 'passagem', 02/12). None = faltou valor ou nome."""
    valor, prazo, resto = None, None, []
    i = 0
    while i < len(args):
        t = args[i]
        if _norm(t).strip() in ("ate", "até") and i + 1 < len(args) and _data(args[i + 1], hoje):
            prazo = _data(args[i + 1], hoje)
            i += 2
            continue
        v = e.parse_valor(t) if valor is None else None
        if v is not None and v > 0:
            valor = v
        elif _data(t, hoje) and prazo is None:
            prazo = _data(t, hoje)
        else:
            resto.append(t)
        i += 1
    if valor is None or not resto:
        return None
    return valor, resto[0].lower(), " ".join(resto[1:]), prazo


def pix_do_nome(pessoa: str, descricao: str) -> bool:
    """O nome (primeira palavra) aparece como palavra inteira na descrição do Pix recebido."""
    nome = _norm(pessoa).split()
    return bool(nome) and len(nome[0]) >= 3 and nome[0] in _norm(descricao).split()


class Recebimentos:
    def texto_receber(self, args: list[str] | None = None, hoje: date | None = None) -> str:
        hoje = hoje or date.today()
        if args:
            pedido = ler_pedido(args, hoje)
            if pedido is None:
                return ("Use `/receber 150 ana passagem ate 02/12` (valor, nome, o quê e, se quiser, o prazo). "
                        "Sem nada: `/receber` mostra quem te deve.")
            valor, pessoa, desc, prazo = pedido
            rid = self.db.add_receber(pessoa, valor, desc, prazo, hoje)
            prazo_txt = f" até {_d(prazo)}" if prazo else ""
            return (f"🤝 Anotado #{rid}: {pessoa.title()} te deve {e.brl(valor)}"
                    f"{' (' + desc + ')' if desc else ''}{prazo_txt}.\n"
                    "Quando o Pix com o nome dele cair, o /conciliar dá baixa sozinho. À mão: "
                    f"`/quitar {rid}` (tudo) ou `/quitar {rid} 50` (uma parte).\n"
                    "Esse dinheiro não entra como renda: só quita a dívida.")
        itens = self.db.a_receber_detalhe()
        if not itens:
            return "Ninguém te deve nada. 🙌"
        total = sum(v - p for _, _, v, p, _, _ in itens)
        linhas = [f"🤝 *A receber: {e.brl(total)}*"]
        for rid, pessoa, valor, pago, desc, prazo in itens:
            falta = valor - pago
            extra = f" (pagou {e.brl(pago)} de {e.brl(valor)})" if pago else ""
            quando = ""
            if prazo:
                pz = date.fromisoformat(prazo)
                quando = f" · ⚠️ venceu {_d(pz)}" if pz < hoje else f" · até {_d(pz)}"
            linhas.append(f"  #{rid} {pessoa.title()}: {e.brl(falta)}{' · ' + desc if desc else ''}{extra}{quando}")
        linhas += ["", "Pagou: `/quitar N` (tudo) ou `/quitar N 50` (parte) · novo: `/receber 150 nome o quê ate dd/mm`"]
        return "\n".join(linhas)

    def quitar(self, args: list[str]) -> str:
        try:
            rid = int(args[0].lstrip("#"))
        except (IndexError, ValueError):
            return "Uso: `/quitar NÚMERO` ou `/quitar NÚMERO VALOR` (veja em /receber)"
        parte = e.parse_valor(args[1]) if len(args) > 1 else None
        r = self.db.receber_item(rid)
        if not r or r[3]:
            return "Não encontrei esse número (ou já está quitado)."
        _, pessoa, valor, _, pago = r
        falta = round(valor - pago - (parte if parte else valor - pago), 2)
        self.db.pagar_receber(rid, parte if parte else valor - pago)
        if falta > 0.009:
            return f"✅ {pessoa.title()} pagou {e.brl(parte)}. Falta {e.brl(falta)}."
        return f"✅ {pessoa.title()} quitou tudo ({e.brl(valor)})."

    def conferir_recebimentos(self, hoje: date) -> str:
        """Pix recebidos com o nome de quem deve: dá baixa (inteira ou parcial). '' se nada mudou.
        Cada Pix é usado uma vez só (opcoes 'receber_pix:<pid>')."""
        itens = self.db.a_receber_detalhe()
        if self.banco is None or not itens:
            return ""
        desde = min(date.fromisoformat(c) for c in self.db.receber_criados()) - timedelta(days=3)
        try:
            entradas = self.banco.entradas(desde)
        except PluggyErro:
            return ""
        linhas = []
        for pid, data, valor, desc in entradas:
            if self.db.opcao(f"receber_pix:{pid}"):
                continue
            alvo = next((x for x in self.db.a_receber_detalhe() if pix_do_nome(x[1], desc)), None)
            if alvo is None:
                continue
            rid, pessoa, total, pago, _, _ = alvo
            falta = total - pago
            usado = min(valor, falta)
            self.db.pagar_receber(rid, usado)
            self.db.set_opcao(f"receber_pix:{pid}", str(rid))
            resto = round(falta - usado, 2)
            msg = f"🤝 Chegou {e.brl(valor)} de {pessoa.title()} ({_d(data)}): "
            msg += f"falta {e.brl(resto)}." if resto > 0.009 else "quitado."
            if valor - usado > 0.009:
                msg += f" Veio {e.brl(valor - usado)} a mais (fica na conta; não entra no dia)."
            linhas.append(msg)
        return "\n".join(linhas)
