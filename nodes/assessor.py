"""
评估节点 — 基于摘要快速判断论文是否值得精读编辑
单次 LLM 调用，仅喂送摘要（<2000字），最小化 Token
"""
from config import settings
from tools.llm_client import llm_chat_json
from prompts.assessor import ASSESSOR_SYSTEM_PROMPT, ASSESSOR_USER_TEMPLATE


async def assess_content(state: dict) -> dict:
    """
    用廉价 LLM 评估论文是否值得精读编辑。
    仅传入标题+摘要+期刊信息，最大程度节约 Token。
    """
    if not state.get("screening_passed"):
        return {**state, "assess_passed": False, "assess_result": None}

    title = state.get("title", "")
    abstract = state.get("abstract", "")

    # 摘要太短，直接跳过
    if len(abstract) < 100:
        return {**state, "assess_passed": False, "assess_result": {"reason": "摘要过短"}}

    print(f"  [评估中] {title[:60]}...")

    try:
        user_msg = ASSESSOR_USER_TEMPLATE.format(
            journal=state.get("journal_name", "Unknown"),
            impact_factor=state.get("impact_factor", 0),
            year=state.get("year", "?"),
            title=title,
            abstract=abstract,
        )

        result = await llm_chat_json(
            system_prompt=ASSESSOR_SYSTEM_PROMPT,
            user_message=user_msg,
            model=settings.LLM_MODEL,       # 使用廉价模型
            temperature=0.0,
        )

        recommend = result.get("recommend", False)
        print(f"  {'✓ 推荐' if recommend else '✗ 不推荐'}: {result.get('reason', '')[:80]}")

        return {
            **state,
            "assess_passed": recommend,
            "assess_result": result,
            "highlight": result.get("highlight", ""),
        }
    except Exception as e:
        print(f"  [评估失败] {e}")
        return {**state, "assess_passed": False, "assess_result": {"reason": f"评估异常: {e}"}}
