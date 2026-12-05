import 'dart:io';

/// 眼鏡的單字庫（跟 TOEIC-Learning 的 vocabulary/vocabulary.csv 同一份格式）。
/// 跟電腦端 ~/Developer/Halo/vocab.py 是同一套規則：
/// - 「學單字」模式拍到的字存到這裡（source = glasses）
/// - 間隔：Day 0 → 1 → 3 → 7 → 14 → 30；忘了就回到 Day 1
/// - 眼鏡上只看字回想意思，所以只更新 reading_mastery；聽力、口說沒評估過就維持 N/A
const vocabFields = [
  'id', 'word', 'phonetic', 'part_of_speech', 'meaning', 'collocation', 'example',
  'source', 'first_learned', 'last_reviewed', 'next_review', 'review_count',
  'mastery', 'listening_mastery', 'speaking_mastery', 'reading_mastery',
];

const reviewIntervals = [1, 3, 7, 14, 30]; // 第 n 次記得之後，隔幾天再複習

/// 規範：日期一律用台北時間
DateTime taipeiToday() {
  final now = DateTime.now().toUtc().add(const Duration(hours: 8));
  return DateTime.utc(now.year, now.month, now.day);
}

String isoDate(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

class VocabStore {
  final File file;
  final List<Map<String, String>> rows = [];

  VocabStore(this.file);

  Future<void> load() async {
    rows.clear();
    if (!await file.exists()) return;
    final records = parseCsv(await file.readAsString());
    if (records.isEmpty) return;
    final header = records.first;
    for (final r in records.skip(1)) {
      if (r.length == 1 && r.first.isEmpty) continue; // 空行
      rows.add({for (var i = 0; i < header.length; i++) header[i]: i < r.length ? r[i] : ''});
    }
  }

  Future<void> save() async {
    await file.parent.create(recursive: true);
    final lines = [
      vocabFields.map(_csvField).join(','),
      for (final row in rows) vocabFields.map((f) => _csvField(row[f] ?? '')).join(','),
    ];
    await file.writeAsString('${lines.join('\r\n')}\r\n');
  }

  Map<String, String>? find(String word) {
    final key = word.trim().toLowerCase();
    for (final r in rows) {
      if ((r['word'] ?? '').toLowerCase() == key) return r;
    }
    return null;
  }

  /// 新增一個字。已經在單字庫就不重複加，回傳 false
  Future<bool> add(Map<String, String> card, {String source = 'glasses'}) async {
    if (find(card['word'] ?? '') != null) return false;
    final day = taipeiToday();
    final ids = rows.map((r) => int.tryParse(r['id'] ?? '')).whereType<int>();
    final nextId = (ids.isEmpty ? 0 : ids.reduce((a, b) => a > b ? a : b)) + 1;
    rows.add({
      'id': '$nextId',
      'word': card['word'] ?? '',
      'phonetic': card['phonetic'] ?? '',
      'part_of_speech': card['part_of_speech'] ?? '',
      'meaning': card['meaning'] ?? '',
      'collocation': card['collocation'] ?? '',
      'example': card['example'] ?? '',
      'source': source,
      'first_learned': isoDate(day),
      'last_reviewed': '',
      'next_review': isoDate(day.add(Duration(days: reviewIntervals.first))),
      'review_count': '0',
      'mastery': '0',
      'listening_mastery': 'N/A',
      'speaking_mastery': 'N/A',
      'reading_mastery': '0',
    });
    await save();
    return true;
  }

  /// 今天（含以前）到期該複習的字，越早到期的排越前面
  List<Map<String, String>> due() {
    final day = isoDate(taipeiToday());
    final list = rows
        .where((r) => (r['next_review'] ?? '').isNotEmpty && r['next_review']!.compareTo(day) <= 0)
        .toList();
    list.sort((a, b) => a['next_review']!.compareTo(b['next_review']!));
    return list;
  }

  /// 記錄一次複習結果，並排好下次複習日
  Future<void> review(Map<String, String> row, bool remembered) async {
    final day = taipeiToday();
    var count = int.tryParse(row['review_count'] ?? '') ?? 0;
    int gap;
    if (remembered) {
      count += 1;
      gap = reviewIntervals[count.clamp(0, reviewIntervals.length - 1)];
    } else {
      count = 0; // 忘了：回到 Day 1 重新開始
      gap = reviewIntervals.first;
    }
    final level = '${count.clamp(0, 5)}';
    row
      ..['review_count'] = '$count'
      ..['last_reviewed'] = isoDate(day)
      ..['next_review'] = isoDate(day.add(Duration(days: gap)))
      ..['reading_mastery'] = level
      ..['mastery'] = level; // 目前只有眼鏡上的「看字回想」這一種評估
    await save();
  }
}

/// 聽說練習要先考哪個字（跟 vocab.py 的 drill_order 同一套規則）：
/// 1. 今天（含以前）到期的字，越早到期越前面
/// 2. 口說還沒評估過（N/A）的字
/// 3. 口說熟練度低的字
/// 同分時剛學到的字先考（趁熱練）
List<Map<String, String>> drillOrder(List<Map<String, String>> rows, [DateTime? day]) {
  final today = isoDate(day ?? taipeiToday());
  List<Comparable> key(Map<String, String> r) {
    final next = r['next_review'] ?? '';
    final due = next.isNotEmpty && next.compareTo(today) <= 0;
    final speaking = int.tryParse(r['speaking_mastery'] ?? '');
    return [
      due ? 0 : 1,
      due ? next : '',
      speaking == null ? 0 : 1,
      speaking ?? 0,
      _invert(r['first_learned'] ?? ''),
      -(int.tryParse(r['id'] ?? '') ?? 0),
    ];
  }

  final keyed = [for (var i = 0; i < rows.length; i++) (key(rows[i]), i, rows[i])];
  keyed.sort((a, b) {
    for (var k = 0; k < a.$1.length; k++) {
      final c = a.$1[k].compareTo(b.$1[k]);
      if (c != 0) return c;
    }
    return a.$2.compareTo(b.$2); // 穩定排序
  });
  return [for (final k in keyed) k.$3];
}

/// 日期越新排越前面：把 yyyy-mm-dd 轉成負的天數
int _invert(String iso) {
  final d = DateTime.tryParse(iso);
  return d == null ? 0 : -d.toUtc().difference(DateTime.utc(2000)).inDays;
}

String cardFront(Map<String, String> row) => '[label]複習\n[big]${row['word']}\n[hint]點一下看意思';

/// 樣式標記見 lens_text.dart：大字是單字、灰色是音標和搭配詞
String cardBack(Map<String, String> row) {
  final phonetic = '${row['phonetic'] ?? ''} ${row['part_of_speech'] ?? ''}'.trim();
  return [
    '[big]${row['word']}',
    if (phonetic.isNotEmpty) '[sub]$phonetic',
    row['meaning'] ?? '',
    if ((row['collocation'] ?? '').isNotEmpty) '[sub]${row['collocation']}',
    '[hint]1下記得　2下忘了',
  ].where((s) => s.isNotEmpty).join('\n');
}

String cardNew(Map<String, String> card, bool added) {
  final phonetic = '${card['phonetic'] ?? ''} ${card['part_of_speech'] ?? ''}'.trim();
  return [
    added ? '[label]新單字' : '[label]已在單字庫',
    '[big]${card['word']}',
    if (phonetic.isNotEmpty) '[sub]$phonetic',
    card['meaning'] ?? '',
    if ((card['collocation'] ?? '').isNotEmpty) '[sub]${card['collocation']}',
  ].where((s) => s.isNotEmpty).join('\n');
}

// ---------------------------------------------------------------- CSV

/// 含逗號、雙引號、換行的欄位要用雙引號包起來（例句常常有逗號）
String _csvField(String v) =>
    RegExp(r'[",\r\n]').hasMatch(v) ? '"${v.replaceAll('"', '""')}"' : v;

/// 簡單的 CSV 解析（支援雙引號欄位）
List<List<String>> parseCsv(String text) {
  final records = <List<String>>[];
  var record = <String>[];
  final field = StringBuffer();
  var inQuotes = false;
  for (var i = 0; i < text.length; i++) {
    final c = text[i];
    if (inQuotes) {
      if (c == '"') {
        if (i + 1 < text.length && text[i + 1] == '"') {
          field.write('"');
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field.write(c);
      }
    } else if (c == '"') {
      inQuotes = true;
    } else if (c == ',') {
      record.add(field.toString());
      field.clear();
    } else if (c == '\n' || c == '\r') {
      if (c == '\r' && i + 1 < text.length && text[i + 1] == '\n') i++;
      record.add(field.toString());
      field.clear();
      records.add(record);
      record = <String>[];
    } else {
      field.write(c);
    }
  }
  if (field.isNotEmpty || record.isNotEmpty) {
    record.add(field.toString());
    records.add(record);
  }
  return records;
}

// ---------------------------------------------------------------- 聽說練習的熟練度

int _level(String? v) => int.tryParse(v ?? '') ?? 0; // N/A（沒評估過）當作 0 起算

/// 聽說練習之後更新這個字的聽力、口說熟練度（真的評估過了才寫，不再是 N/A）。
/// 答對 +1、答錯 -1，範圍 0–5；整體 mastery = 已評估技能的平均。
/// 單字庫裡沒有這個字就不動，回傳 null
Future<Map<String, String>?> updateSkills(VocabStore store, String word,
    {required bool listening, required bool speaking}) async {
  final row = store.find(word);
  if (row == null) return null;
  for (final (field, ok) in [('listening_mastery', listening), ('speaking_mastery', speaking)]) {
    row[field] = '${(_level(row[field]) + (ok ? 1 : -1)).clamp(0, 5)}';
  }
  final evaluated = ['listening_mastery', 'speaking_mastery', 'reading_mastery']
      .map((f) => int.tryParse(row[f] ?? ''))
      .whereType<int>()
      .toList();
  row['mastery'] = '${(evaluated.reduce((a, b) => a + b) / evaluated.length).round()}';
  await store.save();
  return row;
}
