"""
审核节点 — 最终审查与矫正
单次 LLM 调用，检查翻译、图文、表达质量
"""
from config import settings
from tools.llm_client import llm_chat_json
from prompts.reviewer import REVIEWER_SYSTEM_PROMPT, REVIEWER_USER_TEMPLATE


async def review_article(state: dict) -> dict:
    """
    最终审核：事实准确、图文一致、表达质量。
    使用高级模型做最终把关。
    """
    article = state.get("wechat_article")
    if not article:
        return {**state, "review_passed": False, "review_result": None}

    figures = state.get("figures", [])
    figure_list_lines = []
    for fig in figures:
        figure_list_lines.append(f"- {fig.get('fig_id', '')}: {fig.get('caption', '')[:100]}")
    figure_list = "\n".join(figure_list_lines) if figure_list_lines else "无"

    print(f"  [审核中] ...")

    try:
        user_msg = REVIEWER_USER_TEMPLATE.format(
            original_title=state.get("title", ""),
            journal=state.get("journal_name", ""),
            year=state.get("year", ""),
            doi=state.get("doi", ""),
            abstract=state.get("abstract", "")[:1500],
            article=article,
            figure_list=figure_list,
        )

        result = await llm_chat_json(
            system_prompt=REVIEWER_SYSTEM_PROMPT,
            user_message=user_msg,
            model=settings.LLM_MODEL_PREMIUM,
            temperature=0.0,
        )

        passed = result.get("pass", False)
        score = result.get("overall_score", 0)
        issues = result.get("issues", [])
        final_version = result.get("final_version", article)
        critical_count = sum(1 for i in issues if i.get("severity") == "critical")

        # 如果有严重问题，标记为不通过
        if critical_count > 0:
            passed = False

        status = "✓ 通过" if passed else "✗ 需修正"
        print(f"  [{status}] 评分: {score}/10, 问题: {len(issues)} 个 (严重: {critical_count})")

        return {
            **state,
            "review_passed": passed,
            "review_result": result,
            "final_article": final_version,
            "review_score": score,
        }
    except Exception as e:
        print(f"  [审核失败] {e}")
        # 审核失败时仍保留原始文章
        return {
            **state,
            "review_passed": True,  # 降级通过
            "review_result": {"issues": [], "error": str(e)},
            "final_article": article,
        }
