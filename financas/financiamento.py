"""Simulador de entrada: Minha Casa Minha Vida (faixa pela renda bruta) × financiamento comum (funções puras).

Regras do MCMV conforme as novas condições da Caixa de 22/04/2026 (fonte: valorfinal.com.br, 17/07/2026).
Confirme a faixa, a taxa e a cota com a Caixa antes de decidir: são de referência.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Faixa:
    nome: str
    renda_max: float        # renda familiar bruta mensal
    teto_imovel: float
    juros_aa: float         # nominal; usamos o topo do intervalo (conservador)
    subsidio: bool


FAIXAS_MCMV = [
    Faixa("MCMV Faixa 1", 3200.00, 275_000, 0.0525, True),
    Faixa("MCMV Faixa 2", 5000.00, 275_000, 0.0700, True),
    Faixa("MCMV Faixa 3", 9600.00, 400_000, 0.0816, False),
    Faixa("MCMV Faixa 4", 13000.00, 600_000, 0.1050, False),
]

COTA = 0.80             # financia até 80% do imóvel (premissa; a Caixa pode dar menos)
PRAZO_MESES = 420       # 35 anos, o máximo do MCMV (idade + prazo <= 80,5 anos)
JUROS_COMUM_AA = 0.115  # financiamento de mercado (premissa)
SEGURO_PCT_MES = 0.0004  # MIP + DFI sobre o saldo, por mês (estimativa)
TARIFA_MES = 25.0       # taxa de administração do contrato


def faixa_por_renda(renda_bruta: float) -> Faixa | None:
    for f in FAIXAS_MCMV:
        if renda_bruta <= f.renda_max:
            return f
    return None


def fator_price(juros_aa: float, meses: int) -> float:
    i = juros_aa / 12
    return i / (1 - (1 + i) ** -meses)


def parcela(financiado: float, juros_aa: float, meses: int = PRAZO_MESES) -> float:
    """Parcela inicial (Price) com seguro e tarifa."""
    return financiado * (fator_price(juros_aa, meses) + SEGURO_PCT_MES) + (TARIFA_MES if financiado > 0 else 0.0)


def financiavel_pela_parcela(parcela_max: float, juros_aa: float, meses: int = PRAZO_MESES) -> float:
    return max(0.0, (parcela_max - TARIFA_MES) / (fator_price(juros_aa, meses) + SEGURO_PCT_MES))


@dataclass
class Cenario:
    rotulo: str
    preco: float
    juros_aa: float
    entrada: float
    custos: float
    financiado: float
    parcela: float
    limite: str             # o que fixou a entrada: "cota" (20%) ou "parcela"

    @property
    def juntar(self) -> float:
        return self.entrada + self.custos


def simular(rotulo: str, preco: float, juros_aa: float, parcela_max: float, custos_pct: float) -> Cenario:
    """Menor entrada que respeita a cota de 80% E a parcela máxima."""
    por_cota = preco * (1 - COTA)
    por_parcela = preco - financiavel_pela_parcela(parcela_max, juros_aa)
    entrada = max(por_cota, por_parcela)
    fin = preco - entrada
    return Cenario(rotulo, preco, juros_aa, entrada, preco * custos_pct, fin, parcela(fin, juros_aa),
                   "parcela" if por_parcela > por_cota else "cota")


def cenarios(preco: float, renda_bruta: float, parcela_max: float, custos_pct: float) -> list[Cenario]:
    saida = []
    f = faixa_por_renda(renda_bruta)
    if f and preco <= f.teto_imovel:
        saida.append(simular(f.nome, preco, f.juros_aa, parcela_max, custos_pct))
    saida.append(simular("Financiamento comum", preco, JUROS_COMUM_AA, parcela_max, custos_pct))
    return saida


def meses_para(alvo: float, disponivel: float, ritmo: float) -> int | None:
    falta = max(0.0, alvo - disponivel)
    if falta == 0:
        return 0
    return math.ceil(falta / ritmo) if ritmo > 0 else None
