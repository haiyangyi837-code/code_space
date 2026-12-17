# -*- coding: utf-8 -*-
"""
chest_drv.py — 底层寄存器驱动（QuecDuino EG800Z / QuecPython）
仅包含：74HC595(CS扩展) / MCP23S17 / ADS1256
不包含：指示灯语义、锁、门磁、FSR、看门狗、状态机 —— 全部留给上层

依赖接线：
  595 : DIO=GPIO33 SCLK=GPIO17 RCLK=GPIO32
        Q0 -> MCP CS(低有效)   Q1 -> ADS CS(低有效)
  SPI1: MCP 用模式0，ADS 用模式1（两个独立对象，切模式只需切对象）
"""

try:
    import utime as time
except ImportError:
    import time

from machine import Pin, SPI

# =====================================================================
# 参数
# =====================================================================
SPI_CH  = 1
SPI_CLK = 0            # 档位索引：0=最慢档，够稳；可试 1

CS_MCP = 0x01          # 595 的 Q0
CS_ADS = 0x02          # 595 的 Q1

# ADS DRDY 挂在 MCP 的哪个脚（默认 GPB0）
DRDY_PORT = 'B'
DRDY_BIT  = 0x01

# =====================================================================
# 引脚 / SPI 对象
# =====================================================================
DIO  = Pin(Pin.GPIO33, Pin.OUT, Pin.PULL_DISABLE, 0)
SCLK = Pin(Pin.GPIO17, Pin.OUT, Pin.PULL_DISABLE, 0)
RCLK = Pin(Pin.GPIO32, Pin.OUT, Pin.PULL_DISABLE, 0)

spi_mcp = SPI(SPI_CH, 0, SPI_CLK)     # CPOL=0 CPHA=0
spi_ads = SPI(SPI_CH, 1, SPI_CLK)     # CPOL=0 CPHA=1

# =====================================================================
# 1. 74HC595 —— CS 扩展
# =====================================================================
_cs_shadow = 0xFF


def _shift_byte(b):
    """MSB 先出：bit7 → Q7，bit0 → Q0"""
    for i in range(7, -1, -1):
        DIO.write((b >> i) & 1)
        SCLK.write(1)
        SCLK.write(0)


def cs_write(b1, b2=0xFF, b3=0xFF):
    """b1 = 离 MCU 最近的那片 595 的输出字"""
    global _cs_shadow
    _shift_byte(b3)
    _shift_byte(b2)
    _shift_byte(b1)
    RCLK.write(1)
    RCLK.write(0)
    _cs_shadow = b1 & 0xFF


def cs_low(mask):
    """把 mask 里的位拉低（选中对应从机）"""
    cs_write(_cs_shadow & (~mask & 0xFF))


def cs_all_high():
    cs_write(0xFF)


def cs_state():
    return _cs_shadow


# =====================================================================
# 2. MCP23S17（SPI 模式 0）
# =====================================================================
MCP_W  = 0x40          # 写操作码（A0~A2 = 000）
MCP_R  = 0x41

IODIRA, IODIRB = 0x00, 0x01
IPOLA, IPOLB   = 0x02, 0x03
IOCON          = 0x05
GPPUA, GPPUB   = 0x0C, 0x0D
GPIOA, GPIOB   = 0x12, 0x13
OLATA, OLATB   = 0x14, 0x15


def mcp_write(reg, data):
    cs_low(CS_MCP)
    spi_mcp.write(bytes([MCP_W, reg & 0xFF, data & 0xFF]), 3)
    cs_all_high()


def mcp_read(reg):
    cs_low(CS_MCP)
    spi_mcp.write(bytes([MCP_R, reg & 0xFF]), 2)
    buf = bytearray(1)
    spi_mcp.read(buf, 1)
    cs_all_high()
    return buf[0]


def mcp_modify(reg, mask, val):
    """读改写，只动 mask 覆盖的位"""
    cur = mcp_read(reg)
    new = (cur & (~mask & 0xFF)) | (val & mask)
    if new != cur:
        mcp_write(reg, new)
        return True
    return False


def mcp_init(iodira=0x00, iodirb=0x03, gppua=0x00, gppub=0x02, iocon=0x08):
    """默认：A 组全输出，B0/B1 输入(B0=DRDY, B1=门磁)，B1 上拉"""
    cs_all_high()
    mcp_write(OLATA, 0x00)      # 先清锁存，防上电毛刺
    mcp_write(OLATB, 0x00)
    mcp_write(IODIRA, iodira)
    mcp_write(IODIRB, iodirb)
    mcp_write(IOCON,  iocon)    # HAEN=1，不开 ODR
    mcp_write(GPPUA,  gppua)    # A 组上拉必须为 0
    mcp_write(GPPUB,  gppub)
    return (mcp_read(IODIRA), mcp_read(IODIRB))


