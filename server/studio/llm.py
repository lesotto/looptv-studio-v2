"""LLM access for the agents. Every agent returns strict JSON.

Profiles (env STUDIO_LLM):
  preview   - Hosted Claude via Anthropic SDK proxy (default in the hosted demo)
  anthropic - Your own Anthropic key (ANTHROPIC_API_KEY, STUDIO_LLM_MODEL)
  ollama    - A local model on the Mac mini through Ollama's OpenAI-compatible API
"""
import base64, json, os, re


PROFILE = os.environ.get("STUDIO_LLM", "preview")
MODEL = os.environ.get("STUDIO_LLM_MODEL", "claude_sonnet_5_5" if PROFILE == "preview" else
                       ("qwen3:14b" if PROFILE == "ollama" else "claude-sonnet-4-5"))
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/v1/chat/completions")


class LLMNotConfigured(RuntimeError):
    """Raised when the active LLM profile has no API credentials configured."""


def missing() -> list[str]:
    profile = os.environ.get("STUDIO_LLM", PROFILE)
    if profile == "ollama":
        return []
    if profile == "anthropic":
        return [] if os.environ.get("ANTHROPIC_API_KEY") else ["ANTHROPIC_API_KEY"]
    # preview profile relies on an Anthropic-compatible proxy or key
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_BASE_URL"):
        return []
    return ["ANTHROPIC_API_KEY (with STUDIO_LLM=anthropic) or local Ollama (STUDIO_LLM=ollama)"]


_client = None
def _anthropic():
    global _client
    if _client is None:
        from anthropic import AsyncAnthropic
        _client = AsyncAnthropic(default_headers={"anthropic-version": os.environ.get("ANTHROPIC_VERSION_HEADER", "2023-06-01")})
    return _client


def _extract_json(text: str):
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0] or [0])
    text = text[start:]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # trim trailing junk after the last closing brace
        end = max(text.rfind("}"), text.rfind("]"))
        return json.loads(text[: end + 1])


async def ask_json(system: str, user: str, images: list[bytes] | None = None, max_tokens: int = 4000):
    """Send one agent turn and parse JSON. Returns (parsed, raw_text)."""
    system = system + "\n\nRespond with ONE valid JSON object only. No prose, no markdown fences."
    profile = os.environ.get("STUDIO_LLM", PROFILE)
    if profile == "ollama":
        payload = {"model": MODEL, "messages": [{"role": "system", "content": system},
                                                  {"role": "user", "content": user}],
                   "temperature": 0.7, "response_format": {"type": "json_object"}}
        import httpx
        async with httpx.AsyncClient(timeout=600) as c:
            r = await c.post(OLLAMA_URL, json=payload)
            r.raise_for_status()
            raw = r.json()["choices"][0]["message"]["content"]
        return _extract_json(raw), raw

    miss = missing()
    if miss:
        raise LLMNotConfigured(
            "AI writing agents are not connected on this server yet. "
            "Add ANTHROPIC_API_KEY and set STUDIO_LLM=anthropic (or run locally with STUDIO_LLM=ollama)."
        )

    content = []
    for img in images or []:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                      "data": base64.b64encode(img).decode()}})
    content.append({"type": "text", "text": user})
    last_err = None
    for _ in range(2):
        msg = await _anthropic().messages.create(model=MODEL, max_tokens=max_tokens, system=system,
                                                 messages=[{"role": "user", "content": content}])
        raw = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        try:
            return _extract_json(raw), raw
        except Exception as e:  # one retry on malformed JSON
            last_err = e
    raise RuntimeError(f"Agent returned invalid JSON: {last_err}")
