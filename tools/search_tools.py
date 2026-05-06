"""
Agent 可调用的搜索与验证工具

v2.1 新增:
  - Qdrant 集成：连接 Sci_RAG 已有 Qdrant，查找论文是否已索引
  - Semantic Scholar 双轨制：API Key（高频）→ 公开端点（低频，1s 限速）
  - fetch_citation_info 增强：S2 查询 + Qdrant 交叉验证
"""
import asyncio
import time
import httpx
from config import settings


# ==================== Qdrant 客户端 ====================

_qdrant_client = None


def _get_qdrant_client():
    """延迟初始化 Qdrant 客户端（连接 Sci_RAG 已有的 Qdrant 实例）"""
    global _qdrant_client
    if _qdrant_client is not None:
        return _qdrant_client
    try:
        from qdrant_client import QdrantClient
        _qdrant_client = QdrantClient(
            host=settings.QDRANT_HOST,
            port=settings.QDRANT_PORT,
            timeout=15,
        )
        # 快速连接测试
        _qdrant_client.get_collections()
    except Exception as e:
        print(f"  [Qdrant] 连接失败 ({settings.QDRANT_HOST}:{settings.QDRANT_PORT}): {e}")
        _qdrant_client = False  # 标记为不可用
    return _qdrant_client


async def check_paper_in_qdrant(title: str = None, doi: str = None, domain: str = None) -> dict:
    """
    检查论文是否已存在于 Sci_RAG 的 Qdrant 知识库中。
    优先搜索论文对应领域的 collection。
    返回 {"found": bool, "collections": [...], "match_type": str, "snippet": str}
    """
    result = {"found": False, "collections": [], "match_type": None, "snippet": ""}
    if not title and not doi:
        return result

    client = _get_qdrant_client()
    if not client:
        return result

    try:
        all_collections = [
            c.name for c in client.get_collections().collections
            if c.name.startswith("sci_rag_")
        ]
        if not all_collections:
            return result

        # 优先排列：领域匹配的 collection 排在最前面
        if domain:
            target_coll = f"sci_rag_{domain.lower().replace(' ', '_').replace('-', '_')}"
            ordered = [target_coll] + [c for c in all_collections if c != target_coll]
        else:
            ordered = all_collections

        # 搜索关键词：取 DOI 或标题前 60 字符
        search_term = doi if doi else title[:80].lower()

        for coll_name in ordered:
            # 跳过不存在的 collection
            if coll_name not in all_collections:
                continue

            # 滚动查找，每次取 200 条，最多滚 5 轮（1000 条）
            offset = None
            for _ in range(5):
                points, offset = client.scroll(
                    collection_name=coll_name,
                    limit=200,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
                if not points:
                    break

                for pt in points:
                    payload = pt.payload or {}
                    text = payload.get("text", "") + " " + payload.get("parent_text", "")
                    text_lower = text.lower()

                    # DOI 精确匹配
                    if doi and doi.lower() in text_lower:
                        result["found"] = True
                        result["collections"].append(coll_name)
                        result["match_type"] = "doi_exact"
                        result["snippet"] = text[:200]
                        return result

                    # 标题关键词匹配（至少匹配标题的前 40 个字符）
                    if title and len(title) >= 20:
                        title_key = title[:40].lower()
                        if title_key in text_lower:
                            result["found"] = True
                            result["collections"].append(coll_name)
                            result["match_type"] = "title_keyword"
                            result["snippet"] = text[:200]
                            return result

                if offset is None:
                    break

    except Exception as e:
        print(f"  [Qdrant] 搜索异常: {e}")

    return result


# ==================== Semantic Scholar 双轨制 ====================

_s2_lock = asyncio.Lock()
_last_s2_call: float = 0.0
_S2_PUBLIC_MIN_INTERVAL: float = 1.0


def _s2_headers() -> dict:
    """构建 S2 API 请求头：有 API Key 则高频，无则公开低频"""
    headers = {"Accept": "application/json"}
    if settings.SEMANTIC_SCHOLAR_API_KEY:
        headers["x-api-key"] = settings.SEMANTIC_SCHOLAR_API_KEY
    return headers


async def _s2_rate_limit():
    """公开端点限速：使用 asyncio.Lock 确保并发安全"""
    if settings.SEMANTIC_SCHOLAR_API_KEY:
        return
    global _last_s2_call
    async with _s2_lock:
        elapsed = time.time() - _last_s2_call
        if elapsed < _S2_PUBLIC_MIN_INTERVAL:
            await asyncio.sleep(_S2_PUBLIC_MIN_INTERVAL - elapsed)
        _last_s2_call = time.time()


async def _s2_get_paper_by_doi(doi: str) -> dict | None:
    """通过 DOI 查询 Semantic Scholar"""
    await _s2_rate_limit()
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            url = f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}"
            params = {
                "fields": "title,citationCount,influentialCitationCount,year,"
                          "publicationVenue,authors,abstract,openAccessPdf,"
                          "fieldsOfStudy,publicationTypes"
            }
            resp = await client.get(url, params=params, headers=_s2_headers())
            if resp.status_code == 200:
                return resp.json()
            elif resp.status_code == 404:
                return None
            else:
                print(f"  [S2 API] HTTP {resp.status_code}: {resp.text[:200]}")
                return None
    except Exception as e:
        print(f"  [S2 API] DOI 查询异常: {e}")
        return None


