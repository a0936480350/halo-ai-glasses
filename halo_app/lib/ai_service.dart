import 'dart:typed_data';

/// AI 的回答：一般模式只有 text；學單字模式 text 是翻譯，word 是單字卡
class AiAnswer {
  final String text;
  final Map<String, String>? word;

  const AiAnswer(this.text, [this.word]);
}

/// 「問 AI」這一段。跟電腦端的 ~/Developer/Halo/ai.py 對應。
///
/// 給一張照片（JPEG bytes）和模式，回傳要顯示在鏡片上的內容。
/// 現在回假資料（不花錢），讓整條流程先跑通；AI 用哪家（Claude / GPT）之後再決定。
///
/// 之後接真的 AI：
/// - 不要把 API Key 寫死在 App 裡（App 會被拆包看到）。
///   自己架一個小後端（可以直接沿用 ai.py，學單字模式的 prompt 和 JSON 解析都寫好了）。
/// - 鏡片可以顯示中文（文字會先畫成圖片再傳過去），但還是請 AI 回短一點。
class AiService {
  /// 五種模式：長按眼鏡按鈕依序切換（跟 ai.py 的 MODES 一致）
  static const modes = ['Describe', 'Translate', 'Chinese', 'Learn', 'Speak'];

  /// 切換模式時鏡片上顯示的名稱
  static const modeLabels = {
    'Describe': '英文描述 Describe',
    'Translate': '翻譯成中文',
    'Chinese': '中文描述',
    'Learn': '學單字',
    'Speak': '聽說練習',
  };

  /// 假資料：故意寫長一點，用來測試翻頁
  static const _fakeAnswers = {
    'Describe': 'A color test card with vertical bars in white, yellow, cyan, '
        'green, magenta, red and blue, above a grey gradient. It is used to '
        'check that a camera shows colors correctly.',
    'Translate': '出口在這邊。請小心月台間隙，上下車時請注意腳步。',
    'Chinese': '這是一張彩色測試卡，上面有白、黃、青、綠、洋紅、紅、藍七種直條，'
        '下方是灰階漸層，用來檢查相機的顏色是否正確。',
  };

  /// 學單字的假資料：每次拍照輪流給一張不同的單字卡
  static const _fakeLearn = [
    AiAnswer('出口在這邊。請小心月台間隙。', {
      'word': 'platform', 'phonetic': '[ˋplætˏfɔrm]', 'part_of_speech': 'n.',
      'meaning': '月台；平台', 'collocation': 'on the platform',
      'example': 'The train to Boston leaves from platform 3.',
    }),
    AiAnswer('會議延到下午三點，請準時出席。', {
      'word': 'attend', 'phonetic': '[əˋtɛnd]', 'part_of_speech': 'v.',
      'meaning': '出席；參加', 'collocation': 'attend a meeting',
      'example': 'All managers must attend the meeting, even if they are busy.',
    }),
    AiAnswer('本店營業時間：週一至週五，上午九點到下午六點。', {
      'word': 'business hours', 'phonetic': '[ˋbɪznɪs aʊrz]', 'part_of_speech': 'n.',
      'meaning': '營業時間', 'collocation': 'during business hours',
      'example': 'Please call us during business hours.',
    }),
  ];
  int _learnIndex = 0;

  Future<AiAnswer> ask(Uint8List jpegBytes, String mode) async {
    // TODO: 換成真的 AI 呼叫（http.post 到自己的後端）
    await Future.delayed(const Duration(seconds: 1)); // 模擬網路等待
    if (mode == 'Learn') {
      return _fakeLearn[_learnIndex++ % _fakeLearn.length];
    }
    return AiAnswer(_fakeAnswers[mode]!);
  }
}
