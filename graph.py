"""
ScholarDigest — LangGraph 多Agent协同工作流

与 v1.0 的区别:
  - Agent 节点具备 ReAct 循环 + 工具调用（ToolCallingAgent）
  - Agent 间通过 MessageBus 直接通信
  - 持久化三层记忆（Working / Episodic / Semantic）
  - Reviewer → Editor 修正回环（最多 N 轮）
  - 多论文交叉引用检测

工作流拓扑:

  START
    │
    ▼
  scan ──► screen ──► [screening?] ──► assessor_agent ──► [recommend?]
                         │                                    │
                         ▼                                    ▼
                      next paper                    ┌──────────────────┐
                                                    │ translator_agent │
                                                    │ (Term lookup)    │
                                                    └────────┬─────────┘
                                                             │
                                                    ┌────────▼─────────┐
                                                    │ figure_extractor │ (Python)
                                                    └────────┬─────────┘
                                                             │
                                                    ┌────────▼─────────┐
                                                    │  editor_agent    │◄──────────┐
                                                    │ (Style ref)      │           │
                                                    └────────┬─────────┘           │
                                                             │                     │
                                                    ┌────────▼─────────┐           │
                                                    │ reviewer_agent   │           │
                                                    │ (Fact check)     │           │
                                                    └────────┬─────────┘           │
                                                             │                     │
                                                      ┌──────┴──────┐              │
                                                      ▼             ▼              │
                                                   [passed]    [not passed]        │
                                                      │         & retry < max      │
                                                      ▼             │              │
                                                    save            └──────────────┘
                                                      │          (send feedback via bus)
                                                      ▼
                                                  cross_reference
                                                      │
                                                      ▼
                                                  next paper / END
"""

from langgraph.graph import StateGraph, END
from typing import TypedDict, Optional
from config import settings
from memory.message_bus import AgentMessageBus
from memory.vector_store import EpisodicMemory
from memory.semantic_memory import SemanticMemory

# v1.0 节点（保留扫描和筛选 — 它们不需要 Agent 化）
from nodes.scanner import scan_domain_dirs
from nodes.screener import screen_paper

# v2.0 Agent 节点
from agents.assessor_agent import assessor_agent
from agents.translator_agent import translator_agent
from agents.editor_agent import editor_agent
from agents.reviewer_agent import reviewer_agent

# 工具节点（纯Python）
from nodes.figure_extractor import extract_figures
from tools.file_utils import sanitize_filename, save_wechat_article


# ======================== 状态定义 ========================

class ArticleState(TypedDict, total=False):
    # 运行控制
    paper_queue: list[dict]
    all_papers: list[dict]          # 所有已处理论文（用于交叉引用）
    total_scanned: int
    processed_count: int
    passed_count: int
    published_count: int
    results: list[dict]
    domain_filter: Optional[str]
    max_papers: int
    dry_run: bool

    # Agent 基础设施
    message_bus: AgentMessageBus    # Agent 间消息总线
    episodic_memory: EpisodicMemory  # 情景记忆
    semantic_memory: SemanticMemory  # 语义记忆

    # 当前论文
    current_paper: Optional[dict]
    md_content: Optional[str]
    title: str
    journal_name: str
    impact_factor: float
    journal_tier: str
    year: Optional[int]
    doi: str
    abstract: str

    # 筛选
    is_new: bool
    high_impact: bool
    screening_passed: bool

    # 评估
    assess_passed: bool
    assess_result: Optional[dict]
    highlight: str
    assess_tool_calls: list

    # 翻译
    translated_content: Optional[str]
    translator_tool_calls: list

    # 图表
    figures: list[dict]
    figure_paths: list[str]

    # 编辑
    wechat_article: Optional[str]
    editor_tool_calls: list
    retry_count: int

    # 审核
    review_passed: bool
    review_result: Optional[dict]
    review_score: int
    final_article: Optional[str]
    reviewer_feedback: str          # 修正反馈（给 editor 的修正指令）
    reviewer_tool_calls: list
    messages_to_send: list          # Agent 间消息

    # 错误
    error: Optional[str]


# ======================== 条件路由 ========================

