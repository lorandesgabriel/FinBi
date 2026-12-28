"""Conciliação com o banco (Pluggy): compara o que o banco registrou com o que você lançou.

Só lê o banco; nada é lançado sem você pedir (/lancar). Misturado em `Financas` (ver app.py).
"""
from __future__ import annotations

import json
import re
import statistics
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import engine as e
from .pluggy import PluggyErro, Transacao, casar

SEM_BANCO = "🏦 Isto precisa da leitura do banco, que é opcional e não está ligada aqui. Para ligar, abra o instalar.bat no computador e escolha Ligar o banco."
ROTULO = {"itau": "itaú", "nubank": "nubank"}
PARCELADO = re.compile(r"(?<!\d)\d{1,2}\s*/\s*\d{1,2}(?!\d)|parcela", re.I)  # "LOJA 03/10": já está em [[parcelas]]
_PARCELA_N = re.compile(r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)")


def parcela_em_andamento(descricao: str) -> bool:
    """"LOJA04/04", "OUTLET 03/10": parcela 2 em diante de uma compra antiga, que já está no plano.
    A 1ª parcela (01/12) é compra nova e continua para decisão. Datas ("22/10") não contam (n > total)."""
    return any(2 <= int(n) <= int(m) <= 48 for n, m in _PARCELA_N.findall(descricao))


def _d(d: date) -> str:
    return d.strftime("%d/%m")


PARADO = timedelta(hours=30)
VIRADA_DIAS = 5    # gasto do fim do ciclo passado que o banco só trouxe depois da virada
MARGEM_DIAS = 3    # tolerância de data do casar()
FALHAS_AVISAR = 2  # dias seguidos sem conseguir ler o banco até avisar


def _lido_ate(banco) -> datetime | None:
    try:
        return banco.atualizado_ate()
    except Exception:  # sem rede/sem método: o selo é só um extra, nunca derruba o /conciliar
        return None


def _parado(quando: datetime) -> bool:
    # o servidor roda em UTC e atualizado_ate() vem em horário de Brasília, sem fuso
    return datetime.now(ZoneInfo("America/Sao_Paulo")).replace(tzinfo=None) - quando > PARADO


def _selo_banco(banco) -> str:
    """Linha 'Banco lido até dd/mm hh:mm'; avisa quando está velho. '' se não der para saber."""
    quando = _lido_ate(banco)
    if quando is None:
        return ""
    aviso = " ⚠️ parado há mais de um dia: gastos recentes podem não ter chegado" if _parado(quando) else ""
    return f"🕒 Banco lido até {quando.strftime('%d/%m %H:%M')}{aviso}"


def _linha(n: int, t: Transacao) -> str:
    onde = f"cartão {ROTULO.get(t.cartao, '')}".strip() if t.origem == "cartao" else "conta"
    return f"{n}) {_d(t.data)} · {e.brl(t.valor)} · {onde} · {t.descricao[:32]}"


def _faixa_previsto(v: float) -> tuple[float, float]:
    """Faixa aceita para a compra avisada (`/ignorar previsto`): ±25% (a compra grande varia: frete, IOF),
    mas abaixo de R$ 100 só ±R$ 1 (25% de R$ 26 pegava qualquer delivery)."""
    return (v - 1, v + 1) if v < 100 else (0.75 * v, 1.25 * v)


def _perto_do_previsto(valor: float, v: float) -> bool:
    lo, hi = _faixa_previsto(v)
    return lo <= valor <= hi


