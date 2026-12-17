# -*- coding: utf-8 -*-
"""
chest_ads.py — ADS1256 测量封装（设备层）
依赖：chest_drv.py（提供 SPI、CS 扩展、寄存器读写、DRDY 轮询）

【定位】
  chest_drv 只管“发命令、读寄存器、拿 24bit 原始码”
  本模块管“怎么读才准”：平均、取中值、量程切换、校准、换算成伏特

【硬件连接】
  ADS1256 CS   -> 595 的 Q1（低有效，drv 内部已处理）
  ADS1256 DRDY -> MCP GPB0（低有效，drv.ads_data_ready() 已处理）
  ADS1256 AIN0 -> 被测信号（FSR 分压节点）
  ADS1256 AINCOM -> GND（必须接，否则单端测量无基准）

【量程】
  双极性差分，满量程 ±VREF/PGA
  VREF=2.5V, PGA=1 时：±2.5V，LSB = 2*2.5/2^23 ≈ 0.596µV
"""

try:
    import utime as time
except ImportError:
    import time

import chest_drv as drv

PGA_CODE = {1: 0, 2: 1, 4: 2, 8: 3, 16: 4, 32: 5, 64: 6}
CODE_PGA = {0: 1, 1: 2, 2: 4, 3: 8, 4: 16, 5: 32, 6: 64}

DRATE_TABLE = {
    30000: 0xF0, 15000: 0xE0, 7500: 0xD0, 3750: 0xC0,
    2000: 0xB0, 1000: 0xA1, 500: 0x92, 100: 0x82,
    60: 0x72, 50: 0x63, 30: 0x53, 25: 0x43,
    15: 0x33, 10: 0x23, 5: 0x13, 2.5: 0x03,
}

MUX_AINCOM = {0: 0x08, 1: 0x09, 2: 0x0A, 3: 0x0B,
              4: 0x0C, 5: 0x0D, 6: 0x0E, 7: 0x0F}


