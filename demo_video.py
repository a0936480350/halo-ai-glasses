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

import ai
import lens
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

BG = (14, 16, 22)
ACCENT = (96, 165, 250)
THEME_RGB = {mode: lens.PALETTE[idx] for mode, idx in lens.THEMES.items()}  # 每個模式的主題色（跟鏡片一致）
FADE = 0.6  # 換模式時背景淡入淡出幾秒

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
    mode = "Describe"
    caption = ""
    key = ""
    key_time = 0.0
    step = 0
    total = 0


def make_world(path) -> Image.Image:
    """鏡片背景：相機看到的景物，模糊、調暗，像透過眼鏡看出去"""
    img = Image.open(path).convert("RGB").resize((LENS, LENS))
    img = img.filter(ImageFilter.GaussianBlur(10))
    return Image.blend(Image.new("RGB", img.size), img, 0.13)  # 暗一點，鏡片上的字才看得清楚


def make_street() -> Image.Image:
    """還沒拍照時鏡片後面的景物：模糊的街景光點"""
    rng = np.random.default_rng(7)
    img = Image.new("RGB", (LENS, LENS), (18, 22, 34))
    d = ImageDraw.Draw(img)
    for _ in range(70):
        x, y = rng.integers(0, LENS, 2)
        r = int(rng.integers(8, 34))
        c = tuple(int(v) for v in rng.choice([(255, 196, 120), (120, 170, 255), (255, 120, 150), (180, 255, 210)]))
        d.ellipse((x - r, y - r, x + r, y + r), fill=c)
    img = img.filter(ImageFilter.GaussianBlur(14))
    return Image.blend(Image.new("RGB", img.size), img, 0.25)


def _radial(size: tuple[int, int], center: tuple[float, float], radius: float) -> np.ndarray:
    """0~1 的圓形漸層（中間亮、往外淡）"""
    yy, xx = np.mgrid[0:size[1], 0:size[0]]
    dist = np.sqrt((xx - center[0]) ** 2 + (yy - center[1]) ** 2) / radius
    return np.clip(1 - dist, 0, 1) ** 2


def make_background(theme: tuple[int, int, int]) -> np.ndarray:
    """整張影片的背景：深色斜向漸層＋主題色柔光＋淡淡的點陣"""
    yy, xx = np.mgrid[0:H, 0:W]
    t = ((xx / W) * 0.6 + (yy / H) * 0.4)[..., None]                 # 左上 → 右下
    dark = np.array(BG, float)
    tint = dark * 0.55 + np.array(theme, float) * 0.18
    img = dark * (1 - t) + tint * t
    lens_c = (LENS_X + LENS / 2, LENS_Y + LENS / 2)
    img += _radial((W, H), lens_c, 520)[..., None] * np.array(theme, float) * 0.30   # 鏡片後面的光
    img += _radial((W, H), (W * 0.92, H * 0.08), 420)[..., None] * np.array(theme, float) * 0.16
    grid = ((xx % 28 == 0) & (yy % 28 == 0))[..., None]                # 點陣
    img = np.where(grid, img + 18, img)
    return np.clip(img, 0, 255).astype(np.uint8)


BACKGROUNDS = {mode: make_background(rgb) for mode, rgb in THEME_RGB.items()}
STREET = make_street()


class _Fade:
    """換模式時，背景從舊的主題色淡到新的"""
    mode = "Describe"
    prev = "Describe"
    since = 0.0


def background(mode: str) -> Image.Image:
    now = time.monotonic()
    if mode != _Fade.mode:
        _Fade.prev, _Fade.mode, _Fade.since = _Fade.mode, mode, now
    k = min(1.0, (now - _Fade.since) / FADE)
    if k >= 1:
        return Image.fromarray(BACKGROUNDS[mode])
    mixed = BACKGROUNDS[_Fade.prev] * (1 - k) + BACKGROUNDS[mode] * k
    return Image.fromarray(mixed.astype(np.uint8))


