"""
情景记忆 — 基于 Chroma 的历史处理记录存储
存储: 每次处理的论文摘要 + 编辑结果，用于未来参考
"""
import json
import os
from pathlib import Path
from config import settings


class EpisodicMemory:
    """
    轻量级情景记忆，基于 JSON 文件（可升级为 Chroma/pgvector）。

    存储结构:
    {
      "paper_id": "stem_hash",
      "title": "...",
      "domain": "microbiology",
      "journal": "The ISME Journal",
      "year": 2025,
      "abstract": "...",
      "translation_snippets": ["关键术语翻译"],
      "editorial_style": "推文风格描述",
      "quality_score": 8,
      "timestamp": "2026-05-01T..."
    }
    """

    def __init__(self, storage_dir: str = None):
        self.storage_dir = Path(storage_dir or settings.MEMORY_DIR)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.storage_dir / "episodic_index.json"
        self.records_path = self.storage_dir / "episodic_records.jsonl"
        self._ensure_files()

    def _ensure_files(self):
        if not self.index_path.exists():
            self.index_path.write_text("[]", encoding="utf-8")
        if not self.records_path.exists():
            self.records_path.touch()

    def store(self, record: dict) -> str:
        """存储一条处理记录"""
        from datetime import datetime
        record["timestamp"] = datetime.now().isoformat()
        record["record_id"] = record.get("record_id", f"rec_{len(self._load_index())}")

        # 追加到 records
        with open(self.records_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        # 更新索引
        index = self._load_index()
        index.append({
            "record_id": record["record_id"],
            "title": record.get("title", ""),
            "domain": record.get("domain", ""),
            "journal": record.get("journal", ""),
            "timestamp": record["timestamp"],
        })
        self._save_index(index)
        return record["record_id"]

    def search_similar(self, query: str, domain: str = None, top_k: int = 3) -> list[dict]:
        """
        搜索相似的历史记录（基于关键词匹配，后续可升级为向量搜索）。
        返回最相似的 top_k 条记录。
        """
        if not os.path.exists(self.records_path):
            return []

        query_lower = query.lower()
        scored = []

        with open(self.records_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue

                # 域过滤
                if domain and record.get("domain") != domain:
                    continue

                # 简单的关键词评分
                score = 0
                title_lower = record.get("title", "").lower()
                abstract_lower = record.get("abstract", "").lower()

                # 标题匹配加权
                for word in query_lower.split():
                    if word in title_lower:
                        score += 3
                    if word in abstract_lower:
                        score += 1

                if score > 0:
                    scored.append((score, record))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [r for _, r in scored[:top_k]]

    def get_terminology_for_domain(self, domain: str) -> dict:
        """获取某个领域的历史术语翻译"""
        terminology = {}
        if not os.path.exists(self.records_path):
            return terminology

        with open(self.records_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("domain") == domain:
                    for term, trans in record.get("terminology", {}).items():
                        if term not in terminology:
                            terminology[term] = trans
        return terminology

    def _load_index(self) -> list:
        try:
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, FileNotFoundError):
            return []

    def _save_index(self, index: list):
        self.index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2),
                                   encoding="utf-8")

    def stats(self) -> dict:
        index = self._load_index()
        domains = {}
        for entry in index:
            d = entry.get("domain", "unknown")
            domains[d] = domains.get(d, 0) + 1
        return {"total_records": len(index), "by_domain": domains}
