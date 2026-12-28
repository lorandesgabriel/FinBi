"""Núcleo de cálculo: ciclos, valor diário com pesos, saldo acumulado.

Funções puras, sem banco e sem Telegram, para facilitar teste.
"""
from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta

DIAS_SEMANA = ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]


# ---------------------------------------------------------------- ciclos

FERIADOS_FIXOS = {(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)}


def feriados_moveis(ano: int) -> set[date]:
    """Dias sem banco que mudam de data: Carnaval (seg e ter), Sexta-Feira Santa e Corpus Christi."""
    a, b, c = ano % 19, ano // 100, ano % 100          # Páscoa (algoritmo gregoriano anônimo)
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    l = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes, dia = divmod(h + l - 7 * m + 114, 31)
    pascoa = date(ano, mes, dia + 1)
    return {pascoa + timedelta(days=n) for n in (-48, -47, -2, 60)}


def dia_pagamento(ano: int, mes: int, dia: int) -> date:
    """Dia nominal do pagamento, antecipado para o dia útil anterior (fim de semana/feriado)."""
    d = date(ano, mes, min(dia, monthrange(ano, mes)[1]))  # dia 31 em mês curto = último dia do mês
    moveis = feriados_moveis(ano)
    while d.weekday() >= 5 or (d.month, d.day) in FERIADOS_FIXOS or d in moveis:
        d -= timedelta(days=1)
    return d


def _mes_seguinte(ano: int, mes: int) -> tuple[int, int]:
    return (ano + 1, 1) if mes == 12 else (ano, mes + 1)


def _mes_anterior(ano: int, mes: int) -> tuple[int, int]:
    return (ano - 1, 12) if mes == 1 else (ano, mes - 1)


@dataclass(frozen=True)
class Ciclo:
    chave: tuple[int, int]  # (ano, mês) do pagamento que abre o ciclo
    inicio: date
    fim: date  # inclusivo

    @property
    def indice(self) -> int:
        return self.chave[0] * 12 + self.chave[1]

    def dias(self) -> list[date]:
        n = (self.fim - self.inicio).days + 1
        return [self.inicio + timedelta(days=i) for i in range(n)]


def ciclo_de(d: date, dia_pag: int) -> Ciclo:
    ano, mes = d.year, d.month
    if d >= dia_pagamento(*_mes_seguinte(ano, mes), dia_pag):   # pagamento do dia 1 antecipado para o mês anterior
        ano, mes = _mes_seguinte(ano, mes)
    inicio = dia_pagamento(ano, mes, dia_pag)
    if d < inicio:
        ano, mes = _mes_anterior(ano, mes)
        inicio = dia_pagamento(ano, mes, dia_pag)
    prox = dia_pagamento(*_mes_seguinte(ano, mes), dia_pag)
    return Ciclo((ano, mes), inicio, prox - timedelta(days=1))


def ciclo_seguinte(c: Ciclo, dia_pag: int) -> Ciclo:
    return ciclo_de(c.fim + timedelta(days=1), dia_pag)


# ---------------------------------------------------------------- parcelas

@dataclass(frozen=True)
class Parcela:
    descricao: str
    valor: float
    restantes: int  # contando a partir do ciclo de `desde`
    desde: date
    cartao: str = ""

    def ativa_em(self, c: Ciclo, dia_pag: int) -> bool:
        offset = c.indice - ciclo_de(self.desde, dia_pag).indice
        return 0 <= offset < self.restantes


# ---------------------------------------------------------------- segurança

@dataclass(frozen=True)
class Seguranca:
    custo_mensal: float          # custo de vida desempregado
    fgts: float
    multa_fgts: float = 0.4
    seguro_parcela: float = 0.0
    seguro_parcelas: tuple[int, int] = (3, 5)
    metas_meses: tuple[int, ...] = (9, 12)


def pista(seg: Seguranca, reserva: float) -> tuple[float, float, float]:
    """Meses de pista: (só com a reserva, demissão c/ mín. de seguro, demissão c/ máx.)."""
    rescisao = seg.fgts * (1 + seg.multa_fgts)
    lo, hi = seg.seguro_parcelas
    return (reserva / seg.custo_mensal,
            (reserva + rescisao + lo * seg.seguro_parcela) / seg.custo_mensal,
            (reserva + rescisao + hi * seg.seguro_parcela) / seg.custo_mensal)


