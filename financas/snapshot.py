"""Retrato do estado financeiro em JSON (sem segredos e sem descrição de transações), para análises fora do bot.

Só agregados: valores do ciclo, saldos, categorias, metas e (opcional) as posições de investimento.
Quem lê este arquivo só olha; quem escreve no banco é o bot, com comando seu.
Uso: `python -m financas.snapshot [--carteira]` grava `snapshot/estado.json` (pasta fora do git).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import apartamento as ap
from .app import Financas
from .config import carregar
from .db import DB
from .pluggy import Pluggy, PluggyErro

BASE = Path(__file__).resolve().parent.parent


def montar(fin: Financas, hoje: date, carteira: list[dict] | None = None) -> dict:
    p, s = fin.situacao(hoje)
    c = p.ciclo
    h = fin.historico(hoje)
    m = fin.ex.apartamento
    estado = {
        "gerado_em": datetime.now(ZoneInfo("America/Sao_Paulo")).isoformat(timespec="minutes"),
        "ciclo": {"inicio": c.inicio.isoformat(), "fim": c.fim.isoformat(), "dias_restantes": s.dias_restantes},
        "hoje": {"disponivel": round(s.disponivel, 2), "cota_do_dia": round(s.cota_hoje, 2),
                 "acumulado": round(s.acumulado_ontem, 2), "a_alocar": round(fin._a_alocar(p, s), 2)},
        "ciclo_valores": {"livre": round(p.livre, 2), "gasto": round(s.gasto_ciclo, 2),
                          "restante": round(s.restante_ciclo, 2)},
        "carteiras_ticket": {"vr": round(fin._saldo_carteira(1, hoje), 2), "va": round(fin._saldo_carteira(2, hoje), 2)},
        "para_viver": round(fin._folga(), 2),
        "fundo_imprevistos": round(h.fundo, 2),
        "cofre": round(h.cofre, 2),
        "guardado_avulso": fin.total_guardado(),
        "reserva": round(fin._reserva(), 2),
        "categorias_ciclo": [{"categoria": k, "total": round(t, 2), "parte_vr_va": round(v, 2)}
                             for k, t, v in fin.db.categorias_com_vr(c.inicio, c.fim)],
        "semanas": [dict(zip(("inicio", "orcamento", "gasto", "saldo", "carrego", "alocar"), r)) for r in
                    fin.db.con.execute("SELECT inicio, orcamento, gasto, saldo, carrego, alocar FROM semanas "
                                       "ORDER BY inicio DESC LIMIT 8")],
        "custo_mensal_referencia": fin.ex.gatilho_custo_mensal,
    }
    if m:
        fgts, _, _ = fin._fgts(hoje)
        estado["apartamento"] = {
            "preco": [m.preco_min, m.preco_max], "entrada": [m.entrada_min, m.entrada_max],
            "custos_pct": m.custos_pct, "parcela_max": m.parcela_max, "idade": ap.idade_em(m.nascimento, hoje),
            "fgts_estimado": round(fgts, 2), "ritmo_mensal": round(ap.ritmo_mensal(m), 2),
            "reserva_minima": m.reserva_minima, "extras_pct_ape": m.extras_pct_ape,
            "salario_bruto": m.salario_bruto, "poupanca_mensal": m.poupanca_mensal, "extras_anuais": m.extras_anuais,
            "retorno_assumido_no_modelo": 0.0,  # o /ape de hoje projeta sem rendimento
        }
    if carteira is not None:
        estado["carteira"] = carteira
        estado["carteira_total"] = round(sum(x.get("saldo") or 0 for x in carteira), 2)
    return estado


def _carregar_env() -> None:
    f = BASE / ".env"
    if f.exists():
        for linha in f.read_text(encoding="utf-8").splitlines():
            if "=" in linha and not linha.startswith("#"):
                k, v = linha.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def main() -> None:
    _carregar_env()
    cfg, ex = carregar(os.environ.get("FINANCAS_CONFIG") or BASE / "config.toml")
    db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
    fin = Financas(cfg, ex, db)
    carteira = None
    if "--carteira" in sys.argv:
        banco = Pluggy.do_ambiente()
        try:
            carteira = banco.investimentos() if banco else None
        except PluggyErro as erro:
            print(f"Sem carteira: {erro}")
    hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    estado = montar(fin, hoje, carteira)
    pasta = BASE / "snapshot"
    pasta.mkdir(exist_ok=True)
    (pasta / "estado.json").write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ Retrato salvo em snapshot/estado.json ({estado['gerado_em']})")


if __name__ == "__main__":
    main()
