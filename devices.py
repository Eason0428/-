"""BCM 腳位與 LCD1602 驅動。"""
import time

SENSOR_A = 17
SENSOR_B = 27
LED_GREEN = 22
LED_RED = 23
MAX_CAPACITY = 3
I2C_BUS = 1


def leds(stack):
    from gpiozero import LED
    return tuple(stack.enter_context(LED(pin)) for pin in (LED_GREEN, LED_RED))


def sensors(stack, active_high):
    from gpiozero import DigitalInputDevice
    return tuple(stack.enter_context(DigitalInputDevice(pin, pull_up=not active_high))
                 for pin in (SENSOR_A, SENSOR_B))


def address(value):
    # 常見 PCF8574 與 PCF8574A 背板位址範圍。
    addr = int(value, 0)
    if not (0x20 <= addr <= 0x27 or 0x38 <= addr <= 0x3f):
        raise ValueError('請確認背板位址')
    return addr


class LCD:
    """僅適用 P0=RS、P1=RW、P2=E、P3=背光、P4～7=資料的背板。"""
    def __init__(self, stack, addr):
        from smbus import SMBus
        self.bus = SMBus(I2C_BUS)
        stack.callback(self.bus.close)
        self.addr = addr
        time.sleep(0.05)
        for part in (0x30, 0x30, 0x30, 0x20):
            self.pulse(part)
            time.sleep(0.005)
        for cmd in (0x28, 0x08, 0x01, 0x06, 0x0c):
            self.send(cmd)
            time.sleep(0.003)

    def pulse(self, data):
        for flags in (8, 12, 8):
            self.bus.write_byte(self.addr, data | flags)

    def send(self, byte, rs=0):
        self.pulse((byte & 0xf0) | rs)
        self.pulse(((byte << 4) & 0xf0) | rs)
        time.sleep(0.00005)

    def show(self, count, capacity, status):
        for cmd, line in ((0x80, f'Count:{count}/{capacity}'), (0xc0, status)):
            self.send(cmd)
            for char in line[:16].ljust(16):
                self.send(ord(char), 1)
