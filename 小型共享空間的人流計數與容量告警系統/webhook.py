"""只接受 LINE 簽章通過的查詢與管理員收店指令。"""
from store_close import is_limit
import base64
import hmac
import json
import re
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


def answer(text, snapshot):
    query = re.sub(r'[\s？?！!，,。～~]', '', text)
    if not re.search(r'人數|幾個?人|多少個?人|剩餘名額|還有位|系統狀態|滿了嗎|人多嗎', query):
        return None
    count, capacity, status = snapshot
    label = {'EMPTY': '空間全空', 'NORMAL': '正常', 'FULL': '已額滿', 'OVER': '已超量'}[status]
    return (f'目前有 {count} 人（上限 {capacity} 人）\n'
            f'剩餘名額 {max(0, capacity-count)} 人\n狀態：{label}')


@contextmanager
def serve(bot, room, port=8130):
    if not bot.secret:
        raise ValueError('請設定 LINE_CHANNEL_SECRET')

    class Handler(BaseHTTPRequestHandler):
        timeout = 8

        def log_message(self, *args):
            pass  # 不記錄請求內容或網址參數

        def do_POST(self):
            code = self.receive()
            self.send_response(code)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def receive(self):
            if self.path != '/callback':
                return 404
            try:
                n = int(self.headers.get('Content-Length', ''))
            except ValueError:
                return 400
            if not 0 < n <= 1024 * 1024:
                return 413
            raw = self.rfile.read(n)
            expected = base64.b64encode(hmac.digest(bot.secret.encode(), raw, 'sha256'))
            if not hmac.compare_digest(expected, self.headers.get('X-Line-Signature', '').encode()):
                return 403
            try:
                events = json.loads(raw)['events']
            except (ValueError, KeyError, TypeError):
                return 400
            if not isinstance(events, list):
                return 400
            ok = True
            for event in events:
                if not isinstance(event, dict) or event.get('type') != 'message':
                    continue
                msg = event.get('message', {})
                if msg.get('type') != 'text' or not event.get('replyToken'):
                    continue
                result = answer(msg.get('text', ''), room.snapshot)
                if room.closing and (not result or is_limit(msg['text'])):
                    result = room.closing.submit(event)
                if result and not bot.reply(event['replyToken'], result):
                    ok = False
            return 200 if ok else 502

    with ThreadingHTTPServer(('127.0.0.1', port), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()
