import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:brilliant_msg/tx/sprite.dart';

/// 鏡片排版：有層次、有顏色的圓形頁面。跟電腦端 ~/Developer/Halo/lens.py 是同一套規則。
///
/// 眼鏡鏡片是「疊加光」：黑色＝透明，所以不鋪背景，只用文字的大小、顏色和細線條做層次。
///
/// 寫法：一行一段，行首可以加樣式標記（沒加就是內文）
///   [label] 小標（模式主題色）  [big] 大字  [sub] 次要（灰）  [hint] 操作提示（小、灰）
///   [good] 答對（綠）  [bad] 錯誤（橘）  [accent] 強調（模式主題色）
///
/// 傳到眼鏡用訊息 0x22（frame_app.lua 的 parse_styled_page）：
///   表頭 0xFE, width(u16), height(u16), 行數(u8), 每行 x(u16), y(u16), 顏色(u8)
///   接著每行一張 1-bit 圖，眼鏡用 palette_offset = 顏色 - 1 畫出來

const int lensSize = 256;
const double _cx = 128, _cy = 128;
const double _radius = 122; // 可以放字的圓（留一點邊）
const double _pad = 8; // 每行左右再留一點

// 調色盤編號（眼鏡全域調色盤；0 是透明）。顏色值在 frame_app.lua 的 PALETTE
const int colorWhite = 1, colorGrey = 2, colorDim = 3, colorGreen = 4, colorOrange = 5, colorYellow = 6;

/// 每個模式一個主題色
const lensThemes = {'Describe': 7, 'Translate': 8, 'Chinese': 9, 'Learn': 10, 'Speak': 11};

class _Style {
  final double size;
  final int? color; // null = 模式主題色
  const _Style(this.size, this.color);
}

const _styles = {
  'body': _Style(22, colorWhite),
  'big': _Style(36, colorWhite),
  'label': _Style(18, null),
  'accent': _Style(22, null),
  'sub': _Style(19, colorGrey),
  'hint': _Style(17, colorGrey),
  'good': _Style(22, colorGreen),
  'bad': _Style(22, colorOrange),
};

const double _gapBeforeLabel = 8; // 小標前面多空一點，看得出分段
const _noLineStart = '，。、；：！？）」』》…,.;:!?)%'; // 不放在行首的標點
const _breakAfter = '，。、；：！？'; // 中文優先在這些後面換行

int _lineHeight(double size) => (size * 1.32).round();

class LensLine {
  final String text;
  final String style;
  final int y;
  final int para; // 這行是第幾段、從段內第幾個字開始（換頁時用）
  final int pos;
  int x = 0;
  int color = colorWhite;
  TxSprite? sprite;

  LensLine(this.text, this.style, this.y, {this.para = 0, this.pos = 0});
}

class LensPage {
  final List<LensLine> lines; // 文字、裝飾都是一行一張圖

  LensPage(this.lines);

  List<TxSprite> get sprites => [for (final l in lines) l.sprite!];

  Uint8List pack() {
    final b = BytesBuilder()
      ..add([0xFE, lensSize >> 8, lensSize & 0xFF, lensSize >> 8, lensSize & 0xFF, lines.length]);
    for (final l in lines) {
      b.add([l.x >> 8, l.x & 0xFF, l.y >> 8, l.y & 0xFF, l.color]);
    }
    return b.toBytes();
  }
}

// ---------------------------------------------------------------- 解析

/// 一行一段；行首 [style] 決定樣式
List<(String, String)> parseLens(String text) {
  final paras = <(String, String)>[];
  for (var raw in text.trim().split('\n')) {
    var style = 'body';
    final m = RegExp(r'^\[(\w+)\]').firstMatch(raw);
    if (m != null && _styles.containsKey(m.group(1))) {
      style = m.group(1)!;
      raw = raw.substring(m.end);
    }
    if (raw.trim().isNotEmpty) paras.add((style, raw.trim()));
  }
  return paras;
}

/// 拿掉樣式標記（手機畫面上顯示用）
String lensPlainText(String text) =>
    parseLens(text).map((p) => p.$2).join('\n');

// ---------------------------------------------------------------- 量字寬

final _widthCache = <String, double>{};

ui.Paragraph _paragraph(String text, double size) {
  final b = ui.ParagraphBuilder(ui.ParagraphStyle(fontSize: size))
    ..pushStyle(ui.TextStyle(color: const ui.Color(0xFFFFFFFF), fontSize: size))
    ..addText(text);
  return b.build()..layout(const ui.ParagraphConstraints(width: double.infinity));
}

