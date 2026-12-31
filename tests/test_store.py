"""The in-memory reference store and Qdrant must behave the same."""
import os
import uuid

import httpx
import pytest

from enterprise_search.common.ports.types import ChunkRecord
from enterprise_search.vectorstore.memory import MemoryVectorStore
from enterprise_search.vectorstore.qdrant import QdrantVectorStore
from enterprise_search.vectorstore.sparse import text_to_sparse


@pytest.fixture(params=["memory", "qdrant"])
async def store(request):
    if request.param == "memory":
        yield MemoryVectorStore()
        return
    url, key = os.environ.get("ES_TEST_QDRANT_URL", "http://127.0.0.1:56333"), os.environ.get("ES_TEST_QDRANT_KEY", "testkey")
    try:
        httpx.get(url + "/readyz")
    except httpx.HTTPError:
        pytest.skip("Qdrant is not running")
    yield QdrantVectorStore(url, key)


def rec(i, text, **p):
    base = {"document_id": f"d{i}", "document_version": 1, "acl_groups": ["g1"], "visible": True, "tags": [], "file_type": "md",
            "modified_at": "2026-01-10T00:00:00+00:00", "restricted": False}
    vec = [0.1, 0.1, 0.1]
    vec[i % 3] = 1.0
    return ChunkRecord(str(uuid.uuid5(uuid.NAMESPACE_OID, str(i))), f"d{i}", 1, vec, text_to_sparse(text), text, {**base, **p})


async def test_same_behaviour(store):
    name = f"t_{uuid.uuid4().hex[:8]}"
    await store.create_collection(name, 3)
    try:
        await store.upsert(name, [rec(0, "Annual leave policy for staff"), rec(1, "Travel policy", acl_groups=["g2"], tags=["a", "b"]),
                                  rec(2, "Policy about annual travel leave", visible=False), rec(3, "leave annual notes", file_type="pdf",
                                                                                               modified_at="2026-03-01T00:00:00+00:00")])

        async def ids(**f):
            return sorted(r.document_id for r in await store.query_by_filter(name, f, 100))

        assert await ids(visible=True, acl_groups_any=["g1"]) == ["d0", "d3"]
        assert await ids(phrases=["annual leave"]) == ["d0"]
        assert await ids(tags_all=["a", "b"]) == ["d1"] and await ids(tags_any=["b", "z"]) == ["d1"]
        assert await ids(modified_from="2026-02-01T00:00:00+00:00") == ["d3"]
        assert await ids(modified_to="2026-02-01T00:00:00+00:00", file_type="md", visible=True) == ["d0", "d1"]
        assert await ids(document_version_not=1) == [] and await ids(acl_groups_any=[]) == []
        assert (await store.query_by_vector(name, [1.0, 0, 0], 1, {"visible": True}))[0].payload["document_id"] in ("d0", "d3")
        hits = await store.query_sparse(name, text_to_sparse("travel"), 10, {"visible": True})
        assert [h.payload["document_id"] for h in hits] == ["d1"] and hits[0].payload["text"] == "Travel policy"
        assert await store.query_sparse(name, {}, 10, {}) == []
        assert await store.set_payload(name, {"document_id": "d2"}, {"visible": True}) == 1
        assert await ids(visible=True, acl_groups_any=["g1"]) == ["d0", "d2", "d3"]
        assert await store.delete(name, {"document_id": "d0"}) == 1 and (await store.stats(name)).chunk_count == 3
        with pytest.raises(ValueError):
            await ids(typo=1)
    finally:
        await store.delete_collection(name)
