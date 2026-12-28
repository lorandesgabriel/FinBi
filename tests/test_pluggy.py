from tests import CONFIG
import os, re, sys, tempfile, unittest
from datetime import date, datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from financas.app import Financas  # noqa: E402
from financas.config import carregar  # noqa: E402
from financas.db import DB  # noqa: E402
from financas.engine import Lancamento  # noqa: E402
from financas.pluggy import Pluggy, PluggyErro, Transacao, casar, eh_estorno, normalizar  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from financas import engine as e  # noqa: E402

HOJE = date(2026, 11, 5)


def raw(i, d, desc, amount, tipo, cat=""):
    return {"id": i, "date": f"{d}T03:00:00.000Z", "description": desc, "amount": amount,
            "type": tipo, "category": cat}


class TestNormalizar(unittest.TestCase):
    def test_compra_no_cartao(self):
        t = normalizar(raw("1", "2026-11-03", "IFOOD", 45.5, "DEBIT", "Food delivery"), "CREDIT_CARD",
                       "ITAU MASTERCARD PLATINUM")
        self.assertEqual((t.valor, t.origem, t.cartao), (45.5, "cartao", "itau"))

    def test_ignora_fatura_estorno_investimento_e_entrada(self):
        casos = [(raw("a", "2026-11-03", "Pagamento fatura", -300, "CREDIT", "Credit card payment"), "CREDIT_CARD"),
                 (raw("b", "2026-11-03", "estorno", -20, "CREDIT"), "CREDIT_CARD"),
                 (raw("c", "2026-11-03", "Aplicação RDB", -500, "DEBIT", "Automatic investment"), "CHECKING_ACCOUNT"),
                 (raw("d", "2026-11-03", "Salário", 5000, "CREDIT"), "CHECKING_ACCOUNT"),
                 (raw("e", "2026-11-03", "Pix p/ mim", -100, "DEBIT", "Same person transfer"), "CHECKING_ACCOUNT")]
        for r, sub in casos:
            self.assertIsNone(normalizar(r, sub), r["description"])

    def test_pix_e_boleto_na_conta(self):
        pix = normalizar(raw("p", "2026-11-03", "Pix enviado Joao", -80, "DEBIT", "Transfer - PIX"), "CHECKING_ACCOUNT")
        bol = normalizar(raw("q", "2026-11-03", "Pagamento de boleto", -1300, "DEBIT"), "CHECKING_ACCOUNT")
        self.assertEqual((pix.valor, pix.origem, pix.boleto), (80, "conta", False))
        self.assertTrue(bol.boleto)


class TestCasar(unittest.TestCase):
    def t(self, pid, d, v):
        return Transacao(pid, d, "x", v, "cartao", "", "")

    def test_casa_por_valor_e_data(self):
        pares, sem = casar([self.t("a", date(2026, 11, 3), 45.5)], [(1, date(2026, 11, 4), 45.5, 0)])
        self.assertEqual(pares, {"a": 1})
        self.assertEqual(sem, [])

    def test_sua_parte_quando_amigo_deve(self):
        pares, _ = casar([self.t("a", date(2026, 11, 3), 150)], [(7, date(2026, 11, 3), 100, 50)])
        self.assertEqual(pares, {"a": 7})

    def test_um_gasto_casa_com_uma_transacao_so(self):
        pares, sem = casar([self.t("a", date(2026, 11, 3), 30), self.t("b", date(2026, 11, 3), 30)],
                           [(1, date(2026, 11, 3), 30, 0)])
        self.assertEqual(len(pares), 1)
        self.assertEqual(len(sem), 1)

    def test_data_longe_nao_casa(self):
        _, sem = casar([self.t("a", date(2026, 11, 3), 30)], [(1, date(2026, 11, 20), 30, 0)])
        self.assertEqual(len(sem), 1)

    def test_valor_arredondado_casa(self):
        # banco 21,61; você lançou 21,70
        pares, sem = casar([self.t("a", date(2026, 10, 15), 21.61)], [(1, date(2026, 10, 15), 21.70, 0)])
        self.assertEqual(pares, {"a": 1})
        self.assertEqual(sem, [])

    def test_arredondado_para_cima_ate_um_real_casa(self):
        # banco 31,49; você lançou "hamburguer" 32 (diferença 0,51)
        d = date(2026, 11, 13)
        pares, sem = casar([self.t("a", d, 31.49)], [(165, d + timedelta(days=1), 32.0, 0)])
        self.assertEqual(pares, {"a": 165})
        _, sem = casar([self.t("a", d, 30.90)], [(165, d, 32.0, 0)])
        self.assertEqual(len(sem), 1)  # 1,10 de diferença já não casa

    def test_prefere_valor_mais_proximo(self):
        pares, _ = casar([self.t("a", date(2026, 10, 15), 20.0)],
                         [(1, date(2026, 10, 15), 20.4, 0), (2, date(2026, 10, 15), 20.1, 0)])
        self.assertEqual(pares, {"a": 2})

    def test_duas_cobrancas_da_mesma_loja_casam_com_o_total_lancado(self):
        # lavanderia 35 lançada à mão e o banco traz 2 × 17,50: não pode contar em dobro
        d = date(2026, 11, 10)
        pares, sem = casar([self.t("a", d, 17.5), self.t("b", d, 17.5)], [(143, d, 35.0, 0)])
        self.assertEqual(pares, {"a": 143, "b": 143})
        self.assertEqual(sem, [])

    def test_soma_nao_casa_lojas_diferentes_nem_valor_que_nao_bate(self):
        d = date(2026, 11, 10)
        outra = Transacao("b", d, "y", 17.5, "cartao", "", "")
        _, sem = casar([self.t("a", d, 17.5), outra], [(1, d, 35.0, 0)])
        self.assertEqual(len(sem), 2)
        _, sem = casar([self.t("a", d, 17.5), self.t("b", d, 17.5)], [(1, d, 50.0, 0)])
        self.assertEqual(len(sem), 2)

    def test_apple_pay_no_cartao_nao_casa_com_pix(self):
        # um Pix de R$ 20 não pode casar com uma compra de R$ 20,90 no cartão
        d = date(2026, 11, 29)
        pix = Transacao("p", d, "Pix Fulano", 20.0, "conta", "", "")
        _, sem = casar([pix], [(252, d, 20.90, 0, "latam")])
        self.assertEqual(sem, [pix])
        itau = Transacao("c", d, "LOJA X", 20.90, "cartao", "itau", "")
        pares, _ = casar([itau], [(252, d, 20.90, 0, "latam")])
        self.assertEqual(pares, {"c": 252})
        nub = Transacao("n", d, "WIX", 20.90, "cartao", "nubank", "")
        _, sem = casar([nub], [(252, d, 20.90, 0, "latam")])
        self.assertEqual(sem, [nub])

    def test_arredondado_so_casa_ate_um_dia(self):
        # 7,99 não pode casar com um gasto de 7,00 lançado dois dias depois
        d = date(2026, 11, 27)
        _, sem = casar([self.t("a", d, 7.99)], [(253, d + timedelta(days=2), 7.0, 0)])
        self.assertEqual(len(sem), 1)
        pares, _ = casar([self.t("a", d, 7.0)], [(253, d + timedelta(days=2), 7.0, 0)])
        self.assertEqual(pares, {"a": 253})  # valor exato segue casando até 3 dias

    def test_valor_bem_diferente_nao_casa(self):
        _, sem = casar([self.t("a", date(2026, 10, 15), 31.5)], [(1, date(2026, 10, 15), 17.3, 0)])
        self.assertEqual(len(sem), 1)