double _measure(String text, double size) =>
    _widthCache.putIfAbsent('$size|$text', () => _paragraph(text, size).maxIntrinsicWidth);

// ---------------------------------------------------------------- 排版

/// 一行（y 到 y+h）在圓裡能用的寬度
double _chord(double y, double h) {
  final d = math.max((y - _cy).abs(), (y + h - _cy).abs());
  if (d >= _radius) return 0;
  return 2 * math.sqrt(_radius * _radius - d * d) - 2 * _pad;
}

bool _isAscii(String ch) => ch.codeUnitAt(0) < 128;

/// 這一行可以放到第幾個字。英文在空白處斷，中文可以任意斷但標點不放行首
int _breakIndex(String text, double size, double width) {
  if (_measure(text, size) <= width) return text.length;
  // 二分搜尋：最多放幾個字
  var lo = 1, hi = text.length;
  while (lo < hi) {
    final mid = (lo + hi + 1) ~/ 2;
    if (_measure(text.substring(0, mid), size) <= width) {
      lo = mid;
    } else {
      hi = mid - 1;
    }
  }
  var n = lo;
  if (_isAscii(text[n - 1]) && _isAscii(text[n]) && text[n] != ' ') {
    final space = text.lastIndexOf(' ', n - 1); // 英文單字不要切開
    if (space > 0) return space + 1;
  }
  while (n > 1 && n < text.length && _noLineStart.contains(text[n])) {
    n--; // 標點跟著前一個字一起換行
  }
  if (!_isAscii(text[n - 1])) {
    // 中文：行尾附近有標點就在標點後面換行（不要把詞切開）
    for (var k = n - 1; k >= (n * 0.45).floor(); k--) {
      if (_breakAfter.contains(text[k])) return k + 1;
    }
  }
  return n;
}

/// 從 start（第幾段、段內第幾個字）往下排到 bottom。回傳（排好的行, 下次從哪開始；null = 排完）
(List<LensLine>, (int, int)?) _flow(List<(String, String)> paras, (int, int) start, double top, double bottom) {
  final lines = <LensLine>[];
  var (i, pos) = start;
  var y = top;
  while (i < paras.length) {
    final (style, text) = paras[i];
    final size = _styles[style]!.size;
    final lh = _lineHeight(size);
    if (pos == 0 && lines.isNotEmpty && style == 'label') y += _gapBeforeLabel;
    final width = _chord(y, lh.toDouble());
    if (y + lh > bottom || width < size * 3) break;
    final rest = text.substring(pos);
    final n = _breakIndex(rest, size, width);
    lines.add(LensLine(rest.substring(0, n).trim(), style, y.toInt(), para: i, pos: pos));
    pos += n;
    while (pos < text.length && text[pos] == ' ') {
      pos++;
    }
    y += lh;
    if (pos >= text.length) {
      i++;
      pos = 0;
    }
  }
  // 小標不要孤零零留在頁尾
  if (i < paras.length && lines.length > 1 && lines.last.style == 'label') {
    final last = lines.removeLast();
    i = last.para;
    pos = last.pos;
  }
  return (lines, i >= paras.length ? null : (i, pos));
}

/// 整段一頁放得下時：找「行數最少、最置中」的排法；放不下回傳 null
List<LensLine>? _centered(List<(String, String)> paras, (int, int) start, double bottom) {
  List<LensLine>? best;
  (int, double)? bestScore;
  for (var top = 14.0; top < bottom - 20; top += 2) {
    final (lines, rest) = _flow(paras, start, top, bottom);
    if (rest != null || lines.isEmpty) continue;
    final last = lines.last;
    final middle = (lines.first.y + last.y + _lineHeight(_styles[last.style]!.size)) / 2;
    final score = (lines.length, (middle - _cy).abs());
    if (bestScore == null || score.$1 < bestScore.$1 || (score.$1 == bestScore.$1 && score.$2 < bestScore.$2)) {
      best = lines;
      bestScore = score;
    }
  }
  return best;
}

/// 文字 → 好幾頁的行。一頁放得下就置中；放不下就前面的頁塞滿、最後一頁置中
List<List<LensLine>> layoutLens(String text) {
  var paras = parseLens(text);
  if (paras.isEmpty) paras = [('body', ' ')];
  final single = _centered(paras, (0, 0), lensSize - 14);
  if (single != null) return [single];
  final pages = <List<LensLine>>[];
  (int, int)? start = (0, 0);
  const bottom = lensSize - 34.0; // 多頁時底下留給頁數圓點
  while (start != null) {
    final last = _centered(paras, start, bottom);
    if (last != null) {
      pages.add(last);
      break;
    }
    final (lines, next) = _flow(paras, start, 40, bottom);
    if (lines.isEmpty || next == start) break;
    pages.add(lines);
    start = next;
  }
  return pages;
}

