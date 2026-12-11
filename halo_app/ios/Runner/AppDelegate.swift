import AVFoundation
import Flutter
import Speech
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  private let tts = HaloTts()
  private let stt = HaloStt()

  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    if let registrar = engineBridge.pluginRegistry.registrar(forPlugin: "HaloTts") {
      tts.register(with: registrar.messenger())
    }
    if let registrar = engineBridge.pluginRegistry.registrar(forPlugin: "HaloStt") {
      stt.register(with: registrar.messenger())
    }
  }
}

/// 聽說練習的題目語音：用 iOS 內建語音合成（免費、離線）把英文題目念出來，
/// 轉成眼鏡喇叭要的 8 kHz 16-bit 單聲道 PCM 回傳給 Flutter（channel `halo/tts`，method `pcm`）。
final class HaloTts: NSObject {
  private let synthesizer = AVSpeechSynthesizer()
  private let target = AVAudioFormat(
    commonFormat: .pcmFormatInt16, sampleRate: 8000, channels: 1, interleaved: true)!

  func register(with messenger: FlutterBinaryMessenger) {
    let channel = FlutterMethodChannel(name: "halo/tts", binaryMessenger: messenger)
    channel.setMethodCallHandler { [weak self] call, result in
      guard let self, call.method == "pcm",
        let args = call.arguments as? [String: Any],
        let text = args["text"] as? String
      else {
        result(FlutterMethodNotImplemented)
        return
      }
      self.render(text) { data in result(FlutterStandardTypedData(bytes: data)) }
    }
  }

  private func render(_ text: String, done: @escaping (Data) -> Void) {
    let utterance = AVSpeechUtterance(string: text)
    utterance.voice = AVSpeechSynthesisVoice(language: "en-US")
    utterance.rate = AVSpeechUtteranceDefaultSpeechRate * 0.9  // 稍微慢一點，聽力題比較清楚

    var output = Data()
    var converter: AVAudioConverter?
    var finished = false

    synthesizer.write(utterance) { [target] buffer in
      guard let pcm = buffer as? AVAudioPCMBuffer else { return }
      if pcm.frameLength == 0 {  // 最後一段是空的：念完了
        if !finished {
          finished = true
          DispatchQueue.main.async { done(output) }
        }
        return
      }
      if converter == nil { converter = AVAudioConverter(from: pcm.format, to: target) }
      let capacity = AVAudioFrameCount(Double(pcm.frameLength) * target.sampleRate / pcm.format.sampleRate) + 32
      guard let converter, let converted = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity)
      else { return }

      var consumed = false
      var error: NSError?
      converter.convert(to: converted, error: &error) { _, status in
        if consumed {
          status.pointee = .noDataNow
          return nil
        }
        consumed = true
        status.pointee = .haveData
        return pcm
      }
      if error == nil, let channel = converted.int16ChannelData {
        output.append(UnsafeBufferPointer(start: channel[0], count: Int(converted.frameLength)))
      }
    }
  }
}

/// 聽說練習的語音轉文字：用 iOS 內建語音辨識（Speech framework，免費）把眼鏡麥克風錄到的回答轉成英文。
/// channel `halo/stt`，method `transcribe`，參數 pcm（16-bit 單聲道）、sampleRate、locale、hints、allowServer。
/// 回傳辨識出的句子（沒聽到話回傳空字串）；失敗回 FlutterError（code：denied／unavailable／failed）。
final class HaloStt: NSObject {
  private let core = SpeechCore()

  func register(with messenger: FlutterBinaryMessenger) {
    let channel = FlutterMethodChannel(name: "halo/stt", binaryMessenger: messenger)
    channel.setMethodCallHandler { [weak self] call, result in
      if call.method == "info" {  // 測試用：是不是模擬器（模擬器沒有語音辨識模型）
        #if targetEnvironment(simulator)
          result(["simulator": true])
        #else
          result(["simulator": false])
        #endif
        return
      }
      guard let self, call.method == "transcribe",
        let args = call.arguments as? [String: Any],
        let pcm = args["pcm"] as? FlutterStandardTypedData
      else {
        result(FlutterMethodNotImplemented)
        return
      }
      self.core.transcribe(
        pcm: pcm.data,
        sampleRate: (args["sampleRate"] as? NSNumber)?.doubleValue ?? 8000,
        locale: args["locale"] as? String ?? "en-US",
        hints: args["hints"] as? [String] ?? [],
        allowServer: args["allowServer"] as? Bool ?? true
      ) { outcome in
        switch outcome {
        case .success(let text): result(text)
        case .failure(let failure):
          result(FlutterError(code: failure.code, message: failure.message, details: failure.detail))
        }
      }
    }
  }
}

// SPEECH_CORE_BEGIN（不依賴 Flutter，tools/stt_check.swift 會抽出這段在 macOS 上測）
struct SpeechFailure: Error {
  let code: String  // denied／unavailable／failed
  let message: String  // 直接顯示在鏡片上的中文
  var detail: String? = nil  // 系統的錯誤（除錯用）
}

