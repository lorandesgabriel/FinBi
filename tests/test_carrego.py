import sys
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from financas import engine as e  # noqa: E402
from financas.app import Financas  # noqa: E402
from financas.config import carregar  # noqa: E402
from financas.db import DB  # noqa: E402
from tests import CONFIG


class TestCarrego(unittest.TestCase):
    def setUp(self):
        cfg, ex = carregar(CONFIG)
        self.cfg = cfg
        self.ex = ex
        self.ciclo = e.ciclo_de(date(2026, 10, 28), cfg.dia_pagamento)         # 27/10 a 26/11
        self.plano = e.montar_plano(cfg, self.ciclo)

    def cfg_com(self, pct):
        return replace(self.cfg, carrego=pct)

    def test_config_le_o_percentual(self):
        self.assertEqual(self.cfg.carrego, 0.5)

    def test_sobra_da_semana_divide_entre_carrego_e_alocar(self):
        cfg = self.cfg_com(0.5)
        seg = date(2026, 11, 2)
        s = e.situacao(cfg, self.plano, {}, seg)           # semana de 27/10 a 1/11 sem gastar nada
        orc = sum(e.cota(cfg, self.plano, d) for d in self.plano.dias() if d < seg)
        self.assertAlmostEqual(s.acumulado_ontem, orc * 0.5)
        self.assertAlmostEqual(s.a_alocar, orc * 0.5)
        self.assertAlmostEqual(s.disponivel, e.cota(cfg, self.plano, seg) + orc * 0.5)

    def test_carrego_100_e_o_modelo_antigo(self):
        cfg = self.cfg_com(1.0)
        seg = date(2026, 11, 2)
        s = e.situacao(cfg, self.plano, {date(2026, 10, 29): 50.0}, seg)
        orc = sum(e.cota(cfg, self.plano, d) for d in self.plano.dias() if d < seg)
        self.assertAlmostEqual(s.acumulado_ontem, orc - 50.0)
        self.assertEqual(s.a_alocar, 0.0)

    def test_deficit_segue_inteiro(self):
        cfg = self.cfg_com(0.5)
        seg = date(2026, 11, 2)
        orc = sum(e.cota(cfg, self.plano, d) for d in self.plano.dias() if d < seg)
        s = e.situacao(cfg, self.plano, {date(2026, 10, 30): orc + 100}, seg)
        self.assertAlmostEqual(s.acumulado_ontem, -100)
        self.assertEqual(s.a_alocar, 0.0)

    def test_carrego_acumula_entre_semanas(self):
        cfg = self.cfg_com(0.5)
        ter = date(2026, 11, 10)                          # duas semanas fechadas, sem gastos
        fech = e.semanas_fechadas(cfg, self.plano, {}, ter)
        self.assertEqual(len(fech), 2)
        w1, w2 = fech
        self.assertAlmostEqual(w2.entrada, w1.carrego)
        self.assertAlmostEqual(w2.saldo, w1.carrego + w2.orcamento)
        self.assertAlmostEqual(w2.carrego, w2.saldo * 0.5)

    def test_nada_se_perde_no_total_do_ciclo(self):
        cfg = self.cfg_com(0.5)
        ter = date(2026, 11, 10)
        s = e.situacao(cfg, self.plano, {}, ter)
        self.assertAlmostEqual(s.restante_ciclo, self.plano.livre)   # alocar continua dentro do restante

    def test_redistribuido_nao_conta_o_que_foi_para_alocar(self):
        cfg = self.cfg_com(0.5)
        ter = date(2026, 11, 10)
        com = e.situacao(cfg, self.plano, {}, ter)
        sem = e.situacao(self.cfg_com(1.0), self.plano, {}, ter)
        self.assertLess(com.redistribuido, sem.redistribuido)


class TestFechamentoSemanal(unittest.TestCase):
    def setUp(self):
        cfg, ex = carregar(CONFIG)
        self.f = Financas(cfg, ex, DB(":memory:"))
        self.addCleanup(self.f.db.close)

    def test_hoje_mostra_a_alocar(self):
        self.f.registrar("20 padaria", date(2026, 10, 28))
        self.assertIn("Sobra guardada", self.f.texto_hoje(date(2026, 11, 2)))

    def test_semana_registra_uma_vez_e_explica_a_divisao(self):
        seg = date(2026, 11, 2)
        txt = self.f.texto_semana(seg)
        self.assertIn("segue para a próxima", txt)
        n = self.f.db.con.execute("SELECT COUNT(*) FROM semanas").fetchone()[0]
        self.assertEqual(n, 1)
        self.f.texto_semana(seg)
        self.assertEqual(self.f.db.con.execute("SELECT COUNT(*) FROM semanas").fetchone()[0], n)
        pct = self.f.db.con.execute("SELECT carrego_pct FROM semanas").fetchone()[0]
        self.assertEqual(pct, 0.5)


if __name__ == "__main__":
    unittest.main()
