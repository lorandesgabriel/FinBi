"""Carrega config.toml."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .apartamento import MetaApe
from .engine import DIAS_SEMANA, Antes, Config, Parcela, Seguranca, usar_categorias_extras
from .milhas import ConfigMilhas


def _data(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(v)


@dataclass
class Extras:
    vr: float = 0.0
    va: float = 0.0
    creditos_adiantados: list[date] = field(default_factory=list)  # VR/VA que caíram antes do dia do pagamento
    imprevisto_por_ciclo: float = 0.0
    imprevisto_meta: float = 0.0
    imprevisto_desde: date | None = None
    arrocho_ciclos: int = 3
    alerta_folga: float = 0.15
    reserva: float = 0.0
    seguranca: Seguranca | None = None
    espelho_ligado: bool = False
    espelho_categorias: list[str] = field(default_factory=list)
    espelho_sonho: str = ""
    espelho_valor: float = 0.0
    plr_meses: list[int] = field(default_factory=list)
    plr_valor: float = 0.0
    # divisão sugerida no lembrete da PLR: antes e depois de a reserva atingir a 1ª meta de [seguranca]
    plr_divisao_seguranca: list[tuple[str, float]] = field(default_factory=lambda: [
        ("Reserva", 0.7), ("Sonho", 0.2), ("Livre, sem culpa", 0.1)])
    plr_divisao_construcao: list[tuple[str, float]] = field(default_factory=lambda: [
        ("Meta grande", 0.5), ("Sonho", 0.2), ("Experiências", 0.15), ("Reserva", 0.15)])
    apartamento: MetaApe | None = None
    gatilho_custo_mensal: float = 0.0   # custo mensal que define o gatilho da Fase 2 (gestão ativa)
    gatilho_meses: int = 6              # reserva em meses de custo que abre a Fase 2
    perda_maxima: float = 0.25          # pior caso aceito no satélite (~2 desvios-padrão)
    fgts_data: date | None = None   # data em que o saldo do FGTS foi conferido
    banco_ignorar: list[str] = field(default_factory=list)  # trechos de descrição que o /conciliar esconde
    assinaturas_nomes: list[str] = field(default_factory=list)  # nomes para perguntar "usou esse mês?" no /real
    banco_assinaturas: list[str] = field(default_factory=list)  # assinaturas no cartão: já estão em [fixos], contam contra a cota
    assinaturas_fixo: str = "streamings"  # nome do item de [fixos] que é a cota das assinaturas
    banco_pausa: list[tuple[date, date]] = field(default_factory=list)  # dias em que o banco não lança nada (gastos mandados à mão)
    milhas: ConfigMilhas | None = None
    ferias: Ferias | None = None
    lembretes: list[Lembrete] = field(default_factory=list)  # avisos de data única ([[lembretes]])
    pluggy_vence: date | None = None   # fim do consentimento do MeuPluggy: o bot avisa 30 e 7 dias antes
    salario_janela: tuple[int, int] = (3, 7)  # procura o depósito do salário de N dias antes a M dias depois do pagamento


@dataclass
class Lembrete:
    """Aviso que sai uma vez, numa data, no horário dado (ex.: decidir o 13º, cancelar uma assinatura)."""
    data: date
    texto: str
    hora: int = 10
    nome: str = ""


@dataclass
class Ferias:
    """Férias marcadas: aparecem no /hoje e no bom dia (contagem, dia X de N e o dinheiro do recibo)."""
    inicio: date
    fim: date
    recibo: float = 0.0         # o que caiu antes de sair (0 = ainda não caiu)
    adiantado: float = 0.0      # parte do recibo que falta no salário seguinte: não se gasta
    extra_usado: float = 0.0    # quanto do extra já foi para o ciclo
    mostrar_ate: date | None = None
    avisar_dias: int = 14       # começa a contagem este número de dias antes

    @property
    def extra(self) -> float:
        return max(0.0, self.recibo - self.adiantado - self.extra_usado)


def carregar(caminho: str | Path) -> tuple[Config, Extras]:
    # utf-8-sig: alguns editores do Windows gravam uma marca invisível no começo que o tomllib recusa
    raw = tomllib.loads(Path(caminho).read_text(encoding="utf-8-sig"))
    usar_categorias_extras(raw.get("categorias", {}))
    pesos = {d: float(raw["pesos"][d]) for d in DIAS_SEMANA}
    parcelas = [
        Parcela(
            descricao=p["descricao"],
            valor=float(p["valor"]),
            restantes=int(p["restantes"]),
            desde=_data(p["desde"]),
            cartao=p.get("cartao", ""),
        )
        for p in raw.get("parcelas", [])
    ]
    cfg = Config(
        dia_pagamento=int(raw["dia_pagamento"]),
        renda=float(raw["renda"]),
        fixos={k: float(v) for k, v in raw["fixos"].items()},
        pesos=pesos,
        poupanca=float(raw.get("poupanca", 0)),
        parcelas=parcelas,
        renda_antes=float(raw.get("renda_antes", 0)),
        renda_desde=_data(raw["renda_desde"]) if "renda_desde" in raw else None,
        iguais=[(_data(a), _data(b)) for a, b in raw["pesos"].get("iguais", [])],
        carrego=min(1.0, max(0.0, float(raw.get("carrego", {}).get("percentual", 1.0)))),
        fixos_mudancas=[(_data(m["desde"]), m["nome"], float(m["antes"])) for m in raw.get("fixos_mudancas", [])],
        antes=[Antes(_data(a["ate"]), float(a["renda"]), float(a["poupanca"]),
                     {k: float(v) for k, v in a["fixos"].items()}) for a in raw.get("antes", [])],
    )

    ex = Extras(vr=float(raw.get("vr", 0)), va=float(raw.get("va", 0)),
                creditos_adiantados=[_data(d) for d in raw.get("creditos_adiantados", [])])
    if imp := raw.get("imprevistos"):
        ex.imprevisto_por_ciclo = float(imp["por_ciclo"])
        ex.imprevisto_meta = float(imp["meta"])
        ex.imprevisto_desde = _data(imp["desde"])
    if fe := raw.get("ferias"):
        ex.ferias = Ferias(inicio=_data(fe["inicio"]), fim=_data(fe["fim"]), recibo=float(fe.get("recibo", 0)),
                           adiantado=float(fe.get("adiantado", 0)), extra_usado=float(fe.get("extra_usado", 0)),
                           mostrar_ate=_data(fe["mostrar_ate"]) if "mostrar_ate" in fe else None,
                           avisar_dias=int(fe.get("avisar_dias", 14)))
    ex.arrocho_ciclos = int(raw.get("arrocho", {}).get("ciclos", 3))
    ex.alerta_folga = float(raw.get("alerta", {}).get("folga", 0.15))
    if seg := raw.get("seguranca"):
        ex.reserva = float(seg.get("reserva", 0))
        ex.seguranca = Seguranca(
            custo_mensal=float(seg["custo_mensal"]),
            fgts=float(seg.get("fgts", 0)),
            multa_fgts=float(seg.get("multa_fgts", 0.4)),
            seguro_parcela=float(seg.get("seguro_parcela", 0)),
            seguro_parcelas=tuple(seg.get("seguro_parcelas", [3, 5])),
            metas_meses=tuple(seg.get("metas_meses", [9, 12])),
        )
    fgts_data = raw.get("seguranca", {}).get("fgts_data")
    ex.fgts_data = _data(fgts_data) if fgts_data else None
    if esp := raw.get("espelho"):
        ex.espelho_ligado = bool(esp.get("ligado", False))
        ex.espelho_categorias = list(esp.get("categorias", []))
        ex.espelho_sonho = esp.get("sonho", "")
        ex.espelho_valor = float(esp.get("valor", 0))
    if plr := raw.get("plr"):
        ex.plr_meses = list(plr.get("meses", []))
        ex.plr_valor = float(plr.get("valor_estimado", 0))
        if d := plr.get("divisao_seguranca"):
            ex.plr_divisao_seguranca = [(k, float(v)) for k, v in d.items()]
        if d := plr.get("divisao_construcao"):
            ex.plr_divisao_construcao = [(k, float(v)) for k, v in d.items()]
    if ap := raw.get("apartamento"):
        ex.apartamento = MetaApe(
            preco_min=float(ap["preco_min"]), preco_max=float(ap["preco_max"]),
            entrada_min=float(ap["entrada_min"]), entrada_max=float(ap["entrada_max"]),
            custos_pct=float(ap.get("custos_pct", 0.05)), parcela_max=float(ap["parcela_max"]),
            nascimento=_data(ap["nascimento"]), salario_bruto=float(ap["salario_bruto"]),
            reserva_minima=float(ap["reserva_minima"]), poupanca_mensal=float(ap["poupanca_mensal"]),
            extras_anuais=float(ap["extras_anuais"]), extras_pct_ape=float(ap.get("extras_pct_ape", 1.0)),
            local=ap.get("local", ""), nota_extras=ap.get("nota_extras", ""))
    if sat := raw.get("satelite"):
        ex.gatilho_custo_mensal = float(sat.get("custo_mensal_gatilho", 0))
        ex.gatilho_meses = int(sat.get("meses_gatilho", 6))
        ex.perda_maxima = float(sat.get("perda_maxima", 0.25))
    ex.banco_ignorar = [t.lower() for t in raw.get("conciliacao", {}).get("ignorar", [])]
    ex.banco_assinaturas = [t.lower() for t in raw.get("conciliacao", {}).get("assinaturas", [])]
    ex.assinaturas_nomes = list(raw.get("conciliacao", {}).get("assinaturas_nomes", []))
    ex.assinaturas_fixo = raw.get("conciliacao", {}).get("assinaturas_fixo", "streamings")
    ex.banco_pausa = [(_data(a), _data(b)) for a, b in raw.get("conciliacao", {}).get("pausa", [])]
    if mi := raw.get("milhas"):
        ex.milhas = ConfigMilhas(cartao=mi["cartao"].lower(), isencao=float(mi.get("isencao", 0)),
                                 por_real=float(mi["milhas_por_real"]),
                                 milheiro_min=float(mi["milheiro"][0]), milheiro_max=float(mi["milheiro"][1]),
                                 programa=mi.get("programa", "do cartão"), mensalidade=float(mi.get("mensalidade", 0)),
                                 revisao_semestral=bool(mi.get("revisao_semestral", True)))
    ex.lembretes = [Lembrete(data=_data(l["data"]), texto=l["texto"], hora=int(l.get("hora", 10)),
                             nome=l.get("nome", "") or f"lembrete{i}")
                    for i, l in enumerate(raw.get("lembretes", []))]
    if "vence" in raw.get("pluggy", {}):
        ex.pluggy_vence = _data(raw["pluggy"]["vence"])
    if jan := raw.get("salario_janela"):
        ex.salario_janela = (int(jan[0]), int(jan[1]))
    return cfg, ex
