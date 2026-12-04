import 'dart:async';
import 'dart:typed_data';

import 'package:brilliant_msg/rx/click.dart';
import 'package:brilliant_msg/rx/tap.dart';
import 'package:brilliant_msg/tx/code.dart';
import 'package:brilliant_msg/tx/plain_text.dart';
import 'package:brilliant_msg/tx/text_page.dart';
import 'package:flutter/material.dart';
import 'package:logging/logging.dart';
import 'package:simple_brilliant_app/brilliant_vision_app.dart';
import 'package:simple_brilliant_app/simple_brilliant_app.dart';

import 'ai_service.dart';
import 'lens_text.dart';

// 「拍照 → 問 AI → 在鏡片顯示結果」
// 以官方範本 simple_brilliant_app/template/brilliant_vision_app 為基礎改寫，
// 邏輯跟電腦端的 ~/Developer/Halo/sim_phone.py 一樣（那邊可以先用模擬器測）。
//
// 操作：
//   眼鏡按鈕  按一下 → 拍照問 AI ／ 按兩下 → 隱藏、再顯示 ／ 長按 → 切換模式
//   點鏡腳    點一下 → 下一頁 ／ 點兩下 → 較早的答案 ／ 點三下 → 較新的答案
//   頭部      低頭 → 暫時隱藏答案 ／ 抬頭 → 答案再出現
//   閒置 20 秒 → 待機畫面（時間、模式、電量）

void main() => runApp(const MainApp());

final _log = Logger('MainApp');

// 訊息代碼：要跟 assets/frame_app.lua 一致
const int textMsg = 0x0a; // 手機 → 眼鏡：純文字（這裡只拿來清畫面）
const int tapSubsMsg = 0x10; // 手機 → 眼鏡：訂閱點鏡腳
const int headSubsMsg = 0x14; // 手機 → 眼鏡：訂閱抬頭/低頭
const int textPageMsg = 0x20; // 手機 → 眼鏡：一頁文字（畫成圖片）
const int pageInfoMsg = 0x21; // 手機 → 眼鏡：頁碼
const int headMsg = 0x13; // 眼鏡 → 手機：1=低頭、2=抬頭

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

  final List<String> _history = []; // 問過的答案（新的在最後）
  int _histIdx = -1; // 目前看的是第幾個答案
  List<PageData> _pages = []; // 目前答案切好的頁面
  int _pageIdx = 0; // 目前在第幾頁

  bool _answerVisible = false; // 鏡片上現在有沒有顯示答案
  bool _hiddenByHead = false; // 是不是因為低頭才隱藏的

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
    tryScanAndConnectAndStart(andRun: true); // 自動連線並啟動眼鏡端程式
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
      _activity();
      onTapGesture(taps);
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

    await show('${AiService.modeLabels[_mode]}\n按一下：問 AI');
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

  /// 傳一頁到鏡片：先傳版面，再一行一張圖，最後傳頁碼
  Future<void> sendPage(PageData page, int number, int total) async {
    if (frame == null) return;
    await frame!.sendMessage(textPageMsg, page.pack());
    for (final sprite in page.rasterizedSprites) {
      await frame!.sendMessage(textPageMsg, sprite.pack());
    }
    await frame!.sendMessage(pageInfoMsg, TxCode(value: (number << 4) | total).pack());
  }

  /// 顯示一段短訊息（不是答案），只顯示第一頁
  Future<void> show(String text) async {
    final pages = await makePages(text);
    if (pages.isEmpty) return clear();
    await sendPage(pages.first, 1, 1);
  }

  /// 清空鏡片：傳一個空白純文字，眼鏡端 print_text 會先清畫面
  Future<void> clear() async {
    if (frame == null) return;
    await frame!.sendMessage(textMsg, TxPlainText(text: ' ').pack());
  }

  Future<void> showAnswerPage() async {
    final total = _pages.length.clamp(1, 15); // 頁碼只有 4 bits
    await sendPage(_pages[_pageIdx], _pageIdx + 1, total);
    _answerVisible = true;
  }

  /// 切到歷史裡的第 index 個答案，從第一頁開始看
  Future<void> openAnswer(int index) async {
    _histIdx = index;
    _pages = await makePages(_history[index]);
    _pageIdx = 0;
    setState(() {});
    await showAnswerPage();
  }

  // ------------------------------------------------------------ 眼鏡按鈕

  /// 按眼鏡按鈕：按一下拍照問 AI、按兩下隱藏/再顯示、長按切換模式
  @override
  Future<void> onClick(ClickType type) async {
    _activity();
    switch (type) {
      case ClickType.single:
        startPipeline();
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
      await show('還沒有答案');
    }
  }

  Future<void> switchMode() async {
    final i = AiService.modes.indexOf(_mode);
    setState(() => _mode = AiService.modes[(i + 1) % AiService.modes.length]);
    _answerVisible = false;
    await show(AiService.modeLabels[_mode]!);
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
      await show('思考中…');

      final answer = await _ai.ask(jpeg, _mode);

      _history.add(answer);
      await openAnswer(_history.length - 1);
    } catch (e) {
      _log.severe('處理照片失敗: $e');
      await show('出錯了，請再試一次');
    } finally {
      _processing = false;
      _activity();
    }
  }

  // ------------------------------------------------------------ 點鏡腳：翻頁、看歷史

  Future<void> onTapGesture(int taps) async {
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

  // ------------------------------------------------------------ 待機畫面

  /// 有任何操作就呼叫：重新計時，閒置太久就顯示待機畫面
  void _activity() {
    _clockTimer?.cancel();
    _idleTimer?.cancel();
    _idleTimer = Timer(idleAfter, () {
      showIdle();
      // 對齊下一分鐘再開始每分鐘更新
      final now = DateTime.now();
      Timer(Duration(seconds: 60 - now.second), () {
        showIdle();
        _clockTimer = Timer.periodic(const Duration(minutes: 1), (_) => showIdle());
      });
    });
  }

  Future<void> showIdle() async {
    if (_processing) return;
    final now = DateTime.now();
    final time = '${now.hour.toString().padLeft(2, '0')}:'
        '${now.minute.toString().padLeft(2, '0')}';
    final battery = batteryLevel > 0 ? '電量 $batteryLevel%' : '';
    _answerVisible = false;
    await show('$time\n${AiService.modeLabels[_mode]}\n$battery');
  }

  // ------------------------------------------------------------ 手機畫面

  @override
  Widget build(BuildContext context) {
    final answer = _histIdx >= 0 ? _history[_histIdx] : '';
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
