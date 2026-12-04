import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:halo_app/vocab_store.dart';

void main() {
  late Directory dir;

  setUp(() async => dir = await Directory.systemTemp.createTemp('vocab_test'));
  tearDown(() async => dir.delete(recursive: true));

  test('例句有逗號和雙引號，存檔再讀回來不會錯位', () async {
    final store = VocabStore(File('${dir.path}/v.csv'));
    await store.add({
      'word': 'attend',
      'meaning': '出席；參加',
      'example': 'Yes, I will "attend" the meeting, I promise.',
    });
    final again = VocabStore(store.file);
    await again.load();
    expect(again.rows.single['example'], 'Yes, I will "attend" the meeting, I promise.');
    expect(again.rows.single['source'], 'glasses');
    expect(again.rows.single['listening_mastery'], 'N/A');
  });

  test('同一個字不重複加（不分大小寫）', () async {
    final store = VocabStore(File('${dir.path}/v.csv'));
    expect(await store.add({'word': 'Platform'}), isTrue);
    expect(await store.add({'word': 'platform'}), isFalse);
    expect(store.rows.length, 1);
  });

  test('記得 → 間隔 3 天；忘了 → 回到 1 天、次數歸零', () async {
    final store = VocabStore(File('${dir.path}/v.csv'));
    await store.add({'word': 'deadline'});
    final row = store.rows.single;
    final today = taipeiToday();

    await store.review(row, true);
    expect(row['review_count'], '1');
    expect(row['next_review'], isoDate(today.add(const Duration(days: 3))));
    expect(row['reading_mastery'], '1');

    await store.review(row, false);
    expect(row['review_count'], '0');
    expect(row['next_review'], isoDate(today.add(const Duration(days: 1))));
  });

  test('只有到期的字會被拿出來複習', () async {
    final store = VocabStore(File('${dir.path}/v.csv'));
    await store.add({'word': 'new'}); // 明天才到期
    await store.add({'word': 'old'});
    store.rows.last['next_review'] = '2020-01-01';
    expect(store.due().map((r) => r['word']), ['old']);
  });

  test('讀得懂電腦端 vocab.py 產生的檔案', () async {
    final file = File('${dir.path}/py.csv')
      ..writeAsStringSync(
          '${vocabFields.join(',')}\r\n'
          '1,deadline,[ˋdɛdˏlaɪn],n.,截止期限,meet the deadline,'
          '"We need to meet the deadline, or the client will be upset.",test,'
          '2026-12-04,,2026-12-04,0,0,N/A,N/A,0\r\n');
    final store = VocabStore(file);
    await store.load();
    expect(store.rows.single['word'], 'deadline');
    expect(store.rows.single['example'], contains('deadline, or'));
    expect(store.rows.single['reading_mastery'], '0');
  });
}
