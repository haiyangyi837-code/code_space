# net_check.py —— 4G 联网自检（先跑这个，再跑 MQTT）
#
# 检查顺序：
#   ① 固件里有哪些网络模块
#   ② SIM 卡是否就绪、能否拨号上网
#   ③ 能不能真的连上公网 TCP（用 MQTT 服务器做靶子）
#
# 运行：
#   import sys; sys.path.append("/usr")
#   import example; example.exec("/usr/net_check.py")

import utime


def probe_modules():
    print("=== ① 固件模块探测 ===")
    for name in ("net", "checkNet", "dataCall", "sim", "usocket", "request", "umqtt.simple"):
        try:
            __import__(name)
            print("   [OK] %s" % name)
        except Exception as e:
            print("   [--] %s   (%s)" % (name, e))


def probe_apis():
    """逐个尝试常见的状态查询接口，能拿到什么就打印什么"""
    print("\n=== ② 状态接口探测 ===")

    trials = (
        ("sim", ("getStatus", "getImsi", "getIccid", "getSimNumber")),
        ("net", ("getCsq", "getModemStatus", "getLocalIP", "getNetStatus",
                 "getSimStatus", "getSignalStrength")),
        ("dataCall", ("getInfo", "getStatus")),
    )

    for mod_name, funcs in trials:
        try:
            mod = __import__(mod_name)
        except Exception as e:
            print("   [--] %s 模块不可用 (%s)" % (mod_name, e))
            continue

        for fn in funcs:
            if not hasattr(mod, fn):
                continue
            try:
                print("   %s.%s() = %s" % (mod_name, fn, getattr(mod, fn)()))
            except Exception as e:
                print("   %s.%s() 异常: %s" % (mod_name, fn, e))


def wait_network(timeout=60):
    print("\n=== ② 等待网络就绪 ===")

    # 路径 1：checkNet（QuecPython 最常见的封装）
    try:
        import checkNet
        print("   使用 checkNet.waitNetworkReady(%d) ..." % timeout)
        stage, state = checkNet.waitNetworkReady(timeout)
        print("   返回: stage=%s  state=%s" % (stage, state))
        # stage=3 表示网络就绪
        return stage == 3
    except Exception as e:
        print("   checkNet 不可用:", e)

    # 路径 2：net 模块直接拨号
    try:
        import net
        print("   尝试 net.start() ...")
        net.start()
        for i in range(timeout):
            try:
                if net.getModemStatus():
                    print("   拨号成功（第 %d 秒）" % i)
                    return True
            except Exception:
                pass
            utime.sleep(1)
        print("   拨号超时")
        return False
    except Exception as e:
        print("   net 模块不可用:", e)

    return False


def tcp_test(host="broker.emqx.io", port=1883, timeout=15):
    print("\n=== ③ 公网连通性测试（%s:%d）===" % (host, port))
    try:
        import usocket
        info = usocket.getaddrinfo(host, port)
        addr = info[0][-1]
        print("   DNS 解析结果:", addr)

        s = usocket.socket(usocket.AF_INET, usocket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(addr)
        print("   TCP 连接成功")
        s.close()
        return True
    except Exception as e:
        print("   TCP 失败:", e)
        return False


if __name__ == "__main__":
    print("=" * 50)
    print("4G 联网自检")
    print("=" * 50)

    probe_modules()
    probe_apis()

    net_ok = wait_network()
    if not net_ok:
        print("\n>>> 网络没起来。请检查：")
        print("    1) SIM 卡是否插好（Nano-SIM，缺口朝里）")
        print("    2) SIM 卡是否开通流量、是否欠费")
        print("    3) 天线是否接好（LTE 天线座）")
        print("    4) 信号是否够（室内可把天线拉出来靠窗）")
    else:
        tcp_ok = tcp_test()
        if tcp_ok:
            print("\n>>> 全部通过，可以跑 mqtt_test.py 了")
        else:
            print("\n>>> 能拨号但连不上公网，可能是 APN 或运营商限制")

    print("\n自检结束")
