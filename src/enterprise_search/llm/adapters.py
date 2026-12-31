"""HTTP clients for model servers: OpenAI-style chat (Ollama, vLLM) and Text Embeddings Inference."""
import json
import time
from collections.abc import AsyncIterator, Sequence

import httpx

from enterprise_search.common.errors import DependencyUnavailable, Timeout, ValidationFailed
from enterprise_search.common.ports.types import (
    EmbedRequest,
    EmbedResponse,
    GenerateRequest,
    GenerateResponse,
    HealthResult,
    RerankRequest,
    RerankResponse,
    TokenEvent,
)

EMBED_BATCH = 32


def _http_error(e: httpx.HTTPError) -> Exception:
    if isinstance(e, httpx.TimeoutException):
        return Timeout("The model server took too long to answer")
    return DependencyUnavailable("The model server is not available")


class _Base:
    def __init__(self, endpoint: str, client: httpx.AsyncClient) -> None:
        self.url, self.http = endpoint.rstrip("/"), client

    async def _health(self, path: str, model: str | None) -> HealthResult:
        t0 = time.perf_counter()
        try:
            r = await self.http.get(self.url + path, timeout=5)
            r.raise_for_status()
            if model is not None:
                ids = {str(m.get("id")) for m in r.json().get("data") or []}
                if model not in ids and f"{model}:latest" not in ids:
                    return HealthResult(False, None, "the server does not have this model")
        except (httpx.HTTPError, ValueError) as e:
            return HealthResult(False, None, type(e).__name__)
        return HealthResult(True, (time.perf_counter() - t0) * 1000)


class OpenAIChat(_Base):
    async def stream(self, req: GenerateRequest, *, timeout_s: float = 300) -> AsyncIterator[TokenEvent]:
        body = {"model": req.model, "messages": list(req.messages), "stream": True, "stream_options": {"include_usage": True},
                "max_tokens": req.max_tokens, "temperature": req.temperature}
        try:
            async with self.http.stream("POST", f"{self.url}/v1/chat/completions", json=body,
                                        timeout=httpx.Timeout(timeout_s, connect=5)) as r:
                if r.status_code >= 400:
                    await r.aread()
                    raise DependencyUnavailable(f"The model server refused the request ({r.status_code})")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    d = json.loads(data)
                    if d.get("error"):
                        raise DependencyUnavailable("The model server reported an error")
                    for ch in d.get("choices") or []:
                        if t := (ch.get("delta") or {}).get("content"):
                            yield TokenEvent(t)
                    if u := d.get("usage"):
                        yield TokenEvent("", False, u.get("prompt_tokens"), u.get("completion_tokens"))
        except httpx.HTTPError as e:
            raise _http_error(e) from e
        except json.JSONDecodeError as e:
            raise DependencyUnavailable("The model server sent an invalid answer") from e
        yield TokenEvent("", True)

    async def generate(self, req: GenerateRequest, *, timeout_s: float = 15) -> GenerateResponse:
        out, pt, ct = [], 0, 0
        async for ev in self.stream(req, timeout_s=timeout_s):
            out.append(ev.text)
            pt, ct = ev.prompt_tokens or pt, ev.completion_tokens or ct
        return GenerateResponse("".join(out), pt, ct)

    async def health(self, model: str) -> HealthResult:
        return await self._health("/v1/models", model)


class Tei(_Base):
    async def _post(self, path: str, body: dict[str, object], timeout: float) -> object:
        try:
            r = await self.http.post(self.url + path, json=body, timeout=httpx.Timeout(timeout, connect=5))
            r.raise_for_status()
            return r.json()
        except httpx.HTTPError as e:
            raise _http_error(e) from e

    async def embed(self, req: EmbedRequest) -> EmbedResponse:
        out: list[Sequence[float]] = []
        for i in range(0, len(req.inputs), EMBED_BATCH):
            r = await self._post("/embed", {"inputs": list(req.inputs[i:i + EMBED_BATCH]), "truncate": True}, 120)
            if not isinstance(r, list):
                raise DependencyUnavailable("The embedding server sent an invalid answer")
            out += r
        return EmbedResponse(out)

    async def rerank(self, req: RerankRequest, *, timeout_s: float = 2) -> RerankResponse:
        r = await self._post("/rerank", {"query": req.query, "texts": list(req.documents), "truncate": True}, timeout_s)
        scores = [0.0] * len(req.documents)
        for item in r if isinstance(r, list) else []:
            scores[int(item["index"])] = float(item["score"])
        return RerankResponse(scores)

    async def health(self, model: str) -> HealthResult:
        return await self._health("/health", None)


class OllamaAdmin(_Base):
    """Import and removal of uploaded models."""

    async def push_blob(self, digest: str, chunks: AsyncIterator[bytes], size: int) -> None:
        try:
            r = await self.http.post(f"{self.url}/api/blobs/sha256:{digest}", content=chunks,
                                     headers={"Content-Length": str(size)}, timeout=httpx.Timeout(3600, connect=5))
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise _http_error(e) from e

    async def create(self, name: str, filename: str, digest: str, template: str | None, num_ctx: int, stop: Sequence[str]) -> None:
        body: dict[str, object] = {"model": name, "files": {filename: f"sha256:{digest}"}, "stream": False,
                                   "parameters": {"num_ctx": num_ctx, **({"stop": list(stop)} if stop else {})}}
        if template:
            body["template"] = template
        try:
            r = await self.http.post(f"{self.url}/api/create", json=body, timeout=httpx.Timeout(3600, connect=5))
        except httpx.HTTPError as e:
            raise _http_error(e) from e
        if r.status_code >= 400 or "error" in r.text[-2000:]:
            raise ValidationFailed("The model server could not import this file: " + r.text[-300:])

    async def delete(self, name: str) -> None:
        try:
            await self.http.request("DELETE", f"{self.url}/api/delete", json={"model": name}, timeout=60)
        except httpx.HTTPError as e:
            raise _http_error(e) from e
