"""Thin OpenAI chat wrapper. Returns the assistant message as a plain dict."""
import os

from openai import AsyncOpenAI


class OpenAILLM:
    def __init__(self, model: str | None = None):
        self.client = AsyncOpenAI()  # reads OPENAI_API_KEY
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    async def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        kwargs = {"model": self.model, "messages": messages}
        if tools:
            kwargs["tools"] = tools
        resp = await self.client.chat.completions.create(**kwargs)
        return resp.choices[0].message.model_dump(exclude_none=True)
