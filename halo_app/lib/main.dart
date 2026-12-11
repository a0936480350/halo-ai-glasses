import 'dart:async';
import 'dart:io';

import 'package:brilliant_msg/rx/audio.dart';
import 'package:brilliant_msg/rx/click.dart';
import 'package:brilliant_msg/rx/tap.dart';
import 'package:brilliant_msg/tx/code.dart';
import 'package:brilliant_msg/tx/plain_text.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:logging/logging.dart';
import 'package:path_provider/path_provider.dart';
import 'package:simple_brilliant_app/brilliant_vision_app.dart';
import 'package:simple_brilliant_app/simple_brilliant_app.dart';

import 'ai_service.dart';
import 'lens_text.dart';
import 'speaking.dart';
import 'vocab_store.dart';

// 「拍照 → 問 AI → 在鏡片顯示結果」
// 以官方範本 simple_brilliant_app/template/brilliant_vision_app 為基礎改寫，
// 邏輯跟電腦端的 ~/Developer/Halo/sim_phone.py 一樣（那邊可以先用模擬器測）。
//
// 操作：
//   眼鏡按鈕  按一下 → 拍照問 AI ／ 按兩下 → 隱藏、再顯示 ／ 長按 → 切換模式
//   點鏡腳    點一下 → 下一頁 ／ 點兩下 → 較早的答案 ／ 點三下 → 較新的答案
//   頭部      低頭 → 暫時隱藏答案 ／ 抬頭 → 答案再出現
//   閒置 20 秒 → 待機畫面（時間、模式、電量、待複習單字數）
//   學單字    「學單字」模式拍照 → 翻譯＋單字卡，自動存進單字庫（App 文件夾的 vocabulary.csv）
//             待機時點鏡腳開始複習：點一下翻面 → 點一下記得／點兩下忘了
//   聽說練習  「聽說練習」模式按一下 → 眼鏡喇叭播一題（作答前不顯示題目文字）
//             → 用英文回答（眼鏡麥克風錄音）→ 說完按一下 → iOS 語音辨識轉文字
//             → 題目／你說的／更好的說法（批改還是假資料：不是寫好的答案就只給參考說法、不計分）
//             答錯記進錯誤庫（App 文件夾的 error-log.md，格式同 TOEIC-Learning）

void main() => runApp(const MainApp());

final _log = Logger('MainApp');

// 訊息代碼：要跟 assets/frame_app.lua 一致
const int textMsg = 0x0a; // 手機 → 眼鏡：純文字（這裡只拿來清畫面）
const int tapSubsMsg = 0x10; // 手機 → 眼鏡：訂閱點鏡腳
const int headSubsMsg = 0x14; // 手機 → 眼鏡：訂閱抬頭/低頭
const int textPageMsg = 0x20; // 手機 → 眼鏡：一頁文字（畫成圖片）
const int styledPageMsg = 0x22; // 手機 → 眼鏡：一頁文字，每行有自己的顏色（lens_text.dart）
const int headMsg = 0x13; // 眼鏡 → 手機：1=低頭、2=抬頭
const int recStartMsg = 0x30; // 手機 → 眼鏡：開始錄音（聲音用 0x05 / 0x06 傳回來）
const int recStopMsg = 0x31; // 手機 → 眼鏡：停止錄音
const int spkStartMsg = 0x40; // 手機 → 眼鏡：喇叭準備好，接著串流 PCM
const int spkStopMsg = 0x41; // 手機 → 眼鏡：關喇叭

const answerTimeout = Duration(seconds: 12); // 錄音最長幾秒（忘了按也會自動停）

const idleAfter = Duration(seconds: 20);

class MainApp extends StatefulWidget {
  const MainApp({super.key});

  @override
  MainAppState createState() => MainAppState();
}

