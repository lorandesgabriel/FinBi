"""Regras do bot: recebe texto/comandos, devolve texto. Independe do Telegram."""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date, timedelta

from . import apartamento as ap
from . import carteira as ct
from . import engine as e
from . import financiamento as fin
from . import milhas as mi
from .config import Extras
from .conciliacao import Conciliacao
from .recebimentos import Recebimentos
from .db import DB
from .pluggy import PluggyErro, mesmo_valor
from .reembolsos import Reembolsos

# Entradas grandes que nunca são o salário do mês
NAO_E_SALARIO = re.compile(r"resgate|\baplica[çc]|\b13\s*[ºo°.]?\s*(?:sal|$)|d[ée]cimo|participa[çc]|\bplr\b|f[ée]rias|estorno", re.I)
TEM_SALARIO = re.compile(r"sal[áa]rio", re.I)
PIX = re.compile(r"\bpix\b|transfer", re.I)
ESPERA_PIX = 2  # dias depois do pagamento até aceitar um Pix como salário (o depósito pode chegar atrasado do banco)
NOMES_DIA = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def _d(d: date) -> str:
    return d.strftime("%d/%m")


def _barra(frac: float, n: int = 10) -> str:
    cheio = max(0, min(n, round(frac * n)))
    return "▓" * cheio + "░" * (n - cheio)


@dataclass
class Historico:
    plano: e.Plano
    fundo: float                             # saldo atual do Fundo de Imprevistos
    resultados: list[tuple[e.Ciclo, float]]  # ciclos fechados: saldo final (+ Cofre, − arrocho)

    @property
    def cofre(self) -> float:
        return sum(r for _, r in self.resultados if r > 0)


