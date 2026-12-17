# -*- coding: utf-8 -*-
"""
chest_led.py — 智能工具租借终端 双色指示灯驱动
依赖：chest_drv.py（MCP23S17 已 init）

【硬件】
  共阴双色 LED，红 = MCP GPAn，绿 = MCP GPAn+1，高电平点亮，各串独立限流电阻
  限流参考：3.3V 下 红 Vf≈2.0V 用 130Ω(≈10mA) / 330Ω(≈4mA)
  注意：GPA0 是电插锁，LED 在 GPA2/GPA3，两者共用 OLATA，必须读改写
"""

try:
    import utime as time
except ImportError:
    import time

from chest_drv import mcp_olat_write

# ================= 颜色常量 =================
LED_OFF    = 0
LED_RED    = 1
LED_GREEN  = 2
LED_YELLOW = 3

_NAMES = {
    LED_OFF: 'off',
    LED_RED: 'red',
    LED_GREEN: 'green',
    LED_YELLOW: 'yellow',
}
_COLOR_MAP = {
    'off': LED_OFF, 'none': LED_OFF, '0': LED_OFF,
    'red': LED_RED, 'r': LED_RED, '1': LED_RED,
    'green': LED_GREEN, 'g': LED_GREEN, '2': LED_GREEN,
    'yellow': LED_YELLOW, 'y': LED_YELLOW,
    'both': LED_YELLOW, '3': LED_YELLOW,
}


class LedIndicator(object):
    """
    双色指示灯。

    :param red_bit:   红灯对应的 MCP 位，默认 0x04 (GPA2)
    :param green_bit: 绿灯对应的 MCP 位，默认 0x08 (GPA3)
    :param port:      'A' 或 'B'，默认 'A'
    :param active_high: True=高电平亮，默认 True
    """

    def __init__(self, red_bit=0x04, green_bit=0x08, port='A', active_high=True):
        self.red_bit = red_bit & 0xFF
        self.green_bit = green_bit & 0xFF
        self.port = port
        self.active_high = active_high
        self._mask = self.red_bit | self.green_bit
        self._state = LED_OFF
        self._apply(False, False)          # 上电先灭

    # ---------- 内部 ----------
    def _apply(self, red_on, green_on):
        bits = 0
        if red_on:
            bits |= self.red_bit
        if green_on:
            bits |= self.green_bit
        if not self.active_high:
            bits = self._mask & (~bits & 0xFF)
        # 只改这两位，GPA0(锁) 等其它位保持不变
        mcp_olat_write(self.port, self._mask, bits)

    @staticmethod
    def _to_const(color):
        if isinstance(color, int):
            if color in _NAMES:
                return color
            raise ValueError('bad color const: %r' % color)
        if isinstance(color, str):
            key = color.strip().lower()
            if key in _COLOR_MAP:
                return _COLOR_MAP[key]
            raise ValueError('bad color name: %r' % color)
        raise TypeError('color must be int or str')

    # ---------- 对外 ----------
    def set(self, color):
        """设置颜色，返回实际生效的颜色常量"""
        c = self._to_const(color)
        self._apply(c in (LED_RED, LED_YELLOW), c in (LED_GREEN, LED_YELLOW))
        self._state = c
        return c

    def off(self):
        return self.set(LED_OFF)

    def red(self):
        return self.set(LED_RED)

    def green(self):
        return self.set(LED_GREEN)

    def yellow(self):
        return self.set(LED_YELLOW)

    def get(self):
        """返回当前颜色常量"""
        return self._state

    def get_name(self):
        return _NAMES[self._state]

    def toggle(self):
        """红/绿 互换（调试用）"""
        return self.set(LED_GREEN if self._state == LED_RED else LED_RED)

    def blink(self, color='yellow', times=3, on_ms=200, off_ms=200, restore=True):
        """
        阻塞式闪烁。调用前请确认不在长阻塞状态，且注意 WDT 时限。
        :param restore: True=结束后恢复原色，False=以灭灯结束
        """
        old = self._state
        c = self._to_const(color)
        for _ in range(max(1, int(times))):
            self.set(c)
            time.sleep_ms(on_ms)
            self.set(LED_OFF)
            time.sleep_ms(off_ms)
        if restore:
            self.set(old)
        return self._state


# ================= 默认单例（懒加载，避免 import 时操作硬件）=================
_default = None


def default():
    global _default
    if _default is None:
        _default = LedIndicator()
    return _default


# 模块级快捷函数
def set(color):
    return default().set(color)


def off():
    return default().set(LED_OFF)


def red():
    return default().set(LED_RED)


def green():
    return default().set(LED_GREEN)


def yellow():
    return default().set(LED_YELLOW)


def get():
    return default().get()


def blink(color='yellow', times=3, on_ms=200, off_ms=200, restore=True):
    return default().blink(color, times, on_ms, off_ms, restore)


# ================= 自检 =================
if __name__ == '__main__':
    import chest_drv
    print('drv init:', chest_drv.init())
    led = LedIndicator()
    for name, delay in (('red', 500), ('green', 500),
                        ('yellow', 500), ('off', 500)):
        led.set(name)
        print('%-6s -> get()=%d %s' % (name, led.get(), led.get_name()))
        time.sleep_ms(delay)
    led.blink('red', times=3, on_ms=150, off_ms=150, restore=False)
    print('blink done, state=%s' % led.get_name())
