# ScholarDigest

**基于 LangGraph 的多 Agent 协同论文推文自动生成系统**

ScholarDigest 是一款自动化工具，将最新学术论文转化为适合微信公众号发布的专业推文。它从 Sci_RAG 知识库中获取文献，经过多 Agent 协同筛选、翻译、编辑与审核，最终输出结构化的 Markdown 推文，帮助研究者高效获取前沿科研动态。

---

## 核心特性

- **多 Agent 协同架构** — 基于 LangGraph StateGraph 的 7 节点流水线，每个 Agent 具备 ReAct 循环与工具调用能力
- **双栏推文输出** — Part 1 论文精译（忠实呈现原文） + Part 2 AI 深度解读（亮点分析与未来展望）
- **多源元数据融合** — Crossref → Web of Science → 本地期刊库，三级补全论文期刊、影响因子、被引次数
- **三层持久记忆** — Working（消息总线）、Episodic（历史处理记录）、Semantic（术语库、期刊风格、编辑规则），跨运行积累经验
- **Agent 间消息总线** — Reviewer 发现错误后可直接向 Editor 发送修正指令，形成审查—修正回环
- **持续监控模式** — `--watch` 启动后定期轮询 Sci_RAG，发现新文献自动处理
- **Qdrant 深度标记** — 处理完成后自动向 Sci_RAG 的 Qdrant 写入 `deep_research` 标记，避免重复处理

---

## 整体架构

```
Sci_RAG API / PostgreSQL / Qdrant
          │
          ▼
    ┌──────────┐
    │  Scanner  │  ← 获取论文队列（去重）
    └────┬─────┘
         │
    ┌────▼─────┐
    │ Screener  │  ← 期刊 IF / 年份 / 领域顶刊 筛选
    └────┬─────┘
         │
    ┌────▼──────┐
    │ Assessor  │  ← Agent: 引用查询 + 记忆搜索 → 价值判断
    └────┬──────┘
         │
    ┌────▼───────┐
    │ Translator │  ← Agent: 术语查询 + 全文翻译
    └────┬───────┘
         │
    ┌────▼──────────┐
    │ Figure Extract│  ← Python: 从 PDF 提取图表
    └────┬──────────┘
         │
    ┌────▼──────┐
    │  Editor   │  ← Agent: 风格参考 + 双栏编辑  ◄──────────┐
    └────┬──────┘                                          │
         │                                                 │
    ┌────▼──────┐      ┌──────────────┐                    │
    │ Reviewer  │ ────►│ Message Bus  │────────────────────┘
    └────┬──────┘      └──────────────┘   (未通过 → 退回修正)
         │
    ┌────▼──────┐
    │   Save    │  ← 保存推文 + 标记 Qdrant + 记录记忆
    └────┬──────┘
         │
    ┌────▼──────────┐
    │ Cross Reference│  ← 多论文关联检测
    └───────────────┘
```

每条论文最多经过 **N 轮（可配）Reviewer → Editor 修正回环**，确保推文事实准确、表达专业。

---

## 快速开始

### 环境要求

- Python 3.10+
- 可访问的 Sci_RAG 实例（PostgreSQL + Qdrant）
- LLM API Key（支持 OpenAI 兼容接口，如 DeepSeek、Qwen）

### 安装

```bash
git clone https://github.com/HuaxiaHuang/ScholarDigest.git
cd ScholarDigest
pip install -r requirements.txt
```

### 配置

复制环境变量模板并填写实际值：

```bash
cp .env.example .env
```

核心配置项：

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `LLM_API_KEY` | 基础模型 API Key（评估/摘要） | 必填 |
| `LLM_API_KEY_PREMIUM` | 高级模型 API Key（翻译/编辑/审核） | 必填 |
| `LLM_MODEL` | 基础模型名称 | `qwen-plus` |
| `LLM_MODEL_PREMIUM` | 高级模型名称 | `deepseek-v4-pro` |
| `MIN_IMPACT_FACTOR` | 最低影响因子筛选阈值 | `10.0` |
| `MAX_PAPER_AGE_YEARS` | 论文最大年数（距今年限） | `2` |
| `POSTGRES_URL` | Sci_RAG PostgreSQL 连接串 | — |
| `QDRANT_HOST` / `QDRANT_PORT` | Sci_RAG Qdrant 地址 | `localhost:6333` |

### 运行

```bash
# 单次运行：扫描 → 筛选 → 生成
python main.py

# 仅处理指定领域
python main.py --domain microbiology

# 最多处理 3 篇论文
python main.py --limit 3

# 仅扫描筛选，不实际生成（调试用）
python main.py --dry-run

# 禁用记忆系统
python main.py --no-memory

# 最多修正 3 轮（Reviewer → Editor）
python main.py --max-retries 3

# 持续监控模式（每 15 分钟轮询一次 Sci_RAG）
python main.py --watch --interval 15
```

---

## 工作流详解

### 1. Scanner — 论文发现
从 Sci_RAG API 获取 `status=completed` 的论文列表，自动去重已处理记录。API 不可达时自动回退到本地文件扫描。

### 2. Screener — 多源筛选
解析 MD 头文件获取元数据，通过三级融合（本地期刊库 → Crossref API → WoS API → PDF 首页兜底）补全期刊名、IF、被引次数。筛选条件：影响因子 ≥ `MIN_IMPACT_FACTOR`，发表年份在 `MAX_PAPER_AGE_YEARS` 年内，且属于领域顶刊。

