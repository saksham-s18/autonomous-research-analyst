"""LLM provider abstraction and implementations."""

import asyncio
import copy
from abc import ABC, abstractmethod
from typing import Any, TypeVar

from openai import APIConnectionError, AsyncOpenAI, InternalServerError, RateLimitError
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


def sanitize_ollama_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Recursively remove unsupported maxLength constraints from a JSON schema copy."""
    clean = copy.deepcopy(schema)

    def _strip(obj: Any) -> None:
        if isinstance(obj, dict):
            obj.pop("maxLength", None)
            for value in obj.values():
                _strip(value)
        elif isinstance(obj, list):
            for item in obj:
                _strip(item)

    _strip(clean)
    return clean


class LLMClient(ABC):
    """Abstract interface for structured LLM generation."""

    @abstractmethod
    async def generate_structured(
        self,
        prompt: str,
        output_schema: type[T],
    ) -> T:
        """Generate and validate structured output from an LLM."""
        raise NotImplementedError


class OpenAICompatibleLLMClient(LLMClient):
    """LLM client for OpenAI-compatible APIs."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 0,
        strip_max_length_schema: bool = False,
    ) -> None:
        self.model = model
        self.max_retries = max_retries
        self.strip_max_length_schema = strip_max_length_schema

        self.client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
        )

    async def generate_structured(
        self,
        prompt: str,
        output_schema: type[T],
    ) -> T:
        """Generate structured output using the provider."""

        attempt = 0

        while True:
            try:
                if self.strip_max_length_schema:
                    sanitized_schema = sanitize_ollama_schema(
                        output_schema.model_json_schema()
                    )
                    completion = await self.client.chat.completions.create(
                        model=self.model,
                        messages=[
                            {
                                "role": "system",
                                "content": (
                                    "Return only information that "
                                    "satisfies the requested "
                                    "structured schema."
                                ),
                            },
                            {
                                "role": "user",
                                "content": prompt,
                            },
                        ],
                        response_format={
                            "type": "json_schema",
                            "json_schema": {
                                "name": output_schema.__name__,
                                "schema": sanitized_schema,
                                "strict": True,
                            },
                        },
                    )

                    content = completion.choices[0].message.content
                    if not content:
                        raise RuntimeError(
                            "LLM returned no structured output."
                        )

                    return output_schema.model_validate_json(content)

                completion = (
                    await self.client.beta.chat.completions.parse(
                        model=self.model,
                        messages=[
                            {
                                "role": "system",
                                "content": (
                                    "Return only information that "
                                    "satisfies the requested "
                                    "structured schema."
                                ),
                            },
                            {
                                "role": "user",
                                "content": prompt,
                            },
                        ],
                        response_format=output_schema,
                    )
                )

                message = completion.choices[0].message

                if message.parsed is None:
                    raise RuntimeError(
                        "LLM returned no structured output."
                    )

                return message.parsed

            except (
                InternalServerError,
                RateLimitError,
                APIConnectionError,
            ):
                if attempt >= self.max_retries:
                    raise

                delay = 2**attempt
                await asyncio.sleep(delay)
                attempt += 1