# ---------------------------------------------------------------- plano

@dataclass(frozen=True)
class Antes:
    """Números que valiam nos ciclos que começaram antes de `ate`. Sem isso, mudar salário, contas ou poupança
    refaz os ciclos já fechados e cobra um estouro que não existiu."""
    ate: date
    renda: float
    poupanca: float
    fixos: dict[str, float]


@dataclass
class Config:
    dia_pagamento: int
    renda: float
    fixos: dict[str, float]
    pesos: dict[str, float]
    poupanca: float = 0.0
    parcelas: list[Parcela] = field(default_factory=list)
    renda_antes: float = 0.0           # renda dos ciclos anteriores a renda_desde (reajuste de salário)
    renda_desde: date | None = None
    carrego: float = 1.0   # fatia da sobra de cada semana (seg–dom) que segue para a próxima; o resto fica "a alocar"

    # Fixo que mudou com data: (desde, nome, valor antes). Ciclos que começam antes de `desde` usam o valor
    # antigo; sem isso, mudar o config refaz os ciclos já fechados (e o arrocho que saiu deles).
    fixos_mudancas: list[tuple[date, str, float]] = field(default_factory=list)
    antes: list[Antes] = field(default_factory=list)   # gravado pelo instalador ao mudar os números

    def antes_em(self, c: Ciclo) -> Antes | None:
        return min((a for a in self.antes if c.inicio < a.ate), key=lambda a: a.ate, default=None)

    def poupanca_em(self, c: Ciclo) -> float:
        a = self.antes_em(c)
        return a.poupanca if a else self.poupanca

    @property
    def total_fixos(self) -> float:
        return sum(self.fixos.values())

    def fixos_em(self, c: Ciclo) -> dict[str, float]:
        a = self.antes_em(c)
        f = dict(a.fixos if a else self.fixos)
        for desde, nome, antes in self.fixos_mudancas:
            if c.inicio < desde:
                f[nome] = antes
        return f

    def total_fixos_em(self, c: Ciclo) -> float:
        return sum(self.fixos_em(c).values())

    # Faixas de datas divididas por igual: cada dia recebe a média dos pesos da faixa
    # (o total do ciclo não muda, então dias passados e semanas fechadas ficam iguais).
    iguais: list[tuple[date, date]] = field(default_factory=list)

    def _peso_semana(self, d: date) -> float:
        return self.pesos[DIAS_SEMANA[d.weekday()]]

    def peso(self, d: date) -> float:
        for a, b in self.iguais:
            if a <= d <= b:
                n = (b - a).days + 1
                return sum(self._peso_semana(a + timedelta(days=i)) for i in range(n)) / n
        return self._peso_semana(d)


@dataclass
class Plano:
    """Orçamento variável de um ciclo (ou do pedaço que resta dele)."""
    ciclo: Ciclo
    inicio: date  # = ciclo.inicio, ou data do ajuste em início parcial
    livre: float
    parcelas: float
    bonus: float
    parcial: bool
    arrocho: float = 0.0      # devolução de ciclos anteriores que fecharam negativos
    imprevisto: float = 0.0   # aporte do ciclo no Fundo de Imprevistos
    extras: dict = field(default_factory=dict)  # dia -> R$ liberados por /alocar (somam à cota do dia)
    liberado: float = 0.0  # total das liberações que já valem hoje
    renda: float = 0.0        # renda usada neste ciclo (a do config ou o salário que caiu na conta)

    def dias(self) -> list[date]:
        return [d for d in self.ciclo.dias() if d >= self.inicio]


def montar_plano(cfg: Config, c: Ciclo, *, bonus: float = 0.0,
                 ajuste: tuple[date, float] | None = None,
                 arrocho: float = 0.0, imprevisto: float = 0.0, renda: float | None = None) -> Plano:
    """`ajuste` = (data, livre restante) para quem começa no meio do ciclo."""
    parcelas = sum(p.valor for p in cfg.parcelas if p.ativa_em(c, cfg.dia_pagamento))
    renda = cfg.renda if renda is None else renda
    deducoes = arrocho + imprevisto
    if ajuste:
        inicio, livre = ajuste
        return Plano(c, inicio, livre + bonus - deducoes, parcelas, bonus, True, arrocho, imprevisto, renda=renda)
    livre = renda - cfg.total_fixos_em(c) - parcelas - cfg.poupanca_em(c) + bonus - deducoes
    return Plano(c, c.inicio, livre, parcelas, bonus, False, arrocho, imprevisto, renda=renda)


