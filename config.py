"""
ScholarDigest — 公众号论文推文自动生成系统
基于 LangGraph 的多Agent协同架构

配置中心：所有可调参数集中管理
支持 .env 环境变量覆盖
"""
import os
from pathlib import Path
from pydantic_settings import BaseSettings

PROJECT_ROOT = Path(__file__).parent


class Settings(BaseSettings):
    # ============================================================
    #  筛选标准 (Screening Criteria)
    #  决定哪些论文值得生成推文
    # ============================================================
    MIN_IMPACT_FACTOR: float = 10.0        # 最低影响因子阈值
    MAX_PAPER_AGE_YEARS: int = 2           # 最大论文年数（距今）
    MIN_PARSE_QUALITY: float = 0.5         # 最低解析质量分数
    DEFAULT_DOMAIN: str = ""               # 默认领域（空 = 处理所有领域）

    # ============================================================
    #  外部数据文件路径
    #  手动编辑 JSON 文件即可更新，无需改代码
    # ============================================================
    JOURNAL_DB_PATH: str = str(PROJECT_ROOT / "data" / "journal_db.json")
    DOMAIN_TOP_JOURNALS_PATH: str = str(PROJECT_ROOT / "data" / "domain_top_journals.json")
    DOMAINS_PATH: str = str(PROJECT_ROOT / "data" / "domains.json")
    PROCESSED_PAPERS_PATH: str = str(PROJECT_ROOT / "data" / "processed_papers.json")

    # ============================================================
    #  LLM 配置
    #  渠道 A：基础模型 (评估/摘要)
    #  渠道 B：高级模型 (翻译/编辑/审核)
    # ============================================================
    LLM_BASE_URL: str = ""
    LLM_API_KEY: str = ""
    LLM_MODEL: str = ""
    LLM_TEMPERATURE: float = 0.2

    LLM_BASE_URL_PREMIUM: str = ""
    LLM_API_KEY_PREMIUM: str = ""
    LLM_MODEL_PREMIUM: str = ""
    LLM_TEMPERATURE_PREMIUM: float = 0.5

    # ============================================================
    #  数据库配置
    # ============================================================
    # Sci_RAG PostgreSQL（读论文元数据）
    POSTGRES_URL: str = "postgresql+asyncpg://sci_rag:sci_rag_pass@localhost:5432/sci_rag_db"
    # Sci_RAG Qdrant（写深度研究标记）
    QDRANT_HOST: str = "localhost"
    QDRANT_PORT: int = 6333

    # ============================================================
    #  路径配置
    # ============================================================
    SCI_RAG_ROOT: str = r"E:\WorkBuddy\Sci_RAG"
    DATA_RAW_DIR: str = r"E:\WorkBuddy\Sci_RAG\data\raw"
    OUTPUT_DIR: str = str(PROJECT_ROOT / "output")

    # ============================================================
    #  记忆系统
    # ============================================================
    MEMORY_DIR: str = str(PROJECT_ROOT / "data" / "memory")
    SEMANTIC_MEMORY_PATH: str = str(PROJECT_ROOT / "data" / "memory" / "semantic_memory.json")
    EPISODIC_RECORDS_PATH: str = str(PROJECT_ROOT / "data" / "memory" / "episodic_records.jsonl")

    # ============================================================
    #  处理配置
    # ============================================================
    MAX_PAPERS_PER_RUN: int = 10           # 每次运行最多处理论文数
    MAX_MD_CHARS: int = 30000              # MD内容最大字符数
    FIGURE_MAX_COUNT: int = 6              # 最多提取图表数
    ARTICLE_MAX_CHARS: int = 12000         # 推文最大字符数

    # ============================================================
    #  Agent 配置
    # ============================================================
    MAX_RETRY_LOOPS: int = 2               # Reviewer→Editor 最大修正轮数
    AGENT_MAX_TOOL_CALLS: int = 5          # 单次 Agent 循环最多工具调用次数
    ENABLE_CROSS_REFERENCE: bool = True    # 启用多论文交叉引用
    CROSS_REFERENCE_THRESHOLD: float = 0.3 # 交叉引用相似度阈值

    # ============================================================
    #  记忆配置
    # ============================================================
    EPISODIC_MEMORY_ENABLED: bool = True
    SEMANTIC_MEMORY_ENABLED: bool = True
    MEMORY_SEARCH_TOP_K: int = 3

    # ============================================================
    #  外部 API 配置
    # ============================================================
    # Crossref（免费，无需 Key，但需提供邮箱用于礼貌请求）
    CROSSREF_EMAIL: str = ""
    # Semantic Scholar（双轨制：API Key 优先，否则公开端点限速1s/次）
    SEMANTIC_SCHOLAR_API_KEY: str = ""
    # OpenAlex
    OPENALEX_ENABLED: bool = True
    OPENALEX_EMAIL: str = ""
    # Web of Science（查询被引次数 + 期刊 JCR IF，未配置则跳过）
    WOS_API_KEY: str = ""

    # ============================================================
    #  监控模式 (--watch)
    # ============================================================
    WATCH_INTERVAL_MINUTES: int = 30       # 监控模式下轮询间隔（分钟）

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()

# 确保必要目录存在
os.makedirs(settings.OUTPUT_DIR, exist_ok=True)
os.makedirs(settings.MEMORY_DIR, exist_ok=True)
if not os.path.exists(settings.EPISODIC_RECORDS_PATH):
    with open(settings.EPISODIC_RECORDS_PATH, 'w', encoding='utf-8') as f:
        pass

# 确保处理记录文件存在
processed_path = Path(settings.PROCESSED_PAPERS_PATH)
if not processed_path.exists():
    import json
    processed_path.write_text(
        json.dumps({"processed_dois": [], "processed_paper_ids": [], "last_scan_time": None},
                   indent=2, ensure_ascii=False),
        encoding='utf-8'
    )
