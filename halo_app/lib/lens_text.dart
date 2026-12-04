import 'package:brilliant_msg/tx/text_page.dart';

/// 把文字排成圓形鏡片的「頁面」（每行畫成圖片，所以中英文都能顯示）。
/// 跟電腦端 sim_phone.py 的 make_pages() 是同一套做法。

const int lensWidth = 256;
const int lensHeight = 232; // 底下留一點空間給頁碼
const int lensFontSize = 22;
const double lensMargin = 10;

CircularTextLayout _fullCircle() => CircularTextLayout(
      width: lensWidth,
      height: lensHeight,
      fontSize: lensFontSize,
      circleMargin: lensMargin,
    );

/// 同一個圓，只是從比較下面的位置開始排字（用來把短文字放在正中間）
class _ShiftedCircle extends CircularTextLayout {
  final double offset;

  _ShiftedCircle(this.offset)
      : super(
          width: lensWidth,
          height: lensHeight,
          fontSize: lensFontSize,
          circleMargin: lensMargin,
        );

  @override
  double get startY => super.startY + offset;
}

/// 如果整段字一頁放得下，回傳「行數最少、最置中」的排法；放不下回傳 null。
/// 官方排版固定從圓的最頂端開始，那裡很窄，短句會被切得很碎。
Future<PageData?> _oneCenteredPage(String text) async {
  final full = _fullCircle();
  const lineHeight = lensFontSize * 1.2; // 大約的行高，只用來估置中程度
  PageData? best;
  (int, double)? bestScore;

  for (var offset = 0.0; offset < full.radius * 2; offset += 6) {
    final layout = _ShiftedCircle(offset);
    final tp = TxTextPage(layout: layout, text: text);
    final page = await tp.measureNextPage();
    if (page == null || tp.hasMoreText) continue;

    final lines = page.lineTexts.length;
    final middle = layout.startY + lines * lineHeight / 2;
    final score = (lines, (middle - full.centerY).abs());
    if (bestScore == null ||
        score.$1 < bestScore.$1 ||
        (score.$1 == bestScore.$1 && score.$2 < bestScore.$2)) {
      best = page;
      bestScore = score;
    }
  }
  return best;
}

/// 把一段文字切成好幾頁：前面的頁面塞滿整個圓，最後一頁（或只有一頁時）放正中間
Future<List<PageData>> makePages(String text) async {
  final pages = <PageData>[];
  var remaining = text.trim();
  while (remaining.isNotEmpty) {
    final centered = await _oneCenteredPage(remaining);
    if (centered != null) {
      pages.add(centered);
      break;
    }
    final tp = TxTextPage(layout: _fullCircle(), text: remaining);
    final page = await tp.measureNextPage();
    if (page == null) break;
    pages.add(page);
    remaining = tp.remainingText;
  }
  for (final page in pages) {
    await page.rasterize();
  }
  return pages;
}