def arrocho_de(resultados: list[float], n: int = 3) -> float:
    """Cada ciclo que fechou negativo é devolvido em n partes iguais nos n ciclos seguintes.
    `resultados`: saldo final dos ciclos anteriores, do mais antigo ao mais recente."""
    return sum(-r / n for r in resultados[-n:] if r < 0)


def progresso(cfg: Config, plano: Plano, s: "Situacao") -> tuple[float, float]:
    """(fração do livre já gasta, fração do livre que o plano previa até hoje inclusive)."""
    dias = plano.dias()
    total_w = sum(cfg.peso(d) for d in dias)
    previsto = sum(cfg.peso(d) for d in dias if d <= s.hoje) / total_w
    usado = s.gasto_ciclo / plano.livre if plano.livre > 0 else 1.0
    return usado, previsto


def alerta_precoce(cfg: Config, plano: Plano, s: "Situacao", folga: float = 0.15) -> bool:
    usado, previsto = progresso(cfg, plano, s)
    return usado > previsto + folga


def cota(cfg: Config, plano: Plano, d: date) -> float:
    """Parte do livre que pertence ao dia d."""
    total = sum(cfg.peso(x) for x in plano.dias())
    return plano.livre * cfg.peso(d) / total + plano.extras.get(d, 0.0)


@dataclass
class SemanaFechada:
    inicio: date          # segunda-feira
    orcamento: float      # soma das cotas dos dias da semana dentro do ciclo
    gasto: float
    entrada: float        # carrego que veio da semana anterior
    saldo: float          # entrada + orcamento − gasto
    carrego: float        # parte que segue para a próxima semana (sobra × cfg.carrego; déficit segue inteiro)
    alocar: float         # parte da sobra que vira "a alocar"


def semanas_fechadas(cfg: Config, plano: Plano, gastos: dict[date, float], hoje: date) -> list[SemanaFechada]:
    """Semanas seg–dom do ciclo que terminam antes da semana de `hoje`. A sobra de cada semana
    se divide: `cfg.carrego` segue para a próxima, o resto fica "a alocar" (você decide depois).
    Déficit segue inteiro. Com carrego = 1 não sobra nada a alocar (modelo antigo)."""
    inicio_hoje = hoje - timedelta(days=hoje.weekday())
    por_semana: dict[date, list[date]] = {}
    for d in plano.dias():
        if d < inicio_hoje:
            por_semana.setdefault(d - timedelta(days=d.weekday()), []).append(d)
    out, carrego = [], 0.0
    for ini in sorted(por_semana):
        dias = por_semana[ini]
        orc = sum(cota(cfg, plano, d) for d in dias)
        gasto = sum(gastos.get(d, 0.0) for d in dias)
        saldo = carrego + orc - gasto
        seguir = saldo * cfg.carrego if saldo > 0 else saldo
        out.append(SemanaFechada(ini, orc, gasto, carrego, saldo, seguir, max(saldo - seguir, 0.0)))
        carrego = seguir
    return out


@dataclass
class Situacao:
    hoje: date
    cota_hoje: float
    acumulado_ontem: float   # sobra (+) ou estouro (−) que segue até hoje (carrego + semana atual)
    gasto_hoje: float
    disponivel: float        # visão principal: cota + acumulado − gasto de hoje
    redistribuido: float     # visão secundária
    gasto_ciclo: float
    restante_ciclo: float
    dias_restantes: int      # incluindo hoje
    a_alocar: float = 0.0    # sobra das semanas fechadas que saiu do valor do dia (já está em restante_ciclo)


