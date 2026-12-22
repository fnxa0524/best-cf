# Personal-use migration of LancelotRar/best-cf-ips.
# Original project: https://github.com/LancelotRar/best-cf-ips
# Reference commit: 2c43ab86b2403a9b60abb94ac0a72245ca8717e0
# This migration is not an official release by the original author.

import ipaddress
import os
import re
import socket
import ssl
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry


SOURCES: dict[str, str] = {
    # 老牌网站
    'https://www.wetest.vip/page/cloudfront/address_v4.html': '测速站',
    'https://api.uouin.com/cloudflare.html': '麒麟',
    'https://vps789.com/openApi/cfIpApi': 'VPS789',
    'https://api.4ce.cn/api/bestCFIP': 'vvHan',
    # 第三方维护（bestcf 已筛选清单）
    'https://bestcf.pages.dev/tiancheng/all.txt': '天诚',
    'https://bestcf.pages.dev/xinyitang3/ipv4.txt': '心意堂',
    'https://bestcf.pages.dev/cfyes/ipv4.txt': 'CFYes',
    'https://bestcf.pages.dev/cmliu/all.txt': 'CM',
    'https://bestcf.pages.dev/lzj/all.txt': '辣子鸡',
    'https://bestcf.pages.dev/nirevil/ipv4.txt': 'NiREvil',
    'https://bestcf.pages.dev/ircf/ipv4.txt': 'IRCF',
    'https://raw.githubusercontent.com/gslege/CloudflareIP/refs/heads/main/SG.txt': 'Gslege',
    'https://raw.githubusercontent.com/gslege/CloudflareIP/refs/heads/main/DE.txt': 'Gslege',
    'https://raw.githubusercontent.com/gslege/CloudflareIP/refs/heads/main/US.txt': 'Gslege',
    'https://raw.githubusercontent.com/ymyuuu/IPDB/refs/heads/main/BestCF/bestcfv4.txt': 'IPDB',
}

# bestcf.pages.dev 聚合源名单：轮询时将独立老牌/GitHub 源排在前，降低单站集中度。
BESTCF_PAGES_SOURCES: set[str] = {
    name for url, name in SOURCES.items() if 'bestcf.pages.dev' in url
}

CF_IPS_URL: str = 'https://www.cloudflare.com/ips-v4'
CF_FALLBACK_CIDRS: tuple[str, ...] = (
    '173.245.48.0/20', '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22',
    '141.101.64.0/18', '108.162.192.0/18', '190.93.240.0/20', '188.114.96.0/20',
    '197.234.240.0/22', '198.41.128.0/17', '162.158.0.0/15', '104.16.0.0/13',
    '104.24.0.0/14', '172.64.0.0/13', '131.0.72.0/22',
)

PORT: str = '443'
# 默认仅输出 Cloudflare 官方段（可通过环境变量 OFFICIAL_ONLY=false 一键恢复官方8+反代20分桶）。
OFFICIAL_ONLY_DEFAULT: bool = True
OFFICIAL_ONLY_QUOTA: int = 28
# 官方段与第三方反代分桶配额（合计上限 28，精简至 20-30 条区间）；全局同 /24 仅保留一条。
OFFICIAL_QUOTA: int = 8
REGION_CN: dict[str, str] = {
    'JP': '日本', 'SG': '新加坡', 'HK': '香港',
    'KR': '韩国', 'TW': '台湾', 'US': '美国',
}
REGION_QUOTA: dict[str, int] = {
    'JP': 5,
    'SG': 4,
    'HK': 4,
    'KR': 3,
    'TW': 2,
    'US': 2,
}
HEADERS: dict[str, str] = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0'
    )
}
IPV4_PATTERN: str = r'\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b'
LOCATION_URL: str = 'https://ipinfo.io/{ip}/country'
FALLBACK_LOCATION_URL: str = 'https://api.country.is/{ip}'
OUTPUT_FILE: Path = Path('best-cf-ipv4.txt')
MAX_RETRIES: int = 3
RETRY_BACKOFF_FACTOR: float = 2.0


def _session() -> requests.Session:
    """Create a session with connection reuse and retry strategy."""
    session = requests.Session()
    session.headers.update(HEADERS)
    adapter = HTTPAdapter(
        max_retries=Retry(
            total=MAX_RETRIES,
            backoff_factor=RETRY_BACKOFF_FACTOR,
            allowed_methods={'GET'},
            status_forcelist={429, 500, 502, 503, 504},
        )
    )
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


