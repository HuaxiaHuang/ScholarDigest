"""
Qdrant 工具 — 深度研究标记与查询
用于在 Sci_RAG 的 Qdrant 数据库中标记已处理的论文
"""
import json
from pathlib import Path
from datetime import datetime, timezone

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    FieldCondition,
    Filter,
    MatchValue,
)

from config import settings


COLLECTION_PREFIX = "sci_rag_"
DEEP_RESEARCH_KEY = "deep_research"


def _domain_to_collection(domain: str) -> str:
    """领域名 → Qdrant Collection 名"""
    clean = domain.lower().replace(" ", "_").replace("-", "_")
    return f"{COLLECTION_PREFIX}{clean}"


async def _get_qdrant_client() -> AsyncQdrantClient:
    return AsyncQdrantClient(
        host=settings.QDRANT_HOST,
        port=settings.QDRANT_PORT,
        timeout=30,
    )


async def mark_deep_research(domain: str, paper_id: str) -> bool:
    """
    在 Qdrant 中标记某篇论文的所有向量块为"已深度研究"。
    通过 paper_id payload 过滤，批量设置 deep_research=True。
    """
    try:
        client = await _get_qdrant_client()
        collection_name = _domain_to_collection(domain)

        exists = await client.collection_exists(collection_name)
        if not exists:
            await client.close()
            return False

        await client.set_payload(
            collection_name=collection_name,
            payload={DEEP_RESEARCH_KEY: True},
            points=Filter(
                must=[
                    FieldCondition(
                        key="paper_id",
                        match=MatchValue(value=paper_id),
                    )
                ]
            ),
        )
        await client.close()
        return True
    except Exception as e:
        print(f"  [Qdrant] 标记 deep_research 失败: {e}")
        return False


async def check_deep_research(domain: str, paper_id: str) -> bool:
    """检查某篇论文是否已有 deep_research 标记"""
    try:
        client = await _get_qdrant_client()
        collection_name = _domain_to_collection(domain)

        exists = await client.collection_exists(collection_name)
        if not exists:
            await client.close()
            return False

        # 检索该论文任意一个点，检查 payload
        results = await client.scroll(
            collection_name=collection_name,
            scroll_filter=Filter(
                must=[
                    FieldCondition(
                        key="paper_id",
                        match=MatchValue(value=paper_id),
                    )
                ]
            ),
            limit=1,
            with_payload=[DEEP_RESEARCH_KEY],
        )
        await client.close()

        if results and results[0]:
            payload = results[0][0].payload or {}
            return payload.get(DEEP_RESEARCH_KEY, False)
        return False
    except Exception as e:
        print(f"  [Qdrant] 检查 deep_research 失败: {e}")
        return False


def load_processed_papers() -> dict:
    """加载已处理论文列表"""
    path = Path(settings.PROCESSED_PAPERS_PATH)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"processed_dois": [], "processed_paper_ids": [], "last_scan_time": None}


def save_processed_papers(data: dict) -> None:
    """保存已处理论文列表"""
    path = Path(settings.PROCESSED_PAPERS_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def record_paper_processed(paper_id: str = "", doi: str = "") -> None:
    """记录一篇论文已被处理"""
    data = load_processed_papers()
    if paper_id and paper_id not in data.get("processed_paper_ids", []):
        data.setdefault("processed_paper_ids", []).append(paper_id)
    if doi and doi not in data.get("processed_dois", []):
        data.setdefault("processed_dois", []).append(doi)
    data["last_scan_time"] = datetime.now(timezone.utc).isoformat()
    save_processed_papers(data)


def is_paper_processed(paper_id: str = "", doi: str = "") -> bool:
    """检查论文是否已处理过"""
    data = load_processed_papers()
    if paper_id and paper_id in data.get("processed_paper_ids", []):
        return True
    if doi and doi in data.get("processed_dois", []):
        return True
    return False
