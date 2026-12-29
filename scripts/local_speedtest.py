#!/usr/bin/env python3
"""手机本地测速：直连测候选域名/IP 的 TLS 握手延迟，输出最快入口。
在 Minis (Alpine) 里跑：python3 speedtest.py
测前务必关 VPN/代理，否则测的是隧道速度。
"""
import socket, ssl, time, urllib.request, concurrent.futures

POOL_URL = "https://raw.githubusercontent.com/fnxa0524/best-cf/main/domains-pool.txt"
IP_URL = "https://raw.githubusercontent.com/fnxa0524/best-cf/main/best-cf-ipv4.txt"
SNI = "655130.xyz"  # EDT 主力域名，测 IP 入口时用它做 SNI
TOP_N = 10
TIMEOUT = 3

def fetch(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return [l.strip() for l in r.read().decode().splitlines() if l.strip() and not l.startswith("#")]

def tls_ms(host, sni):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    best = None
    for _ in range(2):
        t0 = time.time()
        try:
            with socket.create_connection((host, 443), timeout=TIMEOUT) as s:
                with ctx.wrap_socket(s, server_hostname=sni):
                    pass
            ms = (time.time() - t0) * 1000
            best = ms if best is None else min(best, ms)
        except Exception:
            pass
    return best

def main():
    domains = fetch(POOL_URL)
    ips = [l.split(":")[0] for l in fetch(IP_URL)]
    print(f"候选域名 {len(domains)}，候选 IP {len(ips)}，开始测速（确认 VPN 已关）…")
    jobs = [(d, d) for d in domains] + [(ip, SNI) for ip in ips]
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=30) as ex:
        futs = {ex.submit(tls_ms, h, s): h for h, s in jobs}
        for f in concurrent.futures.as_completed(futs):
            ms = f.result()
            if ms:
                results.append((ms, futs[f]))
    results.sort()
    print(f"测通 {len(results)}/{len(jobs)}，最快 {TOP_N}：")
    lines = []
    for i, (ms, host) in enumerate(results[:TOP_N], 1):
        line = f"{host}:443#本地快{i}-{ms:.0f}ms"
        lines.append(line)
        print(" ", line)
    with open("local-best.txt", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("已写入 local-best.txt，把这个文件发给 Tony 或按约定上传仓库。")

if __name__ == "__main__":
    main()
