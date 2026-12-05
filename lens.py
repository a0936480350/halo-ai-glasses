"""
lens.py — 鏡片排版：有層次、有顏色的圓形頁面

眼鏡鏡片是「疊加光」：黑色＝透明，所以不鋪背景，只用文字的大小、顏色和細線條做層次。

寫法：一行一段，行首可以加樣式標記（沒加就是內文）
    [label]題目          小標，模式主題色
    [big]deadline        大字（單字、時間）
    [sub][ˋdɛdˏlaɪn] n.  次要資訊，灰色
    [hint]點一下看意思    操作提示，小、灰
    [good]很好！          答對，綠色
    [bad]更好的說法       錯誤／更正，橘色
    [accent]待複習 2 字   強調，模式主題色

傳到眼鏡（訊息 0x22，眼鏡端 frame_app.lua 的 parse_styled_page）：
    表頭：0xFE, width(u16), height(u16), 行數(u8), 每行 x(u16), y(u16), 顏色(u8)
    接著每行一張 1-bit 圖（TxSprite），眼鏡用 palette_offset = 顏色 - 1 畫出來
顏色是眼鏡的全域調色盤編號，開機時 frame_app.lua 的 set_palette() 設好（要跟 PALETTE 一致）。

跟 Flutter 版 halo_app/lib/lens_text.dart 是同一套規則。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from brilliant_msg import TxSprite
from PIL import Image, ImageDraw, ImageFont

FONT = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"  # 中文和 KK 音標都有

SIZE = 256              # 鏡片 256×256，圓形
CX = CY = 128
RADIUS = 122            # 可以放字的圓（留一點邊）
PAD = 8                 # 每行左右再留一點

# 調色盤（編號 = 眼鏡全域調色盤的位置；0 是透明）
WHITE, GREY, DIM, GREEN, ORANGE, YELLOW = 1, 2, 3, 4, 5, 6
THEMES = {  # 每個模式一個主題色
    "Describe": 7, "Translate": 8, "Chinese": 9, "Learn": 10, "Speak": 11,
}
PALETTE = {
    WHITE: (238, 241, 246),
    GREY: (138, 146, 162),
    DIM: (64, 70, 84),
    GREEN: (74, 222, 128),
    ORANGE: (251, 146, 60),
    YELLOW: (250, 204, 21),
    7: (96, 165, 250),    # Describe 藍
    8: (45, 212, 191),    # Translate 青綠
    9: (167, 139, 250),   # Chinese 紫
    10: (251, 191, 36),   # Learn 琥珀
    11: (244, 114, 182),  # Speak 粉紅
}

# 樣式：(字級, 顏色；None = 模式主題色)
STYLES = {
    "body": (22, WHITE),
    "big": (36, WHITE),
    "label": (18, None),
    "accent": (22, None),
    "sub": (19, GREY),
    "hint": (17, GREY),
    "good": (22, GREEN),
    "bad": (22, ORANGE),
}
GAP_BEFORE_LABEL = 8     # 小標前面多空一點，看得出分段
NO_LINE_START = "，。、；：！？）」』》…,.;:!?)%"  # 不放在行首的標點
BREAK_AFTER = "，。、；：！？"                    # 中文優先在這些後面換行

_fonts: dict[int, ImageFont.FreeTypeFont] = {}


def font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _fonts:
        _fonts[size] = ImageFont.truetype(FONT, size)
    return _fonts[size]


def line_height(size: int) -> int:
    return round(size * 1.32)


@dataclass
class Line:
    text: str
    style: str
    y: int
    sprite: TxSprite | None = None
    x: int = 0
    color: int = WHITE
    para: int = 0       # 這行是第幾段、從段內第幾個字開始（換頁時用）
    pos: int = 0


@dataclass
class Page:
    lines: list[Line] = field(default_factory=list)   # 文字、裝飾都是一行一張圖

    def pack(self) -> bytes:
        header = bytearray([0xFE, SIZE >> 8, SIZE & 0xFF, SIZE >> 8, SIZE & 0xFF, len(self.lines)])
        for ln in self.lines:
            header += bytes([ln.x >> 8, ln.x & 0xFF, ln.y >> 8, ln.y & 0xFF, ln.color])
        return bytes(header)

    @property
    def sprites(self) -> list[TxSprite]:
        return [ln.sprite for ln in self.lines]

    def preview(self) -> Image.Image:
        """在電腦上看這一頁長什麼樣子（測試用）"""
        img = Image.new("RGB", (SIZE, SIZE))
        for ln in self.lines:
            sp = ln.sprite
            mask = Image.frombytes("L", (sp.width, sp.height), bytes(255 if p else 0 for p in sp.pixel_data))
            img.paste(PALETTE[ln.color], (ln.x, ln.y), mask)
        return img


# ---------------------------------------------------------------- 解析

def parse(text: str) -> list[tuple[str, str]]:
    """一行一段；行首 [style] 決定樣式"""
    paras = []
    for raw in text.strip().split("\n"):
        style = "body"
        if raw.startswith("[") and "]" in raw:
            tag = raw[1:raw.index("]")]
            if tag in STYLES:
                style, raw = tag, raw[raw.index("]") + 1:]
        if raw.strip():
            paras.append((style, raw.strip()))
    return paras


# ---------------------------------------------------------------- 排版

def chord(y: float, h: float) -> int:
    """一行（y 到 y+h）在圓裡能用的寬度"""
    d = max(abs(y - CY), abs(y + h - CY))
    if d >= RADIUS:
        return 0
    return int(2 * math.sqrt(RADIUS * RADIUS - d * d)) - 2 * PAD


def break_index(text: str, f: ImageFont.FreeTypeFont, width: int) -> int:
    """這一行可以放到第幾個字。英文在空白處斷，中文可以任意斷但標點不放行首"""
    if f.getlength(text) <= width:
        return len(text)
    n = 0
    while n < len(text) and f.getlength(text[:n + 1]) <= width:
        n += 1
    n = max(n, 1)
    if text[n - 1].isascii() and text[n].isascii() and text[n] != " ":
        space = text.rfind(" ", 0, n)       # 英文單字不要切開
        if space > 0:
            return space + 1
    while 1 < n < len(text) and text[n] in NO_LINE_START:
        n -= 1                              # 標點跟著前一個字一起換行
    if not text[n - 1].isascii():           # 中文：行尾附近有標點就在標點後面換行（不要把詞切開）
        for k in range(n - 1, int(n * 0.45) - 1, -1):
            if text[k] in BREAK_AFTER:
                return k + 1
    return n


def flow(paras, start, top, bottom):
    """從 start（第幾段、段內第幾個字）開始往下排，排到 bottom 為止。
    回傳（排好的行, 下次從哪裡開始；None = 全部排完）"""
    lines: list[Line] = []
    i, pos = start
    y = top
    while i < len(paras):
        style, text = paras[i]
        size = STYLES[style][0]
        lh = line_height(size)
        if pos == 0 and lines and style == "label":
            y += GAP_BEFORE_LABEL
        width = chord(y, lh)
        if y + lh > bottom or width < size * 3:
            break
        rest = text[pos:]
        n = break_index(rest, font(size), width)
        lines.append(Line(rest[:n].strip(), style, int(y), para=i, pos=pos))
        pos += n
        while pos < len(text) and text[pos] == " ":
            pos += 1
        y += lh
        if pos >= len(text):
            i, pos = i + 1, 0
    # 小標不要孤零零留在頁尾
    if i < len(paras) and lines and lines[-1].style == "label" and len(lines) > 1:
        last = lines.pop()
        i, pos = last.para, last.pos
    return lines, (None if i >= len(paras) else (i, pos))


def _centered(paras, start, bottom):
    """整段一頁放得下時：找「行數最少、最置中」的排法；放不下回傳 None"""
    best, best_score = None, None
    for top in range(14, bottom - 20, 2):
        lines, rest = flow(paras, start, top, bottom)
        if rest is not None or not lines:
            continue
        last = lines[-1]
        middle = (lines[0].y + last.y + line_height(STYLES[last.style][0])) / 2
        score = (len(lines), abs(middle - CY))
        if best_score is None or score < best_score:
            best, best_score = lines, score
    return best


def layout(text: str) -> list[list[Line]]:
    """文字 → 好幾頁的行。一頁放得下就置中；放不下就前面的頁塞滿、最後一頁置中"""
    paras = parse(text) or [("body", " ")]
    single = _centered(paras, (0, 0), SIZE - 14)
    if single:
        return [single]
    pages, start = [], (0, 0)
    bottom = SIZE - 34          # 多頁時底下留給頁數圓點
    while start is not None:
        last = _centered(paras, start, bottom)
        if last:
            pages.append(last)
            break
        lines, nxt = flow(paras, start, 40, bottom)
        if not lines or nxt == start:
            break
        pages.append(lines)
        start = nxt
    return pages


# ---------------------------------------------------------------- 畫成圖

def _sprite(img: Image.Image) -> TxSprite:
    pixels = bytes(1 if p >= 120 else 0 for p in img.getdata())
    return TxSprite(width=img.width, height=img.height, num_colors=2,
                    palette_data=bytes([0, 0, 0, 255, 255, 255]), pixel_data=pixels)


def _rasterize(ln: Line, theme: int) -> None:
    size, color = STYLES[ln.style]
    f = font(size)
    w = max(1, math.ceil(f.getlength(ln.text)))
    img = Image.new("L", (w, line_height(size)), 0)
    ImageDraw.Draw(img).text((0, 0), ln.text, font=f, fill=255)
    ln.sprite = _sprite(img)
    ln.x = max(0, CX - w // 2)
    ln.color = color or theme


def _arc(theme: int) -> Line:
    """頂端一小段弧線：一眼看出現在是哪個模式（主題色）"""
    r, thick, span = 124, 3, 34          # 半徑、粗細、左右各幾度
    w = int(2 * r * math.sin(math.radians(span))) + 8
    h = int(r - r * math.cos(math.radians(span))) + thick + 6
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    cx, cy = w / 2, r + 3
    d.arc((cx - r, cy - r, cx + r, cy + r), 270 - span, 270 + span, fill=255, width=thick)
    return Line("", "arc", CY - r - 3, _sprite(img), CX - w // 2, theme)


def _dots(number: int, total: int, theme: int) -> list[Line]:
    """底下的頁數圓點：目前這頁是主題色、其他頁是暗灰"""
    gap, r = 15, 4
    total = min(total, 12)
    width = (total - 1) * gap + 2 * r + 1
    x0, y = CX - width // 2, SIZE - 24
    on = Image.new("L", (width, 2 * r + 1), 0)
    off = Image.new("L", (width, 2 * r + 1), 0)
    for k in range(total):
        target = on if k == number - 1 else off
        ImageDraw.Draw(target).ellipse((k * gap, 0, k * gap + 2 * r, 2 * r), fill=255)
    return [Line("", "dots", y, _sprite(off), x0, DIM), Line("", "dots", y, _sprite(on), x0, theme)]


def make_pages(text: str, theme: int = THEMES["Describe"], arc: bool = True) -> list[Page]:
    """文字 → 可以傳到眼鏡的頁面（含頂端弧線、頁數圓點）"""
    pages = []
    groups = layout(text)
    for n, lines in enumerate(groups, 1):
        for ln in lines:
            _rasterize(ln, theme)
        extra = [_arc(theme)] if arc else []
        if len(groups) > 1:
            extra += _dots(n, len(groups), theme)
        pages.append(Page(extra + lines))
    return pages


def with_dots(page: Page, number: int, total: int, theme: int) -> Page:
    """用別的頁數畫圓點（例如複習第幾個字），不改原本的頁"""
    base = [ln for ln in page.lines if ln.style != "dots"]
    return Page(base + (_dots(number, total, theme) if total > 1 else []))
