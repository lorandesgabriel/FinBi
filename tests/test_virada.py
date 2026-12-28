"""Virada do ciclo, feriados que mudam de data, salário, vales, envio à nuvem e falhas que eram silenciosas."""
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import deploy_pa  # noqa: E402
import verificar  # noqa: E402
from financas import engine as e  # noqa: E402
from financas.app import Financas  # noqa: E402
from financas.config import carregar  # noqa: E402
from financas.db import DB  # noqa: E402
from financas.pluggy import Pluggy, PluggyErro, Transacao  # noqa: E402
from financas.rotas import responder  # noqa: E402
from tests import test_webapp as tw  # noqa: E402  (prepara o ambiente de teste do webapp)

VIRADA = date(2027, 2, 5)          # sexta: dia 5 do config de exemplo, sem antecipar
VESPERA = date(2027, 2, 4)


class Banco:
    def __init__(self):
        self.trs, self.creditos, self.erro = [], [], None

    def transacoes(self, desde):
        if self.erro:
            raise PluggyErro(self.erro)
        return [t for t in self.trs if t.data >= desde]

    def entradas(self, desde):
        return [x for x in self.creditos if x[1] >= desde]

    def estornos(self, desde):
        return []

    def atualizado_ate(self):
        return None


class Base(unittest.TestCase):
    def setUp(self):
        cfg, ex = carregar(RAIZ / "config.exemplo.toml")
        self.banco = Banco()
        self.fin = Financas(cfg, replace(ex, banco_pausa=[], banco_ignorar=[], banco_assinaturas=[]),
                            DB(":memory:"), banco=self.banco)
        self.addCleanup(self.fin.db.close)

    def gasta(self, valor, dia, desc="padaria", cartao=""):
        return self.fin.db.add_gasto(e.Lancamento(valor, desc, "Outros", cartao, dia))

    def compra(self, pid, dia, valor, desc="LOJA TESTE", boleto=False):
        self.banco.trs.append(Transacao(pid, dia, desc, valor, "cartao", "itau", "", boleto))

    def noite(self, dia):
        return self.fin.texto_conciliar(dia, automatico=True)

    def ja_usava(self):
        """Pessoa que usa o bot e o banco desde o ciclo passado."""
        self.gasta(5, date(2027, 1, 10))
        self.noite(date(2027, 1, 20))

    def gastos(self):
        return self.fin.db.con.execute("SELECT data, valor FROM gastos WHERE valor != 5 ORDER BY id").fetchall()


