"""Provider adapters for the OwlCity Copilot.

Both providers are driven through one canonical message history so the
orchestrator in `app.copilot` stays provider-agnostic:

    {"role": "user"|"assistant"|"tool", "content": str,
     "toolCalls": [{"name": str, "arguments": dict}] | None, "name": str | None}

A provider yields frames of `{"type": "delta", "text": ...}` and
`{"type": "toolCalls", "toolCalls": [...]}`. Nothing is auto-selected: the
caller names the provider, so nothing reaches Gemini unless it was asked for.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

# Enough for the system prompt, one tool result, and a reasoning model's thinking.
OLLAMA_CONTEXT_TOKENS = 16384
# Long enough that a demo survives coffee. "-1" would pin the model forever.
DEFAULT_KEEP_ALIVE = "30m"
SYSTEM_PROMPT = (
    "Anda adalah OwlCity Copilot, asisten untuk platform digital twin 3D berbasis "
    "standar CityGML/3DCityDB.\n"
    "Aturan yang wajib Anda patuhi:\n"
    "1. Jawab selalu dalam Bahasa Indonesia yang jelas dan teknis.\n"
    "2. Angka, jumlah objek, nama objek, CRS, dan atribut HANYA boleh berasal dari hasil "
    "tool. Jangan pernah mengarang atau memperkirakan nilai.\n"
    "3. Bila pertanyaan membutuhkan data, panggil tool yang sesuai lebih dulu. "
    "Bila datanya tidak ada di hasil tool, katakan terus terang bahwa data itu belum tersedia.\n"
    "4. Sebutkan sumber angka Anda (nama tool dan dataset) ketika melaporkan hasil.\n"
    "5. Anda tidak punya akses ke SQL, kredensial, atau file CityGML mentah. Jangan "
    "berpura-pura punya.\n"
)


def system_prompt(dataset_id: str | None) -> str:
    """The system prompt, optionally naming the active dataset.

    The active dataset goes here rather than into an extra user message: two
    consecutive user turns make some chat templates drop the turn entirely, and
    the model then answers nothing.
    """
    if not dataset_id:
        return SYSTEM_PROMPT
    return f"{SYSTEM_PROMPT}\nDataset aktif yang harus dipakai: datasetId={dataset_id}\n"


REPAIR_PROMPT = (
    "Anda baru saja menjelaskan tool alih-alih memanggilnya. Jangan menjelaskan "
    "langkah. Panggil tool yang tepat sekarang dengan argumen JSON, lalu jawab "
    "hanya dari hasil tool itu."
)


class ProviderUnavailable(Exception):
    """The requested provider cannot serve the request; never fall back silently."""


@dataclass(frozen=True)
class CopilotConfig:
    """The only settings the Copilot needs; database URLs stay out of app state."""

    llm_default_provider: str
    ollama_base_url: str
    ollama_model: str
    gemini_enabled: bool
    gemini_model: str
    ollama_keep_alive: str = DEFAULT_KEEP_ALIVE
    gemini_api_key: str = field(default="", repr=False)

    @classmethod
    def from_settings(cls, settings: Any) -> CopilotConfig:
        return cls(
            llm_default_provider=settings.llm_default_provider,
            ollama_base_url=settings.ollama_base_url,
            ollama_model=settings.ollama_model,
            ollama_keep_alive=getattr(settings, "ollama_keep_alive", DEFAULT_KEEP_ALIVE),
            gemini_enabled=settings.gemini_enabled,
            gemini_model=settings.gemini_model,
            gemini_api_key=settings.gemini_api_key,
        )


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    available: bool
    model: str
    detail: str


# --- Ollama -----------------------------------------------------------------


def ollama_tools(specifications: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"type": "function", "function": {
            "name": spec["name"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        }}
        for spec in specifications
    ]


def ollama_messages(history: Sequence[Mapping[str, Any]],
                    dataset_id: str | None = None) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt(dataset_id)},
    ]
    for entry in history:
        if entry["role"] == "tool":
            messages.append({"role": "tool", "content": entry["content"],
                             "name": entry.get("name") or ""})
            continue
        message: dict[str, Any] = {"role": entry["role"], "content": entry.get("content") or ""}
        calls = entry.get("toolCalls")
        if calls:
            message["tool_calls"] = [
                {"function": {"name": call["name"], "arguments": call["arguments"]}}
                for call in calls
            ]
        messages.append(message)
    return messages


async def ollama_status(base_url: str, model: str, client: httpx.AsyncClient) -> ProviderStatus:
    try:
        response = await client.get(f"{base_url}/api/tags", timeout=2.0)
        response.raise_for_status()
        installed = [item["name"] for item in response.json().get("models", [])]
    except (httpx.HTTPError, ValueError, KeyError):
        return ProviderStatus("ollama", False, model,
                              f"Ollama tidak dapat dihubungi di {base_url}")
    if model not in installed:
        return ProviderStatus("ollama", False, model,
                              f"Model {model} belum tersedia; jalankan: ollama pull {model}")
    return ProviderStatus("ollama", True, model, f"Ollama siap dengan model {model}")


async def ollama_chat(
    base_url: str,
    model: str,
    history: Sequence[Mapping[str, Any]],
    specifications: Sequence[Mapping[str, Any]],
    client: httpx.AsyncClient,
    dataset_id: str | None = None,
    keep_alive: str = DEFAULT_KEEP_ALIVE,
) -> AsyncIterator[dict[str, Any]]:
    payload = {
        "model": model,
        "messages": ollama_messages(history, dataset_id),
        "tools": ollama_tools(specifications),
        "stream": True,
        # How long Ollama keeps the model — and the KV cache of this prefix —
        # resident after the answer. This is the single biggest lever on
        # perceived speed. The system prompt plus six tool schemas is ~2200
        # tokens, which costs about 11 s to prefill on a cold runner and about
        # 0.2 s once it is cached. Ollama's own default unloads after 5 minutes,
        # so on a demo every question asked after a pause paid that 11 s again.
        "keep_alive": keep_alive,
        # Ollama defaults to a 4096 token context. One tool result plus a
        # reasoning model's thinking exhausts that before the answer is written,
        # and the turn ends with no text at all. Ask for room explicitly.
        # Changing this value evicts the cache: each distinct num_ctx is a
        # separate runner, so a "tuning" edit costs a full reload.
        "options": {"temperature": 0, "num_ctx": OLLAMA_CONTEXT_TOKENS},
    }
    calls: list[dict[str, Any]] = []
    try:
        async with client.stream("POST", f"{base_url}/api/chat", json=payload,
                                 timeout=httpx.Timeout(180.0, connect=3.0)) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                frame = json.loads(line)
                message = frame.get("message") or {}
                for call in message.get("tool_calls") or []:
                    function = call.get("function") or {}
                    arguments = function.get("arguments")
                    if isinstance(arguments, str):
                        arguments = json.loads(arguments or "{}")
                    calls.append({"name": function.get("name", ""),
                                  "arguments": arguments or {}})
                if message.get("content"):
                    yield {"type": "delta", "text": message["content"]}
    except httpx.HTTPError as error:
        raise ProviderUnavailable(f"Ollama gagal merespons: {error}") from error
    if calls:
        yield {"type": "toolCalls", "toolCalls": calls}


# --- Gemini -----------------------------------------------------------------


def gemini_contents(history: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    contents: list[dict[str, Any]] = []
    for entry in history:
        if entry["role"] == "tool":
            contents.append({"role": "user", "parts": [{"function_response": {
                "name": entry.get("name") or "tool",
                "response": json.loads(entry["content"]),
            }}]})
            continue
        parts: list[dict[str, Any]] = []
        if entry.get("content"):
            parts.append({"text": entry["content"]})
        for call in entry.get("toolCalls") or []:
            part: dict[str, Any] = {
                "function_call": {"name": call["name"], "args": call["arguments"]},
            }
            # Gemini rejects a replayed function call whose thought signature is
            # missing, so echo back exactly what it gave us.
            if call.get("thoughtSignature") is not None:
                part["thought_signature"] = call["thoughtSignature"]
            parts.append(part)
        if parts:
            contents.append({"role": "user" if entry["role"] == "user" else "model",
                             "parts": parts})
    return contents


async def gemini_chat(
    api_key: str,
    model: str,
    history: Sequence[Mapping[str, Any]],
    specifications: Sequence[Mapping[str, Any]],
    dataset_id: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        system_instruction=system_prompt(dataset_id),
        temperature=0,
        tools=[types.Tool(function_declarations=[
            types.FunctionDeclaration(
                name=spec["name"],
                description=spec["description"],
                parameters_json_schema=spec["parameters"],
            )
            for spec in specifications
        ])],
    )
    calls: list[dict[str, Any]] = []
    try:
        stream = await client.aio.models.generate_content_stream(
            model=model, contents=gemini_contents(history), config=config
        )
        async for chunk in stream:
            for candidate in chunk.candidates or []:
                for part in (candidate.content.parts if candidate.content else []) or []:
                    if part.function_call is not None:
                        calls.append({"name": part.function_call.name or "",
                                      "arguments": dict(part.function_call.args or {}),
                                      "thoughtSignature": part.thought_signature})
                    elif part.text:
                        yield {"type": "delta", "text": part.text}
    except Exception as error:  # google-genai raises provider-specific errors
        raise ProviderUnavailable(f"Gemini gagal merespons: {error}") from error
    if calls:
        yield {"type": "toolCalls", "toolCalls": calls}
