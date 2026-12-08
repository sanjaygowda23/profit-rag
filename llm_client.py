"""One wrapper for any OpenAI-compatible LLM (Gemini, OpenAI, Groq, Grok, OpenRouter, Ollama).

Switching provider = changing LLM_BASE_URL / LLM_MODEL / LLM_API_KEY in .env.
"""
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


class LLMNotConfigured(RuntimeError):
    pass


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    estimated: bool = False  # True when the provider returned no usage data


def _cfg(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def provider() -> str:
    return _cfg("LLM_PROVIDER", "gemini")


def model_name() -> str:
    return _cfg("LLM_MODEL")


def is_configured() -> bool:
    key = _cfg("LLM_API_KEY")
    has_key = (bool(key) and key != "your_key_here") or provider() == "ollama"
    return bool(model_name() and _cfg("LLM_BASE_URL") and has_key)


def estimate_tokens(text: str) -> int:
    """Rough fallback: ~4 characters per token."""
    return max(1, round(len(text) / 4))


_client = None


def _get_client():
    global _client
    if _client is None:
        if not is_configured():
            raise LLMNotConfigured(
                "No LLM configured. Set LLM_API_KEY, LLM_BASE_URL and LLM_MODEL in .env.")
        from openai import OpenAI
        _client = OpenAI(api_key=_cfg("LLM_API_KEY") or "ollama",
                         base_url=_cfg("LLM_BASE_URL"), timeout=30, max_retries=2)
    return _client


def ask(prompt: str) -> LLMResult:
    """Send one short prompt; return text + token usage."""
    kwargs = dict(
        model=model_name(),
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=int(_cfg("LLM_MAX_TOKENS", "40")),
    )
    effort = _cfg("LLM_REASONING_EFFORT")  # e.g. "none" to disable thinking on Gemini 2.5
    if effort:
        kwargs["reasoning_effort"] = effort

    resp = _get_client().chat.completions.create(**kwargs)
    text = (resp.choices[0].message.content or "").strip()

    u = resp.usage
    if u is not None and u.prompt_tokens is not None:
        inp = u.prompt_tokens
        out = u.completion_tokens or 0
        # Some providers (e.g. Gemini thinking models) bill hidden tokens that only
        # show up in total_tokens; count them as output so the counter is honest.
        if u.total_tokens and u.total_tokens > inp + out:
            out = u.total_tokens - inp
        return LLMResult(text, inp, out, estimated=False)

    return LLMResult(text, estimate_tokens(prompt), estimate_tokens(text), estimated=True)
