"""
Crossref API 工具 — 查询论文元数据（免费，无需 API Key）
支持通过 DOI 或标题检索，返回标题/作者/期刊/年份/DOI/被引数

文档: https://api.crossref.org/swagger-ui/index.html
礼貌请求: 需要在 User-Agent 中包含邮箱
"""
import httpx
from config import settings

CROSSREF_BASE = "https://api.crossref.org"


def _headers() -> dict:
    email = settings.CROSSREF_EMAIL or "scholardigest@example.com"
    return {"User-Agent": f"ScholarDigest/1.0 (mailto:{email})"}


async def lookup_by_doi(doi: str) -> dict | None:
    """通过 DOI 在 Crossref 中查询论文。返回完整元数据或 None。"""
    if not doi or len(doi) < 5:
        return None

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{CROSSREF_BASE}/works/{doi}",
                headers=_headers(),
            )
            if resp.status_code != 200:
                return None
            return _parse_crossref_message(resp.json().get("message", {}))
    except Exception:
        return None


async def lookup_by_title(title: str) -> dict | None:
    """通过标题在 Crossref 中检索论文。返回最佳匹配或 None。"""
    if not title or len(title) < 10:
        return None

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{CROSSREF_BASE}/works",
                params={"query.bibliographic": title, "rows": 1},
                headers=_headers(),
            )
            if resp.status_code != 200:
                return None
            items = resp.json().get("message", {}).get("items", [])
            if items:
                return _parse_crossref_message(items[0])
    except Exception:
        return None


async def enrich_paper_metadata(
    doi: str = "",
    title: str = "",
    domain: str = "",
) -> dict:
    """
    多源融合，补全论文元数据。

    数据源优先级:
      - 标题/作者/期刊/年份: Crossref > WoS > 本地header
      - 影响因子: WoS Journals API > 本地 journal_db.json
      - 被引次数: WoS Starter API > Crossref
      - 期刊排名: 本地 journal_db.json (tier + domain_top_journals)

    返回: {"title", "journal", "year", "doi", "authors", "first_author",
           "impact_factor", "times_cited", "journal_tier", "source"}
    """
    result = {
        "title": title, "journal": "", "year": None, "doi": doi,
        "authors": [], "first_author": "",
        "impact_factor": 0.0, "times_cited": 0,
        "journal_tier": "unknown", "source": "none",
    }

    crossref_data = None
    wos_data = None

    # ── 第一源: Crossref（元数据权威）──
    if doi and len(doi) > 5:
        crossref_data = await lookup_by_doi(doi)
    if not crossref_data and title and len(title) > 10:
        crossref_data = await lookup_by_title(title)

    if crossref_data:
        result["title"] = crossref_data["title"] or result["title"]
        result["journal"] = crossref_data["journal"]
        result["year"] = crossref_data["year"] or result["year"]
        result["doi"] = crossref_data["doi"] or result["doi"]
        result["authors"] = crossref_data["authors"]
        result["first_author"] = crossref_data["first_author"]
        result["times_cited"] = crossref_data["is_referenced_by_count"]
        result["source"] = "crossref"

    # ── 第二源: WoS（IF + 被引权威）──
    try:
        from tools.wos_tools import enrich_paper_info as wos_enrich
        final_doi = result["doi"] or doi
        final_journal = result["journal"] or ""
        wos_data = await wos_enrich(doi=final_doi, journal_name=final_journal)
    except Exception:
        wos_data = None

    if wos_data:
        if wos_data.get("impact_factor", 0) > 0:
            result["impact_factor"] = wos_data["impact_factor"]
        if wos_data.get("times_cited", 0) > result["times_cited"]:
            result["times_cited"] = wos_data["times_cited"]
        if wos_data.get("journal_verified"):
            result["journal"] = wos_data["journal_verified"] or result["journal"]
        result["source"] = f"{result['source']}+wos"

    # ── 第三源: 本地期刊库（IF + tier 兜底）──
    from tools.journal_db import lookup_journal
    local_info = lookup_journal(result["journal"], domain)
    if local_info:
        if result["impact_factor"] == 0:
            result["impact_factor"] = local_info.get("if", 0)
        result["journal_tier"] = local_info.get("tier", "unknown")

    return result


def _parse_crossref_message(msg: dict) -> dict:
    """将 Crossref API 返回的 message 转换为统一格式"""
    # 标题
    title_list = msg.get("title", [])
    title = title_list[0] if title_list else ""

    # 期刊名
    container = msg.get("container-title", [])
    journal = container[0] if container else ""

    # 作者
    authors = []
    for a in msg.get("author", []):
        family = a.get("family", "")
        given = a.get("given", "")
        if family:
            authors.append(f"{family}, {given}" if given else family)
    first_author = authors[0] if authors else ""

    # 年份
    year = None
    for date_field in ["published-print", "published-online", "issued"]:
        date_parts = msg.get(date_field, {}).get("date-parts", [[None]])[0]
        if date_parts and date_parts[0]:
            year = date_parts[0]
            break

    return {
        "title": title,
        "journal": journal,
        "year": year,
        "doi": msg.get("DOI", ""),
        "authors": authors,
        "first_author": first_author,
        "publisher": msg.get("publisher", ""),
        "abstract": msg.get("abstract", ""),
        "is_referenced_by_count": msg.get("is-referenced-by-count", 0),
        "source": "crossref",
    }
