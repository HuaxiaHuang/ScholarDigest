import os
from dotenv import load_dotenv
from openai import OpenAI

# 加载 .env 文件
load_dotenv()

# 获取配置
api_key = os.getenv("LLM_API_KEY_PREMIUM")
base_url = os.getenv("LLM_BASE_URL_PREMIUM")
model_name = os.getenv("LLM_MODEL_PREMIUM")

print(f"正在尝试连接...")
print(f"使用的 URL: {base_url}")
print(f"使用的模型: {model_name}")

try:
    # 初始化客户端
    client = OpenAI(
        api_key=api_key,
        base_url=base_url
    )
    
    # 发送一个极简的测试请求
    response = client.chat.completions.create(
        model=model_name,
        messages=[{"role": "user", "content": "你好，请回复'连接成功'。"}],
        max_tokens=20
    )
    
    print("\n✅ API 连通性测试通过！")
    print(f"大模型回复: {response.choices[0].message.content}")

except Exception as e:
    print("\n❌ 连接失败！真实的报错原因如下：")
    print(e)