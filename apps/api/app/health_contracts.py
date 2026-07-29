from collections.abc import Awaitable, Callable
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
    def __init__(self, llm_probe: LlmProbe) -> None:
        self._llm_probe = llm_probe

    def register_llm_probe(self, probe: LlmProbe) -> None:
        self._llm_probe = probe

    async def llm(self) -> HealthComponent:
        component = await self._llm_probe()
        if component.service == "llm":
            return component
        return HealthComponent(
            service="llm",
            status="degraded",
            detail="Probe LLM tidak valid",
            checked_at=datetime.now(UTC),
        )


default_health_probes = HealthProbeRegistry(default_llm_probe)


def register_llm_probe(probe: LlmProbe) -> None:
    default_health_probes.register_llm_probe(probe)
