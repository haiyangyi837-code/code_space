# `chest`模块 文档

## `chest_drv.py`

**上层怎么用**（以后 `board.py` 或主程序里）

```python
import drv

drv.init()                                   # 595+MCP+ADS 一次到位
drv.mcp_olat_write('A', 0x08, 0x08)          # 例：GPA3 拉高（绿灯）
v = drv.ads_read(200)
if v is not None:
    volt = v * drv.LSB
```

**驱动层刻意不做的事**：不判断谁是红谁是绿、不开锁、不换算 FSR、不喂狗、不 `sleep` 长等待。这样你以后改写状态机、换 IO 分配、甚至换板子，都不用碰这个文件。唯一“业务沾边”的是 `DRDY_PORT/DRDY_BIT` 和 `mcp_init()` 的默认参数，改一行就能适配新接线。

## `chest_led.py`

### 硬件

| 颜色 | MCP 引脚 | 位值 | 说明 |
|---|---|---|---|
| 红 | GPA2 | `0x04` | 高电平亮 |
| 绿 | GPA3 | `0x08` | 高电平亮 |
| 黄 | GPA2+GPA3 | `0x0C` | 两路同亮混合 |
| 灭 | — | 0 | 上电默认 |

- 共阴双色 LED，**每路独立限流电阻**（3.3V：红 130Ω≈10mA、330Ω≈4mA），不要两路共用一个电阻。
- MCP 单脚最大 25mA，10mA 完全安全。
- **GPA0 是电插锁**：所有写入都走 `mcp_olat_write` 读改写，只动 `0x04|0x08` 两位。

### 颜色常量

| 常量 | 值 | 字符串别名 |
|---|---|---|
| `LED_OFF` | 0 | `'off'` `'none'` |
| `LED_RED` | 1 | `'red'` `'r'` |
| `LED_GREEN` | 2 | `'green'` `'g'` |
| `LED_YELLOW` | 3 | `'yellow'` `'y'` `'both'` |

### 接口

| 方法 | 说明 | 返回 |
|---|---|---|
| `LedIndicator(red_bit=0x04, green_bit=0x08, port='A', active_high=True)` | 构造，构造时自动灭灯 | 对象 |
| `set(color)` | 设置颜色，接受常量或字符串 | 生效的颜色常量 |
| `red() / green() / yellow() / off()` | 快捷设置 | 同上 |
| `get()` | 当前颜色常量 | int |
| `get_name()` | 当前颜色名 | str |
| `toggle()` | 红↔绿互换 | 常量 |
| `blink(color='yellow', times=3, on_ms=200, off_ms=200, restore=True)` | **阻塞**闪烁 | 结束后的颜色 |

模块级同名函数（`chest_led.set()` 等）操作懒加载默认实例，用法更短。

### 用法

```python
import chest_drv, chest_led

chest_drv.init()                 # 必须先 init，MCP 才配好

led = chest_led.LedIndicator()   # 或 chest_led.default()

led.green()                      # 空闲可借
led.yellow()                     # 操作中
led.red()                        # 锁定 / 异常
led.off()                        # 休眠
led.blink('red', 3, 150, 150)    # 报警闪三下后恢复原色
print(led.get(), led.get_name())
```

### 状态机建议语义

| 场景 | 颜色 |
|---|---|
| 待机、可租借 | 绿 |
| 正在读卡 / 称重 / 通信中 | 黄 |
| 已锁定、故障、余额不足 | 红 |
| 夜间休眠 | 灭 |

### 注意事项

1. **必须先 `chest_drv.init()`** 再实例化，否则 IODIR 还是输入，灯不会亮（或出现上拉误亮）。
2. `blink()` 是阻塞的，最长 `times*(on_ms+off_ms)`；超过约 5s 要留意看门狗，建议单次 `times≤5`。
3. 想非阻塞闪烁就在主循环里用时间戳做状态机，**不要在 Timer 回调里操作 SPI**（回调上下文里做总线读写不稳）。
4. `active_high=False` 可适配共阳 LED（此时驱动逻辑自动取反）。
5. 模块级函数首次调用才创建实例，避免 `import` 阶段就碰硬件。

## `chest_lock.py`

### 使用示例

```python
import chest_drv, chest_lock, chest_led, time

chest_drv.init()
lock = chest_lock.LockController()
led  = chest_led.LedIndicator()

def 开柜():
    led.yellow()
    lock.unlock(500)          # 只给 0.5s，立刻返回

while True:
    if lock.poll():           # 脉冲结束，继电器已断电
        led.green()           # 或者等门磁判断
    time.sleep_ms(30)
```

