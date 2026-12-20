"""Balanço dos ciclos fechados: onde, quando e em quê o dinheiro do dia foi, lado a lado com os anteriores.

    python -m financas.balanco            # grava balancos/ultimo.html (fora do git: tem gastos reais)
    python -m financas.balanco --abrir

Lê o banco local (`deploy_pa.py --baixar-banco` antes). Só o dinheiro do dia entra na conta do ciclo;
VR e VA aparecem à parte. As contas ficam em funções puras (`resumo_ciclo`) para testar sem HTML.
"""
from __future__ import annotations

import html
import os
import sys
import webbrowser
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from . import engine as e
from .app import Financas
from .config import carregar
from .db import DB
from . import insights as ins

BASE = Path(__file__).resolve().parent.parent
DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
GRANDE = 100.0   # gasto que entra na lista "fora do normal"


@dataclass
class Resumo:
    inicio: date
    fim: date
    livre: float                 # o que havia para gastar no ciclo (já com bônus e descontos)
    gasto: float
    por_dia: dict                # date -> gasto do dia
    cota: dict                   # date -> quanto o plano dava ao dia (peso da semana)
    categorias: list             # [(categoria, total, n)] do maior para o menor
    grandes: list                # [(data, valor, descrição, categoria)]
    vr: float = 0.0
    va: float = 0.0
    parcial: bool = False
    extras: float = 0.0          # bônus que entraram no ciclo (férias, reembolso, /renda ... bonus)
    conclusoes: list = field(default_factory=list)
    itens: list = field(default_factory=list)    # [(data, valor, descrição, categoria)] do dinheiro do dia
    leituras: list = field(default_factory=list)  # insights (título, texto, tom)

    @property
    def resultado(self) -> float:
        return self.livre - self.gasto

    @property
    def dias(self) -> list[date]:
        return sorted(self.cota)

    def fds(self) -> tuple[float, float]:
        """(gasto de sexta a domingo, gasto de segunda a quinta)."""
        f = sum(v for d, v in self.por_dia.items() if d.weekday() >= 4)
        return f, self.gasto - f

    def dias_estourados(self) -> list[date]:
        return [d for d in self.dias if self.por_dia.get(d, 0) > self.cota[d] + 0.01]


def resumo_ciclo(cfg: e.Config, inicio: date, fim: date, livre: float, gastos: list[tuple],
                 parcial: bool = False) -> Resumo:
    """gastos: (data, valor, descrição, categoria, carteira, fundo). Carteira 0 = dia, 1 = VR, 2 = VA."""
    dias = [inicio + timedelta(days=i) for i in range((fim - inicio).days + 1)]
    pesos = {d: cfg.peso(d) for d in dias}
    soma = sum(pesos.values()) or 1
    cota = {d: livre * p / soma for d, p in pesos.items()}
    por_dia: dict = defaultdict(float)
    cats: dict = defaultdict(lambda: [0.0, 0])
    grandes, itens, vr, va = [], [], 0.0, 0.0
    for d, v, desc, cat, cart, fundo in gastos:
        if not (inicio <= d <= fim):
            continue
        if cart == 1:
            vr += v
            continue
        if cart == 2:
            va += v
            continue
        if cart != 0 or fundo:
            continue
        por_dia[d] += v
        itens.append((d, v, desc, cat))
        cats[cat][0] += v
        cats[cat][1] += 1
        if v >= GRANDE:
            grandes.append((d, v, desc, cat))
    categorias = sorted(((c, round(t, 2), n) for c, (t, n) in cats.items()), key=lambda x: -x[1])
    r = Resumo(inicio, fim, round(livre, 2), round(sum(por_dia.values()), 2), dict(por_dia), cota,
               categorias, sorted(grandes, key=lambda x: -x[1]), round(vr, 2), round(va, 2), parcial)
    r.itens = itens
    r.conclusoes = conclusoes(r)
    return r