def fetch(session: requests.Session, url: str, timeout: int = 15) -> str:
    """Fetch a URL with retry support and return response text."""
    response = session.get(url, timeout=timeout)
    response.raise_for_status()
    return response.text


def load_cf_networks(
    session: requests.Session | None = None,
) -> list[ipaddress.IPv4Network]:
    """Load official Cloudflare IPv4 CIDR ranges with static fallback."""
    if session is not None:
        try:
            text = fetch(session, CF_IPS_URL, timeout=15)
            nets = [
                ipaddress.ip_network(line.strip())
                for line in text.splitlines()
                if line.strip()
            ]
            if nets:
                return nets
        except (requests.RequestException, ValueError):
            pass
    return [ipaddress.ip_network(cidr) for cidr in CF_FALLBACK_CIDRS]


def is_official_cf_ip(ip: str, cf_nets: list[ipaddress.IPv4Network]) -> bool:
    """Return True if ip belongs to Cloudflare's published IPv4 ranges."""
    addr = ipaddress.ip_address(ip)
    return addr.version == 4 and any(addr in net for net in cf_nets)


def extract_ipv4(text: str) -> set[str]:
    """Extract valid global IPv4 addresses from arbitrary response text."""
    ips: set[str] = set()
    for match in re.finditer(IPV4_PATTERN, text):
        try:
            ip = ipaddress.ip_address(match.group())
            if ip.version == 4:
                ips.add(str(ip))
        except ValueError:
            continue
    return ips


def query_location(session: requests.Session, ip: str) -> str:
    """Query country code via ipinfo (optional token) with country.is fallback."""
    token = os.environ.get('IPINFO_TOKEN', '').strip()
    url = LOCATION_URL.format(ip=ip)
    if token:
        url = f'{url}?token={token}'
    try:
        response = session.get(url, timeout=10)
        response.raise_for_status()
        code = response.text.strip().upper()
        if re.fullmatch(r'[A-Z]{2}', code):
            return code
    except requests.RequestException:
        pass

    try:
        response = session.get(FALLBACK_LOCATION_URL.format(ip=ip), timeout=10)
        response.raise_for_status()
        code = str(response.json().get('country', '')).strip().upper()
        if re.fullmatch(r'[A-Z]{2}', code):
            return code
    except (requests.RequestException, ValueError):
        pass
    return 'XX'


def beijing_timestamp() -> str:
    """Return current Beijing time as YYYY-MM-DD HH:MM."""
    return (
        datetime.now(timezone.utc) + timedelta(hours=8)
    ).strftime('%Y-%m-%d %H:%M')


def collect_ips(session: requests.Session) -> dict[str, str]:
    """Collect IPv4 addresses from every source in sequence."""
    all_ips: dict[str, str] = {}
    for url, name in SOURCES.items():
        try:
            text = fetch(session, url)
            ips = extract_ipv4(text)
            for ip in ips:
                all_ips.setdefault(ip, name)
            print(f'  [{name}] {len(ips)} IPv4')
        except requests.RequestException as error:
            print(f'  [{name}] failed: {error}')
    return all_ips


def _fetch_location(ip: str) -> tuple[str, str]:
    """Query one country code with an independent retrying session."""
    session = _session()
    try:
        return ip, query_location(session, ip)
    finally:
        session.close()


def enrich_locations(ips: set[str], max_workers: int = 8) -> dict[str, str]:
    """Query country codes concurrently with moderate concurrency to curb 429s."""
    locations: dict[str, str] = {}
    if not ips:
        return locations
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(_fetch_location, ip): ip
            for ip in ips
        }
        for future in as_completed(futures):
            ip, location = future.result()
            locations[ip] = location
    return locations


def _extract_source(ip: str, label: str, sources: dict[str, str] | None) -> str:
    """Determine source name for round-robin balancing."""
    if sources and ip in sources:
        return sources[ip]
    parts = label.split('-')
    if len(parts) >= 2:
        return parts[-1]
    return ''


