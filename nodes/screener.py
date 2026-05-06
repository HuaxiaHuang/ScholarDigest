"""
筛选节点 — 基于期刊、IF、年份的确定性筛选

元数据补全流程:
  1. 解析 MD 头文件
  2. 查本地期刊库
  3. IF=0 → Crossref API (DOI/标题检索) + WoS API (IF/被引)
  4. 仍失败 → PDF 首页提取 (最后兜底)
"""
import re
from datetime import datetime
from config import settings
from tools.file_utils import parse_md_header, read_md_content, extract_journal_from_pdf
from tools.journal_db import lookup_journal, is_high_impact


async def screen_paper(state: dict) -> dict:
    """多源融合筛选：本地期刊库 → Crossref → WoS → PDF 兜底"""
    queue = state.get("paper_queue", [])
    if not queue:
        return {**state, "current_paper": None, "screening_passed": False}

    current = queue[0]

    # ── 阶段 1: 解析 MD 头文件 ──
    try:
        header = parse_md_header(current["md_path"])
    except Exception as e:
        print(f"  [跳过] MD 头文件解析失败: {current.get('filename', '?')} — {e}")
        return {
            **state,
            "paper_queue": queue[1:],
            "processed_count": state.get("processed_count", 0) + 1,
            "screening_passed": False,
        }

    journal_name = header.get("journal", "")
    year = header.get("year")
    doi = header.get("doi", "") or current.get("doi", "")
    title = header.get("title", "") or current.get("title", "")

    # ── 阶段 2: 本地期刊库查询 ──
    journal_info = lookup_journal(journal_name, current["domain"])
    if journal_info:
        impact_factor = journal_info.get("if", 0)
        journal_tier = journal_info.get("tier", "unknown")
    else:
        impact_factor = 0
        journal_tier = "unknown"

    # ── 阶段 3: Crossref + WoS 多源融合 ──
    if not journal_name or impact_factor == 0:
        try:
            from tools.crossref_tools import enrich_paper_metadata
            enriched = await enrich_paper_metadata(
                doi=doi, title=title, domain=current["domain"]
            )
            if enriched.get("journal"):
                print(f"  [API融合] {enriched['source']}: "
                      f"期刊={enriched['journal']}, "
                      f"IF={enriched['impact_factor']}, "
                      f"年份={enriched.get('year')}, "
                      f"被引={enriched.get('times_cited', 0)}")
                # 以 API 返回数据为准
                journal_name = enriched["journal"]
                year = enriched.get("year") or year
                impact_factor = enriched.get("impact_factor", 0)
                journal_tier = enriched.get("journal_tier", "unknown")
                if enriched.get("doi"):
                    doi = enriched["doi"]
                if enriched.get("title"):
                    title = enriched["title"]
        except Exception as e:
            print(f"  [API融合] Crossref/WoS 查询异常: {e}")

    # ── 阶段 4: PDF 首页兜底 ──
    if (not journal_name or impact_factor == 0) and current.get("pdf_path"):
        pdf_header = extract_journal_from_pdf(current["pdf_path"])
        if pdf_header.get("journal"):
            retry_info = lookup_journal(pdf_header["journal"], current["domain"])
            if retry_info:
                journal_name = pdf_header["journal"]
                journal_info = retry_info
                impact_factor = retry_info.get("if", 0)
                journal_tier = retry_info.get("tier", "unknown")
                print(f"  [PDF兜底] 从PDF首页识别: {journal_name}")
            else:
                print(f"  [PDF兜底] 识别到 '{pdf_header['journal']}' 但未入库")
        if not year and pdf_header.get("year"):
            year = pdf_header["year"]
        if not title and pdf_header.get("title"):
            title = pdf_header["title"]

    # ── 筛选判定 ──
    is_new = False
    if year:
        current_year = datetime.now().year
        is_new = (current_year - year) <= settings.MAX_PAPER_AGE_YEARS

    high_impact = is_high_impact(
        {"name": journal_name, "if": impact_factor, "tier": journal_tier},
        current["domain"]
    )

    passed = is_new and high_impact

    # 打印筛选日志
    status_icon = "Pass" if passed else "Fault"
    journal_display = journal_name or "(未识别)"
    print(f"  [{status_icon}] {title[:60]}")
    print(f"      期刊: {journal_display} | IF={impact_factor} | {year} | "
          f"领域顶刊={'是' if high_impact else '否'} | 新发={'是' if is_new else '否'}")

    # ── 读取全文（仅通过筛选的论文）──
    md_content = None
    if passed:
        try:
            md_content = read_md_content(current["md_path"])
        except Exception as e:
            print(f"  [跳过] MD 内容读取失败: {current.get('filename', '?')} — {e}")
            passed = False

    # 提取摘要
    abstract = ""
    if md_content:
        abs_match = re.search(
            r'##\s*(?:ABSTRACT|Abstract|A B S T R A C T)\s*\n(.*?)(?=\n##|\n#)',
            md_content, re.DOTALL
        )
        if abs_match:
            abstract = abs_match.group(1).strip()[:2000]

    return {
        **state,
        "paper_queue": queue[1:],
        "processed_count": state.get("processed_count", 0) + 1,
        "current_paper": current,
        "journal_name": journal_name,
        "impact_factor": impact_factor,
        "journal_tier": journal_tier,
        "year": year,
        "doi": doi,
        "title": title,
        "abstract": abstract,
        "md_content": md_content,
        "is_new": is_new,
        "high_impact": high_impact,
        "screening_passed": passed,
    }
