"""Leitura das transações dos bancos via Pluggy (Meu Pluggy). Só LEITURA: nunca grava nada no banco.

`Pluggy` fala com a API; `normalizar` e `casar` são funções puras (testáveis sem rede).
Valor positivo = dinheiro que saiu. Credenciais ficam no .env (PLUGGY_*), nunca no código.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import requests

API = "https://api.pluggy.ai"
# categorias da Pluggy que NÃO são gasto: pagamento da fatura (já está nas compras do cartão),
# aplicações e transferência entre contas suas
CATEGORIAS_FORA = {"Credit card payment", "Automatic investment", "Fixed income", "Investments",
                   "Same person transfer", "Proceeds interests and dividends"}


class PluggyErro(Exception):
    """Mensagem sempre segura para mostrar no chat (sem URL nem credencial)."""


@dataclass(frozen=True)
class Transacao:
    pid: str            # id da Pluggy
    data: date
    descricao: str
    valor: float        # > 0 = saiu
    origem: str         # 'cartao' | 'conta'
    cartao: str         # 'itau' | 'nubank' | ''
    categoria: str      # categoria da Pluggy
    boleto: bool = False


def _cartao_pelo_nome(nome: str) -> str:
    n = (nome or "").lower()
    if "itau" in n or "itaú" in n:
        return "itau"
    if "nubank" in n or n.strip() == "platinum":
        return "nubank"
    return ""


def normalizar(raw: dict, subtipo: str, nome_conta: str = "") -> Transacao | None:
    """Transação crua da Pluggy → gasto real, ou None se não conta como gasto
    (entradas, fatura paga, investimento, transferência própria)."""
    cat = raw.get("category") or ""
    desc = " ".join((raw.get("description") or "").split())
    valor = float(raw.get("amount") or 0)
    if cat in CATEGORIAS_FORA or "aplic" in desc.lower():
        return None
    if subtipo == "CREDIT_CARD":
        if raw.get("type") != "DEBIT" or valor <= 0:   # estorno/pagamento vêm negativos
            return None
        origem, cartao, saiu = "cartao", _cartao_pelo_nome(nome_conta), valor
    else:
        if raw.get("type") != "DEBIT" or valor >= 0:   # conta: saída é negativa
            return None
        origem, cartao, saiu = "conta", "", -valor
    return Transacao(raw["id"], date.fromisoformat(raw["date"][:10]), desc or "sem descrição",
                     round(saiu, 2), origem, cartao, cat, boleto="boleto" in desc.lower())


def eh_estorno(raw: dict) -> bool:
    """Crédito no cartão que devolve uma compra ("Estorno de Uber - NuPay", "CANCELAMENTO DE COMPRA - ...",
    'Crédito de "Google One"'). Pagamento de fatura e cashback ficam de fora; a mensalidade é assunto do /milhas."""
    desc = (raw.get("description") or "").lower()
    return (float(raw.get("amount") or 0) < 0 and raw.get("category") != "Credit card payment"
            and bool(re.search(r"estorno|cancelamento|cr[eé]dito de", desc))
            and not re.search(r"mensalidade|anuidade", desc))


def mesmo_valor(a: float, b: float) -> bool:
    """Você arredonda ao lançar (32 para 31,49): aceita até R$ 1 ou 1,5%."""
    return abs(a - b) <= max(1.00, 0.015 * max(a, b)) + 1e-9


def _mesmo_meio(cartao_gasto: str, t: Transacao) -> bool:
    """Gasto com cartão conhecido (Apple Pay: LATAM/Itaú, Nubank) só casa com cobrança desse cartão.
    Senão um Pix de R$ 20 casa com uma compra de R$ 20,90 no cartão. Sem cartão: vale tudo."""
    c = (cartao_gasto or "").lower()
    if c in ("latam", "itau"):
        return t.origem == "cartao" and t.cartao in ("itau", "")
    if c == "nubank":
        return t.origem == "cartao" and t.cartao in ("nubank", "")
    return True


def _aceita(g: tuple, t_valor: float, dias: int) -> bool:
    """Valor exato (centavos) casa até `tolerancia_dias`; arredondado (até R$ 1) só no mesmo dia ou no seguinte.
    Senão uma compra de 7,99 casa com um gasto de 7,00 lançado dois dias depois."""
    v, receber = g[2], g[3]
    if abs(v + receber - t_valor) < 0.005 or abs(v - t_valor) < 0.005:
        return True
    return dias <= 1 and (mesmo_valor(v + receber, t_valor) or mesmo_valor(v, t_valor))


def casar(transacoes: list[Transacao], gastos: list[tuple],
          tolerancia_dias: int = 3) -> tuple[dict[str, int], list[Transacao]]:
    """Casa cada transação do banco com um gasto já registrado.
    `gastos`: (id, data, valor_seu, valor_a_receber[, cartao]). Vale o valor cheio OU só a sua parte
    (quando você pagou e o amigo te deve). Um gasto casa com uma transação só, ou com várias
    cobranças da mesma loja no mesmo dia cuja soma dá o valor dele. Gasto com cartão conhecido só casa
    com cobrança do mesmo meio; valor arredondado só com data a até 1 dia.
    Devolve ({pid: gasto_id}, transações sem par)."""
    livres = list(gastos)
    pares: dict[str, int] = {}
    sem_par: list[Transacao] = []
    for t in sorted(transacoes, key=lambda x: x.data):
        melhor, chave = None, None
        # aceita diferença pequena de valor, mas prefere o gasto mais próximo em valor e depois em data
        for g in livres:
            gid, gdata, v, receber = g[:4]
            dias = abs((gdata - t.data).days)
            if dias > tolerancia_dias or not _mesmo_meio(g[4] if len(g) > 4 else "", t):
                continue
            dif = min(abs(v + receber - t.valor), abs(v - t.valor))
            if _aceita(g, t.valor, dias) and (chave is None or (dif, dias) < chave):
                melhor, chave = g, (dif, dias)
        if melhor:
            livres.remove(melhor)
            pares[t.pid] = melhor[0]
        else:
            sem_par.append(t)
    # A loja às vezes cobra em pedaços (lavanderia: 2 × 17,50) e você lançou o total (35): as cobranças
    # da mesma loja no mesmo dia, somadas, casam com um gasto só. Sem isso o total entrava duas vezes.
    grupos: dict[tuple, list[Transacao]] = {}
    for t in sem_par:
        grupos.setdefault((t.descricao, t.data, t.origem, t.cartao), []).append(t)
    for (_, data, _, _), grupo in grupos.items():
        if len(grupo) < 2:
            continue
        total = round(sum(t.valor for t in grupo), 2)
        candidatos = [g for g in livres if _aceita(g, total, abs((g[1] - data).days))
                      and abs((g[1] - data).days) <= tolerancia_dias
                      and _mesmo_meio(g[4] if len(g) > 4 else "", grupo[0])]
        if candidatos:
            melhor = min(candidatos, key=lambda g: (min(abs(g[2] + g[3] - total), abs(g[2] - total)),
                                                    abs((g[1] - data).days)))
            livres.remove(melhor)
            for t in grupo:
                pares[t.pid] = melhor[0]
                sem_par.remove(t)
    return pares, sem_par


def normalizar_investimento(raw: dict) -> dict:
    """Investimento cru da Pluggy → só o que o analista precisa (sem ids). Saldo = líquido de saque."""
    def dia(v):
        return v[:10] if isinstance(v, str) and v else None
    return {
        "tipo": raw.get("type"), "subtipo": raw.get("subtype"), "emissor": raw.get("issuer"),
        "taxa": raw.get("rate"), "tipo_taxa": raw.get("rateType"), "emissao": dia(raw.get("issueDate")),
        "vencimento": dia(raw.get("dueDate")), "aportado": raw.get("amountOriginal"),
        "bruto": raw.get("amount"), "saldo": raw.get("balance"), "status": raw.get("status"),
    }


class Pluggy:
    def __init__(self, client_id: str, client_secret: str, item_ids: list[str], http=requests):
        self.client_id, self.client_secret, self.item_ids, self.http = client_id, client_secret, item_ids, http

    @classmethod
    def do_ambiente(cls) -> "Pluggy | None":
        cid, sec = os.environ.get("PLUGGY_CLIENT_ID", ""), os.environ.get("PLUGGY_CLIENT_SECRET", "")
        itens = [i.strip() for i in os.environ.get("PLUGGY_ITEM_IDS", "").split(",") if i.strip()]
        return cls(cid, sec, itens) if cid and sec and itens else None

    def _get(self, caminho: str, headers: dict) -> dict:
        for tentativa in range(3):
            try:
                r = self.http.get(API + caminho, headers=headers, timeout=30)
                if r.status_code < 500:
                    break
            except requests.RequestException:
                r = None
            time.sleep(1 + tentativa)
        if r is None:
            raise PluggyErro("não consegui falar com a Pluggy")
        if r.status_code != 200:
            raise PluggyErro(f"a Pluggy respondeu {r.status_code}")
        return r.json()

    def _chave(self) -> dict:
        r = None
        for tentativa in range(3):   # um 5xx passageiro no login não pode derrubar a conciliação do dia
            try:
                r = self.http.post(f"{API}/auth", json={"clientId": self.client_id,
                                                       "clientSecret": self.client_secret}, timeout=30)
                if r.status_code < 500:
                    break
            except requests.RequestException:
                r = None
            if tentativa < 2:
                time.sleep(1 + tentativa)
        if r is None:
            raise PluggyErro("não consegui falar com a Pluggy")
        if r.status_code >= 500:
            raise PluggyErro(f"a Pluggy está fora do ar ({r.status_code})")
        if r.status_code != 200:
            raise PluggyErro(f"login na Pluggy falhou ({r.status_code}); confira o Client ID e o Client Secret")
        return {"X-API-KEY": r.json()["apiKey"]}

    def transacoes(self, desde: date) -> list[Transacao]:
        h = self._chave()
        out: dict[str, Transacao] = {}
        for item in self.item_ids:
            contas = self._get(f"/accounts?itemId={item}", h).get("results", [])
            for conta in contas:
                caminho = f"/v2/transactions?accountId={conta['id']}&dateFrom={desde.isoformat()}"
                while caminho:  # 'next' já vem pronto, ex.: '?accountId=..&after=..'
                    pag = self._get(caminho, h)
                    for raw in pag.get("results", []):
                        t = normalizar(raw, conta.get("subtype", ""), conta.get("name", ""))
                        if t and t.data >= desde:
                            out[t.pid] = t
                    prox = pag.get("next")
                    caminho = f"/v2/transactions{prox}" if prox else None
        return sorted(out.values(), key=lambda t: (t.data, t.pid))

    def testar(self, desde: date) -> tuple[int, int]:
        """(contas, gastos desde a data): prova que as chaves e os Item IDs funcionam. Só leitura."""
        h = self._chave()
        contas = sum(len(self._get(f"/accounts?itemId={i}", h).get("results", [])) for i in self.item_ids)
        return contas, len(self.transacoes(desde)) if contas else 0

    def entradas(self, desde: date) -> list[tuple[str, date, float, str]]:
        """Créditos na conta corrente (pid, data, valor, descrição): para achar o salário depositado."""
        h = self._chave()
        out: dict[str, tuple[str, date, float, str]] = {}
        for item in self.item_ids:
            for conta in self._get(f"/accounts?itemId={item}", h).get("results", []):
                if conta.get("subtype") == "CREDIT_CARD":
                    continue
                caminho = f"/v2/transactions?accountId={conta['id']}&dateFrom={desde.isoformat()}"
                while caminho:
                    pag = self._get(caminho, h)
                    for raw in pag.get("results", []):
                        valor = float(raw.get("amount") or 0)
                        data = date.fromisoformat(raw["date"][:10])
                        if raw.get("type") == "CREDIT" and valor > 0 and data >= desde:
                            out[raw["id"]] = (raw["id"], data, valor, " ".join((raw.get("description") or "").split()))
                    prox = pag.get("next")
                    caminho = f"/v2/transactions{prox}" if prox else None
        return sorted(out.values(), key=lambda x: (x[1], x[0]))

    def estornos(self, desde: date) -> list[tuple[str, date, float, str]]:
        """Estornos nos cartões (pid, data, valor > 0, descrição). `transacoes` não os traz: só gastos."""
        h = self._chave()
        out: dict[str, tuple[str, date, float, str]] = {}
        for item in self.item_ids:
            for conta in self._get(f"/accounts?itemId={item}", h).get("results", []):
                if conta.get("subtype") != "CREDIT_CARD":
                    continue
                caminho = f"/v2/transactions?accountId={conta['id']}&dateFrom={desde.isoformat()}"
                while caminho:
                    pag = self._get(caminho, h)
                    for raw in pag.get("results", []):
                        data = date.fromisoformat(raw["date"][:10])
                        if eh_estorno(raw) and data >= desde:
                            out[raw["id"]] = (raw["id"], data, round(-float(raw["amount"]), 2),
                                              " ".join((raw.get("description") or "").split()))
                    prox = pag.get("next")
                    caminho = f"/v2/transactions{prox}" if prox else None
        return sorted(out.values(), key=lambda x: (x[1], x[0]))

    def atualizado_ate(self) -> datetime | None:
        """Quando o banco foi lido pela última vez (o mais antigo entre os itens), em horário de Brasília.
        A Pluggy não deixa forçar a atualização do MeuPluggy; isto só mostra até quando os dados valem."""
        h = self._chave()
        datas = []
        for item in self.item_ids:
            quando = self._get(f"/items/{item}", h).get("lastUpdatedAt")
            if quando:
                datas.append(datetime.fromisoformat(quando.replace("Z", "+00:00")))
        if not datas:
            return None
        return (min(datas) - timedelta(hours=3)).replace(tzinfo=None)

    def investimentos(self) -> list[dict]:
        """Posições de investimento (só leitura) de todos os itens conectados."""
        h = self._chave()
        out = []
        for item in self.item_ids:
            pag = self._get(f"/investments?itemId={item}&pageSize=500", h)
            out += [normalizar_investimento(r) for r in pag.get("results", [])]
        return out

    def cartoes(self, desde: date) -> list[dict]:
        """Cartões de crédito: nome, faturas [(fechamento, vencimento, total)], lançamentos [(data, valor)]
        desde `desde` (compra > 0, estorno < 0; pagamento da fatura fica de fora) e tarifas [(data, valor)]
        (mensalidade/anuidade cobrada > 0, devolvida < 0). Para o /milhas."""
        h = self._chave()
        out = []
        for item in self.item_ids:
            for conta in self._get(f"/accounts?itemId={item}", h).get("results", []):
                if conta.get("subtype") != "CREDIT_CARD":
                    continue
                faturas = []
                for b in self._get(f"/bills?accountId={conta['id']}", h).get("results", []):
                    if not b.get("dueDate"):
                        continue
                    venc = date.fromisoformat(b["dueDate"][:10])
                    fech = date.fromisoformat(b["billClosingDate"][:10]) if b.get("billClosingDate") else venc - timedelta(days=7)
                    faturas.append((fech, venc, round(float(b.get("totalAmount") or 0), 2)))
                lancs, tarifas = [], []
                caminho = f"/v2/transactions?accountId={conta['id']}&dateFrom={desde.isoformat()}"
                while caminho:
                    pag = self._get(caminho, h)
                    for raw in pag.get("results", []):
                        desc = (raw.get("description") or "").lower()
                        valor = float(raw.get("amount") or 0)
                        # o Itaú manda o pagamento duas vezes: "Pagamento recebido" e "PAGAMENTO COM SALDO" (Transfers)
                        if raw.get("category") == "Credit card payment" or (valor < 0 and desc.startswith("pagamento")):
                            continue
                        d = date.fromisoformat(raw["date"][:10])
                        lancs.append((d, valor))
                        if "mensalidade" in desc or "anuidade" in desc:
                            tarifas.append((d, valor))
                    prox = pag.get("next")
                    caminho = f"/v2/transactions{prox}" if prox else None
                out.append({"nome": conta.get("name") or "", "faturas": sorted(faturas), "lancamentos": lancs,
                            "tarifas": sorted(tarifas)})
        return out