### 3. Assessor Agent — 价值评估
ReAct Agent，可调用 `fetch_citation_info`（Semantic Scholar + Qdrant 交叉验证）、`remember_similar_papers`（历史记录去重），输出 JSON 判断（推荐/不推荐 + 亮点 + 理由）。

### 4. Translator Agent — 专业翻译
ReAct Agent，可调用 `search_terminology`（术语库查询）、`remember_similar_papers`（参考历史翻译）、`save_terminology_batch`（保存新术语）。自动裁剪参考文献和致谢，翻译正文核心内容。

### 5. Figure Extractor — 图表提取
从 PDF 原文提取嵌入图片和页面渲染，按 `Figure N` 命名，存储到 `output/<标题>/Figure/`。

### 6. Editor Agent — 推文编辑
ReAct Agent，可调用 `get_style_reference`（期刊/领域风格）、`search_terminology`、`add_editorial_rule`（积累编辑经验）。将翻译内容编辑为双栏结构 Markdown 推文。支持接收 Reviewer 修正反馈进入**修正模式**。

### 7. Reviewer Agent — 质量审核
ReAct Agent，可调用 `search_terminology`（术语验证）、`fetch_citation_info`（事实核查）。从准确性与完整性（Part 1）和合理性与 AI 标注（Part 2）两个维度审核。发现 critical 级别问题时，通过 **Message Bus** 向 Editor 发送修正指令，触发重新编辑。

### 8. Cross Reference — 关联检测
所有论文处理完成后，检测同领域/同期刊/同年度的论文对，在推文末尾注入相关阅读推荐，并更新语义记忆。

---

## 项目结构

```
ScholarDigest/
├── main.py                 # 入口：CLI 参数解析 + 运行控制
├── config.py               # 配置中心（pydantic-settings）
├── graph.py                # LangGraph 工作流定义 + 条件路由
├── requirements.txt        # Python 依赖
├── .env.example            # 环境变量模板
│
├── agents/                 # Multi-Agent 实现
│   ├── base_agent.py       # ReAct Agent 循环基类（工具调用 + 消息总线注入）
│   ├── assessor_agent.py   # 评估 Agent：引用查询 + 记忆搜索
│   ├── translator_agent.py # 翻译 Agent：术语查询 + 全文翻译
│   ├── editor_agent.py     # 编辑 Agent：风格参考 + 双栏推文生成
│   └── reviewer_agent.py   # 审核 Agent：事实核查 + 修正反馈
│
├── nodes/                  # 工作流节点
│   ├── scanner.py          # 论文扫描：Sci_RAG API / 本地文件
│   ├── screener.py         # 论文筛选：IF / 年份 / 领域顶刊
│   └── figure_extractor.py # 图表提取：PDF → PNG
│
├── tools/                  # Agent 可调用工具
│   ├── llm_client.py       # LLM 客户端（双渠道 OpenAI 兼容）
│   ├── search_tools.py     # 术语查询 / 引用查询 / 风格参考 / S2 API
│   ├── crossref_tools.py   # Crossref API：DOI 解析 + 标题检索
│   ├── wos_tools.py        # Web of Science API：IF + 被引次数
│   ├── journal_db.py       # 本地期刊库查询
│   ├── file_utils.py       # 文件 I/O + MD 解析 + PDF 工具
│   ├── pdf_utils.py        # PDF 图表提取 + 页面渲染
│   ├── qdrant_utils.py     # Qdrant 深度研究标记 + 去重记录
│   └── memory_tools.py     # 记忆系统 Agent 工具
│
├── memory/                 # 三层记忆系统
│   ├── message_bus.py      # Agent 间消息总线（异步通信）
│   ├── vector_store.py     # 情景记忆（历史处理记录持久化）
│   └── semantic_memory.py  # 语义记忆（术语库 + 期刊风格 + 编辑规则）
│
├── prompts/                # Agent System Prompt
│   ├── assessor.py         # 评估 Agent 提示词
│   ├── translator.py       # 翻译 Agent 提示词
│   ├── editor.py           # 编辑 Agent 提示词
│   └── reviewer.py         # 审核 Agent 提示词
│
├── data/                   # 数据文件（手动编辑，无需改代码）
│   ├── journal_db.json          # 期刊数据库（名称 + IF + tier）
│   ├── domain_top_journals.json # 各领域顶刊列表
│   ├── domains.json             # 领域配置
│   └── processed_papers.json    # 已处理论文记录（去重）
│
└── output/                 # 推文输出目录
    └── <期刊>_<年份>_<领域>_<作者>.md
```

---

## 外部 API 集成

| API | 用途 | 是否需要 Key |
|-----|------|:---:|
| [Semantic Scholar](https://api.semanticscholar.org/) | 引用量、元数据查询 | 否（公开端点 1s 限速），有 Key 可高频 |
| [Crossref](https://api.crossref.org/) | DOI 解析、期刊/作者查询 | 否（需提供邮箱） |
| [Web of Science](https://developer.clarivate.com/apis/wos) | 被引次数、JCR 影响因子 | 是 |
| [OpenAlex](https://openalex.org/) | 开放学术数据 | 否 |

---

## 依赖

- **[LangGraph](https://github.com/langchain-ai/langgraph)** — 有状态多 Agent 工作流编排
- **[OpenAI SDK](https://github.com/openai/openai-python)** — 统一 LLM 调用接口
- **[Qdrant Client](https://github.com/qdrant/qdrant-client)** — 向量数据库连接
- **[PyMuPDF](https://github.com/pymupdf/PyMuPDF)** — PDF 解析与图表提取
- **[Pydantic Settings](https://github.com/pydantic/pydantic-settings)** — 配置管理
