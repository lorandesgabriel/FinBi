import unittest
from datetime import date, timedelta
from pathlib import Path

from financas import engine as e
from financas.app import Financas
from financas.config import carregar
from financas.db import DB
from tests import CONFIG

ROOT = Path(__file__).parent.parent


class TestCiclo(unittest.TestCase):
    def test_pagamento_no_domingo_antecipa_para_sexta(self):
        # 27/09/2026 é domingo
        self.assertEqual(e.dia_pagamento(2026, 9, 27), date(2026, 9, 25))

    def test_ciclo_atual(self):
        c = e.ciclo_de(date(2026, 10, 15), 27)
        self.assertEqual(c.inicio, date(2026, 9, 25))
        self.assertEqual(c.fim, date(2026, 10, 26))  # 27/10/2026 é terça
        self.assertEqual(c.chave, (2026, 9))

    def test_dia_do_pagamento_abre_ciclo(self):
        c = e.ciclo_de(date(2026, 10, 27), 27)
        self.assertEqual(c.inicio, date(2026, 10, 27))

    def test_natal_no_fim_de_semana_antecipa_para_dia_24(self):
        # 27/12/2026 é domingo; sexta 25 é Natal → quinta 24
        self.assertEqual(e.dia_pagamento(2026, 12, 27), date(2026, 12, 24))

    def test_virada_de_ano(self):
        c = e.ciclo_de(date(2027, 1, 5), 27)
        self.assertEqual(c.chave, (2026, 12))