class TestVirada(Base):
    def test_compra_da_vespera_datada_no_ciclo_novo_nao_duplica(self):
        self.ja_usava()
        self.gasta(33, VESPERA, "Loja Teste", "itau")
        self.compra("a", VIRADA, 33.0)
        self.assertEqual(self.noite(VIRADA), "")
        self.assertEqual(len(self.gastos()), 1)

    def test_compra_atrasada_entra_no_ciclo_novo_uma_vez_so(self):
        self.ja_usava()
        antes = self.fin.historico(VIRADA).resultados
        self.compra("a", date(2027, 2, 3), 40.0)
        self.assertIn("só chegou agora do banco", self.noite(VIRADA))
        self.assertEqual(self.gastos(), [("2027-02-05", 40.0)])
        self.assertEqual(self.noite(date(2027, 2, 6)), "")
        self.assertEqual(self.fin.historico(VIRADA).resultados, antes)     # o ciclo fechado não muda

    def test_do_ciclo_passado_so_volta_a_compra_que_chegou_atrasada(self):
        self.ja_usava()
        self.compra("velha", date(2027, 1, 29), 40.0)
        self.compra("boleto", date(2027, 2, 3), 108.0, "Pagamento de boleto", boleto=True)
        self.compra("parcela", date(2027, 2, 3), 60.0, "LOJA 03/10")
        self.assertEqual(self.noite(VIRADA), "")
        self.assertEqual(self.gastos(), [])

    def test_o_que_o_banco_lancou_nao_esconde_compra_nova_igual(self):
        self.ja_usava()
        self.compra("a", date(2027, 2, 2), 40.0)
        self.noite(VIRADA)
        self.compra("b", date(2027, 2, 6), 40.0)
        self.noite(date(2027, 2, 6))
        self.assertEqual(self.gastos(), [("2027-02-05", 40.0), ("2027-02-06", 40.0)])

    def test_primeira_parcela_atrasada_pode_ser_lancada_depois_do_aviso(self):
        self.ja_usava()
        self.compra("p", date(2027, 2, 3), 70.0, "LOJA 01/03")
        self.assertIn("deixei para você", self.noite(VIRADA))
        n = self.fin.db.bancarios_estado(["p"])["p"][0]
        self.assertIn("lançado", self.fin.lancar([str(n)], date(2027, 2, 6)))
        self.assertEqual(self.gastos(), [("2027-02-05", 70.0)])

    def test_quem_comeca_agora_nao_recebe_compra_de_antes(self):
        self.compra("a", date(2027, 2, 3), 40.0)
        self.assertEqual(self.noite(VIRADA), "")

    def test_quem_ligou_o_banco_agora_nao_recebe_compra_do_ciclo_fechado(self):
        self.gasta(5, date(2027, 1, 10))                        # já usava o bot, mas só à mão
        self.compra("a", date(2027, 2, 3), 40.0)
        for d in (VIRADA, date(2027, 2, 6)):
            self.assertEqual(self.noite(d), "")

    def test_inicio_no_fim_do_ciclo_passado_corta_o_que_veio_antes_dele(self):
        self.ja_usava()
        responder(self.fin, "/inicio 100", date(2027, 2, 3))
        self.compra("antes", date(2027, 2, 2), 40.0)
        self.compra("depois", VESPERA, 25.0)
        self.noite(VIRADA)
        self.assertEqual(self.gastos(), [("2027-02-05", 25.0)])

    def test_inicio_no_meio_do_ciclo_nao_puxa_nem_repete_o_de_antes(self):
        self.ja_usava()
        dia = date(2027, 2, 15)
        self.gasta(30, date(2027, 2, 14), "mercado")
        responder(self.fin, "/inicio 900", dia)
        self.compra("antes", date(2027, 2, 13), 80.0)
        self.compra("mercado", dia, 30.0)                      # a de ontem, datada de hoje pelo banco
        self.assertEqual(self.noite(dia), "")

    def test_inicio_gastei_nao_soma_de_novo_as_compras_ja_contadas(self):
        dia = date(2027, 2, 15)
        responder(self.fin, "/inicio gastei 300", dia)
        self.compra("antes", date(2027, 2, 10), 80.0)
        self.compra("depois", date(2027, 2, 16), 20.0)
        self.noite(date(2027, 2, 16))
        self.assertEqual([v for _, v in self.gastos()], [300.0, 20.0])


class TestFeriados(unittest.TestCase):
    def test_pagamento_foge_de_feriado_que_muda_de_data(self):
        self.assertEqual(e.dia_pagamento(2027, 2, 9), date(2027, 2, 5))     # terça de Carnaval
        self.assertEqual(e.dia_pagamento(2027, 3, 26), date(2027, 3, 25))   # Sexta-Feira Santa
        self.assertEqual(e.dia_pagamento(2027, 5, 27), date(2027, 5, 26))   # Corpus Christi
        self.assertEqual(e.dia_pagamento(2027, 2, 10), date(2027, 2, 10))   # Quarta de Cinzas: o banco abre

    def test_ciclos_emendam_sem_buraco_em_qualquer_dia(self):
        for dia in (1, 5, 9, 27, 31):
            c = e.ciclo_de(date(2026, 10, 28), dia)
            for _ in range(60):
                p = e.ciclo_seguinte(c, dia)
                self.assertEqual(p.indice - c.indice, 1)
                self.assertEqual((p.inicio - c.fim).days, 1)
                self.assertEqual(e.ciclo_de(p.fim, dia), p)
                c = p


