# -*- coding: utf-8 -*-
"""
chest_fsr.py  --  FSR 薄膜压力传感器封装 (ADS1256 AIN0 分压)
依赖: chest_ads.py / chest_drv.py

默认接法 (FSR_ON_TOP = True):
    3.3V --[ FSR ]-- NODE(AIN0) --[ R_FIXED 10k ]-- GND
    空载 NODE≈0V; 受压 FSR 电阻下降, NODE 电压上升; >2.5V 饱和

若实际接成 FSR 在地侧:
    3.3V --[ R_FIXED ]-- NODE --[ FSR ]-- GND
    把 FSR_ON_TOP 改成 False (此接法空载≈3.3V 会超量程, 不推荐)
"""

import math
from chest_ads import AdsReader, default as ads_default

# ================= 未知量 / 待实测替换 =================
VEXC = 3.3              # 分压激励电压 (V)
R_FIXED = 10000.0       # 固定分压电阻 (Ω)
FSR_ON_TOP = True       # True: FSR 在激励与节点之间; False: FSR 在地侧
SAT_VOLT = 2.48         # 超过此电压视为饱和(2.5V 基准不可超)
TIMEOUT_MS = 500        # 单次 ADS 读数超时
FEED_WDT = None         # 可选: 喂狗函数, 如 wdt.feed

# 占位标定表: (克重 g, FSR 电阻 Ω) —— 全部是瞎编的占位值, 到货后实测替换!
# 特点: 克重升序, 电阻降序; 换算用 log10(g)-log10(R) 线性插值
FSR_TABLE = [
    (10,    100000.0),
    (20,     50000.0),
    (50,     20000.0),
    (100,    10000.0),
    (200,     5000.0),
    (500,     2000.0),
    (1000,    1000.0),
    (2000,     500.0),
    (5000,     200.0),
    (10000,    100.0),
]
# =======================================================