def situacao(cfg: Config, plano: Plano, gastos: dict[date, float], hoje: date) -> Situacao:
    """`gastos`: gasto variável por dia dentro do ciclo."""
    dias = plano.dias()
    gastos = {d: v for d, v in gastos.items() if d >= plano.inicio}
    antes = [d for d in dias if d < hoje]
    resto = [d for d in dias if d >= hoje]

    fechadas = semanas_fechadas(cfg, plano, gastos, hoje)
    carrego = fechadas[-1].carrego if fechadas else 0.0
    a_alocar = sum(w.alocar for w in fechadas)
    inicio_sem = hoje - timedelta(days=hoje.weekday())
    da_semana = [d for d in antes if d >= inicio_sem]
    acumulado = carrego + sum(cota(cfg, plano, d) for d in da_semana) - sum(gastos.get(d, 0.0) for d in da_semana)
    # Gasto que chegou atrasado encolheu uma sobra já liberada: o que foi liberado a mais sai daqui,
    # senão a soma dos dias passaria do que resta no ciclo.
    if (demais := plano.liberado - a_alocar) > 0.01:
        acumulado -= demais

    gasto_ate_ontem = sum(v for d, v in gastos.items() if d < hoje)
    gasto_hoje = gastos.get(hoje, 0.0)
    c_hoje = cota(cfg, plano, hoje)

    peso_resto = sum(cfg.peso(d) for d in resto)
    base = plano.livre - gasto_ate_ontem - a_alocar
    redistribuido = base * cfg.peso(hoje) / peso_resto - gasto_hoje

    gasto_ciclo = gasto_ate_ontem + gasto_hoje
    if any(a <= hoje <= b for a, b in cfg.iguais):
        # Faixa "por igual": o dia vale o que resta do ciclo ÷ dias que faltam (o estouro de antes
        # já está dividido; não fica acumulando até o fim da semana).
        # Só fica fora a sobra "a alocar" que ainda não foi liberada com /alocar (as liberadas viram extras).
        pendente = max(0.0, a_alocar - sum(plano.extras.values()))
        base_igual = plano.livre - gasto_ate_ontem - pendente
        c_hoje = base_igual * cfg.peso(hoje) / peso_resto
        redistribuido = c_hoje - gasto_hoje
        acumulado = 0.0
    return Situacao(
        hoje=hoje,
        cota_hoje=c_hoje,
        acumulado_ontem=acumulado,
        gasto_hoje=gasto_hoje,
        disponivel=c_hoje + acumulado - gasto_hoje,
        redistribuido=redistribuido,
        gasto_ciclo=gasto_ciclo,
        restante_ciclo=plano.livre - gasto_ciclo,
        dias_restantes=len(resto),
        a_alocar=a_alocar,
    )


def fim_de_semana(cfg: Config, plano: Plano, s: Situacao) -> tuple[float, list[date]]:
    """Quanto você tem para o próximo (ou atual) sex–dom, se seguir o plano até lá."""
    hoje = s.hoje
    wd = hoje.weekday()
    if wd >= 4:  # sex, sáb, dom: estamos no fim de semana
        fds = [hoje + timedelta(days=i) for i in range(0, 7 - wd)]
        fds = [d for d in fds if d <= plano.ciclo.fim]
        valor = s.disponivel + sum(cota(cfg, plano, d) for d in fds[1:])
        return valor, fds
    sexta = hoje + timedelta(days=4 - wd)
    fds = [sexta + timedelta(days=i) for i in range(3)]
    fds = [d for d in fds if d <= plano.ciclo.fim]
    sobra = max(s.disponivel, 0.0)  # sobra de hoje, se você não gastar mais
    valor = sobra + sum(cota(cfg, plano, d) for d in fds)
    return valor, fds


@dataclass
class Estresse:
    """Quanto dá para gastar ALÉM do que já foi gasto hoje, em três degraus, e o custo de cada um."""
    conforto: float      # o disponível de hoje: não machuca ninguém
    moderado: float      # toma emprestado dos dias de amanhã, deixando cada um com `piso` da cota
    teto: float          # o que resta no ciclo: os dias seguintes ficam em zero (só VR/VA)
    dias_futuros: int    # dias depois de hoje no ciclo
    cota_media: float    # cota média desses dias hoje (sem estresse)
    piso: float