class Conciliacao:
    banco = None  # Pluggy | None, definido em Financas.__init__

    # ------------------------------------------------------------ núcleo
    def _sincronizar(self, hoje: date, desde: date | None = None):
        """Busca no banco desde o início do ciclo e separa: pendentes, boletos e já casados.
        Devolve (plano, pendentes [(n, Transacao, avisado)], boletos, todas).
        Lê também os dias antes do início: o banco pode datar no 1º dia uma compra da véspera que você já
        lançou, e pode trazer depois da virada uma compra do fim do ciclo passado."""
        p = self.plano(hoje)
        ini = p.inicio - timedelta(days=VIRADA_DIAS + MARGEM_DIAS)
        trs = [t for t in self.banco.transacoes(desde or ini) if t.data <= hoje]
        piso = self._aceita_desde(p, hoje)
        for t in trs:
            self.db.bancario_novo(t)
        estados = self.db.bancarios_estado([t.pid for t in trs])
        for t in trs:  # fixos conhecidos (config [conciliacao].ignorar) já nascem ignorados
            n, estado, _ = estados[t.pid]
            pausado = not t.boleto and any(a <= t.data <= b for a, b in self.ex.banco_pausa)
            if estado == "pendente" and (pausado or any(k in t.descricao.lower()
                                                        for k in self.ex.banco_ignorar + self.ex.banco_assinaturas)):
                self.db.set_bancario(n, "ignorado")
                estados[t.pid] = (n, "ignorado", 0)
        self._usar_previstos(trs, estados)
        ativas = [t for t in trs if estados[t.pid][1] != "ignorado"]
        # o que o próprio banco gerou já tem par certo: não disputa os outros gastos
        ligados = self.db.ligados()
        usados = set(ligados.values())
        pares, _ = casar([t for t in ativas if t.pid not in ligados],
                         [g for g in self.db.gastos_para_casar(ini, p.ciclo.fim) if g[0] not in usados])
        pend, boletos = [], []
        for t in ativas:
            n, estado, avisado = estados[t.pid]
            if estado != "pendente" or t.pid in pares:
                continue
            if t.data < piso or (t.data < p.inicio and (t.boleto or parcela_em_andamento(t.descricao))):
                continue  # do ciclo passado só interessa a compra que chegou atrasada
            (boletos if t.boleto else pend).append((n, t, avisado))
        return p, pend, boletos, trs

    def _aceita_desde(self, p: e.Plano, hoje: date) -> date:
        """Primeiro dia cujas compras ainda podem entrar. Vai até 5 dias antes da virada, mas nunca antes de a
        pessoa começar a usar o bot, de ligar o banco ou do último /inicio (o valor dele já inclui o que veio antes)."""
        if not (ligou := self.db.opcao("banco_desde")):
            ligou = (self.db.primeiro_bancario() or hoje).isoformat()
            self.db.set_opcao("banco_desde", ligou)
        comecou = self.db.primeira_data()
        piso = p.inicio
        if not p.parcial and comecou and comecou < p.inicio and date.fromisoformat(ligou) < p.inicio:
            piso = max(comecou, p.inicio - timedelta(days=VIRADA_DIAS))
        return max(piso, self.db.ponto_de_partida(hoje) or piso)

    def _lancar_do_banco(self, n: int, t: Transacao, inicio: date) -> int | None:
        """Compra atrasada do ciclo que já fechou entra no 1º dia deste: o fechamento de lá não muda."""
        return self.db.lancar_bancario(n, e.Lancamento(t.valor, t.descricao, self.categoria_de(t.descricao, t.categoria),
                                                       t.cartao, max(t.data, inicio)))

    @staticmethod
    def _nota_virada(ts: list[Transacao], inicio: date) -> str:
        atrasadas = [t for t in ts if t.data < inicio]
        return (f"↪️ {len(atrasadas)} de antes do salário de {_d(inicio)} só chegou agora do banco e entrou neste mês: "
                f"{e.brl(sum(t.valor for t in atrasadas))}.") if atrasadas else ""

    def _falha_do_banco(self, hoje: date, erro: Exception) -> str:
        """Conta os dias seguidos sem ler o banco e avisa uma vez, no 2º (antes a falha era silenciosa)."""
        dias = json.loads(self.db.opcao("pluggy_falhas") or "[]")
        if hoje.isoformat() in dias:
            return ""
        dias.append(hoje.isoformat())
        self.db.set_opcao("pluggy_falhas", json.dumps(dias[-30:]))
        if len(dias) != FALHAS_AVISAR:
            return ""
        return (f"⚠️ Não consigo ler o banco há {len(dias)} dias ({erro}). Enquanto isso, só conta o que você lançar: "
                "Pix e compras do cartão podem estar faltando. Continuo tentando todo dia.")

    def _previstos(self) -> list[dict]:
        return json.loads(self.db.opcao("previsto_ignorar") or "[]")

    def _usar_previstos(self, trs: list[Transacao], estados: dict) -> None:
        """Compra avisada antes de chegar (`/ignorar previsto 900 amigo`): a compra de cartão pendente
        de valor mais perto do avisado (dentro de `_faixa_previsto`), a partir do "desde", nasce ignorada.
        Cada aviso vale para uma compra só. A fatura (e as milhas) continuam contando: só o valor do dia não."""
        previstos = self._previstos()
        if not previstos:
            return
        self._previstos_usados = getattr(self, "_previstos_usados", [])
        for p in list(previstos):
            desde = date.fromisoformat(p["desde"])
            candidatos = [t for t in trs if estados[t.pid][1] == "pendente" and t.origem == "cartao"
                          and t.data >= desde and _perto_do_previsto(t.valor, p["valor"])]
            if not candidatos:
                continue
            # o valor mais perto ganha, senão uma compra parecida leva o aviso da outra
            t = min(candidatos, key=lambda x: (abs(x.valor - p["valor"]), (x.data - desde).days))
            n = estados[t.pid][0]
            self.db.set_bancario(n, "ignorado")
            estados[t.pid] = (n, "ignorado", 0)
            previstos.remove(p)
            self._previstos_usados.append((t, p.get("motivo", "")))
        self.db.set_opcao("previsto_ignorar", json.dumps(previstos, ensure_ascii=False))

    def _texto_previstos_usados(self) -> str:
        usados, self._previstos_usados = getattr(self, "_previstos_usados", []), []
        return "\n".join(f"🙈 Chegou e ficou fora do dia (avisado antes{f': {m}' if m else ''}): "
                         f"{_d(t.data)} · {e.brl(t.valor)} · {t.descricao[:32]}. As milhas contam." for t, m in usados)

    def ignorar_previsto(self, args: list[str], hoje: date) -> str:
        """/ignorar previsto 900 amigo: a compra ainda não chegou do banco; quando chegar, não entra no dia."""
        v = e.parse_valor(args[0]) if args else None
        if v is None or v <= 0:
            lista = self._previstos()
            if not lista:
                return "Use `/ignorar previsto 900 amigo`: a próxima compra de cartão de ~R$ 900 fica fora do dia."
            return "🙈 Esperando chegar do banco:\n" + "\n".join(
                f"• ~{e.brl(p['valor'])} desde {p['desde'][8:]}/{p['desde'][5:7]} {p.get('motivo', '')}" for p in lista)
        desde = hoje - timedelta(days=2)  # "ontem" ou anteontem já valem
        lista = self._previstos() + [{"valor": v, "desde": desde.isoformat(), "motivo": " ".join(args[1:])[:40]}]
        self.db.set_opcao("previsto_ignorar", json.dumps(lista, ensure_ascii=False))
        return (f"🙈 Combinado: a compra de cartão de ~{e.brl(v)} (entre {e.brl(_faixa_previsto(v)[0])} e {e.brl(_faixa_previsto(v)[1])}, "
                f"desde {_d(desde)}) fica fora do valor do dia quando o banco trouxer. A fatura e as milhas contam.")

    # ------------------------------------------------------------ comandos
    def texto_conciliar(self, hoje: date, automatico: bool = False) -> str:
        """/conciliar: o que o banco tem e você não lançou. No modo automático só traz o que
        ainda não foi avisado e devolve '' se não há nada (ou se a Pluggy falhar)."""
        if self.banco is None:
            return "" if automatico else SEM_BANCO
        try:
            _, pend, boletos, _ = self._sincronizar(hoje)
        except PluggyErro as erro:
            self.db.set_opcao("erro_pluggy", f"{hoje.isoformat()}: {erro}")
            return self._falha_do_banco(hoje, erro) if automatico else f"⚠️ Não consegui ler o banco: {erro}."
        self.db.apagar_opcao("pluggy_falhas")
        mostrar = [x for x in pend if not x[2]] if automatico else pend
        recebidos = self.conferir_recebimentos(hoje) if hasattr(self, "conferir_recebimentos") else ""
        if automatico:
            texto = self._lancar_automatico(hoje, mostrar, boletos) if mostrar else ""
            # em silêncio: "Outros" do ciclo (Apple Pay, à mão) ganham a categoria que o banco deu à mesma loja
            self.db.recategorizar_outros(e.ciclo_de(hoje, self.cfg.dia_pagamento), self.categoria_de)
            return "\n\n".join(p for p in (texto, recebidos, self._texto_previstos_usados(),
                                           self.processar_estornos(hoje), self._aviso_parado()) if p)
        if not mostrar:
            return "\n\n".join(p for p in (recebidos, "✅ Tudo que o banco registrou neste ciclo já está lançado.\n"
                                           + _selo_banco(self.banco)) if p).strip()
        total = sum(t.valor for _, t, _ in mostrar)
        titulo = "🏦 *Novos no banco sem lançamento*" if automatico else "🏦 *No banco, sem lançamento*"
        linhas = ([recebidos, ""] if recebidos else []) + [f"{titulo}: {len(mostrar)} ({e.brl(total)})", ""]
        linhas += [_linha(n, t) for n, t, _ in mostrar]
        if boletos:
            linhas += ["", f"📄 {len(boletos)} boleto(s) ({e.brl(sum(t.valor for _, t, _ in boletos))}) "
                           "tratados como fixos, fora da lista."]
        linhas += ["", self._o_que_responder(mostrar), "", _selo_banco(self.banco)]
        return "\n".join(linhas).strip()

    @staticmethod
    def _o_que_responder(itens: list[tuple]) -> str:
        """Rodapé do /conciliar, só com números que estão na lista, e o que a rotina das 20h fará com cada um
        (a mesma regra do `_lancar_automatico`)."""
        ns = [n for n, _, _ in itens]
        if len(ns) == 1:
            linhas = [f"Foi gasto? `/lancar {ns[0]}`", f"Não é para contar? `/ignorar {ns[0]}`"]
        else:
            linhas = ["Foram todos gastos? `/lancar todos`", f"Só alguns? `/lancar {ns[0]}` (mais de um: separe com espaço)",
                      f"Algum não é para contar? `/ignorar {ns[-1]}`"]
        sozinho, fora, decide = [], [], []
        for n, t, avisado in itens:
            destino = (decide if avisado else fora if parcela_em_andamento(t.descricao)
                       else decide if PARCELADO.search(t.descricao) else sozinho)
            destino.append(n)
        def quais(x: list[int]) -> str:
            return "" if len(x) == len(ns) else f" ({', '.join(map(str, x))})"
        linhas.append("")
        if sozinho:
            linhas.append(f"Sem resposta, eu lanço sozinho às 20h{quais(sozinho)}.")
        if decide:
            linhas.append(f"Não lanço sozinho, espero você decidir{quais(decide)}.")
        if fora:
            linhas.append(f"Parcela de compra antiga: às 20h eu deixo de fora{quais(fora)}, porque já devia estar no plano.")
        return "\n".join(linhas)

    def _ids_dos_gastos(self, ns: list[int]) -> list[int]:
        """Números do /gastos (os que o /apagar usa) dos itens do banco já lançados."""
        achados = (self.db.con.execute("SELECT gasto_id FROM bancarios WHERE n = ?", (n,)).fetchone() for n in ns)
        return [a[0] for a in achados if a and a[0]]

    def _como_apagar(self, ns: list[int]) -> str:
        ids = self._ids_dos_gastos(ns)
        if len(ids) == 1:
            return f"Não era para contar? `/apagar {ids[0]}`"
        return f"Algum não era para contar? Mande /apagar e o número dele, assim: `/apagar {ids[-1]}`" if ids else ""

    def _aviso_parado(self) -> str:
        """Rotina das 20h: avisa uma vez quando o MeuPluggy está parado há mais de 30 h.
        Lembra da leitura já avisada (opcoes 'aviso_banco_parado'): só avisa de novo depois que o banco
        voltar a atualizar e parar outra vez."""
        quando = _lido_ate(self.banco)
        if quando is None or not _parado(quando):
            return ""
        marca = quando.isoformat(timespec="minutes")
        if self.db.opcao("aviso_banco_parado") == marca:
            return ""
        self.db.set_opcao("aviso_banco_parado", marca)
        return (f"🕒 O banco não atualiza desde {quando.strftime('%d/%m %H:%M')}. Gastos de depois disso "
                "ainda não chegaram à conciliação; lance à mão o que for importante. "
                "A Pluggy não deixa forçar: o MeuPluggy costuma voltar sozinho em até 1 dia.")

    def _lancar_automatico(self, hoje: date, novos: list[tuple], boletos: list[tuple]) -> str:
        """Rotina diária: lança o que o banco trouxe e você não registrou, e avisa.
        Parcela 2+ de compra antiga ("LOJA 03/10") é ignorada: já desconta do livre e lançá-la contaria
        duas vezes. A 1ª parcela ("01/10") ou "parcela" sem número ficam para você decidir."""
        andamento = [(n, t) for n, t, _ in novos if parcela_em_andamento(t.descricao)]
        for n, _ in andamento:   # parcela 2+ de compra antiga: já está no plano, não conta duas vezes
            self.db.set_bancario(n, "ignorado")
        resto = [(n, t) for n, t, _ in novos if not parcela_em_andamento(t.descricao)]
        auto = [(n, t) for n, t in resto if not PARCELADO.search(t.descricao)]
        manual = [(n, t) for n, t in resto if PARCELADO.search(t.descricao)]
        inicio = self.plano(hoje).inicio
        auto = [(n, t) for n, t in auto if self._lancar_do_banco(n, t, inicio)]
        self.db.marcar_avisados([n for n, _, _ in novos])
        linhas = []
        if auto:
            linhas += [f"🏦 *Conciliei {len(auto)} do banco* ({e.brl(sum(t.valor for _, t in auto))}), "
                       "já lançados:", ""]
            linhas += [f"• #{gid} {_d(t.data)} · {e.brl(t.valor)} · {t.descricao[:32]}"
                       for gid, (_, t) in zip(self._ids_dos_gastos([n for n, _ in auto]), auto)]
            if nota := self._nota_virada([t for _, t in auto], inicio):
                linhas += ["", nota]
            _, s = self.situacao(hoje)
            linhas += ["", self._como_apagar([n for n, _ in auto]), f"Hoje: {e.brl(s.disponivel)}"]
        if andamento:
            if linhas:
                linhas.append("")
            linhas.append(f"🗂 {len(andamento)} parcela(s) em andamento ignoradas (já no plano): "
                          f"{e.brl(sum(t.valor for _, t in andamento))}")
            linhas += [f"• {_linha(n, t)}" for n, t in andamento]
            n = andamento[-1][0]
            linhas.append(f"Não estava no plano? `/ignorar desfazer {n}` e depois `/lancar {n}`")
        if manual:
            if linhas:
                linhas.append("")
            linhas.append(f"⚠️ {len(manual)} parcelado(s) novo(s) deixei para você (1ª parcela ou sem número):")
            linhas += [_linha(n, t) for n, t in manual]
            n = manual[0][0]
            linhas.append(f"Ainda fora do valor do dia. Compra nova? `/lancar {n}` · Já está no plano? `/ignorar {n}`")
        if boletos:
            linhas += ["", f"📄 {len(boletos)} boleto(s) ({e.brl(sum(t.valor for _, t, _ in boletos))}) "
                           "tratados como fixos."]
        return "\n".join(linhas)

    def _numeros(self, args: list[str]) -> list[int] | None:
        try:
            return [int(a.strip(",)")) for a in args]
        except ValueError:
            return None

    def _alvos(self, args: list[str], hoje: date) -> tuple[list[tuple], str | None]:
        """Resolve 'todos' ou números em linhas pendentes. Devolve (linhas, erro)."""
        _, pend, _, _ = self._sincronizar(hoje)
        if args and args[0].lower() in ("todos", "tudo"):
            return [(n, t) for n, t, _ in pend], None
        nums = self._numeros(args)
        if not nums:
            if not pend:
                return [], None
            return [], f"Diga quais: `/lancar {pend[0][0]}` ou `/lancar todos`. Os números estão no /conciliar."
        validos = {n: t for n, t, _ in pend}
        faltam = [n for n in nums if n not in validos]
        if faltam:
            return [], f"Não achei pendente: {', '.join(map(str, faltam))}. Veja /conciliar."
        return [(n, validos[n]) for n in nums], None

    def lancar(self, args: list[str], hoje: date) -> str:
        if self.banco is None:
            return SEM_BANCO
        try:
            alvos, erro = self._alvos(args, hoje)
        except PluggyErro as ex:
            return f"⚠️ Não consegui ler o banco: {ex}."
        if erro:
            return erro
        if not alvos:
            return "Nada pendente para lançar."
        inicio = self.plano(hoje).inicio
        alvos = [(n, t) for n, t in alvos if self._lancar_do_banco(n, t, inicio)]
        if not alvos:  # já tinham sido lançados (ex.: duas mensagens seguidas)
            return "Nada pendente para lançar."
        desfaz = self._como_apagar([n for n, _ in alvos])
        _, s = self.situacao(hoje)
        total = sum(t.valor for _, t in alvos)
        nota = self._nota_virada([t for _, t in alvos], inicio)
        return (f"✅ {len(alvos)} lançado(s) do banco: {e.brl(total)}\n" + (nota + "\n" if nota else "") +
                f"Hoje: {e.brl(s.disponivel)}" + ("" if s.disponivel >= 0 else " (sai dos próximos dias)")
                + (f"\n{desfaz}" if desfaz else ""))

    def ignorar(self, args: list[str], hoje: date) -> str:
        if self.banco is None:
            return SEM_BANCO
        if args and args[0].lower() == "desfazer":
            return self._desfazer_ignorar(args[1:])
        if args and args[0].lower() == "previsto":
            return self.ignorar_previsto(args[1:], hoje)
        try:
            alvos, erro = self._alvos(args, hoje)
        except PluggyErro as ex:
            return f"⚠️ Não consegui ler o banco: {ex}."
        if erro:
            return erro.replace("/lancar", "/ignorar")
        if not alvos:
            return "Nada pendente para ignorar."
        for n, _ in alvos:
            self.db.set_bancario(n, "ignorado")
        return (f"🙈 {len(alvos)} ignorado(s): não aparecem mais em /conciliar.\n"
                f"Mudou de ideia? `/ignorar desfazer {' '.join(str(n) for n, _ in alvos)}`")

    def _desfazer_ignorar(self, args: list[str]) -> str:
        """/ignorar desfazer 338: o item ignorado por engano volta a ser pendente (e aparece no /conciliar).
        Fixo de [conciliacao].ignorar volta a ser ignorado sozinho na próxima leitura."""
        nums = self._numeros(args)
        if not nums:
            return "Diga qual: /ignorar desfazer e o número que apareceu quando você ignorou."
        voltaram = [n for n in nums if self.db.con.execute(
            "SELECT 1 FROM bancarios WHERE n = ? AND estado = 'ignorado'", (n,)).fetchone()]
        for n in voltaram:
            self.db.set_bancario(n, "pendente")
        if not voltaram:
            return f"Não achei ignorado: {', '.join(map(str, nums))}."
        return (f"↩️ {len(voltaram)} voltou(aram) para o /conciliar. Sem decisão, a rotina das 20h lança "
                "o que ainda não foi avisado.")

    # ------------------------------------------------------------ panorama
    def texto_real(self, hoje: date) -> str:
        """/real: banco × bot × plano, e se a renda projetada faz sentido com o histórico."""
        if self.banco is None:
            return SEM_BANCO
        p = self.plano(hoje)
        c = p.ciclo
        ini_hist = p.inicio - timedelta(days=190)  # ~6 ciclos para trás
        try:
            trs = self.banco.transacoes(ini_hist)
        except PluggyErro as erro:
            return f"⚠️ Não consegui ler o banco: {erro}."
        trs = [t for t in trs if t.data <= hoje]
        atual = [t for t in trs if p.inicio <= t.data <= hoje]
        # ignorado = fixo/parcela previstos ou repetido de algo já lançado (às vezes com data de outro dia): não é "falta lançar"
        estados = self.db.bancarios_estado([t.pid for t in atual])
        assin = [t for t in atual if any(k in t.descricao.lower() for k in self.ex.banco_assinaturas)]
        atual = [t for t in atual if estados.get(t.pid, (0, "", 0))[1] != "ignorado"]
        var = sum(t.valor for t in atual if not t.boleto and t not in assin)
        bol = sum(t.valor for t in atual if t.boleto)
        _, s = self.situacao(hoje)
        registrado = s.gasto_ciclo
        dias = p.dias()
        decorridos = sum(1 for d in dias if d <= hoje)
        previsto = sum(e.cota(self.cfg, p, d) for d in dias if d <= hoje)
        linhas = [f"📊 *Real × plano* · ciclo {_d(c.inicio)} → {_d(c.fim)}", "",
                  f"Banco (cartão + Pix/débito, sem boletos): {e.brl(var)}",
                  f"Lançado no bot:                            {e.brl(registrado)}",
                  f"Falta lançar:                              {e.brl(max(0, var - registrado))}",
                  f"Plano até hoje:                            {e.brl(previsto)}",
                  f"Livre do ciclo:                            {e.brl(p.livre)}"]
        if decorridos:
            ritmo = max(var, registrado) / decorridos * len(dias)
            pct = ritmo / p.livre * 100 if p.livre else 0
            linhas += ["", f"Nesse ritmo o ciclo fecha em {e.brl(ritmo)} de gasto "
                           f"({pct:.0f}% do livre)."]
        cota = self.cfg.fixos_em(p.ciclo).get(self.ex.assinaturas_fixo, 0.0)
        if cota and (assin or self.ex.banco_assinaturas):
            gasto = sum(t.valor for t in assin)
            quais = ", ".join(f"{t.descricao.split('/')[0].split('*')[0][:14].strip()} {e.brl(t.valor)}" for t in assin)
            sinal = "✅ dentro" if gasto <= cota else f"⚠️ {e.brl(gasto - cota)} acima"
            linhas += ["", f"🔁 Assinaturas: {e.brl(gasto)} de {e.brl(cota)} da cota ({sinal})"
                           + (f"\n   {quais}" if quais else "")]
            if self.ex.assinaturas_nomes:
                linhas.append(f"❓ Você usou {', '.join(self.ex.assinaturas_nomes)} neste ciclo? "
                              "O que não usa é dinheiro que dá para voltar para o bolo.")
        if bol:
            linhas.append(f"Boletos no ciclo: {e.brl(bol)} (fixos previstos: {e.brl(self.cfg.total_fixos_em(p.ciclo))})")
        # histórico: só ciclos inteiros depois que o controle começou (antes era sem controle)
        inicio_controle = self.db.primeiro_gasto()
        por: dict = {}
        for t in trs:
            ci = e.ciclo_de(t.data, self.cfg.dia_pagamento)
            if ci.fim < p.inicio and inicio_controle and ci.inicio >= inicio_controle:
                d = por.setdefault(ci.inicio, [0.0, 0.0])
                d[1 if t.boleto else 0] += t.valor
        fechados = [por[k] for k in sorted(por)]
        if not fechados:
            linhas += ["", f"📈 Histórico: ainda sem ciclo inteiro com controle (o 1º fecha em {_d(c.fim)}). "
                           "Os ciclos antes do bot não entram na conta."]
        else:
            var_h = [v for v, _ in fechados]
            bol_h = [b for _, b in fechados]
            linhas += ["", f"*{len(fechados)} ciclo(s) fechado(s) desde que o controle começou (banco)*",
                       f"Gasto variável: mediana {e.brl(statistics.median(var_h))} "
                       f"(de {e.brl(min(var_h))} a {e.brl(max(var_h))})",
                       f"Boletos: mediana {e.brl(statistics.median(bol_h))}",
                       f"Livre planejado hoje: {e.brl(p.livre)}"]
            if len(fechados) >= 2 and statistics.median(var_h) > p.livre:
                linhas.append("⚠️ O gasto real costuma passar do livre planejado. "
                              "Vale revisar o modelo ou o ritmo.")
        return "\n".join(linhas)
