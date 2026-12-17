# -*- coding: utf-8 -*-
"""
chest_door.py -- 箱门检测 (按钮开关, MCP23S17 GPA4)
依赖: chest_drv.py

默认接线:
    GPA4 ── 按钮 ── GND     内部上拉 GPPUA bit4 = 1
    平时高电平, 按下变低; 外部 10k 上拉到 3.3V 也兼容
    门关时按钮被压住(pressed), 门开时松开

调用顺序: chest_drv.init() -> door.init()
若实测按下时 raw=1, 把 ACTIVE_LOW 改成 False
若门开时按钮才被压住, 把 PRESSED_MEANS_CLOSED 改成 False
"""

import time
import chest_drv as drv

# ================= 可调参数 =================
DOOR_PORT = 'A'
DOOR_BIT = 0x10               # GPA4
ACTIVE_LOW = True             # True: 按下=低(上拉+按钮接地); False: 按下=高
PRESSED_MEANS_CLOSED = True   # 门关 = 按钮被按下
DEBOUNCE_MS = 30              # 消抖时间(ms)
# ============================================


def _now_ms():
    try:
        return time.ticks_ms()
    except Exception:
        return int(time.time() * 1000)


def _diff_ms(a, b):
    try:
        return time.ticks_diff(a, b)
    except Exception:
        return a - b


class DoorSensor(object):
    def __init__(self, bit=DOOR_BIT, port=DOOR_PORT, active_low=ACTIVE_LOW,
                 pressed_is_closed=PRESSED_MEANS_CLOSED,
                 debounce_ms=DEBOUNCE_MS):
        self.bit = int(bit)
        self.port = port
        self.active_low = bool(active_low)
        self.pressed_is_closed = bool(pressed_is_closed)
        self.debounce_ms = int(debounce_ms)
        self._inited = False
        self._last_raw = None
        self._cand_raw = None
        self._cand_ms = 0
        self._closed = None
        self._closed_ms = 0
        self._changes = 0

    # ---------- 初始化 ----------
    def init(self):
        """把对应引脚设为输入并使能内部上拉, 不影响其他位"""
        if self.port == 'A':
            iodir = drv.IODIRA
            gppu = drv.GPPUA
        else:
            iodir = drv.IODIRB
            gppu = drv.GPPUB
        drv.mcp_modify(iodir, self.bit, self.bit)   # 方向=输入
        drv.mcp_modify(gppu, self.bit, self.bit)    # 内部上拉=开
        self._inited = True
        r = self._read_raw()
        self._last_raw = r
        self._cand_raw = r
        self._cand_ms = _now_ms()
        self._closed = self._raw_to_closed(r)
        return r

    # ---------- 原始电平 ----------
    def _read_raw(self):
        v = drv.mcp_gpio(self.port)
        if v is None:
            return None
        return 1 if (v & self.bit) else 0

    def raw(self):
        """返回引脚原始电平 0/1, 失败 None"""
        return self._read_raw()

    # ---------- 语义换算 ----------
    def _raw_to_pressed(self, raw):
        if raw is None:
            return None
        if self.active_low:
            return 1 if raw == 0 else 0
        return 1 if raw else 0

    def _raw_to_closed(self, raw):
        p = self._raw_to_pressed(raw)
        if p is None:
            return None
        if self.pressed_is_closed:
            return p
        return 1 - p

    def pressed(self):
        """按钮是否被按下: 1/0/None"""
        return self._raw_to_pressed(self._read_raw())

    def state(self):
        """门状态: 1=关 0=开 None=未知"""
        return self._raw_to_closed(self._read_raw())

    def is_closed(self):
        return self.state() == 1

    def is_open(self):
        return self.state() == 0

    # ---------- 消抖读 ----------
    def read_stable(self, samples=5, interval_ms=5):
        """连续采 samples 次, 全一致才返回 raw 电平, 否则 None"""
        last = None
        n = max(1, int(samples))
        for i in range(n):
            r = self._read_raw()
            if r is None:
                return None
            if last is not None and r != last:
                return None
            last = r
            if interval_ms > 0 and i < n - 1:
                time.sleep_ms(interval_ms)
        return last

    # ---------- 主循环轮询 ----------
    def poll(self):
        """主循环每 20~50ms 调一次; 消抖确认门状态变化时返回 True"""
        if not self._inited:
            self.init()
        r = self._read_raw()
        if r is None:
            return False
        now = _now_ms()
        if r == self._last_raw:
            self._cand_raw = r
            self._cand_ms = now
            return False
        if r != self._cand_raw:
            self._cand_raw = r
            self._cand_ms = now
            return False
        if _diff_ms(now, self._cand_ms) < self.debounce_ms:
            return False
        # 新电平稳定超过 debounce_ms, 确认变化
        self._last_raw = r
        new_closed = self._raw_to_closed(r)
        if new_closed == self._closed:
            return False
        self._closed = new_closed
        self._closed_ms = now
        self._changes += 1
        return True

    def closed_state(self):
        """最近一次 poll 确认后的门状态: 1=关 0=开 None=未知"""
        if not self._inited:
            return None
        return self._closed

    def last_change_ms(self):
        return self._closed_ms

    def changes(self):
        return self._changes

    def reset_count(self):
        self._changes = 0

    def wait_change(self, timeout_ms=0, feeder=None):
        """阻塞等门状态变化; timeout_ms=0 表示一直等.
        返回 True=变化, False=超时"""
        start = _now_ms()
        while True:
            if feeder is not None:
                try:
                    feeder()
                except Exception:
                    pass
            if self.poll():
                return True
            if timeout_ms > 0 and _diff_ms(_now_ms(), start) >= timeout_ms:
                return False
            time.sleep_ms(10)


default = DoorSensor()


def init():
    return default.init()


def raw():
    return default.raw()


def pressed():
    return default.pressed()


def state():
    return default.state()


def is_closed():
    return default.is_closed()


def is_open():
    return default.is_open()


def poll():
    return default.poll()


def wait_change(timeout_ms=0, feeder=None):
    return default.wait_change(timeout_ms, feeder)


if __name__ == "__main__":
    import chest_drv

    print("=== chest_door 自检 ===")
    chest_drv.init()
    door = DoorSensor()
    door.init()
    print("请手动按/松按钮, 观察 raw 与 closed 变化 (10 秒)")
    print("初始: raw=%s pressed=%s closed=%s" %
          (door.raw(), door.pressed(), door.closed_state()))
    t0 = _now_ms()
    while _diff_ms(_now_ms(), t0) < 10000:
        if door.poll():
            print("变化! closed=%s  changes=%d" %
                  (door.closed_state(), door.changes()))
        time.sleep_ms(50)
    print("总计变化次数:", door.changes())
    print("提示: 若按下时 raw=1, 把 ACTIVE_LOW 改成 False")