def mcp_gpio(port='B'):
    return mcp_read(GPIOB if port == 'B' else GPIOA)


def mcp_olat_write(port, mask, val):
    mcp_modify(OLATB if port == 'B' else OLATA, mask, val)


# =====================================================================
# 3. ADS1256（SPI 模式 1）
# =====================================================================
ADS_RDATA   = 0x01
ADS_RDATAC  = 0x03
ADS_SDATAC  = 0x0F
ADS_RESET   = 0xFE
ADS_SELFCAL = 0xF0
ADS_SYNC    = 0xFC
ADS_WAKEUP  = 0xFF

R_STATUS, R_MUX, R_ADCON, R_DRATE = 0x00, 0x01, 0x02, 0x03

VREF = 2.5
PGA  = 1
LSB  = 2.0 * VREF / (PGA * 8388608.0)


def ads_cmd(cmd):
    cs_low(CS_ADS)
    spi_ads.write(bytes([cmd & 0xFF]), 1)
    cs_all_high()


def ads_wreg(reg, val):
    cs_low(CS_ADS)
    spi_ads.write(bytes([0x50 | (reg & 0x0F), 0x00, val & 0xFF]), 3)
    cs_all_high()


def ads_rreg(reg):
    cs_low(CS_ADS)
    spi_ads.write(bytes([0x10 | (reg & 0x0F), 0x00]), 2)
    buf = bytearray(1)
    spi_ads.read(buf, 1)
    cs_all_high()
    return buf[0]


def ads_data_ready():
    """True = 有新数据（DRDY 拉低）"""
    return (mcp_gpio(DRDY_PORT) & DRDY_BIT) == 0


def ads_wait_ready(timeout_ms=200):
    t0 = time.ticks_ms()
    while not ads_data_ready():
        if time.ticks_diff(time.ticks_ms(), t0) > timeout_ms:
            return False
        time.sleep_ms(1)
    return True


def ads_read(timeout_ms=200):
    """读一次 24bit 有符号值；超时返回 None"""
    if not ads_wait_ready(timeout_ms):
        return None
    cs_low(CS_ADS)
    spi_ads.write(bytes([ADS_RDATA]), 1)
    buf = bytearray(3)
    spi_ads.read(buf, 3)
    cs_all_high()
    v = (buf[0] << 16) | (buf[1] << 8) | buf[2]
    if v & 0x800000:
        v -= 0x1000000
    return v


def ads_init(mux=0x08, adcon=0x00, drate=0x82, status=0x04, selfcal=True):
    """
    mux   0x08 = AIN0 vs AINCOM
    adcon 0x00 = PGA1, BUFEN off
    drate 0x82 = 100SPS
    status 0x04 = 开 ACAL
    """
    ads_cmd(ADS_RESET)
    time.sleep_ms(10)
    ads_cmd(ADS_SDATAC)          # 关键：不补这句，WREG 全被忽略
    ads_wreg(R_STATUS, status)
    ads_wreg(R_MUX,    mux)
    ads_wreg(R_ADCON,  adcon)
    ads_wreg(R_DRATE,  drate)
    if selfcal:
        ads_cmd(ADS_SELFCAL)
        ads_wait_ready(800)
    return ads_rreg(R_DRATE) == drate


# =====================================================================
# 4. 组合初始化 / 自检
# =====================================================================
def init(mux=0x08, drate=0x82):
    cs_all_high()                # 第一句：595 上电锁存为 0，必须全拦
    time.sleep_ms(10)
    mcp_init()
    return ads_init(mux=mux, drate=drate)


if __name__ == '__main__':
    print('init:', init())
    print('IODIRA=0x%02X IODIRB=0x%02X IOCON=0x%02X' %
          (mcp_read(IODIRA), mcp_read(IODIRB), mcp_read(IOCON)))
    print('STATUS=0x%02X MUX=0x%02X ADCON=0x%02X DRATE=0x%02X' %
          (ads_rreg(R_STATUS), ads_rreg(R_MUX),
           ads_rreg(R_ADCON), ads_rreg(R_DRATE)))
    print('GPB=0x%02X  DRDY_ready=%s' % (mcp_gpio('B'), ads_data_ready()))
    for i in range(5):
        raw = ads_read()
        print('raw=%s  V=%s' % (raw, None if raw is None else '%.5f' % (raw * LSB)))
        time.sleep_ms(200)
