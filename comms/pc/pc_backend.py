#!/usr/bin/env python3
# pc_backend.py —— 共享工具柜「后台管理系统」（电脑端，带界面）
#
# 依赖：只用 Python 标准库（tkinter + socket），不需要安装任何第三方包。
# 运行：python pc_backend.py
#
# 功能：
#   1. 自动连接 MQTT 服务器，断开后自动重连
#   2. 实时显示终端上报的记录（时间、类型、设备、内容）
#   3. 一键下发指令（开锁 / 查询 / 自定义）
#   4. 导出记录为 CSV

import csv
import json
import os
import queue
import socket
import struct
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

# ====== 配置（和终端一致）======
BROKER = "broker.emqx.io"
PORT = 1883
CLIENT_ID = "pc-backend-gui"

TOPIC_UP = "quec/toolbox/up"
TOPIC_DOWN = "quec/toolbox/down"

DEVICE_ID = "toolbox-01"


# ================= MQTT 客户端 =================
def enc_len(n):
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
    def __init__(self, host, port, client_id):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.settimeout(0.3)
        self.buf = b""
        self.client_id = client_id
        self.pid = 0
        self.last_ping = time.time()

    def _send(self, ptype, flags, payload):
        self.sock.sendall(bytes([(ptype << 4) | flags]) + enc_len(len(payload)) + payload)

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
        if not self.buf:
            try:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise ConnectionError("broker 断开")
                self.buf += chunk
            except socket.timeout:
                return None

        h = self._read(1, 0.5)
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

    def connect(self):
        payload = enc_str("MQTT") + bytes([4, 0x02]) + struct.pack("!H", 60) + enc_str(self.client_id)
        self._send(1, 0, payload)
        while True:
            pkt = self.read_packet()
            if pkt is None:
                continue
            if pkt[0] == 2:
                return True

    def subscribe(self, topic):
        self.pid += 1
        self._send(8, 2, struct.pack("!H", self.pid) + enc_str(topic) + b"\x00")

    def publish(self, topic, message):
        if isinstance(message, str):
            message = message.encode()
        self._send(3, 0, enc_str(topic) + message)
        self.last_ping = time.time()

    def ping(self):
        self._send(12, 0, b"")
        self.last_ping = time.time()

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def parse_publish(payload):
    tlen = struct.unpack("!H", payload[:2])[0]
    return payload[2:2 + tlen].decode(), payload[2 + tlen:]


def parse_message(text):
    """把上报内容解析成 (类型, 摘要)；解析不了就原样返回"""
    try:
        obj = json.loads(text)
    except Exception:
        return "消息", text

    if not isinstance(obj, dict):
        return "消息", text

    mtype = obj.get("type", "消息")

    if mtype == "event":
        ev = obj.get("event", "?")
        names = {"borrow": "借出", "return": "归还", "overdue": "超时", "error": "异常"}
        ev_cn = names.get(ev, ev)
        parts = [ev_cn]
        if obj.get("user"):
            parts.append("用户 " + str(obj["user"]))
        if obj.get("tool"):
            parts.append("工具 " + str(obj["tool"]))
        if obj.get("slot") is not None:
            parts.append("柜格 " + str(obj["slot"]))
        return "借还", "  ".join(parts)

    if mtype == "heartbeat":
        csq = obj.get("csq")
        return "心跳", ("信号 %s" % csq) if csq is not None else "在线"

    if mtype == "ack":
        return "应答", "请求 %s → %s" % (obj.get("req_id", "?"), obj.get("result", "?"))

    return mtype, text


