"""번역에 쓰는 LLM API. Claude, OpenAI, Gemini를 같은 방식으로 부른다."""

from __future__ import annotations

import os
import threading
from abc import ABC, abstractmethod
from typing import Any

import httpx
import httpx2

from .source import PaperError

# --model에 공급자 이름만 쓰면 고르는 모델
DEFAULT_MODELS = {
    "claude": "claude-opus-5-6",
    "openai": "gpt-6.2-sol",
    "gemini": "gemini-3.8-flash",
}
# API 대신 구독을 쓰는 도구와 기본 모델. 모델을 고르려면 claude-code:<모델 이름>으로 쓴다.
SUBSCRIPTIONS = {
    "claude-code": DEFAULT_MODELS["claude"],
    "codex": DEFAULT_MODELS["openai"],
    "antigravity": "gemini-helium-low",  # 추론 강도까지 모델 이름에 들어간다.
}
DEFAULT_PROVIDER = "claude-code"

MAX_OUTPUT_TOKENS = 64_000
# 병렬로 보내므로 사용량 한도에 걸리면 SDK가 기다렸다가 다시 보내게 한다.
MAX_RETRIES = 6


class TranslationError(PaperError):
    """번역을 끝내지 못했다. 끝난 부분은 저장되어 있다."""


class LLM(ABC):
    name: str

    def __init__(self, model: str) -> None:
        self.model = model
        self.input_tokens = 0
        self.output_tokens = 0
        self._lock = threading.Lock()

    @abstractmethod
    def ask(self, system: str, content: str) -> str:
        """응답의 글을 돌려준다. 거절되면 빈 문자열이다. 실패하면 TranslationError를 낸다."""

    def summary(self) -> str:
        """번역을 마친 뒤 알려 줄 말."""
        return ""

    def _count(self, input_tokens: int | None, output_tokens: int | None) -> None:
        with self._lock:
            self.input_tokens += input_tokens or 0
            self.output_tokens += output_tokens or 0

    def _unauthorized(self) -> TranslationError:
        return TranslationError(f"{self.name} API 인증에 실패했습니다. API 키를 확인하세요.")

    def _forbidden(self, message: str) -> TranslationError:
        return TranslationError(f"이 API 키로는 {self.model} 모델을 쓸 수 없습니다: {message}")

    def _no_model(self) -> TranslationError:
        return TranslationError(f"{self.name}에 없는 모델입니다: {self.model}")

    def _limited(self, message: str) -> TranslationError:
        return TranslationError(f"{self.name} API 사용량 한도에 걸렸습니다. 한도나 잔액을 확인하세요: {message}")

    def _failed(self, code: object, message: str) -> TranslationError:
        return TranslationError(f"{self.name} API 오류({code}): {message}")

    def _disconnected(self) -> TranslationError:
        return TranslationError(f"{self.name} API에 연결하지 못했습니다. 네트워크를 확인하세요.")


class Claude(LLM):
    name = "Claude"
    # 안전 분류기가 거절한 요청을 서버가 다른 모델로 다시 처리해 주는 모델들
    _FALLBACK_MODELS = ("claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-fable-5")

    def __init__(self, model: str, client: Any = None) -> None:
        super().__init__(model)
        import anthropic

        self.sdk = anthropic
        self.client = client or anthropic.Anthropic(max_retries=MAX_RETRIES)
        if not (self.client.api_key or self.client.auth_token or self.client.credentials):
            raise TranslationError(
                "Claude API 인증 정보가 없습니다. 다음 중 하나를 준비하세요.\n"
                "  - ant auth login (ant CLI 필요)\n"
                "  - 환경 변수 ANTHROPIC_API_KEY\n"
                "다른 API를 쓰려면 --model openai 또는 --model gemini를, 구독을 쓰려면 --model claude-code를 붙이세요."
            )

    def ask(self, system: str, content: str) -> str:
        extra = {}
        if self.model.startswith(self._FALLBACK_MODELS):
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        sdk = self.sdk
        try:
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                system=system,
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": content}],
                **extra,
            ) as stream:
                message = stream.get_final_message()
        except sdk.AuthenticationError as error:
            raise self._unauthorized() from error
        except sdk.PermissionDeniedError as error:
            raise self._forbidden(error.message) from error
        except sdk.NotFoundError as error:
            raise self._no_model() from error
        except sdk.RateLimitError as error:
            raise self._limited(error.message) from error
        except sdk.APIStatusError as error:
            raise self._failed(error.status_code, error.message) from error
        # 응답을 받는 도중 끊기면 SDK가 감싸지 않은 httpx2 오류가 그대로 온다.
        except (sdk.APIConnectionError, httpx2.TransportError) as error:
            raise self._disconnected() from error
        usage = message.usage
        self._count(
            usage.input_tokens
            + (usage.cache_creation_input_tokens or 0)
            + (usage.cache_read_input_tokens or 0),
            usage.output_tokens,
        )
        if message.stop_reason == "refusal":
            return ""
        return "".join(block.text for block in message.content if block.type == "text")


