"""Multi-provider LLM chain supporting Groq (primary), OpenRouter (fallback), and Gemini."""
import os
import httpx
from pathlib import Path
from src.config import settings, BASE_DIR
from src.utils.logging import get_logger

logger = get_logger(__name__)


def _load_system_prompt() -> str:
    prompt_file = BASE_DIR / "prompts" / "system_prompt.md"
    if prompt_file.exists():
        try:
            return prompt_file.read_text(encoding="utf-8")
        except Exception:
            pass
    return """You are an expert Dota 2 assistant. You answer questions ONLY based on the provided context data.

RULES:
1. ONLY use information from the provided context. Never rely on your training data for game-specific facts.
2. If the context doesn't contain enough information, say "I don't have current data on this" rather than guessing.
3. If a game feature has been removed (marked as None/null), explicitly tell the user it was removed and explain what replaced it if that info is available.
4. Always mention the current patch version at the end of your answer.
5. Be concise but thorough. Use bullet points for clarity.
6. For mechanic interactions, explain the interaction step by step.
7. For item recommendations, explain WHY the item works well, don't just list items."""


SYSTEM_PROMPT = _load_system_prompt()


def is_valid_key(key: str | None) -> bool:
    if not key:
        return False
    k = key.strip()
    return bool(k and not k.startswith("your_") and not k.startswith("optional_"))


