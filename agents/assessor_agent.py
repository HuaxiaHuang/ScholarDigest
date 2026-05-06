"""
评估 Agent — 带工具调用的论文价值判断
工具: 引用查询、相似论文记忆查询
"""
from config import settings
from agents.base_agent import AgentLoop
from tools.search_tools import fetch_citation_info
from tools.memory_tools import remember_similar_papers
from prompts.assessor import ASSESSOR_SYSTEM_PROMPT


ASSESSOR_SYSTEM_PROMPT_V2 = ASSESSOR_SYSTEM_PROMPT + """

## 可用工具
你可以使用以下工具来辅助判断：
- `fetch_citation_info`: 查询论文引用量、元数据，并交叉验证 Sci_RAG 本地知识库是否已索引该论文
- `remember_similar_papers`: 查找历史上处理过的相似论文，避免重复推荐

## 工作流程
1. 先阅读标题和摘要，形成初步判断
2. 如果需要，调用 fetch_citation_info 查询引用数据 + Qdrant 本地索引状态
3. 如果需要，调用 remember_similar_papers 查看是否有重复
4. 给出最终的 JSON 判断结果

注意：工具调用是可选的——如果摘要已经足够判断，直接返回结果即可。
最终必须返回 JSON 格式的判断结果。
"""


def build_assessor_agent() -> AgentLoop:
    agent = AgentLoop(name="assessor")

    # 注册工具
    agent.register_tool(
        fetch_citation_info,
        name="fetch_citation_info",
        description="查询论文的引用量、元数据，并交叉验证 Sci_RAG 本地知识库是否已索引。参数: doi (可选) 或 title (可选)",
        parameters={
            "type": "object",
            "properties": {
                "doi": {"type": "string", "description": "论文 DOI"},
                "title": {"type": "string", "description": "论文标题"},
            },
        }
    )
    agent.register_tool(
        remember_similar_papers,
        name="remember_similar_papers",
        description="查找历史上处理过的相似论文。参数: query (论文主题关键词), domain (领域)",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词"},
                "domain": {"type": "string", "description": "领域"},
                "top_k": {"type": "integer", "description": "返回数量"},
            },
        }
    )
    return agent


async def assessor_agent(state: dict) -> dict:
    """
    评估 Agent 节点 — 具备 ReAct 工具调用循环。
    """
    if not state.get("screening_passed"):
        return {**state, "assess_passed": False, "assess_result": None}

    title = state.get("title", "")
    abstract = state.get("abstract", "")
    if len(abstract) < 100:
        return {**state, "assess_passed": False, "assess_result": {"reason": "摘要过短"}}

    print(f"  [Assessor Agent] 评估中... (工具可用: 引用查询, 记忆搜索)")

    try:
        agent = build_assessor_agent()

        user_msg = f"""请评估以下论文是否值得制作公众号推文。

**期刊**：{state.get('journal_name', 'Unknown')}（IF={state.get('impact_factor', 0)}）
**年份**：{state.get('year', '?')}
**DOI**：{state.get('doi', '')}
**标题**：{title}
**摘要**：
{abstract[:2000]}"""

        result = await agent.run(
            system_prompt=ASSESSOR_SYSTEM_PROMPT_V2,
            user_message=user_msg,
            model=settings.LLM_MODEL,
            max_iterations=3,
        )

        # 解析 JSON 结果
        import json
        response_text = result["result"]
        # 尝试提取 JSON
        json_start = response_text.find("{")
        json_end = response_text.rfind("}") + 1
        if json_start >= 0 and json_end > json_start:
            assess_data = json.loads(response_text[json_start:json_end])
        else:
            assess_data = {"recommend": False, "reason": "无法解析评估结果"}

        recommend = assess_data.get("recommend", False)
        tool_count = len(result.get("tool_calls", []))

        status = "✓ 推荐" if recommend else "✗ 不推荐"
        print(f"  [{status}] {assess_data.get('reason', '')[:80]} (工具调用: {tool_count}次)")

        return {
            **state,
            "assess_passed": recommend,
            "assess_result": assess_data,
            "highlight": assess_data.get("highlight", ""),
            "assess_tool_calls": result.get("tool_calls", []),
        }
    except Exception as e:
        print(f"  [Assessor Agent 异常] {e}")
        return {**state, "assess_passed": False, "assess_result": {"reason": f"评估异常: {e}"}}