def round_robin_by_source(
    ips: list[str],
    locations: dict[str, str],
    sources: dict[str, str] | None = None,
) -> list[str]:
    """Interleave candidates across sources, prioritizing non-bestcf.pages.dev."""
    buckets: dict[str, list[str]] = defaultdict(list)
    for ip in ips:
        src = _extract_source(ip, locations.get(ip, ''), sources)
        buckets[src].append(ip)
    for src in buckets:
        buckets[src].sort(key=ipaddress.ip_address)

    ordered_sources = sorted(
        buckets.keys(),
        key=lambda s: (
            1 if (s in BESTCF_PAGES_SOURCES or s == '') else 0,
            s,
        ),
    )
    interleaved: list[str] = []
    idx = 0
    while True:
        added = False
        for src in ordered_sources:
            items = buckets[src]
            if idx < len(items):
                interleaved.append(items[idx])
                added = True
        if not added:
            break
        idx += 1
    return interleaved


def is_official_only(value: str | None = None) -> bool:
    """Return True when OFFICIAL_ONLY mode is enabled (default True)."""
    raw = os.environ.get('OFFICIAL_ONLY') if value is None else value
    if raw is None or not raw.strip():
        return OFFICIAL_ONLY_DEFAULT
    return raw.strip().lower() not in {'0', 'false', 'no', 'off'}


def apply_region_quota(
    locations: dict[str, str],
    official_ips: set[str] | None = None,
    sources: dict[str, str] | None = None,
    official_quota: int | None = None,
    official_only: bool = False,
) -> dict[str, str]:
    """Select official CF bucket (+ optional per-region proxy buckets) with global /24 dedup.

    Candidates inside each bucket are interleaved round-robin by source (non-
    bestcf.pages.dev sources prioritized) so no single aggregator dominates.
    Across all buckets, keep at most one IP per /24 prefix; skipped candidates
    advance to the next item to backfill the bucket quota.
    """
    selected: dict[str, str] = {}
    used_24: set[str] = set()
    official_set = official_ips or set()
    quota_official = (
        official_quota
        if official_quota is not None
        else (OFFICIAL_ONLY_QUOTA if official_only else OFFICIAL_QUOTA)
    )

    # 1. 官方 Cloudflare 段分桶（不依赖 ipinfo 地区，优先保证官方段占比）。
    if official_set and quota_official > 0:
        official_candidates = [ip for ip in locations if ip in official_set]
        picked = 0
        for ip in round_robin_by_source(official_candidates, locations, sources):
            if picked >= quota_official:
                break
            prefix24 = ip.rsplit('.', 1)[0]
            if prefix24 in used_24:
                continue
            used_24.add(prefix24)
            selected[ip] = locations[ip]
            picked += 1

    if official_only:
        return selected

    # 2. 第三方反代地区分桶。
    for region, quota in REGION_QUOTA.items():
        region_candidates = [
            ip for ip, label in locations.items()
            if ip not in official_set
            and label.split('-')[0] in (region, REGION_CN.get(region, region))
        ]
        picked = 0
        for ip in round_robin_by_source(region_candidates, locations, sources):
            if picked >= quota:
                break
            prefix24 = ip.rsplit('.', 1)[0]
            if prefix24 in used_24:
                continue
            used_24.add(prefix24)
            selected[ip] = locations[ip]
            picked += 1
    return selected


def check_alive_colo(ip: str) -> tuple[str, str | None]:
    """TCP+TLS to the IP with SNI cloudflare.com; return CF colo if alive."""
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((ip, 443), timeout=6) as raw:
            with ctx.wrap_socket(raw, server_hostname='cloudflare.com') as tls:
                tls.sendall(b'GET /cdn-cgi/trace HTTP/1.1\r\nHost: cloudflare.com\r\nConnection: close\r\n\r\n')
                data = tls.recv(4096).decode(errors='ignore')
        m = re.search(r'colo=([A-Z]{3})', data)
        return ip, (m.group(1) if m else None)
    except OSError:
        return ip, None


def filter_alive(
    locations: dict[str, str],
    sources: dict[str, str] | None = None,
) -> dict[str, str]:
    """Drop IPs that do not answer as Cloudflare; label region-source."""
    alive: dict[str, str] = {}
    if not locations:
        return alive
    with ThreadPoolExecutor(max_workers=20) as pool:
        futures = {pool.submit(check_alive_colo, ip): ip for ip in locations}
        for future in as_completed(futures):
            ip, colo = future.result()
            if colo:
                region_cn = REGION_CN.get(locations[ip], locations[ip])
                src = (sources or {}).get(ip, '')
                alive[ip] = f'{region_cn}-{src}' if src else region_cn
    print(f'Alive check: {len(alive)}/{len(locations)} answered as Cloudflare')
    return alive


