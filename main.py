"""Unit 13 人流計數。預設模擬，確認接線後用 --hardware。"""
import argparse
import math
from concurrent.futures import ThreadPoolExecutor
from devices import LCD, address, leds, sensors, MAX_CAPACITY
from line_bot import Bot, alert
from oled import OLED
import sqlite3
import time
from contextlib import ExitStack, closing
from datetime import datetime, timezone, timedelta
from pathlib import Path

TW = timezone(timedelta(hours=8))
BASE = Path(__file__).resolve().parent


PIR_HOLD = 1.0


class PirEdge:
    """每顆 PIR 獨立消抖。啟動時先等低電位，避免把持續感應算成新人。"""
    def __init__(self, cooldown=0, hold=PIR_HOLD):
        self.hold = hold
        self.cooldown = cooldown
        self.next_allowed = 0
        self.raw = None
        self.armed = False
        self.since = 0

    def sample(self, active, now):
        if active != self.raw:
            self.raw, self.since = active, now
            return False
        # 同一路必須連續有效滿指定秒數，短脈衝不累加。回低只需消抖。
        if now - self.since < (max(self.hold, 0.015) if active else 0.015):
            return False
        if not active:
            self.armed = True
        elif self.armed:
            self.armed = False
            # 冷卻期間開始的脈衝整次略過，持續高電位不補計。
            if self.since < self.next_allowed:
                return False
            self.next_allowed = now + self.cooldown
            return True
        return False


class Room:
    def __init__(self, db, notify=None):
        self.notify = notify
        self.green_until = 0.0
        self.db = db
        db.execute("""CREATE TABLE IF NOT EXISTS flow_log(
            id INTEGER PRIMARY KEY, ts TEXT, action TEXT,
            count INTEGER, capacity INTEGER, status TEXT)""")
        self.closing = None
        self.publish = None
        db.execute('CREATE TABLE IF NOT EXISTS closed_state(id INTEGER PRIMARY KEY, capacity INTEGER)')
        db.execute("""CREATE TRIGGER IF NOT EXISTS resume_count AFTER INSERT ON flow_log
                    BEGIN DELETE FROM closed_state; END""")
        self.count, self.capacity = db.execute(
            'SELECT 0, capacity FROM closed_state WHERE id=1'
        ).fetchone() or db.execute(
            'SELECT count, capacity FROM flow_log ORDER BY id DESC LIMIT 1'
        ).fetchone() or (0, MAX_CAPACITY)

        self.snapshot = (self.count, self.capacity, self.status)

    @property
    def status(self):
        if not self.count:
            return 'EMPTY'
        if self.count < self.capacity:
            return 'NORMAL'
        return 'FULL' if self.count == self.capacity else 'OVER'

    def update(self, action, value=None):
        before = self.status
        if action == 'IN':
            self.count += 1
        elif action == 'OUT':
            if not self.count:
                return
            self.count -= 1
        elif action == 'LIMIT' and isinstance(value, int) and 1 <= value <= 9999:
            self.capacity = value
        elif action == 'RESET':
            self.count = 0
        else:
            raise ValueError('無效操作或上限')
        with self.db:
            self.db.execute('INSERT INTO flow_log VALUES(NULL,?,?,?,?,?)',
                            (datetime.now(TW).isoformat(), action, self.count,
                             self.capacity, self.status))

        # Webhook 執行緒只讀已提交的狀態，避免跨執行緒操作 SQLite。
        self.snapshot = (self.count, self.capacity, self.status)
        # 用單調時鐘計時，亮燈期間仍能接收另一側的訊號。
        self.green_until = time.monotonic() + 1.0 if action == 'IN' and self.status == 'NORMAL' else 0.0

        # 資料寫入成功後才排入通知佇列。
        message = alert(before, self.status, self.count, self.capacity)
        if message and self.notify:
            self.notify(message)

    def apply_pir(self, entered, exited):
        if entered and exited:
            self.green_until = 0.0
            # 同一輪進出各一次，保留人次但不產生短暫的額滿通知。
            stamp = datetime.now(TW).isoformat()
            with self.db:
                self.db.executemany('INSERT INTO flow_log VALUES(NULL,?,?,?,?,?)',
                    [(stamp, action, self.count, self.capacity, self.status)
                     for action in ('IN', 'OUT')])
        elif entered:
            self.update('IN')
        elif exited:
            self.update('OUT')

    @property
    def lights(self):
        full = self.count >= self.capacity
        return (not full and time.monotonic() < self.green_until, full)

    def show(self):
        green, red = self.lights
        color = '紅燈' if red else '綠燈亮 1 秒' if green else '全滅'
        print(f'{self.count}/{self.capacity}  {self.status}  {color}', flush=True)

    def today(self):
        date = datetime.now(TW).date().isoformat()
        ins, outs = self.db.execute("""SELECT sum(action='IN'), sum(action='OUT')
            FROM flow_log WHERE substr(ts,1,10)=?""", (date,)).fetchone()
        print(f'{date} 進入 {ins or 0} 人次，離開 {outs or 0} 人次')


