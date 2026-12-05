"""
vocab.py — 眼鏡的單字庫（跟 TOEIC-Learning 的 vocabulary/vocabulary.csv 同一份格式）

- 「學單字」模式拍到的字存到這裡（source = glasses）
- 待機時把「今天到期」的字拿出來複習，記得 / 忘了都會回寫
- 間隔：Day 0 → 1 → 3 → 7 → 14 → 30；忘了就回到 Day 1（跟 TOEIC-Learning 的 AGENTS.md 第 7 節一致）
- 熟練度照實記錄：眼鏡上只看字回想意思，所以只更新 reading_mastery；
  聽力、口說沒評估過就維持 N/A，不推定

之後要合併到 TOEIC-Learning repo：欄位完全相同，把 source=glasses 的列貼過去即可。
"""
from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

FIELDS = [
    "id", "word", "phonetic", "part_of_speech", "meaning", "collocation", "example",
    "source", "first_learned", "last_reviewed", "next_review", "review_count",
    "mastery", "listening_mastery", "speaking_mastery", "reading_mastery",
]

INTERVALS = [1, 3, 7, 14, 30]  # 第 n 次記得之後，隔幾天再複習

TAIPEI = dt.timezone(dt.timedelta(hours=8))  # 規範：日期一律用台北時間


def today() -> dt.date:
    return dt.datetime.now(TAIPEI).date()


class VocabStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.rows: list[dict] = []
        if path.exists():
            with path.open(newline="", encoding="utf-8") as f:
                self.rows = list(csv.DictReader(f))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", newline="", encoding="utf-8") as f:
            # QUOTE_MINIMAL：例句裡有逗號時自動加雙引號，欄位不會錯位
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(self.rows)

    def find(self, word: str) -> dict | None:
        key = word.strip().lower()
        return next((r for r in self.rows if r["word"].lower() == key), None)

    def add(self, card: dict, source: str = "glasses") -> bool:
        """新增一個字。已經在單字庫就不重複加，回傳 False"""
        if self.find(card["word"]):
            return False
        day = today()
        ids = [int(r["id"]) for r in self.rows if r["id"].isdigit()]
        self.rows.append({
            "id": str(max(ids, default=0) + 1),
            "word": card["word"],
            "phonetic": card.get("phonetic", ""),
            "part_of_speech": card.get("part_of_speech", ""),
            "meaning": card.get("meaning", ""),
            "collocation": card.get("collocation", ""),
            "example": card.get("example", ""),
            "source": source,
            "first_learned": day.isoformat(),
            "last_reviewed": "",
            "next_review": (day + dt.timedelta(days=INTERVALS[0])).isoformat(),
            "review_count": "0",
            "mastery": "0",
            "listening_mastery": "N/A",
            "speaking_mastery": "N/A",
            "reading_mastery": "0",
        })
        self.save()
        return True

    def due(self) -> list[dict]:
        """今天（含以前）到期該複習的字，越早到期的排越前面"""
        day = today().isoformat()
        rows = [r for r in self.rows if r["next_review"] and r["next_review"] <= day]
        return sorted(rows, key=lambda r: r["next_review"])

    def review(self, row: dict, remembered: bool) -> None:
        """記錄一次複習結果，並排好下次複習日"""
        day = today()
        count = int(row["review_count"] or 0)
        if remembered:
            count += 1
            gap = INTERVALS[min(count, len(INTERVALS) - 1)]
        else:
            count = 0          # 忘了：回到 Day 1 重新開始
            gap = INTERVALS[0]
        row["review_count"] = str(count)
        row["last_reviewed"] = day.isoformat()
        row["next_review"] = (day + dt.timedelta(days=gap)).isoformat()
        level = str(min(5, count))
        row["reading_mastery"] = level
        row["mastery"] = level  # 目前只有眼鏡上的「看字回想」這一種評估
        self.save()


def drill_order(rows: list[dict], day: dt.date | None = None) -> list[dict]:
    """聽說練習要先考哪個字：
    1. 今天（含以前）到期的字，越早到期越前面
    2. 口說還沒評估過（N/A）的字
    3. 口說熟練度低的字
    同分時剛學到的字先考（趁熱練）"""
    day_s = (day or today()).isoformat()

    def key(r: dict):
        due = bool(r["next_review"]) and r["next_review"] <= day_s
        speaking = r.get("speaking_mastery", "N/A")
        learned = dt.date.fromisoformat(r["first_learned"]).toordinal() if r.get("first_learned") else 0
        rid = int(r["id"]) if str(r.get("id", "")).isdigit() else 0
        return (0 if due else 1, r["next_review"] if due else "",
                0 if not speaking.isdigit() else 1, _level(speaking), -learned, -rid)

    return sorted(rows, key=key)


def card_front(row: dict) -> str:
    return f"[label]複習\n[big]{row['word']}\n[hint]點一下看意思"


def card_back(row: dict) -> str:
    """樣式標記見 lens.py：大字是單字、灰色是音標和搭配詞"""
    lines = [f"[big]{row['word']}", f"[sub]{row['phonetic']} {row['part_of_speech']}".strip(), row["meaning"]]
    if row.get("collocation"):
        lines.append(f"[sub]{row['collocation']}")
    lines.append("[hint]1下記得　2下忘了")
    return "\n".join(x for x in lines if x and x != "[sub]")


def card_new(card: dict, added: bool) -> str:
    head = "[label]新單字" if added else "[label]已在單字庫"
    lines = [head, f"[big]{card['word']}",
             f"[sub]{card.get('phonetic', '')} {card.get('part_of_speech', '')}".strip(),
             card.get("meaning", ""), f"[sub]{card.get('collocation', '')}"]
    return "\n".join(x for x in lines if x and x != "[sub]")


def _level(value: str) -> int:
    return int(value) if value.isdigit() else 0  # N/A（沒評估過）當作 0 起算


def update_skills(store: VocabStore, word: str, *, listening: bool, speaking: bool) -> dict | None:
    """聽說練習之後更新這個字的聽力、口說熟練度（真的評估過了才寫，不再是 N/A）。
    答對 +1、答錯 -1，範圍 0–5；整體 mastery = 已評估技能的平均。
    單字庫裡沒有這個字就不動，回傳 None"""
    row = store.find(word)
    if row is None:
        return None
    for field, ok in (("listening_mastery", listening), ("speaking_mastery", speaking)):
        level = _level(row[field]) + (1 if ok else -1)
        row[field] = str(max(0, min(5, level)))
    skills = [row[f] for f in ("listening_mastery", "speaking_mastery", "reading_mastery")]
    evaluated = [int(v) for v in skills if v.isdigit()]
    row["mastery"] = str(round(sum(evaluated) / len(evaluated)))
    store.save()
    return row