class TestCalculo(unittest.TestCase):
    def setUp(self):
        self.cfg, _ = carregar(CONFIG)
        self.c = e.ciclo_de(date(2026, 10, 15), 27)
        self.p = e.montar_plano(self.cfg, self.c)

    def test_livre(self):
        self.assertAlmostEqual(self.p.livre, 3250)   # 5.000 − 1.750 de fixos

    def test_cotas_somam_livre(self):
        total = sum(e.cota(self.cfg, self.p, d) for d in self.c.dias())
        self.assertAlmostEqual(total, 3250)

    def test_fixo_datado_so_muda_a_partir_do_ciclo(self):
        from dataclasses import replace
        desde = date(2026, 12, 24)
        cfg = replace(self.cfg, fixos={**self.cfg.fixos, "x": 47.0},
                      fixos_mudancas=[*self.cfg.fixos_mudancas, (desde, "x", 65.0)])
        antes = e.ciclo_de(date(2026, 12, 20), 27)
        depois = e.ciclo_de(desde, 27)
        self.assertEqual(cfg.fixos_em(antes)["x"], 65.0)
        self.assertEqual(cfg.fixos_em(depois)["x"], 47.0)
        base = self.cfg.total_fixos_em(antes) - self.cfg.total_fixos_em(depois)
        self.assertAlmostEqual(cfg.total_fixos_em(antes) - cfg.total_fixos_em(depois), base + 18.0)
        # o ciclo antigo perde 65 de livre; o novo, só 47
        self.assertAlmostEqual(e.montar_plano(self.cfg, antes).livre - e.montar_plano(cfg, antes).livre, 65.0)
        self.assertAlmostEqual(e.montar_plano(self.cfg, depois).livre - e.montar_plano(cfg, depois).livre, 47.0)

    def test_sabado_vale_dobro_da_segunda(self):
        sab, seg = date(2026, 10, 17), date(2026, 10, 19)
        self.assertAlmostEqual(e.cota(self.cfg, self.p, sab), 2 * e.cota(self.cfg, self.p, seg))

    def test_faixa_igual_divide_por_igual_sem_mudar_o_resto(self):
        from dataclasses import replace
        a, b = date(2026, 10, 16), date(2026, 10, 22)   # qui a qua
        cfg = replace(self.cfg, iguais=[(a, b)])
        cotas = [e.cota(cfg, self.p, a + timedelta(days=i)) for i in range(7)]
        self.assertTrue(all(abs(x - cotas[0]) < 1e-9 for x in cotas))
        self.assertAlmostEqual(sum(cotas), sum(e.cota(self.cfg, self.p, a + timedelta(days=i)) for i in range(7)))
        fora = date(2026, 10, 23)
        self.assertAlmostEqual(e.cota(cfg, self.p, fora), e.cota(self.cfg, self.p, fora))

    def test_faixa_igual_nao_acumula_estouro(self):
        from dataclasses import replace
        fim = self.c.fim
        a = fim - timedelta(days=3)          # 4 dias por igual até o fim do ciclo
        cfg = replace(self.cfg, iguais=[(a, fim)], carrego=1.0)   # sem sobra "a alocar"
        ontem = a - timedelta(days=1)
        gastos = {ontem: 1000.0}
        s = e.situacao(cfg, self.p, gastos, a)
        resta = self.p.livre - 1000.0
        self.assertAlmostEqual(s.disponivel, resta / 4)
        self.assertAlmostEqual(s.acumulado_ontem, 0.0)
        s2 = e.situacao(cfg, self.p, {**gastos, a: 50.0}, a + timedelta(days=1))
        self.assertAlmostEqual(s2.disponivel, (resta - 50) / 3)

    def test_sobra_passa_para_o_dia_seguinte(self):
        d1 = self.c.inicio
        d2 = d1 + timedelta(days=1)
        cota1 = e.cota(self.cfg, self.p, d1)
        s = e.situacao(self.cfg, self.p, {d1: cota1 - 30}, d2)
        self.assertAlmostEqual(s.acumulado_ontem, 30)
        self.assertAlmostEqual(s.disponivel, e.cota(self.cfg, self.p, d2) + 30)

    def test_margem_estresse_degraus_ordenados(self):
        hoje = date(2026, 10, 20)
        s = e.situacao(self.cfg, self.p, {}, hoje)
        m = e.margem_estresse(self.cfg, self.p, s)
        self.assertLessEqual(m.conforto, m.moderado)
        self.assertLessEqual(m.moderado, m.teto)
        self.assertAlmostEqual(m.conforto, s.disponivel)
        self.assertAlmostEqual(m.teto, s.restante_ciclo)
        # no moderado, cada dia futuro mantém ao menos o piso da cota média
        ef = e.efeito_gasto_extra(s, m.moderado, m.dias_futuros)
        self.assertGreaterEqual(ef["restante"], m.piso * m.cota_media * m.dias_futuros - 0.01)

    def test_gasto_alem_do_teto_vira_arrocho(self):
        hoje = date(2026, 10, 20)
        s = e.situacao(self.cfg, self.p, {}, hoje)
        ef = e.efeito_gasto_extra(s, s.restante_ciclo + 300, 6, 3)
        self.assertAlmostEqual(ef["estouro"], 300)
        self.assertAlmostEqual(ef["arrocho_por_ciclo"], 100)
        self.assertEqual(ef["por_dia"], 0.0)

    def test_redistribuido_fecha_no_zero(self):
        # se gastar sempre o redistribuído, termina o ciclo com ~0
        gastos = {}
        for d in self.c.dias():
            s = e.situacao(self.cfg, self.p, gastos, d)
            gastos[d] = s.redistribuido
        s = e.situacao(self.cfg, self.p, gastos, self.c.fim)
        self.assertAlmostEqual(s.restante_ciclo, 0, places=6)

    def test_parcela_reduz_livre_por_n_ciclos(self):
        p = e.Parcela("celular", 150, 2, date(2026, 10, 15))
        cfg = e.Config(27, 5600, {"x": 1800}, self.cfg.pesos, parcelas=[p])
        c1 = self.c
        c2 = e.ciclo_seguinte(c1, 27)
        c3 = e.ciclo_seguinte(c2, 27)
        self.assertAlmostEqual(e.montar_plano(cfg, c1).livre, 3650)
        self.assertAlmostEqual(e.montar_plano(cfg, c2).livre, 3650)
        self.assertAlmostEqual(e.montar_plano(cfg, c3).livre, 3800)

    def test_inicio_parcial(self):
        hoje = date(2026, 10, 15)
        p = e.montar_plano(self.cfg, self.c, ajuste=(hoje, 1200))
        gastos = {date(2026, 10, 1): 999}  # antes do ajuste: ignorado
        s = e.situacao(self.cfg, p, gastos, hoje)
        self.assertAlmostEqual(s.restante_ciclo, 1200)
        self.assertEqual(s.dias_restantes, 12)


