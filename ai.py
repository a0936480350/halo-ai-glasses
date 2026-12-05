"""
ai.py — 「問 AI」的部分

模式：英文描述 / 翻譯成中文 / 中文描述 / 學單字（翻譯＋挑一個多益單字存進單字庫）/ 聽說練習

兩種來源：
- 假資料（預設）：不花錢，用來測流程
- 真的 Claude：sim_phone.py 加上 --real-ai 才會用，每次拍照都會花一點 API 費用
  （之後要換 GPT 也是改這個檔案）

真的 Claude 需要 API Key：到 https://console.anthropic.com 申請、儲值後，
在終端機設定環境變數（不要寫進程式碼裡）：
    export ANTHROPIC_API_KEY=sk-ant-...
"""
from __future__ import annotations

import asyncio
import base64
import itertools
import json

import vocab

# 五種模式：長按眼鏡按鈕依序切換
MODES = ["Describe", "Translate", "Chinese", "Learn", "Speak"]

# 切換時鏡片上顯示的名稱（鏡片現在能顯示中文了）
MODE_LABELS = {
    "Describe": "英文描述",
    "Translate": "翻譯成中文",
    "Chinese": "中文描述",
    "Learn": "學單字",
    "Speak": "聽說練習",
}

# 每種模式要 AI 做什麼
PROMPTS = {
    "Describe": "What is in front of me? Reply in English, at most 2 short sentences.",
    "Translate": "把照片裡看得到的文字翻譯成繁體中文。如果沒有文字，回答「沒有看到文字」。",
    "Chinese": "我眼前是什麼？用繁體中文回答，最多兩句。",
    # 學單字：翻譯 + 挑一個多益常考字。回 JSON 才好存進單字庫
    "Learn": (
        "把照片裡的英文翻譯成繁體中文（最多兩句），再從裡面挑一個多益（TOEIC）常考的單字。"
        "只回 JSON，不要其他文字，格式："
        '{"translation": "中文翻譯", "word": {"word": "英文單字", "phonetic": "KK 音標", '
        '"part_of_speech": "n./v./adj./adv.", "meaning": "中文意思", '
        '"collocation": "常見搭配", "example": "美式英文例句"}}'
        "。如果照片裡沒有英文，translation 回「沒有看到英文」，word 回 null。"
    ),
}

SYSTEM = (
    "You are the assistant inside a pair of smart glasses. "
    "Your reply is shown on a tiny round display, so keep it short. "
    "Plain text only: no markdown, no emoji, no lists."
)

MODEL = "claude-opus-5-5"


# ---------------------------------------------------------------- 假資料

FAKE_ANSWERS = {
    "Describe": (
        "A color test card with vertical bars in white, yellow, cyan, green, "
        "magenta, red and blue, above a grey gradient. It is used to check "
        "that a camera shows colors correctly."
    ),
    "Translate": "出口在這邊。請小心月台間隙，上下車時請注意腳步。",
    "Chinese": (
        "這是一張彩色測試卡，上面有白、黃、青、綠、洋紅、紅、藍七種直條，"
        "下方是灰階漸層，用來檢查相機的顏色是否正確。"
    ),
}


# 學單字的假資料：每次拍照輪流給一張不同的單字卡
_FAKE_LEARN = itertools.cycle([
    {"translation": "出口在這邊。請小心月台間隙。",
     "word": {"word": "platform", "phonetic": "[ˋplætˏfɔrm]", "part_of_speech": "n.",
              "meaning": "月台；平台", "collocation": "on the platform",
              "example": "The train to Boston leaves from platform 3."}},
    {"translation": "會議延到下午三點，請準時出席。",
     "word": {"word": "attend", "phonetic": "[əˋtɛnd]", "part_of_speech": "v.",
              "meaning": "出席；參加", "collocation": "attend a meeting",
              "example": "All managers must attend the meeting, even if they are busy."}},
    {"translation": "本店營業時間：週一至週五，上午九點到下午六點。",
     "word": {"word": "business hours", "phonetic": "[ˋbɪznɪs aʊrz]", "part_of_speech": "n.",
              "meaning": "營業時間", "collocation": "during business hours",
              "example": "Please call us during business hours."}},
])


async def ask_fake(jpeg: bytes, mode: str) -> str | dict:
    """假資料：不花錢，只用來測流程。學單字模式回 dict，其他模式回文字"""
    await asyncio.sleep(1)  # 模擬網路等待
    if mode == "Learn":
        return next(_FAKE_LEARN)
    return FAKE_ANSWERS[mode]