def margem_estresse(cfg: Config, plano: Plano, s: Situacao, piso: float = 0.5) -> Estresse:
    futuros = [d for d in plano.dias() if d > s.hoje]
    cotas_fut = sum(cota(cfg, plano, d) for d in futuros)
    conforto = max(s.disponivel, 0.0)
    teto = max(s.restante_ciclo, 0.0)
    moderado = min(max(s.restante_ciclo - piso * cotas_fut, conforto), teto)
    return Estresse(conforto, moderado, teto, len(futuros), cotas_fut / len(futuros) if futuros else 0.0, piso)


def efeito_gasto_extra(s: Situacao, valor: float, dias_futuros: int, arrocho_ciclos: int = 3) -> dict:
    """Se gastar `valor` hoje (além do já gasto): quanto sobra por dia nos próximos dias e, se passar
    do teto do ciclo, quanto vira arrocho (devolvido em `arrocho_ciclos` partes)."""
    restante = s.restante_ciclo - valor
    por_dia = restante / dias_futuros if dias_futuros and restante > 0 else 0.0
    estouro = max(-restante, 0.0)
    return {"restante": restante, "por_dia": por_dia, "estouro": estouro,
            "arrocho_por_ciclo": estouro / arrocho_ciclos if arrocho_ciclos else estouro,
            "arrocho_ciclos": arrocho_ciclos}


# ---------------------------------------------------------------- texto → gasto

CARTOES = {"itau": "itau", "itaú": "itau", "nubank": "nubank", "nu": "nubank"}

CATEGORIAS = {
    "Imprevisto": ["imprevisto", "multa", "conserto", "taxa", "reparo", "emergencia", "emergência"],
    "Viagem": ["passagem", "viagem", "hotel", "airbnb", "hostel", "voo", "rodoviaria", "rodoviária"],
    "Rolê": ["bar", "role", "rolê", "balada", "cerveja", "chopp", "show", "festa", "drink", "bebida",
            "petisco", "petiscos", "cerva", "breja", "chope", "boteco", "pub", "adega",
            "vodka", "gin", "whisky", "vinho", "cachaca", "cachaça", "cachacaria", "tabacaria", "ingresso",
            "ingressos", "sympla", "eventim", "producoes", "produções"],
    "Delivery": ["ifood", "ifd", "99food", "delivery", "rappi", "pizza", "lanche"],
    "Mercado": ["mercado", "supermercado", "minimercado", "feira", "padaria", "hortifruti", "oxxo", "hirota",
                "carrefour", "atacadao", "atacadão", "sacolao", "sacolão", "acougue", "açougue", "agua", "água",
                "mel", "pao", "pão", "paes", "pães", "leite", "fruta", "frutas", "verdura", "carne", "assai", "assaí", "emporio", "empório", "quitanda"],
    "Transporte": ["uber", "uberrides", "99", "taxi", "táxi", "gasolina", "combustivel", "metro", "metrô", "onibus", "ônibus", "estacionamento", "posto", "shell", "ipiranga",
                   "transporte", "cptm", "autopass", "sptrans", "bilhete", "mobi", "trem", "patinete"],
    "Saúde": ["farmacia", "farmácia", "remedio", "remédio", "medico", "médico", "dentista", "drogaria", "drogasil",
              "raia", "panvel", "consulta", "exame"],
    "Casa": ["lavanderia", "tinturaria", "talher", "talheres", "barata", "limpeza", "detergente", "utensilio",
             "utensílio", "lampada", "lâmpada", "cama", "toalha"],
    "Cuidados": ["barbearia", "barbear","barbeiro", "cabelo", "sobrancelha", "sombrancelha", "salao", "salão",
                 "manicure"],
    "Taxas": ["iof", "imposto", "tarifa", "anuidade", "juros"],
    "Compras": ["roupa", "tenis", "tênis", "amazon", "shopee", "mercadolivre", "presente", "capinha",
                "capa", "celular", "fone", "carregador", "livro", "bolo", "aniversario", "aniversário", "magalu", "shein", "renner", "zara", "cea",
                "caneta", "papelaria"],
    "Restaurante": ["almoço", "almoco", "jantar", "restaurante", "cafe", "café", "cafeteria", "starbucks",
                    "sushi", "churrasco", "acai", "açaí", "sorvete", "sorveteria", "hamburguer", "burger",
                    "shawarma", "schawarma", "esfiha", "pastel", "salgado", "coxinha", "lanchonete"],
}