### 器件与时序

| 项目 | 值 | 说明 |
|---|---|---|
| 开锁方式 | 通电 | 断电即恢复锁定，无需“关锁”命令 |
| 默认脉冲 | 500 ms | 足够让锁舌完全缩回 |
| 硬上限 | 2000 ms | 超过会被自动截断，保护线圈 |
| 最小脉冲 | 50 ms | 防止误触发过短无法开锁 |
| 落锁 | 机械 | 关门自动落锁，软件不参与 |

### 接口

| 方法 | 说明 | 返回 |
|---|---|---|
| `LockController(bit=0x01, port='A', active_high=True, pulse_ms=500, max_ms=2000)` | 构造并立即断电 | 对象 |
| `unlock(ms=None)` | 发起脉冲，**立即返回** | 实际生效的 ms |
| `poll()` | 主循环调用，到点断电，带 ticks 兜底 | True=本次释放了继电器 |
| `unlock_blocking(ms=None, feeder=None)` | 阻塞版，测试用 | 实际 ms |
| `abort()` | 立即断电、取消脉冲 | None |
| `is_unlocking()` / `is_energized()` | 是否正在通电 | bool |
| `state()` | `'idle'` / `'unlocking'` | str |
| `timeouts()` | 兜底触发次数（正常恒为 0） | int |

### 注意事项

1. **`poll()` 必须被主循环高频调用**，建议 20~50ms 周期。主循环里若有 `sleep_ms(1000)` 这种长阻塞，通电时间会被拉长到 1s 以上，虽然还有兜底的 200ms 余量，但没必要冒险。
2. **回调里不碰 SPI**：`_on_timer` 只 `stop()` 加置 flag，真正的 `_off()` 在主循环 `poll()` 里做。这样既满足文档“回调必须 stop”的要求，也避开了定时器上下文操作总线的风险。
3. **与非 LED 共用 OLATA**：所有写操作都走 `mcp_olat_write(port, mask, val)`，只动 `0x01` 这一位，红绿灯（0x04/0x08）不会被牵连。
4. **首次上电先断电**：构造函数里就 `_off()`，避免 595/上电瞬间误吸合。
5. **不要连续狂点 `unlock()`**：切继电器的瞬间电流冲击大，两次开锁之间至少留 200ms 间隔（可以在业务层做节流）。
6. **兜底机制**：`timeouts()` 正常应恒为 0；如果变成非 0，说明 Timer 回调没按时执行，要查是不是被长阻塞拖住了。

## `chest_ads.py`

### 接口速查

| 方法 | 说明 | 返回 |
|---|---|---|
| `AdsReader(vref=2.5, pga=1, mux=0x08, drate=0x82)` | 构造，不碰硬件 | 对象 |
| `init(selfcal=True)` | 复位+配置+自校准 | bool |
| `read_raw(avg=1, timeout_ms=200, feeder=None)` | 原始码平均 | int / None |
| `read_volt(avg=1, ...)` | 伏特 | float / None |
| `read_volt_median(n=5, ...)` | 中值滤波，抗毛刺 | float / None |
| `read_volt_avg(n=16, ...)` | 多次平均抑噪 | float / None |
| `set_pga(pga)` | 改增益并重算 LSB | 新 LSB |
| `set_drate(drate)` / `set_mux(mux)` | 改采样率 / 通道 | 回读值 |
| `set_single_ended(ch)` | 切到 AINch vs AINCOM | 回读值 |
| `self_cal()` / `is_ready()` | 手动校准 / DRDY 状态 | bool |
| `code_to_volt` / `volt_to_code` | 码值换算 | float / int |
| `stats()` / `reset_stats()` | 采样数 / 超时数 | dict |

### 量程对照

| PGA | 满量程(±) | LSB |
|---|---|---|
| 1 | 2.500 V | 0.596 µV |
| 2 | 1.250 V | 0.298 µV |
| 4 | 0.625 V | 0.149 µV |
| 8 | 0.3125 V | 74.5 nV |
| 16 | 0.156 V | 37.3 nV |
| 32 | 0.078 V | 18.6 nV |
| 64 | 0.039 V | 9.3 nV |

FSR 分压节点在 0.5~2.5V，用 `pga=1` 即可；增益越大输入范围越窄，超量程会削顶。