final class SpeechCore {
  private var task: SFSpeechRecognitionTask?

  func transcribe(
    pcm: Data, sampleRate: Double, locale: String, hints: [String], allowServer: Bool,
    done: @escaping (Result<String, SpeechFailure>) -> Void
  ) {
    authorize { granted in
      guard granted else {
        done(.failure(SpeechFailure(code: "denied", message: "沒有語音辨識權限\n到設定 → Halo 打開")))
        return
      }
      self.recognize(pcm: pcm, sampleRate: sampleRate, locale: locale, hints: hints, allowServer: allowServer, done: done)
    }
  }

  private func authorize(_ done: @escaping (Bool) -> Void) {
    switch SFSpeechRecognizer.authorizationStatus() {
    case .authorized: done(true)
    case .notDetermined:
      SFSpeechRecognizer.requestAuthorization { status in
        DispatchQueue.main.async { done(status == .authorized) }
      }
    default: done(false)
    }
  }

  private func recognize(
    pcm: Data, sampleRate: Double, locale: String, hints: [String], allowServer: Bool,
    forceServer: Bool = false,
    done: @escaping (Result<String, SpeechFailure>) -> Void
  ) {
    guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: locale)), recognizer.isAvailable else {
      done(.failure(SpeechFailure(code: "unavailable", message: "語音辨識暫時不能用")))
      return
    }
    let onDevice = recognizer.supportsOnDeviceRecognition && !forceServer
    guard onDevice || allowServer else {
      done(.failure(SpeechFailure(code: "unavailable", message: "這支手機不能離線辨識英文")))
      return
    }

    // 錄音寫成暫存 WAV 再交給辨識（格式交給系統轉，最穩）
    let url = FileManager.default.temporaryDirectory.appendingPathComponent("halo-answer-\(UUID().uuidString).wav")
    do {
      try SpeechCore.wav(pcm: pcm, sampleRate: Int(sampleRate)).write(to: url)
    } catch {
      done(.failure(SpeechFailure(code: "failed", message: "語音辨識失敗")))
      return
    }

    let request = SFSpeechURLRecognitionRequest(url: url)
    request.shouldReportPartialResults = false
    request.requiresOnDeviceRecognition = onDevice  // 能在手機上辨識就不上網
    request.contextualStrings = hints  // 這題的單字，比較不會聽錯
    if #available(iOS 16, macOS 13, *) { request.addsPunctuation = true }

    var finished = false
    let finish: (Result<String, SpeechFailure>) -> Void = { outcome in
      DispatchQueue.main.async {
        guard !finished else { return }
        finished = true
        self.task = nil
        try? FileManager.default.removeItem(at: url)
        done(outcome)
      }
    }
    // 保險：系統一直不回就當作沒聽到
    DispatchQueue.main.asyncAfter(deadline: .now() + 20) { [weak self] in
      guard !finished else { return }
      self?.task?.cancel()
      finish(.success(""))
    }

    task = recognizer.recognitionTask(with: request) { result, error in
      if let result, result.isFinal {
        finish(.success(result.bestTranscription.formattedString))
      } else if let error {
        let ns = error as NSError
        // 1110 = 沒偵測到說話；201 = 被取消
        if ns.code == 1110 || ns.code == 201 || ns.code == 301 {
          finish(.success(result?.bestTranscription.formattedString ?? ""))
        } else if onDevice && allowServer && ns.domain == "kLSRErrorDomain" {
          // 手機上的離線模型還沒準備好（還沒下載、模擬器沒有）：改用 Apple 伺服器辨識一次
          DispatchQueue.main.async {
            guard !finished else { return }
            finished = true
            self.task = nil
            try? FileManager.default.removeItem(at: url)
            self.recognize(
              pcm: pcm, sampleRate: sampleRate, locale: locale, hints: hints, allowServer: true,
              forceServer: true, done: done)
          }
        } else {
          finish(.failure(SpeechFailure(
            code: "failed", message: "語音辨識失敗", detail: "\(ns.domain) \(ns.code): \(ns.localizedDescription)")))
        }
      }
    }
  }

  /// 16-bit 單聲道 PCM 加上 WAV 檔頭
  static func wav(pcm: Data, sampleRate: Int) -> Data {
    var d = Data()
    func u32(_ v: Int) { var x = UInt32(v).littleEndian; d.append(Data(bytes: &x, count: 4)) }
    func u16(_ v: Int) { var x = UInt16(v).littleEndian; d.append(Data(bytes: &x, count: 2)) }
    d.append(contentsOf: Array("RIFF".utf8)); u32(36 + pcm.count)
    d.append(contentsOf: Array("WAVEfmt ".utf8)); u32(16); u16(1); u16(1)
    u32(sampleRate); u32(sampleRate * 2); u16(2); u16(16)
    d.append(contentsOf: Array("data".utf8)); u32(pcm.count)
    d.append(pcm)
    return d
  }
}
// SPEECH_CORE_END
