import os
import pathlib
import sys

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "evaluation")]
# Testes herméticos: as variáveis de ambiente têm prioridade sobre o .env, que pode apontar para o Bedrock real.
for k in ("BEDROCK_MODEL_ID", "KB_ID", "GATEWAY_URL", "PG_DSN", "RUNTIME_ROLE_ARN", "DEPLOY_BUCKET", "AGENT_RUNTIME_ARN", "MEMORY_ID",
          "KB_DATA_SOURCE_ID", "KB_BUCKET", "KB_ROLE_ARN"):
    os.environ[k] = ""          # vazio (não removido): senão o pydantic voltaria a ler o valor do .env
os.environ.update(AULA10_NO_DOTENV="1", MODEL_BACKEND="offline", KNOWLEDGE_BACKEND="local", DATA_BACKEND="synthetic")
os.environ.update(AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", AWS_DEFAULT_REGION="eu-central-1")

from app.config import Settings  # noqa: E402


class ScriptedModel(BaseChatModel):
    """Modelo de teste: devolve as AIMessage por ordem (a última repete-se). Não simula o Bedrock."""
    script: list = []
    calls: int = 0

    @property
    def _llm_type(self):
        return "scripted-test"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        msg = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])


def tool_call(name, args, i=0):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"c{i}", "type": "tool_call"}])


@pytest.fixture
def settings():
    return Settings(_env_file=None)


@pytest.fixture
def scripted():
    return ScriptedModel
