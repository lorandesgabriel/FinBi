from tests import CONFIG
import dataclasses, os, sys, tempfile, unittest
from datetime import date
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from financas import apartamento as ap  # noqa: E402
from financas.app import Financas  # noqa: E402
from financas.config import carregar  # noqa: E402
from financas.db import DB  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestApe(unittest.TestCase):
    def setUp(self):
        self.db = DB(os.path.join(tempfile.mkdtemp(), "a.db"))
        cfg, ex = carregar(CONFIG)
        self.fin = Financas(cfg, ex, self.db)

    def tearDown(self):
        self.db.close()

    def test_texto_ape(self):
        txt = self.fin.texto_ape(date(2026, 10, 17))
        self.assertIn("Disponível", txt)
        m = self.fin.ex.apartamento
        self.assertIn(f"imóvel de R$ {m.preco_min / 1000:.0f} mil", txt)
        self.assertIn(f"imóvel de R$ {m.preco_max / 1000:.0f} mil", txt)

    def test_entrada_simulador(self):
        txt = self.fin.texto_entrada(date(2026, 10, 17), ["270k"])
        self.assertIn("MCMV Faixa 3", txt)
        self.assertIn("Financiamento comum", txt)
        self.assertIn("juntar R$ 67.500,00", txt)
        self.assertIn("Uso:", self.fin.texto_entrada(date(2026, 10, 17), ["abc"]))

    def test_simulacao_guardar_mais_adianta(self):
        txt = self.fin.texto_ape(date(2026, 10, 17), ["guardar", "1000"])
        self.assertIn("Simulação", txt)
        self.assertIn("mais cedo", txt)

    def test_simulacao_dj_atrasa_e_nao_salva(self):
        antes = self.fin.texto_ape(date(2026, 10, 17))
        txt = self.fin.texto_ape(date(2026, 10, 17), ["dj", "11000"])
        self.assertIn("mais tarde", txt)
        self.assertEqual(self.fin.texto_ape(date(2026, 10, 17)), antes)

    def test_simulacao_combina_e_aceita_extras_em_percentual(self):
        txt = self.fin.texto_ape(date(2026, 10, 17), ["salario", "8500", "extras", "80"])
        self.assertIn("80% dos extras", txt)
        self.assertIn("bruto R$ 8.500,00", txt)

    def test_simulacao_argumento_invalido_mostra_uso(self):
        for args in (["guardar"], ["foo", "1"], ["guardar", "abc"]):
            self.assertIn("Uso:", self.fin.texto_ape(date(2026, 10, 17), args))

    def test_projecao_bate_com_a_conta_a_mao(self):
        m = dataclasses.replace(self.fin.ex.apartamento, poupanca_mensal=400.0, salario_bruto=7600.0, extras_anuais=20000.0,  # fixos: não dependem do config
                                preco_min=300000, preco_max=350000, entrada_min=100000, entrada_max=140000)
        (_, alvo1, _, meses1, _), (_, alvo2, _, meses2, _) = ap.projetar(m, 15000, date(2026, 10, 17))
        self.assertEqual(alvo1, 115000)    # 100.000 de entrada + 5% de 300.000
        self.assertEqual(alvo2, 157500)    # 140.000 + 5% de 350.000
        self.assertEqual(meses1, 48)       # 100.000 / (400 + 608 + 65% de 20.000/12 = 1.083,33) = 47,8
        self.assertEqual(meses2, 69)       # 142.500 / 2.091,33 = 68,1

    def test_guardar_entra_no_disponivel_do_ape(self):
        antes = self.fin.texto_ape(date(2026, 10, 19))
        self.assertIn("Extras guardados:      R$ 0,00", antes)
        self.assertIn("para o apê: *R$ 400,00*", self.fin.guardar(["400", "presente"], date(2026, 10, 19)))
        depois = self.fin.texto_ape(date(2026, 10, 19))
        self.assertIn("Extras guardados:      R$ 400,00", depois)
        self.assertIn("Disponível:         R$ 30.400,00", depois)   # FGTS 10.000 + reserva 20.000 + guardado 400
        self.assertIn("presente", self.fin.guardar([], date(2026, 10, 19)))

    def test_guardar_retirar_mais_que_o_guardado_e_recusado(self):
        self.fin.guardar(["100", "x"], date(2026, 10, 19))
        self.assertIn("não dá para tirar", self.fin.guardar(["-500"], date(2026, 10, 19)))
        self.assertEqual(self.fin.total_guardado(), 100)

    def test_guardar_mesmo_valor_duas_vezes_e_recusado(self):
        self.fin.guardar(["216,18", "férias"], date(2026, 12, 1))
        self.assertIn("Não guardei", self.fin.guardar(["216,50", "férias"], date(2026, 12, 1)))
        self.assertEqual(self.fin.total_guardado(), 216.18)
        self.fin.guardar(["216,18", "outro", "repetir"], date(2026, 12, 1))
        self.assertEqual(self.fin.total_guardado(), 432.36)
        self.assertEqual(self.fin._guardado()[-1]["desc"], "outro")

    def test_dinheiro_novo_sempre_pergunta_o_destino(self):
        """Proteção: entrada grande em /folga ou /renda lembra do /guardar (o presente de R$ 400 que sumiu do modelo)."""
        self.assertIn("/guardar", self.fin.folga(["400"]))
        self.assertIn("/guardar", self.fin.folga(["+200"]))
        self.assertNotIn("/guardar", self.fin.folga(["-50"]))
        self.assertIn("/guardar", self.fin.renda(["400", "presente"], date(2026, 10, 19)))
        self.assertIn("/guardar", self.fin.previa_troca("folga", ["900"], date(2026, 10, 19)))

    def test_idade(self):
        n = self.fin.ex.apartamento.nascimento
        self.assertEqual(ap.idade_em(n, date(2026, 1, 14)), 25)   # nascimento do config de teste: 15/01/2000
        self.assertEqual(ap.idade_em(n, date(2026, 1, 15)), 26)

    def test_ja_dando(self):
        (_, _, falta, meses, _), _ = ap.projetar(self.fin.ex.apartamento, 200000, date(2026, 10, 17))
        self.assertEqual((falta, meses), (0.0, 0))