class TestParse(unittest.TestCase):
    H = date(2026, 10, 15)

    def test_simples(self):
        l = e.parse_lancamento("35 bar", self.H)
        self.assertEqual((l.valor, l.descricao, l.categoria), (35, "bar", "Rolê"))

    def test_virgula_e_cartao(self):
        l = e.parse_lancamento("uber 22,50 nubank", self.H)
        self.assertEqual((l.valor, l.categoria, l.cartao), (22.5, "Transporte", "nubank"))

    def test_milhar(self):
        self.assertEqual(e.parse_lancamento("1.250,90 notebook", self.H).valor, 1250.9)

    def test_dividido(self):
        l = e.parse_lancamento("150 bar -50 joão", self.H)
        self.assertEqual((l.valor, l.receber_valor, l.receber_de), (100, 50, "joão"))

    def test_ontem(self):
        self.assertEqual(e.parse_lancamento("ontem 80 rolê", self.H).data, date(2026, 10, 14))

    def test_vr(self):
        l = e.parse_lancamento("vr 45 almoço", self.H)
        self.assertTrue(l.vr)
        self.assertEqual(l.valor, 45)

    def test_sem_valor(self):
        self.assertIsNone(e.parse_lancamento("oi tudo bem", self.H))

    def test_categorias_novas(self):
        self.assertEqual(e.categorizar("capinha"), "Compras")
        self.assertEqual(e.categorizar("açaí"), "Restaurante")
        self.assertEqual(e.categorizar("IFOOD*LOJA"), "Delivery")  # nome de maquininha
        self.assertEqual(e.categorizar("coisa estranha"), "Outros")

    def test_categoria_de_descricao_do_banco(self):
        self.assertEqual(e.categorizar("DL *UberRidesSao PauloBR"), "Transporte")  # cidade colada no nome
        self.assertEqual(e.categorizar("DL*UberRidesSao PauloBR"), "Transporte")
        self.assertEqual(e.categorizar("99*SAO PAULOBR"), "Transporte")
        self.assertEqual(e.categorizar("99Food *Restaurante ExemploSao PauloBR"), "Delivery")
        self.assertEqual(e.categorizar("Hotel Uberlandia"), "Viagem")  # "uber" dentro de outra palavra não conta
        self.assertEqual(e.categorizar("Uberaba Tintas"), "Outros")


class TestApp(unittest.TestCase):
    def setUp(self):
        cfg, ex = carregar(CONFIG)
        self.f = Financas(cfg, ex, DB(":memory:"))
        self.h = date(2026, 10, 15)

    def test_fluxo(self):
        self.assertIn("Disponível", self.f.texto_hoje(self.h))
        self.assertIn("✅", self.f.registrar("35 bar", self.h))
        self.assertIn("~R$ 5,00/dia", self.f.parcela_nova(["1500", "10", "celular"], self.h))
        self.assertIn("faltam 9", self.f.texto_parcelas(self.h))
        self.f.parcela_existente(["150", "8", "notebook"], self.h)
        self.assertIn("Parcelas", self.f.texto_ciclo(self.h))
        self.assertIn("fim de semana", self.f.texto_fds(self.h))
        self.f.registrar("150 bar -50 joão", self.h)
        self.assertIn("joão", self.f.texto_receber().lower())
        self.assertIn("ajustado", self.f.inicio(["restante", "1200"], self.h))


