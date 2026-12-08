# mqtt_test.py —— 模组端 4G + MQTT 收发测试（不依赖 umqtt）
#
# 前置：先跑 net_check.py，确认网络和公网 TCP 都通过。
# 配对：电脑上运行 pc_mqtt.py
#
# 运行：
#   import sys; sys.path.append("/usr")
#   import example; example.exec("/usr/mqtt_test.py")

import utime
from mqtt_mini import MiniMQTT

# ====== 配置（要和 pc_mqtt.py 一致）======
BROKER = "broker.emqx.io"
PORT = 1883
CLIENT_ID = "quec-toolbox-01"

TOPIC_UP = "quec/toolbox/up"        # 模组 → 电脑
TOPIC_DOWN = "quec/toolbox/down"    # 电脑 → 模组


def on_message(topic, msg):
    try:
        text = msg.decode("utf-8", "ignore")
    except Exception:
        text = str(msg)
    print("[收到] %s : %s" % (topic, text))


def main():
    client = None
    tick = 0

    print("=== 4G MQTT 测试 ===")
    print("服务器: %s:%d" % (BROKER, PORT))

    while True:
        try:
            # ---------- 未连接：建立连接 ----------
            if client is None:
                print("正在连接 ...")
                c = MiniMQTT(CLIENT_ID, BROKER, PORT, keepalive=60)
                if not c.connect():
                    print("MQTT 握手失败，3 秒后重试")
                    utime.sleep(3)
                    continue

                c.on_message = on_message
                c.subscribe(TOPIC_DOWN)
                c.publish(TOPIC_UP, "模组已上线")
                print("已连接并订阅：", TOPIC_DOWN)
                print("现在可以在电脑的 pc_mqtt.py 窗口里发消息了")
                client = c
                tick = 0

            # ---------- 已连接：收消息 ----------
            client.check(0.3)

            # ---------- 每约 15 秒发一次心跳 ----------
            tick += 1
            if tick >= 75:
                client.publish(TOPIC_UP, "heartbeat")
                print("[发送] heartbeat")
                tick = 0

        except Exception as e:
            print("异常：", e)
            print("3 秒后重连 ...")
            try:
                if client is not None:
                    client.disconnect()
            except Exception:
                pass
            client = None
            utime.sleep(3)


if __name__ == "__main__":
    main()