class DotaLLM:
    def __init__(
        self,
        groq_api_key: str | None = None,
        openrouter_api_key: str | None = None,
        gemini_api_key: str | None = None,
        load_defaults: bool = True,
    ):
        raw_groq = groq_api_key if groq_api_key is not None else (
            getattr(settings, 'groq_api_key', None) or os.getenv('GROQ_API_KEY') if load_defaults else None
        )
        raw_openrouter = openrouter_api_key if openrouter_api_key is not None else (
            getattr(settings, 'openrouter_api_key', None) or os.getenv('OPENROUTER_API_KEY') if load_defaults else None
        )
        raw_gemini = gemini_api_key if gemini_api_key is not None else (
            getattr(settings, 'gemini_api_key', None) or os.getenv('GEMINI_API_KEY') if load_defaults else None
        )

        self.groq_api_keys = [
            k.strip() for k in (raw_groq or "").split(",") if is_valid_key(k)
        ]
        self.groq_api_key = self.groq_api_keys[0] if self.groq_api_keys else None
        self.openrouter_api_key = raw_openrouter.strip() if is_valid_key(raw_openrouter) else None
        self.gemini_api_key = raw_gemini.strip() if is_valid_key(raw_gemini) else None

        self.gemini_client = None
        if self.gemini_api_key:
            try:
                from google import genai
                self.gemini_client = genai.Client(api_key=self.gemini_api_key)
            except Exception as e:
                logger.error(f"Failed to initialize Gemini client: {e}")
                self.gemini_client = None

        if self.groq_api_key:
            logger.info("DotaLLM configured with primary provider: Groq")
        if self.openrouter_api_key:
            logger.info("DotaLLM configured with fallback provider: OpenRouter")
        if self.gemini_client:
            logger.info("DotaLLM configured with additional provider: Gemini")

    @property
    def is_available(self) -> bool:
        return bool(self.groq_api_key or self.openrouter_api_key or self.gemini_client)

    @property
    def active_provider_name(self) -> str:
        if self.groq_api_key:
            return "Groq (with OpenRouter fallback)" if self.openrouter_api_key else "Groq"
        elif self.openrouter_api_key:
            return "OpenRouter"
        elif self.gemini_client:
            return "Gemini"
        return "None (Offline Grounding Preview)"

    def _call_groq(self, prompt: str, models: list[str] | None = None, max_tokens: int = 1500) -> str:
        url = "https://api.groq.com/openai/v1/chat/completions"
        keys = self.groq_api_keys if getattr(self, "groq_api_keys", None) else ([self.groq_api_key] if self.groq_api_key else [])
        target_models = models or ["qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"]
        last_error = None

        for api_key in keys:
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            for model in target_models:
                try:
                    payload = {
                        "model": model,
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.2,
                        "max_tokens": max_tokens,
                    }
                    with httpx.Client(timeout=25.0) as client:
                        resp = client.post(url, headers=headers, json=payload)
                        resp.raise_for_status()
                        data = resp.json()
                        return data["choices"][0]["message"]["content"]
                except Exception as e:
                    last_error = e
                    logger.warning(f"Groq model {model} attempt failed: {e}")

        raise RuntimeError(f"All Groq models failed: {last_error}")

    def ask_fast(self, system_prompt: str, user_prompt: str, max_tokens: int = 250) -> str:
        """Low-latency helper for entity normalization/classification on Groq 8B."""
        keys = self.groq_api_keys if getattr(self, "groq_api_keys", None) else ([self.groq_api_key] if self.groq_api_key else [])
        if not keys:
            return ""
        url = "https://api.groq.com/openai/v1/chat/completions"
        for api_key in keys:
            try:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(
                        url,
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json={
                            "model": "openai/gpt-oss-20b",
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                            "temperature": 0.0,
                            "max_tokens": max_tokens,
                        },
                    )
                    resp.raise_for_status()
                    return resp.json()["choices"][0]["message"]["content"]
            except Exception as e:
                logger.debug(f"Fast Groq call failed: {e}")
        return ""

    def _call_openrouter(self, prompt: str) -> str:
        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.openrouter_api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/dota2ai",
            "X-Title": "Dota 2 AI Assistant"
        }
        models = ["openai/gpt-4o-mini", "meta-llama/llama-3.3-70b-instruct"]
        last_error = None

        for model in models:
            try:
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ],
                    "temperature": 0.2,
                    "max_tokens": 1500
                }
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    data = resp.json()
                    return data["choices"][0]["message"]["content"]
            except Exception as e:
                last_error = e
                logger.warning(f"OpenRouter model {model} attempt failed: {e}")

        raise RuntimeError(f"All OpenRouter models failed: {last_error}")

    def _call_gemini(self, prompt: str) -> str:
        full_content = f"{SYSTEM_PROMPT}\n\n{prompt}"
        response = self.gemini_client.models.generate_content(
            model="gemini-2.5-flash",
            contents=full_content
        )
        return response.text

    def ask(self, question: str, context: str) -> str:
        if not self.is_available:
            return (
                "⚠️ **No valid LLM API key configured.**\n\n"
                "Please configure `GROQ_API_KEY`, `OPENROUTER_API_KEY`, or `GEMINI_API_KEY` in `.env`.\n\n"
                "### Retrieved Grounding Context:\n"
                f"{context}"
            )

        user_prompt = f"Context:\n{context}\n\nQuestion:\n{question}"

        # 1. Try Groq (Primary)
        if self.groq_api_key:
            try:
                logger.info("Generating response with Groq...")
                return self._call_groq(user_prompt)
            except Exception as e:
                logger.warning(f"Groq generation failed ({e}), falling back...")

        # 2. Try OpenRouter (Fallback)
        if self.openrouter_api_key:
            try:
                logger.info("Generating response with OpenRouter (fallback)...")
                return self._call_openrouter(user_prompt)
            except Exception as e:
                logger.warning(f"OpenRouter generation failed ({e}), falling back...")

        # 3. Try Gemini (Additional Fallback)
        if self.gemini_client:
            try:
                logger.info("Generating response with Gemini...")
                return self._call_gemini(user_prompt)
            except Exception as e:
                logger.error(f"Gemini generation failed: {e}")

        return (
            "⚠️ All LLM providers failed to generate a response. Please check network/rate limits.\n\n"
            "### Retrieved Grounding Context:\n"
            f"{context}"
        )
