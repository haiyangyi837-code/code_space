# 无线通信模块（4G + MQTT）

> 与参赛文档第二部分「（7）无线通信模块」对应
> 硬件：EG800Z QuecDuino（EG800Z-CN）　｜　已实测通过

---

## 一、一分钟看懂

```
   ┌──────────────┐         ┌─────────────────┐         ┌──────────────┐
   │  4G 模组      │  4G LTE │  MQTT Broker    │  Internet│  电脑         │
   │  QuecPython  │ ──────> │ broker.emqx.io  │ <────── │  后台界面     │
   │  /usr/ 里的   │  1883   │      :1883      │         │  pc_backend  │
   │  三个 .py     │ <────── │                 │ ──────> │              │
   └──────────────┘         └─────────────────┘         └──────────────┘
        上报 →                                      ← 下发
```

**两端都是主动向外连接**，所以模组在运营商 NAT 后面也能互通。

---

## 二、目录结构

```
comms/
├── README.md              ← 本文件
├── device/                ← 【放在模组 /usr/ 里】
│   ├── net_check.py       ← 联网自检（先跑这个）
│   ├── mqtt_mini.py       ← MQTT 协议实现（纯 socket，无第三方依赖）
│   └── mqtt_test.py       ← 终端收发主程序
└── pc/                    ← 【放在电脑上】
    ├── pc_backend.py      ← 图形化后台（推荐，比赛演示用）
    └── pc_mqtt.py         ← 命令行版（调试用）
```

---

## 三、快速开始

### 第 1 步：板子准备

| 项目 | 要求 |
|---|---|
| SIM 卡 | **Nano-SIM**，已开通流量（移动/联通/电信都行） |
| 天线 | LTE 天线接到模组的 `LTE` 天线座 |
| 跳帽 | `VUSB EN`、`VBAT EN`、`VDDEXT EN` 三个必须短接 |

### 第 2 步：传文件到模组

用 QPYcom 的「文件」页，把 `device/` 里的**三个 .py** 拖进模组的 `/usr/`：

```
/usr/net_check.py
/usr/mqtt_mini.py
/usr/mqtt_test.py
```

### 第 3 步：联网自检（必须做）

QPYcom 交互页：

```python
import sys; sys.path.append("/usr")
```

```python
import example; example.exec("/usr/net_check.py")
```

**看到 `>>> 全部通过` 再往下走。**

### 第 4 步：启动电脑端后台

另开一个 PowerShell 窗口：

```bash
python D:\deepseek\que\QuecDuino_EG800Z\comms\pc\pc_backend.py
```

右上角变绿「● 已连接」即成功。

### 第 5 步：启动终端

回到 QPYcom 交互页：

```python
import example; example.exec("/usr/mqtt_test.py")
```

看到 `已连接并订阅：quec/toolbox/down` 即成功。

### 第 6 步：验证双向通信

| 动作 | 预期 |
|---|---|
| 终端每 15 秒发心跳 | 后台列表出现「心跳」记录 |
| 后台点「开锁」 | 终端打印 `[收到] quec/toolbox/down : {"type":"cmd",...}` |
| 后台「自定义消息」发文字 | 终端打印收到的内容 |

---

## 四、文件说明

| 文件 | 位置 | 作用 |
|---|---|---|
| `net_check.py` | 模组 `/usr/` | ① 探测固件模块 ② 查 SIM/信号 ③ 等网络就绪 ④ 测公网 TCP |
| `mqtt_mini.py` | 模组 `/usr/` | MQTT 3.1.1 客户端：CONNECT / SUBSCRIBE / PUBLISH / PING |
| `mqtt_test.py` | 模组 `/usr/` | 连 broker、订阅 down、发心跳、打印收到的指令、断线重连 |
| `pc_mqtt.py` | 电脑 | 命令行工具：键盘输入发送，收到打印 |
| `pc_backend.py` | 电脑 | **图形后台**：记录列表、指令下发、导出 CSV、状态指示 |

> `mqtt_mini.py` 是自研实现——QuecPython 固件**不含 `umqtt.simple`**，
> 因此基于 `usocket` 手写了 MQTT 报文，功能覆盖上报和下发所需的最小集合。

---

## 五、主题与消息

### 主题

| 主题 | 方向 | 用途 |
|---|---|---|
| `quec/toolbox/up` | 终端 → 后台 | 借还记录、状态、心跳、异常 |
| `quec/toolbox/down` | 后台 → 终端 | 开锁、查询、配置 |

### 消息格式（JSON）

```json
// 借还记录
{"type":"event","dev":"toolbox-01","ts":1733568000,
 "event":"borrow","user":"11223344","tool":"A1B2C3","slot":2}

// 心跳
{"type":"heartbeat","dev":"toolbox-01","ts":1733568000,"csq":20}

// 后台下发
{"type":"cmd","cmd":"open","slot":2,"req_id":"r001"}

// 终端应答
{"type":"ack","req_id":"r001","result":"ok"}
```

后台会自动把 JSON 翻译成中文摘要显示（如「借出 用户 11223344 工具 A1B2C3 柜格 2」）。

---

## 六、要改配置时改哪里

| 参数 | 文件 | 位置 |
|---|---|---|
| 服务器地址/端口 | `device/mqtt_test.py`、`pc/*.py` | 顶部 `BROKER` / `PORT` |
| 主题名 | 同上 | `TOPIC_UP` / `TOPIC_DOWN` |
| 客户端 ID | 同上 | `CLIENT_ID`（**两端不能相同**） |
| 心跳周期 | `device/mqtt_test.py` | 主循环里 `tick >= 75`（×200ms） |

---

## 七、实测数据（可写入报告）

| 项目 | 结果 |
|---|---|
| SIM 识别 | `sim.getStatus() = 1` |
| IMSI | `460021724057719`（中国移动） |
| 网络注册 | `checkNet.waitNetworkReady()` → `stage=3` |
| DNS | `broker.emqx.io` → `34.243.217.54` |
| TCP | 1883 端口连接成功 |
| 双向收发 | 模组→电脑、电脑→模组 均成功 |
| 心跳 | 15 秒一次，链路稳定 |

---

## 八、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `[--] checkNet` | 固件不同 | 脚本会自动退回 `net.start()` 路径 |
| 网络没起来 | SIM/流量/天线 | 看 `sim.getStatus()` 和信号值 |
| DNS 失败 | APN 或定向卡 | 换普通流量卡 |
| MQTT 握手失败 | 客户端 ID 冲突 | 改 `CLIENT_ID`，或等自动重连 |
| 后台收不到消息 | 主题不一致 / 电脑未连 | 核对两端 `TOPIC_*` |
| 频繁断开 | 信号弱 | 天线放窗边，看 `AT+CSQ` |

---

## 九、已知限制

| 限制 | 影响 | 演进 |
|---|---|---|
| 公共 Broker | 主题公开、无鉴权 | 自建 Mosquitto 或云 IoT |
| QoS 0 | 极端情况可能丢消息 | 升级 QoS1 + 应用层 ACK |
| 明文 1883 | 不适合生产 | 启用 TLS 8883 |
| 无离线缓存 | 断网期间数据丢失 | 本地队列 + 补传 |
| 消息为纯字符串（当前测试版） | 扩展性差 | 统一切 JSON |
