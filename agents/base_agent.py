"""
Agent 基类 — ReAct 循环 + 工具调用 + 消息总线集成
"""
import json
from typing import Callable
from config import settings
from tools.llm_client import get_llm_client


class AgentLoop:
    """
    轻量级 ReAct Agent 循环。

    每个 Agent 在 LangGraph 节点中运行这个循环:
      1. LLM 接收 system_prompt + user_message + 工具列表
      2. LLM 决定: 回答 OR 调用工具
      3. 如果调用工具 → 执行工具 → 观察结果 → 回到步骤2
      4. 如果回答 → 返回最终结果

    与完整 LangGraph ToolNode 的区别:
      - 更轻量，不依赖 langgraph.prebuilt
      - 直接在 StateGraph 节点中使用
      - 支持消息总线注入
    """

    def __init__(self, name: str, tools: list[dict] = None):
        self.name = name
        self.tools = tools or []
        self.tool_fns: dict[str, Callable] = {}
        self.max_iterations = settings.AGENT_MAX_TOOL_CALLS

    def register_tool(self, fn: Callable, name: str = None,
                      description: str = None, parameters: dict = None):
        """注册一个工具函数"""
        tool_name = name or fn.__name__
        self.tool_fns[tool_name] = fn
        self.tools.append({
            "type": "function",
            "function": {
                "name": tool_name,
                "description": description or fn.__doc__ or "",
                "parameters": parameters or {"type": "object", "properties": {}, "required": []},
            }
        })

    async def run(self, system_prompt: str, user_message: str,
                  model: str = None, message_bus_text: str = "",
                  max_iterations: int = None) -> dict:
        """
        执行 ReAct 循环。

        返回: {"result": "最终文本结果", "tool_calls": [...], "iterations": N}
        """
        max_iter = max_iterations or self.max_iterations
        is_premium = (model == settings.LLM_MODEL_PREMIUM)
        client = get_llm_client(premium=is_premium)

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]

        # 注入消息总线的消息
        if message_bus_text:
            messages.insert(1, {"role": "system", "content": message_bus_text})

        tool_call_log = []

        for iteration in range(max_iter):
            response = await client.chat.completions.create(
                model=model or settings.LLM_MODEL_PREMIUM,
                temperature=settings.LLM_TEMPERATURE,
                messages=messages,
                tools=self.tools if self.tools else None,
                tool_choice="auto" if self.tools else None,
                max_tokens=4096,
            )

            choice = response.choices[0]
            message = choice.message

            # 如果 LLM 决定直接回答（不调用工具）
            if message.content and not message.tool_calls:
                return {
                    "result": message.content,
                    "tool_calls": tool_call_log,
                    "iterations": iteration + 1,
                }

            # 如果 LLM 决定调用工具
            if message.tool_calls:
                # 将 assistant 消息加入对话
                assistant_msg = {
                    "role": "assistant",
                    "content": message.content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            }
                        }
                        for tc in message.tool_calls
                    ]
                }
                # DeepSeek thinking mode: reasoning_content 必须回传
                rc = getattr(message, "reasoning_content", None)
                if rc:
                    assistant_msg["reasoning_content"] = rc
                messages.append(assistant_msg)

                for tc in message.tool_calls:
                    tool_name = tc.function.name
                    try:
                        tool_args = json.loads(tc.function.arguments)
                    except json.JSONDecodeError:
                        tool_args = {}

                    tool_fn = self.tool_fns.get(tool_name)
                    if tool_fn:
                        try:
                            result = await tool_fn(**tool_args)
                            str_result = str(result)
                            MAX_RESULT_LEN = 2000
                            truncated_result = str_result[:MAX_RESULT_LEN] + ("..." if len(str_result) > MAX_RESULT_LEN else "")
                            tool_call_log.append({
                                "tool": tool_name,
                                "thought": message.content,
                                "args": tool_args,
                                "result": str(result)[:500],
                            })
                            final_tool_content = truncated_result
                        except Exception as e:
                            final_tool_content = f"Tool error [{tool_name}]: {e}"
                            tool_call_log.append({
                                "tool": tool_name,
                                "args": tool_args,
                                "error": str(e),
                            })
                    else:
                        final_tool_content = f"未找到工具: {tool_name}"

                    # 将工具结果加入对话
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": final_tool_content,
                    })

        # 超过最大迭代次数，强制要求 LLM 给出最终回答
        messages.append({
            "role": "user",
            "content": "请基于以上所有工具调用结果，给出你的最终回答。"
        })
        final_response = await client.chat.completions.create(
            model=model or settings.LLM_MODEL_PREMIUM,
            temperature=settings.LLM_TEMPERATURE,
            messages=messages,
            max_tokens=4096,
        )

        return {
            "result": final_response.choices[0].message.content,
            "tool_calls": tool_call_log,
            "iterations": max_iter,
            "forced_finish": True,
        }
