"""
demo_video.py — 自動操作模擬器一輪，錄成示範影片（sim_output/demo.mp4）

左邊：鏡片看到的畫面（背景是相機看到的景物，模擬「透過眼鏡看出去」）
右邊：現在在做什麼、按了什麼

用法：
    cd ~/Developer/Halo
    .venv/bin/python demo_video.py
"""
from __future__ import annotations

import asyncio
import threading
import time

import subprocess

import imageio.v2 as imageio
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

import sim_phone
from halo_emulator import HaloEmulator

W, H = 1280, 720
FPS = 15
LENS = 560                      # 鏡片在影片裡的直徑
LENS_X, LENS_Y = 70, (H - LENS) // 2
FONT_PATH = "/System/Library/Fonts/STHeiti Medium.ttc"
F_TITLE = ImageFont.truetype(FONT_PATH, 30)
F_CAPTION = ImageFont.truetype(FONT_PATH, 40)
F_KEY = ImageFont.truetype(FONT_PATH, 28)
F_SMALL = ImageFont.truetype(FONT_PATH, 22)

BG = (24, 26, 32)
ACCENT = (96, 165, 250)

# (說明, 操作標籤, 動作, 停留秒數)
def build_steps(emu: HaloEmulator):
    tap = emu.inject_imu_tap
    return [
        ("開機：眼鏡連上手機，顯示目前模式", "", None, 2.5),
        ("按一下按鈕 → 拍照、問 AI", "按鈕 ×1", emu.inject_button_single, 4.5),
        ("答案太長自動分頁，點鏡腳翻到第 2 頁", "點鏡腳 ×1", lambda: tap("single"), 3.0),
        ("低頭（看路、看手機）→ 答案先藏起來", "低頭 ↓", lambda: emu.set_imu_direction(-40, 0, 0), 2.5),
        ("抬頭 → 答案再出現", "抬頭 ↑", lambda: emu.set_imu_direction(0, 0, 0), 2.5),
        ("按兩下按鈕 → 隱藏答案", "按鈕 ×2", emu.inject_button_double, 2.0),
        ("再按兩下 → 顯示回來", "按鈕 ×2", emu.inject_button_double, 2.5),
        ("長按 → 切換模式：翻譯成中文", "長按按鈕", emu.inject_button_long, 2.5),
        ("按一下 → 拍照，把看到的字翻成中文", "按鈕 ×1", emu.inject_button_single, 4.5),
        ("長按 → 切換模式：中文描述", "長按按鈕", emu.inject_button_long, 2.5),
        ("按一下 → 用中文描述眼前的東西", "按鈕 ×1", emu.inject_button_single, 4.5),
        ("點兩下鏡腳 → 看上一個答案（翻譯）", "點鏡腳 ×2", lambda: tap("double"), 3.0),
        ("長按 → 切換模式：學單字", "長按按鈕", emu.inject_button_long, 2.5),
        ("按一下 → 拍照翻譯，順便挑一個多益單字", "按鈕 ×1", emu.inject_button_single, 4.5),
        ("點鏡腳 → 單字卡，已自動存進單字庫", "點鏡腳 ×1", lambda: tap("single"), 3.5),
        ("放著不動 → 待機畫面：時間、模式、電量、今天待複習幾個字", "（閒置）", "idle", 6.0),
        ("點鏡腳 → 開始複習：先看英文，想想意思", "點鏡腳 ×1", lambda: tap("single"), 3.0),
        ("再點一下 → 翻面看答案", "點鏡腳 ×1", lambda: tap("single"), 3.5),
        ("記得 → 點一下，3 天後再複習", "點鏡腳 ×1", lambda: tap("single"), 3.0),
        ("翻面看答案", "點鏡腳 ×1", lambda: tap("single"), 3.5),
        ("忘了 → 點兩下，明天再複習一次", "點鏡腳 ×2", lambda: tap("double"), 3.5),
        ("長按 → 切換模式：聽說練習", "長按按鈕", emu.inject_button_long, 2.5),
        ("按一下 → 從單字庫挑字出題，骨傳導播出來（作答前不顯示題目）", "按鈕 ×1", emu.inject_button_single, 3.5),
        ("換你用英文回答（模擬器用電腦語音代替你說）", "（說話中）", None, 4.5),
        ("說完按一下 → AI 批改，先看題目", "按鈕 ×1", emu.inject_button_single, 3.5),
        ("點鏡腳 → 你剛剛說的", "點鏡腳 ×1", lambda: tap("single"), 3.0),
        ("點鏡腳 → 更好的說法", "點鏡腳 ×1", lambda: tap("single"), 3.0),
        ("點鏡腳 → 錯在哪；已自動記進錯誤庫", "點鏡腳 ×1", lambda: tap("single"), 4.5),
    ]