### 注意

1. RESET 后必须补 SDATAC，否则 WREG 全部静默失效（`chest_drv.ads_init()` 已处理）。
2. DRDY 为高时读会拿到旧码，`drv.ads_read()` 带轮询与超时，超时返回 `None`，别当 0。
3. 改 PGA/MUX 后要 SYNC+WAKEUP 再等稳定，模块已加延时。
4. BUFEN 默认关（10k 源阻抗够用），换高阻源再考虑打开。
5. 100SPS 下每次约 10ms，`read_volt_median(5)` 约 50ms，长循环记得传 `feeder`。
6. `stats()['timeouts']` 正常应为 0，长期非 0 要查 DRDY 接线和 IODIRB。

## `chest_fsr.py`

下面是使用方式和三个你需要实测后填进去的未知量。

**一、必填的未知量**

| 变量 | 默认值 | 含义 | 怎么改 |
|---|---|---|---|
| `FSR_ON_TOP` | `True` | `True` 表示 `3.3V→FSR→AIN0→10k→GND` | 空载读 0.00V 就对；若空载读 ~2.48V 饱和则改 `False` |
| `VEXC` | `3.3` | 分压激励电压 | 按实际 3.3V/5V 填 |
| `R_FIXED` | `10000.0` | 固定电阻 | 10k 饱和点约 300g，想称到 1kg 换 2.2k（这时 `R_FIXED` 也要跟着改） |
| `FSR_TABLE` | 占位噪声 | `(克重, 电阻Ω)` 列表 | 到货后用 `cal_point()` 实测替换 |

**二、标定流程（到货后）**

1. 焊好分压，空载跑 `python chest_fsr.py` 自检：空载电压应 ≈0.00V，手指按上去电压应升到 1~2V；
2. 在 `__main__` 里或 REPL 中 `fsr.tare(8)` 记零点；
3. 依次放已知重量（瓶装水 550g、手机约 200g、书、砝码等），每放一个调 `fsr.cal_point(重量)`，把打印出的 `(g, ohm),` 行抄进 `FSR_TABLE`；
4. 至少 4~5 个点，覆盖你要用的重量段；表不用手动排序，构造时会自动按克重排。

**三、接口速查**

| 方法 | 作用 |
|---|---|
| `read(n=1)` | 返回 dict：`volt`/`raw_volt`/`ohm`/`grams`/`saturated`/`ok` |
| `grams(n=1)` | 直接取当前克重 |
| `read_grams_avg(samples=5)` | 多采中位数，丢弃饱和样本，抗抖动用 |
| `tare(n=8)` / `clear_tare()` | 记空载零点 / 清除零点 |
| `cal_point(g, n=4)` | 采集一个标定点并打印表格行 |
| `volt_to_ohm(v)` / `ohm_to_grams(r)` | 单独换算，调试用 |

**注意**
- FSR 的克重只是名义值，别纠结到克；主状态机里建议按 `read_grams_avg()` 和阈值判定“空/有物”两档，演示更稳。
- `saturated=True` 表示超 2.5V 基准，读数已失真（此时 `grams` 会封顶到表最大值），遇到就调小 `R_FIXED` 或减小压力。
- 如果空载时 `read()` 一直返回 `ohm=None`，说明电压几乎为 0、FSR 开路，是正常空载状态，`grams=0.0`。

## `chest_door.py`

门检测这块与之前不同：之前暂定仓门磁接 GPB1，现在改到 GPA4。需要注意，GPA4 和锁（GPA0）、红灯（GPA2）、绿灯（GPA3）都在 A 口，所以 `chest_drv.mcp_init` 默认的 `iodira=0x00` 会把 GPA4 配成输出。`chest_door.init()` 会显式把 GPA4 改回输入并使能内部上拉，以兜底处理；调用顺序仍是 `chest_drv.init()` → `door.init()`。

**接口速查**

| 方法 | 作用 |
|---|---|
| `init()` | 设 GPA4 输入 + 内部上拉，初始化消抖状态 |
| `raw()` / `pressed()` | 原始电平 / 按钮按下状态（0/1/None） |
| `state()` / `is_closed()` / `is_open()` | 门状态（1=关 0=开） |
| `poll()` | 主循环 20~50ms 调一次，消抖确认变化返回 True |
| `closed_state()` | 最近一次 poll 确认后的状态，主状态机用这个 |
| `wait_change(timeout_ms, feeder)` | 阻塞等变化，带喂狗（调试/单步用） |
| `changes()` / `reset_count()` | 变化次数 |