def simulate(room):
    print('模擬模式：in 進入、out 離開、limit 5 設上限、today 今日、reset yes 歸零、q 離開')
    room.show()
    while True:
        try:
            cmd = input('> ').lower().split()
        except EOFError:
            return
        if cmd == ['q']:
            return
        if cmd in (['in'], ['out']):
            room.update(cmd[0].upper())
        elif cmd == ['today']:
            room.today()
        elif cmd == ['reset', 'yes']:
            room.update('RESET')
        elif len(cmd) == 2 and cmd[0] == 'limit':
            try:
                room.update('LIMIT', int(cmd[1]))
            except ValueError:
                print('上限請輸入 1 到 9999 的整數')
        else:
            print('可輸入 in / out / today / limit 5 / reset yes / q')
        room.show()


def hardware(room, active_high, lcd_addr=None, cooldown=0, oled=False, hold=PIR_HOLD):
    with ExitStack() as stack:
        a, b = sensors(stack, active_high)
        green, red = leds(stack)
        driver = OLED if oled else LCD
        screen_addr = 0x3c if oled else lcd_addr
        screen = None
        retry_at = 0.0
        resources = stack.enter_context(ExitStack())

        def sync_screen():
            # 螢幕與 LINE 共用快照。顯示器斷線時保留人流計數及查詢服務。
            nonlocal screen, retry_at
            if not screen_addr or time.monotonic() < retry_at:
                return
            try:
                if screen is None:
                    screen = driver(resources, screen_addr)
                screen.show(*room.snapshot)
            except OSError:
                resources.close()
                screen = None
                retry_at = time.monotonic() + 5
                print('顯示器無回應，5 秒後重試', flush=True)

        entry, exit_sensor = PirEdge(cooldown, hold), PirEdge(cooldown, hold)
        print(f'PIR 持續感應門檻 {hold:g} 秒，冷卻 {cooldown:g} 秒', flush=True)

        def display(event="startup"):
            green.value, red.value = room.lights
            room.show()
            sync_screen()
            if room.publish:
                room.publish(room.snapshot, event)

        display()
        next_check = 0
        while True:
            now = time.monotonic()
            if room.closing and now >= next_check:
                next_check = now + 0.05
                change = room.closing.poll(datetime.now(TW))
                if change == "closed":
                    # 收店前已觸發的訊號需先回低，避免歸零後重計。
                    entry, exit_sensor = PirEdge(cooldown, hold), PirEdge(cooldown, hold)
                if change:
                    display(change)
            entered = entry.sample(a.is_active, now)
            exited = exit_sensor.sample(b.is_active, now)
            if entered or exited:
                print('A 進入、B 離開' if entered and exited else
                      'A 進入' if entered else 'B 離開', flush=True)
                room.apply_pir(entered, exited)
                display("flow")
            elif room.green_until and now >= room.green_until:
                room.green_until = 0.0
                green.off()
            if screen_addr and screen is None and now >= retry_at:
                sync_screen()
            time.sleep(0.005)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hardware', action='store_true', help='使用 GPIO，預設寫入 flow.db')
    parser.add_argument('--active-high', action=argparse.BooleanOptionalAction, default=True,
                        help='PIR 預設高電位觸發')
    parser.add_argument('--limit', type=int, help='設定容量，未指定則沿用上次設定')
    parser.add_argument('--webhook', action='store_true', help='啟用 LINE 人數查詢')
    parser.add_argument('--line', action='store_true', help='啟用 LINE 推播')
    displays = parser.add_mutually_exclusive_group()
    displays.add_argument('--oled', action='store_true', help='啟用 128×64 OLED，位址 0x3C')
    displays.add_argument('--lcd', type=address, help='確認相容後指定 LCD 位址')
    parser.add_argument('--memory', action='store_true', help='從零測試，不存檔')
    parser.add_argument('--hold', type=float, default=PIR_HOLD,
                        help=f'進出須連續感應的秒數，預設 {PIR_HOLD:g} 秒')
    parser.add_argument('--cooldown', type=float, default=0,
                        help='同一顆 PIR 兩次計數的最短間隔（秒），預設 0')
    args = parser.parse_args()
    if not math.isfinite(args.hold) or args.hold < 0:
        parser.error('持續感應秒數必須為非負有限數值')
    if not math.isfinite(args.cooldown) or args.cooldown < 0:
        parser.error('冷卻秒數必須為非負有限數值')
    if (args.lcd or args.oled) and not args.hardware:
        parser.error('顯示器需搭配 --hardware')
    if args.limit is not None and not 1 <= args.limit <= 9999:
        parser.error('容量須為 1～9999')
    path = BASE / ('flow.db' if args.hardware else 'simulation.db')
    if args.memory:
        path = ':memory:'
    with closing(sqlite3.connect(path)) as db, ThreadPoolExecutor(max_workers=1) as worker, ExitStack() as stack:
        # 單一背景執行緒依序推播，避免網路等待阻塞感測器。
        notify = None
        if args.line or args.webhook:
            bot = Bot()
        if args.line:
            def notify(message):
                worker.submit(bot.push, message)
        room = Room(db, notify)
        if args.limit is not None and room.capacity != args.limit:
            room.update('LIMIT', args.limit)
        if args.webhook:
            if args.hardware and not args.memory:
                from store_close import StoreClose
                room.closing = StoreClose(room, bot.user)
                from mqtt_status import publish
                mqtt_worker = stack.enter_context(ThreadPoolExecutor(max_workers=1))
                room.publish = lambda snapshot, event: mqtt_worker.submit(publish, snapshot, event)
            from webhook import serve
            stack.enter_context(serve(bot, room))
        if args.hardware:
            hardware(room, args.active_high, args.lcd, args.cooldown, args.oled, args.hold)
        else:
            simulate(room)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('已停止')