def probe_alive_ips(ips: set[str], max_workers: int = 20) -> set[str]:
    """Return the subset of IPs answering as Cloudflare over TLS 443."""
    alive: set[str] = set()
    if not ips:
        return alive
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(check_alive_colo, ip): ip for ip in ips}
        for future in as_completed(futures):
            ip, colo = future.result()
            if colo:
                alive.add(ip)
    return alive


def write_output(
    locations: dict[str, str],
    official_ips: set[str] | None = None,
    sources: dict[str, str] | None = None,
    official_only: bool | None = None,
) -> dict[str, str]:
    """Write a stable, atomically replaced compatible output file."""
    if not locations:
        raise ValueError('refuse_to_replace_output_with_empty_pool')

    use_official_only = is_official_only() if official_only is None else official_only
    selected = apply_region_quota(
        locations,
        official_ips=official_ips,
        sources=sources,
        official_only=use_official_only,
    )
    if not selected:
        raise ValueError('refuse_to_replace_output_with_empty_pool')

    temporary = OUTPUT_FILE.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8', newline='\n') as output:
        output.write(
            f'bestips updated at#{beijing_timestamp()}\n'
        )
        for ip in sorted(selected, key=ipaddress.ip_address):
            output.write(f'{ip}:{PORT}#{selected[ip]}\n')
    temporary.replace(OUTPUT_FILE)
    return selected


def main() -> int:
    """Collect, probe, enrich, bucket, and atomically write the address pool."""
    official_only = is_official_only()
    mode = f'official-only (quota={OFFICIAL_ONLY_QUOTA})' if official_only else f'official+proxy (official={OFFICIAL_QUOTA}, proxy={sum(REGION_QUOTA.values())})'
    print(f'Collecting Cloudflare IPs... [OFFICIAL_ONLY={str(official_only).lower()}, mode={mode}]\n')
    session = _session()
    try:
        all_ips = collect_ips(session)
        cf_nets = load_cf_networks(session)
    finally:
        session.close()

    if not all_ips:
        print('No IPs collected, existing output remains unchanged')
        return 1

    # 过滤非公网 IPv4。
    global_ips: dict[str, str] = {}
    for ip, src in all_ips.items():
        try:
            if ipaddress.ip_address(ip).is_global:
                global_ips[ip] = src
        except ValueError:
            continue

    official_candidates = {
        ip for ip in global_ips if is_official_cf_ip(ip, cf_nets)
    }
    proxy_candidates = set(global_ips) - official_candidates
    print(
        f'\n{len(global_ips)} global IPv4 '
        f'(official={len(official_candidates)}, proxy={len(proxy_candidates)})'
    )

    print('Probing alive Cloudflare endpoints (TLS 443 /cdn-cgi/trace)...')
    alive_official = probe_alive_ips(official_candidates)
    if official_only:
        alive_proxy: set[str] = set()
        print(
            f'Alive official: {len(alive_official)}/{len(official_candidates)}; '
            'OFFICIAL_ONLY=true -> skipping proxy probing and geo lookup'
        )
    else:
        alive_proxy = probe_alive_ips(proxy_candidates)
        print(
            f'Alive official: {len(alive_official)}/{len(official_candidates)}; '
            f'Alive proxy: {len(alive_proxy)}/{len(proxy_candidates)}'
        )

    labeled: dict[str, str] = {}
    for ip in alive_official:
        src = global_ips.get(ip, '')
        labeled[ip] = f'美国-官方-{src}' if src else '美国-官方'

    if not official_only and alive_proxy:
        print('Querying regions for alive proxy IPs (ipinfo -> country.is fallback)...')
        proxy_locations = enrich_locations(alive_proxy, max_workers=8)
        for ip, code in proxy_locations.items():
            if code in REGION_CN:
                src = global_ips.get(ip, '')
                labeled[ip] = f'{REGION_CN[code]}-{src}' if src else REGION_CN[code]

    if not labeled:
        print('No alive labeled IPs, existing output remains unchanged')
        return 1

    selected = write_output(
        labeled,
        official_ips=alive_official,
        sources=global_ips,
        official_only=official_only,
    )
    official_written = sum(1 for ip in selected if ip in alive_official)
    print(
        f'\n{len(selected)} IPs written to {OUTPUT_FILE} '
        f'(official={official_written}, proxy={len(selected) - official_written})'
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
