"""
errorlog.py — 錯誤庫（跟 TOEIC-Learning 的 mistakes/error-log.md 同一份格式）

聽說練習答錯時寫一筆，Source = Speaking。
同一句話又錯一次，不重複新增，改成 Occurrence count + 1、Status 改 Reviewing。
之後合併到 TOEIC-Learning：把這裡的條目貼過去，Claude 讀寫課就會「把口說錯誤轉成文法練習」。
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from vocab import today

HEADER = "# Error Log\n\n眼鏡聽說練習自動記錄（格式同 TOEIC-Learning AGENTS.md 第 8 節）。\n"


class ErrorLog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _text(self) -> str:
        return self.path.read_text(encoding="utf-8") if self.path.exists() else HEADER

    def entries(self) -> list[str]:
        return re.findall(r"### Error ID: ERR-\d+.*?(?=\n### Error ID:|\Z)", self._text(), re.S)

    def add(self, *, source: str, category: str, original: str, corrected: str,
            explanation: str, related_grammar: str) -> str:
        """記一筆錯誤，回傳 Error ID"""
        text = self._text()
        day = today()
        next_review = (day + dt.timedelta(days=1)).isoformat()

        # 同一句又錯：次數 + 1
        for entry in self.entries():
            if f"Original sentence: {original}\n" in entry + "\n":
                count = int(re.search(r"Occurrence count: (\d+)", entry).group(1)) + 1
                updated = re.sub(r"Occurrence count: \d+", f"Occurrence count: {count}", entry)
                updated = re.sub(r"Status: .*", "Status: Reviewing", updated)
                updated = re.sub(r"Next review: .*", f"Next review: {next_review}", updated)
                self.path.write_text(text.replace(entry, updated), encoding="utf-8")
                return re.search(r"ERR-\d+", entry).group(0)

        ids = [int(n) for n in re.findall(r"### Error ID: ERR-(\d+)", text)]
        err_id = f"ERR-{max(ids, default=0) + 1:03d}"
        entry = (
            f"\n### Error ID: {err_id}\n"
            f"Date: {day.isoformat()}\n"
            f"Source: {source}\n"
            f"Category: {category}\n"
            f"Original sentence: {original}\n"
            f"Corrected sentence: {corrected}\n"
            f"Explanation: {explanation}\n"
            f"Related grammar: {related_grammar}\n"
            f"Occurrence count: 1\n"
            f"Status: New\n"
            f"Next review: {next_review}\n"
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text.rstrip("\n") + "\n" + entry, encoding="utf-8")
        return err_id
