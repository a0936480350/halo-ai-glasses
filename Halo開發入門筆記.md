# Halo 開發入門筆記

> 建立：2026-12-04　｜　環境：Mac + Xcode 26.6 + VS Code + Flutter 3.50.1
> 資料來源：官方文件 docs.brilliant.xyz、GitHub brilliantlabsAR/brilliant_sdk、已安裝的 SDK 原始碼

---

## 1. 架構：眼鏡是「配件」，大腦在手機

```
┌──────────── 手機（Flutter App）────────────┐        ┌──────── Halo 眼鏡 ────────┐
│ 主要邏輯、呼叫 AI、存資料、畫面            │  BLE   │ Zephyr OS + Lua 5.4       │
│ simple_brilliant_app / brilliant_sdk      │ ◀────▶ │ frame_app.lua（事件迴圈） │
│                                           │        │ 顯示 / 相機 / 麥克風 / IMU │
└───────────────────────────────────────────┘        └───────────────────────────┘
```

- 眼鏡**沒有 App 商店、不能裝 App**。手機 App 連上後，把 Lua 檔傳上去執行。
- 眼鏡開機會自動執行 `/main.lua`（如果有的話）。
- 兩邊只靠藍牙 BLE 溝通，三種方式：
  1. **直接送 Lua 字串**：`device.sendString('frame.display.text("Hi", 1, 1)')`
  2. **原始資料**：眼鏡端 `frame.bluetooth.send()` / `frame.bluetooth.receive_callback()`
  3. **型別訊息**（`brilliant_msg`）：每則訊息第一個 byte 是「訊息代碼」，大資料自動切塊再組回。**實際開發都用這個。**

### 記憶體很小
| 項目 | 大小 |
|---|---|
| 檔案空間 | 約 120 KB |
| Lua 記憶體 | 約 690 KB |
| 相機緩衝 | 128 KB（獨立） |

→ 眼鏡端只做「顯示、拍照、收事件」，運算都丟回手機。

### 硬體
| 項目 | 規格 |
|---|---|
| 顯示 | 彩色 OLED，可畫範圍 256×256，座標 **1～256** |
| 相機 | 640×480 彩色 |
| 麥克風 / 喇叭 | 雙麥克風 / 骨傳導立體聲 |
| 感測器 | 加速度計（可偵測點鏡腳）、電子羅盤 |
| 按鈕 | 一顆，左鏡腳下方。長按 1 秒=long、2 秒關機、5 秒配對、15 秒運輸模式 |
| 藍牙 | BLE 5.3，最多記住 5 台裝置 |

---

## 2. Lua 速成（對照 C# / Swift）

| 概念 | C# | Swift | Lua |
|---|---|---|---|
| 註解 | `// 註解` | `// 註解` | `-- 註解` |
| 宣告變數 | `var x = 1;` | `var x = 1` | `local x = 1`（**不寫 local 就是全域**） |
| 常數 | `const int X = 1;` | `let x = 1` | 沒有，靠命名習慣 `X = 1` |
| 空值 | `null` | `nil` | `nil` |
| 不等於 | `!=` | `!=` | `~=` |
| 且 / 或 / 非 | `&& \|\| !` | `&& \|\| !` | `and or not` |
| 字串串接 | `a + b` | `a + b` | `a .. b` |
| 字串長度 | `s.Length` | `s.count` | `#s` |
| if | `if (x > 1) { }` | `if x > 1 { }` | `if x > 1 then ... end` |
| else if | `else if` | `else if` | `elseif`（**連在一起**） |
| for 迴圈 | `for (int i=1;i<=3;i++)` | `for i in 1...3` | `for i = 1, 3 do ... end` |
| while | `while (ok) { }` | `while ok { }` | `while ok do ... end` |
| 函式 | `int Add(int a,int b){return a+b;}` | `func add(a:Int,b:Int)->Int{a+b}` | `function add(a, b) return a + b end` |
| 陣列 | `new[]{10,20}` | `[10, 20]` | `{10, 20}`（**索引從 1 開始！**） |
| 字典 | `new Dictionary<,>()` | `["k": 1]` | `{k = 1}`，讀 `t.k` 或 `t["k"]` |
| 迴圈陣列 | `foreach (var v in arr)` | `for v in arr` | `for i, v in ipairs(arr) do` |
| 迴圈字典 | `foreach (var kv in dict)` | `for (k, v) in dict` | `for k, v in pairs(t) do` |
| try/catch | `try { } catch { }` | `do { try } catch { }` | `local ok, err = pcall(func)` |
| 多回傳值 | tuple | tuple | 原生支援：`return a, b` |
| 物件方法 | `obj.Do()` | `obj.do()` | `obj:do()`（冒號＝自動傳 self） |
| 模組 | `using X;` | `import X` | `local x = require('x')` |