def compose(fb: Image.Image, world: Image.Image | None, ov: Overlay) -> np.ndarray:
    theme = THEME_RGB.get(ov.mode, ACCENT)
    frame = background(ov.mode).convert("RGBA")

    # ---- 左：鏡片（眼鏡顯示是「疊加光」：黑色＝透明，所以跟後面的景物相加）
    lens_img = fb.convert("RGB").resize((LENS, LENS), Image.NEAREST)
    lens_img = ImageChops.add(world if world is not None else STREET, lens_img)
    mask = Image.new("L", (LENS, LENS), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, LENS - 1, LENS - 1), fill=255)
    frame.paste(lens_img, (LENS_X, LENS_Y), mask)

    over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    # 眼鏡外框：粗框＋內側一圈主題色細線＋鼻橋
    d.ellipse((LENS_X - 16, LENS_Y - 16, LENS_X + LENS + 16, LENS_Y + LENS + 16), outline=(34, 37, 46, 255), width=18)
    d.ellipse((LENS_X - 3, LENS_Y - 3, LENS_X + LENS + 3, LENS_Y + LENS + 3), outline=theme + (150,), width=2)
    cy = LENS_Y + LENS // 2 - 40
    d.rounded_rectangle((LENS_X + LENS + 14, cy - 9, LENS_X + LENS + 60, cy + 9), 9, fill=(34, 37, 46, 255))
    d.text((LENS_X + LENS // 2, LENS_Y + LENS + 30), "鏡片畫面（模擬器）",
           font=F_SMALL, fill=(150, 156, 170, 255), anchor="mt")

    # ---- 右：半透明卡片
    x = 712
    d.rounded_rectangle((x - 32, 48, W - 40, H - 48), 28, fill=(255, 255, 255, 14), outline=(255, 255, 255, 28))
    d.text((x, 80), "Halo AI 眼鏡 · 功能示範", font=F_TITLE, fill=(235, 237, 243, 255))
    d.text((x, 124), "假資料模式（不呼叫付費 AI）", font=F_SMALL, fill=(140, 146, 160, 255))

    # 模式標籤（主題色）
    label = ai.MODE_LABELS.get(ov.mode, "")
    tw = d.textlength(label, font=F_SMALL)
    d.rounded_rectangle((x, 170, x + tw + 36, 206), 18, fill=theme + (60,), outline=theme + (200,), width=2)
    d.ellipse((x + 12, 183, x + 22, 193), fill=theme + (255,))
    d.text((x + 28, 188), label, font=F_SMALL, fill=(240, 242, 247, 255), anchor="lm")

    if ov.total:
        d.text((W - 72, 188), f"{ov.step} / {ov.total}", font=F_SMALL, fill=(150, 156, 170, 255), anchor="rm")
        bar_w = W - 72 - x
        d.rounded_rectangle((x, 226, x + bar_w, 232), 3, fill=(255, 255, 255, 30))
        d.rounded_rectangle((x, 226, x + max(6, int(bar_w * ov.step / ov.total)), 232), 3, fill=theme + (255,))

    _wrap_text(d, ov.caption, x, 270, 500, F_CAPTION, (245, 246, 250, 255), 56)

    if ov.key:
        age = time.monotonic() - ov.key_time
        glow = max(0.0, 1 - age / 0.8)  # 剛按下時亮一點
        alpha = int(110 + 145 * glow)
        bbox = d.textbbox((0, 0), ov.key, font=F_KEY)
        kw = bbox[2] - bbox[0] + 40
        d.rounded_rectangle((x, 520, x + kw, 576), 14, fill=theme + (alpha,))
        d.text((x + 20, 548), ov.key, font=F_KEY, fill=(255, 255, 255, 255), anchor="lm")

    d.text((x, 616), "空白/D/L＝按鈕　T/2/3＝點鏡腳　↑↓＝頭",
           font=F_SMALL, fill=(120, 126, 140, 255))
    frame.alpha_composite(over)
    return np.asarray(frame.convert("RGB"))


def _wrap_text(d, text, x, y, width, font, fill, line_h):
    line = ""
    for ch in text:
        if d.textlength(line + ch, font=font) > width and ch not in lens.NO_LINE_START:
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
            ov.mode = holder["app"].mode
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
