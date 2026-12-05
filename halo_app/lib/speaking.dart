import 'dart:io';

import 'vocab_store.dart';

/// 聽說練習：題目、批改結果、錯誤庫。跟電腦端 ai.py（DRILLS）/ errorlog.py 對應。
///
/// 流程：眼鏡喇叭播一題 → 你用英文回答（眼鏡麥克風錄音）→ 語音轉文字 → AI 批改
/// 現在是假資料：題目語音放在 assets/drills/（用 macOS say 產生），
/// 語音轉文字和批改先回寫好的結果。之後：
/// - 語音轉文字：iOS 內建語音辨識（免費、離線）
/// - 批改：自己的後端呼叫 AI（ai.py 的 check_claude 已經寫好 prompt）

class Drill {
  final String question;
  final String word;
  final String? audioAsset; // 8 kHz 16-bit PCM；null = 手機現場把題目念成語音
  final String fakeAnswer;
  final CheckResult fakeCheck;

  const Drill(this.question, this.word, this.audioAsset, this.fakeAnswer, this.fakeCheck);
}

class CheckResult {
  final bool understood;
  final bool correct;
  final String corrected;
  final String explanation;
  final String category;
  final String relatedGrammar;

  const CheckResult({
    required this.understood,
    required this.correct,
    required this.corrected,
    required this.explanation,
    this.category = '',
    this.relatedGrammar = '',
  });
}

const drills = [
  Drill(
    'Will you attend the meeting tomorrow?', 'attend', 'assets/drills/q1.pcm',
    'Yes, I will attend to the meeting.',
    CheckResult(
      understood: true, correct: false,
      corrected: 'Yes, I will attend the meeting.',
      explanation: 'attend（出席）後面直接接活動，不加 to；attend to 是「處理」的意思。',
      category: 'Word usage', relatedGrammar: '動詞搭配：及物動詞不加介系詞',
    ),
  ),
  Drill(
    'When is the deadline for the sales report?', 'deadline', 'assets/drills/q2.pcm',
    'The deadline is on Friday.',
    CheckResult(
      understood: true, correct: true,
      corrected: 'The deadline is on Friday.',
      explanation: "回答正確又自然。也可以說 It's due on Friday.",
    ),
  ),
  Drill(
    'Which platform does the train to Boston leave from?', 'platform', 'assets/drills/q3.pcm',
    'It leave from platform three.',
    CheckResult(
      understood: true, correct: false,
      corrected: 'It leaves from platform three.',
      explanation: '主詞 It 是第三人稱單數，現在簡單式動詞要加 s：leaves。',
      category: 'Grammar', relatedGrammar: '現在簡單式：第三人稱單數',
    ),
  ),
];

/// 單字庫裡的字、沒有寫好的題目時：用固定句型出題（跟 ai.py 的 drill_from_row 相同）。
/// 假資料的「你的回答」用單字庫裡的例句，所以這題會答對
Drill drillFromRow(Map<String, String> row) {
  final word = row['word'] ?? '';
  final collocation = row['collocation'] ?? '';
  final example = row['example'] ?? '';
  final answer = example.isNotEmpty ? example : 'I learned the word $word today.';
  return Drill(
    'Use the word $word in a sentence.', word, null, answer,
    CheckResult(
      understood: true, correct: true, corrected: answer,
      explanation: collocation.isEmpty ? '用法正確。' : '用法正確。\n[sub]常見搭配\n[sub]$collocation',
    ),
  );
}

/// 照 drillOrder 挑字；剛考過的字不要連續考
Map<String, String>? pickDrillWord(List<Map<String, String>> rows, [String? lastWord]) {
  final order = drillOrder(rows);
  for (final row in order) {
    if ((row['word'] ?? '').toLowerCase() != (lastWord ?? '').toLowerCase()) return row;
  }
  return order.isEmpty ? null : order.first;
}

class SpeakingService {
  int _next = 0;
  String? _lastWord;

  /// 出下一題：用單字庫挑字（到期的、口說還沒練過的優先）。
  /// 有寫好的題目（含錄好的聲音）就用寫好的；單字庫是空的就輪流出寫好的題目
  Drill nextDrill([List<Map<String, String>> rows = const []]) {
    final row = pickDrillWord(rows, _lastWord);
    final Drill drill;
    if (row == null) {
      drill = drills[_next++ % drills.length];
    } else {
      final word = (row['word'] ?? '').toLowerCase();
      drill = drills.firstWhere((d) => d.word == word, orElse: () => drillFromRow(row));
    }
    _lastWord = drill.word;
    return drill;
  }

  /// TODO: 換成 iOS 內建語音辨識
  Future<String> transcribe(List<int> pcm, Drill drill) async {
    await Future.delayed(const Duration(milliseconds: 500));
    return drill.fakeAnswer;
  }

  /// TODO: 換成後端呼叫 AI 批改
  Future<CheckResult> check(String question, String answer, Drill drill) async {
    await Future.delayed(const Duration(milliseconds: 500));
    return drill.fakeCheck;
  }
}

// ---------------------------------------------------------------- 錯誤庫

/// 錯誤庫（跟 TOEIC-Learning 的 mistakes/error-log.md 同一份格式）。
/// 同一句又錯一次：次數 + 1、Status 改 Reviewing，不重複新增。
class ErrorLog {
  final File file;

  ErrorLog(this.file);

  static const _header = '# Error Log\n\n眼鏡聽說練習自動記錄（格式同 TOEIC-Learning AGENTS.md 第 8 節）。\n';

  Future<String> add({
    required String source,
    required String category,
    required String original,
    required String corrected,
    required String explanation,
    required String relatedGrammar,
  }) async {
    var text = await file.exists() ? await file.readAsString() : _header;
    final day = taipeiToday();
    final nextReview = isoDate(day.add(const Duration(days: 1)));

    // 同一句又錯：次數 + 1
    final entries = RegExp(r'### Error ID: ERR-\d+[\s\S]*?(?=\n### Error ID:|$)').allMatches(text);
    for (final m in entries) {
      final entry = m.group(0)!;
      if ('$entry\n'.contains('Original sentence: $original\n')) {
        final count = int.parse(RegExp(r'Occurrence count: (\d+)').firstMatch(entry)!.group(1)!) + 1;
        final updated = entry
            .replaceFirst(RegExp(r'Occurrence count: \d+'), 'Occurrence count: $count')
            .replaceFirst(RegExp(r'Status: .*'), 'Status: Reviewing')
            .replaceFirst(RegExp(r'Next review: .*'), 'Next review: $nextReview');
        await file.writeAsString(text.replaceFirst(entry, updated));
        return RegExp(r'ERR-\d+').firstMatch(entry)!.group(0)!;
      }
    }

    final ids = RegExp(r'### Error ID: ERR-(\d+)').allMatches(text).map((m) => int.parse(m.group(1)!));
    final id = 'ERR-${((ids.isEmpty ? 0 : ids.reduce((a, b) => a > b ? a : b)) + 1).toString().padLeft(3, '0')}';
    final entry = '\n### Error ID: $id\n'
        'Date: ${isoDate(day)}\n'
        'Source: $source\n'
        'Category: $category\n'
        'Original sentence: $original\n'
        'Corrected sentence: $corrected\n'
        'Explanation: $explanation\n'
        'Related grammar: $relatedGrammar\n'
        'Occurrence count: 1\n'
        'Status: New\n'
        'Next review: $nextReview\n';
    text = '${text.replaceAll(RegExp(r'\n+$'), '')}\n$entry';
    await file.parent.create(recursive: true);
    await file.writeAsString(text);
    return id;
  }
}
