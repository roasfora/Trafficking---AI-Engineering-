"""Entry point do zip do Runtime (direct code deployment): `main.py` na raiz do pacote.

Com ENABLE_OBSERVABILITY=true o Runtime arranca-o via `opentelemetry-instrument` (ADOT). O pacote
openinference-instrumentation-langchain (extra `observability`) é detetado e ativado por esse arranque: não é preciso código aqui.
"""
from app.runtime import app

if __name__ == "__main__":
    app.run()
