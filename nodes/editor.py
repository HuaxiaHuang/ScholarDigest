"""
编辑节点 — 将翻译内容编辑为公众号推文
单次 LLM 调用，合并翻译内容和图表信息
"""
from config import settings
from tools.llm_client import llm_chat
from prompts.editor import EDITOR_SYSTEM_PROMPT, EDITOR_USER_TEMPLATE


async def edit_wechat_article(state: dict) -> dict:
    """
    将学术翻译改写为公众号推文风格。
    简洁、高级、有设计感。
    """
    if not state.get("translated_content"):
        return {**state, "wechat_article": None}

    figures = state.get("figures", [])
    figure_count = len(figures)

    # 构建图表列表描述
    figure_list_lines = []
    for fig in figures:
        figure_list_lines.append(
            f"- {fig.get('fig_id', '')}: {fig.get('caption', '无描述')[:120]}"
        )
    figure_list = "\n".join(figure_list_lines) if figure_list_lines else "无可用图表"

    print(f"  [编辑中] 生成公众号推文...")

    try:
        user_msg = EDITOR_USER_TEMPLATE.format(
            title=state.get("title", ""),
            journal=state.get("journal_name", ""),
            impact_factor=state.get("impact_factor", 0),
            year=state.get("year", ""),
            domain=state.get("current_paper", {}).get("domain", ""),
            doi=state.get("doi", ""),
            highlight=state.get("highlight", state.get("assess_result", {}).get("highlight", "")),
            translated_content=state.get("translated_content", ""),
            figure_count=figure_count,
            figure_list=figure_list,
        )

        article = await llm_chat(
            system_prompt=EDITOR_SYSTEM_PROMPT,
            user_message=user_msg,
            model=settings.LLM_MODEL_PREMIUM,
            max_tokens=6000,
        )

        print(f"  [编辑完成] {len(article)} 字符")

        return {**state, "wechat_article": article}
    except Exception as e:
        print(f"  [编辑失败] {e}")
        return {**state, "wechat_article": None, "error": str(e)}
