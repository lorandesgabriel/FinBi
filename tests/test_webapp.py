import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

_tmp = tempfile.mkdtemp()
os.environ.update(FINANCAS_DB=str(Path(_tmp) / "t.db"), TELEGRAM_TOKEN="1:x", CHAT_ID="42",
                  WEBHOOK_SECRET="seg", TASKS_TOKEN="tk",
                  # sem isso o .env real liga a Pluggy e o teste do tick (após as 20h) consulta o banco de verdade
                  PLUGGY_CLIENT_ID="", PLUGGY_CLIENT_SECRET="", PLUGGY_ITEM_IDS="")

import webapp  # noqa: E402
from financas.rotas import tarefas_devidas  # noqa: E402

webapp.TOKEN, webapp.CHAT_ID, webapp.WEBHOOK_SECRET, webapp.TASKS_TOKEN = "1:x", "42", "seg", "tk"


class TestWebapp(unittest.TestCase):
    def setUp(self):
        self.c = webapp.app.test_client()
        self.enviados = []
        p = mock.patch.object(webapp, "enviar", side_effect=lambda t, **kw: self.enviados.append(t))
        p.start()
        self.addCleanup(p.stop)
        original = webapp._inline  # a resposta do webhook vai direto no corpo do HTTP: captura o texto
        p2 = mock.patch.object(webapp, "_inline", side_effect=lambda t: (self.enviados.append(t), original(t))[1])
        p2.start()
        self.addCleanup(p2.stop)

    def upd(self, texto, chat=42):
        return {"message": {"chat": {"id": chat}, "text": texto}}

    def test_gastos_lista_o_dia(self):
        h = {"X-Telegram-Bot-Api-Secret-Token": "seg"}
        self.c.post("/telegram", json=self.upd("12,34 teste gastos listagem"), headers=h)
        self.c.post("/telegram", json=self.upd("/gastos"), headers=h)
        self.assertIn("teste gastos listagem", self.enviados[-1])
        self.assertIn("Lançado hoje", self.enviados[-1])

    def test_webhook_responde_direto_no_corpo_sem_conexao_de_saida(self):
        with mock.patch.object(webapp.requests, "post", side_effect=AssertionError("não deve chamar o Telegram")):
            r = self.c.post("/telegram", json=self.upd("/hoje"), headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        corpo = r.get_json()
        self.assertEqual((corpo["method"], corpo["chat_id"]), ("sendMessage", "42"))
        self.assertRegex(corpo["text"], "Disponível|Hoje:")  # no 1º dia do ciclo o dia pode estar negativo

    def test_instalacao_nova_sem_chat_id_responde_o_numero(self):
        h = {"X-Telegram-Bot-Api-Secret-Token": "seg"}
        with mock.patch.object(webapp, "CHAT_ID", ""):
            corpo = self.c.post("/telegram", json=self.upd("oi", chat=777), headers=h).get_json()
            self.assertEqual(corpo["chat_id"], 777)
            self.assertIn("CHAT_ID é 777", corpo["text"])
            self.assertEqual(self.c.post("/telegram", json=self.upd("oi"), headers={}).status_code, 403)  # sem segredo: nada

    def test_markdown_desbalanceado_vai_sem_parse_mode(self):
        self.assertTrue(webapp._markdown_seguro("*ok* `x`"))
        self.assertFalse(webapp._markdown_seguro("*aberto sem fechar"))
        self.assertNotIn("parse_mode", webapp._inline("tem * solto"))

    def test_fila_de_reenvio_vai_junto_na_proxima_resposta(self):
        db = webapp.DB(os.environ["FINANCAS_DB"])
        db.con.execute("DELETE FROM opcoes WHERE chave LIKE 'reenviar:%'")
        db.set_opcao("reenviar:2026-10-26T21:57:55-03:00", "🎁 Viver: R$ 240")
        db.close()
        r = self.c.post("/telegram", json=self.upd("/hoje"), headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        txt = r.get_json()["text"]
        self.assertIn("atrasada (das 21:57)", txt)
        self.assertIn("Viver: R$ 240", txt)
        self.assertEqual(webapp._fila_pendente(), [])

    def test_webhook_exige_segredo(self):
        r = self.c.post("/telegram", json=self.upd("/hoje"))
        self.assertEqual(r.status_code, 403)

    def test_webhook_responde(self):
        r = self.c.post("/telegram", json=self.upd("/hoje"),
                        headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        self.assertEqual(r.status_code, 200)
        self.assertRegex(self.enviados[0], "Disponível|Hoje:")

    def test_ignora_outro_chat(self):
        self.c.post("/telegram", json=self.upd("/hoje", chat=99),
                    headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        self.assertEqual(self.enviados, [])

    def test_registra_gasto(self):
        self.c.post("/telegram", json=self.upd("35 bar"),
                    headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        self.assertIn("Rolê", self.enviados[0])

    def test_barra_vr_com_descricao_e_gasto_nao_acerto_de_saldo(self):
        self.c.post("/telegram", json=self.upd("/vr 15 almoço"),
                    headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        self.assertNotIn("acertado", self.enviados[0])
        self.assertIn("VR", self.enviados[0])

    def _msg(self, texto):
        self.c.post("/telegram", json=self.upd(texto), headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        return self.enviados[-1]

    def test_troca_de_saldo_pede_confirmacao_e_so_grava_com_sim(self):
        r = self._msg("/vr 15")
        self.assertIn("Trocar o saldo", r)
        self.assertNotIn("acertado", r)
        self.assertIn("acertado", self._msg("sim"))
        self.assertNotIn("acertado", self._msg("sim"))  # a confirmação vale uma vez só

    def test_troca_cancela_com_nao(self):
        self._msg("/reserva 123")
        self.assertIn("cancelada", self._msg("não"))
        self.assertNotIn("atualizada", self._msg("sim"))

    def test_argumento_sobrando_nao_e_engolido(self):
        self.assertIn("Sobrou argumento", self._msg("/fgts 16200 oi"))

    def test_update_repetido_nao_duplica_o_gasto(self):
        # o banco do teste é compartilhado entre testes: os update_id precisam crescer
        upd = {"update_id": 900_050, "message": {"chat": {"id": 42}, "text": "11 cafe"}}
        h = {"X-Telegram-Bot-Api-Secret-Token": "seg"}
        self.c.post("/telegram", json=upd, headers=h)
        self.c.post("/telegram", json=upd, headers=h)         # o Telegram reenvia quando demora
        self.assertEqual(len(self.enviados), 1)

    def test_mensagem_editada_nao_vira_gasto_novo(self):
        upd = {"update_id": 900_002, "edited_message": {"chat": {"id": 42}, "text": "99 bar"}}
        self.c.post("/telegram", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        self.assertIn("editadas", self.enviados[0])
        self.assertNotIn("✅", self.enviados[0])

    def test_erro_ao_responder_avisa_e_nao_pede_reenvio(self):
        with mock.patch.object(webapp, "responder", side_effect=ValueError("boom")):
            r = self.c.post("/telegram", json=self.upd("/hoje"),
                            headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        self.assertEqual(r.status_code, 200)                  # 500 faria o Telegram reenviar
        self.assertIn("ValueError", self.enviados[0])
        self.assertNotIn("boom", self.enviados[0])

    def test_atalho_ping_responde_sem_token(self):
        r = self.c.get("/atalho/ping")
        self.assertEqual((r.status_code, r.get_data(as_text=True)), (200, "pong"))

    def test_atalho_exige_token(self):
        r = self.c.post("/atalho/registrar", json={"valor": "35", "comercio": "bar"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.enviados, [])

    def test_atalho_registra_apple_pay(self):
        r = self.c.post("/atalho/registrar", headers={"X-Token": "tk"},
                        json={"valor": "R$ 42,50", "comercio": "IFOOD*RESTAURANTE 123"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("Apple Pay", self.enviados[0])
        self.assertIn("Delivery", self.enviados[0])

    def _ultimo_gasto(self):
        db = webapp.DB(os.environ["FINANCAS_DB"])
        try:
            return db.con.execute("SELECT descricao, cartao, vr FROM gastos ORDER BY id DESC LIMIT 1").fetchone()
        finally:
            db.close()

    def test_atalho_grava_e_mostra_o_cartao(self):
        for nome, codigo, rotulo in (("LATAM Pass Itaú Visa Gold", "latam", "LATAM"),
                                     ("Itaú Mastercard", "itau", "Itaú"), ("Nubank", "nubank", "Nubank"),
                                     ("Cartão Estranho", "", "cartão estranho")):
            self.enviados.clear()
            self.c.post("/atalho/registrar", headers={"X-Token": "tk"},
                        json={"valor": "10", "comercio": "padaria", "cartao": nome})
            self.assertIn(f"Apple Pay · {rotulo}", self.enviados[0])
            self.assertEqual(tuple(self._ultimo_gasto())[:2], ("padaria", codigo))

    def test_atalho_sem_cartao_segue_funcionando(self):
        self.c.post("/atalho/registrar", headers={"X-Token": "tk"}, json={"valor": "10", "comercio": "padaria"})
        self.assertTrue(self.enviados[0].startswith("📲 Apple Pay\n"))

    def test_atalho_voo_latam_nao_vira_cartao_e_loja_nao_muda_carteira(self):
        self.c.post("/atalho/registrar", headers={"X-Token": "tk"}, json={"valor": "10", "comercio": "LATAM VA ONTEM"})
        self.assertEqual(tuple(self._ultimo_gasto()), ("LATAM", "", 0))

    def test_atalho_vr_sai_da_carteira_vr(self):
        self.c.post("/atalho/registrar", headers={"X-Token": "tk"},
                    json={"valor": "30", "comercio": "restaurante", "vr": "true"})
        self.assertIn("VR", self.enviados[0])

    def test_atalho_ticket_sai_da_carteira_e_nao_do_dia(self):
        for nome, carteira, cat in (("Ticket Alimentação", 2, "VA"), ("Ticket Restaurante", 1, "VR")):
            self.enviados.clear()
            self.c.post("/atalho/registrar", headers={"X-Token": "tk"},
                        json={"valor": "65,90", "comercio": "Abc Comercio De Alimentos", "Cartão": nome})
            self.assertIn(f"({cat})", self.enviados[0])
            self.assertEqual(self._ultimo_gasto()[2], carteira)

    def test_atalho_guarda_o_que_o_iphone_mandou_sem_o_token(self):
        self.c.post("/atalho/registrar", json={"valor": "10", "comercio": "padaria", "card": "Nubank", "token": "tk"})
        db = webapp.DB(os.environ["FINANCAS_DB"])
        try:
            log_ = db.opcao("atalho_log")
        finally:
            db.close()
        self.assertIn('"cartao": "Nubank"', log_)
        self.assertNotIn("tk", log_)
        self.assertEqual(self._ultimo_gasto()[1], "nubank")

    def test_corrigir_ensina_a_categoria_da_loja_e_muda_a_carteira(self):
        h = {"X-Telegram-Bot-Api-Secret-Token": "seg"}
        self.c.post("/atalho/registrar", headers={"X-Token": "tk"}, json={"valor": "27", "comercio": "Loja Exemplo"})
        db = webapp.DB(os.environ["FINANCAS_DB"])
        gid = db.ultimo_gasto()
        db.close()
        self.c.post("/telegram", json=self.upd(f"/corrigir {gid} rolê"), headers=h)
        self.assertIn("→ Rolê", self.enviados[-1])
        self.enviados.clear()
        self.c.post("/atalho/registrar", headers={"X-Token": "tk"}, json={"valor": "23", "comercio": "Loja Exemplo"})
        self.assertIn("Rolê", self.enviados[0])                 # a mesma loja já entra certa
        self.c.post("/telegram", json=self.upd(f"/corrigir {gid} va"), headers=h)
        self.assertIn("→ VA", self.enviados[-1])
        db = webapp.DB(os.environ["FINANCAS_DB"])
        self.assertEqual(db.gasto(gid)[5], 2)
        db.close()
        self.c.post("/telegram", json=self.upd(f"/apagar {gid}"), headers=h)
        self.assertIn("Apagado", self.enviados[-1])

    def test_atalho_valor_invalido(self):
        r = self.c.post("/atalho/registrar", headers={"X-Token": "tk"},
                        json={"valor": "abc", "comercio": "bar"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.enviados, [])

    def test_tick_exige_token(self):
        self.assertEqual(self.c.get("/tasks/tick").status_code, 403)

    def test_tick_ok(self):
        self.assertEqual(self.c.get("/tasks/tick?token=tk").status_code, 200)

    def test_tick_aceita_token_no_header(self):
        self.assertEqual(self.c.get("/tasks/tick", headers={"X-Token": "tk"}).status_code, 200)
        self.assertEqual(self.c.get("/tasks/tick", headers={"X-Token": "errado"}).status_code, 403)

    def test_corpo_gigante_e_recusado(self):
        r = self.c.post("/atalho/registrar", headers={"X-Token": "tk"}, data="x" * 200_000)
        self.assertEqual(r.status_code, 413)


class TestEnviar(unittest.TestCase):
    def test_telegram_fora_do_ar_nao_derruba_o_webhook(self):
        import requests
        with mock.patch.object(webapp.requests, "post", side_effect=requests.ConnectionError("503")), \
             mock.patch.object(webapp.time, "sleep"):
            self.assertFalse(webapp.enviar("oi"))
            r = webapp.app.test_client().post("/telegram", json={"message": {"chat": {"id": 42}, "text": "/hoje"}},
                                              headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        self.assertEqual(r.status_code, 200)  # 200 evita o reenvio do Telegram (gasto duplicado)

    def test_falha_de_envio_vira_aviso_no_proximo_envio_que_der_certo(self):
        import requests
        db = webapp.DB(os.environ["FINANCAS_DB"])
        db.apagar_opcao("falha_nao_avisada")
        db.close()
        with mock.patch.object(webapp.requests, "post", side_effect=requests.ConnectionError("x")), \
             mock.patch.object(webapp.time, "sleep"):
            self.assertFalse(webapp.enviar("primeira"))
        ok = mock.Mock(ok=True, status_code=200)
        with mock.patch.object(webapp.requests, "post", return_value=ok) as post:
            self.assertTrue(webapp.enviar("segunda"))
            self.assertTrue(webapp.enviar("terceira"))
        textos = [c.kwargs["json"]["text"] for c in post.call_args_list]
        self.assertEqual(sum("Houve falha" in t for t in textos), 1)   # avisa uma vez só
        self.assertEqual(len(textos), 4)   # + a "primeira", reenviada

    def test_resposta_que_falhou_e_reenviada_no_proximo_envio(self):
        import requests
        db = webapp.DB(os.environ["FINANCAS_DB"])
        db.con.execute("DELETE FROM opcoes WHERE chave LIKE 'reenviar:%'")
        db.con.commit()
        db.close()
        with mock.patch.object(webapp.requests, "post", side_effect=requests.ConnectionError("x")),              mock.patch.object(webapp.time, "sleep"):
            self.assertFalse(webapp.enviar("Gasto lançado: metrô"))
        ok = mock.Mock(ok=True, status_code=200)
        with mock.patch.object(webapp.requests, "post", return_value=ok) as post:
            self.assertTrue(webapp.enviar("segunda"))
            self.assertTrue(webapp.enviar("terceira"))
        textos = [c.kwargs["json"]["text"] for c in post.call_args_list]
        self.assertEqual(sum("Gasto lançado: metrô" in t and "atrasada" in t for t in textos), 1)  # sai uma vez só

    def test_mensagem_agendada_nao_entra_na_fila(self):
        import requests
        db = webapp.DB(os.environ["FINANCAS_DB"])
        db.con.execute("DELETE FROM opcoes WHERE chave LIKE 'reenviar:%'")
        db.con.commit()
        db.close()
        with mock.patch.object(webapp.requests, "post", side_effect=requests.ConnectionError("x")),              mock.patch.object(webapp.time, "sleep"):
            webapp.enviar("bom dia", _guardar=False)
        db = webapp.DB(os.environ["FINANCAS_DB"])
        n = db.con.execute("SELECT COUNT(*) FROM opcoes WHERE chave LIKE 'reenviar:%'").fetchone()[0]
        db.close()
        self.assertEqual(n, 0)

    def test_aviso_do_banco_que_falhou_vai_para_a_fila_e_nao_se_perde(self):
        import requests
        db = webapp.DB(os.environ["FINANCAS_DB"])
        db.con.execute("DELETE FROM opcoes WHERE chave LIKE 'reenviar:%' OR chave LIKE 'enviado:%'")
        db.con.commit()
        db.close()
        hoje = datetime.now(webapp.TZ).date().isoformat()
        c = webapp.app.test_client()

        def devidas(fin, agora):  # como a tarefa real: marca como enviada e devolve o texto pronto
            fin.db.set_opcao(f"enviado:banco:{hoje}", "1")
            fin.db.set_opcao(f"enviado:manha:{hoje}", "1")
            return [("banco", "💸 Estorno de R$ 12,94"), ("manha", "☀️ Bom dia")]

        with mock.patch.object(webapp, "tarefas_devidas", side_effect=devidas), \
             mock.patch.object(webapp, "_backup"), mock.patch.object(webapp.time, "sleep"), \
             mock.patch.object(webapp.requests, "post", side_effect=requests.ConnectionError("x")):
            self.assertEqual(c.get("/tasks/tick?token=tk").get_json()["enviados"], [])
        db = webapp.DB(os.environ["FINANCAS_DB"])
        self.assertTrue(db.opcao(f"enviado:banco:{hoje}"))    # não gera de novo: viria vazio
        self.assertFalse(db.opcao(f"enviado:manha:{hoje}"))   # o bom dia sim, com números frescos
        db.close()

        ok = mock.Mock(ok=True, status_code=200)
        with mock.patch.object(webapp, "tarefas_devidas", return_value=[]), mock.patch.object(webapp, "_backup"), \
             mock.patch.object(webapp.requests, "post", return_value=ok) as post:
            c.get("/tasks/tick?token=tk")
            c.get("/tasks/tick?token=tk")
        textos = [k.kwargs["json"]["text"] for k in post.call_args_list]
        self.assertEqual(sum("Estorno de R$ 12,94" in t for t in textos), 1)   # chega, uma vez só
        self.assertFalse(any("Bom dia" in t for t in textos))


class TestAgenda(unittest.TestCase):
    def setUp(self):
        self.fin = webapp._fin()
        self.fin.db.con.execute("DELETE FROM opcoes")
        self.fin.db.con.commit()
        self.addCleanup(self.fin.db.close)

    def test_manha_sai_uma_vez(self):
        agora = datetime(2026, 10, 15, 8, 5)       # quinta
        nomes = [n for n, _ in tarefas_devidas(self.fin, agora)]
        self.assertEqual(nomes, ["manha"])
        self.assertEqual(tarefas_devidas(self.fin, agora.replace(hour=8, minute=20)), [])

    def test_antes_da_hora_nada(self):
        self.assertEqual(tarefas_devidas(self.fin, datetime(2026, 10, 15, 7, 50)), [])

    def test_sexta_e_segunda(self):
        self.assertIn("sexta", [n for n, _ in tarefas_devidas(self.fin, datetime(2026, 10, 16, 12, 1))])
        # segunda cedo só grava a semana, sem mensagem; o resumo agora vem no domingo à noite
        self.assertNotIn("segunda", [n for n, _ in tarefas_devidas(self.fin, datetime(2026, 10, 19, 9, 1))])
        self.assertIn("domingo", [n for n, _ in tarefas_devidas(self.fin, datetime(2026, 10, 18, 21, 1))])

    def test_lembrete_do_config_sai_no_dia_e_na_hora(self):
        from financas.config import Lembrete
        self.fin.ex.lembretes = [Lembrete(date(2026, 12, 18), "Decidir o 13º", hora=14, nome="decimo")]
        self.assertNotIn("lembrete:decimo", dict(tarefas_devidas(self.fin, datetime(2026, 12, 18, 13, 59))))
        msgs = dict(tarefas_devidas(self.fin, datetime(2026, 12, 18, 14, 1)))
        self.assertIn("13º", msgs["lembrete:decimo"])
        self.assertNotIn("lembrete:decimo", dict(tarefas_devidas(self.fin, datetime(2026, 12, 18, 14, 20))))
        self.assertNotIn("lembrete:decimo", dict(tarefas_devidas(self.fin, datetime(2026, 12, 17, 14, 1))))

    def test_mensagem_com_bug_vira_alerta_e_nao_derruba_as_outras(self):
        with mock.patch.object(self.fin, "texto_hoje", side_effect=KeyError("segredo")), \
                mock.patch.dict(os.environ, {"SITE_EXPIRA": ""}):
            devidas = dict(tarefas_devidas(self.fin, datetime(2026, 10, 10, 10, 5)))   # dia 10, 10h
            self.assertEqual(tarefas_devidas(self.fin, datetime(2026, 10, 10, 10, 20)), [])  # sem alerta repetido
        self.assertIn("erro:manha", devidas)
        self.assertIn("KeyError", devidas["erro:manha"])
        self.assertNotIn("segredo", devidas["erro:manha"])
        self.assertIn("renovar", devidas)                     # as outras tarefas seguiram

    def test_lembrete_renovar_sem_validade_no_dia_10(self):
        with mock.patch.dict(os.environ, {"SITE_EXPIRA": ""}):
            self.assertIn("renovar", [n for n, _ in tarefas_devidas(self.fin, datetime(2026, 10, 10, 10, 1))])

    def test_lembrete_renovar_antes_da_validade(self):
        with mock.patch.dict(os.environ, {"SITE_EXPIRA": "2026-12-16"}):
            nomes = lambda d: [n for n, _ in tarefas_devidas(self.fin, datetime(2026, 12, d, 10, 1))]
            self.assertIn("renovar", nomes(9))        # 7 dias antes
            self.assertNotIn("renovar", nomes(10))
            msg = dict(tarefas_devidas(self.fin, datetime(2026, 12, 15, 10, 1)))["renovar"]   # 1 dia antes
            self.assertIn("16/12", msg)

    def test_lembrete_da_pluggy_30_e_7_dias_antes_de_vencer(self):
        self.fin.ex.pluggy_vence = date(2027, 10, 17)
        for dia in (datetime(2027, 9, 17, 10, 1), datetime(2027, 10, 10, 10, 1)):
            devidas = dict(tarefas_devidas(self.fin, dia))
            self.assertIn("17/10/2027", devidas["pluggy_vence"])
            self.assertNotIn("pluggy_vence", dict(tarefas_devidas(self.fin, dia.replace(minute=20))))  # uma vez
        self.assertNotIn("pluggy_vence", dict(tarefas_devidas(self.fin, datetime(2027, 9, 18, 10, 1))))


class TestSimples(unittest.TestCase):
    """Textos do bot e comandos que existem."""

    def test_ajuda_lista_os_comandos_principais(self):
        from financas.app import AJUDA
        from financas.rotas import COMANDOS
        for cmd in ("hoje", "gastos", "desfazer", "inicio", "renda", "pista", "conciliar"):
            self.assertIn("/" + cmd, AJUDA)
            self.assertIn(cmd, COMANDOS)
        self.assertLess(len(AJUDA), 3800)   # cabe numa mensagem do Telegram

    def test_nenhum_texto_do_bot_cita_o_claude(self):
        import ast
        raiz = Path(webapp.__file__).parent
        for arq in [raiz / "webapp.py", *(raiz / "financas").glob("*.py")]:
            arvore = ast.parse(arq.read_text(encoding="utf-8"))
            docs = {id(n.body[0].value) for n in ast.walk(arvore)
                    if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body
                    and isinstance(n.body[0], ast.Expr)}
            for n in ast.walk(arvore):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
                    self.assertNotIn("claude", n.value.lower(), f"{arq.name}:{n.lineno}")

    def test_comandos_apagados_viram_desconhecidos(self):
        from financas.rotas import COMANDOS
        for cmd in ("espelho", "parcela", "japarcelado"):
            self.assertNotIn(cmd, COMANDOS)
        self.assertIn("conciliar", COMANDOS)

    def test_milhas_so_na_primeira_segunda_de_junho_e_dezembro(self):
        from financas.rotas import _milhas_semestre
        from financas.app import Financas
        from financas.config import carregar
        from financas.db import DB
        from tests import CONFIG
        cfg, ex = carregar(CONFIG)
        fin = Financas(cfg, ex, DB(":memory:"))
        self.addCleanup(fin.db.close)
        self.assertTrue(_milhas_semestre(fin, datetime(2027, 6, 7).date()))
        self.assertTrue(_milhas_semestre(fin, datetime(2027, 12, 6).date()))
        self.assertFalse(_milhas_semestre(fin, datetime(2027, 6, 14).date()))
        self.assertFalse(_milhas_semestre(fin, datetime(2027, 7, 5).date()))
        fin.ex.milhas = None                                                  # sem [milhas] no config: nunca
        self.assertFalse(_milhas_semestre(fin, datetime(2027, 6, 7).date()))


class TestSaude(unittest.TestCase):
    def setUp(self):
        from financas.db import DB
        self.db = DB(Path(tempfile.mkdtemp()) / "s.db")
        self.addCleanup(self.db.close)
        p = mock.patch.dict(os.environ, {"SITE_EXPIRA": "2026-12-16"})
        p.start()
        self.addCleanup(p.stop)

    def test_tudo_bem_nao_diz_nada(self):
        from financas.rotas import aviso_saude, marcar_tick
        marcar_tick(self.db, datetime(2026, 12, 7, 20, 0))
        self.assertEqual(aviso_saude(self.db, datetime(2026, 12, 7, 22, 0)), "")

    def test_tick_parado_ha_mais_de_3_horas_avisa(self):
        from financas.rotas import aviso_saude, marcar_tick
        marcar_tick(self.db, datetime(2026, 12, 7, 8, 15))
        aviso = aviso_saude(self.db, datetime(2026, 12, 7, 12, 0))
        self.assertIn("parados desde 07/12 às 08h15", aviso)
        self.assertIn("cron-job.org", aviso)

    def test_sem_marca_do_tick_usa_o_ultimo_enviado(self):
        from financas.rotas import aviso_saude
        self.db.set_opcao("enviado:manha:2026-11-15", "1")
        self.db.set_opcao("enviado:banco:2026-11-14", "1")
        self.assertEqual(self.db.ultimo_enviado().isoformat(), "2026-11-15")
        self.assertIn("parados desde 15/11", aviso_saude(self.db, datetime(2026, 11, 26, 10, 0)))
        self.assertEqual(aviso_saude(self.db, datetime(2026, 11, 16, 10, 0)), "")   # 1 dia ainda é normal

    def test_site_vencendo_avisa_a_partir_de_3_dias(self):
        from financas.rotas import aviso_saude, marcar_tick
        marcar_tick(self.db, datetime(2026, 12, 13, 9, 0))
        self.assertIn("vence em 16/12", aviso_saude(self.db, datetime(2026, 12, 13, 9, 30)))
        marcar_tick(self.db, datetime(2026, 12, 12, 9, 0))
        self.assertEqual(aviso_saude(self.db, datetime(2026, 12, 12, 9, 30)), "")
        marcar_tick(self.db, datetime(2026, 12, 16, 9, 0))
        self.assertIn("vence hoje", aviso_saude(self.db, datetime(2026, 12, 16, 9, 30)))

    def test_aviso_vai_no_fim_da_resposta_do_webhook(self):
        c = webapp.app.test_client()
        db = webapp._fin().db
        db.set_opcao("tick_ultimo", "2026-01-01T08:00")
        db.close()
        with mock.patch.object(webapp, "enviar"):
            r = c.post("/telegram", json={"message": {"chat": {"id": 42}, "text": "/hoje"}},
                       headers={"X-Telegram-Bot-Api-Secret-Token": "seg"})
        self.assertIn("parados desde 01/01", r.get_json()["text"])
        r = c.get("/tasks/saude", headers={"X-Token": "tk"})
        self.assertEqual(r.get_json()["tick_ultimo"], "2026-01-01T08:00")
        self.assertEqual(c.get("/tasks/saude").status_code, 403)
        c.get("/tasks/tick", headers={"X-Token": "tk"})   # o tick renova a marca e o aviso some
        self.assertNotIn("parados", c.get("/tasks/saude", headers={"X-Token": "tk"}).get_json()["aviso"])


if __name__ == "__main__":
    unittest.main()