class TestModelo(unittest.TestCase):
    def setUp(self):
        cfg, ex = carregar(CONFIG)
        self.f = Financas(cfg, ex, DB(":memory:"))

    def test_arrocho_divide_deficit_em_3_ciclos(self):
        h = date(2026, 10, 15)
        self.f.inicio(["restante", "750"], h)
        self.f.registrar("1350 viagem", h)                 # fecha o ciclo em −600
        novo = date(2026, 10, 27)
        p = self.f.plano(novo)
        self.assertAlmostEqual(p.arrocho, 200)
        # 5000 − 1750 fixos − 150 imprevistos − 200 arrocho
        self.assertAlmostEqual(p.livre, 2900)
        self.assertIn("Recalendarizado", self.f.texto_hoje(novo))
        for d, esperado in ((date(2026, 11, 27), 200), (date(2026, 12, 24), 200), (date(2027, 1, 27), 0)):
            self.assertAlmostEqual(self.f.plano(d).arrocho, esperado, msg=str(d))

    def test_sobra_vai_para_o_cofre(self):
        h = date(2026, 10, 15)
        self.f.inicio(["restante", "750"], h)
        self.f.registrar("500 mercado", h)
        self.assertAlmostEqual(self.f.historico(date(2026, 10, 27)).cofre, 250)
        self.assertEqual(self.f.plano(date(2026, 10, 27)).arrocho, 0)

    def test_fundo_de_imprevistos(self):
        d = date(2026, 10, 28)
        self.assertAlmostEqual(self.f.historico(d).fundo, 150)
        # fundo com 150: adianta o depósito do próximo ciclo (mais 150) e o resto sai do dia
        resp = self.f.registrar("multa 350", d)
        self.assertIn("300,00 saiu do Fundo de Imprevistos", resp)
        self.assertIn("150,00 foram adiantados do depósito de 27/11", resp)
        self.assertIn("50,00 saiu do valor do dia", resp)
        _, s = self.f.situacao(d)
        self.assertAlmostEqual(s.gasto_ciclo, 50)
        self.assertAlmostEqual(self.f.historico(d).fundo, -150)
        self.assertAlmostEqual(self.f.historico(date(2026, 11, 27)).fundo, 0)   # o depósito de 27/11 zera
        # já adiantado: o próximo imprevisto sai todo do dia
        self.assertIn("40,00 saiu do valor do dia", self.f.registrar("multa 40", d))
        # aporta até a meta e para
        self.assertAlmostEqual(self.f.plano(date(2027, 1, 27)).imprevisto, 150)

    def test_ferias_no_hoje(self):
        from financas.config import Ferias
        self.f.ex.ferias = Ferias(date(2026, 11, 23), date(2026, 11, 27), recibo=1500.00, adiantado=700,
                                  mostrar_ate=date(2026, 11, 30))
        sal = date(2026, 11, 27)
        self.assertEqual(self.f._linhas_ferias(date(2026, 11, 1), sal), [])           # antes da janela de 14 dias
        antes = self.f._linhas_ferias(date(2026, 11, 19), sal)
        self.assertEqual(antes[0], "🏖 Férias em 4 dias (23/11–27/11)")
        self.assertEqual(antes[1], "   Extra das férias: R$ 800,00 parado para a viagem")
        self.assertEqual(self.f._linhas_ferias(date(2026, 11, 22), sal)[0], "🏖 Férias amanhã (23/11–27/11)")
        self.assertIn("dia 2 de 5", self.f._linhas_ferias(date(2026, 11, 24), sal)[0])
        depois = self.f._linhas_ferias(date(2026, 11, 29), sal)
        self.assertIn("acabaram", depois[0])
        self.assertIn("sem destino", depois[1])
        self.assertEqual(self.f._linhas_ferias(date(2026, 12, 1), sal), [])
        self.f.ex.ferias.extra_usado = 350
        self.assertIn("R$ 450,00", self.f._linhas_ferias(date(2026, 11, 19), sal)[1])
        self.assertIn("🏖", self.f.texto_hoje(date(2026, 11, 19)))

    def test_fundo_para_de_aportar_na_meta(self):
        h = self.f.historico(date(2027, 10, 27))   # 12 ciclos depois
        self.assertAlmostEqual(h.fundo, 1500)
        self.assertEqual(h.plano.imprevisto, 0)

    def test_pista(self):
        t = self.f.texto_pista()
        self.assertIn("5,0 meses", t)            # 20.000 / 4.000
        self.assertIn("faltam R$ 16.000,00", t)  # meta 9 meses = 36.000

    def test_alerta_precoce(self):
        d = date(2026, 10, 28)                   # 2º dia do ciclo
        resp = self.f.registrar("1200 viagem", d)
        self.assertIn("Alerta precoce", resp)
        self.assertNotIn("Alerta precoce", self.f.registrar("10 uber", d))  # avisa só ao cruzar

    def test_espelho(self):
        d = date(2026, 10, 28)
        self.f.registrar("220 bar", d)
        self.assertIn("1.1% do carro", self.f.texto_ciclo(d))   # 220 / 20.000
        self.f.db.set_opcao("espelho", "0")   # o /espelho saiu (07/12); a chave antiga ainda desliga
        self.assertNotIn("do carro", self.f.texto_ciclo(d))

    def test_lembrete_plr(self):
        self.assertIn("PLR em abr", self.f.texto_plr(date(2027, 2, 1)))
        self.assertIn("PLR em set", self.f.texto_plr(date(2027, 7, 1)))
        self.assertIsNone(self.f.texto_plr(date(2027, 3, 1)))

    def test_semana(self):
        seg = date(2026, 11, 9)
        self.f.registrar("100 bar", date(2026, 11, 7))
        t = self.f.texto_semana(seg)
        self.assertIn("02/11 a 08/11", t)
        self.assertIn("sobrou", t)