def conclusoes(r: Resumo, anterior: Resumo | None = None) -> list[str]:
    """Frases curtas, só com o que os números sustentam."""
    out = []
    if r.gasto <= 0:
        return ["Sem gastos registrados neste ciclo."]
    if abs(r.resultado) < 0.5:
        out.append("O ciclo fechou no zero.")
    else:
        sinal = "sobrou" if r.resultado >= 0 else "passou"
        out.append(f"O ciclo {sinal} {e.brl(abs(r.resultado))} ({abs(r.resultado) / r.livre:.0%} do que havia para gastar).")
    if r.extras >= 1:
        sem = r.resultado - r.extras
        out.append(f"Entraram {e.brl(r.extras)} de extra no ciclo (férias, reembolsos). Sem eles, teria "
                   + (f"passado {e.brl(-sem)}." if sem < 0 else f"sobrado {e.brl(sem)}."))
    if r.categorias:
        c, t, n = r.categorias[0]
        out.append(f"{c} foi o maior peso: {e.brl(t)} em {n} gastos ({t / r.gasto:.0%} do total).")
    f, semana = r.fds()
    dias_fds = sum(1 for d in r.dias if d.weekday() >= 4)
    dias_sem = len(r.dias) - dias_fds
    if dias_fds and dias_sem:
        out.append(f"Sexta a domingo: {e.brl(f / dias_fds)} por dia; segunda a quinta: {e.brl(semana / dias_sem)} por dia.")
    est = r.dias_estourados()
    if est:
        excesso = sum(r.por_dia[d] - r.cota[d] for d in est)
        out.append(f"{len(est)} de {len(r.dias)} dias passaram da cota, somando {e.brl(excesso)} acima dela.")
    if r.grandes:
        tg = sum(v for _, v, _, _ in r.grandes)
        out.append(f"{len(r.grandes)} gasto{'s' if len(r.grandes) > 1 else ''} de R$ {GRANDE:.0f} ou mais somaram {e.brl(tg)} "
                   f"({tg / r.gasto:.0%} do ciclo).")
    if anterior and anterior.gasto and not anterior.parcial:
        dif = r.gasto / len(r.dias) - anterior.gasto / len(anterior.dias)
        out.append(f"Por dia, você gastou {e.brl(abs(dif))} {'a mais' if dif > 0 else 'a menos'} que no ciclo anterior.")
    return out


def resumos(fin: Financas, hoje: date, atual: tuple | None = None) -> list[Resumo]:
    """Todos os ciclos fechados, do mais antigo ao mais recente."""
    h = fin.historico(hoje)
    linhas = fin.db.con.execute(
        "SELECT data, valor, descricao, categoria, vr, fundo FROM gastos ORDER BY data").fetchall()
    gastos = [(date.fromisoformat(d), v, desc, cat, cart, fundo) for d, v, desc, cat, cart, fundo in linhas]
    out = []
    primeira = fin.db.primeira_data()
    for c, resultado in h.resultados:
        inicio = max(c.inicio, primeira) if primeira else c.inicio
        aj = fin.db.ajuste(c)
        if aj:
            inicio = aj[0]
        tot = sum(v for d, v, _, _, cart, fundo in gastos if inicio <= d <= c.fim and cart == 0 and not fundo)
        r = resumo_ciclo(fin.cfg, inicio, c.fim, resultado + tot, gastos, parcial=inicio > c.inicio)
        r.extras = fin.db.bonus(c)
        r.conclusoes = conclusoes(r, out[-1] if out else None)
        r.leituras = ins.gerar(r, atual)
        out.append(r)
    return out


# ------------------------------------------------------------------ HTML
def _d(d: date) -> str:
    return d.strftime("%d/%m")


