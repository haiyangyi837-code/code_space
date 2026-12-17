# -*- coding: utf-8 -*-
"""
chest_lock.py — 智能工具租借终端 电插锁驱动
依赖：chest_drv.py（MCP23S17 已 init）

【器件特性】
  电插锁是“只管开”的器件：
    通电  -> 线圈吸合，锁舌缩回，开锁
    断电  -> 锁舌靠弹簧弹出，恢复锁定
    关门  -> 机械结构自动落锁（不需要软件参与）
  所以软件只做一件事：给一段短脉冲，然后断电。默认 500ms。

【硬件链路】
  MCP GPA0 --1k--> NPN 基极（发射极 GND，基极-发射极 10k 下拉）
  NPN 集电极 -> 继电器线圈负极（线圈正极 5V，反并联 1N4148/1N4007 续流）
  继电器触点（≥3A）串在锁的 +5V 回路，锁线圈两端再并 3A 以上续流二极管
  GPA0 高电平 = 继电器吸合 = 开锁
"""

try:
    import utime as time
except ImportError:
    import time

from machine import Timer
from chest_drv import mcp_olat_write

LOCK_PORT = 'A'
LOCK_BIT  = 0x01          # GPA0


class LockController(object):
    """
    电插锁脉冲控制器（非阻塞）。

    :param bit:         锁继电器所在位，默认 0x01 (GPA0)
    :param port:        'A' 或 'B'
    :param active_high: True=高电平吸合
    :param pulse_ms:    默认脉冲宽度，默认 500ms
    :param max_ms:      硬上限，默认 2000ms（保护线圈）
    """

    def __init__(self, bit=LOCK_BIT, port=LOCK_PORT, active_high=True,
                 pulse_ms=500, max_ms=2000):
        self.bit = bit & 0xFF
        self.port = port
        self.active_high = active_high
        self.pulse_ms = int(pulse_ms)
        self.max_ms = int(max_ms)
        self._timer = Timer(Timer.Timer1)
        self._busy = False
        self._done = False
        self._t0 = 0
        self._last_ms = self.pulse_ms
        self._timeouts = 0
        self._off()                      # 上电先确保断电

    # ---------------- 内部 ----------------
    def _apply(self, energized):
        if self.active_high:
            val = self.bit if energized else 0
        else:
            val = 0 if energized else self.bit
        mcp_olat_write(self.port, self.bit, val)   # 只改锁那一位，不碰 LED

    def _off(self):
        self._apply(False)

    def _on(self):
        self._apply(True)

    def _on_timer(self, t):
        t.stop()                 # 文档要求：不 stop，下次 start 回调不会执行
        self._done = True        # 只置标志，硬件动作交给 poll()

    # ---------------- 对外 ----------------
    def unlock(self, ms=None):
        """发起一次开锁脉冲（立即返回），实际断电时间由 poll() 执行"""
        if ms is None:
            ms = self.pulse_ms
        ms = int(ms)
        if ms < 50:
            ms = 50
        if ms > self.max_ms:
            ms = self.max_ms
        self._last_ms = ms
        self._done = False
        self._busy = True
        self._t0 = time.ticks_ms()
        self._on()
        self._timer.start(period=ms, mode=Timer.ONE_SHOT,
                          callback=self._on_timer)
        return ms

    def poll(self):
        """
        主循环必须高频调用（建议 20~50ms 一次）。
        返回 True 表示本次调用刚刚释放了继电器。
        """
        if not self._busy:
            return False
        released = False
        if self._done:
            released = True
        elif time.ticks_diff(time.ticks_ms(), self._t0) >= self._last_ms + 200:
            # 兜底：Timer 回调没来（异常/被抢占），按 ticks 强制断电
            self._timeouts += 1
            released = True
        if released:
            self._off()
            self._busy = False
            self._done = False
        return released

    def unlock_blocking(self, ms=None, feeder=None):
        """
        阻塞版，给测试脚本用。
        :param feeder: 喂狗函数，每轮循环调一次，例如 chest_drv 的 feed
        """
        used = self.unlock(ms)
        while self._busy:
            self.poll()
            if feeder is not None:
                feeder()
            time.sleep_ms(10)
        return used

    def abort(self):
        """立即断电（异常处理 / 急停）"""
        try:
            self._timer.stop()
        except Exception:
            pass
        self._off()
        self._busy = False
        self._done = False

    def is_unlocking(self):
        return self._busy

    def is_energized(self):
        return self._busy

    def state(self):
        return 'unlocking' if self._busy else 'idle'

    def timeouts(self):
        """兜底触发次数，正常应一直为 0"""
        return self._timeouts


# ---------------- 默认单例 ----------------
_default = None


def default():
    global _default
    if _default is None:
        _default = LockController()
    return _default


def unlock(ms=None):
    return default().unlock(ms)


def poll():
    return default().poll()


def unlock_blocking(ms=None, feeder=None):
    return default().unlock_blocking(ms, feeder)


def abort():
    return default().abort()


def is_unlocking():
    return default().is_unlocking()


# ---------------- 自检 ----------------
if __name__ == '__main__':
    import chest_drv

    print('drv init:', chest_drv.init())
    lock = LockController()

    before = chest_drv.mcp_read(0x14)
    t0 = time.ticks_ms()
    used = lock.unlock_blocking(ms=500)
    dt = time.ticks_diff(time.ticks_ms(), t0)
    after = chest_drv.mcp_read(0x14)

    print('脉冲设定 %d ms，实测 %d ms' % (used, dt))
    print('OLATA before=0x%02X after=0x%02X (锁位应为 0)' % (before, after))
    print('兜底触发次数:', lock.timeouts())
    print('当前状态:', lock.state())