class OpenAI(LLM):
    name = "OpenAI"

    def __init__(self, model: str, client: Any = None) -> None:
        super().__init__(model)
        if client is None and not os.environ.get("OPENAI_API_KEY"):
            raise TranslationError("OpenAI API 키가 없습니다. 환경 변수 OPENAI_API_KEY를 설정하세요.")
        import openai

        self.sdk = openai
        self.client = client or openai.OpenAI(max_retries=MAX_RETRIES)

    def ask(self, system: str, content: str) -> str:
        sdk = self.sdk
        extra = {}
        # 추론 모델이 아닌 예전 모델은 reasoning을 받지 않는다.
        if not self.model.startswith(("gpt-4", "gpt-3", "chatgpt-")):
            extra = {"reasoning": {"effort": "low"}}
        text: list[str] = []
        final = None
        try:
            with self.client.responses.create(
                model=self.model,
                instructions=system,
                input=content,
                max_output_tokens=MAX_OUTPUT_TOKENS if extra else None,
                store=False,
                stream=True,
                **extra,
            ) as stream:
                for event in stream:
                    if event.type == "response.output_text.delta":
                        text.append(event.delta)
                    elif event.type in ("response.completed", "response.incomplete", "response.failed"):
                        final = event.response
                    elif event.type == "error":
                        raise self._failed(event.code, event.message)
        except sdk.AuthenticationError as error:
            raise self._unauthorized() from error
        except sdk.PermissionDeniedError as error:
            raise self._forbidden(error.message) from error
        except sdk.NotFoundError as error:
            raise self._no_model() from error
        except sdk.RateLimitError as error:
            raise self._limited(error.message) from error
        except sdk.APIStatusError as error:
            raise self._failed(error.status_code, error.message) from error
        except (sdk.APIConnectionError, httpx2.TransportError) as error:
            raise self._disconnected() from error
        except sdk.APIError as error:  # 응답 도중에 온 오류
            raise self._failed(error.code or "stream", error.message) from error
        if final is None:
            raise self._disconnected()
        if final.usage:
            self._count(final.usage.input_tokens, final.usage.output_tokens)
        if final.status == "failed":
            error = final.error
            raise self._failed(error.code if error else "failed", error.message if error else "")
        # 길이 제한이나 필터로 잘렸어도 완성된 블록은 쓸 수 있다.
        return "".join(text)


class Gemini(LLM):
    name = "Gemini"

    def __init__(self, model: str, client: Any = None) -> None:
        super().__init__(model)
        if client is None and not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
            raise TranslationError("Gemini API 키가 없습니다. 환경 변수 GEMINI_API_KEY를 설정하세요.")
        from google import genai

        self.sdk = genai
        self.client = client or genai.Client(
            http_options=genai.types.HttpOptions(
                retry_options=genai.types.HttpRetryOptions(attempts=MAX_RETRIES + 1)
            )
        )

    def ask(self, system: str, content: str) -> str:
        types = self.sdk.types
        options: dict[str, Any] = {}
        # thinking_level은 Gemini 3부터 쓸 수 있다.
        if not self.model.startswith(("gemini-1", "gemini-2")):
            options["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")
        text: list[str] = []
        usage = None
        finished = False
        try:
            for chunk in self.client.models.generate_content_stream(
                model=self.model,
                contents=content,
                config=types.GenerateContentConfig(
                    system_instruction=system, max_output_tokens=MAX_OUTPUT_TOKENS, **options
                ),
            ):
                usage = chunk.usage_metadata or usage
                if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                    finished = True
                for candidate in (chunk.candidates or [])[:1]:
                    finished = finished or candidate.finish_reason is not None
                    for part in (candidate.content and candidate.content.parts) or []:
                        if part.text and not part.thought:
                            text.append(part.text)
        except self.sdk.errors.APIError as error:
            message = error.message or ""
            # 잘못된 키는 401이 아니라 400으로 온다.
            if error.code == 401 or "API key" in message:
                raise self._unauthorized() from error
            if error.code == 403:
                raise self._forbidden(message) from error
            if error.code == 404:
                raise self._no_model() from error
            if error.code == 429:
                raise self._limited(message) from error
            raise self._failed(error.code, message) from error
        except (httpx.TransportError, httpx2.TransportError) as error:
            raise self._disconnected() from error
        if not finished:
            raise self._disconnected()
        if usage:
            self._count(
                usage.prompt_token_count,
                (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0),
            )
        return "".join(text)


def resolve_model(model: str | None) -> str:
    """공급자 이름(claude-code, codex, antigravity, claude, openai, gemini)이면 그 기본 모델로 바꾼다."""
    model = (model or DEFAULT_PROVIDER).strip()
    prefix, _, name = model.partition(":")
    if default := SUBSCRIPTIONS.get(prefix.lower()):
        name = name.strip() or default
        if _provider(name) is not _provider(default):
            raise PaperError(f"{prefix}에서는 쓸 수 없는 모델입니다: {name}")
        return f"{prefix.lower()}:{name}"
    model = DEFAULT_MODELS.get(model.lower(), model)
    _provider(model)
    return model


def _provider(model: str) -> type[LLM]:
    if model.startswith("claude-"):
        return Claude
    if model.startswith(("gpt-", "chatgpt-", "o1", "o3", "o4")):
        return OpenAI
    if model.startswith("gemini-"):
        return Gemini
    raise PaperError(
        f"알 수 없는 모델입니다: {model}\nclaude-code, codex, antigravity, claude, openai, gemini 중 하나나 각 회사의 모델 이름을 쓰세요."
    )


def make_llm(model: str | None) -> LLM:
    model = resolve_model(model)
    tool, _, name = model.partition(":")
    if tool in SUBSCRIPTIONS:
        from .subscription import Antigravity, ClaudeCode, Codex

        return {"claude-code": ClaudeCode, "codex": Codex, "antigravity": Antigravity}[tool](name)
    return _provider(model)(model)
