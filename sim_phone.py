"""
sim_phone.py — 用電腦「假裝成手機」，跟 Halo 模擬器跑完整流程

操作（模擬器視窗裡的按鍵）：
    眼鏡按鈕
        空白鍵 ＝ 按一下：拍照 → 問 AI → 結果顯示在鏡片
        D      ＝ 按兩下：隱藏 / 再顯示答案
        L      ＝ 長按  ：切換模式（英文描述 → 翻譯成中文 → 中文描述 → 學單字 → 聽說練習）
    點鏡腳
        T      ＝ 點一下：答案翻到下一頁
        2      ＝ 點兩下：看上一個（較早的）答案
        3      ＝ 點三下：看下一個（較新的）答案
    頭部
        ↓      ＝ 低頭：暫時隱藏答案
        ↑      ＝ 抬頭：答案再出現
    閒置一段時間沒操作 → 待機畫面（時間、模式、電量、待複習單字數）
    學單字
        「學單字」模式拍照 → 翻譯＋一張單字卡，單字自動存進 data/vocabulary.csv
        待機畫面有待複習的字時，點鏡腳開始複習：
            點一下 ＝ 翻面看意思 → 再點一下＝記得、點兩下＝忘了（卡片上寫「1下記得　2下忘了」）
    聽說練習
        「聽說練習」模式按一下 → 眼鏡喇叭播一題英文（作答前不顯示題目文字）
        → 用英文回答（模擬器會用電腦語音代替你說，再灌進眼鏡麥克風）→ 說完按一下
        → 鏡片顯示：題目、你說的、更好的說法；答錯記進 data/error-log.md
        （模擬器沒有模擬「手機 → 眼鏡喇叭」那條音訊通道，改用電腦喇叭播放）

眼鏡端跑的就是 halo_app/assets/frame_app.lua（之後真的會傳到眼鏡上的同一支）。
手機端用 Python 寫，但用的是官方 brilliant_msg 的同一套訊息格式，
所以這裡測得通，換成 Flutter + 真眼鏡也是同一套邏輯。

用法：
    cd ~/Developer/Halo
    .venv/bin/python sim_phone.py                      # 開視窗玩
    .venv/bin/python sim_phone.py 照片.jpg             # 用自己的照片當「相機看到的畫面」
    .venv/bin/python sim_phone.py --real-ai 照片.jpg   # 用真的 Claude（要 API Key，會花錢）
    .venv/bin/python sim_phone.py --test               # 不開視窗，自動測一輪並存截圖
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

from brilliant_msg import (
    CircularTextLayout, ClickType, RxAudio, RxClick, RxPhoto, RxTap,
    TxCaptureSettings, TxCode, TxPlainText, TxTextPage,
)
from halo_emulator import EmulatorBrilliantMsg, HaloEmulator

import ai
import errorlog
import speech
import vocab

HERE = Path(__file__).resolve().parent
FRAME_APP = HERE / "halo_app" / "assets" / "frame_app.lua"
OUT = HERE / "sim_output"
VOCAB_PATH = HERE / "data" / "vocabulary.csv"   # 跟 TOEIC-Learning 同格式的單字庫
ERRORS_PATH = HERE / "data" / "error-log.md"    # 跟 TOEIC-Learning 同格式的錯誤庫

# 訊息代碼：要跟 frame_app.lua 一致
TEXT_MSG = 0x0A        # 手機 → 眼鏡：純文字（這裡只拿來清畫面）
CAPTURE_MSG = 0x0D     # 手機 → 眼鏡：拍照
TAP_SUBS_MSG = 0x10    # 手機 → 眼鏡：訂閱點鏡腳
CLICK_SUBS_MSG = 0x11  # 手機 → 眼鏡：訂閱按鈕
HEAD_SUBS_MSG = 0x14   # 手機 → 眼鏡：訂閱抬頭/低頭
TEXT_PAGE_MSG = 0x20   # 手機 → 眼鏡：一頁文字（畫成圖片，中英文都行）
PAGE_INFO_MSG = 0x21   # 手機 → 眼鏡：頁碼
BATTERY_MSG = 0x0C     # 眼鏡 → 手機：電量
HEAD_MSG = 0x13        # 眼鏡 → 手機：1=低頭、2=抬頭
REC_START_MSG = 0x30   # 手機 → 眼鏡：開始錄音（錄到的聲音用 0x05 / 0x06 傳回來）
REC_STOP_MSG = 0x31    # 手機 → 眼鏡：停止錄音
SPK_START_MSG = 0x40   # 手機 → 眼鏡：喇叭準備好，接著串流 PCM 過去
SPK_STOP_MSG = 0x41    # 手機 → 眼鏡：關喇叭

ANSWER_TIMEOUT = 12    # 錄音最長幾秒（忘了按也會自動停）

# 鏡片文字排版：圓形、置中。
# 用 Arial Unicode：中文和 KK 音標（ə ɔ ɛ ʃ…）都有；黑體缺音標符號
FONT = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
LAYOUT = CircularTextLayout(width=256, height=232, font_size=22, circle_margin=10, font_family=FONT)

IDLE_SECONDS = 20      # 多久沒操作就進待機畫面


# ---------------------------------------------------------------- 鏡片排版

class _ShiftedCircle(CircularTextLayout):
    """同一個圓，只是從比較下面的位置開始排字（用來把短文字放在正中間）"""

    def __init__(self, offset: float) -> None:
        super().__init__(LAYOUT.width, LAYOUT.height, LAYOUT.font_size,
                         LAYOUT.circle_margin, LAYOUT.font_family)
        self.offset = offset
        self._font = LAYOUT.get_font()  # 共用字型，不用每次重新載入

    @property
    def start_y(self) -> float:
        return super().start_y + self.offset


def _one_centered_page(text: str):
    """如果整段字一頁放得下，回傳「行數最少、最置中」的那種排法；放不下回傳 None。
    官方排版固定從圓的最頂端開始，那裡很窄，短句會被切得很碎（例如「翻譯成中／文」）。"""
    best, best_score = None, None
    for offset in range(0, int(LAYOUT.radius * 2), 4):
        tp = TxTextPage(_ShiftedCircle(offset), text)
        page = tp.measure_next_page()
        if page is None or tp.has_more_text:
            continue
        lines = page._lines  # 官方類別沒有公開這個欄位
        middle = (lines[0].y_offset + lines[-1].y_offset + lines[-1].line_height) / 2
        score = (len(lines), abs(middle - LAYOUT.center_y))
        if best_score is None or score < best_score:
            best, best_score = page, score
    return best


def make_pages(text: str) -> list:
    """把一段文字切成好幾頁（每頁都是圖片），自動配合圓形鏡片。
    前面的頁面塞滿整個圓；最後一頁（或只有一頁時）放在正中間。"""
    pages = []
    remaining = text.strip()
    while remaining:
        page = _one_centered_page(remaining)
        if page is not None:
            pages.append(page)
            break
        tp = TxTextPage(LAYOUT, remaining)
        page = tp.measure_next_page()
        if page is None:
            break
        pages.append(page)
        remaining = tp.remaining_text
    for page in pages:
        page.rasterize()
    return pages


# ---------------------------------------------------------------- 手機 App

class PhoneApp:
    def __init__(self, emu: HaloEmulator, use_real_ai: bool, vocab_path: Path = VOCAB_PATH,
                 errors_path: Path = ERRORS_PATH, play_audio: bool = True) -> None:
        self.emu = emu
        self.frame = EmulatorBrilliantMsg(emu)
        self.ask = ai.ask_claude if use_real_ai else ai.ask_fake
        self.transcribe = ai.transcribe_real if use_real_ai else ai.transcribe_fake
        self.check = ai.check_claude if use_real_ai else ai.check_fake
        self.make_drill = ai.make_drill_claude if use_real_ai else ai.make_drill_fake
        self.last_drill_word: str | None = None  # 剛考過的字不要連續考
        self.learner_spoke = asyncio.Event()     # 模擬器專用：模擬的你已經說完（給 --test 用）
        self.mode = ai.MODES[0]
        self.vocab = vocab.VocabStore(vocab_path)
        self.errors = errorlog.ErrorLog(errors_path)

        # 聽說練習
        self.play_audio = play_audio   # 在電腦喇叭播放（代替骨傳導）；自動測試時關掉
        self.audio_events: list[tuple[float, Path]] = []  # 播過的聲音（錄示範影片時拿來配音）
        self.drill: dict | None = None
        self.drill_busy = False        # 正在播題目
        self.recording = False         # 正在錄你的回答
        self.rec_timer: asyncio.Future | None = None

        # 問過的答案（新的在最後）。每個答案是幾段文字，每段從新的一頁開始
        # （學單字：第一段是翻譯、第二段是單字卡）
        self.history: list[list[str]] = []
        self.hist_idx = -1             # 目前看的是第幾個答案
        self.pages: list = []          # 目前答案切好的頁面
        self.page_idx = 0              # 目前在第幾頁

        self.answer_visible = False    # 鏡片上現在有沒有顯示答案
        self.hidden_by_head = False    # 是不是因為低頭才隱藏的
        self.idle = False
        self.last_activity = time.monotonic()
        self.idle_minute = ""
        self.battery: int | None = None

        # 單字複習（None ＝ 沒在複習）
        self.review: list[dict] | None = None
        self.review_idx = 0
        self.review_flipped = False
        self.review_score = [0, 0]     # 記得、忘了

        self.events: asyncio.Queue = asyncio.Queue()

    # ---- 顯示 ----

    async def send_page(self, page, number: int, total: int) -> None:
        """傳一頁到鏡片：先傳版面，再一行一張圖，最後傳頁碼"""
        await self.frame.send_message(TEXT_PAGE_MSG, page.pack())
        for sprite in page.rasterized_sprites:
            await self.frame.send_message(TEXT_PAGE_MSG, sprite.pack())
        await self.frame.send_message(PAGE_INFO_MSG, TxCode(value=(number << 4) | total).pack())

    async def show(self, text: str, number: int = 1, total: int = 1) -> None:
        """顯示一段短訊息（不是答案），只顯示第一頁；number/total 會顯示在底下"""
        pages = make_pages(text or " ")
        if pages:
            await self.send_page(pages[0], number, min(total, 15))
        else:
            await self.clear()

    async def clear(self) -> None:
        # 傳一個空白的純文字訊息：眼鏡端 print_text 會先清空畫面
        await self.frame.send_message(TEXT_MSG, TxPlainText(text=" ").pack())

    async def show_answer_page(self) -> None:
        total = len(self.pages)
        await self.send_page(self.pages[self.page_idx], self.page_idx + 1, min(total, 15))
        self.answer_visible = True

    async def open_answer(self, index: int) -> None:
        """切到歷史裡的第 index 個答案，從第一頁開始看"""
        self.hist_idx = index
        self.pages = [p for part in self.history[index] for p in make_pages(part)]
        self.page_idx = 0
        await self.show_answer_page()

    # ---- 啟動 ----

    async def start(self) -> None:
        loop = asyncio.get_running_loop()

        await self.frame.connect()
        await self.frame.upload_stdlua_libs(
            ["data", "battery", "code", "plain_text", "camera", "text_page"])
        await self.frame.upload_frame_app(str(FRAME_APP))

        # 接收：照片、按鈕、點鏡腳、抬頭低頭、電量
        # （要在眼鏡程式啟動前就準備好，不然一開機送來的電量會漏接）
        self.photos = await RxPhoto(upright=False).attach(self.frame)
        clicks = await RxClick().attach(self.frame)
        taps = await RxTap().attach(self.frame)
        self.audio_clips = await RxAudio().attach(self.frame)  # 麥克風錄音（整段錄完才交出來）

        def on_head(data: bytes) -> None:  # 在眼鏡的執行緒被呼叫
            loop.call_soon_threadsafe(self.events.put_nowait, ("head", data[1]))

        def on_battery(data: bytes) -> None:
            self.battery = data[1]

        self.frame.register_data_response_handler(self, [HEAD_MSG], on_head)
        self.frame.register_data_response_handler(self, [BATTERY_MSG], on_battery)

        await self.frame.start_frame_app()

        async def forward(queue: asyncio.Queue, kind: str) -> None:
            while True:
                await self.events.put((kind, await queue.get()))

        asyncio.ensure_future(forward(clicks, "click"))
        asyncio.ensure_future(forward(taps, "tap"))

        # 請眼鏡開始回報
        for code in (CLICK_SUBS_MSG, TAP_SUBS_MSG, HEAD_SUBS_MSG):
            await self.frame.send_message(code, TxCode(value=1).pack())

        await self.show(f"{ai.MODE_LABELS[self.mode]}\n按一下：問 AI")

    # ---- 眼鏡按鈕 ----

    async def on_click(self, click: ClickType) -> None:
        if self.review is not None:  # 複習中按按鈕：結束複習，照常處理按鈕
            self.review = None
            print("⏹ 結束複習")
        if click == ClickType.SINGLE:
            if self.mode == "Speak":
                if self.recording:
                    await self.finish_drill()
                elif not self.drill_busy:
                    await self.start_drill()
            else:
                await self.capture_and_ask()
        elif click == ClickType.DOUBLE:
            await self.toggle_answer()
        elif click == ClickType.LONG:
            await self.switch_mode()

    async def capture_and_ask(self) -> None:
        print(f"📷 [{self.mode}] 拍照中…")
        await self.frame.send_message(CAPTURE_MSG, TxCaptureSettings(quality_index=2).pack())
        try:
            jpeg = await asyncio.wait_for(self.photos.get(), timeout=10)
        except asyncio.TimeoutError:
            print("❌ 等不到照片")
            await self.show("拍照失敗，請再試一次")
            return

        OUT.mkdir(exist_ok=True)
        (OUT / "last_photo.jpg").write_bytes(jpeg)
        print(f"   收到照片 {len(jpeg) // 1024} KB → sim_output/last_photo.jpg")

        await self.show("思考中…")
        try:
            answer = await self.ask(jpeg, self.mode)
        except Exception as e:
            print(f"❌ AI 錯誤：{e!r}")
            await self.show("AI 出錯了，請再試一次")
            return

        if isinstance(answer, dict):  # 學單字：翻譯 + 單字卡
            parts = [answer["translation"]]
            card = answer.get("word")
            if card:
                added = self.vocab.add(card)
                parts.append(vocab.card_new(card, added))
                print(f"📒 {card['word']} {'存進單字庫' if added else '已經在單字庫'}")
        else:
            parts = [answer]

        self.history.append(parts)
        await self.open_answer(len(self.history) - 1)
        print(f"🤖 AI：{' / '.join(parts)}（{len(self.pages)} 頁）")

    async def toggle_answer(self) -> None:
        if self.answer_visible:
            self.answer_visible = False
            await self.clear()
            print("🙈 隱藏答案")
        elif self.pages:
            await self.show_answer_page()
            print("👀 再顯示答案")
        else:
            await self.show("還沒有答案")

    async def switch_mode(self) -> None:
        if self.recording:  # 錄音中切模式：這題不算
            await self.cancel_recording()
        i = ai.MODES.index(self.mode)
        self.mode = ai.MODES[(i + 1) % len(ai.MODES)]
        self.answer_visible = False
        print(f"🔄 切換到 {ai.MODE_LABELS[self.mode]}")
        await self.show(ai.MODE_LABELS[self.mode])

    # ---- 點鏡腳：翻頁、看歷史 ----

    async def on_tap(self, taps: int, was_idle: bool = False) -> None:
        if self.review is not None:
            await self.review_tap(taps)
            return
        if was_idle and self.vocab.due():  # 待機畫面點鏡腳：開始複習單字
            await self.start_review()
            return
        if not self.history:
            return
        if taps == 1:  # 下一頁（最後一頁再點回第一頁）
            self.page_idx = (self.page_idx + 1) % len(self.pages)
            await self.show_answer_page()
            print(f"📄 第 {self.page_idx + 1}/{len(self.pages)} 頁")
        elif taps == 2 and self.hist_idx > 0:  # 較早的答案
            await self.open_answer(self.hist_idx - 1)
            print(f"⏪ 第 {self.hist_idx + 1}/{len(self.history)} 個答案")
        elif taps == 3 and self.hist_idx < len(self.history) - 1:  # 較新的答案
            await self.open_answer(self.hist_idx + 1)
            print(f"⏩ 第 {self.hist_idx + 1}/{len(self.history)} 個答案")

    # ---- 聽說練習 ----

    async def speaker_play(self, pcm: bytes) -> None:
        """把聲音送到眼鏡喇叭。
        真眼鏡：每 25 ms 送 400 bytes 到音訊通道（官方 audio_clip_pcm 的做法）。
        模擬器沒有這條通道，所以改成在電腦喇叭播放，並等它播完。"""
        OUT.mkdir(exist_ok=True)
        path = OUT / f"audio_{len(self.audio_events):02d}.wav"
        path.write_bytes(speech.pcm_to_wav(pcm))
        self.audio_events.append((time.monotonic(), path))
        if self.play_audio:
            speech.play_local(path)
        await asyncio.sleep(speech.duration(pcm) + 0.3)

    async def start_drill(self) -> None:
        self.drill_busy = True
        self.learner_spoke.clear()
        try:
            self.drill = await self.make_drill(self.vocab.rows, self.last_drill_word)
            self.last_drill_word = self.drill["word"]
            question = self.drill["question"]
            print(f"🎧 出題（{self.drill['word']}）：{question}")
            pcm = await asyncio.to_thread(speech.tts_pcm, question)

            # 規範：作答前不顯示題目文字，只說「聽題目」
            await self.show("聽題目…\n（骨傳導播放）")
            await self.frame.send_message(SPK_START_MSG, TxCode(value=1).pack())
            await self.speaker_play(pcm)
            await self.frame.send_message(SPK_STOP_MSG, TxCode(value=1).pack())

            await self.show("換你回答\n用英文說\n說完按一下")
            await self.frame.send_message(REC_START_MSG, TxCode(value=1).pack())
            self.recording = True
            self.rec_timer = asyncio.ensure_future(self._auto_stop())
            if self.drill.get("fake_answer"):  # 真 AI 出的題沒有寫好的回答，模擬器就不代替你說
                asyncio.ensure_future(self.simulate_learner(self.drill["fake_answer"]))
        finally:
            self.drill_busy = False

    async def simulate_learner(self, answer: str) -> None:
        """模擬器專用：用電腦語音代替你說英文，灌進眼鏡的麥克風。
        真眼鏡上這段不存在，麥克風錄到的就是你本人的聲音。"""
        await asyncio.sleep(0.4)  # 等眼鏡把麥克風打開
        pcm = await asyncio.to_thread(speech.tts_pcm, answer, speech.LEARNER_VOICE)
        if not self.recording:  # 還沒說就已經按停了，這段聲音不要灌進去
            return
        OUT.mkdir(exist_ok=True)
        path = OUT / f"audio_{len(self.audio_events):02d}.wav"
        path.write_bytes(speech.pcm_to_wav(pcm))
        self.audio_events.append((time.monotonic(), path))
        if self.play_audio:
            speech.play_local(path)
        self.emu.inject_microphone_data(pcm)
        await asyncio.sleep(speech.duration(pcm) + 0.5)  # 眼鏡照實際時間把聲音傳回來
        self.learner_spoke.set()

    async def _auto_stop(self) -> None:
        await asyncio.sleep(ANSWER_TIMEOUT)
        if self.recording:
            print("⏱ 錄音時間到，自動停止")
            await self.events.put(("click", ClickType.SINGLE))

    async def _stop_mic(self) -> bytes:
        """停止錄音，拿回整段聲音"""
        self.recording = False
        if self.rec_timer:
            self.rec_timer.cancel()
        await self.frame.send_message(REC_STOP_MSG, TxCode(value=1).pack())
        try:
            clip = await asyncio.wait_for(self.audio_clips.get(), timeout=5)
            await asyncio.wait_for(self.audio_clips.get(), timeout=1)  # 結尾的 None
        except asyncio.TimeoutError:
            return b""
        return clip or b""

    async def cancel_recording(self) -> None:
        await self._stop_mic()
        print("⏹ 取消這題")

    async def finish_drill(self) -> None:
        clip = await self._stop_mic()
        drill = self.drill
        OUT.mkdir(exist_ok=True)
        (OUT / "last_answer.wav").write_bytes(speech.pcm_to_wav(clip))
        print(f"🎙 錄到 {speech.duration(clip):.1f} 秒 → sim_output/last_answer.wav")
        if not clip:
            await self.show("沒有錄到聲音\n再按一下重來")
            return

        await self.show("批改中…")
        try:
            answer = await self.transcribe(clip, drill)
            result = await self.check(drill["question"], answer, drill)
        except NotImplementedError as e:
            await self.show(str(e))
            return
        except Exception as e:
            print(f"❌ 批改錯誤：{e!r}")
            await self.show("批改出錯了，請再試一次")
            return
        print(f"🗣 你說：{answer}")

        parts = [f"題目\n{drill['question']}", f"你說\n{answer}"]
        if result.get("correct"):
            parts.append(f"很好！\n{result['explanation']}")
            print("✅ 答對")
        else:
            err_id = self.errors.add(
                source="Speaking", category=result.get("category", ""),
                original=answer, corrected=result["corrected"],
                explanation=result["explanation"], related_grammar=result.get("related_grammar", ""))
            parts.append(f"更好的說法\n{result['corrected']}")
            parts.append(f"{result['explanation']}\n\n已記進錯誤庫 {err_id}")
            print(f"📝 {err_id}：{result['corrected']}")

        row = vocab.update_skills(self.vocab, drill["word"],
                                  listening=bool(result.get("understood")),
                                  speaking=bool(result.get("correct")))
        if row:
            print(f"   {drill['word']}：聽力 {row['listening_mastery']}、口說 {row['speaking_mastery']}")

        self.history.append(parts)
        await self.open_answer(len(self.history) - 1)

    # ---- 頭部手勢 ----

    async def on_head(self, gesture: int) -> None:
        if self.review is not None:  # 複習中不理會抬頭低頭
            return
        if gesture == 1 and self.answer_visible:  # 低頭：先藏起來
            self.hidden_by_head = True
            self.answer_visible = False
            await self.clear()
            print("⬇️ 低頭，隱藏答案")
        elif gesture == 2 and self.hidden_by_head:  # 抬頭：再出現
            self.hidden_by_head = False
            await self.show_answer_page()
            print("⬆️ 抬頭，答案再出現")

    # ---- 單字複習（走路複習）----

    async def start_review(self) -> None:
        self.review = self.vocab.due()
        self.review_idx = 0
        self.review_flipped = False
        self.review_score = [0, 0]
        print(f"📖 開始複習 {len(self.review)} 個字")
        await self.show_review_card()

    async def show_review_card(self) -> None:
        row = self.review[self.review_idx]
        text = vocab.card_back(row) if self.review_flipped else vocab.card_front(row)
        await self.show(text, self.review_idx + 1, len(self.review))

    async def review_tap(self, taps: int) -> None:
        if not self.review_flipped:  # 正面：點一下翻面
            self.review_flipped = True
            await self.show_review_card()
            return
        if taps not in (1, 2):
            return
        remembered = taps == 1  # 點一下＝記得、點兩下＝忘了
        row = self.review[self.review_idx]
        self.vocab.review(row, remembered)
        self.review_score[0 if remembered else 1] += 1
        print(f"   {row['word']}：{'記得' if remembered else '忘了'} → 下次 {row['next_review']}")

        self.review_idx += 1
        self.review_flipped = False
        if self.review_idx < len(self.review):
            await self.show_review_card()
        else:
            self.review = None
            ok, miss = self.review_score
            print(f"✅ 複習完成：記得 {ok}、忘了 {miss}")
            await self.show(f"複習完成\n記得 {ok}　忘了 {miss}")

    # ---- 待機畫面 ----

    async def show_idle(self) -> None:
        now = time.strftime("%H:%M")
        lines = [now, ai.MODE_LABELS[self.mode]]
        if self.battery is not None:
            lines.append(f"電量 {self.battery}%")
        due = len(self.vocab.due())
        if due:
            lines += [f"待複習 {due} 字", "點鏡腳開始"]
        await self.show("\n".join(lines))
        self.idle_minute = now
        self.answer_visible = False

    async def idle_watch(self) -> None:
        while True:
            await asyncio.sleep(1)
            if self.review is not None or self.recording or self.drill_busy:
                continue  # 複習、聽說練習中不要跳回待機畫面
            if not self.idle and time.monotonic() - self.last_activity > IDLE_SECONDS:
                self.idle = True
                print("💤 進入待機畫面")
                await self.show_idle()
            elif self.idle and time.strftime("%H:%M") != self.idle_minute:
                await self.show_idle()  # 每分鐘更新時間

    # ---- 主迴圈 ----

    async def run(self) -> None:
        asyncio.ensure_future(self.idle_watch())
        while True:
            kind, value = await self.events.get()
            was_idle = self.idle
            self.last_activity = time.monotonic()
            self.idle = False
            if kind == "click":
                await self.on_click(value)
            elif kind == "tap":
                await self.on_tap(value, was_idle)
            elif kind == "head":
                await self.on_head(value)


# ---------------------------------------------------------------- 自動測試

TEST_VOCAB = OUT / "test_vocabulary.csv"
TEST_ERRORS = OUT / "test_error-log.md"


def seed_test_vocab() -> None:
    """--test 用的單字庫：先放兩個「今天到期」的字，才測得到複習流程"""
    for path in (TEST_VOCAB, TEST_ERRORS):
        if path.exists():
            path.unlink()
    store = vocab.VocabStore(TEST_VOCAB)
    for card in [
        {"word": "deadline", "phonetic": "[ˋdɛdˏlaɪn]", "part_of_speech": "n.",
         "meaning": "截止期限", "collocation": "meet the deadline",
         "example": "We need to meet the deadline, or the client will be upset."},
        {"word": "schedule", "phonetic": "[ˋskɛdʒʊl]", "part_of_speech": "n./v.",
         "meaning": "時間表；安排", "collocation": "ahead of schedule",
         "example": "The project is ahead of schedule."},
    ]:
        store.add(card, source="test")
    for row in store.rows:
        row["next_review"] = vocab.today().isoformat()
    store.save()


async def self_test(app: PhoneApp, stop: threading.Event) -> None:
    """--test：自動操作一輪，每一步存截圖"""
    global IDLE_SECONDS
    emu = app.emu
    tap = emu.inject_imu_tap

    def long_twice() -> None:
        emu.inject_button_long()
        emu.inject_button_long()

    steps = [
        ("01_ready", None, 0.5),
        ("02_answer_p1", emu.inject_button_single, 3.0),
        ("03_answer_p2", lambda: tap("single"), 1.0),
        ("04_mode_translate", emu.inject_button_long, 1.0),
        ("05_chinese_answer", emu.inject_button_single, 3.0),
        ("06_older_answer", lambda: tap("double"), 1.0),
        ("07_head_down", lambda: emu.set_imu_direction(-40, 0, 0), 1.0),
        ("08_head_up", lambda: emu.set_imu_direction(0, 0, 0), 1.0),
        ("09_mode_learn", long_twice, 1.5),           # 翻譯 → 中文描述 → 學單字
        ("10_learn_translation", emu.inject_button_single, 3.0),
        ("11_learn_card", lambda: tap("single"), 1.0),
    ]
    for name, action, wait in steps:
        if action:
            action()
        await asyncio.sleep(wait)
        snapshot(emu, name)

    IDLE_SECONDS = 2  # 測試時縮短等待
    await asyncio.sleep(4)
    snapshot(emu, "12_idle_review")

    review_steps = [
        ("13_review_front", "single"),
        ("14_review_back", "single"),
        ("15_review_next", "single"),   # 記得 → 下一個字
        ("16_review_back2", "single"),
        ("17_review_done", "double"),   # 忘了 → 複習完成
    ]
    for name, kind in review_steps:
        tap(kind)
        await asyncio.sleep(1.0)
        snapshot(emu, name)

    IDLE_SECONDS = 999  # 後面不要再跳待機畫面

    # 聽說練習（從單字庫挑字）：第 1 題 platform 剛學到、口說沒練過 → 寫好的題目，答錯記進錯誤庫；
    # 第 2 題 schedule 沒有寫好的題目 → 固定句型現場出題，答對
    speak_steps = [
        ("18_speak_mode", emu.inject_button_long, 1.0),        # 學單字 → 聽說練習
        ("19_speak_listen", emu.inject_button_single, 1.5),    # 播題目中
        ("20_speak_answer", "learner", 0.5),                   # 換你回答（等模擬的你說完）
        ("21_speak_question", emu.inject_button_single, 2.5),  # 說完 → 批改 → 題目
        ("22_speak_said", lambda: tap("single"), 1.0),
        ("23_speak_better", lambda: tap("single"), 1.0),
        ("24_speak_explain", lambda: tap("single"), 1.0),
        ("25_speak2_listen", emu.inject_button_single, 1.5),   # 第 2 題
        ("25b_speak2_answer", "learner", 0.5),                 # 聽完、回答完
        ("26_speak2_question", emu.inject_button_single, 2.5),
        ("27_speak2_good", lambda: (tap("single"), tap("single")), 1.5),
    ]
    for name, action, wait in speak_steps:
        if action == "learner":
            await asyncio.wait_for(app.learner_spoke.wait(), timeout=20)
        elif action:
            action()
        await asyncio.sleep(wait)
        snapshot(emu, name)

    print("📝 測試後的錯誤庫：")
    print(TEST_ERRORS.read_text(encoding="utf-8") if TEST_ERRORS.exists() else "（沒有）")
    print("📒 測試後的單字庫：")
    for row in vocab.VocabStore(TEST_VOCAB).rows:
        print(f"   {row['word']:<10} source={row['source']:<7} count={row['review_count']} "
              f"next={row['next_review']} reading={row['reading_mastery']} "
              f"listening={row['listening_mastery']} speaking={row['speaking_mastery']} mastery={row['mastery']}")
    print("🧪 測試完成，截圖在 sim_output/")
    stop.set()


def snapshot(emu: HaloEmulator, name: str) -> None:
    OUT.mkdir(exist_ok=True)
    emu.get_framebuffer().save(OUT / f"{name}.png")


# ---------------------------------------------------------------- 模擬器視窗

def window(emu: HaloEmulator, stop: threading.Event) -> None:
    """模擬器視窗（照官方 halo-emulator 的視窗改，多加了 ↑↓ 抬頭低頭）。
    macOS 規定視窗必須在主執行緒。"""
    os.environ.setdefault("SDL_VIDEO_WINDOW_POS", "100,100")
    import pygame

    pygame.display.init()
    size = 512
    screen = pygame.display.set_mode((size, size))
    pygame.display.set_caption("Halo 模擬器")
    clock = pygame.time.Clock()

    keys = {
        pygame.K_SPACE: emu.inject_button_single,
        pygame.K_d: emu.inject_button_double,
        pygame.K_l: emu.inject_button_long,
        pygame.K_t: lambda: emu.inject_imu_tap("single"),
        pygame.K_2: lambda: emu.inject_imu_tap("double"),
        pygame.K_3: lambda: emu.inject_imu_tap("triple"),
        pygame.K_DOWN: lambda: emu.set_imu_direction(-40, 0, 0),  # 低頭
        pygame.K_UP: lambda: emu.set_imu_direction(0, 0, 0),      # 抬頭
    }

    # 圓形遮罩：鏡片是圓的
    overlay = pygame.Surface((size, size), pygame.SRCALPHA)
    overlay.fill((40, 40, 40, 210))
    pygame.draw.circle(overlay, (0, 0, 0, 0), (size // 2, size // 2), size // 2 - 8)

    while not stop.is_set():
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                stop.set()
            elif event.type == pygame.KEYDOWN and event.key in keys:
                keys[event.key]()

        img = emu.get_framebuffer()
        surface = pygame.image.fromstring(img.tobytes(), (256, 256), img.mode)
        screen.blit(pygame.transform.scale(surface, (size, size)), (0, 0))
        screen.blit(overlay, (0, 0))
        pygame.display.flip()
        clock.tick(30)

    pygame.display.quit()


# ---------------------------------------------------------------- 進入點

def main() -> None:
    args = sys.argv[1:]
    test_mode = "--test" in args
    real_ai = "--real-ai" in args
    photo = next((a for a in args if not a.startswith("--")), None)

    emu = HaloEmulator()
    emu.set_battery_level(76)  # 模擬電量
    if photo:
        emu.set_camera_image(photo)

    stop = threading.Event()

    if test_mode:
        seed_test_vocab()

    async def phone_main() -> None:
        app = PhoneApp(emu, real_ai,
                       vocab_path=TEST_VOCAB if test_mode else VOCAB_PATH,
                       errors_path=TEST_ERRORS if test_mode else ERRORS_PATH,
                       play_audio=not test_mode)
        await app.start()
        print(__doc__.split("眼鏡端跑的")[0].split("操作", 1)[1])  # 印出操作說明
        if real_ai:
            print("💰 使用真的 Claude，每次拍照都會花一點 API 費用")
        tasks = [app.run()]
        if test_mode:
            tasks.append(self_test(app, stop))
        await asyncio.gather(*tasks)

    def run_phone() -> None:
        try:
            asyncio.run(phone_main())
        except Exception as e:
            print(f"❌ 手機端錯誤：{e!r}")
            stop.set()

    threading.Thread(target=run_phone, daemon=True).start()

    if test_mode:
        stop.wait(timeout=150)
    else:
        window(emu, stop)

    stop.set()
    emu.stop()


if __name__ == "__main__":
    main()
