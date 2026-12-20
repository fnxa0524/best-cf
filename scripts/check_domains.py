#!/usr/bin/env python3
"""Check seed domains still front Cloudflare; write EDT-format list.

A domain counts as Cloudflare-fronted if either:
  1. an A record falls in Cloudflare's published IPv4 ranges, or
  2. an HTTPS request to it returns Cloudflare edge headers
     (cf-ray / server: cloudflare). This catches enterprise/BYOIP
     setups (e.g. shopify.com, cookiebot.com, www.tpg.com) whose IPs
     are not in the public ranges but still terminate on CF edge.
"""
import ipaddress, json, ssl, sys, urllib.parse, urllib.request

CF_IPS_URL = "https://www.cloudflare.com/ips-v4"

FALLBACK = """173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22
141.101.64.0/18 108.162.192.0/18 190.93.240.0/20 188.114.96.0/20
197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13
104.24.0.0/14 172.64.0.0/13 131.0.72.0/22""".split()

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
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.load(r)
    return [a["data"] for a in data.get("Answer", []) if a.get("type") == 1]

def resolves_to_cf(domain, nets):
    try:
        ips = doh_a(domain)
    except Exception:
        return False
    for raw in ips:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if any(ip in n for n in nets):
            return True
    return False

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None

def https_fronted_by_cf(domain):
    """True if an HTTPS HEAD returns Cloudflare edge headers."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(
        f"https://{domain}/", method="HEAD",
        headers={"User-Agent": "Mozilla/5.0"})
    try:
        resp = opener.open(req, timeout=15)
        headers = resp.headers
    except urllib.error.HTTPError as e:
        headers = e.headers
    except Exception:
        return False
    if headers is None:
        return False
    if headers.get("cf-ray"):
        return True
    return (headers.get("server") or "").strip().lower() == "cloudflare"

def is_cf_fronted(domain, nets):
    return resolves_to_cf(domain, nets) or https_fronted_by_cf(domain)

NAMES = {'cloudflare.seeck.cn': '优选-三网', 'ctcc.cloudflare.seeck.cn': '优选-电信', 'cmcc.cloudflare.seeck.cn': '优选-移动', 'cucc.cloudflare.seeck.cn': '优选-联通', 'icook.hk': '优选-港区', 'saas.sin.fan': '优选-新嘉', 'nrtcfdns.zone.id': '优选-东京', 'frost29.cf.090227.xyz': '优选-霜冻', 'cloudflare.dev': '优选-开发者', 'pages.dev': '优选-页面托管', 'cdnjs.com': '优选-脚本库', 'shopify.com': '优选-电商', 'www.speedtest.net': '优选-测速', 'www.visa.com': '优选-维萨', 'store.epicgames.com': '优选-Epic', 'store.ubi.com': '优选-育碧', 'investor.apple.com': '优选-苹果', 'glassdoor.com': '优选-求职'}


def main():
    nets = cf_networks()
    seeds = [l.strip() for l in open("domains.txt") if l.strip() and not l.startswith("#")]
    ok, bad = [], []
    for d in seeds:
        (ok if is_cf_fronted(d, nets) else bad).append(d)
    with open("best-cf-domain.txt", "w") as f:
        for d in ok:
            f.write(f"{d}:443#{NAMES.get(d, '优选域名')}\n")
    print(f"ok={len(ok)} dropped={len(bad)} {bad}")
    if not ok:
        sys.exit(1)

if __name__ == "__main__":
    main()
