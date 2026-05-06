"""
语义记忆 — 积累的知识库（术语偏好、风格规则、期刊风格指南）
持久化到 JSON 文件，跨运行保持
"""
import json
from pathlib import Path
from config import settings


class SemanticMemory:
    """
    语义记忆存储：
    1. 术语翻译库 (terminology) — 英文术语 → 中文标准译法
    2. 期刊风格偏好 (journal_styles) — 各期刊推文的风格参数
    3. 编辑规则 (editorial_rules) — 积累的编辑经验规则
    4. 用户偏好 (user_prefs) — 用户反馈形成的偏好
    """

    def __init__(self, storage_path: str = None):
        self.storage_path = Path(storage_path or settings.SEMANTIC_MEMORY_PATH)
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.data = self._load()

    def _load(self) -> dict:
        if self.storage_path.exists():
            try:
                return json.loads(self.storage_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, FileNotFoundError):
                pass
        return {
            "terminology": {},       # {"metagenomics": "宏基因组学", ...}
            "journal_styles": {},    # {"The ISME Journal": {"tone": "formal", ...}}
            "editorial_rules": [],   # [{"rule": "...", "context": "...", "weight": 0.8}, ...]
            "user_prefs": {          # 用户偏好
                "favorite_phrases": [],
                "avoided_phrases": [],
                "preferred_section_order": [],
            }
        }

    def _save(self):
        self.storage_path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )

    # === 术语管理 ===

    def get_term(self, english_term: str) -> str | None:
        """获取术语的标准译法"""
        return self.data["terminology"].get(english_term.lower())

    def set_term(self, english_term: str, chinese_translation: str):
        """设置术语的标准译法"""
        self.data["terminology"][english_term.lower()] = chinese_translation
        self._save()

    def batch_set_terms(self, term_dict: dict):
        """批量设置术语"""
        for en, zh in term_dict.items():
            self.data["terminology"][en.lower()] = zh
        self._save()

    def get_terms_for_text(self, text: str) -> dict:
        """从文本中找出已知术语的译法"""
        found = {}
        text_lower = text.lower()
        for en_term, zh_term in self.data["terminology"].items():
            if en_term in text_lower:
                found[en_term] = zh_term
        return found

    # === 期刊风格 ===

    def get_journal_style(self, journal_name: str) -> dict:
        """获取期刊的推文风格偏好"""
        return self.data["journal_styles"].get(
            journal_name.lower(),
            {"tone": "学术严谨", "paragraph_style": "标准", "figure_usage": "适度"}
        )

    def update_journal_style(self, journal_name: str, style_updates: dict):
        """更新期刊风格偏好"""
        key = journal_name.lower()
        if key not in self.data["journal_styles"]:
            self.data["journal_styles"][key] = {}
        self.data["journal_styles"][key].update(style_updates)
        self._save()

    # === 编辑规则 ===

    def add_rule(self, rule: str, context: str = "", weight: float = 0.5):
        """添加编辑规则"""
        self.data["editorial_rules"].append({
            "rule": rule,
            "context": context,
            "weight": weight,
        })
        # 保持最多 200 条规则
        if len(self.data["editorial_rules"]) > 200:
            self.data["editorial_rules"] = self.data["editorial_rules"][-200:]
        self._save()

    def get_relevant_rules(self, context_keywords: list[str], top_k: int = 5) -> list[str]:
        """获取与当前上下文相关的编辑规则"""
        scored = []
        for rule_entry in self.data["editorial_rules"]:
            score = rule_entry.get("weight", 0.5)
            ctx = rule_entry.get("context", "")
            for kw in context_keywords:
                if kw.lower() in ctx.lower():
                    score += 1
            if score > 0:
                scored.append((score, rule_entry["rule"]))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [r for _, r in scored[:top_k]]

    # === 用户偏好 ===

    def get_user_prefs(self) -> dict:
        return self.data["user_prefs"]

    def add_favorite_phrase(self, phrase: str):
        if phrase not in self.data["user_prefs"]["favorite_phrases"]:
            self.data["user_prefs"]["favorite_phrases"].append(phrase)
            self._save()

    def add_avoided_phrase(self, phrase: str):
        if phrase not in self.data["user_prefs"]["avoided_phrases"]:
            self.data["user_prefs"]["avoided_phrases"].append(phrase)
            self._save()

    # === 统计 ===

    def stats(self) -> dict:
        return {
            "terminology_count": len(self.data["terminology"]),
            "journal_styles_count": len(self.data["journal_styles"]),
            "editorial_rules_count": len(self.data["editorial_rules"]),
            "favorite_phrases": len(self.data["user_prefs"]["favorite_phrases"]),
            "avoided_phrases": len(self.data["user_prefs"]["avoided_phrases"]),
        }
