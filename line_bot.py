"""只讀本專案的 .env，不記錄憑證或 API 回應內容。"""
import argparse
import json
from pathlib import Path
from http.client import HTTPSConnection, HTTPException


class Bot:
    def __init__(self):
        values = {}
        for row in Path(__file__).with_name('.env').read_text().splitlines():
            key, _, value = row.partition('=')
            values[key.strip()] = value.strip().strip("'\"")
        self.secret = values.get('LINE_CHANNEL_SECRET')
        self.token = values.get('LINE_CHANNEL_ACCESS_TOKEN')
        self.user = values.get('LINE_USER_ID')
        if not self.token or not self.user:
            raise ValueError('請設定 Token 和 User ID')

    def request(self, path, payload=None):
        conn = HTTPSConnection('api.line.me', timeout=8)
        try:
            headers = {'Authorization': 'Bearer ' + self.token,
                       'Content-Type': 'application/json'}
            conn.request('POST' if payload else 'GET', '/v2/bot/' + path,
                         json.dumps(payload) if payload else None, headers)
            response = conn.getresponse()
            response.read()
            print('LINE', path, 'HTTP', response.status, flush=True)
            return response.status == 200
        except (OSError, HTTPException, ValueError) as error:
            print('LINE 連線失敗', type(error).__name__, flush=True)
            return False
        finally:
            conn.close()

    def reply(self, token, message):
        # 回覆發問的聊天室，與管理員推播分開。
        return self.request('message/reply', {'replyToken': token,
                            'messages': [{'type': 'text', 'text': message}]})

    def push(self, message):
        return self.request('message/push', {'to': self.user,
                            'messages': [{'type': 'text', 'text': message}]})


def alert(before, after, count, capacity):
    # 從超量降回滿額仍維持警戒，避免重發額滿訊息。
    if before == after:
        return
    if after == 'OVER':
        title = '超量'
    elif before in ('FULL', 'OVER'):
        if after == 'FULL':
            return
        title = '解除警告'
    elif after == 'FULL':
        title = '額滿'
    else:
        return
    return f'{title}：目前 {count} 人，上限 {capacity} 人'


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--push', action='store_true', help='驗證後推播一次')
    args = parser.parse_args()
    bot = Bot()
    if not bot.request('info'):
        raise SystemExit(1)
    if args.push and not bot.push('Raspberry Pi 5 人流系統：LINE 推播測試'):
        raise SystemExit(1)
