"""
sync_vocab.py — 眼鏡單字庫 ⇄ TOEIC-Learning 單字庫，雙向合併

兩邊欄位完全相同（TOEIC-Learning AGENTS.md 第 6 節），用「單字」對齊：
- 只有眼鏡有的字 → 加進 TOEIC-Learning（id 接在最後面，source 維持 glasses）
- 只有 TOEIC-Learning 有的字 → 加進眼鏡，走路時也能複習
- 兩邊都有的字：
  - 複習排程（last_reviewed、next_review、review_count、reading_mastery）用「最近複習過」的那一邊；
    一樣新就用 TOEIC-Learning 的
  - 聽力、口說熟練度：有評估過的（不是 N/A）優先；兩邊都有分數就用最近複習過的那一邊
  - 音標、意思、搭配詞、例句：只補空白，不覆蓋
  - 整體 mastery 重新算：已評估技能的平均（N/A 不算進去，不推定）

預設只列出會改什麼，不寫檔；加 --write 才寫回兩個檔。
不會 commit / push：寫完自己檢查，再照 TOEIC-Learning 的格式 commit
（例：`review: update vocabulary mastery`）。

用法：
    .venv/bin/python sync_vocab.py ~/path/to/TOEIC-Learning
    .venv/bin/python sync_vocab.py ~/path/to/TOEIC-Learning --write
"""
from __future__ import annotations

import argparse
import copy
import csv
from pathlib import Path

import vocab

SCHEDULE = ["last_reviewed", "next_review", "review_count", "reading_mastery"]
SKILLS = ["listening_mastery", "speaking_mastery"]
TEXT = ["phonetic", "part_of_speech", "meaning", "collocation", "example"]


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return [{k: (row.get(k) or "") for k in vocab.FIELDS} for row in csv.DictReader(f)]


def save(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=vocab.FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _evaluated(value: str) -> bool:
    return value.strip().isdigit()


def merge_row(course: dict, glasses: dict) -> tuple[dict, list[str]]:
    """合併同一個字的兩列，回傳（合併結果, 改了哪些欄位）"""
    out = dict(course)
    glasses_newer = glasses["last_reviewed"] > course["last_reviewed"]  # ISO 日期可直接比；空字串最舊
    if glasses_newer:
        for f in SCHEDULE:
            out[f] = glasses[f]
    for f in SKILLS:
        c, g = course[f], glasses[f]
        if not _evaluated(c) and _evaluated(g):
            out[f] = g
        elif _evaluated(c) and _evaluated(g) and glasses_newer:
            out[f] = g
    for f in TEXT:
        if not out[f].strip() and glasses[f].strip():
            out[f] = glasses[f]
    scores = [int(out[f]) for f in (*SKILLS, "reading_mastery") if _evaluated(out[f])]
    if scores:
        out["mastery"] = str(round(sum(scores) / len(scores)))
    changed = [f for f in vocab.FIELDS if out[f] != course[f]]
    return out, changed


def merge(course_rows: list[dict], glasses_rows: list[dict]) -> tuple[list[dict], list[str]]:
    """以 TOEIC-Learning 為主表合併，回傳（合併後的單字庫, 變更說明）"""
    merged = copy.deepcopy(course_rows)
    index = {r["word"].strip().lower(): i for i, r in enumerate(merged)}
    next_id = max((int(r["id"]) for r in merged if r["id"].isdigit()), default=0) + 1
    notes = []
    for g in glasses_rows:
        key = g["word"].strip().lower()
        if not key:
            continue
        if key not in index:
            row = dict(g, id=str(next_id))
            next_id += 1
            merged.append(row)
            index[key] = len(merged) - 1
            notes.append(f"＋ TOEIC-Learning 新增 {g['word']}（來自眼鏡）")
            continue
        row, changed = merge_row(merged[index[key]], g)
        if changed:
            merged[index[key]] = row
            notes.append(f"～ {g['word']} 更新：{', '.join(changed)}")
    glasses_words = {g["word"].strip().lower() for g in glasses_rows}
    for r in course_rows:
        if r["word"].strip().lower() not in glasses_words:
            notes.append(f"＋ 眼鏡新增 {r['word']}（來自 TOEIC-Learning）")
    return merged, notes


def main() -> None:
    parser = argparse.ArgumentParser(description="眼鏡單字庫 ⇄ TOEIC-Learning 雙向合併")
    parser.add_argument("toeic_repo", type=Path, help="TOEIC-Learning repo 的本機路徑")
    parser.add_argument("--glasses", type=Path, default=Path(__file__).parent / "data" / "vocabulary.csv",
                        help="眼鏡單字庫（預設 data/vocabulary.csv）")
    parser.add_argument("--write", action="store_true", help="真的寫回兩個檔（預設只列出變更）")
    args = parser.parse_args()

    course_path = args.toeic_repo.expanduser() / "vocabulary" / "vocabulary.csv"
    if not course_path.exists():
        raise SystemExit(f"❌ 找不到 {course_path}（路徑要指到 TOEIC-Learning repo 的根目錄）")

    course, glasses = load(course_path), load(args.glasses)
    merged, notes = merge(course, glasses)
    print(f"📒 TOEIC-Learning {len(course)} 個字、眼鏡 {len(glasses)} 個字 → 合併後 {len(merged)} 個字")
    for line in notes or ["兩邊已經一致，不用改"]:
        print("  " + line)

    if not notes:
        return
    if not args.write:
        print("（只列出變更，沒有寫檔；確認沒問題再加 --write）")
        return
    save(course_path, merged)
    save(args.glasses, merged)
    print(f"✅ 已寫回：{course_path}")
    print(f"✅ 已寫回：{args.glasses}")
    print("下一步（自己檢查後再做）：在 TOEIC-Learning 裡 git diff → commit（例：review: update vocabulary mastery）→ push")


if __name__ == "__main__":
    main()
