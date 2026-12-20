"""Leituras do ciclo que levam a uma decisão (usadas pelo balanço). Funções puras sobre `Resumo`.

Cada insight: (título curto, texto, tom) com tom em "bom" | "atencao" | "neutro".
Separa o dia a dia (hábito) do que é pontual (viagem, imprevisto, compra grande), porque misturar os dois
esconde a pergunta que importa: o valor do dia é realista para o meu jeito de viver?
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from . import engine as e

PONTUAIS = ("Viagem", "Imprevisto")
PONTUAL_MIN = 250.0          # compra grande de uma vez (estoque, conserto): não é o dia a dia
SOCIAL = ("Rolê", "Restaurante", "Delivery")


_RUIDO = re.compile(r"^(pagamento de pix qr code|pix enviado|pg \*|mp \*?|dl ?\*|ifd\*)\s*", re.I)


def limpo(desc: str, n: int = 24) -> str:
    """'Pagamento de Pix QR Code BUS SERVICOS' → 'BUS SERVICOS' (curto, para caber numa frase)."""
    return _RUIDO.sub("", desc).strip()[:n].strip()


def pontual(valor: float, categoria: str) -> bool:
    return categoria in PONTUAIS or valor >= PONTUAL_MIN


def fins_de_semana(r) -> list[tuple[date, float, float, list]]:
    """[(sexta, gasto sex–dom, cota sex–dom, itens)] de cada fim de semana inteiro ou parcial do ciclo."""
    grupos: dict = defaultdict(lambda: [0.0, 0.0, []])
    for d in r.dias:
        if d.weekday() >= 4:
            sexta = d - timedelta(days=d.weekday() - 4)
            grupos[sexta][0] += r.por_dia.get(d, 0.0)
            grupos[sexta][1] += r.cota[d]
    for d, v, desc, cat in r.itens:
        if d.weekday() >= 4:
            grupos[d - timedelta(days=d.weekday() - 4)][2].append((d, v, desc, cat))
    return [(s, g, c, sorted(it, key=lambda x: -x[1])) for s, (g, c, it) in sorted(grupos.items())]


def descarrilou(r, escala: float = 1.0) -> date | None:
    """Primeiro dia em que o gasto acumulado passou do planejado acumulado e não voltou mais para baixo.
    `escala` < 1 tira os extras do plano (base = só o salário)."""
    gasto = plano = 0.0
    desde = None
    for d in r.dias:
        gasto += r.por_dia.get(d, 0.0)
        plano += r.cota[d] * escala
        if gasto > plano + 0.01:
            desde = desde or d
        else:
            desde = None
    return desde


def gerar(r, atual: tuple[float, int] | None = None) -> list[tuple[str, str, str]]:
    """`atual` = (livre do ciclo em andamento, dias dele): projeta o ciclo atual no ritmo deste."""
    if r.gasto <= 0:
        return [("Sem dados", "Nenhum gasto registrado neste ciclo.", "neutro")]
    out = []
    n = len(r.dias)
    base = r.livre - r.extras                       # o que o salário dava, sem os extras
    habito = sum(v for _, v, _, c in r.itens if not pontual(v, c))
    pont = r.gasto - habito
    sem_extras = base - r.gasto

    # 1. Veredito sem maquiagem
    if r.extras >= 1:
        txt = (f"Fechou em {e.brl(r.resultado)} porque entraram {e.brl(r.extras)} de extra. "
               f"Só com o salário, {'faltariam' if sem_extras < 0 else 'sobrariam'} {e.brl(abs(sem_extras))} "
               f"({abs(sem_extras) / base:.0%} {'acima' if sem_extras < 0 else 'abaixo'} do que havia).")
        out.append(("O resultado real", txt, "atencao" if sem_extras < 0 else "bom"))
    else:
        out.append(("O resultado", f"{'Sobrou' if r.resultado >= 0 else 'Passou'} {e.brl(abs(r.resultado))} "
                    f"({abs(r.resultado) / r.livre:.0%}).", "bom" if r.resultado >= 0 else "atencao"))

    # 2. O valor do dia é realista?
    por_dia_plano = base / n
    por_dia_habito = habito / n
    folga = por_dia_plano - por_dia_habito
    txt = (f"Tirando o pontual ({e.brl(pont)}: viagem, imprevisto e compras de R$ {PONTUAL_MIN:.0f}+), "
           f"o dia a dia custou {e.brl(por_dia_habito)} por dia. O salário dava {e.brl(por_dia_plano)}. ")
    if abs(folga) < 3:
        txt += ("Empatado: o hábito cabe certinho no valor do dia, mas não sobra nada para os pontuais. "
                f"Todo pontual ({e.brl(pont)} neste ciclo) vira estouro se não tiver um dinheiro separado para ele.")
        tom = "atencao" if pont > 0 else "bom"
    elif folga >= 0:
        txt += (f"O hábito cabe, com {e.brl(folga)} por dia de folga ({e.brl(folga * n)} no ciclo) para os pontuais. "
                + ("Os pontuais foram maiores que essa folga: é aí que o ciclo estourou." if pont > folga * n else ""))
        tom = "bom" if pont <= folga * n else "atencao"
    else:
        txt += f"O hábito sozinho já passa {e.brl(-folga)} por dia: o valor do dia não cobre o seu jeito de viver hoje."
        tom = "atencao"
    out.append(("O dia a dia cabe no salário?", txt, tom))

    # 3. Fins de semana
    fds = fins_de_semana(r)
    if fds:
        piores = sorted(fds, key=lambda x: -(x[1] - x[2]))
        medio = sum(g for _, g, _, _ in fds) / len(fds)
        s, g, c, itens = piores[0]
        top = ", ".join(f"{limpo(desc)} {e.brl(v)}" for _, v, desc, _ in itens[:3])
        estouro_fds = sum(max(0.0, g2 - c2) for _, g2, c2, _ in fds)
        txt = (f"Fim de semana médio: {e.brl(medio)}. O pior foi o de {s.strftime('%d/%m')}: {e.brl(g)} "
               f"contra {e.brl(c)} de cota ({top}). ")
        est_total = sum(max(0.0, r.por_dia.get(d, 0) - r.cota[d]) for d in r.dias)
        if est_total > 0:
            txt += f"Os fins de semana responderam por {estouro_fds / est_total:.0%} de tudo o que passou da cota."
        out.append(("Onde o dinheiro escorre", txt, "atencao" if g > c else "neutro"))

    # 4. Quando descarrilou
    d0 = descarrilou(r, base / r.livre if r.livre else 1.0)
    if d0:
        dia_n = (d0 - r.inicio).days + 1
        out.append(("Quando saiu do trilho",
                    f"A partir de {d0.strftime('%d/%m')} (dia {dia_n} de {n}) o gasto acumulado ficou acima do plano "
                    "e não voltou mais. Depois desse ponto, cada dia já começava devendo.",
                    "atencao" if dia_n <= n * 0.6 else "neutro"))
    else:
        out.append(("Trilho", "Só com o salário, o gasto acumulado terminou dentro do plano.", "bom"))

    # 5. A alavanca: quanto mudar para fechar só com o salário
    social = sum(v for _, v, _, c in r.itens if c in SOCIAL and not pontual(v, c))
    if sem_extras < 0 and social > 0 and fds:
        corte = -sem_extras
        n_fds = len(fds)
        if pont >= 0.7 * corte:
            maiores = sorted((x for x in r.itens if pontual(x[1], x[3])), key=lambda x: -x[1])[:4]
            lista = ", ".join(f"{limpo(desc)} {e.brl(v)}" for _, v, desc, _ in maiores)
            txt = (f"O estouro ({e.brl(corte)}) veio quase todo dos pontuais ({e.brl(pont)}: {lista}). "
                   "Cortar rolê não resolve isso: a saída é decidir os pontuais antes (de onde sai a viagem, "
                   "a compra grande) e pagar com o extra ou o cofre, não com o valor do dia.")
        elif corte <= social:
            txt = (f"Rolê, restaurante e delivery somaram {e.brl(social)} ({e.brl(social / n_fds)} por semana). "
                   f"Para fechar só com o salário, bastaria {e.brl(corte / n_fds)} a menos por semana "
                   f"({corte / social:.0%} desse grupo), sem mexer no resto.")
        else:
            txt = (f"Mesmo zerando rolê, restaurante e delivery ({e.brl(social)}) faltariam {e.brl(corte - social)}: "
                   "o estouro veio dos pontuais. A saída é planejar os pontuais (viagem, compras grandes) "
                   "antes, com o extra ou o cofre, e não no valor do dia.")
        out.append(("A alavanca", txt, "neutro"))

    # 6. Este ciclo, se repetir o ritmo
    if atual:
        livre_atual, dias_atual = atual
        proj = livre_atual - por_dia_habito * dias_atual
        txt = (f"No ritmo do dia a dia deste ciclo ({e.brl(por_dia_habito)} por dia), o ciclo atual "
               f"({dias_atual} dias, {e.brl(livre_atual)}) fecharia em {'+' if proj >= 0 else '−'}{e.brl(abs(proj))}, "
               "antes de qualquer pontual.")
        if proj > 0:
            txt += " É o espaço que você tem para os gastos pontuais que vierem."
        out.append(("Daqui pra frente", txt, "bom" if proj >= 0 else "atencao"))
    return out
