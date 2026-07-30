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
ProbeFactory = Callable[[], Awaitable[HealthComponent]]


async def default_llm_probe() -> HealthComponent:
    return HealthComponent(
        service="llm",
        status="degraded",
        detail="Model qwen2.5:3b belum tersedia; jalankan: ollama pull qwen2.5:3b",
        checked_at=datetime.now(UTC),
    )


class HealthProbeCoordinator:
    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task[HealthComponent]] = {}

    @property
    def has_in_flight(self) -> bool:
        return bool(self._tasks)

    async def run(
        self,
        service: str,
        probe: ProbeFactory,
        *,
        timeout_s: float,
        fallback: Callable[[], HealthComponent],
    ) -> HealthComponent:
        task = self._tasks.get(service)
        if task is None or task.done():
            task = asyncio.create_task(probe())
            self._tasks[service] = task
            task.add_done_callback(
                lambda completed, name=service: self._clear(name, completed)
            )
        done, _ = await asyncio.wait({task}, timeout=timeout_s)
        if not done:
            return fallback()
        try:
            return task.result()
        except BaseException:
            return fallback()

    def _clear(
        self,
        service: str,
        task: asyncio.Task[HealthComponent],
    ) -> None:
        if self._tasks.get(service) is task:
            self._tasks.pop(service, None)
        _discard_probe_result(task)

    async def close(self, *, timeout_s: float = 0.1) -> None:
        tasks = tuple(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=timeout_s)


class HealthProbeRegistry:
    def __init__(self, llm_probe: LlmProbe, *, timeout_s: float = 1.0) -> None:
        self._llm_probe = llm_probe
        self._timeout_s = timeout_s

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    def register_llm_probe(self, probe: LlmProbe) -> None:
        self._llm_probe = probe

    async def probe(self) -> HealthComponent:
        return self._normalize(await self._llm_probe())

    async def llm(self) -> HealthComponent:
        probe = asyncio.create_task(self.probe())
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
        return component

    @staticmethod
    def _normalize(component: HealthComponent) -> HealthComponent:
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
