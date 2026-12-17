# -*- coding: utf-8 -*-
"""
chest_app.py -- 智能柜主状态机 (锁 + 双色灯 + 门磁 + FSR + 看门狗)
依赖: chest_drv / chest_led / chest_lock / chest_door / chest_fsr / chest_ads

流程:
  IDLE(绿) --request_unlock--> UNLOCKING(黄) --> WAIT_OPEN(黄)
      --> DOOR_OPEN(黄) --门关--> SETTLE(黄, 称重) --> IDLE(绿) + result 事件

用法:
  app = ChestApp()
  app.start()
  while True:
      app.step()                  # 或直接 app.run_forever()
  app.request_unlock('borrow')    # 刷卡/验证通过后调用
  ev = app.poll_event()           # 取事件交给上层(联网/PN532)
"""

import time

import chest_drv
import chest_ads
from chest_led import (default as led_default, LED_RED, LED_GREEN,
                       LED_YELLOW, LED_OFF)
from chest_lock import default as lock_default
from chest_door import default as door_default
from chest_fsr import FsrReader
from chest_ads import default as ads_default

# ================= 可调参数 (未知量, 实测后改) =================
PULSE_MS = 500                # 开锁通电脉冲 (ms)
DOOR_OPEN_TIMEOUT_MS = 10000  # 开锁后多久没开门算超时
DOOR_CLOSE_TIMEOUT_MS = 60000 # 门开后多久没关算超时 (只报事件, 不打断)
SETTLE_MS = 300               # 关门后等多久再称重(避震/防抖)
PRESENT_G = 50.0              # 判定"有工具"的克重阈值
FSR_SAMPLES = 5               # 称重采样次数(取中位数)
WDT_SEC = 20                  # 看门狗超时(s)
LOOP_MS = 50                  # 主循环间隔(ms)
TARE_ON_START = False         # 启动时是否空载清零(柜内不确定为空就保持 False)
# ===============================================================

# 状态
ST_IDLE = 0
ST_UNLOCKING = 1
ST_WAIT_OPEN = 2
ST_DOOR_OPEN = 3
ST_SETTLE = 4

STATE_NAME = {
    ST_IDLE: 'IDLE',
    ST_UNLOCKING: 'UNLOCKING',
    ST_WAIT_OPEN: 'WAIT_OPEN',
    ST_DOOR_OPEN: 'DOOR_OPEN',
    ST_SETTLE: 'SETTLE',
}

# 事件类型
EVT_UNLOCK_START = 'unlock_start'
EVT_UNLOCK_DONE = 'unlock_done'
EVT_DOOR_OPEN = 'door_open'
EVT_DOOR_CLOSE = 'door_close'
EVT_RESULT = 'result'
EVT_TIMEOUT_OPEN = 'timeout_open'
EVT_TIMEOUT_CLOSE = 'timeout_close'
EVT_UNAUTHORIZED_OPEN = 'unauthorized_open'
EVT_ERROR = 'error'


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


