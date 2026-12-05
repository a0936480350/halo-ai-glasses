import AVFoundation
import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  private let tts = HaloTts()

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
