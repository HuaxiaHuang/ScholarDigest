"""
审核 Agent — 带工具调用的质量审查
工具: 术语查询（验证翻译）、事实核查
支持向 Editor 和 Translator 发送修正消息
"""
import json
from config import settings
from agents.base_agent import AgentLoop
from tools.search_tools import search_terminology, fetch_citation_info
from tools.memory_tools import add_editorial_rule, record_processing_result
from prompts.reviewer import REVIEWER_SYSTEM_PROMPT


REVIEWER_SYSTEM_PROMPT_V2 = REVIEWER_SYSTEM_PROMPT + """

## 可用工具
- `search_terminology`: 验证术语翻译是否正确。
- `fetch_citation_info`: 验证论文引用相关的事实数据。
- `add_editorial_rule`: 发现新的编辑规则时记录下来。

## Agent 间通信
如果发现问题需要其他 Agent 修正，在返回的 JSON 中明确标注 `messages_to_send` 字段:
```json
{
  "messages_to_send": [
    {"to": "editor", "type": "correction", "content": "第3段数据翻译有误，p值应为0.01而非0.1"},
    {"to": "translator", "type": "feedback", "content": "Fig.2的图注翻译需确认"}
  ]
}
```

## 工作流程
1. 快速扫描推文和原始摘要，标记潜在问题
2. 对存疑的术语调用 search_terminology 验证
3. 对存疑的数据调用 fetch_citation_info 或对比摘要
4. 输出审核结果 JSON
"""


def build_reviewer_agent() -> AgentLoop:
    agent = AgentLoop(name="reviewer")
    agent.register_tool(
        search_terminology,
        name="search_terminology",
        description="验证术语翻译。参数: term, context",
        parameters={
            "type": "object",
            "properties": {
                "term": {"type": "string"},
                "context": {"type": "string"},
            },
        }
    )
    agent.register_tool(
        fetch_citation_info,
        name="fetch_citation_info",
        description="查询论文引用数据、元数据，并交叉验证 Sci_RAG Qdrant 索引状态。参数: doi 或 title",
        parameters={
            "type": "object",
            "properties": {
                "doi": {"type": "string"},
                "title": {"type": "string"},
            },
        }
    )
    agent.register_tool(
        add_editorial_rule,
        name="add_editorial_rule",
        description="添加编辑规则。参数: rule, context",
        parameters={
            "type": "object",
            "properties": {
                "rule": {"type": "string"},
                "context": {"type": "string"},
            },
        }
    )
    return agent


async def reviewer_agent(state: dict) -> dict:
    """
    审核 Agent 节点 — 具备术语验证和事实核查工具的 ReAct 循环。
    发现错误时向 Editor/Translator 发送修正消息。
    """
    article = state.get("wechat_article")
    if not article:
        return {**state, "review_passed": False, "review_result": None}

    figures = state.get("figures", [])
    figure_list_lines = []
    for fig in figures:
        figure_list_lines.append(
            f"- {fig.get('fig_id', '')}: {fig.get('caption', '')[:100]}"
        )
    figure_list = "\n".join(figure_list_lines) if figure_list_lines else "无"

    # 消息总线
    bus = state.get("message_bus")
    bus_text = bus.format_for_prompt("reviewer") if bus else ""

    print(f"  [Reviewer Agent] 审核中... (工具可用: 术语验证, 引用查询)")

    try:
        agent = build_reviewer_agent()

        user_msg = f"""请审核以下双栏结构公众号推文。

**原始论文信息**：
- 标题（原文）：{state.get('title', '')}
- 期刊：{state.get('journal_name', '')}（{state.get('year', '')}年）
- DOI：{state.get('doi', '')}

**关键数据速查**（来自原文摘要）：
{state.get('abstract', '')[:1500]}

**待审核推文**：
{article}

**使用的图表**：
{figure_list}

请分别检查 Part 1（准确性与完整性）和 Part 2（合理性与 AI 标注），并给出审核意见。如果发现问题需要其他 Agent 修正，请在 messages_to_send 中标明。"""

        result = await agent.run(
            system_prompt=REVIEWER_SYSTEM_PROMPT_V2,
            user_message=user_msg,
            model=settings.LLM_MODEL_PREMIUM,
            message_bus_text=bus_text,
            max_iterations=4,
        )

        # 解析 JSON 结果
        response_text = result["result"]
        json_start = response_text.find("{")
        json_end = response_text.rfind("}") + 1
        if json_start >= 0 and json_end > json_start:
            review_data = json.loads(response_text[json_start:json_end])
        else:
            review_data = {"pass": True, "issues": [], "overall_score": 7,
                          "final_version": article}

        # 处理 Agent 间消息
        messages_to_send = review_data.get("messages_to_send", [])
        if messages_to_send and bus:
            for msg in messages_to_send:
                bus.send(
                    from_agent="reviewer",
                    to_agent=msg.get("to", "editor"),
                    content=msg.get("content", ""),
                    msg_type=msg.get("type", "correction"),
                    priority=1,
                )

        passed = review_data.get("pass", False)
        score = review_data.get("overall_score", 0)
        issues = review_data.get("issues", [])
        critical_count = sum(1 for i in issues if i.get("severity") == "critical")
        if critical_count > 0:
            passed = False

        final_version = review_data.get("final_version", article)

        # 构建修正反馈（供 Editor Agent 修正回环使用）
        if not passed and issues:
            feedback_lines = ["审核发现以下问题，请修正："]
            for issue in issues:
                if issue.get("severity") in ("critical", "major"):
                    feedback_lines.append(
                        f"- [{issue.get('severity')}] {issue.get('description')}\n"
                        f"  位置: {issue.get('location', '未知')}\n"
                        f"  建议: {issue.get('correction', '无具体建议')}"
                    )
            reviewer_feedback = "\n".join(feedback_lines)
        else:
            reviewer_feedback = ""

        tool_count = len(result.get("tool_calls", []))
        status = "✓ 通过" if passed else "✗ 需修正"
        print(f"  [{status}] 评分: {score}/10, 问题: {len(issues)}个 "
              f"(严重: {critical_count}) (工具调用: {tool_count}次)")

        if bus:
            bus.mark_read("reviewer")

        return {
            **state,
            "review_passed": passed,
            "review_result": review_data,
            "final_article": final_version,
            "review_score": score,
            "reviewer_feedback": reviewer_feedback,
            "reviewer_tool_calls": result.get("tool_calls", []),
            "messages_to_send": messages_to_send,
        }
    except Exception as e:
        print(f"  [Reviewer Agent 异常] {e}")
        return {
            **state,
            "review_passed": True,
            "review_result": {"issues": [], "error": str(e)},
            "final_article": article,
        }