# ================= 界面 =================
class BackendApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("共享工具柜 · 后台管理系统")
        self.geometry("980x640")
        self.minsize(860, 560)

        self.msg_queue = queue.Queue()      # MQTT 线程 → 界面
        self.send_queue = queue.Queue()     # 界面 → MQTT 线程
        self.mq = None
        self.connected = False
        self.records = []

        self._build_ui()
        self._start_mqtt_thread()
        self.after(100, self._pump)

    # ---------- 界面布局 ----------
    def _build_ui(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        # 顶部状态栏
        top = ttk.Frame(self, padding=(12, 10))
        top.pack(fill="x")

        ttk.Label(top, text="共享工具柜后台", font=("Microsoft YaHei", 15, "bold")).pack(side="left")

        self.status_var = tk.StringVar(value="● 未连接")
        self.status_label = tk.Label(top, textvariable=self.status_var,
                                     fg="#c0392b", font=("Microsoft YaHei", 10, "bold"))
        self.status_label.pack(side="right", padx=(0, 12))

        ttk.Label(top, text="服务器 %s:%d" % (BROKER, PORT),
                  foreground="#666").pack(side="right", padx=12)

        # 中部：左表格 + 右操作
        body = ttk.Frame(self, padding=(12, 0))
        body.pack(fill="both", expand=True)

        left = ttk.LabelFrame(body, text=" 上报记录 ", padding=8)
        left.pack(side="left", fill="both", expand=True)

        cols = ("time", "kind", "dev", "detail")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", height=16)
        widths = {"time": 140, "kind": 70, "dev": 110, "detail": 380}
        for c in cols:
            self.tree.heading(c, text={"time": "时间", "kind": "类型",
                                       "dev": "设备", "detail": "内容"}[c])
            self.tree.column(c, width=widths[c], anchor="w")

        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        try:
            self.tree.tag_configure("warn", foreground="#c0392b")
            self.tree.tag_configure("ok", foreground="#1e8449")
        except Exception:
            pass

        # 右侧操作区
        right = ttk.LabelFrame(body, text=" 下发指令 ", padding=10)
        right.pack(side="right", fill="y", padx=(10, 0))

        ttk.Label(right, text="柜格号").pack(anchor="w")
        self.slot_var = tk.StringVar(value="2")
        ttk.Spinbox(right, from_=1, to=8, textvariable=self.slot_var, width=8).pack(anchor="w", pady=(2, 10))

        ttk.Button(right, text="开锁", width=16, command=self._send_open).pack(pady=3)
        ttk.Button(right, text="查询状态", width=16, command=self._send_query).pack(pady=3)

        ttk.Separator(right, orient="horizontal").pack(fill="x", pady=10)

        ttk.Label(right, text="自定义消息").pack(anchor="w")
        self.custom_var = tk.StringVar()
        ttk.Entry(right, textvariable=self.custom_var, width=20).pack(pady=(2, 6))
        ttk.Button(right, text="发送", width=16, command=self._send_custom).pack()

        ttk.Separator(right, orient="horizontal").pack(fill="x", pady=10)

        ttk.Button(right, text="导出 CSV", width=16, command=self._export_csv).pack(pady=3)
        ttk.Button(right, text="清空列表", width=16, command=self._clear).pack(pady=3)

        # 底部日志
        logframe = ttk.LabelFrame(self, text=" 运行日志 ", padding=6)
        logframe.pack(fill="x", padx=12, pady=(10, 12))

        self.log_text = tk.Text(logframe, height=6, state="disabled",
                                font=("Consolas", 9), bg="#fbfbfb")
        self.log_text.pack(fill="both", expand=True)

    # ---------- 日志 ----------
    def log(self, text):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", "[%s] %s\n" % (ts, text))
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ---------- MQTT 线程 ----------
    def _start_mqtt_thread(self):
        t = threading.Thread(target=self._mqtt_loop, daemon=True)
        t.start()

    def _mqtt_loop(self):
        while True:
            try:
                self.msg_queue.put(("status", "connecting"))
                mq = MiniMQTT(BROKER, PORT, CLIENT_ID)
                if not mq.connect():
                    raise ConnectionError("MQTT 握手失败")
                mq.subscribe(TOPIC_UP)
                self.mq = mq
                self.msg_queue.put(("status", "online"))
                self.msg_queue.put(("log", "已连接 %s:%d" % (BROKER, PORT)))

                while True:
                    # 发送队列
                    while True:
                        try:
                            topic, payload = self.send_queue.get_nowait()
                        except queue.Empty:
                            break
                        mq.publish(topic, payload)

                    pkt = mq.read_packet()
                    if pkt is not None:
                        ptype, flags, payload = pkt
                        if ptype == 3:
                            topic, raw = parse_publish(payload)
                            self.msg_queue.put(("message", topic, raw))

                    if time.time() - mq.last_ping > 30:
                        mq.ping()

            except Exception as e:
                self.msg_queue.put(("status", "offline"))
                self.msg_queue.put(("log", "连接异常：%s，5 秒后重试" % e))
                self.mq = None
                time.sleep(5)

    # ---------- 界面刷新 ----------
    def _pump(self):
        try:
            while True:
                item = self.msg_queue.get_nowait()
                kind = item[0]

                if kind == "status":
                    if item[1] == "online":
                        self.connected = True
                        self.status_var.set("● 已连接")
                        self.status_label.configure(fg="#1e8449")
                    else:
                        self.connected = False
                        self.status_var.set("● 未连接")
                        self.status_label.configure(fg="#c0392b")

                elif kind == "log":
                    self.log(item[1])

                elif kind == "message":
                    _, topic, raw = item
                    text = raw.decode("utf-8", "ignore")
                    kind_cn, detail = parse_message(text)

                    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    tag = "warn" if kind_cn in ("借还", "异常") else ""
                    self.tree.insert("", 0, values=(ts, kind_cn, DEVICE_ID, detail), tags=(tag,))
                    self.records.append([ts, kind_cn, DEVICE_ID, detail])
                    self.log("收到：%s" % text)

        except queue.Empty:
            pass

        self.after(100, self._pump)

    # ---------- 指令 ----------
    def _publish_cmd(self, obj):
        if not self.connected:
            messagebox.showwarning("未连接", "MQTT 尚未连接，请稍候或检查网络")
            return
        text = json.dumps(obj, ensure_ascii=False)
        self.send_queue.put((TOPIC_DOWN, text))
        self.log("下发：%s" % text)

    def _send_open(self):
        slot = int(self.slot_var.get()) if self.slot_var.get().isdigit() else 1
        self._publish_cmd({"type": "cmd", "cmd": "open", "slot": slot,
                           "req_id": "r%d" % int(time.time())})

    def _send_query(self):
        self._publish_cmd({"type": "cmd", "cmd": "status",
                           "req_id": "r%d" % int(time.time())})

    def _send_custom(self):
        text = self.custom_var.get().strip()
        if not text:
            return
        self._publish_cmd({"type": "cmd", "cmd": "raw", "data": text})
        self.custom_var.set("")

    def _export_csv(self):
        if not self.records:
            messagebox.showinfo("提示", "还没有记录")
            return
        path = os.path.join(os.path.expanduser("~"), "Desktop",
                            "工具柜记录_%s.csv" % datetime.now().strftime("%Y%m%d_%H%M%S"))
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["时间", "类型", "设备", "内容"])
                w.writerows(self.records)
            messagebox.showinfo("导出成功", path)
            self.log("已导出：" + path)
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    def _clear(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        self.records = []
        self.log("列表已清空")


if __name__ == "__main__":
    app = BackendApp()
    app.mainloop()
