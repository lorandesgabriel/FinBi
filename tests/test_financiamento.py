import unittest

from financas import financiamento as fin

class TestFinanciamento(unittest.TestCase):
    def test_faixa_pela_renda_bruta(self):
        self.assertEqual(fin.faixa_por_renda(3000).nome, "MCMV Faixa 1")
        self.assertEqual(fin.faixa_por_renda(7000.00).nome, "MCMV Faixa 3")
        self.assertEqual(fin.faixa_por_renda(12000).nome, "MCMV Faixa 4")
        self.assertIsNone(fin.faixa_por_renda(20000))

    def test_mcmv_270_mil_conta_a_mao(self):
        """270 mil, 80% financiado: entrada 54 mil + custos 13,5 mil; 216 mil a 8,16%/35 anos ≈ R$ 1.553 + seguro 86 + tarifa 25."""
        mcmv, comum = fin.cenarios(270000, 7000.00, 2000, 0.05)
        self.assertEqual((mcmv.rotulo, mcmv.limite), ("MCMV Faixa 3", "cota"))
        self.assertAlmostEqual(mcmv.juntar, 67500)
        self.assertAlmostEqual(mcmv.parcela, 1664, delta=10)
        # Comum (11,5%): a parcela de 2 mil não paga 80%, então a entrada sobe.
        self.assertEqual(comum.limite, "parcela")
        self.assertAlmostEqual(comum.parcela, 2000, delta=1)
        self.assertGreater(comum.entrada, mcmv.entrada)

    def test_acima_do_teto_nao_tem_mcmv(self):
        self.assertEqual([c.rotulo for c in fin.cenarios(450000, 7000.00, 2000, 0.05)], ["Financiamento comum"])

    def test_meses_para(self):
        self.assertEqual(fin.meses_para(67500, 39400, 1713), 17)   # 28.100 / 1.713 = 16,4
        self.assertEqual(fin.meses_para(30000, 39400, 1713), 0)
        self.assertIsNone(fin.meses_para(67500, 0, 0))


if __name__ == "__main__":
    unittest.main()