async def _s2_search_by_title(title: str) -> dict | None:
    """通过标题搜索 Semantic Scholar"""
    await _s2_rate_limit()
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            url = "https://api.semanticscholar.org/graph/v1/paper/search"
            params = {
                "query": title[:200],
                "limit": 1,
                "fields": "title,citationCount,influentialCitationCount,year,"
                          "publicationVenue,authors,abstract,openAccessPdf,"
                          "fieldsOfStudy"
            }
            resp = await client.get(url, params=params, headers=_s2_headers())
            if resp.status_code == 200:
                data = resp.json()
                papers = data.get("data", [])
                return papers[0] if papers else None
            else:
                print(f"  [S2 API] HTTP {resp.status_code}: {resp.text[:200]}")
                return None
    except Exception as e:
        print(f"  [S2 API] 标题搜索异常: {e}")
        return None


async def query_semantic_scholar(doi: str = None, title: str = None) -> dict:
    """
    Semantic Scholar 统一查询入口（双轨制）。
    优先 DOI 查询（精确），降级标题搜索（模糊）。
    返回结构化 dict，包含所有可用字段。
    """
    if not doi and not title:
        return {"error": "需要提供 DOI 或标题"}

    mode = "API Key" if settings.SEMANTIC_SCHOLAR_API_KEY else "Public (1s限速)"
    paper = None
    match_type = None

    # DOI 优先
    if doi:
        paper = await _s2_get_paper_by_doi(doi)
        if paper:
            match_type = "doi"
        elif title:
            paper = await _s2_search_by_title(title)
            match_type = "title_fallback"

    # 仅标题
    elif title:
        paper = await _s2_search_by_title(title)
        match_type = "title"

    if not paper:
        return {"error": f"Semantic Scholar 未找到匹配论文 (DOI={doi}, title={title[:80] if title else 'N/A'})"}

    # 提取作者列表
    authors = []
    for a in paper.get("authors", [])[:5]:
        authors.append(a.get("name", ""))

    # 提取领域
    fields = [f for f in paper.get("fieldsOfStudy", []) if f]

    # 构建标准化结果
    result = {
        "title": paper.get("title", ""),
        "year": paper.get("year"),
        "citation_count": paper.get("citationCount"),
        "influential_citation_count": paper.get("influentialCitationCount"),
        "venue": paper.get("publicationVenue", {}).get("name") if paper.get("publicationVenue") else None,
        "authors": authors,
        "fields_of_study": fields,
        "abstract_s2": (paper.get("abstract") or "")[:500],
        "open_access_pdf": paper.get("openAccessPdf", {}).get("url") if paper.get("openAccessPdf") else None,
        "match_type": match_type,
        "query_mode": mode,
        "s2_paper_id": paper.get("paperId"),
    }
    return result


# ==================== 增强版引用查询工具 ====================