class TestSalario(Base):          # renda esperada no exemplo: 4.500
    def entra(self, pid, dia, valor, desc):
        self.banco.creditos.append((pid, dia, valor, desc))

    def test_entrada_que_nunca_e_salario(self):
        for i, desc in enumerate(("Resgate de aplicação", "13 SALARIO", "13º Salário", "PLR 2026", "Férias", "Estorno compra",
                                  "PARTICIPACAO NOS LUCROS", "DECIMO TERCEIRO SALARIO")):
            self.entra(str(i), VIRADA, 4500.0, desc)
        for n in range(8):
            self.assertIsNone(self.fin.detectar_salario(VIRADA + timedelta(days=n)))

    def test_prefere_quem_se_chama_salario(self):
        self.entra("s", VIRADA, 4400.0, "SALARIO EMPRESA X")
        self.entra("t", VIRADA, 4500.0, "TED recebida")
        self.entra("p", VIRADA, 4500.0, "Pix recebido Fulano")
        self.assertIn("R$ 4.400,00", self.fin.detectar_salario(VIRADA))

    def test_quem_recebe_por_pix_continua_detectado_com_aviso(self):
        self.entra("longe", VIRADA, 3700.0, "Pix recebido Beltrano")
        self.entra("p", VIRADA, 4450.0, "Pix recebido Empresa X 13/01")
        self.assertIsNone(self.fin.detectar_salario(VIRADA))              # ainda pode chegar o depósito
        txt = self.fin.detectar_salario(VIRADA + timedelta(days=2))
        self.assertIn("R$ 4.450,00", txt)
        self.assertIn("Se não era", txt)

    def test_pix_que_diz_salario_vale_na_hora_e_sem_aviso(self):
        self.entra("p", VIRADA, 4450.0, "Pix recebido salário")
        self.assertNotIn("Se não era", self.fin.detectar_salario(VIRADA))

    def test_pix_do_meio_do_mes_nao_vira_salario(self):
        self.entra("p", date(2027, 2, 20), 4500.0, "Pix recebido Fulano")
        self.assertIsNone(self.fin.detectar_salario(date(2027, 3, 3)))


class TestVales(Base):            # exemplo: VR 800, VA 600
    def test_sobra_do_vale_passa_para_o_ciclo_seguinte(self):
        d = date(2027, 1, 20)
        self.fin.set_carteira(1, ["200"], d)
        responder(self.fin, "vr 50 almoço", d)
        self.assertAlmostEqual(self.fin._saldo_carteira(1, d), 150)
        self.assertAlmostEqual(self.fin._saldo_carteira(1, VIRADA), 950)
        self.assertAlmostEqual(self.fin._saldo_carteira(1, date(2027, 3, 10)), 1750)

    def test_sem_acerto_segue_o_credito_do_ciclo(self):
        responder(self.fin, "va 80 mercado", date(2027, 1, 20))
        self.assertAlmostEqual(self.fin._saldo_carteira(2, VIRADA), 600)


class Resposta:
    def __init__(self, codigo, corpo=None):
        self.status_code, self.ok, self.corpo, self.text = codigo, codigo < 400, corpo, "ok"
        self.content = b""

    def json(self):
        return self.corpo

    def raise_for_status(self):
        pass


class TestFalhas(Base):
    def test_banco_fora_do_ar_avisa_no_segundo_dia_uma_vez(self):
        self.banco.erro = "login falhou"
        self.assertEqual([bool(self.noite(date(2027, 2, d))) for d in (8, 9, 9, 10)], [False, True, False, False])
        self.banco.erro = None
        self.noite(date(2027, 2, 11))
        self.banco.erro = "caiu de novo"
        self.assertEqual([bool(self.noite(date(2027, 2, d))) for d in (12, 13)], [False, True])

    def test_login_na_pluggy_tenta_de_novo_so_quando_e_passageiro(self):
        for fila, chamadas in (([504, 200], 2), ([401], 1), ([500, 500, 500], 3)):
            http = mock.Mock()
            http.post.side_effect = [Resposta(c, {"apiKey": "x"}) for c in fila]
            with self.subTest(fila), mock.patch("financas.pluggy.time.sleep"):
                if fila[-1] == 200:
                    self.assertEqual(Pluggy("a", "b", ["i"], http=http)._chave(), {"X-API-KEY": "x"})
                else:
                    self.assertRaises(PluggyErro, Pluggy("a", "b", ["i"], http=http)._chave)
                self.assertEqual(http.post.call_count, chamadas)


