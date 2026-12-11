import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:halo_app/speaking.dart';
import 'package:integration_test/integration_test.dart';

/// 跑真的 iOS 語音辨識（AppDelegate.swift 的 HaloStt）：
///   flutter test integration_test/stt_test.dart -d <裝置>
/// 輸入是寫好的題目語音 q1.pcm（8 kHz 16-bit，跟眼鏡麥克風同格式）。
/// 第一次會跳「語音辨識」權限，要按允許（每次跑都會重裝 App）。
///
/// iOS 模擬器沒有語音辨識模型（kLSRErrorDomain 300，連 Apple 伺服器也不行），
/// 所以在模擬器上只驗證「失敗會乾淨地回成 SttException、鏡片有訊息可顯示」；
/// 真的轉文字要在 iPhone 實機跑。
Future<bool> runningOnSimulator() async {
  final info = await const MethodChannel('halo/stt').invokeMapMethod<String, Object?>('info');
  return info?['simulator'] == true;
}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('iOS 語音辨識：題目語音轉回英文（實機）／失敗回 SttException（模擬器）', (tester) async {
    final pcm = (await rootBundle.load('assets/drills/q1.pcm')).buffer.asUint8List();
    if (await runningOnSimulator()) {
      final error = await const IosSpeechToText()
          .transcribe(pcm, hints: ['attend'])
          .then<Object?>((_) => null, onError: (Object e) => e);
      debugPrint('模擬器 STT：$error');
      if (error != null) {
        expect(error, isA<SttException>());
        expect((error as SttException).message, isNotEmpty);
        return;
      }
    }
    final text = await const IosSpeechToText().transcribe(pcm, hints: ['attend']);
    debugPrint('STT 結果：$text');
    expect(text.toLowerCase(), contains('attend'));
    expect(text.toLowerCase(), contains('meeting'));
  });

  testWidgets('iOS 語音辨識：沒說話回傳空字串（實機；模擬器略過）', (tester) async {
    if (await runningOnSimulator()) return;
    final silence = Uint8List(8000 * 2); // 1 秒靜音
    expect(await const IosSpeechToText().transcribe(silence), isEmpty);
  });
}
