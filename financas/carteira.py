"""Carteira de renda fixa (CDB): relógio do IR regressivo e gatilho da Fase 2 (funções puras)."""
from __future__ import annotations

from datetime import date, timedelta

TABELA_IR = [(180, 0.225), (360, 0.20), (720, 0.175)]  # depois de 720 dias: 15%
ALIQUOTA_FINAL = 0.15


def aliquota(dias: int) -> float:
    """IR regressivo do CDB pelo tempo desde o aporte."""
    for limite, a in TABELA_IR:
        if dias <= limite:
            return a
    return ALIQUOTA_FINAL


def data_aliquota_final(emissao: date) -> date:
    """Primeiro dia com 15% (721 dias depois do aporte)."""
    return emissao + timedelta(days=721)


def proxima_queda(emissao: date, hoje: date) -> tuple[date, float] | None:
    """(data, nova alíquota) da próxima redução do IR deste lote, ou None se já está nos 15%."""
    dias = (hoje - emissao).days
    for limite, a in TABELA_IR + [(None, ALIQUOTA_FINAL)]:
        if limite is None or dias <= limite:
            if aliquota(dias) == ALIQUOTA_FINAL:
                return None
            proximo = limite + 1
            return emissao + timedelta(days=proximo), aliquota(proximo)
    return None


def meses_de_reserva(saldo: float, custo_mensal: float) -> float:
    return saldo / custo_mensal if custo_mensal else 0.0


def falta_para_gatilho(saldo: float, custo_mensal: float, meses: int) -> float:
    return max(0.0, meses * custo_mensal - saldo)