### 最容易踩的坑
1. **陣列從 1 開始**，螢幕座標也從 1 開始。
2. **忘了寫 `local`** 就變全域變數，容易互相覆蓋。
3. 只有 `nil` 和 `false` 是假，**`0` 和 `""` 都是真**（跟 C# / Swift 不同）。
4. **Lua 檔不要寫中文**（連註解都不行），模擬器會報 latin-1 錯誤。

---

## 3. 眼鏡端常用 API

### 顯示
```lua
frame.display.clear()                               -- 清畫面（可傳顏色，如 0x000000）
frame.display.text("Hello", 50, 110, 0xFFFFFF)      -- 文字、x、y、顏色(0xRRGGBB)
frame.display.rect(...) / line(...) / circle(...)   -- 畫圖形
frame.display.bitmap(x, y, width, format, offset, data)
frame.display.brightness(level)
-- Halo 畫完就顯示，不需要 show()（呼叫也沒關係，是空動作）
```

### 拍照（已對照 SDK 原始碼 camera.lua 確認）
```lua
frame.camera.capture { resolution = 640, quality = 'MEDIUM' }  -- 開始拍
while not frame.camera.image_ready() do frame.sleep(0.005) end -- 等拍好
local chunk = frame.camera.read(240)  -- 一次讀一段 JPEG，讀完回傳 nil
-- 一段一段用 frame.bluetooth.send() 傳回手機
-- 實務上直接用官方 camera.min.lua 的 camera.capture_and_send()
```

### 按鈕與點擊
```lua
frame.button.single(function() print("click") end)  -- 另有 double / long
frame.imu.tap_callback(function(kind) print(kind) end)  -- kind = 'single' / 'double' / 'triple'
local d = frame.imu.direction()   -- 頭部方向：pitch / roll / heading
```

### 藍牙
```lua
frame.bluetooth.send(data)                    -- 傳給手機
frame.bluetooth.receive_callback(function(data) ... end)
frame.bluetooth.max_length()                  -- 一次最多傳幾 byte
frame.bluetooth.is_connected()
```

### 系統
```lua
frame.battery_level()   frame.sleep(秒)   frame.memory()
frame.HARDWARE_VERSION  -- "Frame" 或 Halo，官方範本用它分辨機型
```

### 其他
- 麥克風：`frame.microphone.start / read / stop`（PCM 或 LC3）
- 喇叭：`frame.speaker.*`、音效 `frame.sound.play()`
- iPhone 通知：`frame.ancs.*`（需加密配對）

---

## 4. 手機端：Flutter 連線

### 套件
| 套件 | 用途 |
|---|---|
| `brilliant_ble` | 底層藍牙：`BrilliantBluetooth.scan()` / `connect()` / `reconnect()` |
| `brilliant_msg` | 型別訊息：`TxPlainText`、`TxCameraSettings`、`RxPhoto`… |
| `simple_brilliant_app` | **入門用這個**，連線、傳 Lua、拍照都包好了 |