class Financas(Conciliacao, Reembolsos, Recebimentos):
    def __init__(self, cfg: e.Config, ex: Extras, db: DB, banco=None):
        self.banco = banco
        self.cfg_base = cfg
        self.ex = ex
        self.vr = ex.vr
        self.va = ex.va
        self.db = db

    # ---------------------------------------------------------- estado
    @property
    def cfg(self) -> e.Config:
        return replace(self.cfg_base, parcelas=self.cfg_base.parcelas + self.db.parcelas())

    def historico(self, hoje: date) -> Historico:
        """Percorre os ciclos desde o primeiro registro, aplicando arrocho e Fundo de Imprevistos."""
        cfg, dp = self.cfg, self.cfg_base.dia_pagamento
        atual = e.ciclo_de(hoje, dp)
        inicios = [d for d in (self.db.primeira_data(), self.ex.imprevisto_desde) if d and d < atual.inicio]
        c = e.ciclo_de(min(inicios), dp) if inicios else atual
        idx_fundo = e.ciclo_de(self.ex.imprevisto_desde, dp).indice if self.ex.imprevisto_desde else None
        resultados: list[tuple[e.Ciclo, float]] = []
        fundo = 0.0
        while True:
            aporte = 0.0
            if idx_fundo is not None and c.indice >= idx_fundo:
                aporte = min(self.ex.imprevisto_por_ciclo, max(0.0, self.ex.imprevisto_meta - fundo))
            fundo += aporte
            arrocho = e.arrocho_de([r for _, r in resultados], self.ex.arrocho_ciclos)
            plano = e.montar_plano(cfg, c, bonus=self._bonus(c), ajuste=self.db.ajuste(c),
                                   arrocho=arrocho, imprevisto=aporte, renda=self._renda_do_ciclo(c))
            fundo -= self.db.uso_fundo(c)
            if c == atual:
                plano.extras = self._extras_alocados(plano)
                plano.liberado = sum(v for d0, v, _ in self._alocacoes(c) if d0 <= hoje)
                return Historico(plano, fundo, resultados)
            gastos = self.db.gastos_por_dia(c)
            total = sum(v for d, v in gastos.items() if d >= plano.inicio)
            resultados.append((c, plano.livre - total))
            c = e.ciclo_seguinte(c, dp)

    def _bonus(self, c: e.Ciclo) -> float:
        """Rendas `bonus` do ciclo. As de antes do /inicio já estão no valor informado: não somam de novo."""
        return max(0.0, self.db.bonus(c) - float(self.db.opcao(f"bonus_no_inicio:{c.inicio.isoformat()}", "0")))

    # ---------------------------------------------------------- salário que varia
    def _renda_do_ciclo(self, c: e.Ciclo) -> float:
        """Salário do ciclo: o que caiu na conta (ou o /salario) > renda antiga, se o ciclo é anterior ao
        reajuste > renda do config. O líquido varia (coparticipação, consultas), então o bot se adapta."""
        if v := self.db.opcao(f"renda_ciclo:{c.inicio.isoformat()}"):
            return float(v)
        cb = self.cfg_base
        if a := cb.antes_em(c):
            return a.renda
        if cb.renda_desde and cb.renda_antes and c.inicio < cb.renda_desde:
            return cb.renda_antes
        return cb.renda

    def salario(self, args: list[str], hoje: date) -> str:
        """/salario 4500: acerta o salário líquido que caiu neste ciclo (o bot refaz o livre). Sem valor: mostra."""
        c = e.ciclo_de(hoje, self.cfg_base.dia_pagamento)
        v = e.parse_valor(args[0]) if args else None
        if v is None:
            return (f"💰 Salário deste ciclo: {e.brl(self._renda_do_ciclo(c))} (esperado {e.brl(self.cfg_base.renda)})\n"
                    + ("O bot lê o depósito no banco sozinho; se errar, `/salario 4500`." if self.banco
                       else "Caiu um valor diferente este mês? Mande `/salario 4500`."))
        antes = self._renda_do_ciclo(c)
        self.db.set_opcao(f"renda_ciclo:{c.inicio.isoformat()}", str(round(v, 2)))
        sinal = "+" if v >= antes else "−"
        return (f"💰 Salário do ciclo: {e.brl(antes)} → *{e.brl(v)}* ({sinal}{e.brl(abs(v - antes))} no livre).\n"
                + self.texto_hoje(hoje))

    def detectar_salario(self, hoje: date) -> str | None:
        """Procura no banco o depósito do salário (entrada perto do esperado) e ajusta o livre do ciclo.
        Roda a cada tick na janela do pagamento; uma vez achado, não consulta mais. None = nada a dizer."""
        if self.banco is None:
            return None
        c = e.ciclo_de(hoje, self.cfg_base.dia_pagamento)
        chave = f"renda_ciclo:{c.inicio.isoformat()}"
        if self.db.opcao(chave):
            return None
        esperado = self.cfg_base.renda
        try:
            # 10 dias antes do início: no fim do ano a empresa pode adiantar o salário
            entradas = self.banco.entradas(c.inicio - timedelta(days=10))
        except PluggyErro:
            return None
        faixa = [x for x in entradas if x[1] <= hoje and 0.8 * esperado <= x[2] <= 1.25 * esperado
                 and not NAO_E_SALARIO.search(x[3])]
        achados = [x for x in faixa if TEM_SALARIO.search(x[3])] or [x for x in faixa if not PIX.search(x[3])]
        aviso = ""
        if not achados:
            # há quem receba por Pix: último recurso, só perto do pagamento, depois de esperar o depósito, e avisando
            antes, depois = self.ex.salario_janela
            pix = [x for x in faixa if -antes <= (x[1] - c.inicio).days <= depois]
            if not pix or (hoje - c.inicio).days < min(ESPERA_PIX, depois):
                return None
            achados = [min(pix, key=lambda x: abs(x[2] - esperado))]
            aviso = "\n⚠️ Era um Pix ou transferência, sem dizer que é salário. Se não era, mande `/salario` e o valor certo."
        _, data, valor, _ = achados[-1]
        self.db.set_opcao(chave, str(round(valor, 2)))
        dif = valor - esperado
        txt = f"💰 Salário caiu em {_d(data)}: *{e.brl(valor)}*"
        txt += f" ({'+' if dif >= 0 else '−'}{e.brl(abs(dif))} vs. esperado)" if abs(dif) >= 1 else " (como esperado)"
        return (txt + ".\nAjustei o livre do ciclo. Confira se era mesmo o salário.\n"
                "Descontos como coparticipação mudam o líquido: o bot se adapta a cada mês." + aviso)

    # ---------------------------------------------------------- /alocar
    def _alocacoes(self, c: e.Ciclo) -> list[tuple[date, float, date]]:
        """[(vale desde, R$, vale até)]. Liberação de antes do /inicio não conta: o valor informado já é tudo o
        que a pessoa tem."""
        bruto = json.loads(self.db.opcao(f"alocado:{c.inicio.isoformat()}", "[]"))
        ajuste = self.db.ajuste(c)
        corte = ajuste[0] if ajuste else c.inicio
        lidas = [(date.fromisoformat(d), float(v), date.fromisoformat(ate[0]) if ate else c.fim) for d, v, *ate in bruto]
        return [x for x in lidas if x[0] >= corte]

    def _extras_alocados(self, plano: e.Plano) -> dict[date, float]:
        """Cada liberação vira um extra igual em todos os dias em que ela vale."""
        extras: dict[date, float] = {}
        for d0, v, ate in self._alocacoes(plano.ciclo):
            dias = [d for d in plano.dias() if d0 <= d <= ate]
            for d in dias:
                extras[d] = extras.get(d, 0.0) + v / len(dias)
        return extras

    def _a_alocar(self, p: e.Plano, s: e.Situacao) -> float:
        """Sobra guardada: a de semanas fechadas que ainda não foi liberada para os dias."""
        return max(0.0, s.a_alocar - sum(v for _, v, _ in self._alocacoes(p.ciclo)))

    def alocar(self, args: list[str], hoje: date) -> str:
        """/liberar (ou /alocar): põe a sobra guardada no valor do dia, dividida até o próximo salário.
        /liberar 50: só R$ 50. /liberar semana: só até o domingo desta semana."""
        uso = ("Uso: `/liberar` (tudo, até o próximo salário), `/liberar 50` (só R$ 50) ou "
               "`/liberar semana` (só até domingo). Dá para juntar: `/liberar 50 semana`.")
        semana = "semana" in [a.lower() for a in args]
        valores = [a for a in args if a.lower() not in ("semana", "r$")]
        rotulo = "Hoje"
        if hoje.weekday() == 6:   # domingo à noite: vale a partir de segunda
            hoje += timedelta(days=1)
            rotulo = f"Amanhã, {_d(hoje)}"
        p, s = self.situacao(hoje)
        disponivel = self._a_alocar(p, s)
        v = e.parse_valor(valores[0]) if valores else disponivel
        if len(valores) > 1 or v is None or (valores and v <= 0):
            return uso
        if disponivel < 1:
            return "Não há sobra guardada agora. Ela aparece quando uma semana fecha com sobra."
        pedido = v
        v = round(min(v, disponivel), 2)
        nota = (f"\n(Você pediu {e.brl(pedido)}, mas só havia {e.brl(disponivel)} de sobra guardada.)"
                if pedido > disponivel + 0.005 else "")
        ate = min(hoje + timedelta(days=6 - hoje.weekday()), p.ciclo.fim) if semana else p.ciclo.fim
        dias = [d for d in p.dias() if hoje <= d <= ate]
        self.db.set_opcao(f"alocado:{p.ciclo.inicio.isoformat()}", json.dumps(
            [[d.isoformat(), x, a.isoformat()] for d, x, a in self._alocacoes(p.ciclo)]
            + [[hoje.isoformat(), v, ate.isoformat()]]))
        _, s2 = self.situacao(hoje)
        quando = f"até {NOMES_DIA[ate.weekday()]} {_d(ate)}" + (", véspera do salário" if ate == p.ciclo.fim else "")
        por_dia = (f"+{e.brl(v / len(dias))} por dia, {quando} ({len(dias)} dias)" if len(dias) > 1 else
                   f"tudo num dia só, {quando}")
        return f"✅ {e.brl(v)} liberados: {por_dia}.\n{rotulo}: {e.brl(s2.disponivel)}{nota}"

    def plano(self, hoje: date) -> e.Plano:
        return self.historico(hoje).plano

    def situacao(self, hoje: date) -> tuple[e.Plano, e.Situacao]:
        p = self.plano(hoje)
        return p, e.situacao(self.cfg, p, self.db.gastos_por_dia(p.ciclo), hoje)

    def _texto_alerta(self, p: e.Plano, s: e.Situacao) -> str:
        usado, previsto = e.progresso(self.cfg, p, s)
        return (f"🔔 *Alerta precoce:* você já usou {usado:.0%} do ciclo; o plano previa {previsto:.0%} até hoje.\n"
                + (f"Ainda dá para ajustar: redistribuindo, hoje são {e.brl(s.redistribuido)}." if s.redistribuido > 0
                   else "Para voltar ao plano, o melhor é não gastar mais hoje."))

    # ---------------------------------------------------------- textos
    def texto_virada(self, hoje: date) -> str | None:
        """Mensagem do 1º dia do ciclo: como fechou o anterior."""
        h = self.historico(hoje)
        if hoje != h.plano.ciclo.inicio or not h.resultados:
            return None
        c, r = h.resultados[-1]
        n = self.ex.arrocho_ciclos
        if r >= 0:
            return (f"🎉 *Salário caiu, ciclo novo!*\nO ciclo {_d(c.inicio)}→{_d(c.fim)} fechou com "
                    f"*+{e.brl(r)}*, que foi para o Cofre (total: {e.brl(h.cofre)}).")
        return (f"🔄 *Salário caiu, ciclo novo!*\nO ciclo {_d(c.inicio)}→{_d(c.fim)} fechou em {e.brl(r)}.\n"
                f"Recalendarizado: {e.brl(-r / n)} por ciclo nos próximos {n} ciclos. "
                "Sem reserva, sem rotativo.")

    def _linhas_ferias(self, hoje: date, salario: date) -> list[str]:
        """Contagem das férias e o dinheiro do recibo (config [ferias]). Vazio fora da janela."""
        fe = self.ex.ferias
        if not fe or hoje < fe.inicio - timedelta(days=fe.avisar_dias) or hoje > (fe.mostrar_ate or fe.fim):
            return []
        periodo = f"{_d(fe.inicio)}–{_d(fe.fim)}"
        total = (fe.fim - fe.inicio).days + 1
        if hoje < fe.inicio:
            faltam = (fe.inicio - hoje).days
            quando = "amanhã" if faltam == 1 else f"em {faltam} dias"
            linhas = [f"🏖 Férias {quando} ({periodo})"]
        elif hoje <= fe.fim:
            linhas = [f"🏖 *Férias: dia {(hoje - fe.inicio).days + 1} de {total}* (até {_d(fe.fim)})"]
        else:
            linhas = [f"🏖 Férias acabaram em {_d(fe.fim)}"]
        if fe.recibo and fe.extra >= 1:   # só o extra: o adiantado não aparece
            linhas.append(f"   Extra das férias: {e.brl(fe.extra)} " + ("parado para a viagem" if hoje <= fe.fim
                                                                         else "sem destino (restantes)"))
        return linhas

    def texto_hoje(self, hoje: date) -> str:
        p, s = self.situacao(hoje)
        dia_n = (hoje - p.ciclo.inicio).days + 1
        total = len(p.ciclo.dias())
        linhas = []
        if virada := self.texto_virada(hoje):
            linhas += [virada, ""]
        linhas.append(f"📅 {NOMES_DIA[hoje.weekday()]} {_d(hoje)} · dia {dia_n}/{total}")
        na_faixa = any(a <= hoje + timedelta(days=1) <= b for a, b in self.cfg.iguais)
        if s.disponivel < 0 and na_faixa and s.dias_restantes > 1 and s.restante_ciclo >= 0:
            # Dias por igual a partir de amanhã: o estouro de hoje já está dividido, não é dívida.
            fim = next(b for a, b in self.cfg.iguais if a <= hoje + timedelta(days=1) <= b)
            por_dia = s.restante_ciclo / (s.dias_restantes - 1)
            linhas.append(f"🧾 Hoje você gastou {e.brl(s.gasto_hoje)} (passou {e.brl(-s.disponivel)} do dia)")
            linhas.append(f"💰 *Daqui pra frente: {e.brl(por_dia)} por dia* (igual até {_d(fim)}; o que passou já está dividido)")
            linhas.append(f"🗓 Resta no ciclo: {e.brl(s.restante_ciclo)} · {s.dias_restantes - 1} dias depois de hoje")
            if carteiras := self._linha_carteiras(hoje, p.ciclo):
                linhas.append(carteiras)
            linhas += self._linhas_ferias(hoje, p.ciclo.fim + timedelta(days=1))
            return "\n".join(linhas)
        if s.disponivel >= 0:
            linhas.append(f"💰 *Disponível hoje: {e.brl(s.disponivel)}*")
        else:
            linhas.append(f"⚠️ *Hoje: {e.brl(s.disponivel)}*")
        sinal = "+" if s.acumulado_ontem >= 0 else "−"
        if any(a <= hoje <= b for a, b in self.cfg.iguais):
            detalhe = f"{e.brl(s.cota_hoje)} do dia: o que resta do ciclo ÷ {s.dias_restantes} dias, por igual"
        else:
            detalhe = f"{e.brl(s.cota_hoje)} do dia {sinal} {e.brl(abs(s.acumulado_ontem))} acumulado"
        if s.gasto_hoje > 0:
            detalhe += f" − {e.brl(s.gasto_hoje)} já gasto"
        elif s.gasto_hoje < 0:  # devolução maior que o gasto do dia
            detalhe += f" + {e.brl(-s.gasto_hoje)} que voltou"
        linhas.append(f"   ({detalhe})")
        linhas.append(f"🗓 Resta no ciclo: {e.brl(s.restante_ciclo)} · {s.dias_restantes} dias")
        if carteiras := self._linha_carteiras(hoje, p.ciclo):
            linhas.append(carteiras)
        linhas += self._linhas_ferias(hoje, p.ciclo.fim + timedelta(days=1))
        fora = []  # dinheiro seu que não entra no valor do dia
        if (folga := self._folga()) > 0:
            fora.append(f"🎁 {e.brl(folga)} para viver")
        if (livre_alocar := self._a_alocar(p, s)) >= 1:
            fora.append(f"💼 Sobra guardada: {e.brl(livre_alocar)}, fora do valor do dia. Para usar: /liberar")
        if fora:
            linhas += fora

        if s.restante_ciclo < 0:
            linhas += ["", f"O ciclo passou {e.brl(-s.restante_ciclo)} do previsto. "
                           f"Isso não é o fim: no dia {_d(p.ciclo.fim + timedelta(days=1))} "
                           "o salário entra e o ciclo recomeça."]
        elif s.disponivel < 0 and s.dias_restantes > 1:
            por_dia = -s.disponivel / (s.dias_restantes - 1)
            linhas += ["", f"O excesso sai dos próximos dias: ~{e.brl(por_dia)}/dia a menos. "
                           "Ainda dá para fechar no azul."]

        if s.restante_ciclo >= 0 and e.alerta_precoce(self.cfg, p, s, self.ex.alerta_folga):
            linhas += ["", self._texto_alerta(p, s)]
        return "\n".join(linhas)

    def texto_gastos(self, hoje: date, args: list[str] | None = None) -> str:
        """/gastos lista o que foi lançado hoje (ou `/gastos ontem`): para conferir quando a resposta do bot se perdeu."""
        dia = hoje - timedelta(days=1) if args and args[0].lower() == "ontem" else hoje
        rows = self.db.con.execute(
            "SELECT valor, descricao, categoria, vr, fundo, id FROM gastos WHERE data = ? ORDER BY id",
            (dia.isoformat(),)).fetchall()
        nome = "hoje" if dia == hoje else "ontem"
        if not rows:
            return f"🧾 Nada lançado {nome} ({_d(dia)})."
        carteira = {1: " · VR", 2: " · VA", 3: " · pra viver"}
        linhas = [f"🧾 *Lançado {nome}* ({_d(dia)})"]
        for valor, desc, cat, vr, fundo, gid in rows:
            extra = carteira.get(vr, "") + (" · fundo" if fundo else "")
            linhas.append(f"• #{gid} {e.brl(valor)} {desc} ({cat}{extra})")
        do_dia = sum(r[0] for r in rows if not r[3] and not r[4])
        linhas.append(f"*Do valor do dia: {e.brl(do_dia)}*" + (" (o resto saiu de VR/VA/fundo)" if do_dia != sum(r[0] for r in rows) else ""))
        return "\n".join(linhas)

    def texto_stress(self, hoje: date, args: list[str] | None = None) -> str:
        """/stress: quanto ainda dá para estressar hoje. /stress 300: o que acontece se eu gastar 300 a mais."""
        p, s = self.situacao(hoje)
        m = e.margem_estresse(self.cfg, p, s)
        fut = m.dias_futuros
        n = self.ex.arrocho_ciclos

        def depois(x: float) -> str:
            ef = e.efeito_gasto_extra(s, x, fut, n)
            if ef["estouro"] > 0:
                return f"passa {e.brl(ef['estouro'])} do ciclo (arrocho de {e.brl(ef['arrocho_por_ciclo'])}/ciclo por {n} ciclos)"
            return f"sobram {e.brl(ef['por_dia'])}/dia nos próximos {fut} dias" if fut else "fecha o ciclo"

        if args:
            v = e.parse_valor(args[0])
            if v is None or v <= 0:
                return "Uso: `/stress` (quanto dá) ou `/stress 300` (e se eu gastar 300 a mais hoje?)."
            nivel = ("dentro do disponível de hoje" if v <= m.conforto + 0.005 else
                     "estresse moderado" if v <= m.moderado + 0.005 else
                     "perto do teto" if v <= m.teto + 0.005 else "além do teto do ciclo")
            return f"🧪 *Gastar mais {e.brl(v)} hoje* ({nivel})\n→ {depois(v)}."
        if s.restante_ciclo <= 0:
            return (f"🚫 O ciclo já está no limite ({e.brl(s.restante_ciclo)}). Qualquer gasto vira arrocho "
                    f"(R$ 100 a mais = {e.brl(100 / n)}/ciclo por {n} ciclos). Cabe o que estiver no VR/VA.")
        linhas = [f"🧪 *Quanto dá para estressar hoje* ({NOMES_DIA[hoje.weekday()]} {_d(hoje)})",
                  f"🟢 Conforto: *{e.brl(m.conforto)}* (o disponível de hoje)"]
        if m.moderado > m.conforto + 0.5:
            linhas.append(f"🟡 Moderado: *{e.brl(m.moderado)}* → {depois(m.moderado)} "
                          f"(cada dia fica com {m.piso:.0%} da cota)")
        if m.teto > m.moderado + 0.5:
            linhas.append(f"🔴 Teto: *{e.brl(m.teto)}* → {depois(m.teto)} (só VR/VA até o dia {_d(p.ciclo.fim)})")
        if (folga := self._folga()) > 0:
            linhas.append(f"🎁 Fora do dia: {e.brl(folga)} para viver, se for emergência de verdade.")
        linhas.append("Simular: `/stress 300`. Passar do teto vira arrocho, não é multa.")
        return "\n".join(linhas)

    # ---------------------------------------------------------- carteiras VR / VA
    CARTEIRAS = {1: ("VR", "🍽"), 2: ("VA", "🛒")}

    def _credito(self, cod: int) -> float:
        return self.vr if cod == 1 else self.va

    def _va_ate(self, hoje: date) -> date | None:
        """Fim do plano de espalhar o VA (`/va meses 3`); None se não há plano ou ele já passou."""
        bruto = self.db.opcao("va_ate")
        if not bruto:
            return None
        ate = date.fromisoformat(bruto)
        return ate if hoje <= ate else None

    def _ref(self, cod: int) -> tuple[float, int, str, date | None] | None:
        """Último acerto /vr ou /va: (saldo, id do último gasto na hora, início do ciclo, dia do acerto).
        Acertos antigos (antes de 16/12/2026) não guardavam o dia: vem None."""
        if not (ref := self.db.opcao(f"carteira{cod}")):
            return None
        saldo, id_ref, inicio, *quando = ref.split("|")
        return float(saldo), int(id_ref), inicio, date.fromisoformat(quando[0]) if quando else None

    def _adiantado(self, inicio: date) -> date | None:
        """Dia em que caiu, adiantado, o crédito de VR/VA do ciclo que começa em `inicio` (config
        `creditos_adiantados`; ex.: crédito em 18/12 para o ciclo de 24/12). None = crédito normal, no início."""
        dia = self.cfg.dia_pagamento
        return next((d for d in self.ex.creditos_adiantados
                     if e.ciclo_seguinte(e.ciclo_de(d, dia), dia).inicio == inicio), None)

    def _ja_no_saldo(self, cod: int, inicio: date) -> bool:
        """O crédito do ciclo `inicio` caiu adiantado e o último acerto com o app foi depois dele."""
        d, r = self._adiantado(inicio), self._ref(cod)
        return bool(d and r and r[3] and r[3] >= d)

    def _saldo_carteira(self, cod: int, hoje: date) -> float:
        """Crédito do ciclo (config) menos os gastos; ou o saldo que você informou em /vr ou /va, menos o que foi
        lançado depois dele, mais o crédito de cada ciclo que começou desde então (o cartão não zera na virada).
        Crédito adiantado (ver `_adiantado`) já acertado com o app não é somado de novo quando o ciclo dele começa."""
        dia = self.cfg.dia_pagamento
        c = e.ciclo_de(hoje, dia)
        if (r := self._ref(cod)) and r[2] <= c.inicio.isoformat():
            saldo, id_ref, inicio, _ = r
            creditos, prox = 0, e.ciclo_de(date.fromisoformat(inicio), dia)
            while prox.inicio < c.inicio:
                prox = e.ciclo_seguinte(prox, dia)
                creditos += not self._ja_no_saldo(cod, prox.inicio)
            return saldo + creditos * self._credito(cod) - self.db.gasto_carteira_desde(cod, id_ref)
        return self._credito(cod) - self.db.gasto_carteira(cod, c)

    def _texto_saldo(self, cod: int, hoje: date) -> str:
        nome, emoji = self.CARTEIRAS[cod]
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        saldo = self._saldo_carteira(cod, hoje)
        if cod == 2 and (meta := self._va_usar(c)) is not None:
            falta = max(0.0, meta - self.db.gasto_carteira(2, c))
            return (f"{emoji} {nome} {e.brl(saldo)} (usar neste ciclo: {e.brl(falta)} = "
                    f"{e.brl(falta / ((c.fim - hoje).days + 1))}/dia; o resto fica de reserva)")
        if cod == 2 and (ate := self._va_ate(hoje)):
            futuros, prox = 0, e.ciclo_seguinte(c, self.cfg.dia_pagamento)
            while prox.inicio <= ate:  # créditos normais que ainda caem dentro do plano (dias 27)
                futuros += not self._ja_no_saldo(cod, prox.inicio)  # adiantado e já acertado: não conta de novo
                prox = e.ciclo_seguinte(prox, self.cfg.dia_pagamento)
            total = saldo + futuros * self.va
            extra = f", contando +{futuros} de {e.brl(self.va)}" if futuros else ""
            return f"{emoji} {nome} {e.brl(saldo)} ({e.brl(total / ((ate - hoje).days + 1))}/dia até {_d(ate)}{extra})"
        fim, prox = c.fim, e.ciclo_seguinte(c, self.cfg.dia_pagamento)
        if self._ja_no_saldo(cod, prox.inicio):  # o crédito do próximo ciclo já caiu: tem de durar até o fim dele
            fim = prox.fim
        ate = f" até {_d(fim)}" if fim != c.fim else ""
        return f"{emoji} {nome} {e.brl(saldo)} ({e.brl(saldo / ((fim - hoje).days + 1))}/dia{ate})"

    def _va_usar(self, c) -> float | None:
        """Quanto do VA você quer gastar neste ciclo (`/va usar 600`); o resto do saldo fica de reserva."""
        bruto = self.db.opcao("va_usar")
        if not bruto:
            return None
        valor, inicio = bruto.split("|")
        return float(valor) if inicio == c.inicio.isoformat() else None

    def va_usar(self, args: list[str], hoje: date) -> str:
        """/va usar 600: neste ciclo o "por dia" do VA considera só esse valor; o que passar disso é reserva
        para os próximos ciclos. Vale só no ciclo em que foi dado."""
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        v = e.parse_valor(args[0]) if args else None
        if v is None:
            return "Uso: `/va usar 600` (quanto gastar de VA neste ciclo; o resto fica de reserva) · `/va usar 0` desliga."
        self.db.set_opcao("va_usar", f"{v}|{c.inicio.isoformat()}" if v > 0 else "")
        return f"🛒 Ok.\n{self._texto_saldo(2, hoje)}"

    def va_meses(self, args: list[str], hoje: date) -> str:
        """/va meses 3: espalha o saldo do VA por 3 ciclos (o "por dia" passa a dividir por esse prazo).
        /va meses 1 desliga. O saldo informado em /va continua valendo, e cada ciclo novo soma o crédito normal."""
        n = int(args[0]) if args and args[0].isdigit() else 0
        if not 1 <= n <= 12:
            ate = self._va_ate(hoje)
            return ("Uso: `/va meses 3` (espalha o VA por 3 ciclos) · `/va meses 1` desliga."
                    + (f"\nPlano atual: até {_d(ate)}." if ate else ""))
        if n == 1:
            self.db.set_opcao("va_ate", "")
            return f"Plano desligado: o VA volta a ser dividido até o próximo crédito.\n{self._texto_saldo(2, hoje)}"
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        for _ in range(n - 1):
            c = e.ciclo_de(c.fim + timedelta(days=1), self.cfg.dia_pagamento)
        self.db.set_opcao("va_ate", c.fim.isoformat())
        return (f"🛒 VA espalhado por {n} ciclos (até {_d(c.fim)}).\n{self._texto_saldo(2, hoje)}\n"
                f"Acerte com o app: `/va SALDO`. Cada crédito novo soma ao saldo e o por dia sobe.")

    def _linha_carteiras(self, hoje: date, c) -> str | None:
        partes = [self._texto_saldo(cod, hoje) for cod in self.CARTEIRAS if self._credito(cod)]
        return " · ".join(partes) or None

    def set_carteira(self, cod: int, args: list[str], hoje: date) -> str:
        """/vr 266,28 ou /va 307,71: acerta o saldo da carteira com o do app Ticket (vale até o próximo ciclo)."""
        nome = self.CARTEIRAS[cod][0]
        v = e.parse_valor(args[0]) if args else None
        if v is None:
            return f"{self._texto_saldo(cod, hoje)}\nPara acertar com o app: `/{nome.lower()} 266,28`"
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        self.db.set_opcao(f"carteira{cod}", f"{v}|{self.db.ultimo_gasto_id()}|{c.inicio.isoformat()}|{hoje.isoformat()}")
        return f"✅ Saldo {nome} acertado.\n{self._texto_saldo(cod, hoje)}"

    def previa_troca(self, cmd: str, args: list[str], hoje: date) -> str | None:
        """Para comandos que SOBRESCREVEM um valor (/vr /va /reserva /fgts /folga 140): devolve o
        "antes → depois" para o usuário confirmar. None = não há o que confirmar (ex.: só consulta)."""
        v = e.parse_valor(args[0].lstrip("+-")) if args else None
        if v is None or (cmd == "folga" and args[0][0] in "+-"):
            return None
        if cmd in ("vr", "va"):
            cod = 1 if cmd == "vr" else 2
            nome, emoji = self.CARTEIRAS[cod]
            antes = self._saldo_carteira(cod, hoje)
            return (f"{emoji} Trocar o saldo do {nome}?\n{e.brl(antes)} → *{e.brl(v)}* ({"+" if v >= antes else ""}{e.brl(v - antes)})\n\n"
                    f"*sim* = acertar o saldo com o app\nFoi um gasto? Mande `{cmd} {args[0]} almoço`")
        antes, nome = {"reserva": (self._reserva(), "a reserva"),
                       "fgts": (self._fgts(hoje)[1], "o saldo do FGTS"),
                       "folga": (self._folga(), "o dinheiro de viver")}[cmd]
        extra = ""
        if cmd == "folga" and v - antes >= self.DINHEIRO_NOVO_MIN:
            extra = f"\n💡 Entram {e.brl(v - antes)} novos: parte é para *guardar*? Depois do sim, `/guardar VALOR`."
        return f"Trocar {nome}?\n{e.brl(antes)} → *{e.brl(v)}* ({"+" if v >= antes else ""}{e.brl(v - antes)}){extra}\n\n*sim* para confirmar"

    def recategorizar(self, hoje: date, args: list[str] | None = None) -> str:
        """/recat: refaz a categoria dos gastos 'Outros' do ciclo com as palavras-chave atuais.
        /recat tudo: desde o primeiro gasto."""
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        if args and args[0].lower() == "tudo":
            c = replace(c, inicio=self.db.primeiro_gasto() or c.inicio)
        mudou = self.db.recategorizar_outros(c, self.categoria_de)  # palavra-chave, loja aprendida e banco
        if not mudou:
            return "Nada para recategorizar: os 'Outros' não batem com nenhuma palavra-chave."
        linhas = [f"🏷 Recategorizei {len(mudou)}:"] + [f"• {d[:28]} · {e.brl(v)} → {n}" for d, v, n in mudou]
        return "\n".join(linhas)

    @staticmethod
    def _linha_categoria(cat: str, total: float, vr: float) -> str:
        return f"  {cat}: {e.brl(total)}" + (f" (VR {e.brl(vr)})" if vr else "")

    def texto_carteira(self, hoje: date) -> str:
        """/carteira: posições de renda fixa lidas da Pluggy, relógio do IR e gatilho da Fase 2."""
        if self.banco is None:
            return "🏦 Isto precisa da leitura do banco, que é opcional e não está ligada aqui. Para ligar, veja \"Ler o extrato do banco\" no README."
        try:
            lotes = [x for x in self.banco.investimentos() if x.get("emissao") and x.get("saldo") is not None]
        except Exception as erro:  # PluggyErro ou rede: mensagem curta, sem derrubar o bot
            return f"⚠️ Não consegui ler a carteira: {erro}."
        if not lotes:
            return "Nenhum investimento encontrado na Pluggy."
        lotes.sort(key=lambda x: x["emissao"])
        total = sum(x["saldo"] for x in lotes)
        aportado = sum(x.get("aportado") or 0 for x in lotes)
        linhas = [f"💼 *Carteira* ({len(lotes)} lotes) · saldo {e.brl(total)} (aportado {e.brl(aportado)})", ""]
        for x in lotes:
            emissao = date.fromisoformat(x["emissao"])
            dias = (hoje - emissao).days
            queda = ct.proxima_queda(emissao, hoje)
            prox = f"{queda[1]:.1%} em {_d(queda[0])}/{str(queda[0].year)[2:]}" if queda else "já em 15%"
            linhas.append(f"{_d(emissao)}/{str(emissao.year)[2:]} · {dias}d · {e.brl(x['saldo'])} · IR {ct.aliquota(dias):.1%} → {prox}")
        ultimo = max(ct.data_aliquota_final(date.fromisoformat(x["emissao"])) for x in lotes)
        linhas += ["", f"Tudo a 15% só em {ultimo.strftime('%d/%m/%Y')} (IR conta por aporte)."]
        custo, meses = self.ex.gatilho_custo_mensal, self.ex.gatilho_meses
        if custo:
            falta = ct.falta_para_gatilho(total, custo, meses)
            linhas.append(f"Reserva: {ct.meses_de_reserva(total, custo):.1f} de {meses} meses de custo ({e.brl(custo)}/mês)"
                          + (f" · faltam {e.brl(falta)} para abrir a Fase 2" if falta else " · ✅ Fase 2 liberada"))
        return "\n".join(linhas)

    # ---------------------------------------------------------- cartão de milhas
    def _fatura_milhas(self, hoje: date) -> tuple[dict | None, list[dict], date, date, float]:
        """(cartão de milhas, outros cartões, último fechamento, próximo fechamento, fatura em aberto)."""
        mc = self.ex.milhas
        cartoes = self.banco.cartoes(hoje - timedelta(days=150))
        meu = next((c for c in cartoes if mc.cartao in c["nome"].lower()), None)
        outros = [c for c in cartoes if c is not meu]
        fechadas = [f for f in (meu or {}).get("faturas", []) if f[0] <= hoje]
        fechou = fechadas[-1][0] if fechadas else hoje - timedelta(days=31)
        fecha = mi.mes_seguinte(fechou)
        aberta = mi.fatura_aberta(meu["lancamentos"], fechou, fecha) if meu else 0.0
        self.db.set_opcao("milhas_fecha", fecha.isoformat())
        return meu, outros, fechou, fecha, aberta

    def texto_milhas(self, hoje: date, args: list[str] | None = None) -> str:
        """/milhas: saldo e valor das milhas, fatura do cartão de milhas × isenção da anuidade e o que passou
        nos outros cartões sem render milha. /milhas 1200 grava o saldo do app do programa."""
        mc = self.ex.milhas
        if mc is None:
            return "✈️ O controle de milhas é opcional e não está ligado. Para ligar, preencha a seção [milhas] do config.toml, abra o instalar.bat e escolha Colocar no ar."
        if args:
            v = e.parse_valor(args[0])
            if v is None:
                return f"Uso: `/milhas` mostra · `/milhas 1200` grava o saldo do app {mc.programa}."
            self.db.set_opcao("milhas_saldo", str(round(v)))
            self.db.set_opcao("milhas_data", hoje.isoformat())
        n = lambda x: f"{x:,.0f}".replace(",", ".")
        linhas = [f"✈️ *Milhas {mc.programa}*"]
        ganho = None
        if saldo := self.db.opcao("milhas_saldo"):
            s, quando = float(saldo), date.fromisoformat(self.db.opcao("milhas_data"))
            ganho = mi.valor(s, mc)
            linhas.append(f"Saldo: *{n(s)} milhas* (conferido em {_d(quando)}) ≈ {e.brl(ganho[0])} a {e.brl(ganho[1])}")
        else:
            linhas.append(f"Saldo: mande `/milhas SALDO` com o número do app {mc.programa}.")
        if self.banco is None:
            return "\n".join(linhas + ["", "🏦 A Pluggy não está configurada: não dá para ler a fatura."])
        try:
            meu, outros, fechou, fecha, aberta = self._fatura_milhas(hoje)
        except Exception as erro:  # PluggyErro ou rede: mensagem curta, sem derrubar o bot
            return "\n".join(linhas + ["", f"⚠️ Não consegui ler as faturas: {erro}."])
        if meu is None:
            return "\n".join(linhas + ["", f"Não achei um cartão com '{mc.cartao}' no nome na Pluggy."])
        dias = (fecha - hoje).days
        linhas += ["", f"*Fatura em aberto* (fecha ~{_d(fecha)}, em {dias} dias): {e.brl(aberta)} → ~{n(aberta * mc.por_real)} milhas",
                   "  (já conta as parcelas que vão cair nela)"]
        falta = mi.falta_isencao(aberta, mc)
        linhas.append(f"⚠️ Faltam *{e.brl(falta)}* para os {e.brl(mc.isencao)} que isentam a mensalidade" if falta
                      else f"✅ Passou de {e.brl(mc.isencao)}: deve ficar sem mensalidade")
        if tarifas := meu.get("tarifas"):
            cobrado = sum(v for _, v in tarifas if v > 0)
            pago = round(sum(v for _, v in tarifas), 2)
            linhas += ["", f"💳 *Mensalidade do cartão* desde {_d(tarifas[0][0])}: cobrado {e.brl(cobrado)}, "
                           f"devolvido {e.brl(cobrado - pago)} → você pagou *{e.brl(pago)}*"]
            cobrancas = [v for _, v in tarifas if v > 0]
            pares = mi.devolucao_por_fatura(meu["faturas"], tarifas, mc.mensalidade or (max(cobrancas) if cobrancas else 0.0))
            if pares:
                linhas.append("  Fatura × devolução (para descobrir a regra):")
                linhas += [f"  • vence {_d(venc)}: {e.brl(total)} → devolveram {frac:.0%}" for venc, total, frac in pares[-4:]]
            if ganho and pago > ganho[1]:
                linhas.append("  Até agora o cartão custou mais do que as milhas valem.")
            elif ganho and pago < ganho[0]:
                linhas.append("  Até agora as milhas valem mais do que a mensalidade paga. ✅")
        fechadas = [f for f in meu["faturas"] if f[0] <= hoje][-3:]
        if fechadas:
            linhas += ["", "*Últimas faturas*"]
            linhas += [f"• vence {_d(venc)}: {e.brl(total)} · ~{n(total * mc.por_real)} milhas "
                       + ("✅" if total >= mc.isencao else f"(abaixo de {e.brl(mc.isencao)})") for _, venc, total in fechadas]
        ultimas = [[f for f in c["faturas"] if f[0] <= hoje] for c in outros]
        soma = sum(f[-1][2] for f in ultimas if f and f[-1][2] > 0)
        if soma >= 1:
            vmin, vmax = mi.valor(soma * mc.por_real, mc)
            linhas += ["", f"💸 Nos outros cartões a última fatura somou {e.brl(soma)}: no cartão de milhas seriam "
                           f"~{n(soma * mc.por_real)} milhas ({e.brl(vmin)} a {e.brl(vmax)}). "
                           "Parcela antiga não dá para mudar; compra nova, sim."]
        linhas += ["", "Milha vence: confira a aba *Milhas a vencer* no app de vez em quando.",
                   "Nunca gaste a mais para ganhar milha: R$ 100 rendem uns R$ 0,60 a 1."]
        return "\n".join(linhas)

    def _folga(self) -> float:
        return float(self.db.opcao("folga", "0"))

    def folga(self, args: list[str], hoje: date | None = None) -> str:
        """/folga 140 define o saldo · /folga -60 desconta um gasto · /folga mostra. Fora do valor do dia.
        `/folga -60 almoço` também grava o gasto (vr=3) só para as estatísticas: não entra no dia."""
        if not args:
            return (f"🎁 Dinheiro de viver: {e.brl(self._folga())}\n"
                    "`/folga 140` define · `/folga -60` desconta um gasto · "
                    "`/folga -60 almoço` desconta e registra nas estatísticas")
        bruto = args[0].strip()
        v = e.parse_valor(bruto.lstrip("-+"))
        if v is None:
            return "Não entendi. Use `/folga 140` (define) ou `/folga -60` (desconta)."
        aviso = ""
        antes = self._folga()
        if bruto.startswith("-"):
            novo = max(0.0, antes - v)
            if v > antes:
                aviso = f"\n⚠️ Você descontou {e.brl(v)} mas só havia {e.brl(antes)}: zerei. O resto não sai do valor do dia."
        elif bruto.startswith("+"):
            novo = self._folga() + v
        else:
            novo = v
        self.db.set_opcao("folga", str(round(novo, 2)))
        desc = " ".join(args[1:]).strip()
        if bruto.startswith("-") and desc and hoje is not None:
            self.db.add_gasto(e.Lancamento(valor=v, descricao=desc, categoria=e.categorizar(desc),
                                           cartao="", data=hoje, vr=3))
            aviso += f"\n📊 Registrei {e.brl(v)} em {desc} nas estatísticas (fora do valor do dia)."
        if novo - antes >= self.DINHEIRO_NOVO_MIN:
            aviso += self.LEMBRETE_DESTINO.format(valor=e.brl(novo - antes))
        return f"🎁 Dinheiro de viver: {e.brl(novo)} (aparece no bom dia; não mexe no valor do dia){aviso}"

    # ---------------------------------------------------------- dinheiro guardado (fora dos ciclos)
    DINHEIRO_NOVO_MIN = 100.0  # entrada a partir daqui sempre pergunta "e o que é para guardar?"
    LEMBRETE_DESTINO = ("\n\n💡 Entrou {valor} como *para viver*. Se parte disso é para *guardar* (sua meta), "
                        "mande `/guardar VALOR descrição`: senão o modelo não enxerga esse dinheiro.")

    def _guardado(self) -> list[dict]:
        return json.loads(self.db.opcao("guardado", "[]"))

    def total_guardado(self) -> float:
        return round(sum(x["v"] for x in self._guardado()), 2)

    def guardar(self, args: list[str], hoje: date) -> str:
        """/guardar 400 presente: dinheiro que entrou fora do ciclo e é para o apê (soma no /ape).
        /guardar -100 motivo: tira. /guardar sozinho lista."""
        lista = self._guardado()
        v = e.parse_valor(args[0].lstrip("-")) if args else None
        if not args or v is None:
            if not lista:
                return "🐷 Nada guardado fora dos ciclos ainda.\nUso: `/guardar 400 presente` · `/guardar -100 motivo` tira."
            linhas = ["🐷 *Extras mandados para o apê* (dinheiro de fora do ciclo; soma no /ape)"]
            linhas += [f"• {x['d'][8:]}/{x['d'][5:7]} · {e.brl(x['v'])} · {x['desc']}" for x in lista]
            return "\n".join(linhas + [f"*Total: {e.brl(self.total_guardado())}*"])
        v = -v if args[0].startswith("-") else v
        if v < 0 and -v > self.total_guardado():
            return f"Só há {e.brl(self.total_guardado())} guardado; não dá para tirar {e.brl(-v)}."
        resto = args[1:]
        repetir = bool(resto) and resto[-1].lower() == "repetir"
        if repetir:
            resto = resto[:-1]
        igual = next((x for x in lista if v > 0 and abs(x["v"] - v) <= 1.0), None)
        if igual and not repetir:
            return (f"⚠️ Já há {e.brl(igual['v'])} guardado em {igual['d'][8:]}/{igual['d'][5:7]} ({igual['desc']}). "
                    f"Não guardei para não contar duas vezes. Se é outro dinheiro, mande de novo com `repetir` no fim.")
        lista.append({"d": hoje.isoformat(), "v": round(v, 2), "desc": " ".join(resto) or "sem descrição"})
        self.db.set_opcao("guardado", json.dumps(lista, ensure_ascii=False))
        return (f"🐷 {'Guardado' if v > 0 else 'Retirado'}: {e.brl(abs(v))}. Extras já mandados para o apê: "
                f"*{e.brl(self.total_guardado())}* (entra no /ape; `/guardar` lista).\n"
                "Se você também somou isso em /reserva, não conte duas vezes.")

    def texto_fds(self, hoje: date) -> str:
        p, s = self.situacao(hoje)
        valor, dias = e.fim_de_semana(self.cfg, p, s)
        if not dias:
            return "O ciclo acaba antes do fim de semana. Novo salário chegando 🎉"
        periodo = f"{NOMES_DIA[dias[0].weekday()]} {_d(dias[0])} a {NOMES_DIA[dias[-1].weekday()]} {_d(dias[-1])}"
        if valor < 0:
            cab = (f"⚠️ *O fim de semana já está {e.brl(-valor)} acima do planejado*\n"
                   "O que passar sai dos dias seguintes.")
        elif hoje.weekday() >= 4:
            cab = f"🎉 *Seu fim de semana ainda tem {e.brl(valor)}*"
        else:
            cab = f"🎉 *Seu próximo fim de semana: {e.brl(valor)}*"
        linhas = [cab, f"({periodo})", "", "O plano para cada dia:"]
        for d in dias:
            linhas.append(f"  {NOMES_DIA[d.weekday()]}: {e.brl(e.cota(self.cfg, p, d))}")
        if valor < 0:
            return "\n".join(linhas)
        if hoje.weekday() < 4:
            linhas += ["", "Considerando que você não passe do valor dos dias até lá."]
        linhas += ["", "Dica: defina hoje quanto vai levar para o rolê. Fica mais fácil decidir antes do que no meio da noite."]
        return "\n".join(linhas)

    def texto_ciclo(self, hoje: date) -> str:
        h = self.historico(hoje)
        p = h.plano
        s = e.situacao(self.cfg, p, self.db.gastos_por_dia(p.ciclo), hoje)
        c = p.ciclo
        linhas = [f"🗓 *Ciclo {_d(c.inicio)} → {_d(c.fim)}*", ""]
        if p.parcial:
            linhas.append(f"Começo ajustado em {_d(p.inicio)}: "
                          f"{e.brl(p.livre - p.bonus + p.arrocho + p.imprevisto)} livres")
        else:
            linhas += [
                f"Renda fixa:      {e.brl(p.renda)}",
                f"− Fixos:         {e.brl(self.cfg.total_fixos_em(c))}",
                f"− Parcelas:      {e.brl(p.parcelas)}",
            ]
            if guardar := self.cfg.poupanca_em(p.ciclo):
                linhas.append(f"− Guardar:       {e.brl(guardar)}")
        if p.imprevisto:
            linhas.append(f"− Imprevistos:   {e.brl(p.imprevisto)}")
        if p.arrocho:
            linhas.append(f"− Arrocho:       {e.brl(p.arrocho)}")
        if p.bonus:
            linhas.append(f"+ Bônus (extra): {e.brl(p.bonus)}")
        linhas += [
            f"= *Livre:        {e.brl(p.livre)}*",
            "",
            f"Gasto até agora: {e.brl(s.gasto_ciclo)}",
            f"Resta:           {e.brl(s.restante_ciclo)} ({s.dias_restantes} dias)",
        ]
        cats = self.db.categorias_com_vr(c.inicio, c.fim)
        if cats:
            linhas += ["", "*Por categoria* (inclui o que você pagou com VR)"]
            linhas += [self._linha_categoria(cat, v, vr) for cat, v, vr in cats]
        extra = self.db.rendas_extras(c)
        if extra:
            linhas += ["", f"💼 Renda extra guardada fora do orçamento: {e.brl(extra)}"]
        if carteiras := self._linha_carteiras(hoje, c):
            linhas.append(carteiras)
        if self.ex.imprevisto_meta:
            linhas.append(f"🧯 Fundo de imprevistos: {e.brl(h.fundo)} de {e.brl(self.ex.imprevisto_meta)}")
        if h.cofre:
            linhas.append(f"🏦 Cofre (sobras dos ciclos): {e.brl(h.cofre)}")
        if espelho := self._texto_espelho(c.inicio, c.fim):
            linhas += ["", espelho]
        return "\n".join(linhas)

    # ---------------------------------------------------------- espelho, pista, semana, PLR
    def _espelho_ligado(self) -> bool:
        return self.db.opcao("espelho", "1" if self.ex.espelho_ligado else "0") == "1"

    def _texto_espelho(self, ini: date, fim: date) -> str | None:
        if not (self._espelho_ligado() and self.ex.espelho_valor):
            return None
        cats = dict(self.db.categorias_entre(ini, fim))
        total = sum(cats.get(k, 0.0) for k in self.ex.espelho_categorias)
        if not total:
            return None
        nomes = " + ".join(k.lower() for k in self.ex.espelho_categorias)
        return (f"🪞 {nomes.capitalize()}: {e.brl(total)} = "
                f"{total / self.ex.espelho_valor:.1%} do {self.ex.espelho_sonho} ({e.brl(self.ex.espelho_valor)})")

    def _reserva(self) -> float:
        return float(self.db.opcao("reserva", str(self.ex.reserva)))

    def set_reserva(self, args: list[str], hoje: date | None = None) -> str:
        v = e.parse_valor(args[0]) if args else None
        if v is None:
            return f"Reserva atual: {e.brl(self._reserva())}\nPara atualizar: /reserva 23100"
        self.db.set_opcao("reserva", str(v))
        return f"✅ Reserva atualizada: {e.brl(v)}\n\n" + self.texto_pista(hoje)

    def _fgts(self, hoje: date) -> tuple[float, float, date]:
        """(saldo estimado hoje, último saldo conferido, data dele)."""
        seg = self.ex.seguranca
        base = float(self.db.opcao("fgts_saldo", str(seg.fgts if seg else 0)))
        data = date.fromisoformat(self.db.opcao("fgts_data", (self.ex.fgts_data or hoje).isoformat()))
        bruto = self.ex.apartamento.salario_bruto if self.ex.apartamento else 0.0
        return ap.estimar_fgts(base, data, hoje, bruto), base, data

    def set_fgts(self, args: list[str], hoje: date) -> str:
        """/fgts 16200: grava o saldo real e compara com o que a conta estimava."""
        estimado, base, data = self._fgts(hoje)
        v = e.parse_valor(args[0]) if args else None
        if v is None:
            return (f"FGTS: último saldo conferido {e.brl(base)} em {data.strftime('%d/%m/%Y')}; "
                    f"estimado hoje {e.brl(estimado)}.\nPara atualizar: /fgts 16200")
        meses = ap.meses_entre(data, hoje)
        self.db.set_opcao("fgts_saldo", str(v))
        self.db.set_opcao("fgts_data", hoje.isoformat())
        linhas = [f"✅ FGTS: {e.brl(v)} (conferido em {hoje.strftime('%d/%m/%Y')})"]
        if meses >= 1:
            dif = v - estimado
            real_mes = (v - base) / meses
            linhas += [f"A conta estimava {e.brl(estimado)}: diferença de {e.brl(dif)}.",
                       f"Entrou em média {e.brl(real_mes)}/mês nos últimos {meses} meses."]
        return "\n".join(linhas) + "\n\n" + self.texto_ape(hoje)

    def texto_lembrete_fgts(self, hoje: date) -> str | None:
        """Passados 6 meses do último saldo conferido, lembra (toda segunda) até você mandar /fgts."""
        estimado, base, data = self._fgts(hoje)
        if not base or (hoje - data).days < 182:   # sem FGTS no config: nada a lembrar
            return None
        m = ap.meses_entre(data, hoje)
        bruto = self.ex.apartamento.salario_bruto if self.ex.apartamento else 0.0
        return (f"🔔 *Hora de conferir o FGTS* (faz {m} meses)\n\n"
                f"Último saldo: {e.brl(base)} em {data.strftime('%d/%m/%Y')}\n"
                f"+ {m} × {e.brl(0.08 * bruto)} (8% do bruto) + rendimento de ~3% ao ano\n"
                f"= *estimado hoje: {e.brl(estimado)}*\n\n"
                "O saldo real está no app FGTS. Com ele, a estimativa se corrige "
                "e refaz a meta do apartamento.")

    def _simular_ape(self, m: ap.MetaApe, disponivel: float, args: list[str], hoje: date) -> str:
        """/ape salario 8500 guardar 800 extras 80 gastar 11000: compara com o cenário base, sem salvar nada."""
        uso = ("Uso: `/ape salario 8500 guardar 800 extras 80 gastar 11000`\n"
               "  salario: novo bruto (muda o FGTS)\n"
               "  guardar: Cofre por mês\n"
               "  extras: % da PLR/13º que vai para o apê\n"
               "  gastar: tira esse valor do que já há (ex.: uma compra grande)\n"
               "  retorno: rendimento anual líquido do que você investe (ex.: 11). Sem ele o /ape não rende nada")
        if len(args) % 2:
            return uso
        mud, rotulos, dj, retorno = {}, [], 0.0, None
        for chave, bruto in zip(args[::2], args[1::2]):
            v = e.parse_valor(bruto)
            chave = chave.lower()
            if v is None or v < 0 or chave not in ("salario", "guardar", "extras", "gastar", "dj", "retorno"):
                return uso
            if chave == "salario":
                mud["salario_bruto"] = v
                rotulos.append(f"bruto {e.brl(v)}")
            elif chave == "guardar":
                mud["poupanca_mensal"] = v
                rotulos.append(f"Cofre {e.brl(v)}/mês")
            elif chave == "extras":
                pct = min(v / 100 if v > 1 else v, 1.0)
                mud["extras_pct_ape"] = pct
                rotulos.append(f"{pct:.0%} dos extras")
            elif chave == "retorno":
                retorno = v / 100 if v > 1 else v
                rotulos.append(f"retorno {retorno:.1%} a.a. líquido")
            else:
                dj = v
                rotulos.append(f"{e.brl(v)} fora da entrada")
        novo = replace(m, **mud)
        disp_novo = max(0.0, disponivel - dj)

        def quando(meses, data):
            if meses is None:
                return "sem ritmo"
            return "já dá" if meses == 0 else f"{data.strftime('%m/%Y')} (aos {ap.idade_em(m.nascimento, data)})"

        linhas = ["🔮 *Simulação do apê* (não salva nada)", "Mudanças: " + " · ".join(rotulos), "",
                  f"Ritmo: {e.brl(ap.ritmo_mensal(m))}/mês → *{e.brl(ap.ritmo_mensal(novo))}/mês*", ""]
        antes = ap.projetar(m, disponivel, hoje)
        if retorno is None:
            depois = ap.projetar(novo, disp_novo, hoje)
        else:
            depois = ap.projetar_com_retorno(novo, disp_novo, min(self._fgts(hoje)[0], disp_novo), hoje, retorno)
            linhas.append("Com retorno: o que você investe rende; o FGTS rende ~3% a.a. (a base de hoje não rende nada).")
            linhas.append("")
        for (rotulo, _, _, m0, q0), (_, _, _, m1, q1) in zip(antes, depois):
            linhas.append(f"{rotulo}: {quando(m0, q0)} → *{quando(m1, q1)}*")
            if m0 is not None and m1 is not None and m0 != m1:
                d = m0 - m1
                n = f"{abs(d)} {'mês' if abs(d) == 1 else 'meses'}"
                linhas.append(f"   {n} {'mais cedo' if d > 0 else 'mais tarde'}")
        linhas += ["", "Para valer de verdade, mude os valores em `[apartamento]` no `config.toml`, abra o instalar.bat e escolha Colocar no ar."]
        return "\n".join(linhas)

    def texto_ape(self, hoje: date, args: list[str] | None = None) -> str:
        """/ape: quanto já há para a entrada e quando chega, no ritmo da hipótese.
        Com argumentos (ver `_simular_ape`), compara um cenário sem salvar nada."""
        m = self.ex.apartamento
        if m is None:
            return "🏠 Sem meta de apartamento no config.toml."
        fgts, _, fgts_data = self._fgts(hoje)
        reserva_livre = max(0.0, self._reserva() - m.reserva_minima)
        cofre = self.historico(hoje).cofre
        guardado = self.total_guardado()
        disponivel = fgts + reserva_livre + cofre + guardado
        if args:
            return self._simular_ape(m, disponivel, args, hoje)
        linhas = [f"🏠 *Apartamento* · parcela até {e.brl(m.parcela_max)}" + (f" · {m.local}" if m.local else ""), "",
                  f"FGTS (estimado):       {e.brl(fgts)} (conferido em {fgts_data.strftime('%d/%m/%Y')})",
                  (f"Reserva acima do piso: {e.brl(reserva_livre)} (piso de {e.brl(m.reserva_minima)} fica intocado)"
                   if m.reserva_minima > 0 else f"Reserva (conta no bolo): {e.brl(reserva_livre)}"),
                  f"Cofre:                 {e.brl(cofre)}",
                  f"Extras guardados:      {e.brl(guardado)} (/guardar lista)",
                  f"= *Disponível:         {e.brl(disponivel)}*", "",
                  f"Ritmo: {e.brl(ap.ritmo_mensal(m))}/mês = Cofre {e.brl(m.poupanca_mensal)} (hipótese) + "
                  f"FGTS {e.brl(0.08 * m.salario_bruto)} + extras {e.brl(m.extras_anuais * m.extras_pct_ape / 12)} "
                  f"({m.extras_pct_ape:.0%} dos extras)", ""]
        for rotulo, alvo, falta, meses, quando in ap.projetar(m, disponivel, hoje):
            if meses is None:
                linhas.append(f"{rotulo}: precisa de {e.brl(alvo)} (sem ritmo para chegar)")
            elif meses == 0:
                linhas.append(f"{rotulo}: {e.brl(alvo)} ✅ já dá")
            else:
                idade = ap.idade_em(m.nascimento, quando)
                linhas.append(f"{rotulo}: {e.brl(alvo)} → faltam {e.brl(falta)}, "
                              f"~{meses} meses ({quando.strftime('%m/%Y')}, aos {idade})")
        linhas += ["", f"{1 - m.extras_pct_ape:.0%} dos extras ficam para viver"
                       + (f"; {m.nota_extras}" if m.nota_extras else "") + "." + (" Veja /real para o gasto de verdade." if self.banco else "")]
        return "\n".join(linhas)

    def texto_entrada(self, hoje: date, args: list[str]) -> str:
        """/entrada [preço...]: entrada mínima e quando dá, no MCMV (faixa pela renda bruta) e no financiamento comum."""
        m = self.ex.apartamento
        if m is None:
            return "🏠 Sem meta de apartamento no config.toml."
        precos = []
        for a in args:
            t = a.lower().replace("mil", "k")
            v = e.parse_valor(t.removesuffix("k"))
            if v is None or v <= 0:
                return "Uso: `/entrada` ou `/entrada 270k` (aceita vários: `/entrada 230k 270k`)"
            precos.append(v * 1000 if t.endswith("k") or v < 5000 else v)
        precos = precos or sorted({m.preco_min, (m.preco_min + m.preco_max) / 2, m.preco_max})
        fgts = self._fgts(hoje)[0]
        disponivel = fgts + max(0.0, self._reserva() - m.reserva_minima) + self.historico(hoje).cofre + self.total_guardado()
        ritmo = ap.ritmo_mensal(m)
        faixa = fin.faixa_por_renda(m.salario_bruto)
        linhas = [f"🏠 *Simulador de entrada* · parcela até {e.brl(m.parcela_max)}", "",
                  f"Renda bruta {e.brl(m.salario_bruto)} → " + (
                      f"*{faixa.nome}* (imóvel até {e.brl(faixa.teto_imovel)}, juros ~{faixa.juros_aa:.2%} a.a., "
                      + ("com subsídio)" if faixa.subsidio else "sem subsídio)") if faixa else "fora do MCMV"),
                  f"Já tem {e.brl(disponivel)} (reserva + FGTS + guardado) · ritmo {e.brl(ritmo)}/mês", ""]
        for preco in precos:
            linhas.append(f"*Imóvel de {e.brl(preco)}*")
            for c in fin.cenarios(preco, m.salario_bruto, m.parcela_max, m.custos_pct):
                meses = fin.meses_para(c.juntar, disponivel, ritmo)
                if meses is None:
                    quando = "sem ritmo"
                elif meses == 0:
                    quando = "✅ já dá"
                else:
                    d = ap.somar_meses(hoje, meses)
                    quando = f"{d.strftime('%m/%Y')} (aos {ap.idade_em(m.nascimento, d)})"
                limite = "20% mínimo" if c.limite == "cota" else "pela parcela"
                linhas.append(f"• {c.rotulo} ({c.juros_aa:.2%}): entrada {e.brl(c.entrada)} ({limite}) + custos {e.brl(c.custos)} "
                              f"= *juntar {e.brl(c.juntar)}* → {quando}\n"
                              f"  financia {e.brl(c.financiado)} · parcela ~{e.brl(c.parcela)} (com seguro e tarifa)")
            linhas.append("")
        linhas.append("Premissas: Price, 35 anos, financia até 80%, custos 5% (ITBI+cartório). Faixa e taxa de referência "
                      "(regras da Caixa de 22/04/2026): confirme na Caixa. Para usar FGTS na compra, em regra precisa de 3 anos de FGTS.")
        return "\n".join(linhas)

    def texto_pista(self, hoje: date | None = None) -> str:
        seg = self.ex.seguranca
        if not seg:
            return "Configure [seguranca] no config.toml."
        if hoje:
            seg = replace(seg, fgts=self._fgts(hoje)[0])
        reserva = self._reserva()
        so, a_lo, a_hi = e.pista(seg, reserva)
        linhas = [
            "🛟 *Sua pista de segurança*",
            f"(custo de vida desempregado: {e.brl(seg.custo_mensal)}/mês)",
            "",
            f"Só com você ({e.brl(reserva)}): *{f'{so:.1f}'.replace('.', ',')} meses*",
            f"Demissão sem justa causa (+ FGTS, multa, seguro): *{a_lo:.0f} a {a_hi:.0f} meses*",
            "",
        ]
        for m in seg.metas_meses:
            alvo = m * seg.custo_mensal
            frac = min(reserva / alvo, 1.0)
            ok = " ✅" if reserva >= alvo else f" · faltam {e.brl(alvo - reserva)}"
            linhas.append(f"Meta {m} meses ({e.brl(alvo)}): {_barra(frac)} {frac:.0%}{ok}")
        return "\n".join(linhas)

    def texto_alerta_fds(self, hoje: date) -> str:
        """Sexta e sábado à noite: avisa se o fim de semana já gastou bem mais que o previsto até agora.
        Orçamento = cotas de sex–dom + a sobra que veio da semana. Devolve '' se está tudo certo."""
        if hoje.weekday() not in (4, 5):
            return ""
        p, s = self.situacao(hoje)
        sexta = hoje - timedelta(days=hoje.weekday() - 4)
        fds = [d for d in (sexta + timedelta(days=i) for i in range(3)) if d in p.dias()]
        if hoje not in fds:
            return ""
        gastos = self.db.gastos_por_dia(p.ciclo)
        sobra = 0.0
        if sexta in p.dias():
            s_sexta = e.situacao(self.cfg, p, gastos, sexta)
            sobra = max(s_sexta.acumulado_ontem, 0.0)
        orcamento = sobra + sum(e.cota(self.cfg, p, d) for d in fds)
        previsto = sobra + sum(e.cota(self.cfg, p, d) for d in fds if d <= hoje)
        gasto = sum(gastos.get(d, 0.0) for d in fds if d <= hoje)
        if orcamento <= 0 or gasto <= 0 or gasto / orcamento <= previsto / orcamento + self.ex.alerta_folga:
            return ""
        resta = orcamento - gasto
        linhas = [f"🎉 *Fim de semana pesado*: você já gastou {e.brl(gasto)} de {e.brl(orcamento)} "
                  f"({gasto / orcamento:.0%}); o plano previa {e.brl(previsto)} até hoje."]
        falta_dias = [d for d in fds if d > hoje]
        if resta > 0 and falta_dias:
            linhas.append(f"Ainda restam {e.brl(resta)} para {NOMES_DIA[falta_dias[0].weekday()]}"
                          + (f" e {NOMES_DIA[falta_dias[-1].weekday()]}" if len(falta_dias) > 1 else "") + ".")
        elif resta > 0:
            linhas.append(f"Restam {e.brl(resta)}.")
        else:
            linhas.append(f"Já passou {e.brl(-resta)} do fim de semana: isso sai dos dias da semana que vem.")
        return "\n".join(linhas)

    def texto_projecao(self, hoje: date) -> str:
        """Nos últimos dias do ciclo: se o ritmo atual fecha acima do livre, mostra quanto e o que ainda dá.
        Devolve '' se o fechamento projetado está dentro do livre (com 5% de folga)."""
        p, s = self.situacao(hoje)
        if not 2 <= s.dias_restantes <= 8 or p.livre <= 0:
            return ""
        _, previsto = e.progresso(self.cfg, p, s)
        if previsto <= 0:
            return ""
        proj = s.gasto_ciclo / previsto
        if proj <= p.livre * 1.05:
            return ""
        dias = s.dias_restantes - 1   # sem contar hoje, que já acabou
        linhas = [f"📉 *Projeção do fechamento*: nesse ritmo o ciclo fecha em {e.brl(proj)} "
                  f"({proj / p.livre:.0%} do livre), {e.brl(proj - p.livre)} acima."]
        if s.restante_ciclo > 0:
            linhas.append(f"Ainda dá para fechar no azul: restam {e.brl(s.restante_ciclo)} para {dias} "
                          f"dia(s), ~{e.brl(s.restante_ciclo / dias)}/dia.")
        else:
            n = self.ex.arrocho_ciclos
            linhas.append(f"O ciclo já passou {e.brl(-s.restante_ciclo)}. Não é o fim: no salário o excesso "
                          f"é devolvido em {n} partes nos próximos ciclos. Cada dia sem gastar reduz isso.")
        return "\n".join(linhas)

    def fechar_semanas(self, hoje: date) -> list[e.SemanaFechada]:
        """Guarda no banco as semanas já fechadas do ciclo de ontem (1ª versão vale) e devolve a lista."""
        ontem = hoje - timedelta(days=1)
        p = self.plano(ontem)
        gastos = {d: v for d, v in self.db.gastos_por_dia(p.ciclo).items() if d >= p.inicio}
        fechadas = e.semanas_fechadas(self.cfg, p, gastos, hoje)
        for w in fechadas:
            self.db.registrar_semana(p.ciclo.inicio, w, self.cfg.carrego)
        return fechadas

    def texto_semana(self, hoje: date) -> str:
        """Resumo da semana anterior (seg–dom), sem julgamento."""
        fim = hoje - timedelta(days=hoje.weekday() + 1)
        ini = fim - timedelta(days=6)
        p = self.plano(hoje)
        dias_plano = [d for d in p.dias() if ini <= d <= fim]
        cats = self.db.categorias_entre(ini, fim)
        total = sum(v for _, v in cats)
        primeira = self.db.primeira_data()
        if (not primeira or primeira > fim) and not self.fechar_semanas(hoje):
            return "📆 Você ainda não tem uma semana completa aqui. O primeiro resumo chega no domingo à noite."
        linhas = [f"📆 *Sua semana ({_d(ini)} a {_d(fim)})*", "", f"Gasto: {e.brl(total)}"]
        if dias_plano and len(dias_plano) == 7:
            previsto = sum(e.cota(self.cfg, p, d) for d in dias_plano)
            dif = previsto - total
            linhas.append(f"Previsto: {e.brl(previsto)} → "
                          + (f"sobrou {e.brl(dif)} 🙌" if dif >= 0 else f"passou {e.brl(-dif)}, sai dos próximos dias"))
        if fech := self.fechar_semanas(hoje):
            w = fech[-1]
            if w.inicio == ini:
                if w.saldo > 0:
                    linhas += ["", f"➡️ Sobra da semana: {e.brl(w.saldo)} · {e.brl(w.carrego)} segue para a próxima "
                                   f"({self.cfg.carrego:.0%}) · {e.brl(w.alocar)} vira sobra guardada, fora do valor do dia"]
                elif w.saldo < 0:
                    linhas += ["", f"➡️ A semana fechou {e.brl(-w.saldo)} acima; isso segue para a próxima"]
        if cats_vr := self.db.categorias_com_vr(ini, fim):
            linhas += ["", "*Por categoria* (com VR)"] + [self._linha_categoria(c, v, vr) for c, v, vr in cats_vr]
        if espelho := self._texto_espelho(ini, fim):
            linhas += ["", espelho]
        if self.ex.seguranca:
            so, _, a_hi = e.pista(self.ex.seguranca, self._reserva())
            linhas += ["", f"🛟 Pista: {so:.1f} meses só com você · até {a_hi:.0f} com FGTS"]
        return "\n".join(linhas)

    def texto_domingo(self, hoje: date) -> str:
        """Domingo à noite: fecha a semana (sobra ou estouro), propõe o destino da sobra e mostra a próxima.
        Só sugere: quem libera a sobra é o /liberar."""
        seg = hoje + timedelta(days=1)
        p = self.plano(hoje)
        gastos = {d: v for d, v in self.db.gastos_por_dia(p.ciclo).items() if d >= p.inicio}
        fechadas = e.semanas_fechadas(self.cfg, p, gastos, seg)
        ini = hoje - timedelta(days=6)
        w = next((x for x in fechadas if x.inicio == ini), None)
        linhas = [f"🌙 *Fechando a semana ({_d(ini)} a {_d(hoje)})*"]
        if w:
            dif = w.orcamento - w.gasto
            linhas.append(f"Gasto {e.brl(w.gasto)} de {e.brl(w.orcamento)} previstos → "
                          + (f"sobrou {e.brl(dif)} 🙌" if dif >= 0 else f"passou {e.brl(-dif)}"))
            if w.saldo > 0:
                linhas.append(f"➡️ Com o que veio das semanas anteriores, a sobra é {e.brl(w.saldo)}: "
                              f"{e.brl(w.carrego)} segue para a semana ({self.cfg.carrego:.0%}) e "
                              f"{e.brl(w.alocar)} vira sobra guardada, fora do valor do dia.")
            elif w.saldo < 0:
                linhas.append(f"➡️ O estouro de {e.brl(-w.saldo)} segue inteiro para a semana que vem "
                              f"(~{e.brl(-w.saldo / 7)} a menos por dia).")
        ps, ss = self.situacao(seg)
        if ps.ciclo != p.ciclo:
            linhas += ["", f"🎉 O ciclo fecha em {_d(p.ciclo.fim)} e o salário entra dia {_d(ps.ciclo.inicio)}. "
                           "Amanhã começa o ciclo novo."]
            return "\n".join(linhas)
        dias = [d for d in ps.dias() if seg <= d <= seg + timedelta(days=6)]
        linhas += ["", f"👀 *Semana que vem ({_d(dias[0])} a {_d(dias[-1])})*"]
        orc = sum(e.cota(self.cfg, ps, d) for d in dias)
        linhas.append(f"Para gastar: {e.brl(orc + ss.acumulado_ontem)} "
                      f"(cota {e.brl(orc)} {'+' if ss.acumulado_ontem >= 0 else '−'} {e.brl(abs(ss.acumulado_ontem))} que vem de antes)")
        linhas.append(f"Segunda: {e.brl(ss.disponivel)}")
        fds = [d for d in dias if d.weekday() >= 4]
        if fds:
            linhas.append(f"Fim de semana ({NOMES_DIA[fds[0].weekday()]} a {NOMES_DIA[fds[-1].weekday()]}): "
                          f"{e.brl(sum(e.cota(self.cfg, ps, d) for d in fds))} de cota")
        if carteiras := self._linha_carteiras(seg, ps.ciclo):
            linhas.append(carteiras)
        if (pend := self._a_alocar(ps, ss)) >= 1:
            linhas += ["", f"💼 Sobra guardada: {e.brl(pend)}. Ainda não está no valor do dia.",
                       f"Para usar: `/liberar` põe +{e.brl(pend / len([d for d in ps.dias() if d >= seg]))} por dia até "
                       f"{_d(ps.ciclo.fim)}; `/liberar semana` usa tudo até {_d(dias[-1])}."]
        return "\n".join(linhas)

    def registrar_semana_silencioso(self, hoje: date) -> str:
        """Segunda cedo: grava no banco a semana fechada (base do aprendizado) sem mandar mensagem."""
        self.fechar_semanas(hoje)
        return ""

    def texto_plr(self, hoje: date) -> str | None:
        """Lembrete 2 meses antes de cada PLR, com a divisão da fase atual."""
        alvo = [m for m in self.ex.plr_meses if (m - 2 - 1) % 12 + 1 == hoje.month]
        if not alvo or hoje.day != 1 or not self.ex.seguranca:
            return None
        v = self.ex.plr_valor
        meta9 = self.ex.seguranca.metas_meses[0] * self.ex.seguranca.custo_mensal
        mes = ["", "jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"][alvo[0]]
        if self._reserva() < meta9:
            regra = self.ex.plr_divisao_seguranca
            fase = "Fase Segurança"
        else:
            regra = self.ex.plr_divisao_construcao
            fase = "Fase Construção"
        linhas = [f"💼 *PLR em {mes}: faltam ~2 meses*", f"{fase} · estimativa {e.brl(v)}", ""]
        linhas += [f"  {n}: {pct:.0%} → {e.brl(v * pct)}" for n, pct in regra]
        linhas += ["", "Quer mudar algo na divisão? Agora é a hora de decidir, antes do dinheiro cair."]
        return "\n".join(linhas)

    # ---------------------------------------------------------- ações
    def registrar(self, texto: str, hoje: date, frase: bool = True) -> str | None:
        l = e.parse_lancamento(texto, hoje, frase)
        if l is None:
            return None
        resp = self._registrar(l, hoje)
        if l.outro_valor and resp.startswith(("✅", "🍽", "🛒")):
            resp += (f"\n\n🔎 Vi dois números e anotei {e.brl(l.valor + l.receber_valor)}. "
                     "Se não era esse, mande /desfazer e escreva só o valor certo.")
        return resp

    def _registrar(self, l: e.Lancamento, hoje: date) -> str:
        if e.categorizar(l.descricao) == "Outros" and (aprendida := self.db.categoria_aprendida(l.descricao)):
            l = replace(l, categoria=aprendida)  # loja que você já ensinou com /corrigir
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        if not (c.inicio <= l.data <= c.fim):
            return (f"📅 {_d(l.data)} é de antes do último salário ({_d(c.inicio)}): não anotei nada. "
                    "Só registro gastos do mês atual, de um salário ao outro.")
        dup = self._duplica_do_banco(l)
        p_antes, s_antes = self.situacao(hoje)
        alerta_antes = e.alerta_precoce(self.cfg, p_antes, s_antes, self.ex.alerta_folga)

        if l.carteira:
            self.db.add_gasto(l)
            nome, emoji = self.CARTEIRAS[l.carteira]
            resp = f"{emoji} {nome}: {e.brl(l.valor)} · {l.descricao}\nSaldo {self._texto_saldo(l.carteira, hoje)[2:]}"
            if self._saldo_carteira(l.carteira, hoje) < 0:
                resp += (f"\n⚠️ O saldo do {nome} ficou negativo. O saldo do app pode estar diferente, "
                         "ou o lançamento foi engano.")
            return resp

        nota_fundo = ""
        if l.categoria == "Imprevisto" and self.ex.imprevisto_meta:
            h = self.historico(hoje)
            saldo = h.fundo
            # Pode adiantar o depósito do próximo ciclo: o fundo fica negativo e o
            # depósito do ciclo seguinte só o zera. Nunca mais de um depósito adiantado.
            do_fundo = round(min(l.valor, max(0.0, saldo + self.ex.imprevisto_por_ciclo)), 2)
            adiantado = round(max(0.0, do_fundo - max(0.0, saldo)), 2)
            do_dia = round(l.valor - do_fundo, 2)
            if do_fundo:
                self.db.add_gasto(replace(l, valor=do_fundo, fundo=True,
                                          receber_valor=0 if do_dia else l.receber_valor))
            if do_dia:
                self.db.add_gasto(replace(l, valor=do_dia))
            nota_fundo = f"\n🧯 {e.brl(do_fundo)} saiu do Fundo de Imprevistos (restam {e.brl(saldo - do_fundo)})"
            if adiantado:
                prox = _d(h.plano.ciclo.fim + timedelta(days=1))
                nota_fundo += (f"\n{e.brl(adiantado)} foram adiantados do depósito de {prox}: "
                               f"o fundo fica negativo e esse depósito o repõe.")
            if do_dia:
                nota_fundo += f"\nO fundo não cobriu tudo: {e.brl(do_dia)} saiu do valor do dia."
        else:
            self.db.add_gasto(l)

        p, s = self.situacao(hoje)
        quando = {0: "", 1: " (ontem)"}.get((hoje - l.data).days, f" ({_d(l.data)})")
        resp = f"✅ {e.brl(l.valor)} · {l.categoria} · {l.descricao}{quando}{nota_fundo}"
        if l.receber_valor:
            resp += f"\n🤝 A receber de {l.receber_de or 'alguém'}: {e.brl(l.receber_valor)}"
        if s.disponivel >= 0:
            resp += f"\nHoje restam {e.brl(s.disponivel)}"
        else:
            resp += f"\nHoje: {e.brl(s.disponivel)}. Isso sai dos próximos dias."
        if dup:
            resp += (f"\n\n⚠️ Parece repetir o que a conciliação já lançou do banco: "
                     f"{dup[1][8:]}/{dup[1][5:7]} · {e.brl(dup[2])} · {dup[3][:28]}. "
                     "Se for o mesmo gasto, ele está contado duas vezes; se foi outra compra, é só ignorar o aviso.")
        if not alerta_antes and e.alerta_precoce(self.cfg, p, s, self.ex.alerta_folga):
            resp += "\n\n" + self._texto_alerta(p, s)
        return resp

    def _duplica_do_banco(self, l: e.Lancamento):
        """Gasto vindo do banco, até 3 dias de distância e valor parecido, ou None."""
        if l.carteira:
            return None
        ini, fim = l.data - timedelta(days=3), l.data + timedelta(days=3)
        for g in self.db.gastos_do_banco(ini, fim):
            if mesmo_valor(g[2], l.valor + l.receber_valor) or mesmo_valor(g[2], l.valor):
                return g
        return None

    def parcela_nova(self, args: list[str], hoje: date) -> str:
        """/parcela 1500 10 celular [itau]: compra nova; 1ª parcela conta hoje."""
        try:
            total = e.parse_valor(args[0])
            n = int(args[1].lower().rstrip("x"))
            desc_toks = args[2:]
        except (IndexError, ValueError, TypeError):
            return "Uso: /parcela VALOR_TOTAL PARCELAS descrição\nEx.: /parcela 1500 10 celular"
        if not total or n < 1:
            return "Uso: /parcela VALOR_TOTAL PARCELAS descrição"
        cartao = next((e.CARTOES[t.lower()] for t in desc_toks if t.lower() in e.CARTOES), "")
        desc = " ".join(t for t in desc_toks if t.lower() not in e.CARTOES) or "parcelado"
        valor = round(total / n, 2)
        self.db.add_gasto(e.Lancamento(valor, f"{desc} (1/{n})", "Parcela", cartao, hoje))
        if n > 1:
            prox = e.ciclo_seguinte(e.ciclo_de(hoje, self.cfg.dia_pagamento), self.cfg.dia_pagamento)
            self.db.add_parcela(e.Parcela(desc, valor, n - 1, prox.inicio, cartao))
        por_dia = valor / 30
        resp = [f"✅ {desc}: {n}x de {e.brl(valor)}",
                f"A 1ª parcela ({e.brl(valor)}) já saiu de hoje."]
        if n > 1:
            resp.append(f"⚠️ Isso reduz seu valor diário em ~{e.brl(por_dia)}/dia "
                        f"pelos próximos {n - 1} ciclos.")
        return "\n".join(resp)

    def parcela_existente(self, args: list[str], hoje: date) -> str:
        """/japarcelado 150 8 celular: parcela já existente; conta a partir deste ciclo."""
        try:
            valor = e.parse_valor(args[0])
            n = int(args[1].lower().rstrip("x"))
        except (IndexError, ValueError, TypeError):
            return ("Uso: /japarcelado VALOR_DA_PARCELA QUANTAS_FALTAM descrição\n"
                    "Ex.: /japarcelado 150 8 celular  (8 contando a deste ciclo)")
        if not valor or n < 1:
            return "Uso: /japarcelado VALOR_DA_PARCELA QUANTAS_FALTAM descrição"
        toks = args[2:]
        cartao = next((e.CARTOES[t.lower()] for t in toks if t.lower() in e.CARTOES), "")
        desc = " ".join(t for t in toks if t.lower() not in e.CARTOES) or "parcela"
        self.db.add_parcela(e.Parcela(desc, valor, n, hoje, cartao))
        return (f"✅ {desc}: {e.brl(valor)} × {n} ciclos (a partir deste)\n"
                f"Descontado do seu livre. Veja com /ciclo.")

    def texto_parcelas(self, hoje: date) -> str:
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        ativas = [p for p in self.cfg.parcelas
                  if p.ativa_em(c, self.cfg.dia_pagamento)
                  or e.ciclo_de(p.desde, self.cfg.dia_pagamento).indice > c.indice]
        if not ativas:
            return "Nenhuma parcela cadastrada. 🙌"
        linhas = ["💳 *Parcelas*"]
        for p in ativas:
            faltam = p.restantes - (c.indice - e.ciclo_de(p.desde, self.cfg.dia_pagamento).indice)
            faltam = min(faltam, p.restantes)
            linhas.append(f"  {p.descricao}: {e.brl(p.valor)} · faltam {faltam}")
        prox = e.ciclo_seguinte(c, self.cfg.dia_pagamento)
        comp = sum(p.valor for p in self.cfg.parcelas if p.ativa_em(prox, self.cfg.dia_pagamento))
        linhas += ["", f"Próximo ciclo já comprometido: {e.brl(comp)}"]
        return "\n".join(linhas)

    def boas_vindas(self, hoje: date) -> str:
        """/start: curto. Quem ainda não usou recebe o valor de hoje e como ajustar o ponto de partida."""
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        if self.db.primeira_data() or hoje == c.inicio:
            return BOAS_VINDAS
        return BOAS_VINDAS + "\n\n" + COMECAR

    def inicio(self, args: list[str], hoje: date) -> str:
        """/inicio restante 1200  |  /inicio gastei 2100"""
        uso = ("Para começar no meio do ciclo, use uma das opções:\n\n"
               "*/inicio restante 1200*\n"
               "→ \"Tenho R$ 1.200 livres até o fim do ciclo, já separando o que falta pagar de fixos e parcelas.\"\n\n"
               "*/inicio gastei 2100*\n"
               "→ \"Já gastei R$ 2.100 de variável desde o último salário.\"")
        args = [a for a in args if a.lower() != "r$"]
        if len(args) == 1 and e.parse_valor(args[0]) is not None:
            args = ["restante", args[0]]   # "/inicio 1200": o caso comum é "tenho isso até o salário"
        if len(args) < 2:
            return uso
        modo, valor = args[0].lower(), e.parse_valor(args[1])
        if valor is None or modo not in ("restante", "gastei"):
            return uso
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        if modo == "restante":
            self.db.set_ajuste(c, hoje, valor)   # começa do zero: o que foi liberado ou somado antes já está no valor
            self.db.set_opcao(f"alocado:{c.inicio.isoformat()}", "[]")
            self.db.set_opcao(f"bonus_no_inicio:{c.inicio.isoformat()}", str(self.db.bonus(c)))
        else:
            d = max(c.inicio, hoje - timedelta(days=1))
            if d == hoje:
                return "Hoje é o primeiro dia do ciclo, não há gasto anterior a registrar. 🙂"
            self.db.add_gasto(e.Lancamento(valor, "gastos antes do bot", "Outros", "", d))
        guarda = self.historico(hoje).plano.imprevisto
        nota = (f"\nDesse dinheiro, {e.brl(guarda)} ficam no fundo de imprevistos (multa, conserto…)."
                if modo == "restante" and guarda else "")
        gasto_hoje = self.situacao(hoje)[1].gasto_hoje
        if modo == "restante" and gasto_hoje > 0:
            nota += (f"\nO valor conta desde o começo do dia, então já descontei {e.brl(gasto_hoje)} lançados hoje. "
                     f"Se você já tinha tirado esses gastos da conta, mande `/inicio {e.brl(valor + gasto_hoje)[3:]}`.")
        return f"Pronto! Seu ponto de partida está ajustado.{nota}\n\n" + self.texto_hoje(hoje)

    def renda(self, args: list[str], hoje: date) -> str:
        """/renda 800 freela [bonus] [anterior] · /renda desfazer (apaga a última renda lançada).
        `anterior`: a renda vale para o ciclo que já fechou (cobre o estouro dele, sem arrocho)."""
        if args and args[0].lower() == "desfazer":
            r = self.db.apagar_ultima_renda()
            return (f"↩️ Renda apagada: {e.brl(r[1])} ({r[2]}).\n\n" + self.texto_hoje(hoje)) if r else "Nenhuma renda para apagar."
        anterior = any(a.lower() in ("anterior", "passado") for a in args[1:])
        args = [a for a in args if a.lower() not in ("anterior", "passado")]
        quando = e.ciclo_de(hoje, self.cfg_base.dia_pagamento).inicio - timedelta(days=1) if anterior else hoje
        valor = e.parse_valor(args[0]) if args else None
        if not valor:
            return ("Uso: /renda VALOR descrição\n"
                    "Ex.: /renda 800 gig  → fica fora do orçamento\n"
                    "     /renda 300 freela bonus  → soma ao seu livre deste ciclo")
        bonus = any(a.lower() in ("bonus", "bônus") for a in args[1:])
        desc = " ".join(a for a in args[1:] if a.lower() not in ("bonus", "bônus")) or "extra"
        self.db.add_renda(quando, valor, desc, bonus)
        if bonus and anterior:
            return (f"💸 {e.brl(valor)} ({desc}) somados ao ciclo que fechou em {_d(quando)}.\n\n"
                    + self.texto_hoje(hoje))
        if bonus:
            return f"💸 {e.brl(valor)} ({desc}) somados ao seu livre deste ciclo.\n\n" + self.texto_hoje(hoje)
        return (f"💼 {e.brl(valor)} ({desc}) registrados *fora* do orçamento diário.\n"
                "Esse dinheiro fica como reserva. Se quiser usar parte dele no dia a dia, "
                f"registre com /renda {args[0]} {desc} bonus"
                + ("\n\n💡 Vai guardar uma parte para a sua meta? Mande `/guardar VALOR descrição`."
                   if valor >= self.DINHEIRO_NOVO_MIN else ""))

    def categoria_de(self, descricao: str, do_banco: str | None = None) -> str:
        """Palavras-chave primeiro; sem elas, a categoria que essa loja recebeu da última vez; por último,
        a categoria que o banco (Pluggy) mandou, traduzida."""
        cat = e.categorizar(descricao)
        if cat != "Outros":
            return cat
        do_banco = do_banco or self.db.categoria_banco_por_nome(descricao)
        return self.db.categoria_aprendida(descricao) or e.PLUGGY_PARA_NOSSA.get(do_banco or "", "Outros")

    def apagar(self, args: list[str]) -> str:
        """/apagar 151 152: apaga gastos pelo número que aparece no /gastos."""
        if not args or not all(a.isdigit() for a in args):
            ultimo = self.db.ultimo_gasto()
            return (f"Diga quais: `/apagar {ultimo}` apaga o último. O número de cada um aparece no /gastos." if ultimo
                    else "Nenhum gasto para apagar.")
        return "\n".join(self.desfazer(int(a)) for a in args)

    def corrigir(self, args: list[str], hoje: date) -> str:
        """/corrigir 147 148 va · /corrigir 149 rolê: muda a carteira (va, vr, dia) ou a categoria de gastos
        já lançados. A categoria fica aprendida: a mesma loja já entra certa da próxima vez."""
        ids = [int(a) for a in args[:-1] if a.isdigit()]
        if len(args) < 2 or len(ids) != len(args) - 1:
            n = self.db.ultimo_gasto()
            if not n:
                return "Nenhum gasto para corrigir."
            return (f"Use `/corrigir {n} va` (ou `vr`, `dia`) para mudar de onde saiu, ou `/corrigir {n} rolê` "
                    "para mudar a categoria. O número de cada gasto aparece no /gastos.")
        alvo = _sem_acento(args[-1])
        carteira = {"dia": 0, "vr": 1, "va": 2}.get(alvo)
        categoria = next((c for c in [*e.CATEGORIAS, "Outros"] if _sem_acento(c) == alvo), None)
        if carteira is None and categoria is None:
            return f"Não conheço `{args[-1]}`. Categorias: {', '.join(e.CATEGORIAS)}; ou `va`, `vr`, `dia`."
        linhas = []
        for gid in ids:
            g = self.db.gasto(gid)
            if not g or g[5] == 3 or g[6]:
                linhas.append(f"#{gid}: não achei (ou é do fundo / pra viver).")
                continue
            _, _, valor, desc, cat, _, _ = g
            if carteira is not None:
                nova = cat
                if carteira and cat == "Outros":
                    nova = "Mercado" if carteira == 2 else "Restaurante"
                self.db.corrigir_gasto(gid, categoria=nova, carteira=carteira)
                onde = {0: "valor do dia", 1: "VR", 2: "VA"}[carteira]
                linhas.append(f"🔁 #{gid} {e.brl(valor)} · {desc[:28]} → {onde}")
            else:
                self.db.corrigir_gasto(gid, categoria=categoria)
                mais = self.db.espalhar_categoria(desc, categoria) if categoria != "Outros" else 0
                linhas.append(f"🏷 #{gid} {e.brl(valor)} · {desc[:28]} → {categoria}"
                              + (f" (+{mais} com o mesmo nome)" if mais else ""))
        if carteira is not None:
            _, s = self.situacao(hoje)
            linhas += ["", f"Hoje: {e.brl(s.disponivel)}", self._texto_saldo(1, hoje), self._texto_saldo(2, hoje)]
        return "\n".join(linhas)

    def devolvido(self, args: list[str], hoje: date) -> str:
        """/devolvido 65 [#353] [rolê] [ontem | dd/mm] [descrição]: restituição de uma despesa do dia (o amigo
        mandou Pix da parte dele). Regra: volta inteira ao valor do DIA da despesa.
        Grava um gasto negativo nesse dia (vr=0, fora do fundo), com a categoria informada, a da despesa (#N)
        ou a das palavras da descrição, para compensá-la. Gasto negativo não casa com nada no /conciliar nem
        nos estornos (só valores > 0), então as cobranças reais seguem casando com a despesa.
        Venda de VR/VA a amigo NÃO usa isto: é /renda ... bonus, espalhada no ciclo."""
        uso = ("Uso: `/devolvido 65` e, opcional: `#353` (a despesa), a categoria (`rolê`), `ontem` ou `dd/mm`, "
               "e uma descrição. Venda de VR/VA não entra aqui: é `/renda VALOR venda de vr bonus`.")
        if not args or (v := e.parse_valor(args[0])) is None or v <= 0:
            return uso
        data, categoria, ligado, resto = hoje, None, "", []
        for a in args[1:]:
            al = _sem_acento(a)
            if al.startswith("#") and al[1:].isdigit():
                g = self.db.gasto(int(al[1:]))
                if g is None:
                    return f"#{al[1:]}: não achei esse gasto."
                if g[5] or g[6]:
                    return (f"#{g[0]} saiu do VR/VA, do fundo ou do pra viver, não do valor do dia. "
                            "Venda de VR/VA é `/renda VALOR venda de vr bonus`.")
                data, ligado = date.fromisoformat(g[1]), f" (#{g[0]} {g[3][:28]})"
                categoria = categoria or g[4]
            elif al == "ontem":
                data = hoje - timedelta(days=1)
            elif len(p := al.split("/")) == 2 and all(x.isdigit() and 1 <= len(x) <= 2 for x in p):
                try:
                    data = date(hoje.year, int(p[1]), int(p[0]))
                except ValueError:
                    return uso
                if data > hoje:
                    data = data.replace(year=hoje.year - 1)
            elif cat := next((c for c in e.CATEGORIAS if _sem_acento(c) == al), None):
                categoria = cat
            else:
                resto.append(a)
        c = e.ciclo_de(hoje, self.cfg.dia_pagamento)
        if not (c.inicio <= data <= hoje):
            return "Essa data é de outro ciclo (ou do futuro). Por enquanto só registro devoluções do ciclo atual."
        texto = " ".join(resto)
        categoria = categoria or (cat if (cat := e.categorizar(texto)) != "Outros" else
                                  self.db.categoria_aprendida(texto) or "Outros")
        desc = "devolvido" + ligado + (f" · {texto}" if texto else "")
        gid = self.db.add_gasto(e.Lancamento(-v, desc, categoria, "", data))
        _, s = self.situacao(hoje)
        quando = "hoje" if data == hoje else _d(data)
        return (f"↩️ Devolvido: +{e.brl(v)} no valor do dia de {quando} · {categoria} (#{gid})\n"
                f"Hoje restam {e.brl(s.disponivel)}")

    def desfazer(self, gid: int | None = None) -> str:
        row = self.db.desfazer(gid)
        if not row:
            return "Nada para desfazer." if gid is None else f"#{gid}: não achei esse gasto."
        # o id do gasto apagado é reaproveitado pelo próximo (sqlite sem AUTOINCREMENT): se ele era a
        # marca de um acerto /vr ou /va, recua a marca, senão o próximo gasto da carteira não entraria na conta
        era_o_ultimo = row[0] > (self.db.ultimo_gasto() or 0)  # id do meio não é reaproveitado
        for cod in self.CARTEIRAS if era_o_ultimo else ():
            if ref := self.db.opcao(f"carteira{cod}"):
                saldo, id_ref, *resto = ref.split("|")  # resto: início do ciclo e, desde 16/12/2026, dia do acerto
                if int(id_ref) >= row[0]:
                    self.db.set_opcao(f"carteira{cod}", "|".join([saldo, str(row[0] - 1), *resto]))
        return f"↩️ Apagado: {e.brl(row[1])} · {row[2]}"

    def texto_fixos(self) -> str:
        linhas = ["🏠 *Gastos fixos*"] + [f"  {k.replace('_', ' ')}: {e.brl(v)}" for k, v in self.cfg.fixos.items()]
        linhas += [f"  *Total: {e.brl(self.cfg.total_fixos)}*", "", "Para mudar, abra o instalar.bat no computador e escolha Mudar salário, contas ou quanto guardar."]
        return "\n".join(linhas)