class BancoFalso:
    def __init__(self, trs, erro=None):
        self.trs, self.erro = trs, erro

    def transacoes(self, desde):
        if self.erro:
            raise PluggyErro(self.erro)
        return [t for t in self.trs if t.data >= desde]

    entradas_banco: list = []
    lido_em = None  # datetime que o banco "atualizou"

    def atualizado_ate(self):
        return self.lido_em

    lista_estornos: list = []

    def estornos(self, desde):
        return [x for x in self.lista_estornos if x[1] >= desde]

    def entradas(self, desde):
        if self.erro:
            raise PluggyErro(self.erro)
        return [x for x in self.entradas_banco if x[1] >= desde]


class TestFluxo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = DB(os.path.join(self.dir, "t.db"))
        cfg, ex = carregar(CONFIG)
        self.trs = [Transacao("a", date(2026, 11, 3), "IFOOD", 45.5, "cartao", "itau", ""),
                    Transacao("b", date(2026, 11, 4), "Pix enviado Joao", 80.0, "conta", "", ""),
                    Transacao("c", date(2026, 11, 2), "Pagamento de boleto", 1300.0, "conta", "", "", True)]
        self.banco = BancoFalso(self.trs)
        self.fin = Financas(cfg, ex, self.db, banco=self.banco)

    def tearDown(self):
        self.db.close()

    def test_compra_avisada_antes_chega_e_fica_fora_do_dia(self):
        # compra no cartão para um amigo: só as milhas contam
        self.assertIn("fica fora", self.fin.ignorar(["previsto", "900", "amigo"], HOJE))
        self.trs.append(Transacao("z", date(2026, 11, 4), "LOJA DO AMIGO", 912.40, "cartao", "itau", ""))
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        self.assertIn("ficou fora do dia", txt)
        self.assertNotIn("LOJA DO AMIGO", self.db.con.execute("SELECT group_concat(descricao) FROM gastos").fetchone()[0] or "")
        self.assertIn("IFOOD", txt)                                     # o resto segue normal
        self.trs.append(Transacao("w", date(2026, 11, 5), "OUTRA", 880.0, "cartao", "itau", ""))
        self.assertIn("OUTRA", self.fin.texto_conciliar(HOJE))          # o aviso vale para uma compra só

    def test_gasto_do_pra_viver_casa_com_o_banco_e_nao_volta_ao_dia(self):
        # a cobrança do banco não pode entrar de novo no dia
        self.fin.folga(["400"], HOJE)
        self.fin.folga(["-250,40", "passagem", "bus"], date(2026, 11, 4))
        self.trs.append(Transacao("bus", date(2026, 11, 4), "BUS SERVICOS", 250.40, "cartao", "itau", ""))
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        self.assertNotIn("BUS SERVICOS", txt)
        no_dia = self.db.con.execute("SELECT COUNT(*) FROM gastos WHERE vr = 0 AND valor = 250.40").fetchone()[0]
        self.assertEqual(no_dia, 0)
        self.assertIn("IFOOD", txt)                                     # o resto segue normal

    def test_previsto_pequeno_pega_o_valor_mais_perto(self):
        # o aviso do boné não pode ser levado por outra compra de valor parecido
        self.fin.ignorar(["previsto", "26,26", "boné"], HOJE)
        self.trs += [Transacao("food", date(2026, 11, 4), "99FOOD", 28.62, "cartao", "itau", ""),
                     Transacao("bone", date(2026, 11, 5), "PG *LOJA ABC 01/03", 26.27, "cartao", "itau", "")]
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        self.assertIn("ficou fora do dia", txt)
        self.assertIn("LOJA ABC", txt.split("ficou fora do dia")[1])
        self.assertIn("99FOOD", self.db.con.execute("SELECT group_concat(descricao) FROM gastos").fetchone()[0])

    def test_previsto_pequeno_nao_pega_valor_longe(self):
        self.fin.ignorar(["previsto", "26,26", "boné"], HOJE)
        self.trs.append(Transacao("food", date(2026, 11, 4), "99FOOD", 28.62, "cartao", "itau", ""))
        self.assertNotIn("ficou fora do dia", self.fin.texto_conciliar(HOJE, automatico=True))
        self.assertEqual(len(self.fin._previstos()), 1)                 # o aviso segue esperando

    def _numeros_citados(self, txt):
        return {int(x) for c in re.findall(r"/(?:lancar|ignorar)(?: desfazer)? ([\d ]+)", txt) for x in c.split()}

    def test_conciliar_com_um_item_mostra_so_o_numero_dele(self):
        self.fin.ignorar(["todos"], HOJE)   # gasta os primeiros números: o próximo item não é o 1
        self.trs.append(Transacao("n", date(2026, 11, 5), "PADARIA", 12.0, "cartao", "itau", ""))
        txt = self.fin.texto_conciliar(HOJE)
        n = self.db.bancarios_estado(["n"])["n"][0]
        self.assertGreater(n, 1)
        self.assertIn(f"Foi gasto? `/lancar {n}`", txt)
        self.assertIn(f"Não é para contar? `/ignorar {n}`", txt)
        self.assertEqual(self._numeros_citados(txt), {n})
        self.assertNotIn("todos", txt)
        self.assertIn("eu lanço sozinho às 20h.", txt)

    def test_conciliar_com_varios_diz_o_que_acontece_com_cada_um(self):
        self.trs += [Transacao("nova", date(2026, 11, 5), "LOJA 01/10", 50.0, "cartao", "itau", ""),
                     Transacao("velha", date(2026, 11, 5), "LOJA 03/10", 60.0, "cartao", "itau", "")]
        txt = self.fin.texto_conciliar(HOJE)
        n = {k: v[0] for k, v in self.db.bancarios_estado(["a", "b", "nova", "velha"]).items()}
        self.assertIn("/lancar todos", txt)
        self.assertLessEqual(self._numeros_citados(txt), set(n.values()))
        self.assertIn(f"lanço sozinho às 20h ({n['a']}, {n['b']})", txt)
        self.assertIn(f"espero você decidir ({n['nova']})", txt)
        self.assertIn(f"deixo de fora ({n['velha']})", txt)
        # e às 20h é isso mesmo que acontece
        auto = self.fin.texto_conciliar(HOJE, automatico=True)
        est = {k: v[1] for k, v in self.db.bancarios_estado(list(n)).items()}
        self.assertEqual(est, {"a": "lancado", "b": "lancado", "nova": "pendente", "velha": "ignorado"})
        self.assertIn(f"Compra nova? `/lancar {n['nova']}`", auto)
        self.assertIn(f"/ignorar desfazer {n['velha']}", auto)
        self.assertEqual(self._numeros_citados(auto), {n["nova"], n["velha"]})
        # o que já foi avisado não é mais lançado sozinho, e o texto não promete isso
        self.assertIn("Não lanço sozinho, espero você decidir.", self.fin.texto_conciliar(HOJE))

    def test_aviso_das_20h_ensina_a_apagar_com_o_numero_certo(self):
        self.fin.registrar("10 cafe", HOJE)
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        gid = int(re.search(r"/apagar (\d+)`", txt)[1])
        self.assertIn(f"• #{gid} ", txt)
        self.assertIn("Pix enviado Joao", self.fin.apagar([str(gid)]))
        self.assertNotIn("Joao", self.fin.texto_conciliar(HOJE))   # apagado não volta
        self.assertIn("Tudo que o banco registrou", self.fin.texto_conciliar(HOJE))

    def test_lancar_e_ignorar_dizem_como_voltar_atras(self):
        self.fin.texto_conciliar(HOJE)
        n = {k: v[0] for k, v in self.db.bancarios_estado(["a", "b"]).items()}
        self.assertRegex(self.fin.lancar([str(n["a"])], HOJE), r"Não era para contar\? `/apagar \d+`")
        self.assertIn(f"/ignorar desfazer {n['b']}", self.fin.ignorar([str(n["b"])], HOJE))
        self.assertIn("Nada pendente", self.fin.ignorar(["todos"], HOJE))

    def test_inicio_no_mesmo_dia_conta_o_gasto_do_dia_e_nao_busca_os_anteriores(self):
        """O que o README diz em "Contou duas vezes?"."""
        self.fin.inicio(["1150"], date(2026, 11, 4))
        txt = self.fin.texto_conciliar(HOJE)
        self.assertIn("Joao", txt)       # mesmo dia do /inicio
        self.assertNotIn("IFOOD", txt)   # véspera

    def test_sem_pluggy_configurada(self):
        self.fin.banco = None
        self.assertIn("não está ligada", self.fin.texto_conciliar(HOJE))
        self.assertEqual(self.fin.texto_conciliar(HOJE, automatico=True), "")

    def test_mostra_ate_quando_o_banco_foi_lido(self):
        self.banco.lido_em = datetime.now() - timedelta(hours=5)
        txt = self.fin.texto_conciliar(HOJE)
        self.assertIn("Banco lido até", txt)
        self.assertNotIn("parado", txt)

    def test_avisa_quando_o_banco_esta_parado(self):
        self.banco.lido_em = datetime.now() - timedelta(hours=40)
        self.assertIn("parado há mais de um dia", self.fin.texto_conciliar(HOJE))

    def test_reconhece_estorno_de_cartao(self):
        def cr(desc, valor=-10.0, cat="Transfers"):
            return {"description": desc, "amount": valor, "category": cat, "type": "CREDIT"}
        for desc in ("Estorno de Uber - NuPay", "CANCELAMENTO DE COMPRA - AmazonPrimeBR",
                     "CANCELAMENTO PARCIAL DE COMPRA - ODP-O", 'Crédito de "Google One"'):
            self.assertTrue(eh_estorno(cr(desc)), desc)
        for desc in ("PAGAMENTO COM SALDO", "Pagamento recebido", "Cashback",
                     "Estorno Mensalidade - Plano do cartão", "Redução Mensalidade - Plano do cartão"):
            self.assertFalse(eh_estorno(cr(desc)), desc)
        self.assertFalse(eh_estorno(cr("Estorno", cat="Credit card payment")))
        self.assertFalse(eh_estorno(cr("Estorno de Uber", valor=10.0)))  # compra, não devolução

    def _disponivel(self):
        return self.fin.situacao(HOJE)[1].disponivel

    def test_estorno_com_gasto_lancado_volta_ao_ciclo_uma_vez(self):
        self.fin.texto_conciliar(HOJE, automatico=True)
        self.db.add_gasto(Lancamento(12.94, "uber casa", "Transporte", "", HOJE))
        antes = self._disponivel()
        self.banco.lista_estornos = [("e1", HOJE, 12.94, "Estorno de Uber - NuPay")]
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        self.assertIn("voltou ao ciclo", txt)
        self.assertIn("uber casa", txt)
        self.assertAlmostEqual(self._disponivel(), antes + 12.94)
        self.assertEqual(self.fin.texto_conciliar(HOJE, automatico=True), "")  # não devolve duas vezes
        self.assertAlmostEqual(self._disponivel(), antes + 12.94)

    def test_estorno_fica_na_categoria_do_gasto_original(self):
        self.fin.texto_conciliar(HOJE, automatico=True)
        self.db.add_gasto(Lancamento(30.0, "almoço", "Restaurante", "itau", HOJE))
        self.banco.lista_estornos = [("e1", HOJE, 30.0, "CANCELAMENTO DE COMPRA - QUALQUER")]
        self.fin.texto_conciliar(HOJE, automatico=True)
        linha = self.db.con.execute("SELECT valor, categoria, cartao FROM gastos WHERE valor < 0").fetchone()
        self.assertEqual(linha, (-30.0, "Restaurante", "itau"))

    def test_dois_estornos_nao_usam_o_mesmo_gasto(self):
        self.fin.texto_conciliar(HOJE, automatico=True)
        self.db.add_gasto(Lancamento(12.94, "uber casa", "Transporte", "", HOJE))
        antes = self._disponivel()
        self.banco.lista_estornos = [("e1", HOJE, 12.94, "Estorno de Uber"), ("e2", HOJE, 12.94, "Estorno de Uber")]
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        self.assertIn("voltou ao ciclo", txt)
        self.assertIn("não achei gasto", txt)
        self.assertAlmostEqual(self._disponivel(), antes + 12.94)

    def test_estorno_sem_gasto_pergunta_e_nao_mexe_no_dia(self):
        self.fin.texto_conciliar(HOJE, automatico=True)
        antes = self._disponivel()
        self.banco.lista_estornos = [("e1", HOJE, 77.49, "CANCELAMENTO PARCIAL DE COMPRA - ODP")]
        self.assertIn("#1", self.fin.texto_conciliar(HOJE, automatico=True))
        self.assertAlmostEqual(self._disponivel(), antes)
        self.assertIn("voltou ao ciclo", self.fin.estorno(["1"], HOJE))
        self.assertAlmostEqual(self._disponivel(), antes + 77.49)
        self.assertIn("já está no ciclo", self.fin.estorno(["1"], HOJE))
        self.assertAlmostEqual(self._disponivel(), antes + 77.49)

    def test_estorno_de_fixo_nao_volta_para_o_dia(self):
        self.fin.texto_conciliar(HOJE, automatico=True)
        self.db.add_gasto(Lancamento(149.99, "coincidência", "Outros", "", HOJE))
        antes = self._disponivel()
        self.banco.lista_estornos = [("e1", HOJE, 149.99, "Estorno de Academia Teste")]
        self.assertIn("o dia não muda", self.fin.texto_conciliar(HOJE, automatico=True))
        self.assertAlmostEqual(self._disponivel(), antes)

    def test_desfazer_estorno_tira_do_ciclo_e_nao_volta_sozinho(self):
        self.fin.texto_conciliar(HOJE, automatico=True)
        gid = self.db.add_gasto(Lancamento(12.94, "uber casa", "Transporte", "", HOJE))
        antes = self._disponivel()
        self.banco.lista_estornos = [("e1", HOJE, 12.94, "Estorno de Uber")]
        self.fin.texto_conciliar(HOJE, automatico=True)
        self.db.add_gasto(Lancamento(5.0, "café", "Restaurante", "", HOJE))  # o estorno não é o último gasto
        self.assertIn("saiu do ciclo", self.fin.estorno(["desfazer", "1"], HOJE))
        self.assertAlmostEqual(self._disponivel(), antes - 5.0)
        self.assertEqual(self.fin.texto_conciliar(HOJE, automatico=True), "")
        self.assertAlmostEqual(self._disponivel(), antes - 5.0)
        self.assertIn("nada para desfazer", self.fin.estorno(["desfazer", "1"], HOJE))
        self.assertIsNotNone(self.db.con.execute("SELECT 1 FROM gastos WHERE id = ?", (gid,)).fetchone())

    def test_desfazer_comum_tambem_solta_o_estorno(self):
        self.fin.texto_conciliar(HOJE, automatico=True)
        self.db.add_gasto(Lancamento(12.94, "uber casa", "Transporte", "", HOJE))
        antes = self._disponivel()
        self.banco.lista_estornos = [("e1", HOJE, 12.94, "Estorno de Uber")]
        self.fin.texto_conciliar(HOJE, automatico=True)
        self.fin.desfazer()
        self.assertAlmostEqual(self._disponivel(), antes)
        self.assertIn("🙈 fora", self.fin.estorno([], HOJE))

    def test_gasto_negativo_nao_casa_com_o_banco(self):
        self.db.add_gasto(Lancamento(-0.20, "estorno", "Outros", "", HOJE))
        self.assertEqual(self.db.gastos_para_casar(HOJE, HOJE), [])

    def test_lista_de_estornos_e_uso(self):
        self.assertIn("Nenhum estorno", self.fin.estorno([], HOJE))
        self.assertIn("Não achei", self.fin.estorno(["9"], HOJE))
        self.assertIn("Uso", self.fin.estorno(["apagar", "1"], HOJE))
        self.assertIn("Diga qual", self.fin.estorno(["desfazer"], HOJE))

    def test_desfazer_ignorar_volta_para_o_conciliar(self):
        self.fin.texto_conciliar(HOJE)
        n = self.db.con.execute("SELECT n FROM bancarios WHERE descricao = 'IFOOD'").fetchone()[0]
        self.fin.ignorar([str(n)], HOJE)
        self.assertNotIn("IFOOD", self.fin.texto_conciliar(HOJE))
        self.assertIn("voltou", self.fin.ignorar(["desfazer", str(n)], HOJE))
        self.assertIn("IFOOD", self.fin.texto_conciliar(HOJE))
        self.assertIn("Não achei", self.fin.ignorar(["desfazer", str(n)], HOJE))  # já não está ignorado

    def test_fixo_no_cartao_e_iof_ficam_fora_da_lista(self):
        self.trs += [Transacao("x", date(2026, 11, 3), "SERVICO DIGITAL* ASSINATURA MENSAL", 117.04, "cartao", "itau", ""),
                     Transacao("y", date(2026, 11, 3), "IOF INTERNACIONAL - SERVICO DIGITAL* A", 4.10, "cartao", "itau", "")]
        txt = self.fin.texto_conciliar(HOJE)
        self.assertNotIn("SERVICO DIGITAL", txt)
        self.assertIn("IFOOD", txt)

    def test_rotina_avisa_banco_parado_uma_vez(self):
        self.fin.texto_conciliar(HOJE, automatico=True)  # lança o que havia
        self.banco.lido_em = (datetime.now() - timedelta(hours=40)).replace(second=0, microsecond=0)
        self.assertIn("não atualiza desde", self.fin.texto_conciliar(HOJE, automatico=True))
        self.assertEqual(self.fin.texto_conciliar(HOJE, automatico=True), "")  # mesma leitura: não repete
        self.banco.lido_em = datetime.now() - timedelta(hours=35)  # voltou e parou de novo
        self.assertIn("não atualiza desde", self.fin.texto_conciliar(HOJE, automatico=True))

    def test_rotina_nao_avisa_banco_em_dia(self):
        self.fin.texto_conciliar(HOJE, automatico=True)
        self.banco.lido_em = datetime.now() - timedelta(hours=5)
        self.assertEqual(self.fin.texto_conciliar(HOJE, automatico=True), "")

    def test_lista_pendentes_e_esconde_boleto(self):
        txt = self.fin.texto_conciliar(HOJE)
        self.assertIn("IFOOD", txt)
        self.assertIn("Joao", txt)
        self.assertNotIn("1.300", txt.split("boleto")[0])
        self.assertIn("1 boleto", txt)

    def test_gasto_ja_lancado_nao_aparece(self):
        self.fin.registrar("45,50 ifood itau", date(2026, 11, 3))
        txt = self.fin.texto_conciliar(HOJE)
        self.assertNotIn("IFOOD", txt)
        self.assertIn("Joao", txt)

    def test_lancar_cria_gasto_e_some_da_lista(self):
        self.fin.texto_conciliar(HOJE)
        resp = self.fin.lancar(["1"], HOJE)
        self.assertIn("1 lançado", resp)
        self.assertNotIn("IFOOD", self.fin.texto_conciliar(HOJE))
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0], 1)

    def test_lancar_duas_vezes_nao_duplica(self):
        self.fin.texto_conciliar(HOJE)
        n = self.db.con.execute("SELECT n FROM bancarios WHERE pid='a'").fetchone()[0]
        l = Lancamento(45.5, "IFOOD", "Comida", "itau", date(2026, 11, 3))
        self.assertIsNotNone(self.db.lancar_bancario(n, l))
        self.assertIsNone(self.db.lancar_bancario(n, l))
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0], 1)

    def test_desfazer_gasto_do_banco_nao_volta_na_conciliacao(self):
        self.fin.texto_conciliar(HOJE)
        self.fin.lancar(["1"], HOJE)
        self.fin.desfazer()
        self.assertNotIn("IFOOD", self.fin.texto_conciliar(HOJE))
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0], 0)

    def test_manual_depois_do_banco_avisa_duplicata(self):
        self.fin.texto_conciliar(HOJE)
        self.fin.lancar(["1"], HOJE)  # IFOOD 45,50 vindo do banco
        resp = self.fin.registrar("45 ifood", date(2026, 11, 3))
        self.assertIn("Parece repetir", resp)

    def test_manual_sem_relacao_nao_avisa(self):
        self.fin.texto_conciliar(HOJE)
        self.fin.lancar(["1"], HOJE)
        self.assertNotIn("Parece repetir", self.fin.registrar("12 cafe", date(2026, 11, 3)))

    def test_apple_pay_lancado_ontem_a_mao_casa_com_o_banco(self):
        # você digita "ontem 80 role" e o banco traz 80,00 com data de ontem: não duplica
        self.fin.registrar("ontem 80 role", HOJE)
        txt = self.fin.texto_conciliar(HOJE)
        self.assertNotIn("Joao", txt)

    def test_folga_define_desconta_e_aparece_no_hoje(self):
        self.fin.folga(["140"])
        self.assertIn("R$ 140", self.fin.texto_hoje(HOJE))
        self.fin.folga(["-60"])
        self.assertEqual(self.fin._folga(), 80.0)
        self.fin.folga(["-500"])
        self.assertEqual(self.fin._folga(), 0.0)
        self.assertNotIn("Dinheiro de viver", self.fin.texto_hoje(HOJE))

    def test_recat_move_outros_para_categoria_certa(self):
        self.db.add_gasto(Lancamento(46.0, "cervejas e petiscos casa amigo", "Outros", "", date(2026, 11, 4)))
        self.db.add_gasto(Lancamento(10.0, "xyzzy", "Outros", "", date(2026, 11, 4)))
        resp = self.fin.recategorizar(HOJE)
        self.assertIn("Rolê", resp)
        cats = dict(self.db.con.execute("SELECT descricao, categoria FROM gastos"))
        self.assertEqual(cats["cervejas e petiscos casa amigo"], "Rolê")
        self.assertEqual(cats["xyzzy"], "Outros")

    def test_categoria_pelas_palavras_novas_e_pelo_banco(self):
        self.assertEqual(self.fin.categoria_de("Lavanderia e Tinturaria Nova"), "Casa")
        self.assertEqual(self.fin.categoria_de("Mp nildobarbeari"), "Cuidados")
        self.assertEqual(self.fin.categoria_de("Emv Cptm"), "Transporte")
        self.assertEqual(self.fin.categoria_de("IFD*iFoodOsascoBR"), "Delivery")
        self.assertEqual(self.fin.categoria_de("Drogaria Sao Paulo Sa"), "Saúde")
        self.assertEqual(self.fin.categoria_de("JoseFulanoCIDADEBR", "Groceries"), "Mercado")  # do banco
        self.assertEqual(self.fin.categoria_de("PedroDosSantos", "Transfer - PIX"), "Outros")

    def test_apple_pay_pega_a_categoria_do_banco_pela_loja(self):
        self.db.con.execute("INSERT INTO bancarios (pid, data, valor, descricao, categoria, origem, cartao) "
                            "VALUES ('x1', '2026-11-04', 59, 'GELATO EXEMPLOSAO PAULOBR', 'Eating out', 'cartao', 'itau')")
        self.assertEqual(self.fin.categoria_de("Gelato Exemplo"), "Restaurante")
        self.assertEqual(self.fin.categoria_de("Gela"), "Outros")  # curto demais para comparar

    def test_recat_tudo_pega_ciclos_antigos(self):
        self.db.add_gasto(Lancamento(35.0, "lavanderia", "Outros", "", date(2026, 10, 20)))
        self.assertNotIn("lavanderia", self.fin.recategorizar(HOJE))
        self.assertIn("Casa", self.fin.recategorizar(HOJE, ["tudo"]))

    def test_ciclo_mostra_categorias_com_vr(self):
        self.fin.registrar("40 almoço", date(2026, 11, 4))
        self.fin.registrar("vr 30 restaurante", date(2026, 11, 4))
        txt = self.fin.texto_ciclo(HOJE)
        self.assertIn("Restaurante: R$ 70,00 (VR R$ 30,00)", txt)

    def test_va_e_vr_saem_da_carteira_e_nao_do_dia(self):
        antes = self.fin.situacao(HOJE)[1].disponivel
        r1 = self.fin.registrar("va 80 mercado", HOJE)
        r2 = self.fin.registrar("vr 45 almoço", HOJE)
        self.assertIn("VA", r1)
        self.assertIn("R$ 720,00", r1)   # 800 - 80
        self.assertIn("R$ 955,00", r2)   # 1000 - 45
        self.assertEqual(self.fin.situacao(HOJE)[1].disponivel, antes)

    def test_acertar_saldo_com_o_app(self):
        self.fin.registrar("vr 30 almoço", HOJE)
        self.fin.set_carteira(1, ["266,28"], HOJE)
        self.assertIn("R$ 266,28", self.fin._texto_saldo(1, HOJE))
        self.fin.registrar("vr 10 cafe", HOJE)
        self.assertIn("R$ 256,28", self.fin._texto_saldo(1, HOJE))
        self.assertIn("R$ 1.256,28", self.fin._texto_saldo(1, date(2026, 11, 27)))  # ciclo novo: a sobra + o crédito

    def test_salario_depositado_ajusta_o_livre_do_ciclo(self):
        antes = self.fin.plano(HOJE).livre
        self.banco.entradas_banco = [("s1", date(2026, 10, 27), 5400.00, "SALARIO"),
                                     ("p1", date(2026, 10, 28), 300.00, "PIX recebido")]  # fora da faixa: ignorado
        txt = self.fin.detectar_salario(HOJE)
        self.assertIn("R$ 5.400,00", txt)
        self.assertAlmostEqual(self.fin.plano(HOJE).livre - antes, 5400.00 - self.fin.cfg_base.renda)
        self.assertIsNone(self.fin.detectar_salario(HOJE))   # achado uma vez, não consulta de novo

    def test_salario_adiantado_de_dezembro_conta_para_o_ciclo_seguinte(self):
        # dez/2026: salário (e 2ª parcela do 13º) em 18/12; o ciclo novo começa em 24/12
        dia = date(2026, 12, 24)
        c = e.ciclo_de(dia, self.fin.cfg_base.dia_pagamento)
        self.assertEqual(c.inicio, dia)
        self.banco.entradas_banco = [("t1", date(2026, 12, 18), 2559.48, "13 SALARIO"),  # fora da faixa
                                     ("s1", date(2026, 12, 18), 5835.93, "SALARIO")]
        self.assertIn("R$ 5.835,93", self.fin.detectar_salario(dia))
        self.assertEqual(self.fin.db.opcao("renda_ciclo:2026-12-24"), "5835.93")

    def test_salario_sem_deposito_nao_mexe(self):
        self.banco.entradas_banco = []
        self.assertIsNone(self.fin.detectar_salario(HOJE))

    def test_comando_salario_acerta_o_ciclo_e_ciclo_antigo_usa_renda_antes(self):
        from financas.rotas import responder
        self.assertIn("R$ 5.300,00", responder(self.fin, "/salario 5300", HOJE))
        self.assertAlmostEqual(self.fin.plano(HOJE).renda, 5300.0)
        c_ant = e.ciclo_de(date(2026, 10, 1), 27)
        self.assertEqual(self.fin._renda_do_ciclo(c_ant), 4800.0)   # renda_antes do config de teste

    def test_va_plano_soma_saldo_acertado_antes_dele(self):
        self.fin.set_carteira(2, ["307,21"], date(2026, 10, 5))   # ciclo anterior, antes do plano
        self.fin.va_meses(["3"], HOJE)
        self.assertIn("R$ 1.107,21 (", self.fin._texto_saldo(2, HOJE))   # 307,21 + crédito do ciclo

    def test_va_espalhado_em_3_meses(self):
        self.fin.va_meses(["3"], HOJE)
        self.fin.set_carteira(2, ["1848"], HOJE)   # 1.848: saldo qualquer
        ate = self.fin._va_ate(HOJE)
        self.assertEqual(ate, date(2027, 1, 26))
        self.assertIn(f"até {ate.strftime('%d/%m')}", self.fin._texto_saldo(2, HOJE))
        self.assertIn("contando +2 de R$ 800,00", self.fin._texto_saldo(2, HOJE))   # créditos de 27/11 e 27/12
        self.assertIn("R$ 41,54", self.fin._texto_saldo(2, HOJE))  # (1848 + 2×800) / 83 dias
        self.fin.registrar("va 48 mercado", HOJE)
        self.assertIn("R$ 1.800,00", self.fin._texto_saldo(2, HOJE))
        # ciclo seguinte: o saldo informado continua valendo e soma o crédito normal (800)
        self.assertIn("R$ 2.600,00", self.fin._texto_saldo(2, date(2026, 11, 27)))   # 1.800 + crédito de 800
        # depois do plano, a sobra continua no cartão: 1.800 + 3 créditos
        self.assertIn("R$ 4.200,00", self.fin._texto_saldo(2, date(2027, 1, 27)))

    def test_va_usar_limita_o_por_dia_do_ciclo(self):
        self.fin.va_meses(["3"], HOJE)
        self.fin.set_carteira(2, ["1848"], HOJE)   # 1.848: saldo qualquer
        self.fin.va_usar(["800"], HOJE)
        self.fin.registrar("va 24 mercado", HOJE)
        txt = self.fin._texto_saldo(2, HOJE)
        self.assertIn("R$ 1.824,00", txt)                 # saldo total
        self.assertIn("usar neste ciclo: R$ 776,00", txt)  # 800 - 24
        self.assertNotIn("usar neste", self.fin._texto_saldo(2, date(2026, 11, 27)))  # ciclo novo: volta ao plano

    def test_va_meses_pelo_comando(self):
        from financas.rotas import responder
        self.assertIn("espalhado por 3", responder(self.fin, "/va meses 3", HOJE))
        self.assertIn("desligado", responder(self.fin, "/va meses 1", HOJE))

    def test_hoje_enxuto_mostra_carteiras_e_viver(self):
        self.fin.folga(["140"])
        txt = self.fin.texto_hoje(HOJE)
        self.assertIn("VR", txt)
        self.assertIn("VA", txt)
        self.assertIn("R$ 140,00 para viver", txt)
        self.assertNotIn("Redistribuindo", txt)
        self.assertLessEqual(len(txt.splitlines()), 8)

    def test_alocar_divide_a_sobra_pelos_dias_que_faltam(self):
        seg = date(2026, 11, 2)                       # semana de 27/10 a 1/11 fechou sem gastos
        p, s = self.fin.situacao(seg)
        sobra, antes = s.a_alocar, s.disponivel
        self.assertGreater(sobra, 1)
        dias = len([d for d in p.dias() if d >= seg])
        self.assertIn("liberados", self.fin.alocar([], seg))
        p2, s2 = self.fin.situacao(seg)
        self.assertAlmostEqual(s2.disponivel, antes + sobra / dias, places=1)
        self.assertAlmostEqual(self.fin._a_alocar(p2, s2), 0.0, places=1)   # sobra de centavos por arredondamento
        self.assertIn("Não há sobra", self.fin.alocar([], seg))
        # amanhã a fatia do dia continua lá, e o total do ciclo não mudou
        _, s3 = self.fin.situacao(date(2026, 11, 3))
        self.assertAlmostEqual(s3.restante_ciclo, s.restante_ciclo, places=1)

    def test_stress_mostra_degraus_e_simula_valor(self):
        hoje = date(2026, 11, 4)
        txt = self.fin.texto_stress(hoje)
        self.assertIn("Conforto", txt)
        self.assertIn("Teto", txt)
        self.assertIn("arrocho", self.fin.texto_stress(hoje, ["99999"]))
        self.assertIn("Uso:", self.fin.texto_stress(hoje, ["abc"]))

    def test_alocar_parcial(self):
        seg = date(2026, 11, 2)
        _, s = self.fin.situacao(seg)
        self.fin.alocar(["20"], seg)
        p2, s2 = self.fin.situacao(seg)
        self.assertAlmostEqual(self.fin._a_alocar(p2, s2), s.a_alocar - 20, places=1)

    def test_domingo_fecha_semana_e_mostra_a_proxima(self):
        dom = date(2026, 11, 8)                      # semana 2/11 a 8/11, gastando pouco
        self.fin.registrar("20 bar", date(2026, 11, 3))
        txt = self.fin.texto_domingo(dom)
        self.assertIn("Fechando a semana (02/11 a 08/11)", txt)
        self.assertIn("sobrou", txt)
        self.assertIn("Semana que vem (09/11 a 15/11)", txt)
        self.assertIn("Sobra guardada", txt)
        self.assertIn("Ainda não está no valor do dia", txt)

    def test_domingo_estouro_segue_inteiro(self):
        dom = date(2026, 11, 8)
        self.fin.registrar("2000 viagem", date(2026, 11, 3))
        txt = self.fin.texto_domingo(dom)
        self.assertIn("passou", txt)
        self.assertIn("segue inteiro", txt)

    def test_alocar_no_domingo_vale_a_partir_de_segunda(self):
        dom = date(2026, 11, 8)
        self.assertIn("liberados", self.fin.alocar([], dom))
        _, s = self.fin.situacao(date(2026, 11, 9))
        self.assertGreater(s.cota_hoje, 0)
        self.assertAlmostEqual(self.fin._a_alocar(*self.fin.situacao(date(2026, 11, 9))), 0.0, places=1)

    def test_lancar_numero_inexistente(self):
        self.assertIn("Não achei", self.fin.lancar(["99"], HOJE))

    def test_ignorar(self):
        self.fin.texto_conciliar(HOJE)
        self.fin.ignorar(["todos"], HOJE)
        self.assertIn("Tudo", self.fin.texto_conciliar(HOJE))
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0], 0)

    def test_automatico_lanca_e_avisa_so_uma_vez(self):
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        self.assertIn("Conciliei 2", txt)
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0], 2)
        self.assertEqual(self.fin.texto_conciliar(HOJE, automatico=True), "")
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0], 2)

    def test_automatico_deixa_primeira_parcela_para_voce(self):
        self.trs.append(Transacao("d", date(2026, 11, 4), "LOJA X 01/10", 99.0, "cartao", "itau", ""))
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        self.assertIn("1 parcelado", txt)
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0], 2)
        self.assertIn("LOJA X", self.fin.texto_conciliar(HOJE))   # segue pendente no /conciliar

    def test_parcela_em_andamento_e_ignorada_mesmo_colada_na_descricao(self):
        # o banco manda "MP LOJAEXEMPLOCAVIT04/04" e "Seguro XSao09/12", sem espaço antes do número
        self.trs.append(Transacao("e", date(2026, 11, 4), "MP LOJAEXEMPLOCAVIT04/04", 371.81, "cartao", "itau", ""))
        self.trs.append(Transacao("f", date(2026, 11, 4), "ODP-OUTLET DOutle03/03", 30.22, "cartao", "itau", ""))
        txt = self.fin.texto_conciliar(HOJE, automatico=True)
        self.assertIn("2 parcela(s) em andamento ignoradas", txt)
        self.assertEqual(self.db.con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0], 2)
        self.assertNotIn("LOJAEXEMPLO", self.fin.texto_conciliar(HOJE))   # não volta no /conciliar

    def test_data_nao_e_parcela(self):
        from financas.conciliacao import parcela_em_andamento
        self.assertFalse(parcela_em_andamento("Pix 22/10 amigo"))
        self.assertFalse(parcela_em_andamento("LOJA 01/10"))
        self.assertTrue(parcela_em_andamento("LOJA 02/10"))

    def test_falha_da_pluggy(self):
        self.banco.erro = "a Pluggy respondeu 503"
        self.assertIn("503", self.fin.texto_conciliar(HOJE))
        self.assertEqual(self.fin.texto_conciliar(HOJE, automatico=True), "")
        self.assertIn("503", self.db.opcao("erro_pluggy"))

    def test_fixo_conhecido_e_ignorado(self):
        self.fin.ex.banco_ignorar = ["ifood"]
        txt = self.fin.texto_conciliar(HOJE)
        self.assertNotIn("IFOOD", txt)
        self.assertIn("Joao", txt)

    def test_pausa_do_banco_ignora_os_dias(self):
        self.fin.ex.banco_pausa = [(date(2026, 11, 3), date(2026, 11, 3))]   # só o dia do IFOOD
        txt = self.fin.texto_conciliar(HOJE)
        self.assertNotIn("IFOOD", txt)
        self.assertIn("Joao", txt)                                          # 04/11 segue normal

    def test_real_roda(self):
        txt = self.fin.texto_real(HOJE)
        self.assertIn("Real × plano", txt)
        self.assertIn("Falta lançar", txt)

    def test_real_separa_assinaturas_da_cota(self):
        self.trs += [Transacao("i", date(2026, 11, 3), "Netflix.Com", 19.9, "cartao", "nubank", ""),
                     Transacao("y", date(2026, 11, 4), "Dl*Spotify", 26.9, "cartao", "nubank", "")]
        txt = self.fin.texto_real(HOJE)
        self.assertIn("Assinaturas: R$ 46,80 de R$ 70,00", txt)   # cota: [fixos].streamings (70 antes de 24/12)
        self.assertIn("dentro", txt)
        self.assertIn("Banco (cartão + Pix/débito, sem boletos): R$ 125,50", txt)  # 45,50 + 80; assinaturas ficam de fora
        self.assertNotIn("Netflix", self.fin.texto_conciliar(HOJE))                  # e não viram pendência

    def test_real_avisa_quando_assinaturas_passam_da_cota(self):
        self.trs += [Transacao("i", date(2026, 11, 3), "Netflix.Com", 46.9, "cartao", "nubank", ""),
                     Transacao("y", date(2026, 11, 4), "Dl*Spotify", 26.9, "cartao", "nubank", "")]
        self.assertIn("acima", self.fin.texto_real(HOJE))


