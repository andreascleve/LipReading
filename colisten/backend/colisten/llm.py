"""Thin Claude wrapper.

Two entry points the rest of the app uses:

  * ``stream_text``  - the fast lane. Streams tokens so TTS can start speaking
    before the model has finished thinking.
  * ``json_call``    - structured extraction, used by the research and memory
    agents. Uses ``output_config.format`` so the response is guaranteed-valid
    JSON rather than something we have to regex out of prose.

If no credentials are configured, ``available()`` is False and callers fall
back to their own extractive implementations. Those fallbacks are real (they
work off the actual transcript) but they are not a substitute for the model -
they exist so the pipeline runs end to end in tests and offline demos.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Iterator

log = logging.getLogger(__name__)

_client = None
_checked = False

# The dynamic-filtering web search tool. Requires Opus 4.6+ / Sonnet 4.6+.
WEB_SEARCH_TOOL = {"type": "web_search_20260209", "name": "web_search", "max_uses": 8}


def _get_client():
    """Resolve credentials the way the SDK does: env key, auth token, or an
    `ant auth login` profile. Absence of ANTHROPIC_API_KEY alone is not proof
    that there are no credentials, so we construct and let the SDK decide."""
    global _client, _checked
    if _checked:
        return _client
    _checked = True
    try:
        import anthropic
    except ImportError:
        log.info("anthropic SDK not installed; running in offline mode")
        return None
    try:
        _client = anthropic.Anthropic()
        # Constructing does not validate; a missing key raises here.
        if not (_client.api_key or _client.auth_token or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
            log.info("no Claude credentials resolved; running in offline mode")
            _client = None
    except Exception as exc:  # noqa: BLE001 - any resolution failure means offline
        log.info("Claude client unavailable (%s); running in offline mode", exc)
        _client = None
    return _client


def available() -> bool:
    return _get_client() is not None


def reset() -> None:
    """Test hook: forget the cached client so credentials are re-resolved."""
    global _client, _checked
    _client, _checked = None, False


def stream_text(
    *,
    system: str | list[dict],
    messages: list[dict],
    model: str,
    effort: str = "low",
    max_tokens: int = 2048,
) -> Iterator[str]:
    """Yield response text incrementally. Raises if no client is configured."""
    client = _get_client()
    if client is None:
        raise RuntimeError("Claude client not configured")

    with client.messages.stream(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=messages,
        # Adaptive thinking is the default on Opus 5; low effort keeps the
        # conversational turn inside the latency budget.
        thinking={"type": "adaptive"},
        output_config={"effort": effort},
    ) as stream:
        for text in stream.text_stream:
            yield text


def json_call(
    *,
    system: str,
    prompt: str,
    schema: dict[str, Any],
    model: str,
    effort: str = "medium",
    max_tokens: int = 16000,
) -> dict:
    """One structured-output call. Returns the parsed object."""
    client = _get_client()
    if client is None:
        raise RuntimeError("Claude client not configured")

    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        thinking={"type": "adaptive"},
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)


def research_call(
    *,
    system: str,
    prompt: str,
    model: str,
    effort: str = "high",
    max_tokens: int = 32000,
) -> tuple[str, list[dict[str, str]]]:
    """A web-grounded research turn. Returns (prose, citations).

    Structured output is applied in a *separate* follow-up call rather than
    here: server tools and a forced response format do not mix well, and
    splitting them keeps each call doing one thing.
    """
    client = _get_client()
    if client is None:
        raise RuntimeError("Claude client not configured")

    with client.messages.stream(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        thinking={"type": "adaptive"},
        output_config={"effort": effort},
        tools=[WEB_SEARCH_TOOL],
    ) as stream:
        response = stream.get_final_message()

    prose: list[str] = []
    citations: list[dict[str, str]] = []
    for block in response.content:
        if block.type == "text":
            prose.append(block.text)
        elif block.type == "web_search_tool_result":
            # On success .content is a list of results; on error it is a single
            # error object. Branch before indexing.
            content = getattr(block, "content", None)
            if isinstance(content, list):
                for result in content:
                    citations.append({
                        "title": getattr(result, "title", "") or "",
                        "url": getattr(result, "url", "") or "",
                    })
            else:
                log.warning("web_search error: %s", getattr(content, "error_code", content))

    # De-duplicate by URL, preserving order.
    seen: set[str] = set()
    unique = [c for c in citations if c["url"] and not (c["url"] in seen or seen.add(c["url"]))]
    return "\n".join(prose), unique
