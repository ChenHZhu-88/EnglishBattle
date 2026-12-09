# 嗆爆英文 Battle English

用英文吵架的 Flask 學習遊戲：單人模式跟腳本對嗆、限時填空；多人模式真人對決，評審刷彈幕投票，贏了升級拿頭銜。

## 快速開始

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # 改 SECRET_KEY
flask --app run create-admin      # 建立服主帳號（Email / 暱稱 / 密碼）
# 或設定環境變數 ADMIN_EMAILS=你的信箱（逗號分隔多個），該帳號註冊並完成 Email 驗證後自動成為服主（Render 免費方案沒有 Shell 時用這個）
python run.py                     # 打開 http://127.0.0.1:5000
```

手機測試：電腦和手機連同一個 Wi-Fi，手機開 `http://<電腦的區網 IP>:5000`。

### Email 驗證

- **沒設定 SMTP（預設）**：開發模式，驗證連結會直接顯示在註冊完成頁，也會印在終端機。
- **正式寄信**：在 `.env` 填 `MAIL_SERVER` 等設定（Gmail 要先開兩步驟驗證，再建立「應用程式密碼」）。上線時記得設 `SITE_URL`，信裡的連結才會是正確網址。

## 服主維護（content/ 資料夾，存檔即生效，不用重啟）

| 檔案 | 用途 | 格式 |
| --- | --- | --- |
| `content/scripts/<難度>/*.txt` | 單人腳本 | 見下方 |
| `content/badwords.txt` | 多人髒話過濾 | 一行一詞；`*fuck` 表示「字裡出現就擋」；中文詞直接寫 |
| `content/topics.txt` | 多人隨機主題 | 一行一個 |
| `content/danmaku.txt` | 評審彈幕按鈕 | 一行一個 |

難度資料夾：`elementary` 國小、`junior` 國中、`senior` 高中、`college` 大學、`hell` 地獄。

### 腳本格式

```
OPP: You can't even spell your own name. ; 你連自己的名字都不會拼。;
ME: You are so "dumb". ; 你真愚蠢。;
ME: Your "condescending" tone is "exhausting". ; 你那高高在上的語氣真令人疲憊。;
```

- `ME` = 玩家、`OPP` = 對方；`"..."` 是挖空單字（每個空格 7 秒，超過 4 個字母的單字每多一個字母 +0.5 秒）
- 英文句子裡不要出現 `;`（它是分隔符號）
- 檔名就是對手名稱，例如 `03_菜市場大媽.txt` 顯示為「菜市場大媽」，數字前綴只用來排序
- 格式錯誤的腳本不會上架，可到 `/admin` →「內容檢查」看是第幾行出錯

## 規則摘要（數值都在 `config.py` 可調）

- 單人：每題先秀中文 2.5 秒（不計時）；每個空格 7 秒，超過 4 個字母的單字每多一個字母 +0.5 秒，另有 1 秒網路寬限
- 殺氣值開局 25/100；答對 +5～+15（越快越多），連對第 3 題起每題再 +8；答錯或逾時 −20；歸零就輸，腳本跑完就贏
- 抽腳本優先不重複，該難度全破後可自選；首破 EXP：國小 50／國中 70／高中 90／大學 120／地獄 200，重玩 20%；殺氣值 100 通關 EXP ×1.5（首破、重玩都適用，可和翻譯蒟蒻 ×0.6 疊加）
- 多人：房主 + 挑戰者 + 3–9 位評審（大廳「我要當評審」隨機分配），雙方各 10 句、每句 60 秒、限英文；評審投票 30 秒；邀請 60 秒內有效；斷線 15 秒內重連不算離開
- 勝者 100 + 20 × 票差（最多 150）EXP，敗者 20，平手各 50，投票評審 10；對戰中按離開會直接判輸
- 等級：L→L+1 需 floor(100 × 1.04^(L−1)) EXP，最高 100 級；頭銜：新手(1) 見習生(10) 戰士(20) 狂戰士(35) 猛哥(50) 爆破專家(65) 地獄魔王(80) 撒旦親爹(95)

## 專案結構

```
run.py / config.py
app/
  __init__.py        create_app、CLI 指令
  models.py          資料表
  auth/ main/ single/ multi/ social/ admin/   各功能路由
  sockets/           Socket.IO 事件
  services/          腳本解析、內容熱重載、髒話過濾、等級、單人引擎、房間狀態機、寄信
  templates/  static/（css/themes 兩種主題、js、img/badges 頭銜徽章）
content/             服主維護區
tests/               整合測試：python -m pytest -q
```

## 上線部署建議

- **Render**：Start Command 用 `gunicorn -w 1 --threads 100 -b 0.0.0.0:$PORT run:app`
  - `-w 1` 一定要是 1（房間狀態在記憶體，多個 worker 會互相看不到房間）
  - 不要設 `FLASK_DEBUG=1`；在 Render 上（有 `RENDER` 環境變數）預設就會關閉 debug
  - 免費方案閒置會休眠、重新部署會重啟：正在進行的房間會消失，測試多人時避免中途 push 觸發自動部署
- 其他主機：單一程序即可（房間狀態在記憶體）：`SOCKETIO_ASYNC_MODE=threading python run.py`，前面用 Nginx 反向代理並開 WebSocket（`proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade";`）
- 要多程序擴充時，需要把房間狀態改放 Redis 並設定 Socket.IO message_queue
- 資料庫可換 PostgreSQL：`.env` 設 `DATABASE_URL`