**接线与实测注意**
- 默认接法：GPA4 接按钮再接 GND，内部上拉。MCP23S17 内部上拉约 100kΩ，线长或干扰大时在 GPA4 和 3.3V 之间加 10kΩ 外部上拉更稳，代码不用改。
- 自检时按一下按钮，看打印的 `raw`：按下变 0 就是默认配置正确；按下变 1 就把 `ACTIVE_LOW=False`。若门关时按钮是松开的，把 `PRESSED_MEANS_CLOSED=False`。
- 建议顺手改 `chest_drv.py` 里 `mcp_init` 的默认值：`iodira=0x10, gppua=0x10`，`iodirb=0x01, gppub=0x00`（GPA4 输入上拉、GPB1 不再用），这样就算忘了调 `door.init()` 也不会把门检测脚设成输出。不改也行，`door.init()` 已兜底。

*注:未修改`chest_drv.py`*

## `chest_app.py`

**状态机一览**

| 状态 | 灯 | 进入条件 | 离开条件 |
|---|---|---|---|
| IDLE | 绿 | 启动 / 称重完成 / 开门超时 | `request_unlock()` → UNLOCKING；门被打开 → DOOR_OPEN（红，报警） |
| UNLOCKING | 黄 | 锁脉冲进行中 | 锁脉冲结束 → WAIT_OPEN |
| WAIT_OPEN | 黄 | 锁通电结束，等门开 | 门开 → DOOR_OPEN；超过 `DOOR_OPEN_TIMEOUT_MS`(10s) → 回 IDLE，发 `timeout_open` |
| DOOR_OPEN | 黄（未授权时红） | 门已打开 | 门关 → SETTLE；超过 `DOOR_CLOSE_TIMEOUT_MS`(60s) 只发一次 `timeout_close`，继续等 |
| SETTLE | 黄 | 门刚关 | 等 `SETTLE_MS`(300ms) → 读 FSR（5 次中位数）→ 发 `result` → IDLE |

**事件列表（`poll_event()` 取出）**

| 事件 | data | 说明 |
|---|---|---|
| `unlock_start` | action | 开始开锁 |
| `unlock_done` | action | 锁脉冲结束 |
| `door_open` | action 或 None | 门开；None 表示未授权 |
| `door_close` | action | 门关 |
| `result` | `{'action','grams','present'}` | 关门后的称重结果，`present` 是 `grams >= PRESENT_G` |
| `timeout_open` | action | 开锁后门没开 |
| `timeout_close` | action | 门开了很久没关 |
| `unauthorized_open` | None | IDLE 下门被打开 |
| `error` | 字符串 | 例如 FSR 读失败 |

**与队友对接的最小示例**

```python
import chest_app
app = chest_app.default
app.start()
while True:
    app.step()
    time.sleep_ms(50)                    # 或者直接 app.run_forever()
    # 刷卡验证通过后:
    # app.request_unlock('borrow')
    ev = app.poll_event()
    if ev:
        etype, data = ev
        # 这里处理 result / door_open / timeout ... 并上报服务器
```

**你必须实测后填的未知量**

- `PRESENT_G`：判定“仓里有工具”的克重阈值。等 FSR 标定完再定；如果工具较轻（比如 100g 以内），可设 20~30g，只要空载读数稳定在个位数克就行。
- `PULSE_MS`：默认 500ms，锁的硬上限 2s。
- `DOOR_OPEN_TIMEOUT_MS` / `DOOR_CLOSE_TIMEOUT_MS`：按比赛演示节奏调，开锁后 10s 不开门才超时；演示时有点长可以改 5s。
- `TARE_ON_START`：如果柜里每次上电都保证空载，可以改成 True；否则保持 False，只在标定后手动调用 `app.tare()`。
- `WDT_SEC`：20s 够用（`step()` 每 50ms 喂一次；称重最多 ~2.5s）。如果你之前实测空循环 10s 复位、`WDT(20)` 能顶住就没问题。

**两个小提醒**
- `start()` 里先 `chest_drv.init()` 再 `door.init()`，顺序别反，否则 GPA4 会被 `mcp_init` 的 `iodira=0x00` 设回输出。
- `run_forever(feed_only=True)` 是给队友“单测 PN532 或联网时只保活柜子”用的。
