"""
期刊数据库 — 从外部 JSON 文件读取，支持热更新
纯 Python 逻辑，零 LLM 调用

数据文件位于 data/ 目录，可手动编辑：
  - data/journal_db.json         期刊 IF 数据库
  - data/domain_top_journals.json 领域顶刊补充列表
"""
import json
from pathlib import Path
from config import settings

# 缓存
_db_cache: dict | None = None
_top_journals_cache: dict | None = None


def _load_json(path: str) -> dict:
    """加载 JSON 文件，不存在则返回空 dict"""
    p = Path(path)
    if p.exists():
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def load_journal_db(force_reload: bool = False) -> dict:
    """加载期刊数据库（从 data/journal_db.json）"""
    global _db_cache
    if _db_cache is not None and not force_reload:
        return _db_cache
    _db_cache = _load_json(settings.JOURNAL_DB_PATH)
    # 移除元数据键
    _db_cache.pop("_description", None)
    return _db_cache


def load_domain_top_journals(force_reload: bool = False) -> dict:
    """加载领域顶刊补充列表（从 data/domain_top_journals.json）"""
    global _top_journals_cache
    if _top_journals_cache is not None and not force_reload:
        return _top_journals_cache
    _top_journals_cache = _load_json(settings.DOMAIN_TOP_JOURNALS_PATH)
    _top_journals_cache.pop("_description", None)
    return _top_journals_cache


def lookup_journal(name: str, domain: str = None) -> dict | None:
    """
    查找期刊信息。
    返回 {"if": float, "issn": str, "publisher": str, "domains": [str], "tier": str} 或 None
    """
    db = load_journal_db()
    name_lower = name.lower().strip()
    if not name_lower:
        return None

    # 精确匹配
    for journal_name, info in db.items():
        if journal_name.lower() == name_lower:
            return info

    # 模糊匹配
    for journal_name, info in db.items():
        if name_lower in journal_name.lower() or journal_name.lower() in name_lower:
            return info

    return None


def is_high_impact(journal_info: dict | None, domain: str = None) -> bool:
    """
    判定是否为高影响力期刊。
    满足任一条件：
      1. IF >= MIN_IMPACT_FACTOR
      2. 属于该领域的顶刊（从 domain_top_journals.json 读取）
      3. tier == "top"
    """
    if journal_info is None:
        return False

    # 条件1: IF 阈值
    if journal_info.get("if", 0) >= settings.MIN_IMPACT_FACTOR:
        return True

    # 条件2: 领域顶刊
    journal_name = journal_info.get("name", "")
    if domain:
        top_journals = load_domain_top_journals()
        domain_list = top_journals.get(domain, [])
        for tj in domain_list:
            if tj.lower() in journal_name.lower():
                return True

    # 条件3: tier 判定
    return journal_info.get("tier") == "top"
