"""Persistência em SQLite."""
from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from .engine import Ciclo, Lancamento, Parcela

SCHEMA = """
CREATE TABLE IF NOT EXISTS gastos (
    id INTEGER PRIMARY KEY,
    data TEXT NOT NULL,
    valor REAL NOT NULL,
    descricao TEXT NOT NULL,
    categoria TEXT NOT NULL,
    cartao TEXT NOT NULL DEFAULT '',
    vr INTEGER NOT NULL DEFAULT 0,
    fundo INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS receber (
    id INTEGER PRIMARY KEY,
    gasto_id INTEGER REFERENCES gastos(id) ON DELETE CASCADE,
    pessoa TEXT NOT NULL,
    valor REAL NOT NULL,
    quitado INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS parcelas (
    id INTEGER PRIMARY KEY,
    descricao TEXT NOT NULL,
    valor REAL NOT NULL,
    restantes INTEGER NOT NULL,
    desde TEXT NOT NULL,
    cartao TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS rendas (
    id INTEGER PRIMARY KEY,
    data TEXT NOT NULL,
    valor REAL NOT NULL,
    descricao TEXT NOT NULL,
    bonus INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS opcoes (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bancarios (   -- transações vistas via Pluggy (só leitura do banco)
    n INTEGER PRIMARY KEY AUTOINCREMENT,
    pid TEXT NOT NULL UNIQUE,
    data TEXT NOT NULL,
    valor REAL NOT NULL,
    descricao TEXT NOT NULL,
    categoria TEXT NOT NULL DEFAULT '',
    origem TEXT NOT NULL,
    cartao TEXT NOT NULL DEFAULT '',
    estado TEXT NOT NULL DEFAULT 'pendente',   -- pendente | lancado | ignorado
    avisado INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS estornos (   -- estornos de cartão vistos via Pluggy
    n INTEGER PRIMARY KEY AUTOINCREMENT,
    pid TEXT NOT NULL UNIQUE,
    data TEXT NOT NULL,
    valor REAL NOT NULL,
    descricao TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'novo',   -- novo | aplicado | ignorado
    gasto_id INTEGER,                      -- gasto negativo que devolveu o dinheiro ao ciclo
    original_id INTEGER                    -- gasto que o estorno devolve (se achou)
);
CREATE TABLE IF NOT EXISTS semanas (   -- fechamento semanal (seg–dom); base para calibrar o carrego depois
    inicio TEXT NOT NULL,                 -- segunda-feira
    ciclo TEXT NOT NULL,                  -- início do ciclo
    orcamento REAL NOT NULL,
    gasto REAL NOT NULL,
    entrada REAL NOT NULL,
    saldo REAL NOT NULL,
    carrego_pct REAL NOT NULL,
    carrego REAL NOT NULL,
    alocar REAL NOT NULL,
    registrado_em TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (inicio, ciclo)
);
CREATE TABLE IF NOT EXISTS ajustes (
    ciclo TEXT PRIMARY KEY,      -- 'AAAA-MM'
    data TEXT NOT NULL,
    livre REAL NOT NULL
);
"""


