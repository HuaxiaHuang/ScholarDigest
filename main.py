#!/usr/bin/env python3
"""
ScholarDigest — 公众号论文推文自动生成系统
基于 LangGraph 的多Agent协同架构

特性:
  - 自动监视 Sci_RAG Qdrant 数据库，发现新录入文献
  - 文献去重 + 筛选 (IF/年份/领域顶刊)
  - Agent 间消息总线通信
  - 持久化三层记忆（Working / Episodic / Semantic）
  - ToolCallingAgent（ReAct 循环 + 工具调用）
  - Reviewer → Editor 修正回环
  - 处理后自动标记 Qdrant deep_research 字段

用法:
    python main.py                          # 单次：扫描→筛选→生成
    python main.py --domain microbiology    # 仅处理指定领域
    python main.py --limit 3                # 最多处理3篇
    python main.py --dry-run                # 仅扫描筛选，不实际生成
    python main.py --no-memory              # 禁用记忆系统
    python main.py --no-cross-ref           # 禁用交叉引用
    python main.py --max-retries 3          # 最多修正3轮
    python main.py --watch                  # 持续监控模式
    python main.py --watch --interval 15    # 每15分钟轮询一次
"""
import asyncio
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from config import settings
from graph import workflow


async def run_once(args):
    """单次运行: 扫描 → 筛选 → 生成推文"""
    # 应用 CLI 参数覆盖
    if args.no_memory:
        settings.EPISODIC_MEMORY_ENABLED = False
        settings.SEMANTIC_MEMORY_ENABLED = False
    if args.no_cross_ref:
        settings.ENABLE_CROSS_REFERENCE = False
    if args.max_retries is not None:
        settings.MAX_RETRY_LOOPS = args.max_retries

    print("=" * 60)
    print("  ScholarDigest — 多Agent协同推文生成")
    print("=" * 60)
    print(f"  数据源: Sci_RAG API (localhost:8000) + Qdrant (localhost:{settings.QDRANT_PORT})")
    print(f"  输出目录: {settings.OUTPUT_DIR}")
    domain_label = args.domain if args.domain else "全部"
    print(f"  筛选标准: IF >= {settings.MIN_IMPACT_FACTOR}, "
          f"近 {settings.MAX_PAPER_AGE_YEARS} 年"
          f", 领域: {domain_label}")
    print(f"  LLM 模型: {settings.LLM_MODEL} (评估) / "
          f"{settings.LLM_MODEL_PREMIUM} (翻译+编辑+审核)")
    print(f"  Agent 配置: 最多 {settings.AGENT_MAX_TOOL_CALLS} 次工具调用/Agent, "
          f"最多 {settings.MAX_RETRY_LOOPS} 轮修正回环")
    print(f"  记忆系统: {'启用' if settings.EPISODIC_MEMORY_ENABLED else '禁用'}")
    print(f"  交叉引用: {'启用' if settings.ENABLE_CROSS_REFERENCE else '禁用'}")
    if args.dry_run:
        print(f"  *** DRY RUN 模式 — 仅扫描筛选，不实际生成 ***")
    print()

    initial_state = {
        "paper_queue": [],
        "all_papers": [],
        "total_scanned": 0,
        "processed_count": 0,
        "passed_count": 0,
        "published_count": 0,
        "results": [],
        "domain_filter": args.domain or "",
        "max_papers": args.limit,
        "dry_run": args.dry_run,
        "message_bus": None,
        "episodic_memory": None,
        "semantic_memory": None,
        "current_paper": None,
        "md_content": None,
        "title": "",
        "journal_name": "",
        "impact_factor": 0.0,
        "journal_tier": "",
        "year": None,
        "doi": "",
        "abstract": "",
        "is_new": False,
        "high_impact": False,
        "screening_passed": False,
        "assess_passed": False,
        "assess_result": None,
        "highlight": "",
        "assess_tool_calls": [],
        "translated_content": None,
        "translator_tool_calls": [],
        "figures": [],
        "figure_paths": [],
        "wechat_article": None,
        "editor_tool_calls": [],
        "retry_count": 0,
        "review_passed": False,
        "review_result": None,
        "review_score": 0,
        "final_article": None,
        "reviewer_feedback": "",
        "reviewer_tool_calls": [],
        "messages_to_send": [],
        "cross_references": [],
        "error": None,
    }

    print("  [开始]")
    print("-" * 60)

    try:
        result = await workflow.ainvoke(initial_state)
    except Exception as e:
        print()
        print("=" * 60)
        print(f"  [FATAL] 工作流执行异常: {e}")
        import traceback
        traceback.print_exc()
        print("=" * 60)
        return

    _print_summary(result)


