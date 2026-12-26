"""Quem instala sem saber programar: verificador, instalador e o jeito de gente falar com o bot."""
import contextlib
import io
import re
import tempfile
import tomllib
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import deploy_pa
import instalar
import verificar
from financas import engine as e
from financas.app import Financas
from financas.config import carregar
from financas.db import DB
from financas.rotas import responder

RAIZ = Path(__file__).parent.parent
MODELO = (RAIZ / "config.exemplo.toml").read_text(encoding="utf-8")
HOJE = date(2027, 1, 14)
FERRAMENTAS = ("snapshot.py", "insights.py", "balanco.py")  # rodam só no computador, o site não usa
TOKEN = "123456789:" + "A" * 35
ENV_BOM = f"TELEGRAM_TOKEN={TOKEN}\nCHAT_ID=42\nPA_USERNAME=ana\nPA_API_TOKEN={'a' * 40}\n"
DADOS = {"renda": 3200.0, "dia": 31, "fixos": {"aluguel": 900.0, "plano de saúde": 210.5},
         "poupanca": 300.0, "vr": 0.0, "va": 0.0, "reserva": 800.0, "custo_mensal": 2300.0}


class Pasta(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        (self.d / "config.exemplo.toml").write_text(MODELO, encoding="utf-8")

    def config(self, texto):
        (self.d / "config.toml").write_text(texto, encoding="utf-8")
        return verificar.checar_config(self.d, HOJE)

    def env(self, texto):
        (self.d / ".env").write_text(texto, encoding="utf-8")
        return verificar.checar_env(self.d)


class TestVerificar(Pasta):
    def test_exemplo_passa_mas_avisa_que_os_numeros_sao_do_exemplo(self):
        r = self.config(MODELO)
        self.assertFalse(verificar.tem_erro(r), r)
        self.assertIn("ainda são os do exemplo", r[-1][1])

    def test_erros_comuns_viram_frase(self):
        for antes, depois, esperado in [
            ("renda = 4500.00", "renda = 4.500,00", "linha"),
            ("renda = 4500.00", 'renda = "4500"', "renda: escreva só o número"),
            ("renda = 4500.00", "renda = 900.00", "não fecham"),
            ("renda = 4500.00", "", "falta renda"),
            ("dia_pagamento = 5 ", "dia_pagamento = 35 ", "de 1 a 31"),
            ("luz = 90.00", 'luz = "R$ 90"', "[fixos] luz"),
            ("sab = 2.0", "sabado = 2.0", "sab"),
            ("[fixos]", "[fixo]", "falta fixos"),
        ]:
            with self.subTest(depois=depois):
                self.assertIn(antes, MODELO)
                r = self.config(MODELO.replace(antes, depois, 1))
                self.assertTrue(verificar.tem_erro(r), r)
                self.assertIn(esperado, " ".join(t for _, t in r))

    def test_bloco_de_notas_grava_marca_invisivel_e_extensao_txt(self):
        self.assertFalse(verificar.tem_erro(self.config("\ufeff" + MODELO)))
        (self.d / "config.toml").rename(self.d / "config.toml.txt")
        self.assertIn("sem o .txt", verificar.checar_config(self.d)[0][1])

    def test_env(self):
        self.assertFalse(verificar.tem_erro(self.env(ENV_BOM)))
        self.assertTrue(verificar.tem_erro(self.env((RAIZ / ".env.example").read_text(encoding="utf-8"))))
        r = self.env(ENV_BOM.replace("CHAT_ID=42", "CHAT_ID=@ana"))
        self.assertIn("só números", r[0][1])

    def test_nunca_mostra_segredo(self):
        r = self.env(ENV_BOM.replace("a" * 40, "segredo-errado").replace(TOKEN, "12:token-errado"))
        self.assertNotRegex(str(r), "segredo-errado|token-errado")

    def test_deploy_nao_envia_nada_com_erro(self):
        (self.d / ".env").write_text("TELEGRAM_TOKEN=\n", encoding="utf-8")
        self.config(MODELO)
        with patch.object(deploy_pa, "BASE", self.d), patch.object(deploy_pa, "ENV", self.d / ".env"), \
                patch("sys.argv", ["deploy_pa.py"]), patch("requests.Session") as sessao, \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as sai:
            deploy_pa._deploy()
        self.assertIn("Nada foi enviado", str(sai.exception))
        sessao.assert_not_called()


class TestInstalar(Pasta):
    def test_montar_config(self):
        raw = tomllib.loads(instalar.montar_config(MODELO, DADOS, HOJE))
        self.assertEqual((raw["renda"], raw["dia_pagamento"], raw["vr"]), (3200.0, 31, 0.0))
        self.assertEqual(raw["fixos"], DADOS["fixos"])
        self.assertEqual(raw["seguranca"]["reserva"], 800.0)
        self.assertNotIn("apartamento", raw)
        self.assertNotIn("plr", raw)
        self.assertFalse(verificar.tem_erro(self.config(instalar.montar_config(MODELO, DADOS, HOJE))))

    def test_sem_contas_fixas(self):
        raw = tomllib.loads(instalar.montar_config(MODELO, {**DADOS, "fixos": {}}, HOJE))
        self.assertEqual(raw["fixos"], {})

    def test_ler_conta(self):
        for texto, esperado in {"aluguel 1.200": ("aluguel", 1200.0), "R$ 90 luz": ("luz", 90.0),
                                "plano de saúde: 210,50": ("plano de saúde", 210.5), "luz": None, "90": None,
                                'net "fibra" 100': ("net fibra", 100.0)}.items():
            self.assertEqual(instalar.ler_conta(texto), esperado, texto)

    def test_conversa_inteira_com_erros_de_digitacao(self):
        respostas = iter([
            "token errado", TOKEN,                   # cola errado, depois certo
            "", "s",                                 # Enter depois do "oi"; "é você?"
            "ana@email.com", "a" * 40,               # e-mail no lugar do usuário
            "ana", "a" * 40,
            "50", "31", "três mil", "R$ 3.200,00",   # dia e salário
            "luz", "luz 90", "aluguel 4000", "",     # conta sem valor; contas maiores que o salário
            "", "aluguel 900", "",                   # Enter mantém o salário e a luz
            "2110", "300",                           # guardar tudo o que sobra não pode
            "", "", "800", "s",                      # sem vales, reserva, "faz sentido?"
            "n",                                     # não sobe agora
        ])

        def api(token, metodo, **_):
            if metodo == "getMe":
                return {"ok": True, "result": {"username": "ana_bot"}}
            return {"ok": True, "result": [{"message": {"chat": {"id": 42, "type": "private", "first_name": "Ana"}}}]}

        saida = io.StringIO()
        with patch.object(instalar, "BASE", self.d), patch.object(instalar, "_api", api), \
                patch.object(verificar, "checar_online", lambda b: [(verificar.OK, "PythonAnywhere: entrei")]), \
                patch("builtins.input", lambda *_: next(respostas)), contextlib.redirect_stdout(saida):
            env = {}
            instalar.passo_telegram(env)
            instalar.passo_pythonanywhere(env)
            instalar.passo_config(HOJE)
        self.assertEqual(env, {"TELEGRAM_TOKEN": TOKEN, "CHAT_ID": "42", "PA_USERNAME": "ana", "PA_API_TOKEN": "a" * 40})
        self.assertEqual(verificar.ler_env(self.d / ".env"), env)
        raw = tomllib.loads((self.d / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual((raw["renda"], raw["dia_pagamento"], raw["fixos"]), (3200.0, 31, {"luz": 90.0, "aluguel": 900.0}))
        self.assertEqual(raw["poupanca"], 300.0)
        self.assertNotIn(TOKEN, saida.getvalue())

    def test_bot_ja_no_ar_pede_para_colar_o_numero(self):
        fila = iter(["", "Seu CHAT_ID é 777", "777"])
        api = {"getMe": {"ok": True, "result": {"username": "ana_bot"}}, "getUpdates": {"ok": False, "error_code": 409}}
        env = {"TELEGRAM_TOKEN": TOKEN, "TASKS_TOKEN": "t"}
        with patch.object(instalar, "BASE", self.d), patch.object(instalar, "_api", lambda t, m, **_: api[m]), \
                patch("builtins.input", lambda *_: next(fila)), contextlib.redirect_stdout(io.StringIO()):
            instalar.passo_telegram(env)
        self.assertEqual(verificar.ler_env(self.d / ".env"), {"TELEGRAM_TOKEN": TOKEN, "TASKS_TOKEN": "t", "CHAT_ID": "777"})

    def test_resumo_separa_guardar_de_imprevistos_e_a_conta_fecha(self):
        parcela = '\n[[parcelas]]\ndescricao = "tv"\nvalor = 150.00\nrestantes = 12\ndesde = 2027-01-10\n'
        texto = self.config(instalar.montar_config(MODELO, DADOS, HOJE) + parcela)[0][1]
        v = {m[1].strip(): e.parse_valor(m[2]) for m in re.finditer(r"(?m)^   [−= ] ([\w ]+?) +R\$ ([\d.,]+)", texto)}
        self.assertEqual((v["Guardar"], v["Imprevistos"], v["Parcelas"]), (300.0, 100.0, 150.0))
        self.assertAlmostEqual(v["Salário"] - v["Contas fixas"] - 550, v["Para gastar"])
        self.assertIn("quem transfere é você", texto)

    def test_deploy_envia_todos_os_modulos(self):
        modulos = {f"financas/{p.name}" for p in (RAIZ / "financas").glob("*.py")}
        usados = {m for m in modulos if m.split("/")[1] not in FERRAMENTAS}
        self.assertLessEqual(usados, set(deploy_pa.ARQUIVOS))


class TestMenu(Pasta):
    """Abrir o instalador com o bot já configurado."""
    ITEM = "0a1b2c3d-0000-4000-8000-00000000000a"
    OUTRO = "0a1b2c3d-0000-4000-8000-00000000000b"

    def setUp(self):
        super().setUp()
        self.meu = instalar.montar_config(MODELO, DADOS, HOJE) + '\n[categorias]\nHobby = ["vinil"]  # meu\n'
        self.config(self.meu)
        self.env(ENV_BOM + "WEBHOOK_SECRET=w\nTASKS_TOKEN=t\n")

    def abre(self, *respostas, testar=None):
        fila, saida = iter(respostas), io.StringIO()
        with patch.object(instalar, "BASE", self.d), patch.object(instalar, "colocar_no_ar") as ar, \
                patch.object(instalar.Pluggy, "testar", autospec=True, side_effect=testar), \
                patch("builtins.input", lambda *_: next(fila)), contextlib.redirect_stdout(saida):
            self.assertTrue(instalar.configurado(verificar.ler_env(self.d / ".env")))
            instalar.menu(HOJE)
        self.assertEqual(list(fila), [], "sobraram respostas")
        return saida.getvalue(), ar.called

    def lido(self):
        return tomllib.loads((self.d / "config.toml").read_text(encoding="utf-8"))

    def test_muda_numeros_e_preserva_o_resto(self):
        texto, no_ar = self.abre("9", "1", "3.500,50", "tirar plano de saúde", "luz 95", "", "400", "s", "s")
        self.assertTrue(no_ar)
        c = self.lido()
        self.assertEqual((c["renda"], c["poupanca"], c["fixos"]), (3500.5, 400.0, {"aluguel": 900.0, "luz": 95.0}))
        self.assertEqual(c["categorias"], {"Hobby": ["vinil"]})
        self.assertIn("# meu", (self.d / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(c["antes"][0]["poupanca"], 300.0)
        self.assertEqual(len(list(self.d.glob("config.antigo-*.toml"))), 1)
        self.assertFalse(verificar.tem_erro(verificar.checar_config(self.d, HOJE)))

    def test_enter_em_tudo_nao_muda_nada_e_nao_faz_sentido_desfaz(self):
        self.abre("1", "", "", "", "4")
        self.assertEqual((self.d / "config.toml").read_text(encoding="utf-8"), self.meu)
        self.abre("1", "5000", "", "", "n", "4")
        self.assertEqual((self.d / "config.toml").read_text(encoding="utf-8"), self.meu)

    def test_sair_sem_enviar_avisa(self):
        texto, no_ar = self.abre("1", "", "", "100", "s", "n", "4")
        self.assertIn("só no seu computador", texto)
        self.assertFalse(no_ar)

    def test_ligar_banco_testa_antes_e_mantem_as_outras_chaves(self):
        chamadas = []

        def testar(p, desde):
            chamadas.append(p.item_ids)
            if len(chamadas) == 1:
                raise instalar.PluggyErro("a Pluggy respondeu 404")
            return 2, 34
        texto, _ = self.abre("2", "id-cliente", "segredo-x", "nada", "s", "id-cliente", "segredo-x", self.ITEM, "s",
                             "id-cliente", "segredo-x", f"id: {self.ITEM}", "s", testar=testar)
        env = verificar.ler_env(self.d / ".env")
        self.assertEqual(env["PLUGGY_ITEM_IDS"], self.ITEM)
        self.assertEqual((env["CHAT_ID"], env["WEBHOOK_SECRET"], env["TASKS_TOKEN"]), ("42", "w", "t"))
        self.assertIn("Use o do dashboard", texto)
        self.assertIn("34 gasto(s)", texto)
        self.assertNotIn("segredo-x", texto)
        self.abre("2", "", "", self.OUTRO, "s", "s", testar=lambda p, d: (3, 1))   # Enter mantém; soma o 2º banco
        env = verificar.ler_env(self.d / ".env")
        self.assertEqual((env["PLUGGY_CLIENT_SECRET"], env["PLUGGY_ITEM_IDS"]), ("segredo-x", f"{self.ITEM},{self.OUTRO}"))

    def test_banco_que_falha_nao_grava(self):
        self.abre("2", "a", "b", self.ITEM, "n", "4", testar=lambda p, d: (0, 0))
        self.assertNotIn("PLUGGY_ITEM_IDS", verificar.ler_env(self.d / ".env"))

    def test_mudar_os_numeros_nao_refaz_meses_fechados(self):
        def fin(texto):
            (self.d / "c.toml").write_text(texto, encoding="utf-8")
            f = Financas(*carregar(self.d / "c.toml"), DB(":memory:"))
            self.addCleanup(f.db.close)
            f.registrar("35 bar", date(2027, 2, 1))
            return f.historico(depois)
        depois = date(2027, 4, 15)
        novo = instalar.alterar_config(self.meu, 3000.0, 900.0, {"aluguel": 1100.0}, depois)
        a, b = fin(self.meu), fin(novo)
        self.assertGreater(len(a.resultados), 1)
        self.assertEqual(a.resultados, b.resultados)
        self.assertEqual(b.plano.livre, 3000 - 900 - 1100 - b.plano.imprevisto)
        # segunda mudança no mesmo mês não guarda os números que quase não valeram
        self.assertEqual(novo.count("[[antes]]"), instalar.alterar_config(novo, 3100.0, 0.0, {}, depois).count("[[antes]]"))
        outro = instalar.alterar_config(novo, 3100.0, 0.0, {}, date(2027, 6, 15))
        self.assertEqual(fin(outro).resultados, b.resultados)

    def test_config_antigo_sem_poupanca(self):
        velho = re.sub(r"(?m)^poupanca.*\n", "", self.meu)
        c = tomllib.loads(instalar.alterar_config(velho, 3200.0, 150.0, DADOS["fixos"], HOJE))
        self.assertEqual((c["poupanca"], c["antes"][0]["poupanca"]), (150.0, 0.0))


class TestJeitoDeGente(unittest.TestCase):
    def setUp(self):
        cfg, ex = carregar(RAIZ / "config.exemplo.toml")
        self.fin = Financas(cfg, ex, DB(":memory:"))
        self.addCleanup(self.fin.db.close)

    def diz(self, texto, **k):
        return responder(self.fin, texto, HOJE, **k)

    def test_frases_e_datas(self):
        for texto, valor, desc, dia in [
            ("gastei 40 no mercado", 40, "mercado", 14), ("R$ 22,50 uber", 22.5, "uber", 14),
            ("comprei um tenis de 200 reais", 200, "tenis", 14), ("anteontem 20 pão", 20, "pão", 12),
            ("12/01 30 farmacia", 30, "farmacia", 12), ("30 farmacia 12/01", 30, "farmacia", 12),
            ("2 cervejas 30", 30, "2 cervejas", 14), ("99 15", 15, "99", 14), ("loja 01/10 50", 50, "loja 01/10", 14),
        ]:
            with self.subTest(texto):
                l = e.parse_lancamento(texto, HOJE)
                self.assertEqual((l.valor, l.descricao, l.data.day), (valor, desc, dia))

    def test_data_do_ano_passado_nao_vai_para_o_futuro(self):
        self.assertEqual(e.parse_lancamento("28/12 50 bar", HOJE).data, date(2026, 12, 28))
        self.assertIn("não anotei nada", self.diz("28/12 50 bar"))

    def test_dois_numeros_avisa_qual_valeu(self):
        self.assertIn("Vi dois números", self.diz("2 cervejas 30"))
        self.assertNotIn("Vi dois números", self.diz("150 bar -50 ana"))

    def test_apple_pay_nao_mexe_no_nome_da_loja(self):
        self.assertIn("A Casa Reais", self.diz("35,00 A Casa Reais", pode_confirmar=False))

    def test_perguntas_sem_barra(self):
        for t in ("hoje", "quanto posso gastar hoje?", "saldo", "/saldo"):
            self.assertRegex(self.diz(t), "Disponível hoje|/hoje", t)
        self.diz("35 bar")
        self.assertIn("Apagado", self.diz("desfazer"))
        self.assertIn("mercado 35", self.diz("mercado"))
        self.assertIn("/gastos", self.diz("/gasto"))
        self.assertIn("/inicio 1200", self.diz("oi"))

    def test_inicio_so_com_o_valor(self):
        self.assertIn("fundo de imprevistos", self.diz("/inicio 1200"))
        self.assertNotIn("/inicio 1200", self.diz("/start"))

    def test_salario_no_dia_31_em_todos_os_meses(self):
        d = date(2027, 1, 1)
        while d.year < 2029:
            for dia in (29, 30, 31):
                c = e.ciclo_de(d, dia)
                self.assertTrue(c.inicio <= d <= c.fim, (d, dia))
            d = date.fromordinal(d.toordinal() + 1)


if __name__ == "__main__":
    unittest.main()
