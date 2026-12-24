#!/usr/bin/env python3
"""Collect live JP/KR residential OpenVPN nodes from VPN Gate into a Mihomo proxy-provider YAML.

Outputs `vpngate-home.yaml` containing clean `proxies:` entries without hardcoding `dialer-proxy`
(injected at runtime by clashmi.js override).
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import ipaddress
import os
import re
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

VPNGATE_API_URL = "https://www.vpngate.net/api/iphone/"
IP_API_BATCH_URL = "http://ip-api.com/batch?fields=query,status,proxy,hosting"
COUNTRY_QUOTAS = {"JP": 8, "KR": 4}
BATCH_MAX = 100
DEFAULT_TIMEOUT = 15
TCP_TIMEOUT = 4.0
MAX_WORKERS = 16
MIN_COUNT_DEFAULT = 2

_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:-]+$")
_TAG_PATTERNS = {
    tag: re.compile(rf"<{tag}>\s*(.*?)\s*</{tag}>", re.S | re.I)
    for tag in ("ca", "cert", "key")
}


def safe_token(value: str | None) -> bool:
    """Return True if a node-supplied scalar is safe to emit unquoted into YAML."""
    return bool(value) and bool(_TOKEN_RE.match(str(value)))


def clean_name_part(value: str, limit: int = 24) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]", "-", str(value or ""))
    s = re.sub(r"-{2,}", "-", s).strip("-._")[:limit].strip("-._")
    return s or "node"


def build_node_name(country: str, ip: str, hostname: str) -> str:
    short_host = str(hostname or "").replace("public-vpn", "pubvpn")
    suffix = hashlib.sha1(f"{ip}|{hostname}".encode("utf-8")).hexdigest()[:4]
    return f"{country}-{clean_name_part(short_host)}-{suffix}"


def ipv4_slash24(addr: str) -> str | None:
    try:
        ip_obj = ipaddress.ip_address(str(addr).strip())
        if isinstance(ip_obj, ipaddress.IPv4Address):
            parts = str(ip_obj).split(".")
            return ".".join(parts[:3])
    except ValueError:
        return None
    return None


def _normalize_pem(text: str | None) -> str | None:
    if not text:
        return None
    cleaned = "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines()).strip()
    return cleaned or None


def parse_ovpn(b64_data: str) -> dict[str, Any] | None:
    """Parse base64-encoded OpenVPN config from VPN Gate.

    Accepts only explicit TCP profiles with non-empty CA and safe scalar tokens.
    """
    if not b64_data:
        return None
    try:
        compact = "".join(str(b64_data).split())
        cfg = base64.b64decode(compact, validate=True).decode("utf-8", errors="replace")
    except Exception:
        return None

    remote = re.search(r"^remote\s+(\S+)\s+(\d+)", cfg, re.M)
    proto = re.search(r"^proto\s+([A-Za-z0-9-]+)", cfg, re.M)
    cipher = re.search(r"^cipher\s+(\S+)", cfg, re.M)
    auth = re.search(r"^auth\s+(\S+)", cfg, re.M)

    if not remote or not proto:
        return None

    proto_val = proto.group(1).strip().lower()
    if proto_val != "tcp":
        return None

    server = remote.group(1).strip()
    try:
        port = int(remote.group(2))
    except ValueError:
        return None
    if not (1 <= port <= 65535):
        return None

    cipher_val = (cipher.group(1).strip() if cipher else "AES-128-CBC")
    auth_val = (auth.group(1).strip().upper() if auth else "SHA1")
    ca = _normalize_pem(_TAG_PATTERNS["ca"].search(cfg).group(1) if _TAG_PATTERNS["ca"].search(cfg) else None)
    cert_m = _TAG_PATTERNS["cert"].search(cfg)
    key_m = _TAG_PATTERNS["key"].search(cfg)
    cert = _normalize_pem(cert_m.group(1) if cert_m else None)
    key = _normalize_pem(key_m.group(1) if key_m else None)

    if not ca or "BEGIN CERTIFICATE" not in ca:
        return None
    if not (safe_token(server) and safe_token(cipher_val) and safe_token(auth_val)):
        return None

    return {
        "server": server,
        "port": port,
        "proto": "tcp",
        "cipher": cipher_val,
        "auth": auth_val,
        "ca": ca,
        "cert": cert,
        "key": key,
    }


def fetch_vpngate_rows(url: str = VPNGATE_API_URL, timeout: int = DEFAULT_TIMEOUT, retries: int = 2) -> list[dict[str, str]]:
    headers = {"User-Agent": "Mozilla/5.0 (compatible; vpngate-home-collector/1.0)"}
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            resp.raise_for_status()
            lines = [line for line in resp.text.splitlines() if line and not line.startswith("*")]
            if not lines:
                raise ValueError("empty VPN Gate CSV")
            if lines[0].startswith("#"):
                lines[0] = lines[0][1:]
            reader = csv.DictReader(lines)
            return list(reader)
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"failed to fetch VPN Gate list: {last_err}")


def check_ip_reputation(ips: list[str], url: str = IP_API_BATCH_URL, timeout: int = DEFAULT_TIMEOUT) -> tuple[dict[str, dict[str, bool] | None], bool]:
    """Query ip-api batch endpoint for proxy/hosting flags.

    Returns (verdicts, degraded). On failure, missing IPs map to None (unknown).
    """
    unique_ips = []
    seen = set()
    for ip in ips:
        if ip and ip not in seen:
            seen.add(ip)
            unique_ips.append(ip)

    verdicts: dict[str, dict[str, bool] | None] = {ip: None for ip in unique_ips}
    degraded = False

    for i in range(0, len(unique_ips), BATCH_MAX):
        chunk = unique_ips[i : i + BATCH_MAX]
        try:
            resp = requests.post(url, json=chunk, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, list):
                raise ValueError("ip-api batch returned non-list")
            for item in data:
                if (
                    isinstance(item, dict)
                    and item.get("status") == "success"
                    and isinstance(item.get("query"), str)
                    and isinstance(item.get("hosting"), bool)
                    and isinstance(item.get("proxy"), bool)
                ):
                    verdicts[item["query"]] = {
                        "hosting": item["hosting"],
                        "proxy": item["proxy"],
                    }
        except Exception as exc:
            degraded = True
            print(f"WARN: ip-api batch check degraded: {exc}", file=sys.stderr)
            break

    return verdicts, degraded


def purity_tier(verdict: dict[str, bool] | None) -> int | None:
    """Return ranking tier or None to exclude hosting/datacenter IPs."""
    if verdict is None:
        return 2  # unknown (ip-api degraded)
    if verdict.get("hosting"):
        return None  # strictly exclude datacenter IPs
    if verdict.get("proxy"):
        return 1  # residential seen as proxy/VPN
    return 0  # cleanest residential


def probe_tcp(server: str, port: int, timeout: float = TCP_TIMEOUT) -> float | None:
    """Return TCP connect RTT in ms, or None if unreachable."""
    t0 = time.monotonic()
    try:
        with socket.create_connection((server, port), timeout=timeout):
            return (time.monotonic() - t0) * 1000.0
    except OSError:
        return None


def _parse_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(str(val).strip()))
    except Exception:
        return default


def extract_candidates(rows: list[dict[str, str]], countries: set[str] | None = None) -> list[dict[str, Any]]:
    allowed = countries or set(COUNTRY_QUOTAS.keys())
    candidates: list[dict[str, Any]] = []
    seen_endpoints: set[tuple[str, int]] = set()

    for row in rows:
        cc = str(row.get("CountryShort") or "").strip().upper()
        if cc not in allowed:
            continue
        ip = str(row.get("IP") or "").strip()
        hostname = str(row.get("HostName") or "").strip()
        ovpn = parse_ovpn(str(row.get("OpenVPN_ConfigData_Base64") or ""))
        if not ovpn:
            continue
        endpoint = (ovpn["server"], ovpn["port"])
        if endpoint in seen_endpoints:
            continue
        seen_endpoints.add(endpoint)

        candidates.append({
            "country": cc,
            "ip": ip or ovpn["server"],
            "hostname": hostname or ovpn["server"],
            "name": build_node_name(cc, ip or ovpn["server"], hostname or ovpn["server"]),
            "speed": _parse_int(row.get("Speed"), 0),
            "sessions": _parse_int(row.get("NumVpnSessions"), 9999),
            "ovpn": ovpn,
        })
    return candidates


def select_nodes(
    candidates: list[dict[str, Any]],
    verdicts: dict[str, dict[str, bool] | None],
    rtts: dict[tuple[str, int], float | None],
    quotas: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    target_quotas = quotas or COUNTRY_QUOTAS
    qualified: dict[str, list[dict[str, Any]]] = {cc: [] for cc in target_quotas}

    for cand in candidates:
        cc = cand["country"]
        if cc not in qualified:
            continue
        tier = purity_tier(verdicts.get(cand["ip"]))
        if tier is None:
            continue
        endpoint = (cand["ovpn"]["server"], cand["ovpn"]["port"])
        rtt = rtts.get(endpoint)
        if rtt is None:
            continue
        item = dict(cand)
        item["tier"] = tier
        item["rtt_ms"] = round(rtt, 1)
        qualified[cc].append(item)

    selected: list[dict[str, Any]] = []
    used_24: set[str] = set()
    used_names: set[str] = set()

    for cc, quota in target_quotas.items():
        pool = qualified.get(cc, [])
        # Rank: cleanest residential tier -> lower latency bucket -> higher speed -> fewer sessions -> exact RTT
        pool.sort(key=lambda x: (
            x["tier"],
            int(x["rtt_ms"] // 80),
            -(x["speed"] // 10_000_000),
            x["sessions"],
            x["rtt_ms"],
        ))
        count = 0
        for item in pool:
            if count >= quota:
                break
            slash24 = ipv4_slash24(item["ip"]) or ipv4_slash24(item["ovpn"]["server"])
            if slash24 and slash24 in used_24:
                continue
            if item["name"] in used_names:
                continue
            if slash24:
                used_24.add(slash24)
            used_names.add(item["name"])
            selected.append(item)
            count += 1

    return selected


def _indent_block(text: str, spaces: int = 6) -> str:
    pad = " " * spaces
    return "\n".join(pad + line for line in text.splitlines())


def render_mihomo_yaml(nodes: list[dict[str, Any]]) -> str:
    """Emit standard Mihomo proxy-provider YAML with single-cipher OpenVPN entries."""
    lines = ["proxies:"]
    for node in nodes:
        o = node["ovpn"]
        # Validate cipher consistency strictly: Mihomo uses data-ciphers[0] as preferred cipher.
        cipher = o["cipher"]
        lines.append(f'  - name: "{node["name"]}"')
        lines.append("    type: openvpn")
        lines.append(f'    server: {o["server"]}')
        lines.append(f'    port: {int(o["port"])}')
        lines.append("    proto: tcp")
        lines.append("    udp: false")
        lines.append('    username: "vpn"')
        lines.append('    password: "vpn"')
        lines.append(f"    cipher: {cipher}")
        lines.append(f"    data-ciphers: [{cipher}]")
        lines.append(f"    data-ciphers-fallback: {cipher}")
        lines.append(f'    auth: {o["auth"]}')
        lines.append('    comp-lzo: "no"')
        lines.append("    ca: |")
        lines.append(_indent_block(o["ca"], 6))
        if o.get("cert"):
            lines.append("    cert: |")
            lines.append(_indent_block(o["cert"], 6))
        if o.get("key"):
            lines.append("    key: |")
            lines.append(_indent_block(o["key"], 6))
    return "\n".join(lines) + "\n"


def validate_yaml_text(text: str, min_count: int = MIN_COUNT_DEFAULT) -> dict[str, Any]:
    """Validate generated Mihomo proxy-provider YAML without external dependencies."""
    if not text.startswith("proxies:\n"):
        raise ValueError("YAML must start with 'proxies:'")

    entries = re.split(r"(?m)^  - name: ", text)[1:]
    if len(entries) < min_count:
        raise ValueError(f"node count {len(entries)} is below min_count {min_count}")

    seen_names: set[str] = set()
    jp = 0
    kr = 0
    for block in entries:
        first_line = block.splitlines()[0].strip()
        if not (first_line.startswith('"') and first_line.endswith('"')):
            raise ValueError(f"invalid quoted name: {first_line}")
        name = first_line[1:-1]
        if name in seen_names:
            raise ValueError(f"duplicate node name: {name}")
        seen_names.add(name)
        if name.startswith("JP-"):
            jp += 1
        elif name.startswith("KR-"):
            kr += 1

        if "    type: openvpn" not in block or "    proto: tcp" not in block:
            raise ValueError(f"{name}: missing openvpn/tcp field")
        if "    dialer-proxy:" in block:
            raise ValueError(f"{name}: dialer-proxy must not be hardcoded")
        if "    ca: |" not in block or "BEGIN CERTIFICATE" not in block:
            raise ValueError(f"{name}: missing CA certificate")

        m_c = re.search(r"(?m)^    cipher: (\S+)$", block)
        m_dc = re.search(r"(?m)^    data-ciphers: \[(\S+)\]$", block)
        m_df = re.search(r"(?m)^    data-ciphers-fallback: (\S+)$", block)
        if not (m_c and m_dc and m_df):
            raise ValueError(f"{name}: missing cipher/data-ciphers/data-ciphers-fallback")
        if not (m_c.group(1) == m_dc.group(1) == m_df.group(1)):
            raise ValueError(f"{name}: cipher mismatch ({m_c.group(1)}, {m_dc.group(1)}, {m_df.group(1)})")

    return {"total": len(entries), "jp": jp, "kr": kr}


def collect(
    output_path: Path,
    min_count: int = MIN_COUNT_DEFAULT,
    max_workers: int = MAX_WORKERS,
    tcp_timeout: float = TCP_TIMEOUT,
) -> int:
    rows = fetch_vpngate_rows()
    candidates = extract_candidates(rows)
    print(f"Fetched {len(rows)} rows; extracted {len(candidates)} JP/KR TCP candidates")

    verdicts, degraded = check_ip_reputation([c["ip"] for c in candidates])
    if degraded:
        print("WARN: ip-api check degraded; unknown nodes ranked below verified residential", file=sys.stderr)

    # Probe only non-hosting candidates to avoid wasting time on datacenter IPs.
    probe_list = [c for c in candidates if purity_tier(verdicts.get(c["ip"])) is not None]
    print(f"Probing TCP reachability for {len(probe_list)} non-hosting JP/KR candidates...")

    rtts: dict[tuple[str, int], float | None] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {
            pool.submit(probe_tcp, c["ovpn"]["server"], c["ovpn"]["port"], tcp_timeout): (c["ovpn"]["server"], c["ovpn"]["port"])
            for c in probe_list
        }
        for fut in as_completed(futs):
            ep = futs[fut]
            rtts[ep] = fut.result()

    selected = select_nodes(candidates, verdicts, rtts)
    jp_count = sum(1 for n in selected if n["country"] == "JP")
    kr_count = sum(1 for n in selected if n["country"] == "KR")
    print(f"Selected {len(selected)} nodes (JP={jp_count}, KR={kr_count})")
    for n in selected:
        v = verdicts.get(n["ip"])
        tag = "unknown" if v is None else ("proxy-res" if v["proxy"] else "clean-res")
        print(f"  {n['name']:32s} {n['ovpn']['server']}:{n['ovpn']['port']:<5d} rtt={n['rtt_ms']:6.1f}ms spd={n['speed']/1e6:6.1f}M sess={n['sessions']:>3d} [{tag}]")

    if len(selected) < min_count:
        if output_path.exists() and output_path.stat().st_size > 0:
            print(
                f"WARN: only {len(selected)} usable nodes (< min_count {min_count}); keeping existing {output_path}",
                file=sys.stderr,
            )
            return 0
        print(f"ERROR: only {len(selected)} usable nodes (< min_count {min_count}) and no existing file", file=sys.stderr)
        return 1

    yaml_text = render_mihomo_yaml(selected)
    validate_yaml_text(yaml_text, min_count=min_count)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp_path.write_text(yaml_text, encoding="utf-8")
    os.replace(tmp_path, output_path)
    print(f"Wrote {output_path} ({len(yaml_text)} bytes)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect VPN Gate JP/KR residential OpenVPN nodes for Mihomo")
    parser.add_argument("--output", default="vpngate-home.yaml", help="Output YAML path")
    parser.add_argument("--min-count", type=int, default=MIN_COUNT_DEFAULT, help="Minimum nodes required to overwrite output")
    parser.add_argument("--validate-only", action="store_true", help="Only validate existing output YAML")
    args = parser.parse_args()

    out = Path(args.output)
    if args.validate_only:
        stats = validate_yaml_text(out.read_text(encoding="utf-8"), min_count=args.min_count)
        print(f"VALID: {out} total={stats['total']} jp={stats['jp']} kr={stats['kr']}")
        return 0

    return collect(out, min_count=args.min_count)


if __name__ == "__main__":
    raise SystemExit(main())
