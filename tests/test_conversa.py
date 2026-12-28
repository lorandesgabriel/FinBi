"""Conversa de ponta a ponta (texto → resposta), conferindo os saldos a cada passo.
Reproduz os bugs reais: /vr 15 almoço virando acerto de saldo, argumento ignorado, marca do saldo após /desfazer."""
from tests import CONFIG
import os
import sys
import tempfile
import time
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from financas import rotas  # noqa: E402
from financas.app import Financas  # noqa: E402
from financas.config import carregar  # noqa: E402
from financas.db import DB  # noqa: E402
from financas.rotas import responder  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOJE = date(2026, 11, 5)


class TestConversa(unittest.TestCase):
    def setUp(self):
        cfg, ex = carregar(CONFIG)
        self.fin = Financas(cfg, ex, DB(os.path.join(tempfile.mkdtemp(), "t.db")))
        self.addCleanup(self.fin.db.close)

    def say(self, texto, **kw):
        return responder(self.fin, texto, HOJE, **kw)

    def vr(self):
        return round(self.fin._saldo_carteira(1, HOJE), 2)

    def n_gastos(self):
        return self.fin.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0]

    # ---------------------------------------------------------------- a conversa que deu errado
    def test_conversa_vr_confirmacao_gasto_e_desfazer(self):
        self.say("35 bar")                                    # gasto do dia (id 1)
        r = self.say("/vr 266,28")
        self.assertIn("Trocar o saldo do VR", r)
        self.assertNotEqual(self.vr(), 266.28)                # nada gravado antes do "sim"
        self.assertIn("acertado", self.say("sim"))
        self.assertEqual(self.vr(), 266.28)

        self.say("vr 15 almoço")                              # sai da carteira, não do dia
        self.assertEqual(self.vr(), 251.28)
        self.assertIn("Apagado", self.say("/desfazer"))
        self.assertEqual(self.vr(), 266.28)
        self.say("/vr 15 almoço")                             # com barra e descrição: também é gasto
        self.assertEqual(self.vr(), 251.28)

    def test_desfazer_logo_depois_do_acerto_nao_esconde_o_gasto_seguinte(self):
        # a marca do acerto é o id do último gasto; apagar esse gasto liberava o id para o próximo,
        # que então não entrava na conta do saldo
        self.say("35 bar")
        self.say("/vr 266,28")
        self.say("sim")
        self.say("/desfazer")                                 # apaga o "35 bar" (id da marca)
        self.say("vr 15 almoço")
        self.assertEqual(self.vr(), 251.28)

    def test_gasto_no_vr_nao_mexe_no_valor_do_dia(self):
        antes = self.fin.situacao(HOJE)[1].disponivel
        self.say("vr 40 almoço")
        self.assertAlmostEqual(self.fin.situacao(HOJE)[1].disponivel, antes)
        self.say("40 bar")
        self.assertAlmostEqual(self.fin.situacao(HOJE)[1].disponivel, antes - 40)

    def test_vr_em_qualquer_posicao(self):
        for texto in ("15 vr almoço", "almoço 15 vr"):
            antes = self.vr()
            self.say(texto)
            self.assertEqual(self.vr(), round(antes - 15, 2), texto)

    def test_vr_e_va_juntos_nao_entende(self):
        self.assertIn("Não entendi", self.say("vr va 30 mercado"))
        self.assertEqual(self.n_gastos(), 0)

    def test_saldo_negativo_avisa(self):
        self.assertIn("negativo", self.say("vr 99999 jantar"))

    # ---------------------------------------------------------------- trocas de valor
    def test_folga_define_desconta_e_avisa_quando_zera(self):
        self.assertIn("Trocar o dinheiro de viver", self.say("/folga 140"))
        self.assertEqual(self.fin._folga(), 0)
        self.say("sim")
        self.assertEqual(self.fin._folga(), 140)
        self.assertNotIn("Trocar", self.say("/folga -60"))    # relativo: sem confirmação
        self.assertEqual(self.fin._folga(), 80)
        self.assertIn("só havia", self.say("/folga -200"))
        self.assertEqual(self.fin._folga(), 0)

    def test_fgts_so_grava_com_sim(self):
        self.assertIn("Trocar o saldo do FGTS", self.say("/fgts 16200"))
        self.assertIsNone(self.fin.db.opcao("fgts_saldo"))
        self.say("sim")
        self.assertEqual(self.fin.db.opcao("fgts_saldo"), "16200.0")

    def test_qualquer_outra_mensagem_cancela_e_avisa(self):
        self.say("/reserva 123")
        r = self.say("35 bar")
        self.assertIn("cancelada", r)
        self.assertIn("✅", r)                                # o gasto foi lançado normalmente
        self.assertNotIn("atualizada", self.say("sim"))
        self.assertNotEqual(self.fin._reserva(), 123)

    def test_confirmacao_expira(self):
        self.say("/reserva 123")
        with mock.patch.object(rotas.time, "time", return_value=time.time() + rotas.VALIDADE_PENDENTE + 5):
            self.assertIn("expirou", self.say("sim"))
        self.assertNotEqual(self.fin._reserva(), 123)

    def test_mensagem_automatica_nao_cancela_a_troca_pendente(self):
        self.say("/reserva 123")
        self.say("35 bar", pode_confirmar=False)              # Apple Pay entrando no meio
        self.assertIn("atualizada", self.say("sim"))

    # ---------------------------------------------------------------- argumento que sobra
    def test_argumento_sobrando_nao_executa(self):
        self.say("35 bar")
        self.assertIn("Sobrou argumento", self.say("/desfazer 35"))
        self.assertEqual(self.n_gastos(), 1)                  # nada foi apagado
        for cmd in ("/hoje agora", "/fgts 16200 oi", "/folga 140 x", "/alocar 50 semana x", "/quitar 3 50 x"):
            self.assertIn("Sobrou argumento", self.say(cmd), cmd)

    def test_alocar_bate_com_o_valor_de_hoje_e_nao_libera_duas_vezes(self):
        p, s = self.fin.situacao(HOJE)
        sobra = self.fin._a_alocar(p, s)
        self.assertGreater(sobra, 1)                          # sem gastos, as semanas fechadas sobraram inteiras
        antes = s.disponivel
        r = self.say(f"/alocar {sobra + 500:.2f}".replace(".", ","))   # pede mais do que há
        self.assertIn("só havia", r)                          # o corte não é silencioso
        dias = len([d for d in p.dias() if d >= HOJE])
        self.assertAlmostEqual(self.fin.situacao(HOJE)[1].disponivel, antes + sobra / dias, places=1)
        self.assertIn("Não há sobra", self.say("/alocar"))

    # ---------------------------------------------------------------- restituição de despesa (regra de 12/12)
    def disp(self):
        return round(self.fin.situacao(HOJE)[1].disponivel, 2)

    def test_devolvido_volta_ao_dia_da_despesa_e_nao_casa_com_o_banco(self):
        self.say("62 bar da festa")                           # id 1, Rolê, do dia
        d = self.disp()
        r = self.say("/devolvido 65 #1 divisão do bar (Pix amigo)")
        self.assertIn("Devolvido", r)
        self.assertEqual(self.disp(), round(d + 65, 2))       # o dia sobe 65
        g = self.fin.db.gasto(2)
        self.assertEqual((g[1], g[2], g[4], g[5], g[6]), (HOJE.isoformat(), -65, "Rolê", 0, 0))
        casaveis = [x[0] for x in self.fin.db.gastos_para_casar(HOJE, HOJE)]
        self.assertEqual(casaveis, [1])                       # o gasto real segue casando; a devolução não
        self.assertNotIn(2, [x[0] for x in self.fin.db.gastos_para_estorno(HOJE, HOJE)])

    def test_devolvido_categoria_e_data(self):
        self.say("/devolvido 20 ontem uber da volta")
        g = self.fin.db.gasto(1)
        self.assertEqual((g[1], g[4]), ("2026-11-04", "Transporte"))
        self.say("/devolvido 10 rolê 03/11 pix do joão")
        self.assertEqual(self.fin.db.gasto(2)[1:5:3], ("2026-11-03", "Rolê"))
        self.assertIn("+ R$ 20,00 que voltou", self.fin.texto_hoje(date(2026, 11, 4)))   # sem "− -R$"

    def test_devolvido_recusa_vr_e_errado(self):
        self.say("vr 70 almoço")                              # id 1, sai do VR
        self.assertIn("renda", self.say("/devolvido 35 #1"))  # venda de VR é /renda bonus
        self.assertIn("Uso", self.say("/devolvido"))
        self.assertIn("Uso", self.say("/devolvido abc"))
        self.assertIn("outro ciclo", self.say("/devolvido 10 01/10"))
        self.assertEqual(self.n_gastos(), 1)