class TestCliente(unittest.TestCase):
    def test_do_ambiente_sem_chaves(self):
        for k in ("PLUGGY_CLIENT_ID", "PLUGGY_CLIENT_SECRET", "PLUGGY_ITEM_IDS"):
            os.environ.pop(k, None)
        self.assertIsNone(Pluggy.do_ambiente())


if __name__ == "__main__":
    unittest.main()


class TestSnapshot(unittest.TestCase):
    def test_investimento_normalizado_sem_ids(self):
        from financas.pluggy import normalizar_investimento
        raw = {"id": "segredo", "itemId": "x", "type": "FIXED_INCOME", "subtype": "CDB", "issuer": "BANCO",
               "rate": 100, "rateType": "CDI", "issueDate": "2026-09-28T03:00:00.000Z",
               "dueDate": "2031-09-02T03:00:00.000Z", "amountOriginal": 5700, "amount": 5740.66, "balance": 5722.07}
        n = normalizar_investimento(raw)
        self.assertEqual((n["subtipo"], n["taxa"], n["emissao"], n["saldo"]), ("CDB", 100, "2026-09-28", 5722.07))
        self.assertNotIn("segredo", str(n))

    def test_retrato_tem_agregados_e_nenhum_segredo(self):
        from financas.snapshot import montar
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "s.db"))
        cfg, ex = carregar(CONFIG)
        fin = Financas(cfg, ex, db)
        fin.registrar("40 bar", HOJE)
        fin.registrar("vr 30 almoço", HOJE)
        est = montar(fin, HOJE, [{"saldo": 100.0}, {"saldo": 50.5}])
        db.close()
        self.assertEqual(est["carteira_total"], 150.5)
        self.assertEqual(est["carteiras_ticket"]["vr"], 970.0)   # 1.000 − 30
        txt = str(est).lower()
        for proibido in ("token", "secret", "chave", "bar"):
            self.assertNotIn(proibido, txt.replace("barato", ""))
        self.assertIn("apartamento", est)


