#!/usr/bin/env python3
# pc_mqtt.py —— 电脑端 MQTT 客户端（纯标准库实现，不用装任何第三方包）
#
# 作用：和 4G 模组上的 mqtt_hello.py 通过公共 MQTT 服务器互发消息。
#
# 用法：
#   python pc_mqtt.py
#
# 原理：
#   电脑 ──MQTT──> broker.emqx.io <──MQTT── 4G 模组
#   两边都是"主动连出去"，所以模组在运营商 NAT 后面也能通。

import socket
import struct
import sys
import time

# ====== 配置（必须和模组端一致）======
BROKER = "broker.emqx.io"
PORT = 1883
CLIENT_ID = "pc-console-01"

TOPIC_UP = "quec/toolbox/up"      # 模组 → 电脑
TOPIC_DOWN = "quec/toolbox/down"  # 电脑 → 模组


def enc_len(n):
    """MQTT 剩余长度编码（变长）"""
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def enc_str(s):
    if isinstance(s, str):
        s = s.encode()
    return struct.pack("!H", len(s)) + s


class MiniMQTT:
    """够用就好的 MQTT 3.1.1 客户端（QoS 0）"""

    def __init__(self, host, port, client_id):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.settimeout(0.3)
        self.buf = b""
        self.client_id = client_id
        self.packet_id = 0
        self.last_ping = time.time()

    # ---------- 底层 ----------
    def _send(self, ptype, flags, payload):
        hdr = bytes([(ptype << 4) | flags]) + enc_len(len(payload))
        self.sock.sendall(hdr + payload)

    def _read(self, n, timeout=5.0):
        end = time.time() + timeout
        while len(self.buf) < n:
            if time.time() > end:
                return None
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return None
            if not chunk:
                return None
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def read_packet(self):
        """非阻塞读一个包；没有包返回 None"""
        if not self.buf:
            try:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise ConnectionError("broker 断开")
                self.buf += chunk
            except socket.timeout:
                return None

        h = self._read(1, timeout=0.5)
        if h is None:
            return None

        mult, length = 1, 0
        while True:
            b = self._read(1)
            if b is None:
                return None
            length += (b[0] & 0x7F) * mult
            mult *= 128
            if not (b[0] & 0x80):
                break

        payload = self._read(length) if length else b""
        if payload is None:
            return None
        return (h[0] >> 4, h[0] & 0x0F, payload)

    # ---------- 协议 ----------
    def connect(self):
        payload = (enc_str("MQTT") + bytes([4, 0x02]) +
                   struct.pack("!H", 60) + enc_str(self.client_id))
        self._send(1, 0, payload)
        while True:
            pkt = self.read_packet()
            if pkt is None:
                continue
            if pkt[0] == 2:
                return True
            time.sleep(0.1)

    def subscribe(self, topic, qos=0):
        self.packet_id += 1
        payload = struct.pack("!H", self.packet_id) + enc_str(topic) + bytes([qos])
        self._send(8, 2, payload)

    def publish(self, topic, message):
        if isinstance(message, str):
            message = message.encode()
        self._send(3, 0, enc_str(topic) + message)

    def ping(self):
        self._send(12, 0, b"")
        self.last_ping = time.time()

    def close(self):
        try:
            self._send(14, 0, b"")
        except Exception:
            pass
        self.sock.close()


def parse_publish(payload):
    tlen = struct.unpack("!H", payload[:2])[0]
    topic = payload[2:2 + tlen].decode()
    msg = payload[2 + tlen:].decode("utf-8", "ignore")
    return topic, msg


def main():
    print("连接 MQTT 服务器 %s:%d ..." % (BROKER, PORT))
    try:
        mq = MiniMQTT(BROKER, PORT, CLIENT_ID)
    except Exception as e:
        print("连接失败：", e)
        return

    if not mq.connect():
        print("MQTT 握手失败")
        return

    print("已连接。订阅：", TOPIC_UP)
    mq.subscribe(TOPIC_UP)

    print("")
    print("=" * 56)
    print("  输入文字回车 → 发给 4G 模组")
    print("  收到模组消息会直接打印出来")
    print("  输入 quit 退出")
    print("=" * 56)
    print("")

    # 先发一条打招呼
    mq.publish(TOPIC_DOWN, "PC 已上线")
    print("[发送] PC 已上线")

    running = True
    while running:
        pkt = mq.read_packet()

        if pkt is not None:
            ptype, flags, payload = pkt
            if ptype == 3:                      # PUBLISH
                topic, msg = parse_publish(payload)
                print("[收到] %s : %s" % (topic, msg))

        # 保持心跳
        if time.time() - mq.last_ping > 30:
            mq.ping()

        # 检查键盘输入（Windows 下用 select 不可靠，这里用轮询）
        try:
            import msvcrt
            if msvcrt.kbhit():
                line = sys.stdin.readline().strip()
                if line:
                    if line.lower() == "quit":
                        running = False
                    else:
                        mq.publish(TOPIC_DOWN, line)
                        print("[发送] %s" % line)
        except ImportError:
            line = sys.stdin.readline().strip()
            if line:
                if line.lower() == "quit":
                    running = False
                else:
                    mq.publish(TOPIC_DOWN, line)
                    print("[发送] %s" % line)

        time.sleep(0.05)

    mq.close()
    print("已断开")


if __name__ == "__main__":
    main()
