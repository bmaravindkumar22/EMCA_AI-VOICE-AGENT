"""Phase 2 Reasoning & Triage Adapter: AWS Bedrock Nova Pro / Lite via boto3 Converse API."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from app.config import Settings
from app.errors import ProviderError


class AWSBedrockNovaAdapter:
    """Structured clinical triage & multilingual response generation via AWS Bedrock Nova LLM."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3

            kwargs: dict[str, Any] = {"region_name": self.settings.aws_region}
            if self.settings.aws_access_key_id and self.settings.aws_secret_access_key:
                kwargs["aws_access_key_id"] = self.settings.aws_access_key_id
                kwargs["aws_secret_access_key"] = self.settings.aws_secret_access_key
            self._client = boto3.client("bedrock-runtime", **kwargs)
        return self._client

    def converse(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 180,
        temperature: float = 0.2,
    ) -> str:
        """Invoke AWS Bedrock Nova Converse API synchronously."""
        if not self.settings.aws_configured:
            raise ProviderError("aws_bedrock", "AWS credentials are not set")

        bedrock_messages = [
            {
                "role": m["role"] if m["role"] in {"user", "assistant"} else "user",
                "content": [{"text": m["content"]}],
            }
            for m in messages
            if m.get("content", "").strip()
        ]
        if not bedrock_messages:
            raise ProviderError("aws_bedrock", "no message to send")

        try:
            client = self._get_client()
            resp = client.converse(
                modelId=self.settings.bedrock_llm_model_id,
                system=[{"text": system_prompt}],
                messages=bedrock_messages,
                inferenceConfig={
                    "maxTokens": max_tokens,
                    "temperature": temperature,
                },
            )
            blocks = resp.get("output", {}).get("message", {}).get("content", [])
            joined = "\n".join(b["text"] for b in blocks if isinstance(b, dict) and b.get("text")).strip()
        except Exception as exc:
            raise ProviderError("aws_bedrock", str(exc)) from exc
        if not joined:
            raise ProviderError("aws_bedrock", "empty reply")
        return joined

    async def async_converse(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 180,
        temperature: float = 0.2,
    ) -> str:
        """Non-blocking wrapper around boto3 Bedrock Converse."""
        return await asyncio.to_thread(
            self.converse,
            system_prompt,
            messages,
            max_tokens,
            temperature,
        )

    @staticmethod
    def parse_structured_reply(raw_text: str) -> dict[str, Any] | None:
        """Parse optional JSON payload `{spoken, english, triage_updates}` from LLM output."""
        if not raw_text:
            return None
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if len(lines) >= 3:
                cleaned = "\n".join(lines[1:-1]).strip()
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            obj = json.loads(cleaned[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
