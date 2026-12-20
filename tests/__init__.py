"""Os testes usam um config fictício (tests/config_teste.toml), nunca o config.toml de quem instala."""
import os
from pathlib import Path

CONFIG = Path(__file__).resolve().parent / "config_teste.toml"
os.environ["FINANCAS_CONFIG"] = str(CONFIG)
