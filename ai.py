"""
ai.py — 「問 AI」的部分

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

# 三種模式：長按眼鏡按鈕依序切換
MODES = ["Describe", "Translate", "Chinese"]

# 切換時鏡片上顯示的名稱（鏡片現在能顯示中文了）
MODE_LABELS = {
    "Describe": "英文描述 Describe",
    "Translate": "翻譯成中文",
    "Chinese": "中文描述",
}

# 每種模式要 AI 做什麼
PROMPTS = {
    "Describe": "What is in front of me? Reply in English, at most 2 short sentences.",
    "Translate": "把照片裡看得到的文字翻譯成繁體中文。如果沒有文字，回答「沒有看到文字」。",
    "Chinese": "我眼前是什麼？用繁體中文回答，最多兩句。",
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


async def ask_fake(jpeg: bytes, mode: str) -> str:
    """假資料：不花錢，只用來測流程"""
    await asyncio.sleep(1)  # 模擬網路等待
    return FAKE_ANSWERS[mode]


# ---------------------------------------------------------------- 真的 Claude

async def ask_claude(jpeg: bytes, mode: str) -> str:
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
        return "Sorry, I can't help with that."

    text = "".join(b.text for b in response.content if b.type == "text").strip()
    u = response.usage
    print(f"   （用量：輸入 {u.input_tokens} tokens、輸出 {u.output_tokens} tokens）")
    return text or "No answer"