### iOS 設定（已在 halo_app 做好）
- `ios/Runner/Info.plist` 加 `NSBluetoothAlwaysUsageDescription`（藍牙權限說明）
- `pubspec.yaml` 的 `assets:` 列出要傳上眼鏡的 Lua 檔

### 連線流程
1. 眼鏡接磁吸充電線（或長按按鈕 5 秒）→ 進入配對模式
2. App 呼叫 `tryScanAndConnectAndStart(andRun: true)` → 掃描、連線、上傳 Lua、開始執行
3. 手機跳出藍牙配對請求 → 接受
4. 之後用 `frame!.sendMessage(代碼, 訊息.pack())` 溝通

> ⚠️ 官方 Noa App 的 iOS 版還沒上架；iOS 的連線只能用自己的 App 測。
> ⚠️ 手機↔眼鏡的藍牙沒有模擬器，要等實機。

### 訊息代碼（手機和眼鏡兩邊要一致）
| 方向 | 代碼 | 用途 |
|---|---|---|
| 手機 → 眼鏡 | `0x0a` | 顯示文字 |
| 手機 → 眼鏡 | `0x0d` | 拍照設定（叫眼鏡拍照） |
| 手機 → 眼鏡 | `0x10` | 訂閱點鏡腳（Halo 範本不會自動訂，要自己送） |
| 手機 → 眼鏡 | `0x11` | 訂閱按鈕 |
| 手機 → 眼鏡 | `0x14` | 訂閱抬頭/低頭（自訂） |
| 手機 → 眼鏡 | `0x20` | 一頁文字，畫成圖片傳（中文靠這個，自訂） |
| 手機 → 眼鏡 | `0x21` | 頁碼，值 = 頁 << 4 \| 總頁數（自訂） |
| 手機 → 眼鏡 | `0x30` / `0x31` | 開始 / 停止錄音（同官方 audio_clip_pcm） |
| 手機 → 眼鏡 | `0x40` / `0x41` | 喇叭準備 / 關閉；聲音本身走另一條藍牙音訊通道（`sendAudio`，每 25 ms 送 400 bytes） |
| 眼鏡 → 手機 | `0x05` / `0x06` | 麥克風聲音 / 錄音結束（8 kHz 16-bit 單聲道 PCM） |
| 眼鏡 → 手機 | `0x09` | 點鏡腳（1/2/3 下） |
| 眼鏡 → 手機 | `0x0B` | 按鈕（1=按一下、2=按兩下、3=長按） |
| 眼鏡 → 手機 | `0x0c` | 電量 % |
| 眼鏡 → 手機 | `0x13` | 頭部手勢（1=低頭、2=抬頭，自訂） |
| 眼鏡 → 手機 | `0x07` / `0x08` | 照片資料 / 照片結束 |

---

## 5. 範例骨架：拍照 → 問 AI → 鏡片顯示

專案位置：`~/Developer/Halo/halo_app`（以官方 `brilliant_vision_app` 範本改寫，`flutter analyze` 通過）

| 檔案 | 內容 |
|---|---|
| `lib/main.dart` | 連線、按鈕/點鏡腳/頭部手勢、翻頁、歷史、待機畫面 |
| `lib/lens_text.dart` | 把文字排成圓形鏡片的頁面（中英文都行、短句置中） |
| `lib/ai_service.dart` | 問 AI 的地方，**目前回假資料**，三種模式 |
| `assets/frame_app.lua` | 眼鏡端：收訊息、拍照、畫文字頁、回報按鈕/點鏡腳/頭部（範本修過） |

電腦端對應版本（可在模擬器跑）：`sim_phone.py`（手機邏輯）、`ai.py`（假資料 / 真 Claude）、`demo_video.py`（錄示範影片）