class TestCarteira(unittest.TestCase):
    def test_aliquotas_e_datas(self):
        from financas import carteira as ct
        self.assertEqual([ct.aliquota(d) for d in (1, 180, 181, 360, 361, 720, 721)],
                         [0.225, 0.225, 0.20, 0.20, 0.175, 0.175, 0.15])
        self.assertEqual(ct.data_aliquota_final(date(2026, 9, 28)), date(2028, 9, 18))
        self.assertEqual(ct.proxima_queda(date(2026, 9, 28), date(2026, 10, 19)), (date(2027, 3, 28), 0.20))
        self.assertIsNone(ct.proxima_queda(date(2024, 1, 1), date(2026, 10, 19)))
        self.assertEqual(ct.falta_para_gatilho(23126.87, 4200, 6), 25200 - 23126.87)

    def test_comando_carteira(self):
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "c.db"))
        cfg, ex = carregar(CONFIG)

        class Banco:
            def investimentos(self):
                return [{"subtipo": "CDB", "taxa": 100, "tipo_taxa": "CDI", "emissao": "2026-09-28",
                         "aportado": 5700, "saldo": 5722.07},
                        {"subtipo": "CDB", "taxa": 100, "tipo_taxa": "CDI", "emissao": "2025-09-29",
                         "aportado": 1855, "saldo": 2088.27}]
        fin = Financas(cfg, ex, db, banco=Banco())
        txt = fin.texto_carteira(date(2026, 10, 19))
        db.close()
        self.assertIn("R$ 7.810,34", txt)
        self.assertIn("Tudo a 15% só em 18/09/2028", txt)
        self.assertIn("faltam", txt)
        fin2 = Financas(cfg, ex, DB(os.path.join(d, "c2.db")), banco=None)
        self.assertIn("não está ligada", fin2.texto_carteira(date(2026, 10, 19)))