class DB:
    def __init__(self, caminho: str | Path):
        self.con = sqlite3.connect(caminho)
        self.con.execute("PRAGMA foreign_keys = ON")
        self.con.executescript(SCHEMA)
        cols = {r[1] for r in self.con.execute("PRAGMA table_info(gastos)")}
        if "fundo" not in cols:  # bancos criados antes do Fundo de Imprevistos
            self.con.execute("ALTER TABLE gastos ADD COLUMN fundo INTEGER NOT NULL DEFAULT 0")
            self.con.commit()

        cols = {r[1] for r in self.con.execute("PRAGMA table_info(bancarios)")}
        if "gasto_id" not in cols:  # liga a transação do banco ao gasto que ela gerou
            self.con.execute("ALTER TABLE bancarios ADD COLUMN gasto_id INTEGER")
            self.con.commit()

        cols = {r[1] for r in self.con.execute("PRAGMA table_info(receber)")}
        for nome, tipo in (("descricao", "TEXT NOT NULL DEFAULT ''"), ("prazo", "TEXT"), ("criado", "TEXT"),
                           ("pago", "REAL NOT NULL DEFAULT 0")):   # recebimentos (27/11): prazo e pagamento parcial
            if nome not in cols:
                self.con.execute(f"ALTER TABLE receber ADD COLUMN {nome} {tipo}")
        self.con.commit()

    def close(self) -> None:
        self.con.close()

    # ------------------------------------------------------------ gastos
    def add_gasto(self, l: Lancamento) -> int:
        cur = self.con.execute(
            "INSERT INTO gastos (data, valor, descricao, categoria, cartao, vr, fundo) VALUES (?,?,?,?,?,?,?)",
            (l.data.isoformat(), l.valor, l.descricao, l.categoria, l.cartao, l.carteira, int(l.fundo)),
        )
        gid = cur.lastrowid
        if l.receber_valor:
            self.con.execute(
                "INSERT INTO receber (gasto_id, pessoa, valor, descricao, criado) VALUES (?,?,?,?,?)",
                (gid, l.receber_de or "alguém", l.receber_valor, l.descricao, l.data.isoformat()),
            )
        self.con.commit()
        return gid

    def categoria_aprendida(self, descricao: str) -> str | None:
        """Categoria que o mesmo nome (loja) recebeu da última vez, se não foi 'Outros'."""
        r = self.con.execute(
            "SELECT categoria FROM gastos WHERE lower(descricao) = lower(?) AND categoria NOT IN ('Outros', 'VR') "
            "ORDER BY id DESC LIMIT 1", (descricao,)).fetchone()
        return r[0] if r else None

    def categoria_banco_por_nome(self, descricao: str) -> str | None:
        """Categoria da Pluggy para a mesma loja: o banco cola a cidade no nome ("JuarezCostaLagesSAO PAULOBR"),
        então compara só letras e exige que o nome do banco comece com o do gasto (mínimo 5 letras)."""
        chave = "".join(ch for ch in descricao.lower() if ch.isalnum())
        if len(chave) < 5:
            return None
        for cat, desc in self.con.execute(
                "SELECT categoria, descricao FROM bancarios WHERE categoria IS NOT NULL ORDER BY n DESC"):
            if "".join(ch for ch in (desc or "").lower() if ch.isalnum()).startswith(chave):
                return cat
        return None

    def gasto(self, gid: int) -> tuple | None:
        """(id, data, valor, descricao, categoria, vr, fundo)"""
        return self.con.execute(
            "SELECT id, data, valor, descricao, categoria, vr, fundo FROM gastos WHERE id = ?", (gid,)).fetchone()

    def corrigir_gasto(self, gid: int, categoria: str | None = None, carteira: int | None = None) -> None:
        if categoria is not None:
            self.con.execute("UPDATE gastos SET categoria = ? WHERE id = ?", (categoria, gid))
        if carteira is not None:
            self.con.execute("UPDATE gastos SET vr = ? WHERE id = ?", (carteira, gid))
        self.con.commit()

    def espalhar_categoria(self, descricao: str, categoria: str) -> int:
        """Os outros gastos 'Outros' com o mesmo nome ganham a categoria ensinada. Devolve quantos mudaram."""
        cur = self.con.execute("UPDATE gastos SET categoria = ? WHERE lower(descricao) = lower(?) AND categoria = 'Outros'",
                               (categoria, descricao))
        self.con.commit()
        return cur.rowcount

    def desfazer(self, gid: int | None = None) -> tuple | None:
        """Apaga o último gasto (ou o de id `gid`)."""
        row = self.con.execute(
            "SELECT id, valor, descricao FROM gastos WHERE id = ?", (gid,)).fetchone() if gid is not None else \
            self.con.execute("SELECT id, valor, descricao FROM gastos ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            self.con.execute("DELETE FROM gastos WHERE id = ?", (row[0],))
            # se veio do banco, quem desfaz não quer que a conciliação lance de novo
            self.con.execute("UPDATE bancarios SET estado = 'ignorado', gasto_id = NULL WHERE gasto_id = ?",
                             (row[0],))
            self.con.execute("UPDATE estornos SET estado = 'ignorado', gasto_id = NULL WHERE gasto_id = ?", (row[0],))
            self.con.commit()
        return row

    def ultimo_gasto(self) -> int | None:
        return self.con.execute("SELECT MAX(id) FROM gastos").fetchone()[0]

    def apagar_gasto(self, gid: int) -> None:
        self.con.execute("DELETE FROM gastos WHERE id = ?", (gid,))
        self.con.commit()

    def primeiro_gasto(self) -> date | None:
        """Data do 1º gasto lançado no bot (marca de quando o controle começou)."""
        r = self.con.execute("SELECT MIN(data) FROM gastos").fetchone()
        return date.fromisoformat(r[0]) if r and r[0] else None

    def gastos_por_dia(self, c: Ciclo) -> dict[date, float]:
        rows = self.con.execute(
            "SELECT data, SUM(valor) FROM gastos WHERE vr = 0 AND fundo = 0 AND data BETWEEN ? AND ? GROUP BY data",
            (c.inicio.isoformat(), c.fim.isoformat()),
        ).fetchall()
        return {date.fromisoformat(d): v for d, v in rows}

    def recategorizar_outros(self, c: Ciclo, categorizar) -> list[tuple[str, float, str]]:
        """Reaplica as palavras-chave nos gastos 'Outros' do ciclo. Devolve (descricao, valor, nova categoria)."""
        mudou = []
        rows = self.con.execute(
            "SELECT g.id, g.descricao, g.valor, g.categoria, "
            "(SELECT b.categoria FROM bancarios b WHERE b.gasto_id = g.id LIMIT 1) "
            "FROM gastos g WHERE g.categoria IN ('Outros', 'VR') AND g.data BETWEEN ? AND ?",
            (c.inicio.isoformat(), c.fim.isoformat())).fetchall()
        for gid, desc, valor, antiga, do_banco in rows:
            nova = categorizar(desc, do_banco)  # palavra-chave → loja aprendida → categoria do banco
            if nova == "Outros" and antiga == "VR":
                nova = "Restaurante"  # lançado antes de o VR ter categoria própria
            if nova != "Outros":
                self.con.execute("UPDATE gastos SET categoria = ? WHERE id = ?", (nova, gid))
                mudou.append((desc, valor, nova))
        self.con.commit()
        return mudou

    def gastos_por_categoria(self, c: Ciclo) -> list[tuple[str, float]]:
        return self.con.execute(
            "SELECT categoria, SUM(valor) s FROM gastos WHERE vr = 0 AND fundo = 0 AND data BETWEEN ? AND ? "
            "GROUP BY categoria ORDER BY s DESC",
            (c.inicio.isoformat(), c.fim.isoformat()),
        ).fetchall()

    def categorias_entre(self, ini: date, fim: date) -> list[tuple[str, float]]:
        return self.con.execute(
            "SELECT categoria, SUM(valor) s FROM gastos WHERE vr = 0 AND fundo = 0 AND data BETWEEN ? AND ? "
            "GROUP BY categoria ORDER BY s DESC",
            (ini.isoformat(), fim.isoformat()),
        ).fetchall()

    def categorias_com_vr(self, ini: date, fim: date) -> list[tuple[str, float, float]]:
        """Para comparar hábitos: (categoria, total com VR, parte paga com VR). Só para exibição:
        o valor do dia continua sem o VR."""
        return self.con.execute(
            "SELECT categoria, SUM(valor) s, COALESCE(SUM(CASE WHEN vr IN (1, 2) THEN valor END), 0) FROM gastos "
            "WHERE fundo = 0 AND data BETWEEN ? AND ? GROUP BY categoria ORDER BY s DESC",
            (ini.isoformat(), fim.isoformat())).fetchall()

    def uso_fundo(self, c: Ciclo) -> float:
        return self.con.execute(
            "SELECT COALESCE(SUM(valor),0) FROM gastos WHERE fundo = 1 AND data BETWEEN ? AND ?",
            (c.inicio.isoformat(), c.fim.isoformat()),
        ).fetchone()[0]

    def primeira_data(self) -> date | None:
        row = self.con.execute(
            "SELECT MIN(d) FROM (SELECT MIN(data) d FROM gastos UNION ALL SELECT MIN(data) FROM ajustes)"
        ).fetchone()
        return date.fromisoformat(row[0]) if row and row[0] else None

    # ------------------------------------------------------------ opções
    def opcao(self, chave: str, padrao: str | None = None) -> str | None:
        row = self.con.execute("SELECT valor FROM opcoes WHERE chave = ?", (chave,)).fetchone()
        return row[0] if row else padrao

    def set_opcao(self, chave: str, valor: str) -> None:
        self.con.execute("INSERT OR REPLACE INTO opcoes (chave, valor) VALUES (?,?)", (chave, valor))
        self.con.commit()

    def ultimo_enviado(self) -> date | None:
        """Dia da última mensagem agendada que saiu (chaves 'enviado:<nome>:<AAAA-MM-DD>')."""
        dias = []
        for (chave,) in self.con.execute("SELECT chave FROM opcoes WHERE chave LIKE 'enviado:%'"):
            try:
                dias.append(date.fromisoformat(chave.rsplit(":", 1)[-1]))
            except ValueError:
                continue
        return max(dias, default=None)

    def apagar_opcao(self, chave: str) -> None:
        self.con.execute("DELETE FROM opcoes WHERE chave = ?", (chave,))
        self.con.commit()

    # ------------------------------------------------------------ bancários (Pluggy)
    def bancario_novo(self, t) -> None:
        """Guarda a transação se ainda não foi vista (não mexe no estado das já vistas)."""
        self.con.execute(
            "INSERT OR IGNORE INTO bancarios (pid, data, valor, descricao, categoria, origem, cartao) "
            "VALUES (?,?,?,?,?,?,?)",
            (t.pid, t.data.isoformat(), t.valor, t.descricao, t.categoria, t.origem, t.cartao))
        self.con.commit()

    def bancarios_estado(self, pids: list[str]) -> dict[str, tuple]:
        """pid -> (n, estado, avisado)"""
        if not pids:
            return {}
        q = ",".join("?" * len(pids))
        rows = self.con.execute(f"SELECT pid, n, estado, avisado FROM bancarios WHERE pid IN ({q})", pids)
        return {r[0]: r[1:] for r in rows}

    def bancario(self, n: int) -> tuple | None:
        return self.con.execute(
            "SELECT n, pid, data, valor, descricao, categoria, origem, cartao, estado FROM bancarios "
            "WHERE n = ?", (n,)).fetchone()

    def set_bancario(self, n: int, estado: str) -> None:
        self.con.execute("UPDATE bancarios SET estado = ? WHERE n = ?", (estado, n))
        self.con.commit()

    def lancar_bancario(self, n: int, l: Lancamento) -> int | None:
        """Lança o gasto e marca a transação como 'lancado' numa transação só do SQLite.
        Só lança se ela ainda não foi lançada (None se já estava): impede lançar duas vezes."""
        with self.con:
            cur = self.con.execute("UPDATE bancarios SET estado = 'lancado' WHERE n = ? AND estado != 'lancado'", (n,))
            if cur.rowcount == 0:
                return None
            gid = self.con.execute(
                "INSERT INTO gastos (data, valor, descricao, categoria, cartao, vr, fundo) VALUES (?,?,?,?,?,?,?)",
                (l.data.isoformat(), l.valor, l.descricao, l.categoria, l.cartao, l.carteira, int(l.fundo))).lastrowid
            self.con.execute("UPDATE bancarios SET gasto_id = ? WHERE n = ?", (gid, n))
        return gid

    # ------------------------------------------------------------ estornos
    def estorno_novo(self, pid: str, d: date, valor: float, descricao: str) -> int | None:
        """Grava o estorno se ainda não foi visto. Devolve o número dele, ou None se já existia."""
        cur = self.con.execute("INSERT OR IGNORE INTO estornos (pid, data, valor, descricao) VALUES (?,?,?,?)",
                               (pid, d.isoformat(), valor, descricao))
        self.con.commit()
        return cur.lastrowid if cur.rowcount else None

    def estorno(self, n: int) -> tuple[date, float, str, str, int | None] | None:
        r = self.con.execute("SELECT data, valor, descricao, estado, gasto_id FROM estornos WHERE n = ?", (n,)).fetchone()
        return (date.fromisoformat(r[0]), *r[1:]) if r else None

    def estornos_recentes(self, limite: int = 15) -> list[tuple[int, date, float, str, str]]:
        rows = self.con.execute("SELECT n, data, valor, descricao, estado FROM estornos ORDER BY n DESC LIMIT ?", (limite,))
        return [(n, date.fromisoformat(d), v, desc, est) for n, d, v, desc, est in rows]

    def estornos_originais(self) -> set[int]:
        """Gastos que já foram devolvidos por um estorno no ciclo: não podem ser devolvidos de novo."""
        return {r[0] for r in self.con.execute(
            "SELECT original_id FROM estornos WHERE estado = 'aplicado' AND original_id IS NOT NULL")}

    def set_estorno(self, n: int, estado: str) -> None:
        self.con.execute("UPDATE estornos SET estado = ?, gasto_id = NULL WHERE n = ?", (estado, n))
        self.con.commit()

    def aplicar_estorno(self, n: int, l: Lancamento, original_id: int | None) -> int | None:
        """Lança o gasto negativo e marca o estorno numa transação só (None se já estava aplicado)."""
        with self.con:
            cur = self.con.execute("UPDATE estornos SET estado = 'aplicado', original_id = ? "
                                   "WHERE n = ? AND estado != 'aplicado'", (original_id, n))
            if cur.rowcount == 0:
                return None
            gid = self.con.execute(
                "INSERT INTO gastos (data, valor, descricao, categoria, cartao, vr, fundo) VALUES (?,?,?,?,?,?,?)",
                (l.data.isoformat(), l.valor, l.descricao, l.categoria, l.cartao, l.carteira, int(l.fundo))).lastrowid
            self.con.execute("UPDATE estornos SET gasto_id = ? WHERE n = ?", (gid, n))
        return gid

    def gastos_para_estorno(self, ini: date, fim: date) -> list[tuple[int, date, float, str, str, str]]:
        """Gastos que saíram do valor do dia: (id, data, valor, descricao, categoria, cartao)."""
        rows = self.con.execute(
            "SELECT id, data, valor, descricao, categoria, cartao FROM gastos "
            "WHERE vr = 0 AND fundo = 0 AND valor > 0 AND data BETWEEN ? AND ? ORDER BY data, id",
            (ini.isoformat(), fim.isoformat()))
        return [(i, date.fromisoformat(d), v, desc, cat, car) for i, d, v, desc, cat, car in rows]

    def gastos_do_banco(self, ini: date, fim: date) -> list[tuple[int, str, float, str]]:
        """Gastos que a conciliação lançou sozinha ou via /lancar: (id, data, valor, descricao)."""
        rows = self.con.execute(
            "SELECT g.id, g.data, g.valor, g.descricao FROM gastos g JOIN bancarios b ON b.gasto_id = g.id "
            "WHERE g.data BETWEEN ? AND ?", (ini.isoformat(), fim.isoformat()))
        return list(rows)

    def ligados(self) -> dict[str, int]:
        """pid -> id do gasto que aquela transação do banco gerou (e que ainda existe)."""
        return dict(self.con.execute("SELECT b.pid, g.id FROM bancarios b JOIN gastos g ON g.id = b.gasto_id "
                                     "WHERE b.estado = 'lancado'"))

    def primeiro_bancario(self) -> date | None:
        """Data da transação do banco mais antiga já vista (None = o banco nunca foi lido)."""
        r = self.con.execute("SELECT MIN(data) FROM bancarios").fetchone()
        return date.fromisoformat(r[0]) if r and r[0] else None

    def ponto_de_partida(self, hoje: date) -> date | None:
        """Último dia em que a pessoa disse como estava o dinheiro dela com o /inicio. O que é de antes já está
        naquele número. `/inicio gastei` guarda a soma no dia anterior ao comando."""
        dias = [date.fromisoformat(r[0]) for r in self.con.execute(
            "SELECT MAX(data) FROM ajustes WHERE data <= ? UNION ALL "
            "SELECT date(MAX(data), '+1 day') FROM gastos WHERE descricao = 'gastos antes do bot' AND data <= ?",
            (hoje.isoformat(), hoje.isoformat())) if r[0]]
        return max(dias, default=None)

    def marcar_avisados(self, ns: list[int]) -> None:
        self.con.executemany("UPDATE bancarios SET avisado = 1 WHERE n = ?", [(n,) for n in ns])
        self.con.commit()

    def gastos_para_casar(self, ini: date, fim: date) -> list[tuple[int, date, float, float, str]]:
        """(id, data, valor seu, valor a receber de amigos, cartão) dos gastos de cartão/conta: do valor do dia,
        do fundo e do "pra viver" (vr=3, `/folga -X descrição`); sem VR/VA, que o banco não cobra.
        Sem o vr=3, a rotina das 20h lançaria de novo no dia o que já saiu do pra viver."""
        rows = self.con.execute(
            "SELECT g.id, g.data, g.valor, COALESCE(SUM(r.valor), 0), COALESCE(g.cartao, '') FROM gastos g "
            "LEFT JOIN receber r ON r.gasto_id = g.id WHERE g.vr IN (0, 3) AND g.valor > 0 AND g.data BETWEEN ? AND ? "
            "GROUP BY g.id", (ini.isoformat(), fim.isoformat()))
        return [(i, date.fromisoformat(d), v, rc, c) for i, d, v, rc, c in rows]

    def registrar_semana(self, ciclo_inicio: date, w, pct: float) -> None:
        """Guarda o fechamento da semana uma vez só (a primeira versão vale, mesmo que depois editem gastos)."""
        self.con.execute(
            "INSERT OR IGNORE INTO semanas (inicio, ciclo, orcamento, gasto, entrada, saldo, carrego_pct, carrego, alocar) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (w.inicio.isoformat(), ciclo_inicio.isoformat(), round(w.orcamento, 2), round(w.gasto, 2),
             round(w.entrada, 2), round(w.saldo, 2), pct, round(w.carrego, 2), round(w.alocar, 2)))
        self.con.commit()

    def gasto_carteira(self, cod: int, c: Ciclo, depois_do_id: int = 0) -> float:
        """Soma dos gastos de uma carteira (1 = VR, 2 = VA) no ciclo, só os lançados depois de um id."""
        return self.con.execute(
            "SELECT COALESCE(SUM(valor),0) FROM gastos WHERE vr = ? AND id > ? AND data BETWEEN ? AND ?",
            (cod, depois_do_id, c.inicio.isoformat(), c.fim.isoformat()),
        ).fetchone()[0]

    def gasto_carteira_desde(self, cod: int, depois_do_id: int) -> float:
        """Gastos de uma carteira lançados depois de um id, em qualquer ciclo."""
        return self.con.execute("SELECT COALESCE(SUM(valor),0) FROM gastos WHERE vr = ? AND id > ?",
                                (cod, depois_do_id)).fetchone()[0]

    def ultimo_gasto_id(self) -> int:
        return self.con.execute("SELECT COALESCE(MAX(id),0) FROM gastos").fetchone()[0]

    def a_receber(self) -> list[tuple[int, str, float]]:
        return self.con.execute(
            "SELECT id, pessoa, valor FROM receber WHERE quitado = 0 ORDER BY id").fetchall()

    def add_receber(self, pessoa: str, valor: float, descricao: str, prazo: date | None, hoje: date) -> int:
        cur = self.con.execute(
            "INSERT INTO receber (gasto_id, pessoa, valor, descricao, prazo, criado) VALUES (NULL,?,?,?,?,?)",
            (pessoa, round(valor, 2), descricao, prazo.isoformat() if prazo else None, hoje.isoformat()))
        self.con.commit()
        return cur.lastrowid

    def a_receber_detalhe(self) -> list[tuple[int, str, float, float, str, str | None]]:
        """(id, pessoa, valor, já pago, descrição, prazo) do que ainda não foi quitado."""
        return self.con.execute(
            "SELECT id, pessoa, valor, pago, descricao, prazo FROM receber WHERE quitado = 0 ORDER BY id").fetchall()

    def receber_item(self, rid: int):
        return self.con.execute("SELECT id, pessoa, valor, quitado, pago FROM receber WHERE id = ?", (rid,)).fetchone()

    def receber_criados(self) -> list[str]:
        """Data de cada dívida em aberto (a do gasto, para as antigas sem data)."""
        return [r[0] for r in self.con.execute(
            "SELECT COALESCE(r.criado, g.data, date('now')) FROM receber r LEFT JOIN gastos g ON g.id = r.gasto_id "
            "WHERE r.quitado = 0")]

    def pagar_receber(self, rid: int, valor: float) -> None:
        """Soma um pagamento; quita quando cobre o total."""
        self.con.execute("UPDATE receber SET pago = ROUND(pago + ?, 2) WHERE id = ?", (valor, rid))
        self.con.execute("UPDATE receber SET quitado = 1 WHERE id = ? AND pago >= valor - 0.009", (rid,))
        self.con.commit()

    def quitar(self, rid: int) -> bool:
        cur = self.con.execute("UPDATE receber SET quitado = 1 WHERE id = ?", (rid,))
        self.con.commit()
        return cur.rowcount > 0

    # ------------------------------------------------------------ parcelas
    def add_parcela(self, p: Parcela) -> None:
        self.con.execute(
            "INSERT INTO parcelas (descricao, valor, restantes, desde, cartao) VALUES (?,?,?,?,?)",
            (p.descricao, p.valor, p.restantes, p.desde.isoformat(), p.cartao),
        )
        self.con.commit()

    def parcelas(self) -> list[Parcela]:
        rows = self.con.execute(
            "SELECT descricao, valor, restantes, desde, cartao FROM parcelas").fetchall()
        return [Parcela(d, v, r, date.fromisoformat(s), c) for d, v, r, s, c in rows]

    # ------------------------------------------------------------ rendas
    def add_renda(self, d: date, valor: float, descricao: str, bonus: bool) -> None:
        self.con.execute(
            "INSERT INTO rendas (data, valor, descricao, bonus) VALUES (?,?,?,?)",
            (d.isoformat(), valor, descricao, int(bonus)),
        )
        self.con.commit()

    def bonus(self, c: Ciclo) -> float:
        return self.con.execute(
            "SELECT COALESCE(SUM(valor),0) FROM rendas WHERE bonus = 1 AND data BETWEEN ? AND ?",
            (c.inicio.isoformat(), c.fim.isoformat()),
        ).fetchone()[0]

    def apagar_ultima_renda(self):
        r = self.con.execute("SELECT id, valor, descricao FROM rendas ORDER BY id DESC LIMIT 1").fetchone()
        if r:
            self.con.execute("DELETE FROM rendas WHERE id = ?", (r[0],))
            self.con.commit()
        return r

    def rendas_extras(self, c: Ciclo) -> float:
        return self.con.execute(
            "SELECT COALESCE(SUM(valor),0) FROM rendas WHERE bonus = 0 AND data BETWEEN ? AND ?",
            (c.inicio.isoformat(), c.fim.isoformat()),
        ).fetchone()[0]

    # ------------------------------------------------------------ ajuste de início
    def set_ajuste(self, c: Ciclo, d: date, livre: float) -> None:
        self.con.execute(
            "INSERT OR REPLACE INTO ajustes (ciclo, data, livre) VALUES (?,?,?)",
            (f"{c.chave[0]:04d}-{c.chave[1]:02d}", d.isoformat(), livre),
        )
        self.con.commit()

    def ajuste(self, c: Ciclo) -> tuple[date, float] | None:
        row = self.con.execute(
            "SELECT data, livre FROM ajustes WHERE ciclo = ?",
            (f"{c.chave[0]:04d}-{c.chave[1]:02d}",),
        ).fetchone()
        return (date.fromisoformat(row[0]), row[1]) if row else None