class MainAppState extends State<MainApp>
    with SimpleFrameAppState, BrilliantVisionAppState {
  final _ai = AiService();

  Image? _image; // 手機畫面上顯示剛拍的照片
  bool _processing = false; // 處理中就不接受新的拍照
  String _mode = AiService.modes.first; // 目前模式（長按切換）

  /// 問過的答案（新的在最後）。每個答案是幾段文字，每段從新的一頁開始
  /// （學單字：第一段是翻譯、第二段是單字卡）
  final List<List<String>> _history = [];
  final List<int> _historyThemes = []; // 每個答案用當時模式的主題色
  int _histIdx = -1; // 目前看的是第幾個答案
  List<LensPage> _pages = []; // 目前答案切好的頁面
  int _pageIdx = 0; // 目前在第幾頁

  bool _answerVisible = false; // 鏡片上現在有沒有顯示答案
  bool _hiddenByHead = false; // 是不是因為低頭才隱藏的

  VocabStore? _vocab; // 單字庫（跟 TOEIC-Learning 同格式）
  ErrorLog? _errors; // 錯誤庫（跟 TOEIC-Learning 同格式）

  // 聽說練習
  final _speaking = SpeakingService();
  /// iOS 內建語音合成（AppDelegate.swift）：把題目念成 8 kHz 16-bit PCM，傳到眼鏡喇叭
  static const _tts = MethodChannel('halo/tts');
  Drill? _drill;
  bool _drillBusy = false; // 正在播題目
  bool _recording = false; // 正在錄你的回答
  Future<Uint8List>? _clip; // 這次錄音的結果（錄完才會有）
  Timer? _recTimer;
  bool _idle = false; // 現在是不是待機畫面

  // 單字複習（null ＝ 沒在複習）
  List<Map<String, String>>? _review;
  int _reviewIdx = 0;
  bool _reviewFlipped = false;
  int _remembered = 0;
  int _forgot = 0;

  Timer? _idleTimer; // 多久沒操作就進待機畫面
  Timer? _clockTimer; // 待機時每分鐘更新時間
  StreamSubscription<int>? _tapSubs;
  StreamSubscription<List<int>>? _headSubs;

  MainAppState() {
    Logger.root.level = Level.INFO;
    Logger.root.onRecord.listen((r) => debugPrint('${r.level.name}: ${r.message}'));
  }

  @override
  void initState() {
    super.initState();
    _loadVocab();
    tryScanAndConnectAndStart(andRun: true); // 自動連線並啟動眼鏡端程式
  }

  Future<void> _loadVocab() async {
    final dir = await getApplicationDocumentsDirectory();
    final store = VocabStore(File('${dir.path}/vocabulary.csv'));
    await store.load();
    setState(() {
      _vocab = store;
      _errors = ErrorLog(File('${dir.path}/error-log.md'));
    });
  }

  @override
  void dispose() {
    _stopExtras();
    super.dispose();
  }

  // ------------------------------------------------------------ 啟動 / 結束

  /// 眼鏡端程式啟動後呼叫。
  /// 範本在 Halo 上只會訂閱按鈕，點鏡腳和頭部手勢要自己訂閱。
  @override
  Future<void> onRun() async {
    final on = TxCode(value: 1).pack();

    _tapSubs?.cancel();
    _tapSubs = RxTap().attach(frame!.dataResponse).listen((taps) {
      final wasIdle = _activity();
      onTapGesture(taps, wasIdle: wasIdle);
    });
    await frame!.sendMessage(tapSubsMsg, on);

    _headSubs?.cancel();
    _headSubs = frame!.dataResponse
        .where((data) => data.length >= 2 && data[0] == headMsg)
        .listen((data) {
      _activity();
      onHead(data[1]);
    });
    await frame!.sendMessage(headSubsMsg, on);

    await show(_modeScreen);
    _activity();
  }

  @override
  Future<void> onCancel() async {
    _stopExtras();
  }

  void _stopExtras() {
    _tapSubs?.cancel();
    _headSubs?.cancel();
    _idleTimer?.cancel();
    _clockTimer?.cancel();
  }

  // ------------------------------------------------------------ 鏡片顯示

  /// 目前模式的主題色（調色盤編號）
  int get _theme => lensThemes[_mode]!;

  /// 傳一頁到鏡片：先傳版面（每行的位置和顏色），再一行一張圖
  Future<void> sendPage(LensPage page) async {
    if (frame == null) return;
    await frame!.sendMessage(styledPageMsg, page.pack());
    for (final sprite in page.sprites) {
      await frame!.sendMessage(styledPageMsg, sprite.pack());
    }
  }

  /// 顯示一段短訊息（不是答案），只顯示第一頁；total > 1 時底下畫頁數圓點。
  /// 樣式標記（[label]、[big]…）見 lens_text.dart
  Future<void> show(String text, {int number = 1, int total = 1}) async {
    final pages = await makePages(text, theme: _theme);
    if (pages.isEmpty) return clear();
    await sendPage(await withDots(pages.first, number, total, _theme));
  }

  String get _modeScreen {
    final hint = switch (_mode) {
      'Learn' => '按一下：拍照學單字',
      'Speak' => '按一下：開始聽說練習',
      _ => '按一下：拍照問 AI',
    };
    return '[label]模式\n[big]${AiService.modeLabels[_mode]}\n[hint]$hint';
  }

  /// 清空鏡片：傳一個空白純文字，眼鏡端 print_text 會先清畫面
  Future<void> clear() async {
    if (frame == null) return;
    await frame!.sendMessage(textMsg, TxPlainText(text: ' ').pack());
  }

  Future<void> showAnswerPage() async {
    await sendPage(_pages[_pageIdx]);
    _answerVisible = true;
  }

  /// 切到歷史裡的第 index 個答案，從第一頁開始看
  Future<void> openAnswer(int index) async {
    _histIdx = index;
    final theme = _historyThemes[index];
    final pages = [for (final part in _history[index]) ...await makePages(part, theme: theme)];
    _pages = [for (var k = 0; k < pages.length; k++) await withDots(pages[k], k + 1, pages.length, theme)];
    _pageIdx = 0;
    setState(() {});
    await showAnswerPage();
  }

  // ------------------------------------------------------------ 眼鏡按鈕

  /// 按眼鏡按鈕：按一下拍照問 AI、按兩下隱藏/再顯示、長按切換模式
  @override
  Future<void> onClick(ClickType type) async {
    _activity();
    if (_review != null) {
      _review = null; // 複習中按按鈕：結束複習，照常處理按鈕
    }
    switch (type) {
      case ClickType.single:
        if (_mode == 'Speak') {
          if (_recording) {
            await finishDrill();
          } else if (!_drillBusy) {
            await startDrill();
          }
        } else {
          startPipeline();
        }
      case ClickType.double:
        await toggleAnswer();
      case ClickType.long:
        await switchMode();
    }
  }

  /// 範本的點鏡腳回呼（Frame 才會用到；Halo 的點鏡腳走 onTapGesture）
  @override
  Future<void> onTap(int taps) async => onTapGesture(taps);

  Future<void> toggleAnswer() async {
    if (_answerVisible) {
      _answerVisible = false;
      await clear();
    } else if (_pages.isNotEmpty) {
      await showAnswerPage();
    } else {
      await show('[hint]還沒有答案');
    }
  }

  Future<void> switchMode() async {
    if (_recording) await _stopMic(); // 錄音中切模式：這題不算
    final i = AiService.modes.indexOf(_mode);
    setState(() => _mode = AiService.modes[(i + 1) % AiService.modes.length]);
    _answerVisible = false;
    await show(_modeScreen);
  }

  void startPipeline() {
    if (_processing) return; // 上一張還沒處理完，忽略
    _processing = true;
    capture().then(process); // capture() 由 BrilliantVisionAppState 提供
  }

  /// 拍到照片後的處理流程
  FutureOr<void> process((Uint8List, ImageMetadata) photo) async {
    final jpeg = photo.$1;
    try {
      setState(() => _image = Image.memory(jpeg, gaplessPlayback: true));
      await show('[label]${AiService.modeLabels[_mode]}\n思考中…');

      final answer = await _ai.ask(jpeg, _mode);

      final parts = [answer.word != null ? '[label]翻譯\n${answer.text}' : answer.text];
      final card = answer.word;
      if (card != null && _vocab != null) {
        final added = await _vocab!.add(card); // 學單字：存進單字庫
        parts.add(cardNew(card, added));
      }
      _history.add(parts);
      _historyThemes.add(_theme);
      await openAnswer(_history.length - 1);
    } catch (e) {
      _log.severe('處理照片失敗: $e');
      await show('[bad]出錯了\n[hint]請再試一次');
    } finally {
      _processing = false;
      _activity();
    }
  }

  // ------------------------------------------------------------ 點鏡腳：翻頁、看歷史

  Future<void> onTapGesture(int taps, {bool wasIdle = false}) async {
    if (_review != null) return reviewTap(taps);
    if (wasIdle && (_vocab?.due().isNotEmpty ?? false)) {
      return startReview(); // 待機畫面點鏡腳：開始複習單字
    }
    if (_history.isEmpty) return;
    if (taps == 1) {
      // 下一頁（最後一頁再點回第一頁）
      _pageIdx = (_pageIdx + 1) % _pages.length;
      await showAnswerPage();
    } else if (taps == 2 && _histIdx > 0) {
      await openAnswer(_histIdx - 1); // 較早的答案
    } else if (taps == 3 && _histIdx < _history.length - 1) {
      await openAnswer(_histIdx + 1); // 較新的答案
    }
  }

  // ------------------------------------------------------------ 頭部手勢

  Future<void> onHead(int gesture) async {
    if (_review != null) return; // 複習中不理會抬頭低頭
    if (gesture == 1 && _answerVisible) {
      // 低頭：先藏起來
      _hiddenByHead = true;
      _answerVisible = false;
      await clear();
    } else if (gesture == 2 && _hiddenByHead) {
      // 抬頭：再出現
      _hiddenByHead = false;
      await showAnswerPage();
    }
  }

  // ------------------------------------------------------------ 聽說練習

  /// 把聲音送到眼鏡喇叭：每 25 ms 送 400 bytes（8 kHz 16-bit），官方 audio_clip_pcm 的做法
  Future<void> speakerPlay(Uint8List pcm) async {
    await frame!.sendMessage(spkStartMsg, TxCode(value: 1).pack());
    const chunkBytes = 400;
    for (var offset = 0; offset < pcm.length; offset += chunkBytes) {
      final sw = Stopwatch()..start();
      final end = (offset + chunkBytes).clamp(0, pcm.length);
      await frame!.sendAudio(pcm.sublist(offset, end));
      final wait = 25 - sw.elapsedMilliseconds;
      if (wait > 0) await Future.delayed(Duration(milliseconds: wait));
    }
    await Future.delayed(const Duration(milliseconds: 300)); // 等最後一段播完
    await frame!.sendMessage(spkStopMsg, TxCode(value: 1).pack());
  }

  Future<void> startDrill() async {
    if (frame == null) return;
    _drillBusy = true;
    try {
      final drill = _speaking.nextDrill(_vocab?.rows ?? const []);
      _drill = drill;
      final asset = drill.audioAsset;
      final pcm = asset != null
          ? (await rootBundle.load(asset)).buffer.asUint8List()
          : await _tts.invokeMethod<Uint8List>('pcm', {'text': drill.question}) ?? Uint8List(0);

      // 規範：作答前不顯示題目文字，只說「聽題目」
      await show('[label]聽說練習\n聽題目…\n[hint]骨傳導播放中');
      await speakerPlay(pcm);

      await show('[label]換你回答\n[big]用英文說\n[hint]說完按一下');
      _clip = RxAudio().attach(frame!.dataResponse).first; // 錄完會收到整段聲音
      await frame!.sendMessage(recStartMsg, TxCode(value: 1).pack());
      _recording = true;
      _recTimer = Timer(answerTimeout, () {
        if (_recording) finishDrill(); // 忘了按也會自動停
      });
    } finally {
      _drillBusy = false;
    }
  }

  /// 停止錄音，拿回整段聲音
  Future<Uint8List> _stopMic() async {
    _recording = false;
    _recTimer?.cancel();
    await frame!.sendMessage(recStopMsg, TxCode(value: 1).pack());
    try {
      return await _clip!.timeout(const Duration(seconds: 5));
    } catch (_) {
      return Uint8List(0);
    }
  }

  Future<void> finishDrill() async {
    final clip = await _stopMic();
    final drill = _drill!;
    if (clip.isEmpty) {
      await show('[bad]沒有錄到聲音\n[hint]再按一下重來');
      return;
    }

    await show('[label]聽說練習\n辨識中…');
    final String answer;
    try {
      answer = await _speaking.transcribe(clip, drill);
    } on SttException catch (e) {
      _log.warning('語音辨識失敗：$e');
      await show('[bad]${e.message}\n[hint]再按一下重來');
      return;
    }
    if (answer.isEmpty) {
      await show('[bad]沒聽清楚\n[hint]再按一下重來');
      return;
    }

    await show('[label]聽說練習\n批改中…');
    final result = await _speaking.check(drill.question, answer, drill);

    final mark = result.graded && !result.correct ? '[bad]' : '';
    final parts = ['[label]題目\n${drill.question}', '[label]你說\n$mark$answer'];
    if (!result.graded) {
      // AI 批改還沒接上：只給參考說法，不記錯誤庫、不改熟練度
      parts.add('[label]參考說法\n[accent]${result.corrected}');
      parts.add('${result.explanation}\n[hint]AI 批改還沒接上，這題不計分');
    } else if (result.correct) {
      parts.add('[good]很好！\n${result.explanation}');
    } else {
      final id = await _errors!.add(
        source: 'Speaking', category: result.category,
        original: answer, corrected: result.corrected,
        explanation: result.explanation, relatedGrammar: result.relatedGrammar,
      );
      parts.add('[label]更好的說法\n[good]${result.corrected}');
      parts.add('[label]錯在哪\n${result.explanation}\n[hint]已記進錯誤庫 $id');
    }
    if (_vocab != null && result.graded) {
      await updateSkills(_vocab!, drill.word, listening: result.understood, speaking: result.correct);
    }

    _history.add(parts);
    _historyThemes.add(_theme);
    await openAnswer(_history.length - 1);
    _activity();
  }

  // ------------------------------------------------------------ 單字複習（走路複習）

  Future<void> startReview() async {
    _review = _vocab!.due();
    _reviewIdx = 0;
    _reviewFlipped = false;
    _remembered = 0;
    _forgot = 0;
    await showReviewCard();
  }

  Future<void> showReviewCard() async {
    final row = _review![_reviewIdx];
    await show(_reviewFlipped ? cardBack(row) : cardFront(row),
        number: _reviewIdx + 1, total: _review!.length);
  }

  Future<void> reviewTap(int taps) async {
    if (!_reviewFlipped) {
      _reviewFlipped = true; // 正面：點一下翻面
      return showReviewCard();
    }
    if (taps != 1 && taps != 2) return;
    final remembered = taps == 1; // 點一下＝記得、點兩下＝忘了
    await _vocab!.review(_review![_reviewIdx], remembered);
    remembered ? _remembered++ : _forgot++;

    _reviewIdx++;
    _reviewFlipped = false;
    if (_reviewIdx < _review!.length) {
      await showReviewCard();
    } else {
      _review = null;
      await show('[label]複習完成\n[big]$_remembered / ${_remembered + _forgot}\n[sub]記得 $_remembered　忘了 $_forgot');
    }
    setState(() {});
  }

  // ------------------------------------------------------------ 待機畫面

  /// 有任何操作就呼叫：重新計時，閒置太久就顯示待機畫面。
  /// 回傳「這次操作之前是不是待機畫面」
  bool _activity() {
    final wasIdle = _idle;
    _idle = false;
    _clockTimer?.cancel();
    _idleTimer?.cancel();
    _idleTimer = Timer(idleAfter, () {
      if (_review != null || _recording || _drillBusy) return; // 複習、聽說練習中不要跳回待機畫面
      _idle = true;
      showIdle();
      // 對齊下一分鐘再開始每分鐘更新
      final now = DateTime.now();
      // 存進 _clockTimer，有操作時才會一起被取消（不然舊的計時器會蓋掉答案）
      _clockTimer = Timer(Duration(seconds: 60 - now.second), () {
        showIdle();
        _clockTimer = Timer.periodic(const Duration(minutes: 1), (_) => showIdle());
      });
    });
    return wasIdle;
  }

  Future<void> showIdle() async {
    if (_processing || _review != null || _recording || _drillBusy) return;
    final now = DateTime.now();
    final time = '${now.hour.toString().padLeft(2, '0')}:'
        '${now.minute.toString().padLeft(2, '0')}';
    final due = _vocab?.due().length ?? 0;
    final status = batteryLevel > 0 ? '${AiService.modeLabels[_mode]}　電量 $batteryLevel%' : AiService.modeLabels[_mode]!;
    final lines = [
      '[big]$time',
      '[sub]$status',
      if (due > 0) ...['[accent]待複習 $due 字', '[hint]點鏡腳開始'],
    ];
    _answerVisible = false;
    await show(lines.join('\n'));
  }

  // ------------------------------------------------------------ 手機畫面

  @override
  Widget build(BuildContext context) {
    final answer = _histIdx >= 0 ? _history[_histIdx].map(lensPlainText).join('\n\n') : '';
    final vocabCount = _vocab?.rows.length ?? 0;
    final dueCount = _vocab?.due().length ?? 0;
    return MaterialApp(
      title: 'Halo Vision',
      theme: ThemeData.dark(),
      home: Scaffold(
        appBar: AppBar(title: const Text('Halo Vision'), actions: [getBatteryWidget()]),
        drawer: getCameraDrawer(),
        body: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Text('模式：${AiService.modeLabels[_mode]}'),
            Text('單字庫 $vocabCount 字・今天待複習 $dueCount 字',
                style: const TextStyle(color: Colors.grey)),
            const SizedBox(height: 8),
            _image ?? const Text('按眼鏡按鈕拍照'),
            const Divider(),
            if (_history.isNotEmpty)
              Text('第 ${_histIdx + 1}/${_history.length} 個答案',
                  style: const TextStyle(color: Colors.grey)),
            Text(answer),
          ],
        ),
        floatingActionButton: getFloatingActionButtonWidget(
            const Icon(Icons.camera_alt), const Icon(Icons.cancel)),
        persistentFooterButtons: getFooterButtonsWidget(),
      ),
    );
  }
}