class TestMilhas(unittest.TestCase):
    class Banco:
        def __init__(self):
            self.chamadas = 0

        def cartoes(self, desde):
            self.chamadas += 1
            latam = {"nome": "LATAM PASS ITAU VISA GOLD",
                     "faturas": [(date(2026, 9, 26), date(2026, 10, 2), 1850.00),
                                 (date(2026, 10, 27), date(2026, 11, 3), 2400.00)],
                     "lancamentos": [(date(2026, 10, 20), 999.0),     # já fechou: fora
                                     (date(2026, 11, 1), 300.0), (date(2026, 11, 2), -23.75),
                                     (date(2026, 11, 22), 400.00),    # parcela que cai nesta fatura
                                     (date(2026, 12, 22), 400.00)],   # próxima: fora
                     "tarifas": [(date(2026, 9, 25), 47.5), (date(2026, 10, 2), -47.5),
                                 (date(2026, 10, 26), 47.5), (date(2026, 11, 2), -23.75)]}
            outro = {"nome": "ITAU MASTERCARD PLATINUM",
                     "faturas": [(date(2026, 10, 25), date(2026, 11, 3), 1000.00)], "lancamentos": []}
            return [latam, outro]

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.db = DB(os.path.join(self.d, "m.db"))
        cfg, ex = carregar(CONFIG)
        self.banco = self.Banco()
        self.fin = Financas(cfg, ex, self.db, banco=self.banco)

    def tearDown(self):
        self.db.close()

    def test_funcoes_puras(self):
        from financas import milhas as mi
        mc = mi.ConfigMilhas("latam", 2000, 0.3, 20, 35)
        self.assertEqual(mi.valor(1000, mc), (20, 35))
        self.assertEqual(mi.mes_seguinte(date(2026, 1, 31)), date(2026, 2, 28))
        self.assertEqual(mi.mes_seguinte(date(2026, 12, 27)), date(2027, 1, 27))
        self.assertEqual(mi.falta_isencao(2100, mc), 0)

    def test_comando(self):
        txt = self.fin.texto_milhas(date(2026, 11, 3), ["1200"])
        self.assertIn("1.200 milhas", txt)
        self.assertIn("R$ 24,00 a R$ 42,00", txt)
        self.assertIn("fecha ~27/11", txt)
        self.assertIn("R$ 676,25", txt)              # 300 − 23,75 + 400
        self.assertIn("Faltam *R$ 1.323,75*", txt)
        self.assertIn("1.850,00 · ~555 milhas (abaixo", txt)
        self.assertIn("2.400,00 · ~720 milhas ✅", txt)
        self.assertIn("R$ 1.000,00", txt)
        self.assertIn("cobrado R$ 95,00, devolvido R$ 71,25 → você pagou *R$ 23,75*", txt)
        self.assertIn("milhas valem mais", txt)
        self.assertIn("vence 02/10: R$ 1.850,00 → devolveram 100%", txt)
        self.assertIn("vence 03/11: R$ 2.400,00 → devolveram 50%", txt)



