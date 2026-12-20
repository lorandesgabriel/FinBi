"""Cartão de milhas: valor das milhas, fatura em aberto e isenção da anuidade (funções puras)."""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class ConfigMilhas:
    cartao: str             # trecho do nome do cartão na Pluggy (ex.: "smiles")
    isencao: float          # fatura a partir disso: sem anuidade
    por_real: float         # milhas por R$ 1 de fatura (medido)
    milheiro_min: float     # R$ por mil milhas: venda
    milheiro_max: float     # R$ por mil milhas: bom resgate de passagem
    programa: str = "do cartão"   # nome do programa nas mensagens (ex.: "Smiles", "LATAM Pass")
    mensalidade: float = 0.0      # mensalidade/anuidade mensal do cartão (0 = usa a maior cobrança vista)
    revisao_semestral: bool = True  # lembra na 1ª segunda de junho e dezembro de comparar o cartão


def valor(milhas: float, cfg: ConfigMilhas) -> tuple[float, float]:
    """Quanto as milhas valem em reais (faixa: vender × resgatar bem)."""
    return milhas * cfg.milheiro_min / 1000, milhas * cfg.milheiro_max / 1000


def mes_seguinte(d: date) -> date:
    """Mesmo dia no mês seguinte (31/01 → 28/02): data provável do próximo fechamento."""
    a, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return date(a, m, min(d.day, calendar.monthrange(a, m)[1]))


def fatura_aberta(lancamentos: list[tuple[date, float]], fechou: date, fecha: date) -> float:
    """Soma do que cai na próxima fatura: lançamentos depois do último fechamento até o próximo
    (inclui parcelas futuras que a Pluggy já mostra com data). Estornos vêm negativos."""
    return round(sum(v for d, v in lancamentos if fechou < d <= fecha), 2)


def devolucao_por_fatura(faturas: list[tuple[date, date, float]], tarifas: list[tuple[date, float]],
                         mensalidade: float) -> list[tuple[date, float, float]]:
    """Casa cada devolução da mensalidade com a fatura que vence perto dela (±7 dias), para descobrir
    a regra da isenção: [(vencimento, total da fatura, fração devolvida)]."""
    out = []
    if mensalidade <= 0:
        return out
    for d, v in tarifas:
        if v >= 0:
            continue
        perto = [f for f in faturas if abs((f[1] - d).days) <= 7]
        if perto:
            _, venc, total = min(perto, key=lambda f: abs((f[1] - d).days))
            out.append((venc, total, round(-v / mensalidade, 2)))
    return out


def falta_isencao(aberta: float, cfg: ConfigMilhas) -> float:
    return max(0.0, round(cfg.isencao - aberta, 2))
