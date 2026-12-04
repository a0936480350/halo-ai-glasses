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
      expect(File(d.audioAsset).existsSync(), isTrue, reason: d.audioAsset);
    }
  });
}
