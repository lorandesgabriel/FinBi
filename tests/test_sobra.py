"""O que o bot mostra para gastar tem de caber no que resta do ciclo: hoje + dias que faltam + sobra guardada."""
import json
import random
import unittest
from datetime import date, timedelta
from pathlib import Path

from financas import engine as e
from financas.app import Financas
from financas.config import carregar
from financas.db import DB
from financas.rotas import responder

RAIZ = Path(__file__).parent.parent


class Base(unittest.TestCase):
    def setUp(self):
        self.fin = Financas(*carregar(RAIZ / "config.exemplo.toml"), DB(":memory:"))
        self.addCleanup(self.fin.db.close)

    def diz(self, texto, dia):
        return responder(self.fin, texto, dia)

    def confere(self, hoje):
        """Soma do que o bot promete == o que resta."""
        p, s = self.fin.situacao(hoje)
        futuro = sum(e.cota(self.fin.cfg, p, d) for d in p.dias() if d > hoje)
        self.assertAlmostEqual(s.disponivel + futuro + self.fin._a_alocar(p, s), s.restante_ciclo, delta=0.05, msg=str(hoje))
        return p, s


class TestInicioDepoisDeLiberar(Base):
    def test_inicio_descarta_as_liberacoes_de_antes(self):
        self.diz("/inicio 1200", date(2026, 12, 12))
        self.diz("100 mercado", date(2026, 12, 14))
        h = date(2026, 12, 28)
        self.assertIn("liberados", self.diz("/alocar", h))
        self.diz("30 bar", h)
        r = self.diz("/inicio 500", h)
        p, s = self.confere(h)
        self.assertAlmostEqual(s.cota_hoje, 500 / len(p.dias()), delta=20)
        self.assertEqual(p.extras, {})
        self.assertIn("já descontei R$ 30,00", r)
        self.assertIn("/inicio 530", r)

    def test_dado_antigo_ja_errado_se_corrige_sozinho(self):
        self.diz("/inicio 1200", date(2026, 12, 12))
        h = date(2026, 12, 28)
        self.diz("/inicio 500", h)
        ini = e.ciclo_de(h, self.fin.cfg.dia_pagamento).inicio
        self.fin.db.set_opcao(f"alocado:{ini.isoformat()}", json.dumps([["2026-12-21", 470.24]]))
        self.confere(h)

    def test_liberar_depois_do_inicio_continua_valendo(self):
        self.diz("/inicio 1200", date(2026, 12, 12))
        self.assertIn("liberados", self.diz("/alocar", date(2026, 12, 21)))
        self.assertTrue(self.confere(date(2026, 12, 22))[0].extras)

    def test_inicio_no_domingo_descarta_a_liberacao_que_valeria_na_segunda(self):
        self.diz("/inicio 1200", date(2026, 12, 12))
        dom = date(2026, 12, 27)
        self.diz("/alocar", dom)
        self.diz("/inicio 500", dom)
        self.confere(date(2026, 12, 28))

    def test_bonus_de_antes_do_inicio_nao_soma_de_novo(self):
        h = date(2026, 12, 14)
        self.diz("/renda 300 freela bonus", h)
        self.diz("/inicio 500", h)
        self.assertAlmostEqual(self.confere(h)[1].restante_ciclo, 500, delta=0.01)
        self.diz("/renda 200 freela bonus", h)
        self.assertAlmostEqual(self.confere(h)[1].restante_ciclo, 700, delta=0.01)

    def test_inicio_gastei_e_gasto_atrasado_depois_de_liberar(self):
        for texto in ("/inicio gastei 200", "ontem 200 mercado"):
            with self.subTest(texto):
                self.setUp()
                self.diz("/inicio 1200", date(2026, 12, 12))
                seg = date(2026, 12, 28)
                self.diz("/alocar", seg)
                self.diz(texto, seg)
                self.confere(seg)


