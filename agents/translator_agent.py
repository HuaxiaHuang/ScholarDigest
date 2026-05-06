"""
翻译 Agent — 带术语查询工具的全文翻译 + 重点标注
工具: 术语查询、记忆查询（参考历史翻译）
"""
import re
from config import settings
from agents.base_agent import AgentLoop
from tools.search_tools import search_terminology
from tools.memory_tools import remember_similar_papers, save_terminology_batch
from prompts.translator import TRANSLATOR_SYSTEM_PROMPT


TRANSLATOR_SYSTEM_PROMPT_V2 = TRANSLATOR_SYSTEM_PROMPT + """

## 可用工具
- `search_terminology`: 查询专业术语的标准中文译法。遇到不确定的术语时务必调用。
- `remember_similar_papers`: 查找历史上翻译过的相似论文，参考术语翻译。
- `save_terminology_batch`: 翻译完成后，将新学到的术语批量保存（格式: "英文=中文, 英文=中文"）。

## 工作流程
1. 阅读全文，标注所有不确定的术语
2. 调用 search_terminology 查询术语译法
3. 如有需要，调用 remember_similar_papers 参考历史翻译
4. 完成全文翻译，标注关键发现
5. 调用 save_terminology_batch 保存新术语
"""


def build_translator_agent() -> AgentLoop:
    agent = AgentLoop(name="translator")
    agent.register_tool(
        search_terminology,
        name="search_terminology",
        description="查询专业术语的标准中文译法。参数: term (英文术语), context (上下文)",
        parameters={
            "type": "object",
            "properties": {
                "term": {"type": "string", "description": "英文术语"},
                "context": {"type": "string", "description": "上下文（领域、句子片段）"},
            },
        }
    )
    agent.register_tool(
        remember_similar_papers,
        name="remember_similar_papers",
        description="查找历史上处理过的相似论文。参数: query, domain",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "domain": {"type": "string"},
            },
        }
    )
    agent.register_tool(
        save_terminology_batch,
        name="save_terminology_batch",
        description="批量保存术语翻译。参数: term_dict_str (格式: '英文1=中文1, 英文2=中文2')",
        parameters={
            "type": "object",
            "properties": {
                "term_dict_str": {"type": "string", "description": "术语对，逗号分隔"},
            },
        }
    )
    return agent


def _extract_core_sections(md_content: str) -> str:
    """裁剪 MD 内容，去掉材料方法和参考文献"""
    sections = {}
    current_section = "header"
    current_content = []

    for line in md_content.split("\n"):
        section_match = re.match(r'^##\s+(.*)', line)
        if section_match:
            sections[current_section] = "\n".join(current_content)
            current_section = section_match.group(1).strip()
            current_content = [line]
        else:
            current_content.append(line)
    sections[current_section] = "\n".join(current_content)

    # References/Supplementary/Acknowledgments 直接去掉；Methods 保留（Translator 会概括）
    skip_keywords = ["references", "reference",
                     "supplementary", "acknowledgments", "acknowledgements",
                     "参考文献", "致谢"]

    result_parts = []
    for name, content in sections.items():
        name_lower = name.lower().strip()
        if any(kw in name_lower for kw in skip_keywords):
            result_parts.append(f"## {name}\n\n[参考文献/补充材料/致谢 — 已省略]\n")
        else:
            result_parts.append(content)

    return "\n\n".join(result_parts)


async def translator_agent(state: dict) -> dict:
    """
    翻译 Agent 节点 — 具备术语查询工具的 ReAct 循环。
    """
    if not state.get("assess_passed"):
        return {**state, "translated_content": None}

    md_content = state.get("md_content", "")
    trimmed = _extract_core_sections(md_content)
    if len(trimmed) > settings.MAX_MD_CHARS:
        trimmed = trimmed[:settings.MAX_MD_CHARS]

    title = state.get("title", "")

    # 从消息总线获取其他 Agent 的消息
    bus = state.get("message_bus")
    bus_text = bus.format_for_prompt("translator") if bus else ""

    print(f"  [Translator Agent] 翻译中... (工具可用: 术语查询, 记忆搜索)")

    try:
        agent = build_translator_agent()

        user_msg = f"""请翻译以下论文全文。

**论文标题**：{title}
**期刊**：{state.get('journal_name', '')}（{state.get('year', '')}）
**领域**：{state.get('current_paper', {}).get('domain', '')}

**原文内容**：
{trimmed}"""

        result = await agent.run(
            system_prompt=TRANSLATOR_SYSTEM_PROMPT_V2,
            user_message=user_msg,
            model=settings.LLM_MODEL_PREMIUM,
            message_bus_text=bus_text,
            max_iterations=5,
        )

        translated = result["result"]
        tool_count = len(result.get("tool_calls", []))

        print(f"  [Translator Agent 完成] {len(translated)} 字符 (工具调用: {tool_count}次)")

        # 标记消息已读
        if bus:
            bus.mark_read("translator")

        return {**state, "translated_content": translated,
                "translator_tool_calls": result.get("tool_calls", [])}
    except Exception as e:
        print(f"  [Translator Agent 异常] {e}")
        return {**state, "translated_content": None, "error": str(e)}