def _grafico_dias(r: Resumo) -> str:
    """Barras do gasto por dia; risco cinza = cota do dia. Dia acima da cota em vermelho (com ▲ no rótulo)."""
    dias = r.dias
    w, h, base, esq = 760, 220, 190, 34
    topo = max([r.por_dia.get(d, 0) for d in dias] + [max(r.cota.values())]) * 1.1 or 1
    passo = (w - esq - 6) / len(dias)
    larg = max(3.0, passo - 2)
    y = lambda v: base - v / topo * (base - 12)
    partes = [f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Gasto por dia contra a cota do dia" class="graf">']
    for frac in (0.5, 1.0):
        v = topo / 1.1 * frac
        partes.append(f'<line x1="{esq}" x2="{w}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grade"/>'
                      f'<text x="{esq - 4}" y="{y(v) + 4:.1f}" class="eixo" text-anchor="end">{v:.0f}</text>')
    for i, d in enumerate(dias):
        x = esq + i * passo + 1
        g, c = r.por_dia.get(d, 0.0), r.cota[d]
        classe = "barra passou" if g > c + 0.01 else "barra"
        dica = f"{DIAS[d.weekday()]} {_d(d)}: gastou {e.brl(g)} · cota {e.brl(c)}"
        if g > 0:
            alto = base - y(g)
            raio = min(4, larg / 2, alto)
            partes.append(f'<path class="{classe}" d="M{x:.1f},{base} V{y(g) + raio:.1f} q0,-{raio:.1f} {raio:.1f},-{raio:.1f} '
                          f'H{x + larg - raio:.1f} q{raio:.1f},0 {raio:.1f},{raio:.1f} V{base} Z"/>')
        partes.append(f'<line class="cota" x1="{x - 1:.1f}" x2="{x + larg + 1:.1f}" y1="{y(c):.1f}" y2="{y(c):.1f}"/>')
        partes.append(f'<rect class="alvo" x="{x - 1:.1f}" y="0" width="{passo:.1f}" height="{base}" data-dica="{html.escape(dica)}"/>')
        if d.weekday() == 0 or i == 0:
            partes.append(f'<text x="{x:.1f}" y="{base + 16}" class="eixo">{_d(d)}</text>')
    partes.append(f'<line x1="{esq}" x2="{w}" y1="{base}" y2="{base}" class="base"/></svg>')
    return "".join(partes)


def _barras_categorias(r: Resumo) -> str:
    if not r.categorias:
        return ""
    topo = r.categorias[0][1] or 1
    linhas = []
    for c, t, n in r.categorias:
        linhas.append(f'<div class="cat" data-dica="{html.escape(c)}: {e.brl(t)} em {n} gastos">'
                      f'<span class="nome">{html.escape(c)}</span>'
                      f'<span class="trilho"><span class="fill" style="width:{t / topo * 100:.1f}%"></span></span>'
                      f'<span class="valor">{e.brl(t)} <small>{t / r.gasto:.0%}</small></span></div>')
    return "".join(linhas)


def _semana(r: Resumo) -> str:
    tot, n = defaultdict(float), defaultdict(int)
    for d in r.dias:
        tot[d.weekday()] += r.por_dia.get(d, 0.0)
        n[d.weekday()] += 1
    medias = [tot[i] / n[i] if n[i] else 0 for i in range(7)]
    topo = max(medias) or 1
    cel = "".join(f'<div class="dsem" data-dica="{DIAS[i]}: média {e.brl(m)} por dia ({n[i]} dias)">'
                  f'<span class="col"><span class="fill" style="height:{m / topo * 100:.0f}%"></span></span>'
                  f'<b>{e.brl(m).replace("R$ ", "")}</b><small>{DIAS[i]}</small></div>' for i, m in enumerate(medias))
    return f'<div class="semana">{cel}</div>'


def _tabela_dias(r: Resumo) -> str:
    linhas = "".join(f"<tr><td>{DIAS[d.weekday()]} {_d(d)}</td><td>{e.brl(r.por_dia.get(d, 0))}</td>"
                     f"<td>{e.brl(r.cota[d])}</td></tr>" for d in r.dias)
    return (f'<details><summary>Ver em tabela</summary><table><tr><th>Dia</th><th>Gastou</th><th>Cota</th></tr>'
            f'{linhas}</table></details>')


def _ciclo_html(r: Resumo, destaque: bool) -> str:
    cor = "bom" if r.resultado >= 0 else "ruim"
    icone = "✅" if r.resultado >= 0 else "⚠️"
    f, s = r.fds()
    grandes = "".join(f"<li>{_d(d)} · <b>{e.brl(v)}</b> · {html.escape(desc[:48])} <small>({html.escape(c)})</small></li>"
                      for d, v, desc, c in r.grandes) or "<li>Nenhum.</li>"
    concl = "".join(f"<li>{html.escape(x)}</li>" for x in r.conclusoes)
    cartoes = "".join(f'<div class="ins {tom}"><b>{html.escape(t)}</b><p>{html.escape(x)}</p></div>'
                      for t, x, tom in r.leituras)
    parcial = " <small>(parcial: o controle começou no meio)</small>" if r.parcial else ""
    corpo = f"""
      <div class="tiles">
        <div class="tile"><small>Para gastar{' (com ' + e.brl(r.extras) + ' de extra)' if r.extras >= 1 else ''}</small><b>{e.brl(r.livre)}</b></div>
        <div class="tile"><small>Gastou (dinheiro do dia)</small><b>{e.brl(r.gasto)}</b></div>
        <div class="tile {cor}"><small>Resultado</small><b>{icone} {'+' if r.resultado >= 0 else '−'}{e.brl(abs(r.resultado))}</b></div>
        <div class="tile"><small>Por dia, em média</small><b>{e.brl(r.gasto / len(r.dias))}</b></div>
      </div>
      <h3>O que esse ciclo diz</h3><div class="insights">{cartoes}</div>
      <details><summary>Números soltos</summary><ul class="concl">{concl}</ul></details>
      <h3>Dia a dia</h3>
      <p class="leg"><span class="sw barra-sw"></span> gasto do dia <span class="sw passou-sw"></span> passou da cota
         <span class="sw cota-sw"></span> cota do dia</p>
      {_grafico_dias(r)}{_tabela_dias(r)}
      <h3>Em quê</h3><div class="cats">{_barras_categorias(r)}</div>
      <h3>Que dia da semana pesa</h3>{_semana(r)}
      <p class="nota">Sexta a domingo: {e.brl(f)} ({f / r.gasto:.0%} do ciclo) · segunda a quinta: {e.brl(s)}.</p>
      <h3>Fora do normal (R$ {GRANDE:.0f} ou mais)</h3><ul class="grandes">{grandes}</ul>
      <p class="nota">À parte, nas carteiras: VR {e.brl(r.vr)} · VA {e.brl(r.va)}.</p>"""
    titulo = f"{_d(r.inicio)} → {_d(r.fim)}/{r.fim.year}{parcial}"
    if destaque:
        return f'<section class="ciclo"><h2>Ciclo {titulo}</h2>{corpo}</section>'
    return f'<details class="ciclo antigo"><summary>Ciclo {titulo} · {icone} {e.brl(r.resultado)}</summary>{corpo}</details>'


def _comparativo(rs: list[Resumo]) -> str:
    if len(rs) < 2:
        return ""
    linhas = "".join(
        f"<tr><td>{_d(r.inicio)}→{_d(r.fim)}{' *' if r.parcial else ''}</td><td>{e.brl(r.livre)}</td>"
        f"<td>{e.brl(r.gasto)}</td><td>{e.brl(r.gasto / len(r.dias))}</td>"
        f"<td class=\"{'bom' if r.resultado >= 0 else 'ruim'}\">{'+' if r.resultado >= 0 else '−'}{e.brl(abs(r.resultado))}</td>"
        f"<td>{html.escape(r.categorias[0][0]) if r.categorias else '-'}</td></tr>" for r in reversed(rs))
    return (f'<section><h2>Lado a lado</h2><table class="comp"><tr><th>Ciclo</th><th>Para gastar</th><th>Gastou</th>'
            f'<th>Por dia</th><th>Resultado</th><th>Maior peso</th></tr>{linhas}</table>'
            f'<p class="nota">* ciclo parcial.</p></section>')


CSS = """
:root{--bg:#fcfcfb;--ink:#1b1b1a;--ink2:#5c5c58;--muted:#8a8a85;--line:#e6e5e1;--card:#ffffff;
 --serie:#2a78d6;--passou:#d03b3b;--cota:#5c5c58;--bom:#006300;--ruim:#b42323}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#1a1a19;--ink:#ecebe7;--ink2:#b5b4ae;
 --muted:#8a8a85;--line:#33332f;--card:#232321;--serie:#3987e5;--passou:#e25b5b;--cota:#b5b4ae;--bom:#0ca30c;--ruim:#e25b5b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:820px;margin:0 auto;padding:24px 16px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:19px;margin:28px 0 12px}
h3{font-size:15px;margin:22px 0 8px;color:var(--ink2)}small{color:var(--muted)}.sub{color:var(--ink2);margin:0 0 8px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.tile b{display:block;font-size:20px;font-variant-numeric:tabular-nums}.tile.bom b{color:var(--bom)}.tile.ruim b{color:var(--ruim)}
.insights{display:grid;gap:10px}.ins{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--muted);border-radius:8px;padding:10px 14px}.ins p{margin:4px 0 0;color:var(--ink2)}.ins.atencao{border-left-color:var(--passou)}.ins.bom{border-left-color:var(--bom)}.concl{padding-left:18px}.concl li{margin:4px 0}
.graf{width:100%;height:auto;display:block}.grade{stroke:var(--line)}.base{stroke:var(--muted)}
.eixo{font-size:11px;fill:var(--muted)}.barra{fill:var(--serie)}.passou{fill:var(--passou)}
.cota{stroke:var(--cota);stroke-width:2}.alvo{fill:transparent}.alvo:hover{fill:var(--line);opacity:.5}
.leg{font-size:13px;color:var(--ink2)}.sw{display:inline-block;width:12px;height:12px;border-radius:3px;margin:0 4px 0 10px;vertical-align:-1px}
.barra-sw{background:var(--serie)}.passou-sw{background:var(--passou)}.cota-sw{height:2px;background:var(--cota);vertical-align:3px}
.cat{display:grid;grid-template-columns:110px 1fr 120px;gap:8px;align-items:center;margin:5px 0}
.trilho{height:14px;background:var(--line);border-radius:4px;overflow:hidden}.fill{display:block;height:100%;background:var(--serie);border-radius:0 4px 4px 0}
.valor{text-align:right;font-variant-numeric:tabular-nums}
.semana{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;text-align:center}
.dsem .col{display:flex;align-items:flex-end;height:90px;background:var(--line);border-radius:4px;overflow:hidden}
.dsem .col .fill{width:100%;border-radius:4px 4px 0 0}.dsem b{display:block;font-size:13px;font-variant-numeric:tabular-nums}
.nota{color:var(--ink2);font-size:13px}.grandes{padding-left:18px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:14px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line)}td.bom{color:var(--bom)}td.ruim{color:var(--ruim)}
details summary{cursor:pointer;color:var(--ink2);margin:8px 0}.ciclo.antigo{border-top:1px solid var(--line);padding-top:8px}
.comp{overflow-x:auto;display:block}
#dica{position:fixed;pointer-events:none;background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:8px;
 padding:6px 9px;font-size:13px;box-shadow:0 2px 8px rgba(0,0,0,.15);display:none;z-index:9}
@media (max-width:520px){.cat{grid-template-columns:80px 1fr 96px}.dsem b{font-size:11px}}
"""

JS = """
const dica=document.getElementById('dica');
document.addEventListener('mousemove',ev=>{const t=ev.target.closest('[data-dica]');
 if(!t){dica.style.display='none';return}dica.textContent=t.dataset.dica;dica.style.display='block';
 const x=Math.min(ev.clientX+12,innerWidth-dica.offsetWidth-8);dica.style.left=x+'px';dica.style.top=(ev.clientY+14)+'px'});
"""


def gerar(rs: list[Resumo], hoje: date) -> str:
    if not rs:
        corpo = "<p>Nenhum ciclo fechado ainda.</p>"
    else:
        corpo = _ciclo_html(rs[-1], True) + _comparativo(rs) + "".join(_ciclo_html(r, False) for r in reversed(rs[:-1]))
    return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>Balanço dos ciclos</title>'
            f'<style>{CSS}</style></head><body><main><h1>Balanço dos ciclos</h1>'
            f'<p class="sub">Só o dinheiro do dia (VR e VA à parte). Gerado em {_d(hoje)}/{hoje.year}.</p>'
            f'{corpo}</main><div id="dica"></div><script>{JS}</script></body></html>')


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cfg, ex = carregar(os.environ.get("FINANCAS_CONFIG") or BASE / "config.toml")
    db = DB(os.environ.get("FINANCAS_DB") or BASE / "financas.db")
    fin = Financas(cfg, ex, db)
    hoje = date.today()
    p = fin.historico(hoje).plano
    rs = resumos(fin, hoje, (p.livre, len(p.dias())))
    pasta = BASE / "balancos"
    pasta.mkdir(exist_ok=True)
    saida = pasta / "ultimo.html"
    saida.write_text(gerar(rs, hoje), encoding="utf-8")
    for r in rs:
        print(f"{_d(r.inicio)}→{_d(r.fim)}: livre {r.livre:.2f} gasto {r.gasto:.2f} resultado {r.resultado:.2f}")
        for t, x, _ in r.leituras:
            print("  -", t + ":", x)
    print("gravado:", saida)
    if "--abrir" in sys.argv:
        webbrowser.open(saida.as_uri())


if __name__ == "__main__":
    main()