def parse_learn(text: str) -> dict:
    """從 AI 的回覆裡挖出 JSON（AI 偶爾會多講一句話或加 ``` 包起來）"""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return {"translation": text.strip() or "沒有看到英文", "word": None}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {"translation": text.strip(), "word": None}
    word = data.get("word")
    if not isinstance(word, dict) or not word.get("word"):
        word = None
    return {"translation": str(data.get("translation", "")).strip(), "word": word}


# ---------------------------------------------------------------- 真的 Claude

async def ask_claude(jpeg: bytes, mode: str) -> str | dict:
    """真的呼叫 Claude（會花錢）"""
    import anthropic  # 只有用到真 AI 才需要

    client = anthropic.AsyncAnthropic()  # 從環境變數 ANTHROPIC_API_KEY 讀金鑰
    image_b64 = base64.standard_b64encode(jpeg).decode("utf-8")

    response = await client.beta.messages.create(
        model=MODEL,
        max_tokens=4000,
        system=SYSTEM,
        # 回答很短，用 low 省時間省錢（Opus 5.5 預設是 medium）
        output_config={"effort": "low"},
        # 如果請求被安全機制擋下，伺服器自動改用其他模型重試
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64}},
                {"type": "text", "text": PROMPTS[mode]},
            ],
        }],
    )

    if response.stop_reason == "refusal":
        sorry = "Sorry, I can't help with that."
        return {"translation": sorry, "word": None} if mode == "Learn" else sorry

    text = "".join(b.text for b in response.content if b.type == "text").strip()
    u = response.usage
    print(f"   （用量：輸入 {u.input_tokens} tokens、輸出 {u.output_tokens} tokens）")
    if mode == "Learn":
        return parse_learn(text)
    return text or "No answer"


# ---------------------------------------------------------------- 聽說練習
#
# 流程：眼鏡喇叭播一題 → 你用英文回答（眼鏡麥克風錄音）→ 語音轉文字 → AI 批改
# 假資料：題目、「你」的回答、批改結果都先寫好；模擬器會用電腦語音念出這個回答，
# 再灌進眼鏡麥克風，所以錄音那一段是真的有走過去的。

DRILLS = [
    {
        "question": "Will you attend the meeting tomorrow?",
        "word": "attend",
        "fake_answer": "Yes, I will attend to the meeting.",
        "fake_check": {
            "understood": True, "correct": False,
            "corrected": "Yes, I will attend the meeting.",
            "explanation": "attend（出席）後面直接接活動，不加 to；attend to 是「處理」的意思。",
            "category": "Word usage", "related_grammar": "動詞搭配：及物動詞不加介系詞",
        },
    },
    {
        "question": "When is the deadline for the sales report?",
        "word": "deadline",
        "fake_answer": "The deadline is on Friday.",
        "fake_check": {
            "understood": True, "correct": True,
            "corrected": "The deadline is on Friday.",
            "explanation": "回答正確又自然。也可以說 It's due on Friday.",
            "category": "", "related_grammar": "",
        },
    },
    {
        "question": "Which platform does the train to Boston leave from?",
        "word": "platform",
        "fake_answer": "It leave from platform three.",
        "fake_check": {
            "understood": True, "correct": False,
            "corrected": "It leaves from platform three.",
            "explanation": "主詞 It 是第三人稱單數，現在簡單式動詞要加 s：leaves。",
            "category": "Grammar", "related_grammar": "現在簡單式：第三人稱單數",
        },
    },
]
_drill_cycle = itertools.cycle(DRILLS)
_PREWRITTEN = {d["word"]: d for d in DRILLS}


def drill_from_row(row: dict) -> dict:
    """單字庫裡的字、沒有寫好的題目時：用固定句型出題（不花錢）。
    假資料的「你的回答」用單字庫裡的例句，所以這題會答對"""
    word = row["word"]
    explanation = "用法正確。"
    if row.get("collocation"):
        explanation += f"\n[sub]常見搭配\n[sub]{row['collocation']}"
    answer = row.get("example") or f"I learned the word {word} today."
    return {
        "question": f"Use the word {word} in a sentence.",
        "word": word,
        "fake_answer": answer,
        "fake_check": {"understood": True, "correct": True, "corrected": answer,
                       "explanation": explanation, "category": "", "related_grammar": ""},
    }


