"""Load the model and pre-build the KV cache for the prompt every turn shares.

Measured on qwen2.5:7b, an Apple Silicon laptop, with the six tool schemas:

    first request after a load   prefill 11.0 s  (2203 tokens)
    same prefix again            prefill  0.2 s

The system prompt plus the tool schemas are ~2200 tokens and identical on every
turn, so that 11 s is paid once per model load and never again — unless Ollama
unloads the model, which it does after 5 minutes idle by default. The API now
sends keep_alive to stop that; this script pays the first prefill up front so
the very first question of a session is fast too, instead of the demo opening
with an 11 second pause.

Sends one throwaway question with the real system prompt and the real tools,
because a cache built from a different prefix is not a cache for this one.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from app import llm, tools  # noqa: E402


def main() -> int:
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    model = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
    keep_alive = os.environ.get("OLLAMA_KEEP_ALIVE", llm.DEFAULT_KEEP_ALIVE)

    payload = {
        "model": model,
        "stream": False,
        "keep_alive": keep_alive,
        "messages": [
            {"role": "system", "content": llm.SYSTEM_PROMPT},
            {"role": "user", "content": "siap"},
        ],
        "tools": [{"type": "function", "function": spec}
                  for spec in tools.specifications()],
        # Must match the API exactly: a different num_ctx is a different runner
        # with its own cache, so warming one does nothing for the other.
        "options": {"temperature": 0, "num_ctx": llm.OLLAMA_CONTEXT_TOKENS,
                    "num_predict": 1},
    }
    request = urllib.request.Request(
        f"{base_url}/api/chat", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    started = time.time()
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            body = json.load(response)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        # A cold demo is slow, not broken. Never fail the startup script.
        print(f"warm-up skipped: {error}", file=sys.stderr)
        return 0

    print(json.dumps({
        "model": model,
        "keepAlive": keep_alive,
        "wallSeconds": round(time.time() - started, 1),
        "prefillSeconds": round(body.get("prompt_eval_duration", 0) / 1e9, 1),
        "promptTokens": body.get("prompt_eval_count", 0),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
