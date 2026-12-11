import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:halo_app/speaking.dart';
import 'package:halo_app/vocab_store.dart';

void main() {
  late Directory dir;

  setUp(() async => dir = await Directory.systemTemp.createTemp('speaking_test'));
  tearDown(() async => dir.delete(recursive: true));

  Future<String> addError(ErrorLog log, String original) => log.add(
        source: 'Speaking', category: 'Grammar', original: original,
        corrected: 'It leaves.', explanation: 'x', relatedGrammar: 'y');

  test('錯誤庫：新錯誤依序編號；同一句再錯只加次數', () async {
    final log = ErrorLog(File('${dir.path}/error-log.md'));
    expect(await addError(log, 'It leave.'), 'ERR-001');
    expect(await addError(log, 'I attend to it.'), 'ERR-002');
    expect(await addError(log, 'It leave.'), 'ERR-001');

    final text = await log.file.readAsString();
    expect(RegExp('### Error ID').allMatches(text).length, 2);
    expect(text, contains('Occurrence count: 2\nStatus: Reviewing'));
    expect(text, contains('Source: Speaking'));
  });

  test('聽說熟練度：評估過才從 N/A 變成數字，答錯不會變負數', () async {
    final store = VocabStore(File('${dir.path}/v.csv'));
    await store.add({'word': 'attend'});

    final row = (await updateSkills(store, 'attend', listening: true, speaking: false))!;
    expect(row['listening_mastery'], '1');
    expect(row['speaking_mastery'], '0');
    expect(row['mastery'], '0'); // (1 + 0 + 0) / 3 四捨五入

    expect(await updateSkills(store, 'not-in-vocab', listening: true, speaking: true), isNull);
  });

  test('每一題都有對應的題目語音檔', () {
    for (final d in drills) {
      expect(File(d.audioAsset!).existsSync(), isTrue, reason: d.audioAsset);
    }
  });

  test('聽說練習挑字：到期 → 口說沒練過 → 口說熟練度低；剛考過的字不連考', () {
    final today = taipeiToday();
    String d(int n) => isoDate(today.add(Duration(days: n)));
    Map<String, String> w(String id, String word, int next, int learned, String speaking) => {
          'id': id, 'word': word, 'next_review': d(next), 'first_learned': d(learned),
          'speaking_mastery': speaking, 'example': 'An example with $word.', 'collocation': '',
        };
    final rows = [
      w('1', 'deadline', 3, -5, 'N/A'),
      w('2', 'schedule', 1, 0, 'N/A'),
      w('3', 'platform', 1, 0, 'N/A'),
      w('4', 'invoice', -2, -9, '3'),
      w('5', 'budget', 0, -9, '1'),
      w('6', 'attend', 5, -9, '0'),
    ];
    expect(drillOrder(rows).map((r) => r['word']),
        ['invoice', 'budget', 'platform', 'schedule', 'deadline', 'attend']);

    final service = SpeakingService();
    final first = service.nextDrill(rows);
    expect(first.word, 'invoice');
    expect(first.audioAsset, isNull); // 沒有寫好的題目 → 手機現場念
    expect(first.question, 'Use the word invoice in a sentence.');
    expect(first.fakeAnswer, 'An example with invoice.');
    expect(service.nextDrill(rows).word, 'budget'); // 剛考過 invoice，不連考

    // 有寫好題目的字用寫好的（含錄好的聲音）
    final platformOnly = [w('1', 'platform', 0, 0, 'N/A')];
    expect(SpeakingService().nextDrill(platformOnly).audioAsset, 'assets/drills/q3.pcm');
    // 單字庫是空的：輪流出寫好的題目
    expect(SpeakingService().nextDrill().word, 'attend');
  });

  test('語音轉文字：用注入的辨識器，這題的單字當提示', () async {
    final stt = _FakeStt('It leave from platform three.');
    final service = SpeakingService(stt: stt);
    final drill = drills[2];
    expect(await service.transcribe([1, 2, 3, 4], drill), 'It leave from platform three.');
    expect(stt.lastHints, ['platform']);
    expect(stt.lastSampleRate, 8000);
  });

  test('語音辨識失敗會丟 SttException（鏡片顯示訊息）', () async {
    final service = SpeakingService(stt: _FakeStt(null));
    expect(() => service.transcribe([0, 0], drills[0]), throwsA(isA<SttException>()));
  });

  test('假批改：只有跟寫好的答案一樣才有結論，其他不計分', () async {
    final service = SpeakingService(stt: _FakeStt(''));
    final drill = drills[2]; // 寫好的答案 It leave…（錯）→ 參考 It leaves…

    final wrong = await service.check(drill.question, 'it leave from platform three', drill);
    expect(wrong.graded, isTrue);
    expect(wrong.correct, isFalse); // 標點、大小寫不影響比對

    final right = await service.check(drill.question, 'It leaves from platform three?', drill);
    expect(right.graded, isTrue);
    expect(right.correct, isTrue);

    final other = await service.check(drill.question, 'Platform five, I think.', drill);
    expect(other.graded, isFalse); // 不假裝批改過
    expect(other.corrected, 'It leaves from platform three.');
    expect(other.explanation, contains('有用到 platform'));

    final noWord = await service.check(drill.question, 'I do not know.', drill);
    expect(noWord.graded, isFalse);
    expect(noWord.explanation, contains('沒聽到 platform'));
  });
}

class _FakeStt implements SpeechToText {
  final String? reply; // null ＝ 模擬辨識失敗
  List<String>? lastHints;
  int? lastSampleRate;

  _FakeStt(this.reply);

  @override
  Future<String> transcribe(List<int> pcm, {int sampleRate = 8000, List<String> hints = const []}) async {
    lastHints = hints;
    lastSampleRate = sampleRate;
    if (reply == null) throw const SttException('denied', '沒有語音辨識權限');
    return reply!;
  }
}
