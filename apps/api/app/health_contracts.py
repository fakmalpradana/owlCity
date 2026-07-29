import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

HealthStatus = Literal["ok", "degraded", "unavailable"]


class HealthComponent(BaseModel):
    service: Literal["database", "redis", "worker", "llm"]
    status: HealthStatus
    detail: str
    checked_at: datetime
    metadata: dict[str, object] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    services: list[HealthComponent]


LlmProbe = Callable[[], Awaitable[HealthComponent]]


async def default_llm_probe() -> HealthComponent:
    return HealthComponent(
        service="llm",
        status="degraded",
        detail="Model qwen2.5:3b belum tersedia; jalankan: ollama pull qwen2.5:3b",
        checked_at=datetime.now(UTC),
    )


class HealthProbeRegistry:
    def __init__(self, llm_probe: LlmProbe, *, timeout_s: float = 1.0) -> None:
        self._llm_probe = llm_probe
        self._timeout_s = timeout_s

    def register_llm_probe(self, probe: LlmProbe) -> None:
        self._llm_probe = probe

    async def llm(self) -> HealthComponent:
        probe = asyncio.create_task(self._llm_probe())
        try:
            done, _ = await asyncio.wait(
                {probe},
                timeout=self._timeout_s,
            )
        except BaseException:
            probe.cancel()
            raise
        if not done:
            probe.cancel()
            probe.add_done_callback(_discard_probe_result)
            return HealthComponent(
                service="llm",
                status="degraded",
                detail="Probe LLM tidak tersedia",
                checked_at=datetime.now(UTC),
            )
        try:
            component = probe.result()
        except Exception:
            return HealthComponent(
                service="llm",
                status="degraded",
                detail="Probe LLM tidak tersedia",
                checked_at=datetime.now(UTC),
            )
        if component.service == "llm":
            return component
        return HealthComponent(
            service="llm",
            status="degraded",
            detail="Probe LLM tidak valid",
            checked_at=datetime.now(UTC),
        )


def _discard_probe_result(probe: asyncio.Task[HealthComponent]) -> None:
    with suppress(BaseException):
        probe.result()


default_health_probes = HealthProbeRegistry(default_llm_probe)


def register_llm_probe(probe: LlmProbe) -> None:
    default_health_probes.register_llm_probe(probe)