if __name__ == "__main__":
    unittest.main()


class TestFolgaEstatistica(unittest.TestCase):
    def test_folga_com_descricao_entra_nas_estatisticas_sem_mexer_no_dia(self):
        cfg, ex = carregar(CONFIG)
        fin = Financas(cfg, ex, DB(":memory:"))
        hoje = date(2026, 11, 2)
        fin.db.set_opcao("folga", "240")
        antes = fin.situacao(hoje)[1].gasto_ciclo
        r = fin.folga(["-116,52", "almoço", "bia", "hoi"], hoje)
        self.assertIn("estatísticas", r)
        self.assertEqual(fin._folga(), 123.48)
        self.assertEqual(fin.situacao(hoje)[1].gasto_ciclo, antes)       # o dia não mexe
        cats = dict((c, t) for c, t, _ in fin.db.categorias_com_vr(date(2026, 10, 27), hoje))
        self.assertAlmostEqual(sum(cats.values()), 116.52)               # mas as estatísticas contam
        self.assertEqual(sum(v for _, _, v in fin.db.categorias_com_vr(date(2026, 10, 27), hoje)), 0)


class TestBalanco(unittest.TestCase):
    def test_resumo_separa_carteiras_e_conta_cota(self):
        from dataclasses import replace
        from financas.balanco import resumo_ciclo
        cfg, _ = carregar(CONFIG)
        cfg = replace(cfg, iguais=[])
        ini, fim = date(2026, 11, 2), date(2026, 11, 8)   # seg a dom
        gastos = [(date(2026, 11, 2), 50.0, "almoço", "Restaurante", 0, 0),
                  (date(2026, 11, 7), 150.0, "bar", "Rolê", 0, 0),
                  (date(2026, 11, 7), 30.0, "vr", "Restaurante", 1, 0),
                  (date(2026, 11, 3), 40.0, "va", "Mercado", 2, 0),
                  (date(2026, 11, 4), 99.0, "fundo", "Imprevisto", 0, 1),
                  (date(2026, 11, 20), 500.0, "fora", "Rolê", 0, 0)]
        r = resumo_ciclo(cfg, ini, fim, 700.0, gastos)
        self.assertEqual((r.gasto, r.vr, r.va, r.resultado), (200.0, 30.0, 40.0, 500.0))
        self.assertAlmostEqual(sum(r.cota.values()), 700.0)
        self.assertEqual(r.categorias[0][0], "Rolê")
        self.assertEqual(len(r.grandes), 1)
        self.assertEqual(r.fds(), (150.0, 50.0))


class TestInsights(unittest.TestCase):
    def test_estouro_de_pontuais_e_limpeza(self):
        from dataclasses import replace
        from financas.balanco import resumo_ciclo
        from financas import insights as ins
        cfg, _ = carregar(CONFIG)
        cfg = replace(cfg, iguais=[])
        ini, fim = date(2026, 11, 2), date(2026, 11, 15)
        gastos = [(ini + timedelta(days=i), 50.0, "almoço", "Restaurante", 0, 0) for i in range(14)]
        gastos.append((date(2026, 11, 7), 400.0, "Pagamento de Pix QR Code BUS SERVICOS", "Viagem", 0, 0))
        r = resumo_ciclo(cfg, ini, fim, 1100.0, gastos)
        r.extras = 400.0
        titulos = {t: x for t, x, _ in ins.gerar(r, (1500.0, 27))}
        self.assertIn("faltariam R$ 400,00", titulos["O resultado real"])
        self.assertIn("Empatado", titulos["O dia a dia cabe no salário?"])
        self.assertIn("pontuais", titulos["A alavanca"])
        self.assertIn("+R$ 150,00", titulos["Daqui pra frente"])
        self.assertEqual(ins.limpo("Pagamento de Pix QR Code BUS SERVICOS"), "BUS SERVICOS")