def _has_more_papers(state: ArticleState) -> str:
    if not state.get("paper_queue"):
        return "cross_reference"
    if state.get("published_count", 0) >= state.get("max_papers", settings.MAX_PAPERS_PER_RUN):
        return "cross_reference"
    return "next_paper"


def _screening_result(state: ArticleState) -> str:
    """筛选后的路由：通过→评估, 未通过→下一篇, 队列空→结束"""
    if not state.get("paper_queue"):
        return "cross_reference"
    if state.get("screening_passed"):
        if state.get("dry_run"):
            return "dry_run_skip"
        return "assess"
    return "next_paper"


def _assess_result(state: ArticleState) -> str:
    """评估后的路由：通过→生成, 未通过→下一篇, 队列空→结束"""
    if not state.get("paper_queue"):
        return "cross_reference"
    if state.get("assess_passed"):
        return "process"
    return "next_paper"


def _review_result(state: ArticleState) -> str:
    """审核后的路由：通过→保存, 未通过且未超重试次数→退回editor修正"""
    if state.get("review_passed"):
        return "save"
    retry = state.get("retry_count", 0)
    if retry < settings.MAX_RETRY_LOOPS:
        print(f"  [回环] 审核未通过 → 退回 Editor 修正 (第{retry+1}/{settings.MAX_RETRY_LOOPS}轮)")
        return "back_to_editor"
    print(f"  [强制保存] 已达最大修正轮数({settings.MAX_RETRY_LOOPS})，强制保存")
    return "force_save"


def _after_save(state: ArticleState) -> str:
    """保存后的路由"""
    if not state.get("paper_queue"):
        return "cross_reference"
    if state.get("published_count", 0) >= state.get("max_papers", settings.MAX_PAPERS_PER_RUN):
        return "cross_reference"
    return "next_paper"


# ======================== 操作节点 ========================

async def init_agents(state: ArticleState) -> dict:
    """初始化 Agent 基础设施：消息总线 + 记忆系统"""
    return {
        **state,
        "message_bus": AgentMessageBus(),
        "episodic_memory": EpisodicMemory() if settings.EPISODIC_MEMORY_ENABLED else None,
        "semantic_memory": SemanticMemory() if settings.SEMANTIC_MEMORY_ENABLED else None,
        "all_papers": [],
        "retry_count": 0,
    }


async def reset_retry_counter(state: ArticleState) -> dict:
    """进入新论文时重置重试计数器"""
    return {**state, "retry_count": 0, "reviewer_feedback": "", "messages_to_send": []}


async def prepare_retry(state: ArticleState) -> dict:
    """准备退回 Editor 修正：增加重试计数，传递修正反馈"""
    return {
        **state,
        "retry_count": state.get("retry_count", 0) + 1,
    }