class TestFgts(unittest.TestCase):
    def setUp(self):
        self.db = DB(os.path.join(tempfile.mkdtemp(), "f.db"))
        cfg, ex = carregar(CONFIG)
        self.fin = Financas(cfg, ex, self.db)

    def tearDown(self):
        self.db.close()

    def test_estimativa_soma_deposito_e_rendimento(self):
        # 6 meses: cada mês saldo*1,0025 + 8% de 7.600 (= 608)
        est = ap.estimar_fgts(12000, date(2026, 10, 15), date(2027, 4, 15), 7600)
        self.assertAlmostEqual(est, 12000 * 1.0025 ** 6 + 608 * sum(1.0025 ** i for i in range(6)), places=1)
        self.assertEqual(ap.estimar_fgts(12000, date(2026, 10, 15), date(2026, 11, 10), 7600), 12000)  # < 1 mês

    def test_lembrete_so_depois_de_6_meses(self):
        self.assertIsNone(self.fin.texto_lembrete_fgts(date(2027, 3, 1)))
        txt = self.fin.texto_lembrete_fgts(date(2027, 4, 19))
        self.assertIn("Hora de conferir o FGTS", txt)
        self.assertIn("estimado hoje", txt)

    def test_set_fgts_compara_e_zera_o_lembrete(self):
        resp = self.fin.set_fgts(["18000"], date(2027, 4, 19))
        self.assertIn("A conta estimava", resp)
        self.assertIn("Apartamento", resp)
        self.assertIsNone(self.fin.texto_lembrete_fgts(date(2027, 4, 26)))
        self.assertEqual(self.fin._fgts(date(2027, 4, 19))[1], 18000.0)

    def test_set_fgts_sem_valor_mostra_o_atual(self):
        self.assertIn("estimado hoje", self.fin.set_fgts([], date(2026, 12, 1)))


if __name__ == "__main__":
    unittest.main()


class TestRetorno(unittest.TestCase):
    def test_retorno_antecipa_a_data(self):
        from datetime import date
        from financas.apartamento import MetaApe, projetar, projetar_com_retorno
        m = MetaApe(300000, 350000, 100000, 140000, 0.05, 2000, date(2000, 10, 18), 7600, 23100, 400, 20000, 0.65)
        hoje = date(2026, 10, 19)
        base = projetar(m, 30000, hoje)
        r0 = projetar_com_retorno(m, 30000, 16000, hoje, 0.0)
        r11 = projetar_com_retorno(m, 30000, 16000, hoje, 0.11)
        for b, a, c in zip(base, r0, r11):
            self.assertLess(c[3], a[3])            # com retorno chega antes que sem retorno
            self.assertLessEqual(a[3], b[3])       # FGTS rendendo ajuda, nunca atrasa

    def test_comando_retorno_no_ape(self):
        from datetime import date
        import os, tempfile
        from financas.app import Financas
        from financas.config import carregar
        from financas.db import DB
        cfg, ex = carregar(CONFIG)
        fin = Financas(cfg, ex, DB(os.path.join(tempfile.mkdtemp(), "r.db")))
        txt = fin.texto_ape(date(2026, 10, 17), ["retorno", "11"])
        self.assertIn("retorno 11.0% a.a.", txt)
        self.assertIn("mais cedo", txt)
