#!/usr/bin/env python3
"""Candidate-pool preferred domains: fastest 10 + fixed lines.

Pool: domains-pool.txt (clean Cloudflare-fronted candidates).
Every run: verify CF-fronted (DoH A in CF ranges, or HTTPS cf-ray),
TLS-handshake latency test concurrently, output the 10 fastest plus
the fixed carrier-optimised lines (not counted in the 10).
"""
import concurrent.futures, ipaddress, json, socket, ssl, sys, time
import urllib.parse, urllib.request

CF_IPS_URL = "https://www.cloudflare.com/ips-v4"
FALLBACK = """173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22
141.101.64.0/18 108.162.192.0/18 190.93.240.0/20 188.114.96.0/20
197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13
104.24.0.0/14 172.64.0.0/13 131.0.72.0/22""".split()

FIXED = ["cloudflare.seeck.cn", "ctcc.cloudflare.seeck.cn",
         "cmcc.cloudflare.seeck.cn", "cucc.cloudflare.seeck.cn",
         "icook.hk", "saas.sin.fan", "nrtcfdns.zone.id"]
TOP_N = 10

NAMES = {'cloudflare.seeck.cn': '优选-三网', 'ctcc.cloudflare.seeck.cn': '优选-电信', 'cmcc.cloudflare.seeck.cn': '优选-移动', 'cucc.cloudflare.seeck.cn': '优选-联通', 'icook.hk': '优选-港区', 'saas.sin.fan': '优选-新嘉', 'nrtcfdns.zone.id': '优选-东京', 'frost29.cf.090227.xyz': '优选-霜冻', 'cloudflare.dev': '优选-开发者', 'pages.dev': '优选-页面托管', 'cdnjs.com': '优选-脚本库', 'shopify.com': '优选-电商', 'www.speedtest.net': '优选-测速', 'www.visa.com': '优选-维萨', 'store.epicgames.com': '优选-Epic', 'store.ubi.com': '优选-育碧', 'investor.apple.com': '优选-苹果', 'glassdoor.com': '优选-求职'}


def cf_networks():
    try:
        req = urllib.request.Request(CF_IPS_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            lines = [l.strip() for l in r.read().decode().splitlines() if l.strip()]
        if lines:
            return [ipaddress.ip_network(l) for l in lines]
    except Exception:
        pass
    return [ipaddress.ip_network(l) for l in FALLBACK]


def doh_a(domain):
    url = "https://dns.google/resolve?" + urllib.parse.urlencode({"name": domain, "type": "A"})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.load(r)
    return [a["data"] for a in data.get("Answer", []) if a.get("type") == 1]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def https_fronted_by_cf(domain):
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(f"https://{domain}/", method="HEAD",
                                 headers={"User-Agent": "Mozilla/5.0"})
    try:
        headers = opener.open(req, timeout=8).headers
    except urllib.error.HTTPError as e:
        headers = e.headers
    except Exception:
        return False
    if headers is None:
        return False
    return bool(headers.get("cf-ray")) or \
        (headers.get("server") or "").strip().lower() == "cloudflare"


def tls_latency_ms(domain, ip, timeout=3.0):
    """TLS handshake time to ip:443 with SNI=domain; None on failure."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    best = None
    for _ in range(2):
        try:
            t0 = time.perf_counter()
            with socket.create_connection((ip, 443), timeout=timeout) as sock:
                with ctx.wrap_socket(sock, server_hostname=domain):
                    pass
            ms = (time.perf_counter() - t0) * 1000
            best = ms if best is None else min(best, ms)
        except Exception:
            continue
    return best


def probe(domain, nets):
    """Return (domain, latency_ms or None). None = not CF-fronted/dead."""
    try:
        ips = doh_a(domain)
    except Exception:
        ips = []
    cf_ips = []
    for raw in ips:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if any(ip in n for n in nets):
            cf_ips.append(raw)
    if not cf_ips:
        if not https_fronted_by_cf(domain):
            return domain, None
        cf_ips = ips[:1]
    if not cf_ips:
        return domain, None
    ms = tls_latency_ms(domain, cf_ips[0])
    # CF-fronted but TLS probe failed (carrier lines may reject foreign
    # probes): keep as alive with infinite latency so fixed lines stay,
    # but it can never enter the fastest-10.
    return domain, (ms if ms is not None else float("inf"))


def select(results, fixed=FIXED, top_n=TOP_N):
    """results: {domain: latency_ms|None}. Return ordered output list."""
    alive = {d: ms for d, ms in results.items() if ms is not None}
    fixed_ok = [d for d in fixed if d in alive]
    rest = sorted((d for d in alive
                   if d not in fixed and alive[d] != float("inf")),
                  key=lambda d: alive[d])[:top_n]
    return fixed_ok, rest


def main():
    nets = cf_networks()
    pool = [l.strip() for l in open("domains-pool.txt")
            if l.strip() and not l.startswith("#")]
    for d in FIXED:
        if d not in pool:
            pool.append(d)
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=50) as ex:
        for domain, ms in ex.map(lambda d: probe(d, nets), pool):
            results[domain] = ms
    fixed_ok, top = select(results)
    for d in FIXED:
        if d not in fixed_ok:
            print(f"fixed line dropped (not CF-fronted/dead): {d}")
    lines = [f"{d}:443#{NAMES.get(d, '优选域名')}" for d in fixed_ok]
    for i, d in enumerate(top, 1):
        name = NAMES.get(d, f"优选-快{i}")
        lines.append(f"{d}:443#{name}-{results[d]:.0f}ms")
    with open("best-cf-domain.txt", "w") as f:
        f.write("\n".join(lines) + "\n")
    alive = sum(1 for ms in results.values() if ms is not None)
    print(f"pool={len(pool)} alive={alive} fixed={len(fixed_ok)} top={len(top)}")
    for d in top:
        print(f"  {d} {results[d]:.0f}ms")
    if not lines:
        sys.exit(1)


if __name__ == "__main__":
    main()