async def save_article(state: ArticleState) -> dict:
    """保存最终推文 + 记录到情景记忆

    输出结构:
      output/<标题>/Figure/   ← 图表
      output/<标题>/Article/  ← 中间稿
      output/<期刊>_<年份>_<领域>_<作者>.md  ← 最终推文
    """
    results = list(state.get("results", []))
    all_papers = list(state.get("all_papers", []))
    published_count = state.get("published_count", 0)
    passed_count = state.get("passed_count", 0)

    if state.get("dry_run"):
        paper = state.get("current_paper", {})
        print(f"  [DRY-RUN] 将生成推文: {state.get('title', '')[:60]}")
        published_count += 1
        results.append({
            "status": "dry_run",
            "title": state.get("title", ""),
            "journal": state.get("journal_name", ""),
            "impact_factor": state.get("impact_factor", 0),
        })
        all_papers.append(state.get("current_paper", {}))
        return {
            **state,
            "published_count": published_count,
            "results": results,
            "all_papers": all_papers,
        }

    article = state.get("final_article") or state.get("wechat_article")
    if not article:
        results.append({"status": "skipped", "reason": "无内容"})
        return {**state, "results": results}

    paper = state.get("current_paper", {})
    domain = paper.get("domain", "unknown")
    stem = paper.get("stem", "unknown")

    # 注入交叉引用
    article = _inject_cross_references(state, article)

    # 构建路径名
    title_text = state.get("title", stem)
    paper_dir_name = sanitize_filename(title_text[:80])
    journal = state.get("journal_name", "UnknownJournal")
    year = state.get("year", 0)
    doi = state.get("doi", "")
    # 从标题提取第一作者或关键词作为文件名的一部分
    author_segment = sanitize_filename(title_text[:40]) if not journal else stem[:40]
    article_filename = f"{sanitize_filename(journal)}_{year}_{domain}_{author_segment}.md"

    metadata = {
        "journal": journal,
        "year": year,
        "doi": doi,
        "impact_factor": state.get("impact_factor", 0),
    }

    output_path = save_wechat_article(
        output_dir=str(settings.OUTPUT_DIR),
        title=state.get("title", "未命名"),
        content=article,
        metadata=metadata,
        paper_dir_name=paper_dir_name,
        article_filename=article_filename,
        figures=state.get("figures", []),
    )

    # 记录到情景记忆
    em = state.get("episodic_memory")
    if em:
        em.store({
            "title": state.get("title", ""),
            "domain": domain,
            "journal": state.get("journal_name", ""),
            "year": state.get("year", 0),
            "abstract": state.get("abstract", "")[:500],
            "quality_score": state.get("review_score", 0),
            "editorial_style": f"推文长度: {len(article)}字",
        })

    print(f"  [保存] {output_path}")

    # 记录已处理（去重） + Qdrant 深度研究标记
    from tools.qdrant_utils import mark_deep_research, record_paper_processed
    paper_id = paper.get("paper_id", "")
    domain = paper.get("domain", "unknown")
    doi = state.get("doi", "")
    record_paper_processed(paper_id=paper_id, doi=doi)
    if paper_id:
        await mark_deep_research(domain, paper_id)

    published_count += 1
    passed_count += 1
    all_papers.append({
        "title": state.get("title", ""),
        "domain": domain,
        "journal": state.get("journal_name", ""),
        "year": state.get("year", 0),
        "file_path": output_path,
    })
    results.append({
        "status": "published",
        "path": output_path,
        "title": state.get("title", ""),
    })
    return {
        **state,
        "published_count": published_count,
        "passed_count": passed_count,
        "all_papers": all_papers,
        "results": results,
        "final_article": article,
    }


async def cross_reference_check(state: ArticleState) -> dict:
    """
    多论文交叉引用检测。
    在所有论文处理完成后，检测是否有研究主题相关的论文对。
    """
    all_papers = state.get("all_papers", [])
    if len(all_papers) < 2 or not settings.ENABLE_CROSS_REFERENCE:
        return state

    print(f"\n  [交叉引用检测] 检查 {len(all_papers)} 篇论文之间的关联...")

    # 对每对论文进行简单的关键词交集检测
    crosses = []
    for i, p1 in enumerate(all_papers):
        for j, p2 in enumerate(all_papers):
            if i >= j:
                continue
            # 同领域论文自动关联
            if p1.get("domain") == p2.get("domain"):
                crosses.append((i, j, "同领域"))
            # 同期刊论文关联
            elif p1.get("journal") == p2.get("journal"):
                crosses.append((i, j, "同期刊"))
            # 同年论文关联
            elif p1.get("year") == p2.get("year"):
                crosses.append((i, j, "同年度"))

    if crosses:
        print(f"  发现 {len(crosses)} 组可能的交叉引用")

        # 将交叉引用信息存入语义记忆
        sm = state.get("semantic_memory")
        if sm:
            sm.add_rule(
                f"交叉引用: {len(crosses)}组相关论文",
                f"run_{state.get('published_count', 0)}papers"
            )
        return {**state, "cross_references": crosses}
    else:
        print(f"  未发现明显的论文间关联")

    return state


