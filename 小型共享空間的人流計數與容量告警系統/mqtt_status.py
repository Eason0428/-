"""透過本機 Mosquitto 發布狀態，MQTT 不接受刪除指令。"""
import json
import subprocess


def publish(snapshot, event):
    count, capacity, status = snapshot
    data = json.dumps(dict(count=count, capacity=capacity, status=status, event=event))
    try:
        subprocess.run(['mosquitto_pub', '-h', '127.0.0.1', '-q', '1', '-r',
                        '-t', 'unit13/room/state', '-m', data], timeout=4, check=True)
    except (OSError, subprocess.SubprocessError):
        print('MQTT 發布失敗，計數繼續', flush=True)
