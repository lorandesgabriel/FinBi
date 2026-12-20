"""Backup do banco: cópia diária na pasta `backups/` e cópia semanal enviada ao Telegram.

A cópia usa a API de backup do SQLite, que é consistente mesmo com o banco em uso.
Funções sem Telegram e sem Flask, para testar sozinhas.
"""
from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

PREFIXO = "financas-"


def copiar(db: sqlite3.Connection, pasta: Path, dia: date, manter: int = 14) -> Path:
    """Grava `financas-AAAA-MM-DD.db` em `pasta` e apaga as mais antigas (fica com `manter`)."""
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"{PREFIXO}{dia.isoformat()}.db"
    tmp = destino.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    try:
        db.backup(out)
    finally:
        out.close()
    tmp.replace(destino)
    for velho in sorted(pasta.glob(f"{PREFIXO}*.db"))[:-manter]:
        velho.unlink(missing_ok=True)
    return destino


def conferir(arquivo: Path) -> int:
    """Abre a cópia e devolve quantos gastos ela tem; levanta erro se estiver corrompida."""
    con = sqlite3.connect(arquivo)
    try:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("integrity_check falhou")
        return con.execute("SELECT COUNT(*) FROM gastos").fetchone()[0]
    finally:
        con.close()