class Overlay:
    """錄影執行緒讀的「目前狀態」"""
    caption = ""
    key = ""
    key_time = 0.0
    step = 0
    total = 0


def make_world(path) -> Image.Image:
    """鏡片背景：相機看到的景物，模糊、調暗，像透過眼鏡看出去"""
    img = Image.open(path).convert("RGB").resize((LENS, LENS))
    img = img.filter(ImageFilter.GaussianBlur(6))
    return Image.blend(Image.new("RGB", img.size), img, 0.22)


def compose(fb: Image.Image, world: Image.Image | None, ov: Overlay) -> np.ndarray:
    frame = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(frame)

    # ---- 左：鏡片
    lens = fb.convert("RGB").resize((LENS, LENS), Image.NEAREST)
    if world is not None:
        lens = ImageChops.add(world, lens)  # 眼鏡顯示是「疊加光」：黑色＝透明
    mask = Image.new("L", (LENS, LENS), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, LENS - 1, LENS - 1), fill=255)
    frame.paste(lens, (LENS_X, LENS_Y), mask)
    d.ellipse((LENS_X - 6, LENS_Y - 6, LENS_X + LENS + 6, LENS_Y + LENS + 6),
              outline=(90, 96, 110), width=6)
    d.text((LENS_X + LENS // 2, LENS_Y + LENS + 14), "鏡片畫面（模擬器）",
           font=F_SMALL, fill=(140, 146, 160), anchor="mt")

    # ---- 右：說明
    x = 700
    d.text((x, 70), "Halo AI 眼鏡 · 功能示範", font=F_TITLE, fill=(230, 232, 238))
    d.text((x, 115), "假資料模式（不呼叫付費 AI）", font=F_SMALL, fill=(140, 146, 160))

    if ov.total:
        d.text((x, 200), f"步驟 {ov.step} / {ov.total}", font=F_SMALL, fill=ACCENT)
        bar_w = 500
        d.rounded_rectangle((x, 235, x + bar_w, 243), 4, fill=(50, 54, 64))
        d.rounded_rectangle((x, 235, x + int(bar_w * ov.step / ov.total), 243), 4, fill=ACCENT)

    _wrap_text(d, ov.caption, x, 280, 520, F_CAPTION, (245, 246, 250), 56)

    if ov.key:
        age = time.monotonic() - ov.key_time
        glow = max(0.0, 1 - age / 0.8)  # 剛按下時亮一點
        fill = tuple(int(c * (0.45 + 0.55 * glow)) for c in ACCENT)
        bbox = d.textbbox((0, 0), ov.key, font=F_KEY)
        kw = bbox[2] - bbox[0] + 40
        d.rounded_rectangle((x, 520, x + kw, 576), 12, fill=fill)
        d.text((x + 20, 548), ov.key, font=F_KEY, fill="white", anchor="lm")

    d.text((x, 640), "空白/D/L＝按鈕　T/2/3＝點鏡腳　↑↓＝頭",
           font=F_SMALL, fill=(110, 116, 130))
    return np.asarray(frame)


def _wrap_text(d, text, x, y, width, font, fill, line_h):
    line = ""
    for ch in text:
        if d.textlength(line + ch, font=font) > width:
            d.text((x, y), line, font=font, fill=fill)
            y += line_h
            line = ch.lstrip()
        else:
            line += ch
    if line:
        d.text((x, y), line, font=font, fill=fill)


def main() -> None:
    emu = HaloEmulator()
    emu.set_battery_level(76)
    sim_phone.IDLE_SECONDS = 999  # 示範途中先不要進待機
    sim_phone.seed_test_vocab()

    ready = threading.Event()
    stop = threading.Event()

    holder: dict = {}

    async def phone_main() -> None:
        # 示範用單字庫：先放兩個今天到期的字，才看得到複習流程
        app = sim_phone.PhoneApp(emu, use_real_ai=False, vocab_path=sim_phone.TEST_VOCAB,
                                 errors_path=sim_phone.TEST_ERRORS, play_audio=False)
        holder["app"] = app
        await app.start()
        ready.set()
        await app.run()

    threading.Thread(target=lambda: asyncio.run(phone_main()), daemon=True).start()
    if not ready.wait(30):
        raise SystemExit("❌ 模擬器啟動失敗")
    time.sleep(0.5)

    ov = Overlay()
    steps = build_steps(emu)
    ov.total = len(steps)
    photo = sim_phone.OUT / "last_photo.jpg"
    out_path = sim_phone.OUT / "demo.mp4"
    silent_path = sim_phone.OUT / "demo_silent.mp4"
    t0 = time.monotonic()  # 影片的第 0 秒（配音要對齊這個時間）

    def record() -> None:
        world = None
        writer = imageio.get_writer(silent_path, fps=FPS, codec="libx264",
                                    quality=8, macro_block_size=8)
        written = 0
        while not stop.is_set():
            if world is None and photo.exists() and ov.step >= 2:
                world = make_world(photo)
            frame = compose(emu.get_framebuffer(), world, ov)
            # 影片時間要跟真實時間一樣，配音才對得上：慢了就重複這一格補上
            due = int((time.monotonic() - t0) * FPS) + 1
            while written < due:
                writer.append_data(frame)
                written += 1
            time.sleep(max(0, written / FPS - (time.monotonic() - t0)))
        writer.close()

    if photo.exists():
        photo.unlink()  # 確保背景用的是這次拍的照片
    rec = threading.Thread(target=record)
    rec.start()

    for i, (caption, key, action, hold) in enumerate(steps, 1):
        ov.step, ov.caption, ov.key, ov.key_time = i, caption, key, time.monotonic()
        print(f"🎬 {i}/{len(steps)} {caption}")
        sim_phone.IDLE_SECONDS = 999  # 只有「閒置」那一步才讓它進待機
        if action == "idle":
            sim_phone.IDLE_SECONDS = 2
        elif action:
            action()
        time.sleep(hold)

    stop.set()
    rec.join()
    emu.stop()
    add_audio(silent_path, holder["app"].audio_events, t0, out_path)
    print(f"✅ 影片完成：{out_path}")


def add_audio(video: "Path", events: list, t0: float, out: "Path") -> None:
    """把播過的聲音（題目、你的回答）放到影片對應的時間點"""
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    if not events:
        video.replace(out)
        return
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(video)]
    filters, labels = [], []
    for i, (when, wav) in enumerate(events, 1):
        cmd += ["-i", str(wav)]
        delay = max(0, int((when - t0) * 1000))
        filters.append(f"[{i}:a]aresample=44100,adelay={delay}|{delay}[a{i}]")
        labels.append(f"[a{i}]")
    filters.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0[aout]")
    cmd += ["-filter_complex", ";".join(filters), "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "96k", str(out)]
    subprocess.run(cmd, check=True)
    video.unlink()
    print(f"🔊 配音 {len(events)} 段")


if __name__ == "__main__":
    main()
