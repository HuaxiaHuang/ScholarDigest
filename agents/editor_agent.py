"""
编辑 Agent — 带风格参考工具的公众号推文编辑
工具: 风格参考、记忆查询、术语查询
支持接收 Reviewer 的修正反馈并针对性修改
"""
from config import settings
from agents.base_agent import AgentLoop
from tools.search_tools import get_style_reference, search_terminology
from tools.memory_tools import remember_similar_papers, add_editorial_rule, record_processing_result
from prompts.editor import EDITOR_SYSTEM_PROMPT


EDITOR_SYSTEM_PROMPT_V2 = EDITOR_SYSTEM_PROMPT + """

## 可用工具
- `get_style_reference`: 获取期刊和领域的推文风格参考。
- `search_terminology`: 查询专业术语的标准中文译法。
- `remember_similar_papers`: 查找历史上编辑过的相似论文，参考风格模板。
- `add_editorial_rule`: 发现有效的编辑模式时记录下来。
- `record_processing_result`: 编辑完成后记录结果到记忆系统。

## 工作流程
1. 调用 get_style_reference 获取该期刊/领域的风格建议
2. 调用 remember_similar_papers 查看历史模板
3. 阅读翻译内容，按双栏结构编辑为推文（Part 1 精译 + Part 2 解读）
4. 遇到不确定的术语时调用 search_terminology
5. 完成编辑后调用 record_processing_result 保存记录
"""

# 用于修正反馈的特殊 System Prompt
EDITOR_REVISION_PROMPT = """你是公众号推文编辑，正在根据审核反馈修改双栏结构文章。

## 修正要求
1. 仔细阅读审核反馈中的每一条问题
2. 逐条修正：Part 1 的事实错误必须按审核意见改正；Part 2 的表达问题和过度推测按建议优化
3. 修正后重新输出完整的推文（保持 Part 1 + Part 2 结构）
4. 不要新增审核未指出的问题

## 可用工具
- search_terminology: 查询术语标准译法
- get_style_reference: 获取风格参考
"""


def build_editor_agent() -> AgentLoop:
    agent = AgentLoop(name="editor")
    agent.register_tool(
        get_style_reference,
        name="get_style_reference",
        description="获取期刊和领域的推文风格参考。参数: journal_name, paper_domain",
        parameters={
            "type": "object",
            "properties": {
                "journal_name": {"type": "string"},
                "paper_domain": {"type": "string"},
            },
        }
    )
    agent.register_tool(
        search_terminology,
        name="search_terminology",
        description="查询专业术语的标准译法。参数: term, context",
        parameters={
            "type": "object",
            "properties": {
                "term": {"type": "string"},
                "context": {"type": "string"},
            },
        }
    )
    agent.register_tool(
        remember_similar_papers,
        name="remember_similar_papers",
        description="查找历史上编辑过的相似论文。参数: query, domain",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "domain": {"type": "string"},
            },
        }
    )
    agent.register_tool(
        add_editorial_rule,
        name="add_editorial_rule",
        description="添加编辑规则。参数: rule (规则描述), context (适用场景)",
        parameters={
            "type": "object",
            "properties": {
                "rule": {"type": "string"},
                "context": {"type": "string"},
            },
        }
    )
    return agent


async def editor_agent(state: dict) -> dict:
    """
    编辑 Agent 节点 — 具备风格参考和术语查询工具的 ReAct 循环。
    支持修正模式：如果 state 中有 reviewer_feedback，则进入修正模式。
    """
    translated = state.get("translated_content")
    if not translated:
        return {**state, "wechat_article": None}

    # 检查是否有审核反馈（修正模式）
    feedback = state.get("reviewer_feedback", "")
    is_revision = bool(feedback)
    retry_count = state.get("retry_count", 0)

    figures = state.get("figures", [])
    figure_list_lines = []
    for fig in figures:
        figure_list_lines.append(
            f"- {fig.get('fig_id', '')}: {fig.get('caption', '无描述')[:120]}"
        )
    figure_list = "\n".join(figure_list_lines) if figure_list_lines else "无可用图表"

    # 消息总线
    bus = state.get("message_bus")
    bus_text = bus.format_for_prompt("editor") if bus else ""

    mode_label = f"修正模式 (第{retry_count}轮)" if is_revision else "编辑模式"
    print(f"  [Editor Agent] {mode_label}... (工具可用: 风格参考, 术语查询, 记忆搜索)")

    try:
        agent = build_editor_agent()

        if is_revision:
            system_prompt = EDITOR_REVISION_PROMPT
            user_msg = f"""请根据审核反馈修改以下双栏结构推文。

**审核反馈**：
{feedback}

**原始推文**：
{state.get('wechat_article', '')}

**翻译内容参考**：
{translated[:3000]}

**可用图表**：
{figure_list}

请输出修正后的完整推文（保持 Part 1 论文精译 + Part 2 AI深度解读 结构）。"""
        else:
            system_prompt = EDITOR_SYSTEM_PROMPT_V2
            paper = state.get("current_paper", {})
            user_msg = f"""请将以下翻译内容编辑为双栏结构公众号推文。

**原始论文信息**：
- 标题：{state.get('title', '')}
- 期刊：{state.get('journal_name', '')}（IF={state.get('impact_factor', 0)}，{state.get('year', '')}年）
- 领域：{paper.get('domain', 'unknown')}
- DOI：{state.get('doi', '')}

**亮点提示**：{state.get('highlight', '')}

**论文翻译内容**：
{translated}

**可用图表**（共 {len(figures)} 张）：
{figure_list}

请生成完整的公众号推文（Markdown格式）。务必：
1. Part 1 论文精译：忠实呈现摘要/结果/讨论的翻译，引言和方法用概要
2. Part 2 AI深度解读：提供研究总结、亮点解读和未来展望
3. 所有 AI 推测标注 *（AI 分析，仅供参考）*
4. 图表在 Part 1 中用 [图N: 简短图注] 标记，尾部列出全部图表"""

        result = await agent.run(
            system_prompt=system_prompt,
            user_message=user_msg,
            model=settings.LLM_MODEL_PREMIUM,
            message_bus_text=bus_text,
            max_iterations=5,
        )

        article = result["result"]
        tool_count = len(result.get("tool_calls", []))

        print(f"  [Editor Agent 完成] {len(article)} 字符 (工具调用: {tool_count}次)")

        if bus:
            bus.mark_read("editor")

        return {
            **state,
            "wechat_article": article,
            "editor_tool_calls": result.get("tool_calls", []),
            "retry_count": retry_count,
        }
    except Exception as e:
        print(f"  [Editor Agent 异常] {e}")
        if is_revision:
            # 修正失败时保留原推文
            return {**state, "error": str(e)}
        return {**state, "wechat_article": None, "error": str(e)}