class AdsReader(object):
    """
    :param vref:  基准电压，模块默认 2.5V
    :param pga:   增益，可选 1/2/4/8/16/32/64
    :param mux:   MUX 寄存器值，默认 0x08 (AIN0 vs AINCOM)
    :param drate: DRATE 寄存器值，默认 0x82 (100SPS)
    """

    def __init__(self, vref=2.5, pga=1, mux=0x08, drate=0x82):
        if pga not in PGA_CODE:
            raise ValueError('pga must be 1/2/4/8/16/32/64')
        self.vref = float(vref)
        self.pga = pga
        self.mux = mux
        self.drate = drate
        self._lsb = 2.0 * self.vref / (pga * 8388608.0)
        self._timeouts = 0
        self._samples = 0

    # ---------- 内部 ----------
    def _adcon(self, bufen=False):
        """ADCON = PGA 编码(bits2:0) + BUFEN(bit3)"""
        return PGA_CODE[self.pga] | (0x08 if bufen else 0x00)

    @property
    def lsb(self):
        return self._lsb

    @property
    def full_scale(self):
        """双极性满量程（±该值）"""
        return self.vref / self.pga

    # ---------- 初始化 ----------
    def init(self, selfcal=True):
        return drv.ads_init(mux=self.mux, adcon=self._adcon(False),
                            drate=self.drate, status=0x04, selfcal=selfcal)

    def is_ready(self):
        return drv.ads_data_ready()

    # ---------- 运行时改配置 ----------
    def set_pga(self, pga):
        if pga not in PGA_CODE:
            raise ValueError('pga must be 1/2/4/8/16/32/64')
        self.pga = pga
        self._lsb = 2.0 * self.vref / (pga * 8388608.0)
        drv.ads_wreg(drv.R_ADCON, self._adcon())
        drv.ads_cmd(drv.ADS_SYNC)
        drv.ads_cmd(drv.ADS_WAKEUP)
        time.sleep_ms(30)
        return self._lsb

    def set_drate(self, drate):
        self.drate = drate
        drv.ads_wreg(drv.R_DRATE, drate)
        drv.ads_cmd(drv.ADS_SYNC)
        drv.ads_cmd(drv.ADS_WAKEUP)
        time.sleep_ms(10)
        return drv.ads_rreg(drv.R_DRATE)

    def set_mux(self, mux):
        self.mux = mux
        drv.ads_wreg(drv.R_MUX, mux)
        drv.ads_cmd(drv.ADS_SYNC)
        drv.ads_cmd(drv.ADS_WAKEUP)
        return drv.ads_rreg(drv.R_MUX)

    def set_single_ended(self, ch):
        return self.set_mux(MUX_AINCOM[ch])

    def self_cal(self):
        drv.ads_cmd(drv.ADS_SELFCAL)
        return drv.ads_wait_ready(800)

    # ---------- 读取 ----------
    def read_raw(self, avg=1, timeout_ms=200, feeder=None):
        acc = 0
        n = 0
        for _ in range(max(1, avg)):
            v = drv.ads_read(timeout_ms)
            if v is None:
                self._timeouts += 1
            else:
                acc += v
                n += 1
            if feeder is not None:
                feeder()
        if n == 0:
            return None
        self._samples += n
        return acc // n

    def read_volt(self, avg=1, timeout_ms=200, feeder=None):
        raw = self.read_raw(avg, timeout_ms, feeder)
        return None if raw is None else raw * self._lsb

    def read_volt_median(self, n=5, timeout_ms=200, feeder=None):
        vals = []
        for _ in range(max(1, n)):
            v = drv.ads_read(timeout_ms)
            if v is None:
                self._timeouts += 1
            else:
                vals.append(v)
            if feeder is not None:
                feeder()
        if not vals:
            return None
        vals.sort()
        self._samples += len(vals)
        return vals[len(vals) // 2] * self._lsb

    def read_volt_avg(self, n=16, timeout_ms=200, feeder=None):
        s = 0.0
        cnt = 0
        for _ in range(max(1, n)):
            v = self.read_volt(1, timeout_ms)
            if v is not None:
                s += v
                cnt += 1
            if feeder is not None:
                feeder()
        if cnt == 0:
            return None
        return s / cnt

    # ---------- 换算 ----------
    def code_to_volt(self, raw):
        return raw * self._lsb

    def volt_to_code(self, volt):
        return int(round(volt / self._lsb))

    # ---------- 统计 ----------
    def stats(self):
        return {'samples': self._samples, 'timeouts': self._timeouts}

    def reset_stats(self):
        self._samples = 0
        self._timeouts = 0


_default = None


def default():
    global _default
    if _default is None:
        _default = AdsReader()
    return _default


def init(selfcal=True):
    return default().init(selfcal)


def read_raw(avg=1):
    return default().read_raw(avg)


def read_volt(avg=1):
    return default().read_volt(avg)


def read_volt_median(n=5):
    return default().read_volt_median(n)


if __name__ == '__main__':
    print('drv init:', drv.init())
    adc = AdsReader()
    print('ADS init:', adc.init())
    print('STATUS=0x%02X MUX=0x%02X ADCON=0x%02X DRATE=0x%02X'
          % (drv.ads_rreg(drv.R_STATUS), drv.ads_rreg(drv.R_MUX),
             drv.ads_rreg(drv.R_ADCON), drv.ads_rreg(drv.R_DRATE)))
    print('VREF=%.2fV PGA=%d FS=±%.3fV LSB=%.4f uV'
          % (adc.vref, adc.pga, adc.full_scale, adc.lsb * 1e6))
    for i in range(8):
        t0 = time.ticks_ms()
        raw = adc.read_raw(1)
        dt = time.ticks_diff(time.ticks_ms(), t0)
        if raw is None:
            print('%d: TIMEOUT' % i)
        else:
            print('%d: raw=%d V=%.6f (%d ms)'
                  % (i, raw, adc.code_to_volt(raw), dt))
        time.sleep_ms(100)
    print('median=%.6f V' % adc.read_volt_median(5))
    print('stats:', adc.stats())
