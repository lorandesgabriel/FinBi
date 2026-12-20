"""Reembolsos: estorno no cartão que devolve uma compra. Misturado em `Financas` (ver app.py).

Na rotina das 20h cada estorno novo tem um destino:
- é de fixo ou assinatura: só avisa (nunca saiu do dia, então não volta para o dia);
- há gasto lançado com o mesmo valor: devolve ao ciclo sozinho, como gasto negativo na categoria do original;
- nenhum gasto bate: pergunta (/estorno N devolve, /estorno ignorar N deixa de fora).
Tudo se desfaz com /estorno desfazer N.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import engine as e
from .pluggy import PluggyErro, mesmo_valor

JANELA_DIAS = 45    # compra mais antiga que um estorno costuma devolver
VIRADA_DIAS = 5     # estorno que o banco trouxe com atraso na virada do ciclo


def achar_original(valor: float, data: date, gastos: list[tuple], usados: set[int]) -> tuple | None:
    """O gasto lançado que o estorno devolve: mesmo valor, até JANELA_DIAS antes (ou 3 depois, a data à mão
    pode variar), ainda não usado por outro estorno. Prefere o valor mais próximo e depois a data mais próxima.
    `gastos`: (id, data, valor, descricao, categoria, cartao)."""
    candidatos = [g for g in gastos if g[0] not in usados and mesmo_valor(g[2], valor)
                  and -3 <= (data - g[1]).days <= JANELA_DIAS]
    return min(candidatos, key=lambda g: (abs(g[2] - valor), abs((data - g[1]).days)), default=None)


def _limpo(desc: str) -> str:
    """Tira o que quebra o Markdown do Telegram ("DL *UberRides")."""
    return re.sub(r"[*_`\[\]]", "", desc)[:36].strip()


class Reembolsos:
    banco = None  # Pluggy | None, definido em Financas.__init__

    def _lancamento_estorno(self, hoje: date, data: date, valor: float, desc: str, categoria: str, cartao: str) -> e.Lancamento:
        # o dinheiro volta para o ciclo atual, mesmo que o estorno tenha caído na virada
        inicio = self.plano(hoje).inicio
        return e.Lancamento(-valor, f"estorno {_limpo(desc)}", categoria, cartao, max(data, inicio))

    def processar_estornos(self, hoje: date) -> str:
        """Lê o banco, resolve os estornos novos e devolve o aviso ('' se não há nada novo ou se a Pluggy falhar)."""
        if self.banco is None:
            return ""
        try:
            lidos = self.banco.estornos(self.plano(hoje).inicio - timedelta(days=VIRADA_DIAS))
        except Exception:  # o aviso é um extra, nunca derruba a conciliação; a próxima rotina tenta de novo
            return ""
        novos = [(n, d, v, desc) for pid, d, v, desc in lidos if d <= hoje
                 and (n := self.db.estorno_novo(pid, d, v, desc)) is not None]
        if not novos:
            return ""
        gastos = self.db.gastos_para_estorno(novos[0][1] - timedelta(days=JANELA_DIAS), hoje)
        usados = self.db.estornos_originais()
        chaves = self.ex.banco_ignorar + self.ex.banco_assinaturas
        linhas = [f"💸 *Estorno no cartão*: {len(novos)}", ""]
        devolveu = False
        for n, d, v, desc in novos:
            if any(k in desc.lower() for k in chaves):
                self.db.set_estorno(n, "ignorado")
                linhas.append(f"🏠 #{n} {e.brl(v)} · {_limpo(desc)}: é de fixo ou assinatura, o dia não muda.")
            elif original := achar_original(v, d, gastos, usados):
                gid, g_data, _, g_desc, g_cat, g_cartao = original
                self.db.aplicar_estorno(n, self._lancamento_estorno(hoje, d, v, g_desc, g_cat, g_cartao), gid)
                usados.add(gid)
                devolveu = True
                linhas.append(f"↩️ #{n} {e.brl(v)} voltou ao ciclo (era {_limpo(g_desc)}, {g_data.strftime('%d/%m')}).")
            else:
                linhas.append(f"❓ #{n} {e.brl(v)} · {_limpo(desc)}: não achei gasto lançado com esse valor. "
                              "Por enquanto, o dia não muda.")
        if devolveu:
            linhas += ["", f"Hoje: {e.brl(self.situacao(hoje)[1].disponivel)}"]
        return "\n".join(linhas)

    def estorno(self, args: list[str], hoje: date) -> str:
        """/estorno lista · /estorno N devolve ao ciclo · /estorno ignorar N · /estorno desfazer N"""
        acao = args[0].lower() if args and not args[0].lstrip("#").isdigit() else ""
        nums = args[1:] if acao else args
        if not nums:
            return self._texto_estornos(hoje) if not acao else f"Diga qual: `/estorno {acao} 3`."
        if acao not in ("", "ignorar", "desfazer") or len(nums) != 1 or not nums[0].lstrip("#").isdigit():
            return "Uso: `/estorno` · `/estorno 3` · `/estorno ignorar 3` · `/estorno desfazer 3`"
        n = int(nums[0].lstrip("#"))
        item = self.db.estorno(n)
        if item is None:
            return f"Não achei o estorno #{n}. Veja `/estorno`."
        d, v, desc, estado, gasto_id = item
        if acao == "desfazer" or (acao == "ignorar" and estado == "aplicado"):
            if estado != "aplicado":
                return f"O estorno #{n} não está no ciclo: nada para desfazer."
            self._apagar_gasto_estorno(gasto_id)
            self.db.set_estorno(n, "ignorado")
            return f"↩️ Estorno #{n} ({e.brl(v)}) saiu do ciclo.\nHoje: {e.brl(self.situacao(hoje)[1].disponivel)}"
        if acao == "ignorar":
            self.db.set_estorno(n, "ignorado")
            return f"🙈 Estorno #{n} ({e.brl(v)}) fica fora do ciclo."
        if estado == "aplicado":
            return f"O estorno #{n} já está no ciclo."
        self.db.aplicar_estorno(n, self._lancamento_estorno(hoje, d, v, desc, e.categorizar(desc), ""), None)
        return f"✅ Estorno #{n} ({e.brl(v)}) voltou ao ciclo.\nHoje: {e.brl(self.situacao(hoje)[1].disponivel)}"

    def _apagar_gasto_estorno(self, gasto_id: int | None) -> None:
        if gasto_id is None:
            return
        if gasto_id == self.db.ultimo_gasto():  # o id pode ser reaproveitado: /desfazer já cuida das marcas de VR/VA
            self.desfazer()
        else:
            self.db.apagar_gasto(gasto_id)

    def _texto_estornos(self, hoje: date) -> str:
        aviso = ""
        if self.banco is not None:
            try:
                aviso = self.processar_estornos(hoje)
            except PluggyErro:
                pass
        itens = self.db.estornos_recentes()
        if not itens:
            return "💸 Nenhum estorno no cartão até agora."
        marca = {"aplicado": "↩️ no ciclo", "ignorado": "🙈 fora", "novo": "❓ decidir"}
        linhas = ["💸 *Estornos*"] + [f"#{n} {d.strftime('%d/%m')} · {e.brl(v)} · {_limpo(desc)} · {marca.get(est, est)}"
                                      for n, d, v, desc, est in itens]
        return "\n".join(([aviso, ""] if aviso else []) + linhas)