CATEGORIAS_BASE = dict(CATEGORIAS)


def usar_categorias_extras(extras: dict[str, list[str]]) -> None:
    """Categorias e palavras do config ([categorias]): vêm antes das de fábrica (ganham no empate).
    Uma categoria que já existe ganha as palavras novas além das dela."""
    novas = {k: [p.lower() for p in v] for k, v in extras.items()}
    for k, v in CATEGORIAS_BASE.items():
        novas[k] = novas.get(k, []) + v
    CATEGORIAS.clear()
    CATEGORIAS.update(novas)


# O banco cola nomes ("DL *UberRidesSao PauloBR", "Mp nildobarbeari"): estas valem em qualquer parte da palavra.
_COLADAS = ("uberrides", "ifood", "barbear", "lavanderia", "drogaria", "cachacaria")

# Categoria que o banco (Pluggy) manda → a nossa. Usada só quando palavra-chave e loja aprendida falham.
PLUGGY_PARA_NOSSA = {
    "Taxi and ride-hailing": "Transporte", "Public transportation": "Transporte", "Gas stations": "Transporte",
    "Parking": "Transporte", "Groceries": "Mercado", "Eating out": "Restaurante", "Food delivery": "Delivery",
    "Pharmacy": "Saúde", "Hospital clinics and labs": "Saúde", "Accomodation": "Viagem", "Travel": "Viagem",
    "Airport and airlines": "Viagem", "Tickets": "Rolê", "Leisure": "Rolê", "Clothing": "Compras",
    "Shopping": "Compras", "Electronics": "Compras", "Bookstore": "Compras",
    "Tax on financial operations": "Taxas", "Credit card fees": "Taxas", "Bank fees": "Taxas",
}

_VALOR = re.compile(r"^-?(\d{1,3}(\.\d{3})+|\d+)(,\d{1,2}|\.\d{1,2})?$")


def parse_valor(tok: str) -> float | None:
    t = tok.lower().removeprefix("r$")
    if not _VALOR.match(t):
        return None
    neg = t.startswith("-")
    t = t.lstrip("-")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.search(r"\.\d{3}$", t):
        t = t.replace(".", "")
    v = float(t)
    return -v if neg else v


def categorizar(descricao: str) -> str:
    palavras = re.findall(r"\w+", descricao.lower())  # "IFOOD*LOJA" → ifood, loja
    palavras += [p[:-1] for p in palavras if len(p) > 3 and p.endswith("s")]  # "cervejas" → cerveja
    palavras += [c for c in _COLADAS if any(c in p for p in palavras)]
    for cat, chaves in CATEGORIAS.items():
        if any(p in chaves for p in palavras):
            return cat
    return "Outros"


def _categoria_carteira(descricao: str, padrao: str) -> str:
    """VR/VA é só a forma de pagar: a categoria é a do hábito (sem palavra-chave, assume o uso típico
    da carteira: refeição no VR, mercado no VA)."""
    c = categorizar(descricao)
    return padrao if c == "Outros" else c


@dataclass
class Lancamento:
    valor: float           # quanto sai do SEU orçamento
    descricao: str
    categoria: str
    cartao: str
    data: date
    receber_de: str = ""
    receber_valor: float = 0.0
    vr: bool = False       # carteira VR (Ticket Restaurante)
    va: bool = False       # carteira VA (Ticket Alimentação)
    fundo: bool = False    # pago pelo Fundo de Imprevistos, não pelo valor do dia
    outro_valor: float = 0.0  # havia outro número na mensagem ("2 cervejas 30"): a resposta avisa qual valeu

    @property
    def carteira(self) -> int:
        """0 = valor do dia · 1 = VR · 2 = VA (coluna gastos.vr)."""
        return 2 if self.va else int(self.vr)


_DATA = re.compile(r"^(\d{1,2})/(\d{1,2})$")
_VERBOS = {"gastei", "paguei", "comprei", "gasto"}
_LIGACAO = {"no", "na", "nos", "nas", "de", "do", "da", "em", "com", "um", "uma", "o", "a", "ao", "pro", "pra", "para"}
_MOEDA = {"r$", "reais", "conto", "contos"}


