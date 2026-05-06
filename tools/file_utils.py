"""
文件操作与文本处理工具
"""
import re
import os
import shutil
from pathlib import Path
from datetime import datetime
from config import settings


def scan_md_files(data_raw_dir: str = None) -> list[dict]:
    """
    扫描 data/raw 目录，返回所有 MD 文件及其元数据。

    返回: [{"md_path": str, "pdf_path": str, "domain": str, "filename": str}, ...]
    """
    if data_raw_dir is None:
        data_raw_dir = settings.DATA_RAW_DIR

    raw_path = Path(data_raw_dir)
    if not raw_path.exists():
        print(f"[WARN] 数据目录不存在: {data_raw_dir}")
        return []

    papers = []
    for domain_dir in sorted(raw_path.iterdir()):
        if not domain_dir.is_dir():
            continue
        domain = domain_dir.name

        for md_file in domain_dir.glob("*.md"):
            pdf_file = md_file.with_suffix(".pdf")
            papers.append({
                "md_path": str(md_file),
                "pdf_path": str(pdf_file) if pdf_file.exists() else None,
                "domain": domain,
                "filename": md_file.name,
                "stem": md_file.stem,
            })

    return papers


# 明确不是期刊名的文本（会被 parse_md_header 过滤）
_JOURNAL_NAME_BLOCKLIST = [
    "open access", "supplementary materials", "supplementary material",
    "articles", "research article", "original research", "original paper",
    "review", "minireview", "mini review", "mini-review",
    "editorial", "letter to the editor", "commentary", "opinion",
    "erratum", "corrigendum", "retraction",
    "contents lists", "journal homepage", "graphical abstract",
    "highlights", "abstract", "keywords",
    # 月份（常被正则误匹配）
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
    # 常见城市/地点（常被正则误匹配为期刊名）
    "beijing", "shanghai", "london", "paris", "berlin", "tokyo",
    "new york", "boston", "chicago", "cambridge", "oxford",
    # 常见伪期刊
    "supplementary", "appendix", "supporting information",
    "this article", "accepted article", "early view", "ahead of print",
    "elsevier", "springer", "wiley", "taylor", "francis",
    "creative commons", "cc by", "open access article",
    "published online", "first published",
    "received:", "accepted:", "published:",
    # PDF 首页常见非期刊文本
    "received on", "received date", "accepted date", "accepted on",
    "published on", "publication date", "date of publication",
    "revised on", "revised date", "submitted on", "submitted date",
    # 误匹配的姓名模式（PDF 首页作者名常被正则误匹配）
    "unfried", "frank", "smith", "johnson",
]


def _is_valid_journal_name(name: str) -> bool:
    """检查提取的文本是否是有效的期刊名"""
    if not name or len(name) < 5:
        return False
    name_lower = name.lower().strip()
    # 全大写 + 短文本往往是期刊缩写，可以接受
    if name.upper() == name and len(name) < 30:
        return True
    # 检查是否在黑名单中
    for blocked in _JOURNAL_NAME_BLOCKLIST:
        if blocked in name_lower:
            return False
    # 必须以大写字母开头
    if not name[0].isupper():
        return False
    # 必须包含至少一个元音字母（排除纯缩写垃圾）
    if not re.search(r'[aeiou]', name_lower):
        return len(name) > 10  # 长文本可能没有元音，但也可能是期刊名
    return True


