"""管理員私聊收店。所有資料庫操作由主計數執行緒處理。"""
import hmac
import re
import sqlite3
from concurrent.futures import Future, TimeoutError
from datetime import datetime, timedelta
from close_reminder import prompt, prepare
from pathlib import Path
from queue import SimpleQueue, Empty


def is_limit(text):
    return text.strip().startswith(('設定上限', '設定人數上限', '設定最高人數上限'))


def password():
    # 每次驗證重新讀取，不記錄訊息、密碼或雜湊。
    try:
        for row in Path(__file__).with_name('.env').read_text().splitlines():
            key, _, value = row.partition('=')
            if key.strip() == 'CLOSE_PASSWORD':
                return value.strip().strip("'\"")
    except (OSError, UnicodeError):
        pass
    return ''


class StoreClose:
    def __init__(self, room, user):
        self.room, self.user = room, user
        self.inbox = SimpleQueue()
        self.until = self.locked = None
        self.start_ms = self.last_ms = 0
        self.failures = 0
        self.checked = None
        prepare(room.db)

    def submit(self, event):
        source = event.get('source', {})
        if source.get('type') != 'user' or source.get('userId') != self.user:
            if is_limit(event['message']['text']):
                return '僅限管理員私聊設定上限。'
            return '僅限管理員私聊收店。' if event['message']['text'].strip() == '收店' else None
        result = Future()
        self.inbox.put((event, result))
        try:
            return result.result(timeout=3)
        except TimeoutError:
            result.cancel()
            return '系統忙碌，請先查詢人數確認狀態。'

    def prompt(self, now):
        self.until = now + timedelta(minutes=5)
        self.start_ms = int(now.timestamp()*1000)
        return prompt(now)

    def schedule(self, now):
        # 只接收 cron 已建立的當日要求。領取後不因重啟而再次啟用。
        if now.hour != 22 or now.minute >= 6 or self.checked == int(now.timestamp()*5):
            return
        self.checked = int(now.timestamp()*5)
        db = self.room.db
        row = db.execute('SELECT started FROM close_reminder WHERE pending=1 AND day=?',
                         (now.date().isoformat(),)).fetchone()
        if row:
            with db:
                db.execute('UPDATE close_reminder SET pending=0 WHERE started=?', row)
            if row[0] > self.last_ms and row[0] > self.start_ms:
                self.prompt(datetime.fromtimestamp(row[0]/1000, now.tzinfo))

    def handle(self, event, now):
        text = event['message']['text'].strip()
        stamp = event.get('timestamp', 0)
        ms = int(now.timestamp()*1000)
        # 拒絕重播、延遲過久及跨日訊息。
        if (not isinstance(stamp, int) or stamp <= self.last_ms
                or not -10000 <= ms-stamp <= 60000
                or stamp < int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()*1000)):
            return None
        self.last_ms = stamp
        if self.locked and now < self.locked:
            return '密碼錯誤次數過多，請稍後再試。'
        if is_limit(text):
            match = re.fullmatch(r'設定(?:最高人數|人數)?上限\s*([0-9]{1,4})\s*人?', text)
            if not match or int(match[1]) == 0:
                return '請輸入「設定上限 5」，上限可設 1～9999 人。'
            limit = int(match[1])
            if self.room.capacity != limit:
                self.room.update('LIMIT', limit)
            return f'人數上限已設定為 {limit} 人，目前 {self.room.count} 人。'
        if text == '收店':
            return self.prompt(now)
        if not self.until:
            return None
        if text == '取消':
            self.until = None
            return '已取消收店。'
        if now >= self.until or now.date() != (self.until-timedelta(minutes=5)).date():
            self.until = None
            return '收店請求已過期，未刪除資料。'
        if stamp < self.start_ms:
            return None
        expected = password()
        if not expected:
            return '尚未設定收店密碼，未刪除資料。'
        if not hmac.compare_digest(text.encode(), expected.encode()):
            self.failures += 1
            if self.failures >= 3:
                self.locked = now + timedelta(minutes=5)
                self.until = None
                self.failures = 0
                return '密碼錯誤 3 次，已取消。5 分鐘後可再傳「收店」。'
            return '密碼錯誤，請重新輸入或回覆「取消」。'
        self.until = None
        self.failures = 0
        day = now.date().isoformat()
        room = self.room
        # 刪除與歸零一起提交，避免重啟後讀回前一天的人數。
        with room.db:
            deleted = room.db.execute('DELETE FROM flow_log WHERE substr(ts,1,10)=?', (day,)).rowcount
            room.db.execute('INSERT OR REPLACE INTO closed_state VALUES(1,?)', (room.capacity,))
        room.count = 0
        room.green_until = 0
        room.snapshot = (0, room.capacity, room.status)
        return f'已收店，刪除 {day} 的 {deleted} 筆紀錄，目前 0 人。'

    def poll(self, now):
        self.schedule(now)
        try:
            event, result = self.inbox.get_nowait()
        except Empty:
            return False
        if not result.set_running_or_notify_cancel():
            return False
        before = self.room.snapshot
        try:
            result.set_result(self.handle(event, now))
        except sqlite3.Error:
            self.room.count, self.room.capacity, _ = before
            result.set_result('寫入失敗，請檢查資料庫。')
        if before is self.room.snapshot:
            return False
        return "limit" if before[1] != self.room.capacity else "closed"