def _data_digitada(tok: str, hoje: date) -> date | None:
    """'12/01' → o 12/01 mais recente (nunca no futuro). None = não é data."""
    m = _DATA.match(tok)
    if not m:
        return None
    for ano in (hoje.year, hoje.year - 1):
        try:
            d = date(ano, int(m[2]), int(m[1]))
        except ValueError:
            continue
        if d <= hoje:
            return d
    return None


def _limpar_frase(desc: list[str]) -> list[str]:
    """'gastei no mercado' → 'mercado'; 'comprei um tenis de' → 'tenis'. Só mexe nas pontas."""
    d = list(desc)
    if d and d[0].lower() in _VERBOS and len(d) > 1:
        d = d[1:]
    while len(d) > 1 and d[0].lower() in _LIGACAO:
        d = d[1:]
    while len(d) > 1 and d[-1].lower() in _LIGACAO:
        d = d[:-1]
    return d


def parse_lancamento(texto: str, hoje: date, frase: bool = True) -> Lancamento | None:
    """Ex.: '35 bar', 'uber 22,50', 'mercado 180 itau', '150 bar -50 joão',
    'ontem 80 rolê', 'vr 45 almoço', 'gastei 40 no mercado', '12/01 30 farmácia'.
    frase=False: veio do Apple Pay; o nome da loja fica como chegou."""
    toks = texto.strip().split()
    if frase:
        toks = [t for t in (t.strip(",;!") for t in toks) if t and t.lower() not in _MOEDA]
    if not toks:
        return None
    data = hoje
    # dd/mm só na primeira ou na última palavra: no meio costuma ser parcela ("loja 01/10 50")
    for i in (0, len(toks) - 1):
        if frase and len(toks) > 1 and (d := _data_digitada(toks[i], hoje)):
            data = d
            del toks[i]
            break
    # Dois números ("2 cervejas 30"): o maior é o preço. "99" ao lado de outro número é o app de corrida.
    positivos = [(i, v) for i, t in enumerate(toks) if (v := parse_valor(t)) is not None and v > 0]
    candidatos = [x for x in positivos if toks[x[0]] != "99"] or positivos
    i_valor = max(candidatos, key=lambda x: x[1])[0] if candidatos else -1
    outro_valor = next((v for i, v in candidatos if i != i_valor), 0.0)
    vr = va = False
    valor = None
    receber_valor, receber_de = 0.0, ""
    cartao = ""
    desc: list[str] = []

    i = 0
    while i < len(toks):
        t = toks[i]
        tl = t.lower()
        v = parse_valor(t)
        # "vr" e "ontem" valem em qualquer posição ("15 vr almoço", "bar 35 ontem"): antes viravam
        # descrição e o gasto saía do valor do dia em silêncio
        if tl == "ontem":
            data = hoje - timedelta(days=1)
        elif frase and tl == "anteontem":
            data = hoje - timedelta(days=2)
        elif tl in ("vr", "va"):
            vr, va = vr or tl == "vr", va or tl == "va"
        elif v is not None and v < 0 and valor is not None:
            receber_valor = -v
            if i + 1 < len(toks) and parse_valor(toks[i + 1]) is None:
                receber_de = toks[i + 1]
                i += 1
        elif i == i_valor:
            valor = v
        elif tl.startswith("cartao:"):  # vem do atalho do iPhone; "latam" solto segue sendo descrição (voo)
            cartao = tl.removeprefix("cartao:")
        elif tl in CARTOES:
            cartao = CARTOES[tl]
        else:
            desc.append(t)
        i += 1

    if valor is None or (vr and va):  # "vr va 30" é ambíguo: melhor não entender do que errar a carteira
        return None
    descricao = " ".join(_limpar_frase(desc) if frase else desc) or "sem descrição"
    return Lancamento(
        valor=round(valor - receber_valor, 2),
        descricao=descricao,
        categoria=_categoria_carteira(descricao, "Mercado" if va else "Restaurante") if (vr or va) else categorizar(descricao),
        cartao=cartao,
        data=data,
        receber_de=receber_de,
        receber_valor=receber_valor,
        vr=vr,
        va=va,
        outro_valor=outro_valor,
    )


def brl(v: float) -> str:
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"-R$ {s}" if v < 0 else f"R$ {s}"