async def fetch_citation_info(doi: str = None, title: str = None) -> str:
    """
    查询论文引用信息（增强版，供 Agent 调用）。

    流程:
      1. 查询 Semantic Scholar 获取引用数据和元信息
      2. 交叉检查 Sci_RAG Qdrant 看论文是否已在本地知识库
      3. 返回格式化结果，供 Agent 决策参考
    """
    if not doi and not title:
        return "需要提供 DOI 或标题进行查询。"

    # 1. Semantic Scholar 查询
    s2_result = await query_semantic_scholar(doi=doi, title=title)
    if "error" in s2_result:
        return f"[S2] {s2_result['error']}"

    # 2. Qdrant 交叉检查
    qdrant_check = await check_paper_in_qdrant(title=s2_result.get("title") or title, doi=doi)

    # 3. 格式化输出
    lines = [
        "=" * 40,
        "📊 Semantic Scholar 数据",
        f"  标题: {s2_result.get('title', 'N/A')}",
        f"  总引用: {s2_result.get('citation_count', 'N/A')}",
        f"  高影响力引用: {s2_result.get('influential_citation_count', 'N/A')}",
        f"  发表年份: {s2_result.get('year', 'N/A')}",
        f"  期刊/会议: {s2_result.get('venue', 'N/A')}",
        f"  作者: {', '.join(s2_result.get('authors', [])) or 'N/A'}",
        f"  领域: {', '.join(s2_result.get('fields_of_study', [])) or 'N/A'}",
        f"  查询模式: {s2_result.get('query_mode', 'N/A')}",
        f"  匹配方式: {s2_result.get('match_type', 'N/A')}",
    ]

    if s2_result.get("open_access_pdf"):
        lines.append(f"  OA PDF: {s2_result['open_access_pdf']}")

    lines.append("")
    lines.append("=" * 40)
    lines.append("📚 Sci_RAG 本地知识库")

    if qdrant_check["found"]:
        lines.append(f"  ✅ 已索引 — 集合: {', '.join(qdrant_check['collections'])}")
        lines.append(f"  匹配方式: {qdrant_check['match_type']}")
    else:
        lines.append(f"  ❌ 未在本地 Qdrant 中找到")
        lines.append(f"  💡 提示: 该论文可导入 Sci_RAG 进行深度解析")

    return "\n".join(lines)


# ==================== 术语查询工具 ====================

