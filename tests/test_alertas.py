import sys
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from financas.app import Financas  # noqa: E402
from financas.config import carregar  # noqa: E402
from financas.db import DB  # noqa: E402
from financas.rotas import tarefas_devidas  # noqa: E402
from tests import CONFIG


class TestAlertas(unittest.TestCase):
    def setUp(self):
        cfg, ex = carregar(CONFIG)
        self.f = Financas(cfg, ex, DB(":memory:"))   # ciclo cheio de 27/10 a 26/11
        self.addCleanup(self.f.db.close)

    # ------------------------------------------------------------ fim de semana
    def test_fds_dentro_do_plano_fica_quieto(self):
        sex = date(2026, 10, 30)
        self.f.registrar("40 bar", sex)
        self.assertEqual(self.f.texto_alerta_fds(sex), "")

    def test_fds_pesado_na_sexta_avisa(self):
        sex = date(2026, 10, 30)
        self.f.registrar("500 bar", sex)
        txt = self.f.texto_alerta_fds(sex)
        self.assertIn("Fim de semana pesado", txt)
        self.assertIn("Sáb", txt)

    def test_fds_so_sexta_e_sabado(self):
        self.f.registrar("500 bar", date(2026, 10, 28))
        self.assertEqual(self.f.texto_alerta_fds(date(2026, 10, 28)), "")
        self.assertEqual(self.f.texto_alerta_fds(date(2026, 11, 1)), "")

    def test_fds_sem_gasto_nao_avisa(self):
        self.assertEqual(self.f.texto_alerta_fds(date(2026, 10, 31)), "")

    # ------------------------------------------------------------ projeção
    def test_projecao_so_nos_ultimos_dias(self):
        self.f.registrar("2500 viagem", date(2026, 10, 28))
        self.assertEqual(self.f.texto_projecao(date(2026, 11, 5)), "")

    def test_projecao_avisa_quando_fecha_acima(self):
        self.f.registrar("3050 viagem", date(2026, 11, 3))   # livre do ciclo: 3.100
        txt = self.f.texto_projecao(date(2026, 11, 22))
        self.assertIn("Projeção do fechamento", txt)
        self.assertIn("acima", txt)

    def test_projecao_ritmo_ok_fica_quieto(self):
        self.f.registrar("100 mercado", date(2026, 11, 3))
        self.assertEqual(self.f.texto_projecao(date(2026, 11, 22)), "")

    def test_projecao_ciclo_ja_estourado_explica_o_arrocho(self):
        self.f.registrar("3300 viagem", date(2026, 11, 3))
        self.assertIn("devolvido", self.f.texto_projecao(date(2026, 11, 23)))

    # ------------------------------------------------------------ agenda
    def test_agenda_21h_so_dispara_a_partir_das_21h(self):
        sex = datetime(2026, 10, 30, 20, 30)
        self.f.registrar("500 bar", sex.date())
        antes = [n for n, _ in tarefas_devidas(self.f, sex)]
        self.assertNotIn("fds_pesado", antes)
        depois = [n for n, _ in tarefas_devidas(self.f, sex.replace(hour=21, minute=5))]
        self.assertIn("fds_pesado", depois)


if __name__ == "__main__":
    unittest.main()