// ---------------------------------------------------------------- 畫成圖

Future<TxSprite> _toSprite(void Function(ui.Canvas) draw, int w, int h) async {
  final recorder = ui.PictureRecorder();
  draw(ui.Canvas(recorder));
  final image = await recorder.endRecording().toImage(w, h);
  final rgba = (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!.buffer.asUint8List();
  final pixels = Uint8List(w * h);
  for (var i = 0; i < pixels.length; i++) {
    pixels[i] = rgba[i * 4] >= 120 ? 1 : 0;
  }
  return TxSprite(
    width: w,
    height: h,
    numColors: 2,
    paletteData: Uint8List.fromList([0, 0, 0, 255, 255, 255]),
    pixelData: pixels,
  );
}

Future<void> _rasterize(LensLine line, int theme) async {
  final style = _styles[line.style]!;
  final w = math.max(1, _measure(line.text, style.size).ceil());
  final h = _lineHeight(style.size);
  final paragraph = _paragraph(line.text, style.size);
  line.sprite = await _toSprite((c) => c.drawParagraph(paragraph, ui.Offset.zero), w, h);
  line.x = math.max(0, _cx.toInt() - w ~/ 2);
  line.color = style.color ?? theme;
}

final _stroke = ui.Paint()
  ..color = const ui.Color(0xFFFFFFFF)
  ..style = ui.PaintingStyle.stroke
  ..strokeWidth = 3;
final _fill = ui.Paint()..color = const ui.Color(0xFFFFFFFF);

/// 頂端一小段弧線：一眼看出現在是哪個模式（主題色）
Future<LensLine> _arc(int theme) async {
  const r = 124.0, span = 34.0;
  final w = (2 * r * math.sin(span * math.pi / 180)).toInt() + 8;
  final h = (r - r * math.cos(span * math.pi / 180)).toInt() + 3 + 6;
  final rect = ui.Rect.fromCircle(center: ui.Offset(w / 2, r + 3), radius: r);
  final line = LensLine('', 'arc', (_cy - r - 3).toInt())
    ..sprite = await _toSprite(
        (c) => c.drawArc(rect, (270 - span) * math.pi / 180, 2 * span * math.pi / 180, false, _stroke), w, h)
    ..x = _cx.toInt() - w ~/ 2
    ..color = theme;
  return line;
}

/// 底下的頁數圓點：目前這頁是主題色、其他頁是暗灰
Future<List<LensLine>> _dots(int number, int total, int theme) async {
  const gap = 15, r = 4;
  total = math.min(total, 12);
  final width = (total - 1) * gap + 2 * r + 1;
  final x0 = _cx.toInt() - width ~/ 2;
  const y = lensSize - 24;
  Future<TxSprite> draw(bool current) => _toSprite((c) {
        for (var k = 0; k < total; k++) {
          if ((k == number - 1) == current) {
            c.drawCircle(ui.Offset(k * gap + r + 0.5, r + 0.5), r.toDouble(), _fill);
          }
        }
      }, width, 2 * r + 1);
  return [
    LensLine('', 'dots', y)
      ..sprite = await draw(false)
      ..x = x0
      ..color = colorDim,
    LensLine('', 'dots', y)
      ..sprite = await draw(true)
      ..x = x0
      ..color = theme,
  ];
}

/// 文字 → 可以傳到眼鏡的頁面（含頂端弧線、頁數圓點）
Future<List<LensPage>> makePages(String text, {int theme = 7}) async {
  final groups = layoutLens(text);
  final pages = <LensPage>[];
  for (var n = 0; n < groups.length; n++) {
    for (final line in groups[n]) {
      await _rasterize(line, theme);
    }
    final extra = [await _arc(theme), if (groups.length > 1) ...await _dots(n + 1, groups.length, theme)];
    pages.add(LensPage([...extra, ...groups[n]]));
  }
  return pages;
}

/// 用別的頁數畫圓點（例如複習第幾個字、整個答案第幾頁）
Future<LensPage> withDots(LensPage page, int number, int total, int theme) async {
  final base = page.lines.where((l) => l.style != 'dots').toList();
  return LensPage([...base, if (total > 1) ...await _dots(number, total, theme)]);
}