class ChestApp(object):
    def __init__(self, led=None, lock=None, door=None, fsr=None,
                 pulse_ms=PULSE_MS,
                 door_open_timeout_ms=DOOR_OPEN_TIMEOUT_MS,
                 door_close_timeout_ms=DOOR_CLOSE_TIMEOUT_MS,
                 settle_ms=SETTLE_MS,
                 present_g=PRESENT_G,
                 fsr_samples=FSR_SAMPLES,
                 wdt_sec=WDT_SEC,
                 loop_ms=LOOP_MS,
                 use_wdt=True,
                 tare_on_start=TARE_ON_START,
                 auto_init_drv=True):
        self.led = led if led is not None else led_default
        self.lock = lock if lock is not None else lock_default
        self.door = door if door is not None else door_default
        self.wdt = None
        if fsr is None:
            fsr = FsrReader(ads=ads_default, feeder=self._feed)
        self.fsr = fsr
        self.pulse_ms = int(pulse_ms)
        self.door_open_timeout_ms = int(door_open_timeout_ms)
        self.door_close_timeout_ms = int(door_close_timeout_ms)
        self.settle_ms = int(settle_ms)
        self.present_g = float(present_g)
        self.fsr_samples = int(fsr_samples)
        self.wdt_sec = int(wdt_sec)
        self.loop_ms = int(loop_ms)
        self.use_wdt = bool(use_wdt)
        self.tare_on_start = bool(tare_on_start)
        self.auto_init_drv = bool(auto_init_drv)

        self.state = ST_IDLE
        self.action = None          # 'borrow' / 'return' / None
        self._t0 = 0
        self._close_to_fired = False
        self._events = []
        self._led = None
        self.last_grams = None

    # ---------- 生命周期 ----------
    def start(self):
        """初始化全部外设, 进 IDLE 绿灯. 只调用一次"""
        if self.auto_init_drv:
            chest_drv.init()          # 595/MCP/ADS 底层初始化
        self.door.init()              # GPA4 输入+上拉 (必须在 mcp_init 之后)
        if self.tare_on_start:
            self.fsr.tare(8)
        self.lock.poll()
        self._start_wdt()
        self.state = ST_IDLE
        self.action = None
        self._events = []
        self.last_grams = None
        self._sync_led()
        return True

    def stop(self):
        try:
            self.lock.abort()
        except Exception:
            pass
        try:
            self.led.off()
        except Exception:
            pass
        if self.wdt is not None:
            try:
                self.wdt.stop()
            except Exception:
                pass

    def _start_wdt(self):
        if not self.use_wdt:
            return
        try:
            from machine import WDT
            self.wdt = WDT(self.wdt_sec)
        except Exception as e:
            print("[app] WDT 不可用:", e)
            self.wdt = None

    def _feed(self):
        w = self.wdt
        if w is not None:
            try:
                w.feed()
            except Exception:
                pass

    # ---------- 主循环 ----------
    def step(self):
        """主循环每 loop_ms(50ms) 调一次"""
        self._feed()
        self.lock.poll()
        self.door.poll()
        self._tick_fsm()
        self._sync_led()

    def run_forever(self, feed_only=False):
        """一步到位的死循环版; feed_only=True 时不跑状态机, 只喂狗+看门"""
        if not feed_only:
            self.start()
        while True:
            if feed_only:
                self._feed()
                self.door.poll()
            else:
                self.step()
            time.sleep_ms(self.loop_ms)

    # ---------- 对外动作 ----------
    def request_unlock(self, action='borrow', pulse_ms=None):
        """请求开锁. 成功进 UNLOCKING 返回 True; 状态不对返回 False"""
        if self.state != ST_IDLE:
            return False
        if self.door.closed_state() == 0:
            return False                      # 门开着, 拒绝
        self.action = action
        self._emit(EVT_UNLOCK_START, action)
        self.lock.unlock(self.pulse_ms if pulse_ms is None else int(pulse_ms))
        self._enter(ST_UNLOCKING)
        return True

    def tare(self, n=8):
        return self.fsr.tare(n)

    # ---------- 事件 ----------
    def _emit(self, etype, data=None):
        self._events.append((etype, data))
        if len(self._events) > 32:
            self._events.pop(0)

    def poll_event(self):
        """取一个事件 (type, data), 没有返回 None"""
        if not self._events:
            return None
        return self._events.pop(0)

    def events(self):
        return list(self._events)

    # ---------- 状态机 ----------
    def _enter(self, st, now=None):
        self.state = st
        self._t0 = _now_ms() if now is None else now
        if st == ST_DOOR_OPEN:
            self._close_to_fired = False

    def _tick_fsm(self):
        now = _now_ms()
        st = self.door.closed_state()

        if self.state == ST_IDLE:
            if st == 0:                       # 未授权被打开
                self.action = None
                self._emit(EVT_UNAUTHORIZED_OPEN, None)
                self._enter(ST_DOOR_OPEN, now)

        elif self.state == ST_UNLOCKING:
            if not self.lock.is_unlocking():
                self._emit(EVT_UNLOCK_DONE, self.action)
                self._enter(ST_WAIT_OPEN, now)

        elif self.state == ST_WAIT_OPEN:
            if st == 0:
                self._emit(EVT_DOOR_OPEN, self.action)
                self._enter(ST_DOOR_OPEN, now)
            elif _diff_ms(now, self._t0) >= self.door_open_timeout_ms:
                self._emit(EVT_TIMEOUT_OPEN, self.action)
                self.action = None
                self._enter(ST_IDLE, now)

        elif self.state == ST_DOOR_OPEN:
            if st == 1:
                self._emit(EVT_DOOR_CLOSE, self.action)
                self._enter(ST_SETTLE, now)
            elif (not self._close_to_fired and
                  _diff_ms(now, self._t0) >= self.door_close_timeout_ms):
                self._close_to_fired = True
                self._emit(EVT_TIMEOUT_CLOSE, self.action)

        elif self.state == ST_SETTLE:
            if _diff_ms(now, self._t0) >= self.settle_ms:
                self._do_weigh()
                self.action = None
                self._enter(ST_IDLE, now)

    def _do_weigh(self):
        w = self.fsr.read_grams_avg(self.fsr_samples)
        self.last_grams = w
        if w is None:
            self._emit(EVT_ERROR, 'fsr_read_fail')
            return
        self._emit(EVT_RESULT, {
            'action': self.action,
            'grams': w,
            'present': w >= self.present_g,
        })

    # ---------- LED ----------
    def _set_led(self, color):
        if color == self._led:
            return
        self._led = color
        try:
            self.led.set(color)
        except Exception as e:
            print("[app] led err:", e)

    def _sync_led(self):
        if self.state == ST_IDLE:
            c = LED_GREEN
        elif self.state == ST_DOOR_OPEN and self.action is None:
            c = LED_RED                    # 未授权开门
        else:
            c = LED_YELLOW
        self._set_led(c)

    # ---------- 状态查询 ----------
    def status(self):
        return {
            'state': self.state,
            'state_name': STATE_NAME.get(self.state, '?'),
            'action': self.action,
            'door': self.door.closed_state(),      # 1关 0开 None未知
            'unlocking': self.lock.is_unlocking(),
            'last_grams': self.last_grams,
            'led': self._led,
        }

    def status_line(self):
        s = self.status()
        door = '?' if s['door'] is None else ('closed' if s['door'] else 'open')
        g = 'None' if s['last_grams'] is None else '%.1f' % s['last_grams']
        return "%s action=%s door=%s lock=%s g=%s led=%s" % (
            s['state_name'], s['action'], door,
            'ON' if s['unlocking'] else 'off', g, s['led'])


default = ChestApp()


def start():
    return default.start()


def step():
    return default.step()


def run_forever():
    default.run_forever()


def request_unlock(action='borrow', pulse_ms=None):
    return default.request_unlock(action, pulse_ms)


def poll_event():
    return default.poll_event()


def status():
    return default.status()


if __name__ == "__main__":
    app = default
    app.start()
    print("=== chest_app 自检 (20 秒) ===")
    print("REPL 里可打: import chest_app; chest_app.request_unlock('borrow')")
    t0 = _now_ms()
    n = 0
    try:
        while _diff_ms(_now_ms(), t0) < 20000:
            app.step()
            if n % 20 == 0:
                print("[%4dms] %s" % (_diff_ms(_now_ms(), t0), app.status_line()))
            n += 1
            time.sleep_ms(app.loop_ms)
    finally:
        for ev in app.events():
            print("event:", ev)
        print("done")