def _inject_cross_references(state: dict, article: str) -> str:
    """在推文末尾注入相关阅读推荐"""
    all_papers = state.get("all_papers", [])
    current_title = state.get("title", "")

    if len(all_papers) < 2:
        return article

    # 找当前论文的关联论文
    current_paper = state.get("current_paper", {})
    current_domain = current_paper.get("domain", "")
    related = []

    for p in all_papers:
        if p.get("title") == current_title:
            continue
        if p.get("domain") == current_domain:
            related.append(p)
        if len(related) >= 2:
            break

    if related:
        article += "\n\n---\n\n"
        article += "**📚 相关阅读**\n\n"
        for r in related:
            article += f"> - *{r.get('journal', '')}* ({r.get('year', '')}): "
            article += f"{r.get('title', '')[:60]}\n"

    return article


async def print_agent_stats(state: ArticleState) -> dict:
    """打印本次运行的 Agent 通信统计"""
    bus = state.get("message_bus")
    if bus:
        stats = bus.stats()
        if stats["total_messages"] > 0:
            print(f"\n  [Agent 通信统计] 总消息: {stats['total_messages']}")
            for agent, count in stats.get("by_sender", {}).items():
                print(f"    {agent}: 发送 {count} 条")
            for agent, count in stats.get("by_receiver", {}).items():
                print(f"    {agent}: 接收 {count} 条")

    em = state.get("episodic_memory")
    sm = state.get("semantic_memory")
    if em:
        ep_stats = em.stats()
        print(f"  [情景记忆] 总记录: {ep_stats['total_records']}")
    if sm:
        sem_stats = sm.stats()
        print(f"  [语义记忆] 术语: {sem_stats['terminology_count']}, "
              f"期刊风格: {sem_stats['journal_styles_count']}, "
              f"编辑规则: {sem_stats['editorial_rules_count']}")
    return state


# ======================== 构建工作流 ========================

def build_workflow() -> StateGraph:
    wf = StateGraph(ArticleState)

    # 注册节点
    wf.add_node("init", init_agents)
    wf.add_node("scan", scan_domain_dirs)
    wf.add_node("screen", screen_paper)
    wf.add_node("reset_retry", reset_retry_counter)
    wf.add_node("assess", assessor_agent)          # v2.0 Agent
    wf.add_node("translate", translator_agent)      # v2.0 Agent
    wf.add_node("extract_figures", extract_figures)  # Python（无需Agent化）
    wf.add_node("edit", editor_agent)               # v2.0 Agent
    wf.add_node("review", reviewer_agent)           # v2.0 Agent
    wf.add_node("prepare_retry", prepare_retry)
    wf.add_node("save", save_article)
    wf.add_node("cross_reference", cross_reference_check)
    wf.add_node("stats", print_agent_stats)

    # === 流程定义 ===
    wf.set_entry_point("init")
    wf.add_edge("init", "scan")
    wf.add_edge("scan", "screen")

    # 筛选 → [评估 | 下一篇 | dry_run | 队列空→结束]
    wf.add_conditional_edges(
        "screen",
        _screening_result,
        {"assess": "reset_retry", "next_paper": "screen",
         "dry_run_skip": "save", "cross_reference": "cross_reference"}
    )

    # 重置重试计数器 → 评估
    wf.add_edge("reset_retry", "assess")

    # 评估 → [处理 | 下一篇 | 队列空→结束]
    wf.add_conditional_edges(
        "assess",
        _assess_result,
        {"process": "translate", "next_paper": "screen", "cross_reference": "cross_reference"}
    )

    # 处理链: translate → extract_figures → edit → review
    wf.add_edge("translate", "extract_figures")
    wf.add_edge("extract_figures", "edit")

    # 编辑 → 审核
    wf.add_edge("edit", "review")

    # 审核 → [保存 | 退回编辑修正 | 强制保存]
    wf.add_conditional_edges(
        "review",
        _review_result,
        {"save": "save", "back_to_editor": "prepare_retry", "force_save": "save"}
    )

    # prepare_retry → edit (修正循环)
    wf.add_edge("prepare_retry", "edit")

    # 保存后 → [下一篇 | 交叉引用 | 结束]
    wf.add_conditional_edges(
        "save",
        _after_save,
        {"next_paper": "screen", "cross_reference": "cross_reference"}
    )

    # 交叉引用 → 统计 → 结束
    wf.add_edge("cross_reference", "stats")
    wf.add_edge("stats", END)

    return wf.compile()


# 全局 workflow 实例
workflow = build_workflow()