BOAS_VINDAS = """👋 *Oi! Eu te digo quanto dá para gastar hoje.*

Gastou? Me mande o valor e o quê:
  `35 bar` · `uber 22,50` · `ontem 80 mercado`

Quer saber quanto tem? Mande `hoje`.
Errou? Mande `desfazer`.

São só essas três coisas no dia a dia. O resto está em /ajuda."""

COMECAR = """*Antes de começar:* quanto você tem livre até o próximo salário, já separando as contas que faltam pagar?
Conte como se hoje você ainda não tivesse gastado nada: os gastos de hoje entram depois.
Se for R$ 1.200, mande `/inicio 1200`.
(Se o salário acabou de cair, não precisa.)"""

AJUDA = """📖 *Tudo o que eu faço*

*Registrar gasto*: só mandar uma mensagem:
  `35 bar` · `uber 22,50` · `ontem 80 rolê` · `12/01 30 farmácia`
  `150 bar -50 ana`  (você pagou 150, a Ana te deve 50)
  `vr 45 almoço` · `va 80 mercado`  (saem do VR / VA, não do valor do dia)
  `multa 130`  (Imprevisto: sai do fundo de imprevistos)

*Dia a dia*
/hoje: quanto posso gastar hoje
/gastos: o que foi lançado hoje (`/gastos ontem`)
/desfazer: apaga o último gasto
/fds: quanto sobra para o fim de semana
/semana · /ciclo: resumo da semana e do mês
/stress: até onde dá para gastar sem apertar

*Ajustes*
/inicio 1200: começar no meio do mês (o que resta até o salário)
/vr 300 · /va 250: acertar o saldo com o app do cartão
/renda 800 freela: dinheiro extra (`bonus` no fim soma ao mês)
/liberar: usa a sobra guardada até o salário (`/liberar semana`: até domingo)
/folga 140: dinheiro para viver fora do valor do dia
/corrigir · /apagar: consertar um gasto
/receber · /quitar: quem te deve
/fixos · /parcelas: o que já está comprometido

*Metas*
/pista: quantos meses você aguenta sem salário
/reserva 5000: atualiza a reserva
/guardar 400 presente: dinheiro guardado para a meta
/ape · /entrada: meta do imóvel (se configurada)

*Banco (se a Pluggy estiver ligada)*
/conciliar: o que o banco trouxe e falta lançar
/lancar N · /ignorar N · /real · /milhas
"""
