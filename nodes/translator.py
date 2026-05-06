"""
翻译节点 — 全文翻译 + 重点标注
单次 LLM 调用完成翻译和重点标注，不拆分
"""
from config import settings
from tools.llm_client import llm_chat
from prompts.translator import TRANSLATOR_SYSTEM_PROMPT, TRANSLATOR_USER_TEMPLATE


async def translate_paper(state: dict) -> dict:
    """
    全文翻译 + 关键发现标注。
    使用高级模型保障翻译质量。
    """
    if not state.get("assess_passed"):
        return {**state, "translated_content": None}

    print(f"  [翻译中] 模型: {settings.LLM_MODEL_PREMIUM}...")

    try:
        # 截断太长的内容，保留引言到结论的核心部分
        md_content = state.get("md_content", "")
        if len(md_content) > settings.MAX_MD_CHARS:
            # 优先保留：标题、摘要、引言、结果、讨论、结论
            # 精简：材料方法、参考文献
            parts = _extract_core_sections(md_content)
            md_content = "\n\n".join(parts.values())
            if len(md_content) > settings.MAX_MD_CHARS:
                md_content = md_content[:settings.MAX_MD_CHARS]

        user_msg = TRANSLATOR_USER_TEMPLATE.format(
            title=state.get("title", ""),
            journal=state.get("journal_name", ""),
            year=state.get("year", ""),
            content=md_content,
        )

        translated = await llm_chat(
            system_prompt=TRANSLATOR_SYSTEM_PROMPT,
            user_message=user_msg,
            model=settings.LLM_MODEL_PREMIUM,
            max_tokens=8000,
        )

        print(f"  [翻译完成] {len(translated)} 字符")

        return {**state, "translated_content": translated}
    except Exception as e:
        print(f"  [翻译失败] {e}")
        return {**state, "translated_content": None, "error": str(e)}


def _extract_core_sections(md_content: str) -> dict:
    """从 MD 中提取核心章节（去掉材料方法和参考文献以节省 token）"""
    import re

    sections = {}
    current_section = "header"
    current_content = []

    for line in md_content.split("\n"):
        section_match = re.match(r'^##\s+(.*)', line)
        if section_match:
            section_name = section_match.group(1).strip()
            sections[current_section] = "\n".join(current_content)
            current_section = section_name
            current_content = [line]
        else:
            current_content.append(line)

    sections[current_section] = "\n".join(current_content)

    # 过滤掉材料方法和参考文献
    skip_keywords = ["materials and methods", "methods", "references", "reference",
                     "supplementary", "acknowledgments", "acknowledgements",
                     "实验方法", "材料与方法", "参考文献", "致谢"]

    filtered = {}
    for name, content in sections.items():
        name_lower = name.lower().strip()
        if any(kw in name_lower for kw in skip_keywords):
            # 保留章节标题但不保留完整内容
            filtered[name] = f"## {name}\n\n[内容已省略以节省篇幅]\n"
        else:
            filtered[name] = content

    return filtered
