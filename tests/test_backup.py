import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from financas import backup  # noqa: E402
from financas.db import DB  # noqa: E402
from financas.engine import Lancamento  # noqa: E402


class TestBackup(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.db = DB(self.dir / "origem.db")
        self.db.add_gasto(Lancamento(30.0, "bar", "Rolê", "", date(2026, 10, 15)))
        self.addCleanup(self.db.close)

    def test_copia_tem_os_dados(self):
        arq = backup.copiar(self.db.con, self.dir / "backups", date(2026, 10, 17))
        self.assertEqual(arq.name, "financas-2026-10-17.db")
        self.assertEqual(backup.conferir(arq), 1)

    def test_mantem_so_as_ultimas(self):
        for dia in range(1, 6):
            backup.copiar(self.db.con, self.dir / "backups", date(2026, 10, dia), manter=3)
        nomes = sorted(p.name for p in (self.dir / "backups").glob("*.db"))
        self.assertEqual(nomes, ["financas-2026-10-03.db", "financas-2026-10-04.db", "financas-2026-10-05.db"])

    def test_nao_deixa_temporario(self):
        backup.copiar(self.db.con, self.dir / "backups", date(2026, 10, 17))
        self.assertEqual(list((self.dir / "backups").glob("*.tmp")), [])


class TestTick(unittest.TestCase):
    def setUp(self):
        import webapp
        self.webapp = webapp
        self.dir = Path(tempfile.mkdtemp())
        self.db = DB(self.dir / "t.db")
        self.addCleanup(self.db.close)
        p = mock.patch.object(webapp, "BASE", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def test_antes_das_3h_nada(self):
        self.webapp._backup(self.db, datetime(2026, 10, 18, 2, 0))
        self.assertFalse((self.dir / "backups").exists())

    def test_domingo_copia_e_envia_uma_vez(self):
        agora = datetime(2026, 10, 18, 9, 0)  # domingo
        with mock.patch.object(self.webapp, "_enviar_arquivo", return_value=True) as env:
            self.webapp._backup(self.db, agora)
            self.webapp._backup(self.db, agora)
        self.assertEqual(env.call_count, 1)
        self.assertTrue((self.dir / "backups" / "financas-2026-10-18.db").exists())

    def test_dia_de_semana_nao_envia(self):
        with mock.patch.object(self.webapp, "_enviar_arquivo") as env:
            self.webapp._backup(self.db, datetime(2026, 10, 19, 9, 0))
        env.assert_not_called()
        self.assertTrue((self.dir / "backups" / "financas-2026-10-19.db").exists())

    def test_envio_que_falha_tenta_de_novo(self):
        agora = datetime(2026, 10, 18, 9, 0)
        with mock.patch.object(self.webapp, "_enviar_arquivo", return_value=False) as env:
            self.webapp._backup(self.db, agora)
            self.webapp._backup(self.db, agora)
        self.assertEqual(env.call_count, 2)

    def test_erro_avisa_uma_vez_e_nao_derruba(self):
        agora = datetime(2026, 10, 18, 9, 0)
        with mock.patch.object(self.webapp.backup, "copiar", side_effect=OSError("disco")), \
             mock.patch.object(self.webapp, "enviar") as aviso:
            self.webapp._backup(self.db, agora)
            self.webapp._backup(self.db, agora)
        self.assertEqual(aviso.call_count, 1)


if __name__ == "__main__":
    unittest.main()