async def search_terminology(term: str, context: str = "") -> str:
    """
    查询专业术语的标准中文译法。
    Agent 在翻译过程中遇到不确定的术语时可调用此工具。

    参数:
      term: 英文术语
      context: 上下文（领域、句子片段）
    """
    # 优先从本地语义记忆查询
    from memory.semantic_memory import SemanticMemory
    sm = SemanticMemory()
    known = sm.get_term(term)
    if known:
        return f"[本地记忆] {term} → {known}"

    # 备用：返回常见生命科学术语的硬编码字典
    common_terms = {
        "metagenomics": "宏基因组学",
        "metatranscriptomics": "宏转录组学",
        "metabolomics": "代谢组学",
        "metaproteomics": "宏蛋白质组学",
        "rhizosphere": "根际",
        "phyllosphere": "叶际",
        "holobiont": "全共生体",
        "symbiosis": "共生",
        "dysbiosis": "菌群失调",
        "eutrophication": "富营养化",
        "oligotrophic": "寡营养的",
        "copiotrophic": "富营养的",
        "chemotaxis": "趋化性",
        "quorum sensing": "群体感应",
        "horizontal gene transfer": "水平基因转移",
        "CRISPR": "CRISPR（clustered regularly interspaced short palindromic repeats）",
        "rhodopsin": "视紫红质",
        "proteorhodopsin": "变形菌视紫红质",
        "bacteriochlorophyll": "细菌叶绿素",
        "anammox": "厌氧氨氧化",
        "denitrification": "反硝化作用",
        "nitrification": "硝化作用",
        "nitrogen fixation": "固氮作用",
        "methanogenesis": "产甲烷作用",
        "methanotrophy": "甲烷氧化",
        "chemolithoautotrophy": "化能无机自养",
        "photoautotrophy": "光能自养",
        "heterotrophy": "异养",
        "auxotrophy": "营养缺陷型",
        "biofilm": "生物膜",
        "plasmid": "质粒",
        "bacteriophage": "噬菌体",
        "virome": "病毒组",
        "mobilome": "可移动基因组",
        "pan-genome": "泛基因组",
        "core genome": "核心基因组",
        "accessory genome": "附属基因组",
        "single nucleotide polymorphism": "单核苷酸多态性(SNP)",
        "operational taxonomic unit": "操作分类单元(OTU)",
        "amplicon sequence variant": "扩增子序列变异(ASV)",
        "ribosomal RNA": "核糖体RNA(rRNA)",
        "16S rRNA": "16S rRNA",
        "internal transcribed spacer": "内转录间隔区(ITS)",
        "shotgun sequencing": "鸟枪法测序",
        "long-read sequencing": "长读长测序",
        "Oxford Nanopore": "Oxford Nanopore(纳米孔测序)",
        "PacBio": "PacBio(单分子实时测序)",
        "Illumina": "Illumina(高通量短读长测序)",
        "fluorescence in situ hybridization": "荧光原位杂交(FISH)",
        "flow cytometry": "流式细胞术",
        "mass spectrometry": "质谱",
        "nuclear magnetic resonance": "核磁共振(NMR)",
        "principal coordinate analysis": "主坐标分析(PCoA)",
        "non-metric multidimensional scaling": "非度量多维尺度分析(NMDS)",
        "permutational multivariate analysis of variance": "置换多元方差分析(PERMANOVA)",
        "false discovery rate": "错误发现率(FDR)",
    }

    term_lower = term.lower().strip()
    if term_lower in common_terms:
        result = f"{term} → {common_terms[term_lower]}"
        sm.set_term(term, common_terms[term_lower])
        return result

    return f"未找到「{term}」的标准译法。建议: 保留英文原文并标注 '译者注'，或根据上下文 ({context[:50]}) 自行翻译。"


# ==================== 风格参考工具 ====================

async def get_style_reference(journal_name: str = None, paper_domain: str = None) -> str:
    """
    获取公众号推文的风格参考。
    根据期刊和领域，返回推荐的语言风格、段落设计和排版建议。
    """
    from memory.semantic_memory import SemanticMemory
    sm = SemanticMemory()

    style_parts = []

    if journal_name:
        journal_style = sm.get_journal_style(journal_name)
        style_parts.append(f"期刊「{journal_name}」风格: {journal_style}")

    domain_styles = {
        "microbiology": "微生物学领域推文：突出菌株/群落的独特性、功能意义。适合用类比法解释微观机制。",
        "bioinformatics": "生物信息学推文：突出工具/算法的实用性、性能优势。适合用「之前vs现在」对比法。",
        "environmental_science": "环境科学推文：突出生态意义、实际应用。适合用数据冲击开头。",
        "marine_science": "海洋科学推文：突出海洋特色、全球意义。适合用诗意但准确的表达。",
        "genomics_and_metagenomics": "基因组学推文：突出技术突破、数据规模。适合用数字卡片形式。",
        "synthetic_biology": "合成生物学推文：突出工程思维、应用前景。适合用「设计-构建-测试」框架。",
        "virology": "病毒学推文：突出公共卫生意义。强调科学准确性和风险传播的平衡。",
    }

    if paper_domain:
        for domain_key, style_desc in domain_styles.items():
            if domain_key in paper_domain.lower():
                style_parts.append(style_desc)
                break

    if not style_parts:
        style_parts.append("通用学术推文风格：简洁、准确、有趣。")

    prefs = sm.get_user_prefs()
    if prefs.get("favorite_phrases"):
        style_parts.append(f"用户偏好表达: {', '.join(prefs['favorite_phrases'][:5])}")
    if prefs.get("avoided_phrases"):
        style_parts.append(f"避免使用: {', '.join(prefs['avoided_phrases'][:5])}")

    rules = sm.get_relevant_rules([paper_domain or "", journal_name or ""])
    if rules:
        style_parts.append("编辑规则:\n" + "\n".join(f"  - {r}" for r in rules))

    return "\n\n".join(style_parts)
