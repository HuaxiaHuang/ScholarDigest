"""
扫描节点 — 从 Sci_RAG API/PostgreSQL 获取新论文
支持去重检测，无需 LLM 调用

数据源优先级:
  1. Sci_RAG FastAPI 服务 (GET /papers/?status=completed)
  2. 本地文件系统扫描 (fallback: data/raw/ 目录)
"""
import json
from pathlib import Path
from datetime import datetime

import httpx

from config import settings
from tools.file_utils import scan_md_files
from tools.qdrant_utils import is_paper_processed


async def _fetch_from_scirg_api(domain_filter: str = None) -> list[dict]:
    """
    从 Sci_RAG API 获取已完成的论文列表。
    Sci_RAG 默认运行在 localhost:8000。
    """
    # 尝试从 POSTGRES_URL 推断 API 地址
    # 默认 localhost:8000
    api_base = "http://localhost:8000"
    papers = []
    limit = 200

    params = {"status": "completed", "limit": limit, "offset": 0}
    if domain_filter:
        params["domain"] = domain_filter

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(f"{api_base}/papers/", params=params)
            if response.status_code == 200:
                data = response.json()
                paper_list = data if isinstance(data, list) else data.get("papers", data.get("items", []))
                for p in paper_list:
                    md_path = p.get("extracted_text_path", "")
                    if md_path and Path(md_path).exists():
                        papers.append({
                            "md_path": md_path,
                            "pdf_path": p.get("pdf_path", ""),
                            "domain": p.get("domain", "unknown"),
                            "filename": Path(md_path).name,
                            "stem": Path(md_path).stem,
                            "paper_id": str(p.get("id", "")),
                            "doi": p.get("doi", ""),
                            "title": p.get("title", ""),
                            "journal": p.get("journal_or_venue", ""),
                            "year": p.get("year"),
                        })
            else:
                print(f"  [WARN] Sci_RAG API 返回 {response.status_code}")
    except httpx.ConnectError:
        print("  [WARN] Sci_RAG API 不可达 (localhost:8000)，回退到本地文件扫描")
    except Exception as e:
        print(f"  [WARN] Sci_RAG API 查询异常: {e}")

    return papers


async def scan_domain_dirs(state: dict) -> dict:
    """
    扫描数据源，构建待处理论文队列。

    数据源: Sci_RAG API > 本地文件扫描 (fallback)
    支持按领域过滤（domain_filter="" 或 None = 全部领域）。
    自动排除已在 processed_papers.json 中记录的论文。
    """
    domain_filter = state.get("domain_filter")
    if domain_filter == "":
        domain_filter = None

    # 优先从 Sci_RAG API 获取
    papers = await _fetch_from_scirg_api(domain_filter)

    # Fallback: 本地文件系统扫描
    if not papers:
        print("  从 Sci_RAG 未获取到论文，使用本地文件扫描...")
        all_papers = scan_md_files()
        if domain_filter:
            papers = [p for p in all_papers if domain_filter.lower() in p["domain"].lower()]
            print(f"  领域过滤: {domain_filter} -> {len(papers)}/{len(all_papers)} 篇")
        else:
            papers = all_papers

    # 去重：排除已处理的论文
    new_papers = []
    skipped_count = 0
    for p in papers:
        pid = p.get("paper_id", "")
        doi = p.get("doi", "")
        if is_paper_processed(paper_id=pid, doi=doi):
            skipped_count += 1
            continue
        new_papers.append(p)

    if skipped_count > 0:
        print(f"  去重: 跳过 {skipped_count} 篇已处理论文")

    # 按领域排序（可选，方便观察同一领域的论文连续处理）
    new_papers.sort(key=lambda p: (p.get("domain", ""), p.get("filename", "")))

    domain_set = set(p["domain"] for p in new_papers)
    print(f"  扫描完成: 共 {len(new_papers)} 篇待处理论文 ({len(domain_set)} 个领域)")

    # 打印各领域分布
    domain_counts = {}
    for p in new_papers:
        domain_counts[p["domain"]] = domain_counts.get(p["domain"], 0) + 1
    for domain, count in sorted(domain_counts.items()):
        print(f"    {domain}: {count} 篇")

    return {
        **state,
        "paper_queue": new_papers,
        "total_scanned": len(new_papers),
        "processed_count": 0,
        "passed_count": 0,
        "published_count": 0,
        "results": [],
    }
