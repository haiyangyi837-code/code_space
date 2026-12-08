# mqtt_mini.py —— 模组端最小 MQTT 客户端（纯 usocket 实现，不依赖 umqtt）
#
# 协议逻辑与电脑端 pc_mqtt.py 完全一致（已在电脑上实测通过回环）。
# 只实现 QoS 0：够上报和下发指令用。

import usocket as socket
import ustruct as struct
import utime


def _enc_len(n):
    """MQTT 剩余长度（变长编码）"""
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _enc_str(s):
    if isinstance(s, str):
        s = s.encode()
    return struct.pack("!H", len(s)) + s


class MiniMQTT:
    def __init__(self, client_id, host, port=1883, keepalive=60):
        self.client_id = client_id
        self.host = host
        self.port = port
        self.keepalive = keepalive
        self.sock = None
        self.buf = b""
        self.packet_id = 0
        self.on_message = None
        self.last_send = 0

    # ---------- 连接 / 断开 ----------
    def connect(self, timeout=15):
        addr = socket.getaddrinfo(self.host, self.port)[0][-1]
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(addr)
        self.buf = b""

        payload = (_enc_str("MQTT") + bytes([4, 0x02]) +
                   struct.pack("!H", self.keepalive) + _enc_str(self.client_id))
        self._send_packet(1, 0, payload)

        # 等 CONNACK
        for _ in range(50):
            pkt = self._read_packet(0.3)
            if pkt is not None and pkt[0] == 2:
                self.sock.settimeout(0.2)
                self.last_send = self._now()
                return True
        return False

    def disconnect(self):
        try:
            self._send_packet(14, 0, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
        self.sock = None

    # ---------- 底层收发 ----------
    def _now(self):
        try:
            return utime.ticks_ms()
        except Exception:
            return 0

    def _send_packet(self, ptype, flags, payload):
        hdr = bytes([(ptype << 4) | flags]) + _enc_len(len(payload))
        data = hdr + payload
        try:
            self.sock.sendall(data)
            return
        except AttributeError:
            pass
        sent = 0
        while sent < len(data):
            n = self.sock.send(data[sent:])
            if not n:
                raise OSError("send failed")
            sent += n

    def _recv_some(self):
        try:
            data = self.sock.recv(512)
            if not data:
                raise OSError("broker closed")
            return data
        except OSError:
            return None

    def _read_packet(self, timeout=0.2):
        """读一个完整包；没有包返回 None"""
        start = self._now()
        limit = int(timeout * 1000)

        # 先拿到至少 2 字节（头 + 长度）
        while len(self.buf) < 2:
            if self._now() - start > limit:
                return None
            d = self._recv_some()
            if d is None:
                utime.sleep_ms(20)
                continue
            self.buf += d

        h = self.buf[0]
        idx = 1
        mult, length = 1, 0
        while True:
            if idx >= len(self.buf):
                d = self._recv_some()
                if d is None:
                    return None
                self.buf += d
                continue
            b = self.buf[idx]
            idx += 1
            length += (b & 0x7F) * mult
            mult *= 128
            if not (b & 0x80):
                break

        need = idx + length
        while len(self.buf) < need:
            d = self._recv_some()
            if d is None:
                return None
            self.buf += d

        payload = self.buf[idx:need]
        self.buf = self.buf[need:]
        return (h >> 4, h & 0x0F, payload)

    # ---------- 协议 ----------
    def subscribe(self, topic, qos=0):
        self.packet_id += 1
        payload = struct.pack("!H", self.packet_id) + _enc_str(topic) + bytes([qos])
        self._send_packet(8, 2, payload)

    def publish(self, topic, message):
        if isinstance(message, str):
            message = message.encode()
        self._send_packet(3, 0, _enc_str(topic) + message)
        self.last_send = self._now()

    def ping(self):
        self._send_packet(12, 0, b"")
        self.last_send = self._now()

    # ---------- 主循环调用 ----------
    def check(self, timeout=0.2):
        """处理收到的消息；调用方在循环里反复调用"""
        pkt = self._read_packet(timeout)
        if pkt is None:
            # 心跳超时则补发
            if self.keepalive and (self._now() - self.last_send) > (self.keepalive * 500):
                self.ping()
            return None

        ptype, flags, payload = pkt
        if ptype == 3:                       # PUBLISH
            tlen = struct.unpack("!H", payload[:2])[0]
            topic = payload[2:2 + tlen].decode()
            msg = payload[2 + tlen:]
            if self.on_message is not None:
                self.on_message(topic, msg)
            return (topic, msg)
        return None
