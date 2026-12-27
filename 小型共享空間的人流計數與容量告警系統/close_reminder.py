"""由樹莓派 crontab 每晚 22 時啟動，僅要求密碼，不執行刪除。"""
from datetime import datetime
from pathlib import Path
from contextlib import closing
import sqlite3
from zoneinfo import ZoneInfo
from line_bot import Bot

TW = ZoneInfo('Asia/Taipei')


def prompt(now):
    return (f'請輸入密碼。正確後將永久刪除 {now.date()} 的人流紀錄並將人數歸零。'
            '請於 5 分鐘內、午夜前輸入，或回覆「取消」。')


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS close_reminder(
        id INTEGER PRIMARY KEY, day TEXT, started INTEGER, pending INTEGER)""")


def remind(db, now, push):
    if now.hour != 22 or now.minute != 0:
        return False
    prepare(db)
    day = now.date().isoformat()
    with db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM close_reminder WHERE day=?', (day,)).fetchone():
            return False
        db.execute('INSERT OR REPLACE INTO close_reminder VALUES(1,?,?,0)',
                   (day, int(now.timestamp()*1000)))
    if not push(prompt(now)):
        with db:
            db.execute('DELETE FROM close_reminder WHERE day=?', (day,))
        raise RuntimeError('LINE 收店提醒傳送失敗')
    with db:
        db.execute('UPDATE close_reminder SET pending=1 WHERE day=?', (day,))
    return True


if __name__ == '__main__':
    with closing(sqlite3.connect(Path(__file__).with_name('flow.db'))) as db:
        remind(db, datetime.now(TW), Bot().push)