### 操作
| 動作 | 功能 |
|---|---|
| 按鈕按一下 | 拍照 → 問 AI → 顯示 |
| 按鈕按兩下 | 隱藏 / 再顯示答案 |
| 按鈕長按 | 切換模式：英文描述 → 翻譯成中文 → 中文描述 |
| 點鏡腳 1 下 | 下一頁 |
| 點鏡腳 2 / 3 下 | 較早 / 較新的答案 |
| 低頭 / 抬頭 | 暫時隱藏 / 再出現（門檻 pitch -25° / -10°，真機要校正） |
| 閒置 20 秒 | 待機畫面：時間、模式、電量、待複習單字數 |
| 學單字模式按一下 | 翻譯＋單字卡，存進單字庫（同 TOEIC-Learning 格式） |
| 待機時點鏡腳 | 複習到期單字：點一下翻面 → 一下記得 / 兩下忘了 |
| 聽說練習模式按一下 | 從單字庫挑字出題、骨傳導播題目 → 用英文回答 → 再按一下 → 批改；答錯記進錯誤庫 |

### 流程
```
按眼鏡按鈕 / 點鏡腳 3 下
   ↓ onClick / onTap
startPipeline()  ── 處理中就忽略
   ↓ capture()           ← 眼鏡拍照、JPEG 傳回手機
process(photo)
   ├─ 手機畫面顯示照片
   ├─ 鏡片顯示「思考中…」
   ├─ AiService.ask(jpeg, mode)       ← 之後接真的 AI
   └─ makePages(answer) → sendPage()  ← 文字畫成圖片，用 0x20 一行一張傳，0x21 傳頁碼
```

### 之後要接真的 AI 時
- **不要把 API Key 寫死在 App 裡**，建議自己架小後端轉發。
- 請 AI 回**短一點**（會自動分頁，但在眼鏡上一直翻頁很累）。
- 鏡片內建字型只有英文，所以全部改用 `TxTextPage`（手機把字畫成圖片再傳），中文已經可以顯示。
- 官方 `CircularTextLayout` 從圓的最頂端（最窄）開始排，短句會很碎；`lens_text.dart` 會自己找「行數最少、最置中」的位置。

---

## 6. 沒有眼鏡時怎麼練

**眼鏡端 Lua → Python 模擬器**
```bash
cd ~/Developer/Halo && .venv/bin/halo-emulator hello
```
- 會開一個視窗顯示鏡片畫面
- 鍵盤：空白鍵=按一下按鈕、D=按兩下、L=長按、T=點鏡腳、2=點兩下、3=點三下
- 範例：`~/Developer/Halo/hello/main.lua`

**整個 App 流程 → `sim_phone.py`（電腦假裝成手機）**
```bash
cd ~/Developer/Halo && .venv/bin/python sim_phone.py          # 開視窗玩（↑↓ = 低頭/抬頭）
cd ~/Developer/Halo && .venv/bin/python sim_phone.py --test   # 自動測一輪，截圖在 sim_output/
cd ~/Developer/Halo && .venv/bin/python demo_video.py         # 錄示範影片 sim_output/demo.mp4
```

**手機端 Flutter → 只能先寫、先編譯**
- 程式可以先寫好、`flutter analyze` 檢查
- 藍牙連線要等實機
- 編譯 iOS（不用簽章、不用眼鏡）：`cd halo_app && flutter build ios --simulator --debug`
- 單元測試：`cd halo_app && flutter test`

**鏡片畫面的顏色（訊息 0x22）**
- Halo 的調色盤是全域的 16 格，第 0 格＝透明。每行字畫成 1-bit 圖，眼鏡用 `palette_offset = 顏色 - 1` 畫，同一張圖就能換顏色
- 開機時 `frame_app.lua` 的 `set_palette()` 用 `assign_color` 把第 1～11 格改成自己的顏色（白、灰、暗灰、綠、橘、黃、五個模式主題色），要跟 `lens.py` 的 `PALETTE` 一致
- 表頭：`0xFE, 寬, 高, 行數, 每行 x(2) y(2) 顏色(1)`；圖片的格式跟官方 text_page 一樣
- 文字裡用行首標記決定樣式：`[label]` `[big]` `[sub]` `[hint]` `[good]` `[bad]` `[accent]`
- 鏡片是疊加光：黑色＝透明，不要鋪背景（擋視線又耗電），層次靠字級、顏色、細線條

