"""Backend de retrieval via AgentCore Gateway (MCP, autenticação IAM / SigV4).

EXPERIMENTAL — escrito segundo a doc do MCP e do Gateway, **não testado contra um Gateway real** (ver docs/AGENTCORE_GATEWAY.md).
O contrato `search_internal_knowledge` é o mesmo dos outros backends: devolve [{text, source, score}].
Sem tokens nem endpoints no código: GATEWAY_URL e GATEWAY_KB_TOOL vêm do ambiente; as credenciais da cadeia boto3.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from app.config import Settings


def sigv4_auth(region: str, service: str = "bedrock-agentcore"):
    """httpx.Auth que assina cada pedido com SigV4 (credenciais da cadeia padrão boto3)."""
    import boto3
    import httpx
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    class _Auth(httpx.Auth):
        requires_request_body = True

        def __init__(self):
            self._creds = boto3.Session().get_credentials()

        def auth_flow(self, request: httpx.Request):
            aws = AWSRequest(method=request.method, url=str(request.url), data=request.content,
                             headers={"content-type": request.headers.get("content-type", "application/json")})
            SigV4Auth(self._creds.get_frozen_credentials(), service, region).add_auth(aws)
            for k, v in aws.headers.items():
                request.headers[k] = v
            yield request

    return _Auth()


def parse_retrieve_content(blocks: list[Any]) -> list[dict[str, Any]]:
    """Converte o conteúdo MCP (blocos de texto, normalmente JSON com retrievalResults) em [{text, source, score}]."""
    from app.tools.knowledge import _s3_key

    results: list[dict[str, Any]] = []
    for b in blocks:
        text = getattr(b, "text", None) if not isinstance(b, dict) else b.get("text")
        if not text:
            continue
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            results.append({"text": text, "source": None, "score": None})
            continue
        for r in data.get("retrievalResults", []) if isinstance(data, dict) else []:
            results.append({"text": r.get("content", {}).get("text", ""), "score": r.get("score"),
                            "source": _s3_key(r.get("location", {}).get("s3Location", {}).get("uri"))})
    return results


class GatewayKnowledgeBackend:
    name = "gateway"

    def __init__(self, settings: Settings):
        self._url, self._tool, self._region = settings.gateway_url, settings.gateway_kb_tool, settings.aws_region

    async def _call(self, query: str, top_k: int) -> list[dict[str, Any]]:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        async with streamablehttp_client(self._url, auth=sigv4_auth(self._region)) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {t.name: t for t in (await session.list_tools()).tools}
                if self._tool not in tools:
                    raise RuntimeError(f"tool {self._tool!r} not exposed by the gateway; available: {sorted(tools)}")
                props = tools[self._tool].inputSchema.get("properties", {})
                key = next((k for k in ("query", "text", "retrievalQuery") if k in props), None)
                if key is None:
                    raise RuntimeError(f"cannot map the query to the tool input schema: {sorted(props)}")
                result = await session.call_tool(self._tool, {key: query})
                if result.isError:
                    raise RuntimeError("gateway tool returned an error")
                return parse_retrieve_content(result.content)[:top_k]

    def search(self, query: str, top_k: int) -> list[dict[str, Any]]:
        return asyncio.run(self._call(query, top_k))