class TestRecebimentos(unittest.TestCase):
    def setUp(self):
        from financas.recebimentos import ler_pedido, pix_do_nome
        self.ler, self.pix = ler_pedido, pix_do_nome
        self.dir = tempfile.mkdtemp()
        self.db = DB(os.path.join(self.dir, "r.db"))
        cfg, ex = carregar(CONFIG)
        self.banco = BancoFalso([])
        self.banco.entradas_banco = []
        self.fin = Financas(cfg, ex, self.db, banco=self.banco)
        self.hoje = date(2026, 11, 27)

    def tearDown(self):
        self.db.close()

    def test_le_pedido_com_prazo(self):
        self.assertEqual(self.ler(["150", "fulano", "passagem", "ate", "02/12"], self.hoje),
                         (150.0, "fulano", "passagem", date(2026, 12, 2)))
        self.assertEqual(self.ler(["fulano", "80,50"], self.hoje), (80.5, "fulano", "", None))
        self.assertIsNone(self.ler(["fulano"], self.hoje))
        self.assertEqual(self.ler(["50", "ana", "02/01"], date(2026, 12, 20))[3], date(2027, 1, 2))

    def test_nome_no_pix(self):
        self.assertTrue(self.pix("fulano", "Pix recebido FULANO DE TAL SILVA"))
        self.assertTrue(self.pix("Fulano", "Transferência recebida de fulano"))
        self.assertFalse(self.pix("ful", "Pix recebido FULANO"))
        self.assertFalse(self.pix("ana", "Pix recebido JULIANA"))

    def test_registra_lista_e_quita_em_partes(self):
        txt = self.fin.texto_receber(["150", "fulano", "passagem", "ate", "02/12"], self.hoje)
        self.assertIn("#1", txt)
        self.assertIn("150,00", self.fin.texto_receber([], self.hoje))
        self.assertIn("Falta R$ 100,00", self.fin.quitar(["1", "50"]))
        self.assertIn("venceu 02/12", self.fin.texto_receber([], date(2026, 12, 3)))
        self.assertIn("quitou", self.fin.quitar(["1"]))
        self.assertIn("Ninguém", self.fin.texto_receber([], self.hoje))

    def test_pix_do_amigo_da_baixa_uma_vez_e_nao_vira_renda(self):
        self.fin.texto_receber(["150", "fulano", "passagem"], self.hoje)
        self.banco.entradas_banco = [("p1", date(2026, 11, 28), 100.0, "Pix recebido FULANO H"),
                                     ("p2", date(2026, 11, 28), 900.0, "Pix recebido MARIA")]
        antes = self.fin.situacao(self.hoje)[1].disponivel
        self.assertIn("falta R$ 50,00", self.fin.conferir_recebimentos(self.hoje))
        self.assertEqual(self.fin.conferir_recebimentos(self.hoje), "")   # o mesmo Pix não conta duas vezes
        self.banco.entradas_banco.append(("p3", date(2026, 11, 29), 60.0, "Pix recebido Fulano"))
        msg = self.fin.conferir_recebimentos(self.hoje)
        self.assertIn("quitado", msg)
        self.assertIn("a mais", msg)
        self.assertEqual(self.fin.situacao(self.hoje)[1].disponivel, antes)
        self.assertEqual(self.db.a_receber_detalhe(), [])


class TestRendaAnterior(unittest.TestCase):
    def test_renda_anterior_zera_o_estouro_e_desfazer(self):
        d = tempfile.mkdtemp()
        db = DB(os.path.join(d, "a.db"))
        cfg, ex = carregar(CONFIG)
        fin = Financas(cfg, ex, db)
        hoje = date(2026, 11, 27)
        fin.renda(["50", "teste", "bonus", "anterior"], hoje)
        r = db.con.execute("SELECT data, bonus FROM rendas").fetchall()
        self.assertEqual(r, [("2026-11-26", 1)])
        self.assertIn("apagada", fin.renda(["desfazer"], hoje))
        self.assertEqual(db.con.execute("SELECT COUNT(*) FROM rendas").fetchone()[0], 0)
        db.close()