def parse_md_header(md_path: str) -> dict:
    """
    从 MD 文件的 HTML 注释头部提取期刊、年份、DOI 等信息。
    纯文本解析，不需要 LLM。

    返回: {"journal": str, "year": int, "doi": str, "title": str}
    """
    result = {"journal": "", "year": None, "doi": "", "title": ""}

    try:
        with open(md_path, "r", encoding="utf-8") as f:
            content = f.read(5000)
    except Exception:
        return result

    # ── 阶段 1: 从 HTML 注释提取期刊名和年份 ──
    comment_pattern = re.compile(r'<!--\s*(.+?)\s*-->')
    journal_year_pattern = re.compile(
        r'(?:<!--\s*)?([A-Z][A-Za-z\s&.\'-]+?)\s+'
        r'(\d{1,3})\s*\((\d{4})\)\s*(\d+)'
    )

    for comment in comment_pattern.finditer(content):
        text = comment.group(1).strip()
        if len(text) < 10 or "Contents lists" in text or "journal homepage" in text:
            continue
        if text.upper() == text and len(text) < 30:
            if not result["journal"]:
                result["journal"] = text.strip()

        match = journal_year_pattern.search(text)
        if match:
            candidate = match.group(1).strip()
            if _is_valid_journal_name(candidate):
                result["journal"] = candidate
                result["year"] = int(match.group(3))
                break

    # 简单回退模式
    if not result["journal"]:
        simple_match = re.search(
            r'<!--\s*(.+?)\s+\d+\s*\(\d{4}\)',
            content
        )
        if simple_match:
            candidate = simple_match.group(1).strip()
            if _is_valid_journal_name(candidate):
                result["journal"] = candidate

    # ── 阶段 1.5: 匹配 "Journal Name (Year) Volume:Pages" 引用行（非HTML注释）──
    if not result["journal"] or not _is_valid_journal_name(result["journal"]):
        cite_line = re.search(
            r'^([A-Z][A-Za-z\s&.\'-]{5,80})\s*\((\d{4})\)\s*\d{1,3}\s*[:,\-]\s*\d+',
            content, re.MULTILINE
        )
        if cite_line:
            candidate = cite_line.group(1).strip()
            if _is_valid_journal_name(candidate):
                result["journal"] = candidate
                result["year"] = int(cite_line.group(2))

    # ── 阶段 2: 全文搜索引用格式 "Author et al. (Year). Title. *Journal* Volume" ──
    if not result["journal"] or not _is_valid_journal_name(result["journal"]):
        cite_match = re.search(
            r'(?:\(\d{4}\)\.\s*|\.\s*\(?\d{4}\)?\.?\s*)'  # 年份
            r'(.+?)\s+\d{1,3}\s*[:,-]\s*\d+',            # 期刊名 + 卷:页
            content
        )
        if cite_match:
            candidate = cite_match.group(1).strip()
            # 去掉末尾的作者名杂质
            candidate = re.sub(r'\s*et\s+al\.?\s*$', '', candidate)
            if _is_valid_journal_name(candidate) and len(candidate) < 80:
                result["journal"] = candidate

    # ── 阶段 3: 搜索期刊 URL 模式 ──
    if not result["journal"] or not _is_valid_journal_name(result["journal"]):
        url_match = re.search(
            r'(?:www\.|onlinelibrary\.wiley\.com|link\.springer\.com|'
            r'sciencedirect\.com|academic\.oup\.com|nature\.com|pnas\.org)',
            content
        )
        # URL 存在但我们更依赖前面的提取，这里只做兜底检测
        # 不做具体的 URL→期刊名映射（太复杂），交给 PDF fallback

    # ── 阶段 4: 提取 DOI ──
    doi_match = re.search(r'(?:doi\.org/|DOI:?\s*)(10\.\d{4,}/[^\s<]+)', content, re.IGNORECASE)
    if doi_match:
        result["doi"] = doi_match.group(1).strip()

    # ── 阶段 5: 提取年份 ──
    if not result["year"]:
        year_match = re.search(r'\((\d{4})\)', content)
        if year_match:
            year = int(year_match.group(1))
            if 1990 <= year <= 2030:
                result["year"] = year

    # ── 阶段 6: 提取标题 ──
    title_match = re.search(r'^#\s+(.+?)$', content, re.MULTILINE)
    if title_match:
        result["title"] = title_match.group(1).strip()

    # 最终清理：如果提取的期刊名无效，清空
    if result["journal"] and not _is_valid_journal_name(result["journal"]):
        result["journal"] = ""

    return result