def pick_drill_word(rows: list[dict], last_word: str | None = None) -> dict | None:
    """照 vocab.drill_order 挑字；剛考過的字不要連續考"""
    order = vocab.drill_order(rows)
    for row in order:
        if row["word"].lower() != (last_word or "").lower():
            return row
    return order[0] if order else None


def next_drill(rows: list[dict] | None = None, last_word: str | None = None) -> dict:
    """出下一題：用單字庫挑字（到期的、口說還沒練過的優先）。
    單字庫是空的就輪流出寫好的題目"""
    row = pick_drill_word(rows or [], last_word)
    if row is None:
        return dict(next(_drill_cycle))
    return dict(_PREWRITTEN.get(row["word"].lower()) or drill_from_row(row))


async def make_drill_fake(rows: list[dict], last_word: str | None = None) -> dict:
    return next_drill(rows, last_word)


DRILL_PROMPT = """你是多益（TOEIC）口說老師。請用下面這個單字出一題英文口說題：
像多益聽力 Part 2 那樣的一句話問題（15 個字以內、美式英文、職場或日常情境），
讓學生自然會在回答裡用到這個字。只回 JSON，不要其他文字：
{{"question": "英文問題"}}

單字：{word}（{part_of_speech} {meaning}）
例句：{example}"""


async def make_drill_claude(rows: list[dict], last_word: str | None = None) -> dict:
    """真的請 Claude 用挑到的字出題（只傳文字，很便宜）。單字庫空的就用寫好的題目"""
    row = pick_drill_word(rows, last_word)
    if row is None:
        return dict(next(_drill_cycle))
    import anthropic

    client = anthropic.AsyncAnthropic()
    response = await client.beta.messages.create(
        model=MODEL,
        max_tokens=1000,
        output_config={"effort": "low"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": DRILL_PROMPT.format(**{
            k: row.get(k, "") for k in ("word", "part_of_speech", "meaning", "example")})}],
    )
    text = "".join(b.text for b in response.content if b.type == "text")
    start, end = text.find("{"), text.rfind("}")
    try:
        question = json.loads(text[start:end + 1])["question"]
    except (ValueError, KeyError, json.JSONDecodeError):
        return drill_from_row(row)  # 出題失敗就用固定句型
    return {"question": question, "word": row["word"], "fake_answer": "", "fake_check": None}


async def transcribe_fake(pcm: bytes, drill: dict) -> str:
    """假的語音轉文字：直接回這題寫好的回答（模擬器灌進麥克風的就是這句）"""
    await asyncio.sleep(0.5)
    return drill["fake_answer"]


async def transcribe_real(pcm: bytes, drill: dict) -> str:
    # 之後二選一：手機端用 iOS 內建語音辨識（免費、離線），或後端用雲端語音轉文字
    raise NotImplementedError("還沒接語音辨識（手機端用 iOS 內建的就好）")


async def check_fake(question: str, answer: str, drill: dict) -> dict:
    await asyncio.sleep(0.5)
    return dict(drill["fake_check"])


CHECK_PROMPT = """你是多益（TOEIC）口說老師。學生聽到下面的英文題目，用英文口頭回答。
請判斷：學生有沒有聽懂題目、英文有沒有錯，並給更好的說法（美式英文）。
只回 JSON，不要其他文字：
{{"understood": true/false, "correct": true/false, "corrected": "修正後的句子",
  "explanation": "繁體中文，一句話說明錯在哪", "category": "Grammar / Word usage / Listening / Pronunciation",
  "related_grammar": "相關文法（繁體中文）"}}

題目：{question}
學生回答（語音轉文字）：{answer}
本題要練的單字：{word}"""


async def check_claude(question: str, answer: str, drill: dict) -> dict:
    """真的請 Claude 批改（只傳文字，不傳聲音，很便宜）"""
    import anthropic

    client = anthropic.AsyncAnthropic()
    response = await client.beta.messages.create(
        model=MODEL,
        max_tokens=2000,
        output_config={"effort": "low"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": CHECK_PROMPT.format(
            question=question, answer=answer, word=drill.get("word", ""))}],
    )
    text = "".join(b.text for b in response.content if b.type == "text")
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1])
    except (ValueError, json.JSONDecodeError):
        return {"understood": True, "correct": True, "corrected": answer,
                "explanation": "（批改失敗，這題不記錄）", "category": "", "related_grammar": ""}
    return data