class TestCreditoAdiantado(unittest.TestCase):
    """Dez/2026: VR e VA caíram em 18/12, adiantados; o ciclo segue 27/11→23/12 e 24/12→26/01.
    Depois do acerto com o app em 18/12, o crédito de 24/12 não pode ser somado de novo."""

    def setUp(self):
        cfg, ex = carregar(CONFIG)
        self.assertIn(date(2026, 12, 18), ex.creditos_adiantados)
        self.fin = Financas(cfg, ex, DB(os.path.join(tempfile.mkdtemp(), "t.db")))
        self.addCleanup(self.fin.db.close)

    def say(self, texto, d):
        return responder(self.fin, texto, d)

    def acertar(self, cmd, d):
        self.say(cmd, d)
        self.assertIn("acertado", self.say("sim", d))

    def test_vr_acertado_em_18_12_dura_ate_26_01_sem_somar_o_credito_de_novo(self):
        d18 = date(2026, 12, 18)
        self.acertar("/vr 1800", d18)
        self.assertIn("R$ 45,00/dia até 26/01", self.fin._texto_saldo(1, d18))   # 1.800 ÷ 40 dias
        self.say("vr 100 almoço", date(2026, 12, 20))
        self.assertEqual(round(self.fin._saldo_carteira(1, date(2026, 12, 24)), 2), 1700.0)
        self.say("vr 50 almoço", date(2026, 12, 26))
        self.assertEqual(round(self.fin._saldo_carteira(1, date(2026, 12, 27)), 2), 1650.0)
        self.assertNotIn("até", self.fin._texto_saldo(1, date(2026, 12, 27)))     # dentro do ciclo: divide até 26/01
        self.assertEqual(round(self.fin._saldo_carteira(1, date(2027, 1, 27)), 2), 2650.0)  # sobra de 1.650 + crédito de janeiro (1.000)

    def test_va_espalhado_nao_conta_o_credito_de_dezembro_duas_vezes(self):
        self.say("/va meses 2", date(2026, 12, 1))                                  # plano até 26/01
        d18 = date(2026, 12, 18)
        self.acertar("/va 2500", d18)
        txt = self.fin._texto_saldo(2, d18)
        self.assertNotIn("contando", txt)                                           # nada de +800 em 24/12
        self.assertIn("R$ 62,50/dia até 26/01", txt)                                # 2.500 ÷ 40
        self.say("va 80 mercado", date(2026, 12, 22))
        self.assertEqual(round(self.fin._saldo_carteira(2, date(2026, 12, 24)), 2), 2420.0)

    def test_acerto_antes_do_credito_segue_a_regra_normal(self):
        self.acertar("/vr 300", date(2026, 12, 10))                                 # antes de 18/12
        self.assertNotIn("até", self.fin._texto_saldo(1, date(2026, 12, 10)))
        self.say("vr 40 almoço", date(2026, 12, 24))
        self.assertEqual(round(self.fin._saldo_carteira(1, date(2026, 12, 24)), 2), 1260.0)  # 300 + crédito normal de 24/12 (1.000) − 40


if __name__ == "__main__":
    unittest.main()
