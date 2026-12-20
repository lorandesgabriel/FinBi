"""Meta do apartamento: quanto já há para a entrada e quando chega (funções puras)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date


@dataclass
class MetaApe:
    preco_min: float
    preco_max: float
    entrada_min: float          # entrada para o imóvel mais barato
    entrada_max: float          # entrada para o mais caro
    custos_pct: float           # ITBI + cartório, sobre o preço (não financia)
    parcela_max: float
    nascimento: date
    salario_bruto: float        # base do FGTS (8%/mês)
    reserva_minima: float       # reserva de segurança que NÃO entra na entrada
    poupanca_mensal: float      # hipótese de Cofre/mês até haver dados reais
    extras_anuais: float        # PLR/13º por ano (hipótese)
    extras_pct_ape: float = 1.0  # fatia dos extras que vai para a entrada (o resto é para viver)
    local: str = ""              # onde (só aparece no /ape), ex.: "zona sul"
    nota_extras: str = ""        # frase opcional no fim do /ape, ex.: "freelas ficam fora da conta"


def idade_em(nasc: date, d: date) -> int:
    return d.year - nasc.year - ((d.month, d.day) < (nasc.month, nasc.day))


def somar_meses(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


RENDIMENTO_FGTS_MES = 0.0025   # ~3% a.a. (TR ~0): hipótese, o real vem do app FGTS


def meses_entre(a: date, b: date) -> int:
    return max(0, (b.year - a.year) * 12 + b.month - a.month - (1 if b.day < a.day else 0))


def estimar_fgts(saldo: float, base: date, hoje: date, bruto: float) -> float:
    """Saldo do FGTS estimado: depósito de 8% do bruto por mês + rendimento, a partir do último saldo conhecido."""
    for _ in range(meses_entre(base, hoje)):
        saldo = saldo * (1 + RENDIMENTO_FGTS_MES) + 0.08 * bruto
    return round(saldo, 2)


def alvos(meta: MetaApe) -> list[tuple[str, float]]:
    """(rótulo, quanto juntar: entrada + custos de compra)"""
    return [(f"imóvel de R$ {meta.preco_min / 1000:.0f} mil", meta.entrada_min + meta.custos_pct * meta.preco_min),
            (f"imóvel de R$ {meta.preco_max / 1000:.0f} mil", meta.entrada_max + meta.custos_pct * meta.preco_max)]


def ritmo_mensal(meta: MetaApe) -> float:
    return meta.poupanca_mensal + 0.08 * meta.salario_bruto + meta.extras_anuais * meta.extras_pct_ape / 12


def projetar(meta: MetaApe, disponivel: float, hoje: date) -> list[tuple[str, float, float, int | None, date | None]]:
    """(rótulo, alvo, falta, meses, data). meses=None se o ritmo é zero."""
    r = ritmo_mensal(meta)
    out = []
    for rotulo, alvo in alvos(meta):
        falta = max(0.0, alvo - disponivel)
        meses = 0 if falta == 0 else (math.ceil(falta / r) if r > 0 else None)
        out.append((rotulo, alvo, falta, meses, None if meses is None else somar_meses(hoje, meses)))
    return out


def projetar_com_retorno(meta: MetaApe, disponivel: float, fgts: float, hoje: date,
                         retorno_anual: float, limite_meses: int = 600):
    """Como `projetar`, mas o que você investe rende `retorno_anual` (ex.: 0.11 = 11% a.a., líquido de IR)
    e o FGTS rende RENDIMENTO_FGTS_MES. `disponivel` inclui o FGTS. Aportes no fim de cada mês."""
    r = (1 + retorno_anual) ** (1 / 12) - 1
    aporte_inv = meta.poupanca_mensal + meta.extras_anuais * meta.extras_pct_ape / 12
    aporte_fgts = 0.08 * meta.salario_bruto
    out = []
    for rotulo, alvo in alvos(meta):
        inv, fg, meses = max(0.0, disponivel - fgts), fgts, 0
        while inv + fg < alvo and meses < limite_meses:
            inv = inv * (1 + r) + aporte_inv
            fg = fg * (1 + RENDIMENTO_FGTS_MES) + aporte_fgts
            meses += 1
        ok = inv + fg >= alvo
        falta = max(0.0, alvo - disponivel)
        out.append((rotulo, alvo, falta, meses if ok else None, somar_meses(hoje, meses) if ok else None))
    return out
