"""
sim_phone.py — 用電腦「假裝成手機」，跟 Halo 模擬器跑完整流程

操作（模擬器視窗裡的按鍵）：
    眼鏡按鈕
        空白鍵 ＝ 按一下：拍照 → 問 AI → 結果顯示在鏡片
        D      ＝ 按兩下：隱藏 / 再顯示答案
        L      ＝ 長按  ：切換模式（英文描述 → 翻譯成中文 → 中文描述 → 學單字）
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
    CircularTextLayout, ClickType, RxClick, RxPhoto, RxTap,
    TxCaptureSettings, TxCode, TxPlainText, TxTextPage,
)
from halo_emulator import EmulatorBrilliantMsg, HaloEmulator

import ai
import vocab

HERE = Path(__file__).resolve().parent
FRAME_APP = HERE / "halo_app" / "assets" / "frame_app.lua"
OUT = HERE / "sim_output"
VOCAB_PATH = HERE / "data" / "vocabulary.csv"   # 跟 TOEIC-Learning 同格式的單字庫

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
    def __init__(self, emu: HaloEmulator, use_real_ai: bool, vocab_path: Path = VOCAB_PATH) -> None:
        self.emu = emu
        self.frame = EmulatorBrilliantMsg(emu)
        self.ask = ai.ask_claude if use_real_ai else ai.ask_fake
        self.mode = ai.MODES[0]
        self.vocab = vocab.VocabStore(vocab_path)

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
            if self.review is not None:
                continue  # 複習中不要跳回待機畫面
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


def seed_test_vocab() -> None:
    """--test 用的單字庫：先放兩個「今天到期」的字，才測得到複習流程"""
    if TEST_VOCAB.exists():
        TEST_VOCAB.unlink()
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

    print("📒 測試後的單字庫：")
    for row in vocab.VocabStore(TEST_VOCAB).rows:
        print(f"   {row['word']:<10} source={row['source']:<7} count={row['review_count']} "
              f"next={row['next_review']} reading={row['reading_mastery']} listening={row['listening_mastery']}")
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
        app = PhoneApp(emu, real_ai, TEST_VOCAB if test_mode else VOCAB_PATH)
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
        stop.wait(timeout=90)
    else:
        window(emu, stop)

    stop.set()
    emu.stop()


if __name__ == "__main__":
    main()