def _print_summary(result: dict) -> None:
    """打印处理汇总"""
    print()
    print("=" * 60)
    print("  处理完成")
    print(f"  扫描论文: {result.get('total_scanned', 0)}")
    print(f"  处理数量: {result.get('processed_count', 0)}")
    print(f"  通过筛选: {result.get('passed_count', 0)}")
    print(f"  发布推文: {result.get('published_count', 0)}")
    cross_refs = result.get("cross_references", [])
    if cross_refs:
        print(f"  交叉引用: {len(cross_refs)} 组关联论文")
    print()

    for r in result.get("results", []):
        if r["status"] == "published":
            print(f"  ✓ {r.get('title', '')[:60]}")
            print(f"    -> {r.get('path', '')}")
        elif r["status"] == "dry_run":
            print(f"  o [DRY-RUN] {r.get('title', '')[:60]}")
            print(f"    {r.get('journal', '')} (IF={r.get('impact_factor', 0)})")
        elif r["status"] == "skipped":
            print(f"  x [跳过] {r.get('reason', '')[:80]}")

    errors = [r for r in result.get("results", []) if r["status"] == "error"]
    if errors:
        print()
        print(f"  !! {len(errors)} 篇论文处理异常:")
        for e in errors:
            print(f"    - {e.get('title', '?')[:60]}: {e.get('error', '未知')[:100]}")

    print()
    print("=" * 60)


async def run_watch(args):
    """持续监控模式: 每隔 N 分钟轮询一次 Sci_RAG"""
    interval = args.interval or settings.WATCH_INTERVAL_MINUTES
    print("=" * 60)
    print("  ScholarDigest — 持续监控模式")
    print(f"  轮询间隔: {interval} 分钟")
    print(f"  筛选标准: IF >= {settings.MIN_IMPACT_FACTOR}, "
          f"近 {settings.MAX_PAPER_AGE_YEARS} 年")
    print("  按 Ctrl+C 停止")
    print("=" * 60)

    run_count = 0
    while True:
        run_count += 1
        print(f"\n  [轮询 #{run_count}] {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        await run_once(args)
        print(f"\n  [等待] {interval} 分钟后进行下一次轮询...")
        await asyncio.sleep(interval * 60)


async def main(args):
    if args.watch:
        await run_watch(args)
    else:
        await run_once(args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="ScholarDigest — 多Agent协同公众号推文生成"
    )
    parser.add_argument("--domain", type=str, default="",
                        help="仅处理指定领域（如 microbiology），留空 = 全部")
    parser.add_argument("--limit", type=int, default=settings.MAX_PAPERS_PER_RUN,
                        help=f"最多处理论文数（默认: {settings.MAX_PAPERS_PER_RUN}）")
    parser.add_argument("--dry-run", action="store_true",
                        help="仅扫描筛选，不实际生成推文")
    parser.add_argument("--no-memory", action="store_true",
                        help="禁用记忆系统")
    parser.add_argument("--no-cross-ref", action="store_true",
                        help="禁用多论文交叉引用")
    parser.add_argument("--max-retries", type=int,
                        help=f"Reviewer→Editor 最大修正轮数（默认: {settings.MAX_RETRY_LOOPS}）")
    parser.add_argument("--watch", action="store_true",
                        help="持续监控模式（轮询 Sci_RAG，发现新论文自动处理）")
    parser.add_argument("--interval", type=int, default=None,
                        help=f"监控轮询间隔/分钟（默认: {settings.WATCH_INTERVAL_MINUTES}）")
    args = parser.parse_args()

    asyncio.run(main(args))