class TestWeb(unittest.TestCase):
    H = {"X-Telegram-Bot-Api-Secret-Token": "seg"}

    def setUp(self):
        self.c = tw.webapp.app.test_client()

    def test_telegram_recomeca_a_numeracao_e_o_bot_continua_respondendo(self):
        def manda(uid):
            return self.c.post("/telegram", headers=self.H,
                               json={"update_id": uid, "message": {"chat": {"id": 42}, "text": "/gastos"}})
        self.assertIsNotNone(manda(800_000_000).get_json())
        self.assertIsNotNone(manda(1_234).get_json())
        self.assertEqual(manda(1_234).text, "duplicado")
        self.assertEqual(manda(800_000_000).text, "duplicado")

    def test_erro_no_apple_pay_avisa_em_vez_de_sumir(self):
        for alvo in ("responder", "_fin"):
            with self.subTest(alvo), mock.patch.object(tw.webapp, alvo, side_effect=ValueError("x")), \
                    mock.patch.object(tw.webapp, "enviar") as enviar, mock.patch.object(tw.webapp.log, "exception"):
                r = self.c.post("/atalho/registrar", headers={"X-Token": "tk"}, json={"valor": "27", "comercio": "Padaria"})
            self.assertEqual(r.status_code, 500)
            self.assertIn("27 em Padaria", enviar.call_args[0][0])

    def test_mensagem_enorme_e_cortada_e_chega(self):
        texto = "\n".join(f"🍽🛒 linha {i}" for i in range(900))
        with mock.patch.object(tw.webapp, "_post", return_value=Resposta(200)) as post:
            self.assertTrue(tw.webapp.enviar(texto))
        for t in (post.call_args_list[0][0][1]["text"], tw.webapp._inline(texto)["text"]):
            self.assertLessEqual(len(t.encode("utf-16-le")) // 2, 4096)
            self.assertIn("cortei aqui", t)
        self.assertEqual(tw.webapp._caber("curta"), "curta")


class TestEnvioParaNuvem(unittest.TestCase):
    """O banco local velho nunca pode ir por cima dos gastos da nuvem."""
    def envia(self, codigo, *args):
        d = Path(tempfile.mkdtemp())
        for a in deploy_pa.ARQUIVOS:
            (d / a).parent.mkdir(parents=True, exist_ok=True)
            (d / a).write_text("x", encoding="utf-8")
        (d / ".env").write_text("PA_USERNAME=u\nPA_API_TOKEN=t\nTELEGRAM_TOKEN=1:x\nCHAT_ID=42\n", encoding="utf-8")
        (d / "financas.db").write_bytes(b"velho")
        s = mock.Mock(headers={})
        s.get.side_effect = lambda url, **k: (Resposta(codigo) if url.endswith("financas.db")
                                              else Resposta(200, [{"domain_name": "u.pythonanywhere.com"}])
                                              if url.endswith("/webapps/") else Resposta(200, {}))
        s.post.return_value = Resposta(200)
        saida = None
        with mock.patch.object(deploy_pa, "BASE", d), mock.patch.object(deploy_pa, "ENV", d / ".env"), \
                mock.patch.object(verificar, "checar_env", return_value=[]), \
                mock.patch.object(verificar, "checar_config", return_value=[]), \
                mock.patch.object(verificar, "mostrar"), mock.patch("sys.argv", ["deploy_pa.py", *args]), \
                mock.patch("builtins.print"), mock.patch.object(deploy_pa.requests, "Session", return_value=s), \
                mock.patch.object(deploy_pa.requests, "get", return_value=Resposta(200, {})), \
                mock.patch.object(deploy_pa.requests, "post", return_value=Resposta(200, {"ok": True})):
            try:
                deploy_pa._deploy()
            except SystemExit as erro:
                saida = str(erro)
        return [c[0][0] for c in s.post.call_args_list], saida

    def test_banco_que_ja_existe_nao_e_trocado(self):
        enviados, saida = self.envia(200)
        self.assertIsNone(saida)
        self.assertTrue(any(u.endswith("webapp.py") for u in enviados))
        self.assertFalse(any(u.endswith("financas.db") for u in enviados))

    def test_primeira_instalacao_envia_o_banco(self):
        enviados, saida = self.envia(404)
        self.assertIsNone(saida)
        self.assertTrue(any(u.endswith("financas.db") for u in enviados))

    def test_falha_passageira_para_tudo_antes_de_enviar(self):
        for codigo in (500, 503, 429, 401):
            for args in ((), ("--enviar-banco",)):
                with self.subTest(codigo=codigo, args=args):
                    enviados, saida = self.envia(codigo, *args)
                    self.assertEqual(enviados, [])
                    self.assertIn("Nada foi enviado", saida)


if __name__ == "__main__":
    unittest.main()
