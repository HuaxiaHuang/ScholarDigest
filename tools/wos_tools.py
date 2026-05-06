"""
Web of Science API 工具 — 查询论文引用数与期刊影响因子
支持:
  - WoS Starter API: 通过 DOI 查询文献元数据 + 被引次数
  - WoS Journals API: 查询期刊影响因子 (JCR Impact Factor)

参考资料: https://developer.clarivate.com/apis/wos
需要申请 API Key 后在 .env 中配置 WOS_API_KEY
"""
import httpx
from config import settings

WOS_STARTER_URL = "https://api.clarivate.com/apis/wos-starter/v1/documents"
WOS_JOURNALS_URL = "https://api.clarivate.com/apis/wos-journals/v1/journals"


async def _wos_headers() -> dict | None:
    """获取 WoS API 请求头，未配置 Key 则返回 None"""
    key = settings.WOS_API_KEY
    if not key:
        return None
    return {
        "Accept": "application/json",
        "X-ApiKey": key,
    }


async def lookup_by_doi(doi: str) -> dict | None:
    """
    通过 DOI 在 Web of Science 中查询论文。
    返回: {"title": str, "journal": str, "year": int, "times_cited": int,
           "doi": str, "authors": [str]} 或 None
    """
    headers = await _wos_headers()
    if not headers:
        return None

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{WOS_STARTER_URL}/doi/{doi}",
                headers=headers,
            )
            if response.status_code != 200:
                return None

            data = response.json()
            attrs = data.get("attributes", {})
            source = attrs.get("source", {})

            return {
                "title": attrs.get("title", ""),
                "journal": source.get("sourceTitle", ""),
                "year": attrs.get("publicationYear"),
                "times_cited": attrs.get("timesCited", 0),
                "doi": attrs.get("doi", doi),
                "authors": attrs.get("authorNames", []),
            }
    except Exception:
        return None


async def lookup_journal_if(journal_name: str) -> dict | None:
    """
    通过 WoS Journals API 查询期刊影响因子。
    返回: {"name": str, "if": float, "issn": str, "category": str} 或 None
    """
    headers = await _wos_headers()
    if not headers:
        return None

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                WOS_JOURNALS_URL,
                headers=headers,
                params={"q": journal_name, "limit": 3},
            )
            if response.status_code != 200:
                return None

            data = response.json()
            hits = data.get("hits", [])
            if not hits:
                return None

            journal = hits[0]
            metrics = journal.get("metrics", {})

            return {
                "name": journal.get("name", journal_name),
                "if": metrics.get("impactFactor", {}).get("jif", 0),
                "issn": journal.get("issn", ""),
                "category": journal.get("categories", [{}])[0].get("name", ""),
            }
    except Exception:
        return None


async def enrich_paper_info(doi: str = "", journal_name: str = "",
                            title: str = "") -> dict:
    """
    综合查询：优先 DOI → WoS Starter API，再查期刊 IF。
    返回补充后的论文信息。
    """
    result = {"impact_factor": 0, "times_cited": 0, "journal_verified": "",
              "source": "unknown"}

    # 优先通过 DOI 查询
    if doi:
        wos_data = await lookup_by_doi(doi)
        if wos_data:
            result["journal_verified"] = wos_data.get("journal", "")
            result["times_cited"] = wos_data.get("times_cited", 0)
            result["source"] = "wos_starter"
            if not result["journal_verified"]:
                result["journal_verified"] = journal_name

            # 查询期刊 IF
            jif_data = await lookup_journal_if(
                result["journal_verified"] or journal_name
            )
            if jif_data:
                result["impact_factor"] = jif_data.get("if", 0)
            return result

    # DOI 查询失败，尝试期刊名查询 IF
    if journal_name:
        jif_data = await lookup_journal_if(journal_name)
        if jif_data:
            result["impact_factor"] = jif_data.get("if", 0)
            result["source"] = "wos_journals"

    return result