class FsrReader(object):
    def __init__(self, ads=None, table=None, vexc=VEXC, r_fixed=R_FIXED,
                 fsr_on_top=FSR_ON_TOP, sat_volt=SAT_VOLT,
                 timeout_ms=TIMEOUT_MS, feeder=FEED_WDT):
        self.ads = ads if ads is not None else ads_default
        self.vexc = float(vexc)
        self.r_fixed = float(r_fixed)
        self.fsr_on_top = bool(fsr_on_top)
        self.sat_volt = float(sat_volt)
        self.timeout_ms = int(timeout_ms)
        self.feeder = feeder
        self.v_off = 0.0
        self.table = self._norm(table if table is not None else FSR_TABLE)

    # ---------- 标定表 ----------
    @staticmethod
    def _norm(table):
        t = []
        for g, r in table:
            g = float(g)
            r = float(r)
            if g > 0 and r > 0:
                t.append((g, r))
        t.sort(key=lambda x: x[0])
        if len(t) < 2:
            raise ValueError("FSR_TABLE 至少需要 2 个标定点")
        return t

    def set_table(self, table):
        self.table = self._norm(table)

    # ---------- 底层读数 ----------
    def read_volt(self, n=1, timeout_ms=None):
        """读 n 次平均电压(V), 失败返回 None"""
        n = max(1, int(n))
        t = self.timeout_ms if timeout_ms is None else int(timeout_ms)
        try:
            v = self.ads.read_volt(n, t, self.feeder)
        except Exception as e:
            print("[fsr] read_volt err:", e)
            return None
        if v is None:
            return None
        return float(v)

    # ---------- 电压 <-> 电阻 ----------
    def volt_to_ohm(self, v):
        """节点电压(已扣零点) -> FSR 电阻Ω; 开路/无效返回 None"""
        if v is None:
            return None
        v = float(v)
        if self.fsr_on_top:
            # V = VEXC * Rf / (Rfsr + Rf)
            if v <= 0.0002:
                return None
            if v >= self.vexc:
                return 0.0
            return self.r_fixed * (self.vexc - v) / v
        else:
            # V = VEXC * Rfsr / (Rf + Rfsr)
            if v >= self.vexc - 0.0002:
                return None
            if v <= 0.0:
                return 0.0
            return self.r_fixed * v / (self.vexc - v)

    # ---------- 电阻 -> 克重 ----------
    def ohm_to_grams(self, ohm):
        if ohm is None or ohm <= 0:
            return 0.0
        t = self.table
        if ohm >= t[0][1]:
            return 0.0                      # 比最轻点还轻 -> 视为空载
        if ohm <= t[-1][1]:
            return t[-1][0]                 # 超出最重标定点 -> 封顶
        for i in range(len(t) - 1):
            g0, r0 = t[i]
            g1, r1 = t[i + 1]
            if r1 <= ohm <= r0:
                lr = math.log10(ohm)
                lr0 = math.log10(r0)
                lr1 = math.log10(r1)
                if lr0 == lr1:
                    return g0
                k = (lr0 - lr) / (lr0 - lr1)
                lg0 = math.log10(g0)
                lg1 = math.log10(g1)
                return 10.0 ** (lg0 + k * (lg1 - lg0))
        return 0.0

    def volt_to_grams(self, v):
        return self.ohm_to_grams(self.volt_to_ohm(v))

    # ---------- 综合读取 ----------
    def read(self, n=1, timeout_ms=None):
        """返回 dict: ok/volt(扣零点)/raw_volt/ohm/grams/saturated"""
        raw = self.read_volt(n, timeout_ms)
        if raw is None:
            return {"ok": False, "volt": None, "raw_volt": None,
                    "ohm": None, "grams": 0.0, "saturated": False}
        sat = raw >= self.sat_volt
        v = raw - self.v_off
        if v < 0.0002:
            v = 0.0
        ohm = self.volt_to_ohm(v)
        return {"ok": True, "volt": v, "raw_volt": raw, "ohm": ohm,
                "grams": self.ohm_to_grams(ohm), "saturated": sat}

    def grams(self, n=1, timeout_ms=None):
        return self.read(n, timeout_ms)["grams"]

    def read_grams_avg(self, samples=5, n=1, timeout_ms=None):
        """采样多次取中位数(克重), 全部失败返回 None; 饱和样本丢弃"""
        vals = []
        for _ in range(max(1, int(samples))):
            d = self.read(n, timeout_ms)
            if d["ok"] and not d["saturated"]:
                vals.append(d["grams"])
            if self.feeder is not None:
                try:
                    self.feeder()
                except Exception:
                    pass
        if not vals:
            return None
        vals.sort()
        return vals[len(vals) // 2]

    # ---------- 零点 ----------
    def tare(self, n=8, verbose=True):
        """空载零点: 把当前电压记为偏移. 必须空载时调用!"""
        v = self.read_volt(n)
        if v is None:
            if verbose:
                print("[fsr] tare 失败: 读不到电压")
            return None
        if v >= self.sat_volt:
            print("[fsr] tare 警告: 空载 %.3fV 已饱和, 检查 FSR_ON_TOP 方向" % v)
        self.v_off = v
        if verbose:
            print("[fsr] tare OK: v_off=%.4f V" % v)
        return v

    def clear_tare(self):
        self.v_off = 0.0

    # ---------- 标定点采集 ----------
    def cal_point(self, grams, n=4, verbose=True):
        """放上已知重量, 返回 (g, ohm) 并打印成可粘贴的表格行"""
        d = self.read(n)
        if not d["ok"] or d["ohm"] is None:
            if verbose:
                print("[fsr] cal_point 失败: 读数无效 (g=%s, sat=%s)" %
                      (grams, d.get("saturated")))
            return None
        pair = (float(grams), float(d["ohm"]))
        if verbose:
            print("    (%.0f, %.1f),   # raw=%.4fV" %
                  (pair[0], pair[1], d["raw_volt"]))
        return pair


default = FsrReader()


def read(n=1, timeout_ms=None):
    return default.read(n, timeout_ms)


def grams(n=1, timeout_ms=None):
    return default.grams(n, timeout_ms)


def tare(n=8):
    return default.tare(n)


def cal_point(g, n=4):
    return default.cal_point(g, n)


if __name__ == "__main__":
    import time
    import chest_drv

    print("=== chest_fsr 自检 ===")
    chest_drv.init()
    ads = AdsReader()
    ads.init()
    fsr = FsrReader(ads=ads, feeder=None)

    print("请保持空载 (3 秒)...")
    time.sleep_ms(3000)
    fsr.tare(8)

    print("空载读数 (10 次):")
    for i in range(10):
        d = fsr.read(3)
        if d["ok"]:
            print("%2d: V=%.4f raw=%.4f ohm=%s g=%.1f sat=%s" % (
                i, d["volt"], d["raw_volt"],
                "None" if d["ohm"] is None else "%.1f" % d["ohm"],
                d["grams"], d["saturated"]))
        else:
            print("%2d: 读取失败" % i)
        time.sleep_ms(500)

    print("--- 标定示例: 放已知重量后调用 fsr.cal_point(克重) ---")
    print("    把输出的 (g, ohm), 行抄进文件顶部 FSR_TABLE 即可")