def extract_journal_from_pdf(pdf_path: str) -> dict:
    """
    用 PyMuPDF 读取 PDF 首页，尝试提取期刊名和标题。
    当 MD 头解析失败（IF=0）时作为 fallback。

    返回: {"journal": str, "year": int, "title": str}
    """
    result = {"journal": "", "year": None, "title": ""}
    if not pdf_path or not os.path.exists(pdf_path):
        return result

    try:
        import fitz
        doc = fitz.open(pdf_path)
        first_page_text = doc[0].get_text()[:3000]
        doc.close()
    except Exception:
        return result

    # 常见期刊首页模式
    patterns = [
        # "Published in Journal Name" 或 "Journal Name, Vol. X"
        r'(?:Published\s+(?:in|by)\s+)([A-Z][A-Za-z\s&.\'-]{5,60})',
        # 页眉期刊名缩写: "JOURNAL NAME (Year)"
        r'^([A-Z][A-Z\s]{4,40})\s+\(\d{4}\)',
        # 传统引用: "Journal Name Vol, Pages (Year)"
        r'([A-Z][A-Za-z\s&.\'-]{5,60}),?\s+(?:Vol\.?\s*)?\d{1,3}',
    ]

    for pattern in patterns:
        match = re.search(pattern, first_page_text, re.MULTILINE)
        if match:
            candidate = match.group(1).strip()
            if _is_valid_journal_name(candidate):
                result["journal"] = candidate
                break

    # 提取年份
    year_match = re.search(r'(?:©|Copyright|Published).*?(20\d{2})', first_page_text)
    if not year_match:
        year_match = re.search(r'\((\d{4})\)', first_page_text)
    if year_match:
        year = int(year_match.group(1))
        if 1990 <= year <= 2030:
            result["year"] = year

    # 提取标题：PDF 首页第一段大字体文本
    lines = [l.strip() for l in first_page_text.split('\n') if l.strip()]
    for line in lines:
        if len(line) > 30 and line[0].isupper():
            result["title"] = line[:200]
            break

    return result


def read_md_content(md_path: str, max_chars: int = None) -> str:
    """读取 MD 文件内容（限制最大字符数）"""
    if max_chars is None:
        max_chars = settings.MAX_MD_CHARS

    try:
        with open(md_path, "r", encoding="utf-8") as f:
            content = f.read(max_chars + 1000)
        if len(content) > max_chars:
            content = content[:max_chars] + "\n\n[... 内容过长，已截断 ...]"
        return content
    except Exception as e:
        return f"[读取失败: {e}]"


def sanitize_filename(title: str, max_len: int = 60) -> str:
    """生成安全的文件名"""
    safe = re.sub(r'[<>:"/\\|?*\s]+', '_', title)
    safe = re.sub(r'_+', '_', safe)
    safe = safe.strip('_')
    return safe[:max_len]


def save_wechat_article(
    output_dir: str,
    title: str,
    content: str,
    metadata: dict = None,
    paper_dir_name: str = "",
    article_filename: str = "",
    figures: list[dict] = None,
) -> str:
    """
    保存公众号推文。

    输出结构:
      output/
        <PaperTitle>/            ← paper_dir_name (sanitized title)
          Figure/
            Figure 1.png         ← 图表已由 figure_extractor 放置
          Article/
            draft.md             ← 翻译/编辑中间稿（可选）
        <Journal>_<Year>_<Domain>_<Author>.md   ← 最终推文（同级）

    返回: 最终推文文件路径
    """
    out = Path(output_dir)

    # 创建子文件夹结构
    if paper_dir_name:
        paper_dir = out / paper_dir_name
        article_subdir = paper_dir / "Article"
        article_subdir.mkdir(parents=True, exist_ok=True)

        # 保存中间稿到 Article/ 子文件夹
        draft_path = article_subdir / "draft.md"
        draft_path.write_text(content, encoding="utf-8")

    timestamp = datetime.now().strftime("%Y-%m-%d")

    # 构建最终推文
    lines = [
        f"# {title}",
        f"",
        f"> 自动生成 | {timestamp} | ScholarDigest",
    ]

    if metadata:
        lines.append(f"> 原文: {metadata.get('journal', '')} ({metadata.get('year', '')})")
        if metadata.get('doi'):
            lines.append(f"> DOI: {metadata['doi']}")
        if metadata.get('impact_factor'):
            lines.append(f"> 影响因子: {metadata['impact_factor']}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append(content)

    # 插入图表引用（图已在 paper_dir/Figure/ 下，用相对路径引用）
    if figures and paper_dir_name:
        lines.append("")
        lines.append("---")
        lines.append("")
        lines.append("## 原文图表")
        for i, fig in enumerate(figures):
            fig_path = fig.get("image_path", "")
            fn = Path(fig_path).name if fig_path else f"Figure {i+1}.png"
            fig_rel_path = f"{paper_dir_name}/Figure/{fn}"
            lines.append("")
            lines.append(f"![{fig.get('fig_id', f'图{i+1}')}]({fig_rel_path})")
            caption = fig.get('caption', '')
            if caption:
                lines.append(f"*{caption}*")
            lines.append("")

    # 最终推文: output/<Journal>_<Year>_<Domain>_<Author>.md
    final_name = article_filename or "article.md"
    article_path = out / final_name
    with open(article_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    return str(article_path)
