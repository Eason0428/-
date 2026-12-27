# 小型共享空間的人流計數與容量告警系統

入口與出口各設一顆 PIR，Raspberry Pi 5 分別計算進出人次。現場使用者可從 OLED 查看剩餘名額，管理員則可透過 LINE 查詢人數、調整上限與接收告警。

![上限三人時，OLED 顯示 3/3 與剩餘 0 席，紅燈亮起](docs/full-alert.jpg)

## 系統架構與接線

樹莓派以 Python 讀取 GPIO，將事件與人數寫入 SQLite 的 `flow.db`，再更新燈號及 OLED。LINE 查詢經由 HTTPS Webhook 取得最新狀態，告警則由 Messaging API 推播。

| 裝置 | Raspberry Pi 5 接腳（BCM） | 功能 |
| --- | --- | --- |
| 入口、出口 PIR 各一顆 | GPIO 17、27 | 入口加一，出口減一，最低為零 |
| 綠色、紅色 LED 各一顆 | GPIO 22、23，各串接 220 Ω 電阻 | 未滿時進入亮綠燈一秒，額滿或超量持續亮紅燈 |
| 128 × 64 OLED | SDA 2、SCL 3，I²C 位址 0x3C | 顯示人數、容量、狀態及剩餘名額 |

[查看雙 PIR 與麵包板配置](docs/hardware.jpg)。兩側感應區應分開。訊號連續有效一秒才計數，回低後才能再次觸發。多人緊跟時可能漏計。

## 安裝與啟動

在 Raspberry Pi OS 啟用 I²C，進入含有 `main.py` 的目錄，使用系統 Python 3 安裝相依套件。首次設定時複製設定範例。

```bash
sudo apt update
sudo apt install python3-gpiozero python3-lgpio python3-pil python3-smbus fonts-droid-fallback fonts-dejavu-core i2c-tools
cp -n .env.example .env
```

只使用現場計數與顯示時，直接執行下列指令。首次啟動上限為 3 人，重新啟動會讀取已儲存的狀態。

```bash
python3 main.py --hardware --oled
```

### 啟用 LINE

在本機 `.env` 填入 `LINE_CHANNEL_ACCESS_TOKEN`、`LINE_CHANNEL_SECRET`、管理員的 `LINE_USER_ID` 和獨立的收店密碼 `CLOSE_PASSWORD`。每行一組 `KEY=value`。請將實際憑證留在本機。

先按 Ctrl+C 結束現場計數程序，再啟動整合模式。若要接收本機 MQTT 狀態，可另裝 `mosquitto` 和 `mosquitto-clients`。整合模式會嘗試發布至 `unit13/room/state`，發布失敗時仍會繼續計數。

```bash
python3 main.py --hardware --oled --line --webhook
```

將公開 HTTPS 網址轉送到 `127.0.0.1:8130`。若已設定 ngrok，可在另一個終端機執行 `ngrok http 127.0.0.1:8130 --inspect=false`。在 LINE Developers 將 Webhook URL 設為該 HTTPS 網址加上 `/callback`，驗證後啟用 Webhook。

## 操作與成果

| LINE 訊息 | 系統回應 |
| --- | --- |
| 現在幾人？ | 回覆目前人數、上限、剩餘名額與狀態 |
| 設定上限 5 | 管理員私聊可調整上限至 1～9999 人，維持目前人數 |
| 收店 | 管理員私聊後可回覆「取消」。若在五分鐘內且午夜前輸入正確密碼，系統會永久刪除當日人流紀錄並歸零，保留容量設定 |

如需每天 22:00 提醒管理員收店，在使用台灣時區的樹莓派執行 `crontab -e`，將下列路徑改為專案的實際絕對路徑。排程只發送提醒，收店仍需管理員確認。

```cron
0 22 * * * /usr/bin/python3 /absolute/path/to/close_reminder.py
```

上限為三人時，第三人進入觸發額滿通知，第四人進入觸發超量通知。人數降回三人時維持警戒，降至兩人後解除。另一次上限為 50 人的實測記錄了 30 次進入與 29 次離開，最後人數為 1 人。[查看實機事件彙總](docs/field-event-summary.csv)

