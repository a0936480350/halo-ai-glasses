# Halo AI Glasses

用 [Brilliant Labs Halo](https://brilliant.xyz/) AI 眼鏡做的「看見 → 問 AI → 鏡片顯示」小 App（興趣專案）。

眼鏡還沒到貨，所以先在電腦上用官方模擬器把功能做完、測完。

![鏡片畫面](docs/screens.png)

🎬 示範影片：[docs/demo.mp4](docs/demo.mp4)（約 95 秒、有聲音，模擬器自動操作全部功能）

## 功能

| 操作 | 功能 |
|---|---|
| 按鈕按一下 | 拍照 → 問 AI → 答案顯示在鏡片 |
| 按鈕按兩下 | 隱藏 / 再顯示答案 |
| 按鈕長按 | 切換模式：英文描述 → 翻譯成中文 → 中文描述 → 學單字 → 聽說練習 |
| 點鏡腳 1 下 | 答案翻到下一頁 |
| 點鏡腳 2 / 3 下 | 看較早 / 較新的答案 |
| 低頭 / 抬頭 | 暫時隱藏答案 / 再出現 |
| 閒置 20 秒 | 待機畫面：時間、模式、電量、今天待複習幾個字 |
| 待機時點鏡腳 | 開始複習單字：點一下翻面 → 點一下「記得」、點兩下「忘了」 |
| 聽說練習：按一下 | 從單字庫挑字出題，骨傳導播出來 → 用英文回答 → 再按一下 → 看題目、你說的、更好的說法 |

- **中文顯示**：眼鏡內建字型只有英文，所以由手機把文字畫成圖片再傳到鏡片。
- **圓形鏡片排版**：官方排版從圓的最頂端（最窄處）開始，短句會被切碎；這裡會自動找「行數最少、最置中」的排法，中文盡量在標點後面換行。
- **有層次的鏡片畫面**：小標、大字、灰色次要資訊、操作提示分開；答對綠色、錯誤橘色；每個模式一個主題色（頂端弧線、小標、頁數圓點）。鏡片是疊加光（黑色＝透明），所以不鋪背景，只用文字和細線條（`lens.py`／`lens_text.dart`）。
- **看到就學**：「學單字」模式拍照 → 翻譯＋挑一個多益常考字 → 自動存進單字庫。
- **走路複習**：間隔複習 Day 0 → 1 → 3 → 7 → 14 → 30，記得就拉長間隔、忘了回到明天。
- **隨身聽說**：眼鏡喇叭（骨傳導）播多益風格的問題，作答前不顯示題目文字；眼鏡麥克風錄下你的英文回答 → 語音轉文字 → AI 批改；答錯自動記進錯誤庫。
  - **從單字庫出題**：今天到期的字先考 → 口說還沒練過的字 → 口說熟練度低的字；同分時剛學到的先考，剛考過的不連考
  - 有寫好的題目就用寫好的；沒有的用固定句型（`Use the word … in a sentence.`），接真的 AI 後改由 AI 現場出題（`ai.py` 的 `make_drill_claude`）
  - 題目語音：手機用 iOS 內建語音合成現場念（免費、離線，`ios/Runner/AppDelegate.swift`），轉成眼鏡喇叭要的 8 kHz PCM

### 跟 TOEIC-Learning 共用單字庫

單字庫（`data/vocabulary.csv`，手機版存在 App 文件夾）的欄位跟
[TOEIC-Learning](https://github.com/a0936480350/TOEIC-Learning) 的 `vocabulary/vocabulary.csv` 完全相同，
眼鏡收集的字標記 `source=glasses`，可以直接合併過去，讓 ChatGPT / Claude 的每日課程接著複習。

- 眼鏡上只做「看英文、回想中文」，所以只更新 `reading_mastery`；聽力、口說沒評估過就維持 `N/A`，不推定
- 例句裡的逗號會自動加雙引號，欄位不會錯位
- 日期一律用台北時間
- 錯誤庫（`data/error-log.md`）的格式同 TOEIC-Learning 的 `mistakes/error-log.md`，Source 標 `Speaking`；同一句再錯只加次數
- 聽說練習真的評估過，才把該字的 `listening_mastery` / `speaking_mastery` 從 N/A 改成分數
- **雙向合併**：`sync_vocab.py <TOEIC-Learning 路徑>` 先列出會改什麼，加 `--write` 才寫回兩邊（不會自己 commit）。眼鏡學到的字加進課程、課程的字加進眼鏡；兩邊都有的字，複習排程用最近複習過的那一邊，文字欄位只補空白不覆蓋

## 架構

```
眼鏡（Lua）                         手機（Flutter）
─────────                          ─────────────
按鈕 / 點鏡腳 / 低頭  ── 藍牙 ──▶   判斷要做什麼
拍照，JPEG 傳回       ── 藍牙 ──▶   丟給 AI（現在是假資料）
畫出文字頁            ◀── 藍牙 ──   把答案排版、畫成圖片
```

眼鏡本身不能上網，所有邏輯在手機；眼鏡只負責收訊息、拍照、畫畫面、回報操作。

| 路徑 | 內容 |
|---|---|
| `halo_app/` | 手機 App（Flutter / iOS） |
| `halo_app/assets/frame_app.lua` | 眼鏡端程式 |
| `sim_phone.py` | 電腦假裝成手機，跟模擬器跑完整流程（邏輯跟 Flutter 版相同） |
| `lens.py` | 鏡片排版：樣式標記、圓形排版、每行顏色、頂端弧線、頁數圓點（Flutter 版：`halo_app/lib/lens_text.dart`） |
| `ai.py` | 問 AI：假資料 / 真的 Claude（學單字模式回 JSON） |
| `vocab.py` | 單字庫：新增、到期複習、間隔計算（Flutter 版：`halo_app/lib/vocab_store.dart`，有單元測試） |
| `speech.py` | 聲音：文字轉語音（macOS `say`）、PCM / WAV |
| `errorlog.py` | 錯誤庫（Flutter 版：`halo_app/lib/speaking.dart`） |
| `sync_vocab.py` | 眼鏡單字庫 ⇄ TOEIC-Learning 雙向合併 |
| `demo_video.py` | 自動操作模擬器並錄成有聲影片 |
| `hello/` | 最簡單的 Lua 範例 |
| `Halo開發入門筆記.md` | 開發筆記（架構、Lua 速成、API、訊息代碼、踩坑） |

## 在電腦上跑

```bash
python3 -m venv .venv
.venv/bin/pip install halo-emulator brilliant-msg pygame 'imageio[ffmpeg]'

.venv/bin/python sim_phone.py           # 開模擬器視窗
.venv/bin/python sim_phone.py --test    # 自動測一輪，截圖存在 sim_output/
.venv/bin/python demo_video.py          # 錄示範影片
```

模擬器鍵盤：空白鍵 / D / L ＝ 按鈕按一下 / 兩下 / 長按，T / 2 / 3 ＝ 點鏡腳，↑ ↓ ＝ 抬頭 / 低頭

## 接真的 AI

預設是假資料，不花錢。要用真的 Claude：

```bash
.venv/bin/pip install anthropic
export ANTHROPIC_API_KEY=你的金鑰     # 不要寫進程式碼
.venv/bin/python sim_phone.py --real-ai 照片.jpg
```

手機 App 不要直接放 API Key（App 可以被拆包），之後會架一個小後端轉發。

## 模擬器的限制（聽說練習）

- **眼鏡 → 手機（麥克風）**：模擬器有模擬，照實走 —— 錄音、分段傳回、組成整段聲音都是真的跑過
- **手機 → 眼鏡（喇叭）**：真眼鏡走另一條藍牙音訊通道，模擬器沒有模擬，所以改用電腦喇叭播放代替骨傳導
- **你的聲音**：模擬器沒有真人講話，用電腦語音（Reed）念一句預先寫好的回答，灌進眼鏡麥克風
- **語音轉文字**：Flutter App 已接 iOS 內建語音辨識（`AppDelegate.swift` 的 `HaloStt`，免費；手機上的離線模型能用就不上網，不能用時改用 Apple 伺服器，也免費）。電腦端模擬器 `sim_phone.py` 仍是假資料
- **批改**：還是假資料（AI 廠商和預算未定；`ai.py` 的 `check_claude` 已寫好）。你說的跟寫好的答案一樣才給寫好的批改；說了別的只顯示參考說法、**不計分**（不記錯誤庫、不改熟練度），不假裝批改過

## 待辦

- [ ] 實機測試（等眼鏡到貨）
- [ ] 校正低頭角度門檻（`frame_app.lua` 的 `HEAD_DOWN_PITCH` / `HEAD_UP_PITCH`）
- [ ] 決定 AI 供應商、架後端
- [x] 看到就學、走路複習（模擬器）
- [x] 單字庫同步到 TOEIC-Learning repo（`sync_vocab.py`，要自己跑、自己 commit）
- [x] 隨身聽說：骨傳導播聽力題、麥克風錄回答、AI 糾錯（模擬器，批改是假資料）
- [x] 用單字庫到期的字出題、iOS 語音合成念題目
- [x] 接 iOS 語音辨識（語音轉文字；`integration_test/stt_test.dart` 在 iOS 模擬器實測）