class TestLiberar(Base):
    SEG = date(2026, 12, 21)   # ciclo de 04/12 a 04/01

    def setUp(self):
        super().setUp()
        self.diz("/inicio 1200", date(2026, 12, 12))

    def test_semana_vale_so_ate_domingo(self):
        qua = date(2026, 12, 23)
        antes = self.confere(qua)[1].disponivel
        r = self.diz("/alocar 50 semana", qua)
        self.assertIn("até Dom 27/12 (5 dias)", r)
        self.assertAlmostEqual(self.confere(qua)[1].disponivel, antes + 10, delta=0.02)
        p, _ = self.confere(date(2026, 12, 28))
        self.assertEqual(max(p.extras), date(2026, 12, 27))

    def test_semana_sem_valor_libera_tudo(self):
        p, s = self.fin.situacao(self.SEG)
        guardada = self.fin._a_alocar(p, s)
        self.diz("/liberar semana", self.SEG)
        p, s = self.confere(self.SEG)
        self.assertAlmostEqual(sum(p.extras.values()), guardada, delta=0.01)
        self.assertLess(self.fin._a_alocar(p, s), 1)

    def test_no_domingo_vale_a_semana_que_comeca_amanha(self):
        r = self.diz("/liberar semana", date(2026, 12, 20))
        self.assertIn("até Dom 27/12", r)
        self.assertIn("Amanhã, 21/12: R$", r)
        self.assertEqual(min(self.fin.situacao(self.SEG)[0].extras), self.SEG)

    def test_semana_que_atravessa_o_salario_para_na_vespera(self):
        fim = self.fin.situacao(self.SEG)[0].ciclo.fim
        seg = fim - timedelta(days=fim.weekday())
        self.assertLess(fim.weekday(), 6)
        r = self.diz("/liberar semana", seg)
        self.assertIn(fim.strftime("%d/%m"), r)
        self.assertIn("véspera do salário", r)
        self.assertEqual(max(self.confere(seg)[0].extras), fim)

    def test_sem_semana_vai_ate_o_salario(self):
        r = self.diz("/liberar", self.SEG)
        self.assertIn("véspera do salário", r)
        p, _ = self.confere(self.SEG)
        self.assertEqual(max(p.extras), p.ciclo.fim)

    def test_pedido_que_nao_entende_nao_libera(self):
        for texto in ("/liberar abc", "/liberar 50 abc", "/liberar -5", "/liberar 0"):
            self.assertIn("Uso:", self.diz(texto, self.SEG), texto)
        self.assertEqual(self.fin.situacao(self.SEG)[0].extras, {})

    def test_texto_diz_que_esta_fora_do_dia_e_como_usar(self):
        for txt in (self.diz("/hoje", self.SEG), self.fin.texto_domingo(date(2026, 12, 20))):
            self.assertIn("Sobra guardada", txt)
            self.assertIn("/liberar", txt)
            self.assertNotIn("a alocar", txt)

    def test_historias_aleatorias_nunca_prometem_mais_do_que_resta(self):
        for semente in range(40):
            self.setUp()
            rnd, feito = random.Random(semente), []
            for i in range(24):
                d = date(2026, 12, 12) + timedelta(days=i)
                for _ in range(rnd.randint(0, 2)):
                    m = rnd.choice([f"{rnd.randint(5, 90)} bar", "ontem 60 mercado", "/liberar", "/liberar semana", "/alocar 20 semana",
                                    f"/inicio {rnd.randint(200, 900)}", "/renda 80 freela bonus", "/inicio gastei 40", "/desfazer"])
                    feito.append((f"{d:%d/%m}", m))
                    self.diz(m, d)
                if d.weekday() < 6 and d <= self.fin.situacao(d)[0].ciclo.fim:   # domingo já conta o que só vale na segunda
                    with self.subTest(semente=semente, feito=feito):
                        self.confere(d)


if __name__ == "__main__":
    unittest.main()
