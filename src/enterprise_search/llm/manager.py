"""One entry point to every model: choice and fallback, queueing, streaming, health (R3, R23)."""
import asyncio
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import aclosing
from typing import Any

import httpx

from enterprise_search.common.errors import DependencyUnavailable, NoModelAvailable, Timeout, ValidationFailed
from enterprise_search.common.metrics import MODEL_HEALTHY, MODEL_LATENCY, MODEL_REQUESTS, MODEL_TTFT
from enterprise_search.common.ports.types import (
    EmbedRequest,
    GenerateRequest,
    GenerateResponse,
    HealthResult,
    RerankRequest,
    TokenEvent,
)
from enterprise_search.llm.adapters import OpenAIChat, Tei
from enterprise_search.llm.admission import AdmissionController
from enterprise_search.llm.registry import ModelRecord, ModelRegistry


class LlmManager:
    registry: ModelRegistry  # set right after construction, because the registry probes through this manager

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client
        self._clients: dict[int, httpx.AsyncClient] = {}
        self._gates: dict[tuple[str, int], AdmissionController] = {}

    def http(self) -> httpx.AsyncClient:
        """One client per event loop. Redirects are never followed and proxy variables are ignored."""
        if self._client is not None:
            return self._client
        key = id(asyncio.get_running_loop())
        if key not in self._clients:
            self._clients[key] = httpx.AsyncClient(follow_redirects=False, trust_env=False)
        return self._clients[key]

    async def probe(self, provider: str, endpoint: str, identifier: str) -> HealthResult:
        cls = Tei if provider == "tei" else OpenAIChat
        return await cls(endpoint, self.http()).health(identifier)

    def _gate(self, rec: ModelRecord) -> AdmissionController:
        key = (rec.id, rec.config_version)
        if key not in self._gates:
            for k in [k for k in self._gates if k[0] == rec.id]:
                del self._gates[k]
            self._gates[key] = AdmissionController(rec.concurrency_limit, rec.queue_max, rec.queue_timeout_s)
        return self._gates[key]

    def choose(self, selected: str | None, default: str | None) -> tuple[ModelRecord, str | None]:
        """The model for one answer, plus a notice when a fallback had to be used."""
        models = {m.id: m for m in self.registry.repo.all("generation") if m.enabled}
        if not models:
            raise NoModelAvailable("No answer model is set up yet. An administrator can add one on the Models page")
        rec = models.get(selected or "") or models.get(default or "") or next(
            (m for m in models.values() if m.health_state != "unhealthy"), next(iter(models.values())))
        if rec.health_state != "unhealthy":
            return rec, None
        fb = models.get(rec.fallback_model_id or "")
        if fb is None or fb.health_state == "unhealthy":
            raise NoModelAvailable(f"{rec.label} is not available right now")
        return fb, f"{rec.label} is not available, so {fb.label} is answering."

    async def stream(self, rec: ModelRecord, messages: Sequence[Mapping[str, str]], *, timeout_s: float) -> AsyncIterator[TokenEvent]:
        cfg = rec.snapshot().config
        outcome, t0, first = "error", time.perf_counter(), True
        try:
            async with self._gate(rec).slot(), asyncio.timeout(timeout_s):
                req = GenerateRequest(rec.identifier, messages, cfg.max_output_tokens, cfg.temperature)
                async with aclosing(OpenAIChat(rec.endpoint, self.http()).stream(req, timeout_s=timeout_s)) as events:  # type: ignore[type-var]
                    async for ev in events:
                        if first and ev.text:
                            MODEL_TTFT.labels(rec.identifier).set((time.perf_counter() - t0) * 1000)
                            first = False
                        yield ev
            outcome = "success"
        except TimeoutError:
            outcome = "timeout"
            raise Timeout("The model took too long to answer") from None
        finally:
            MODEL_REQUESTS.labels(rec.identifier, outcome).inc()
            MODEL_LATENCY.labels(rec.identifier).observe(time.perf_counter() - t0)

    async def generate(self, rec: ModelRecord, messages: Sequence[Mapping[str, str]], *, max_tokens: int = 200,
                       timeout_s: float = 15) -> GenerateResponse:
        try:
            async with self._gate(rec).slot(), asyncio.timeout(timeout_s):
                return await OpenAIChat(rec.endpoint, self.http()).generate(
                    GenerateRequest(rec.identifier, messages, max_tokens, 0.0), timeout_s=timeout_s)
        except TimeoutError:
            raise Timeout("The model took too long to answer") from None

    async def embed(self, model_id: str, texts: Sequence[str]) -> list[Sequence[float]]:
        rec = self.registry.repo.get(model_id)
        if rec.type != "embedding":
            raise ValidationFailed("Not an embedding model")
        vectors = list((await Tei(rec.endpoint, self.http()).embed(EmbedRequest(rec.identifier, texts))).vectors)
        if len(vectors) != len(texts):
            raise DependencyUnavailable("The embedding server sent an incomplete answer")
        return vectors

    async def rerank(self, query: str, documents: Sequence[str], timeout_s: float) -> list[float] | None:
        """None when there is no working reranker; the fused order is used instead."""
        rec = next((m for m in self.registry.repo.all("rerank") if m.enabled and m.health_state == "healthy"), None)
        if rec is None or not documents:
            return None
        try:
            r = await Tei(rec.endpoint, self.http()).rerank(RerankRequest(rec.identifier, query, documents), timeout_s=timeout_s)
        except (DependencyUnavailable, Timeout):
            return None
        return list(r.scores)

    async def check_all(self) -> dict[str, bool]:
        out: dict[str, Any] = {}
        for rec in self.registry.repo.all():
            h = await self.probe(rec.provider, rec.endpoint, rec.identifier)
            self.registry.repo.set_health(rec.id, h)
            MODEL_HEALTHY.labels(rec.identifier).set(int(h.healthy))
            out[rec.identifier] = h.healthy
        return out
