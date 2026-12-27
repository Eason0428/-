"""128×64 OLED，使用分頁寫入，與 LCD1602 分開驅動。"""
from devices import I2C_BUS
from functools import lru_cache
import os
from pathlib import Path


@lru_cache(maxsize=16)
def font(size, chinese=False):
    from PIL import ImageFont
    if os.name == 'nt':
        name = 'msjh.ttc' if chinese else 'arialbd.ttf'
        return ImageFont.truetype(str(Path(os.environ['WINDIR']) / 'Fonts' / name), size)
    name = ('droid/DroidSansFallbackFull.ttf' if chinese else
            'dejavu/DejaVuSans-Bold.ttf')
    return ImageFont.truetype('/usr/share/fonts/truetype/' + name, size)


def render(count, capacity, status):
    from PIL import Image, ImageDraw
    image = Image.new('1', (128, 64))
    draw = ImageDraw.Draw(image)

    def center(x, y, text, face):
        l, t, r, b = draw.textbbox((0, 0), text, font=face)
        draw.text((x-(l+r)//2, y-(t+b)//2), text, font=face, fill=1)

    label = {'EMPTY': '無人', 'NORMAL': '正常', 'FULL': '額滿', 'OVER': '超量'}[status]
    center(32, 8, '目前人數', font(13, True))
    draw.rounded_rectangle((88, 0, 124, 15), radius=3, outline=1)
    center(106, 8, label, font(12, True))
    value = f'{count} / {capacity}'
    size = 30
    while size > 8 and draw.textlength(value, font=font(size)) > 120:
        size -= 1
    center(64, 32, value, font(size))
    draw.line((5, 48, 122, 48), fill=1)
    center(33, 56, '剩餘名額', font(12, True))
    center(94, 56, str(max(0, capacity-count)), font(14))
    return image


class OLED:
    def __init__(self, stack, addr=0x3c):
        from smbus import SMBus
        self.bus = SMBus(I2C_BUS)
        stack.callback(self.bus.close)
        self.addr = addr
        self.previous = {}
        self.command(0xae, 0xd5, 0x80, 0xa8, 63, 0xd3, 0, 0x40, 0x8d, 0x14,
                     0x20, 2, 0xa1, 0xc8, 0xda, 0x12, 0x81, 0x7f, 0xd9, 0xf1,
                     0xdb, 0x20, 0xa4, 0xa6)

    def command(self, *values):
        self.bus.write_i2c_block_data(self.addr, 0, list(values))

    def show(self, count, capacity, status):
        pixels = render(count, capacity, status).load()
        # 每個位元組由上而下對應八個像素，只更新有變化的頁面。
        first = not self.previous
        for page in range(8):
            data = [sum(1 << bit for bit in range(8) if pixels[x, page*8+bit])
                    for x in range(128)]
            if self.previous.get(page) == data:
                continue
            self.command(0xb0 + page, 0, 0x10)
            for x in range(0, 128, 32):
                self.bus.write_i2c_block_data(self.addr, 0x40, data[x:x+32])
            self.previous[page] = data
        if first:
            self.command(0xaf)
        print(f'OLED 已寫入 {count}/{capacity} {status}', flush=True)
