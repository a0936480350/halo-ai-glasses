import 'package:flutter_test/flutter_test.dart';
import 'package:halo_app/lens_text.dart';

void main() {
  test('樣式標記：行首 [style]，沒標就是內文；手機畫面拿掉標記', () {
    expect(parseLens('[label]題目\nWhich one?\n[nope]x'), [('label', '題目'), ('body', 'Which one?'), ('body', '[nope]x')]);
    expect(lensPlainText('[big]deadline\n[sub]n.\n截止期限'), 'deadline\nn.\n截止期限');
  });

  test('一頁：頂端弧線＋文字；每行的顏色寫進表頭', () async {
    final pages = await makePages('[label]模式\n[big]學單字\n[hint]按一下', theme: lensThemes['Learn']!);
    expect(pages.length, 1);
    final page = pages.single;
    expect(page.lines.first.style, 'arc');
    expect(page.lines.map((l) => l.color), [10, 10, colorWhite, colorGrey]); // 弧線、小標用主題色
    final header = page.pack();
    expect(header.sublist(0, 6), [0xFE, 1, 0, 1, 0, 4]);
    expect(header.length, 6 + 4 * 5);
    expect(page.sprites.every((s) => s.width > 0 && s.height > 0), isTrue);
  });

  test('長文字分好幾頁，每頁底下有頁數圓點；withDots 可以改頁數', () async {
    final long = List.filled(12, 'This sentence is long enough to need several lines.').join(' ');
    final pages = await makePages(long);
    expect(pages.length, greaterThan(1));
    for (final p in pages) {
      expect(p.lines.where((l) => l.style == 'dots').length, 2); // 暗灰＋目前這頁
      expect(p.lines.where((l) => l.style == 'body').every((l) => l.y >= 0 && l.y < lensSize - 34), isTrue);
    }
    final single = (await makePages('hi')).single;
    expect((await withDots(single, 2, 3, 7)).lines.where((l) => l.style == 'dots').length, 2);
    expect((await withDots(single, 1, 1, 7)).lines.where((l) => l.style == 'dots'), isEmpty);
  });
}
