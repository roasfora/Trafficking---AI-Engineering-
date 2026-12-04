import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

if not os.getenv("AULA10_NO_DOTENV"):      # testes definem-no para ficarem herméticos
    load_dotenv(ROOT / ".env")          # não sobrepõe variáveis já definidas no ambiente
STATE = pathlib.Path(os.getenv("AULA10_STATE_FILE") or ROOT / ".deploy_state.json")


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(update: dict) -> None:
    s = load_state()
    s.update(update)
    STATE.write_text(json.dumps(s, indent=2))


def need(**kv):
    missing = [k for k, v in kv.items() if not v]
    if missing:
        raise SystemExit(f"Falta configurar no .env: {', '.join(missing)}")
