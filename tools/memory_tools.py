"""
Agent 可调用的记忆工具 — 读写情景记忆和语义记忆
"""
from memory.vector_store import EpisodicMemory
from memory.semantic_memory import SemanticMemory


async def remember_similar_papers(query: str, domain: str = None, top_k: int = 3) -> str:
    """
    查找历史上处理过的相似论文。
    Agent 在编辑推文前可调用此工具，参考之前的风格和模板。
    """
    em = EpisodicMemory()
    results = em.search_similar(query, domain=domain, top_k=top_k)

    if not results:
        return "未找到相似的历史论文记录。"

    lines = ["找到历史上处理过的相似论文:"]
    for i, r in enumerate(results, 1):
        lines.append(
            f"  {i}. {r.get('title', 'N/A')[:60]}\n"
            f"     期刊: {r.get('journal', 'N/A')} ({r.get('year', 'N/A')})\n"
            f"     质量评分: {r.get('quality_score', 'N/A')}/10"
        )
    return "\n".join(lines)


async def save_terminology_batch(term_dict_str: str) -> str:
    """
    批量保存术语翻译到语义记忆。
    输入格式: "英文术语1=中文译法1, 英文术语2=中文译法2"
    """
    sm = SemanticMemory()
    terms = {}
    for pair in term_dict_str.split(","):
        pair = pair.strip()
        if "=" in pair:
            en, zh = pair.split("=", 1)
            terms[en.strip()] = zh.strip()

    if terms:
        sm.batch_set_terms(terms)
        return f"已保存 {len(terms)} 个术语: {', '.join(f'{k}→{v}' for k,v in terms.items())}"
    return "未解析到有效的术语对。"


async def get_journal_history(journal_name: str) -> str:
    """
    获取某本期刊的历史编辑记录和风格偏好。
    """
    sm = SemanticMemory()
    style = sm.get_journal_style(journal_name)
    if style:
        return f"期刊「{journal_name}」的编辑历史:\n" + "\n".join(
            f"  {k}: {v}" for k, v in style.items()
        )
    return f"期刊「{journal_name}」无历史编辑记录。"


async def add_editorial_rule(rule: str, context: str = "") -> str:
    """
    添加一条编辑规则到语义记忆。Agent 在发现新的有效编辑模式时可调用。
    """
    sm = SemanticMemory()
    sm.add_rule(rule, context, weight=0.7)
    return f"已添加编辑规则: {rule[:80]}"


async def record_processing_result(
    paper_title: str, domain: str, journal: str, year: int,
    quality_score: int, terminology: str = "", editorial_notes: str = ""
) -> str:
    """
    记录本次处理结果到情景记忆，供未来参考。
    """
    em = EpisodicMemory()

    # 解析术语
    term_dict = {}
    if terminology:
        for pair in terminology.split(","):
            pair = pair.strip()
            if "=" in pair:
                en, zh = pair.split("=", 1)
                term_dict[en.strip()] = zh.strip()

    record = {
        "title": paper_title,
        "domain": domain,
        "journal": journal,
        "year": year,
        "quality_score": quality_score,
        "terminology": term_dict,
        "editorial_notes": editorial_notes,
    }
    record_id = em.store(record)
    return f"已记录处理结果 (ID: {record_id})"


async def get_memory_stats() -> str:
    """获取记忆系统统计信息"""
    em = EpisodicMemory()
    sm = SemanticMemory()
    ep_stats = em.stats()
    sem_stats = sm.stats()
    return (
        f"记忆系统统计:\n"
        f"  情景记忆: {ep_stats['total_records']} 条记录\n"
        f"  语义记忆: {sem_stats['terminology_count']} 个术语, "
        f"{sem_stats['journal_styles_count']} 个期刊风格\n"
        f"  编辑规则: {sem_stats['editorial_rules_count']} 条"
    )
