"""OpenAI Responses gateway for read-only incident questions."""

import json
import os
from http.client import HTTPException, HTTPSConnection
from typing import Any

from infra.bedrock import LLMGatewayError, ModelTurn

DEFAULT_MODEL = "gpt-6.2-sol"
MAX_RESPONSE_BYTES = 256 * 1024


class OpenAIAskClient:
    def converse(self, system: str, messages: list[dict[str, Any]]) -> ModelTurn:
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise LLMGatewayError("The OpenAI Ask provider is missing its API key")
        request = {
            "model": os.environ.get("OPENAI_MODEL") or DEFAULT_MODEL,
            "input": [
                {"role": "developer", "content": [{"type": "input_text", "text": system}]},
            ] + [
                {"role": message["role"], "content": [
                    {"type": "input_text", "text": block["text"]} for block in message["content"]
                ]}
                for message in messages
            ],
            "store": False,
            "max_output_tokens": 2048,
            "text": {"format": {"type": "json_object"}},
        }
        # A fixed HTTPS origin with no redirects keeps authorization on the API host.
        connection = HTTPSConnection("api.openai.com", timeout=25)
        try:
            connection.request("POST", "/v1/responses", body=json.dumps(request).encode("utf-8"),
                               headers={"Authorization": f"Bearer {api_key}",
                                        "Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise LLMGatewayError(f"OpenAI Responses returned HTTP {response.status}")
            data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise LLMGatewayError("OpenAI Responses exceeded the response size limit")
            result = json.loads(data)
        except (OSError, HTTPException, ValueError, RecursionError):
            # Transport and parsing exceptions may contain private headers or response bodies.
            raise LLMGatewayError("OpenAI Responses request failed") from None
        finally:
            connection.close()
        return self._parse(result)

    @staticmethod
    def _parse(result: Any) -> ModelTurn:
        if not isinstance(result, dict) or result.get("error"):
            raise LLMGatewayError("OpenAI Responses returned an invalid or failed response")
        limitation = ModelTurn(stop_reason="unusable", text="", thinking="")
        if result.get("status") == "incomplete":
            return limitation
        if result.get("status") != "completed" or not isinstance(result.get("output"), list):
            raise LLMGatewayError("OpenAI Responses did not complete the request")

        parts = []
        for item in result["output"]:
            if not isinstance(item, dict):
                return limitation
            if item.get("type") == "reasoning":
                continue
            if (item.get("type") != "message" or item.get("role") != "assistant"
                    or item.get("status") != "completed"):
                return limitation
            if item.get("phase") == "commentary":
                continue
            content = item.get("content")
            if parts or not isinstance(content, list) or not content:
                return limitation
            for block in content:
                if (not isinstance(block, dict) or block.get("type") != "output_text"
                        or not isinstance(block.get("text"), str)):
                    return limitation
                parts.append(block["text"])
        if not parts:
            return limitation
        return ModelTurn(stop_reason="end_turn", text="".join(parts), thinking="")
