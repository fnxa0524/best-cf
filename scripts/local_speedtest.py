#!/usr/bin/env python3
"""手机本地测速 v2：先延迟筛选，再测实际下载速度，最终按速度选最快。
在 Minis (Alpine) 里跑：python3 local_speedtest.py
测前务必关 VPN/代理，否则测的是隧道速度。
结果写入 local-best.txt（每次覆盖）。
"""
import socket, ssl, time, urllib.request, concurrent.futures

POOL_URL = "https://raw.githubusercontent.com/fnxa0524/best-cf/main/domains-pool.txt"
IP_URL = "https://raw.githubusercontent.com/fnxa0524/best-cf/main/best-cf-ipv4.txt"
SNI = "655130.xyz"
TOP_N = 10
LATENCY_KEEP = 30      # 延迟筛选保留数
DOWN_BYTES = 5_000_000 # 每候选下载测速字节数
TIMEOUT = 5

def fetch(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return [l.strip() for l in r.read().decode().splitlines() if l.strip() and not l.startswith("#")]

def tls_conn(host, sni):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    s = socket.create_connection((host, 443), timeout=TIMEOUT)
    return ctx.wrap_socket(s, server_hostname=sni)

def latency_ms(host, sni):
    best = None
    for _ in range(2):
        t0 = time.time()
        try:
            with tls_conn(host, sni):
                pass
            ms = (time.time() - t0) * 1000
            best = ms if best is None else min(best, ms)
        except Exception:
            pass
    return best

def download_mbps(host):
    """连候选入口、SNI 用 speed.cloudflare.com 拉测速文件，算实际吞吐。"""
    try:
        ip = socket.gethostbyname(host)
    except Exception:
        return None
    try:
        with tls_conn(ip, "speed.cloudflare.com") as s:
            req = (f"GET /__down?bytes={DOWN_BYTES} HTTP/1.1\r\n"
                   f"Host: speed.cloudflare.com\r\nConnection: close\r\n\r\n")
            s.sendall(req.encode())
            got, t0 = 0, time.time()
            while got < DOWN_BYTES:
                chunk = s.recv(65536)
                if not chunk:
                    break
                got += len(chunk)
            dt = time.time() - t0
            if got < 200_000 or dt <= 0:
                return None
            return got * 8 / dt / 1e6
    except Exception:
        return None

def main():
    domains = fetch(POOL_URL)
    ips = [l.split(":")[0] for l in fetch(IP_URL)]
    jobs = [(d, d) for d in domains] + [(ip, SNI) for ip in ips]
    print(f"候选 {len(jobs)} 个，第一轮测延迟（确认 VPN 已关）…")
    lat = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=30) as ex:
        futs = {ex.submit(latency_ms, h, s): h for h, s in jobs}
        for f in concurrent.futures.as_completed(futs):
            ms = f.result()
            if ms:
                lat.append((ms, futs[f]))
    lat.sort()
    keep = lat[:LATENCY_KEEP]
    print(f"测通 {len(lat)}，延迟最低 {len(keep)} 个进入速度测速…")
    scored = []
    for ms, host in keep:
        mbps = download_mbps(host)
        print(f"  {host} 延迟 {ms:.0f}ms 速度 {mbps:.1f}Mbps" if mbps else f"  {host} 延迟 {ms:.0f}ms 速度测失败")
        if mbps:
            scored.append((mbps, ms, host))
    # 最终按速度排序，速度接近时延迟低的优先（排序键：速度降序）
    scored.sort(key=lambda x: -x[0])
    lines = []
    print(f"最终最快 {TOP_N}：")
    for i, (mbps, ms, host) in enumerate(scored[:TOP_N], 1):
        line = f"{host}:443#本地快{i}-{mbps:.0f}Mbps-{ms:.0f}ms"
        lines.append(line)
        print(" ", line)
    with open("local-best.txt", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("已写入 local-best.txt（覆盖旧结果）。")

if __name__ == "__main__":
    main()