**聽說練習的題目語音（iOS 原生）**
- Flutter 呼叫 channel `halo/tts` 的 `pcm`，`AppDelegate.swift` 用 `AVSpeechSynthesizer.write` 把題目念成聲音，
  再用 `AVAudioConverter` 轉成眼鏡喇叭要的 **8 kHz 16-bit 單聲道 PCM**
- 寫入回呼的最後一段 `frameLength == 0` 代表念完
- 新版 Flutter 樣板用 `FlutterImplicitEngineDelegate`：channel 要在 `didInitializeImplicitFlutterEngine` 裡，
  用 `engineBridge.pluginRegistry.registrar(forPlugin:)` 拿 messenger 註冊

**聽說練習的語音轉文字（iOS 原生）**
- Flutter 呼叫 channel `halo/stt` 的 `transcribe`（傳眼鏡錄到的 8 kHz 16-bit PCM），`AppDelegate.swift` 的 `HaloStt`
  加上 WAV 檔頭寫成暫存檔，交給 `SFSpeechURLRecognitionRequest`；這題的單字放進 `contextualStrings` 比較不會聽錯
- 手機支援就 `requiresOnDeviceRecognition`（不上網）；離線模型還沒準備好（`kLSRErrorDomain`，模擬器一定會）就改用 Apple 伺服器辨識一次
- `Info.plist` 要有 `NSSpeechRecognitionUsageDescription`；第一次會跳權限，拒絕的話鏡片顯示「到設定 → Halo 打開」
- 實測：`cd halo_app && flutter test integration_test/stt_test.dart -d <模擬器>`（用 `q1.pcm` 題目語音當輸入）。
  每次跑都會重裝 App，第一次要在模擬器按「允許」
- 批改還是假資料：說的跟寫好的答案不一樣就**不計分**（`CheckResult.graded = false`），等接 AI

**單字庫 ⇄ TOEIC-Learning**
```bash
cd ~/Developer/Halo && .venv/bin/python sync_vocab.py ~/路徑/TOEIC-Learning          # 只列出會改什麼
cd ~/Developer/Halo && .venv/bin/python sync_vocab.py ~/路徑/TOEIC-Learning --write  # 寫回兩邊，不會 commit
```

**測試踩坑：聽說練習的時序**
- 模擬器的「你說話」＝電腦語音產生 → 灌進麥克風 → 眼鏡照實際時間傳回，加起來好幾秒
- 自動測試如果用固定秒數再按「說完」，常常按太早、錄到 0 秒；改成等 `app.learner_spoke`（模擬的你說完）再按

**官方範例**（很好的參考）
`~/.pub-cache/hosted/pub.dev/simple_brilliant_app-9.1.2/example/` 裡有：
`camera`、`vision_api`、`teleprompter`、`imu_compass`、`sprite_viewer`、`realtime_openai`、`ancs_notifications` 等

---

## 7. 下一步（等眼鏡快到時）
1. 實機配對，跑 `halo_app` 確認拍照→顯示整條流程
2. 決定要用哪家 AI，架小後端，把 `ai_service.dart` 換成真的呼叫
3. ~~研究中文顯示~~（已完成，用 `TxTextPage`）
4. 實機校正低頭角度門檻（`frame_app.lua` 的 `HEAD_DOWN_PITCH` / `HEAD_UP_PITCH`）

## 參考
- 官方文件：https://docs.brilliant.xyz/halo/halo/
- Lua API：https://docs.brilliant.xyz/halo/halo-sdk-lua/
- Flutter SDK：https://docs.brilliant.xyz/halo/halo-sdk-flutter/
- 硬體手冊：https://docs.brilliant.xyz/halo/hardware/
- GitHub：https://github.com/brilliantlabsAR/brilliant_sdk
