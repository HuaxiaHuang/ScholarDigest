"""
Agent 间消息总线 — 实现多 Agent 之间的异步消息传递

例子:
  translator → editor: "方法学部分术语密集，请重点解释"
  editor → reviewer: "第3段我用了简化表达，请检查是否丢失关键信息"
  reviewer → editor: "第3段数据翻译有歧义，原文p<0.01意为..., 请修正"
  reviewer → translator: "Fig.2的图注翻译需要确认"
"""

from datetime import datetime
from typing import Optional


class AgentMessage:
    """单条 Agent 间消息"""

    def __init__(self, from_agent: str, to_agent: str,
                 content: str, msg_type: str = "info",
                 priority: int = 0, metadata: dict = None):
        self.from_agent = from_agent
        self.to_agent = to_agent
        self.content = content
        self.msg_type = msg_type       # info / request / feedback / correction / alert
        self.priority = priority       # 0=普通, 1=重要, 2=紧急
        self.timestamp = datetime.now().isoformat()
        self.metadata = metadata or {}
        self.read = False

    def to_dict(self) -> dict:
        return {
            "from": self.from_agent,
            "to": self.to_agent,
            "content": self.content,
            "type": self.msg_type,
            "priority": self.priority,
            "timestamp": self.timestamp,
            "metadata": self.metadata,
            "read": self.read,
        }


class AgentMessageBus:
    """
    消息总线 — 管理 Agent 间的所有消息。

    用法:
      bus = AgentMessageBus()
      bus.send("translator", "editor", "这篇文章方法学部分很复杂，请多花笔墨解释")
      msgs = bus.get_for("editor")  # editor 读取发给自己的消息
      bus.mark_read("editor")       # editor 标记已读
      history = bus.get_conversation("translator", "editor")  # 查看对话历史
    """

    def __init__(self):
        self.messages: list[AgentMessage] = []
        self._conversation_id: int = 0

    def send(self, from_agent: str, to_agent: str,
             content: str, msg_type: str = "info",
             priority: int = 0, metadata: dict = None) -> AgentMessage:
        """发送消息"""
        msg = AgentMessage(
            from_agent=from_agent,
            to_agent=to_agent,
            content=content,
            msg_type=msg_type,
            priority=priority,
            metadata=metadata,
        )
        self.messages.append(msg)
        self._conversation_id += 1
        return msg

    def get_for(self, agent_name: str, include_read: bool = False) -> list[dict]:
        """获取发给指定 Agent 的所有消息"""
        result = []
        for msg in self.messages:
            if msg.to_agent == agent_name:
                if include_read or not msg.read:
                    result.append(msg.to_dict())
        return sorted(result, key=lambda m: m["priority"], reverse=True)

    def get_unread(self, agent_name: str) -> list[dict]:
        """获取未读消息"""
        return self.get_for(agent_name, include_read=False)

    def get_conversation(self, agent_a: str, agent_b: str) -> list[dict]:
        """获取两个 Agent 之间的完整对话"""
        result = []
        for msg in self.messages:
            if (msg.from_agent == agent_a and msg.to_agent == agent_b) or \
               (msg.from_agent == agent_b and msg.to_agent == agent_a):
                result.append(msg.to_dict())
        return sorted(result, key=lambda m: m["timestamp"])

    def mark_read(self, agent_name: str):
        """标记发给某 Agent 的所有消息为已读"""
        for msg in self.messages:
            if msg.to_agent == agent_name:
                msg.read = True

    def clear(self, agent_name: str = None):
        """清除消息"""
        if agent_name:
            self.messages = [m for m in self.messages if m.to_agent != agent_name]
        else:
            self.messages = []

    def format_for_prompt(self, agent_name: str, max_messages: int = 5) -> str:
        """
        将发给某 Agent 的消息格式化为 Prompt 可用的文本块。
        用于注入到 Agent 的 System Prompt 或 User Message 中。
        """
        msgs = self.get_unread(agent_name)[:max_messages]
        if not msgs:
            return ""

        lines = ["\n--- 来自其他 Agent 的消息 ---"]
        for m in msgs:
            prefix = {"correction": "🔧 修正意见", "feedback": "📝 反馈",
                      "request": "📋 请求", "info": "ℹ️ 信息", "alert": "⚠️ 提醒"}
            tag = prefix.get(m["type"], "💬")
            lines.append(f"[{tag} | 来自: {m['from']}] {m['content']}")
        lines.append("--- 消息结束 ---\n")
        return "\n".join(lines)

    def stats(self) -> dict:
        senders = {}
        receivers = {}
        types = {}
        for m in self.messages:
            senders[m.from_agent] = senders.get(m.from_agent, 0) + 1
            receivers[m.to_agent] = receivers.get(m.to_agent, 0) + 1
            types[m.msg_type] = types.get(m.msg_type, 0) + 1
        return {
            "total_messages": len(self.messages),
            "by_sender": senders,
            "by_receiver": receivers,
            "by_type": types,
        }
