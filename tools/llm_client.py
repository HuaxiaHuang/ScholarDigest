"""
LLM 客户端 — 统一的 OpenAI 兼容接口，支持双渠道
"""
from openai import AsyncOpenAI
from config import settings

_client: AsyncOpenAI | None = None
_client_premium: AsyncOpenAI | None = None


def get_llm_client(premium: bool = False) -> AsyncOpenAI:
    """获取 LLM 客户端。premium=True 时使用高级模型渠道。"""
    global _client, _client_premium

    if premium:
        if _client_premium is None:
            _client_premium = AsyncOpenAI(
                base_url=settings.LLM_BASE_URL_PREMIUM or settings.LLM_BASE_URL,
                api_key=settings.LLM_API_KEY_PREMIUM or settings.LLM_API_KEY,
            )
        return _client_premium

    if _client is None:
        _client = AsyncOpenAI(
            base_url=settings.LLM_BASE_URL,
            api_key=settings.LLM_API_KEY,
        )
    return _client


async def llm_chat(
    system_prompt: str,
    user_message: str,
    model: str = None,
    temperature: float = None,
    max_tokens: int = 4096,
    premium: bool = False,
) -> str:
    """封装 LLM 调用"""
    client = get_llm_client(premium=premium)
    response = await client.chat.completions.create(
        model=model or settings.LLM_MODEL,
        temperature=temperature if temperature is not None else settings.LLM_TEMPERATURE,
        max_tokens=max_tokens,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
    )
    return response.choices[0].message.content


async def llm_chat_json(
    system_prompt: str,
    user_message: str,
    model: str = None,
    temperature: float = 0.0,
    premium: bool = False,
) -> dict:
    """封装 LLM JSON 模式调用"""
    client = get_llm_client(premium=premium)
    response = await client.chat.completions.create(
        model=model or settings.LLM_MODEL,
        temperature=temperature,
        max_tokens=2048,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
    )
    import json
    return json.loads(response.choices[0].message.content)
