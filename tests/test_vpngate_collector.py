import base64
import importlib.util
import pathlib
import tempfile
import unittest
from unittest import mock

SCRIPT_PATH = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "vpngate-home-collector.py"
SPEC = importlib.util.spec_from_file_location("vpngate_home_collector", SCRIPT_PATH)
collector = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(collector)

SAMPLE_CA = """-----BEGIN CERTIFICATE-----
MIIBTESTDATA==
-----END CERTIFICATE-----"""


def make_ovpn_b64(proto="tcp", server="203.0.113.10", port=1443, cipher="AES-128-CBC", auth="SHA1", ca=SAMPLE_CA):
    cfg = f"""client
dev tun
proto {proto}
remote {server} {port}
cipher {cipher}
auth {auth}
<ca>
{ca}
</ca>
"""
    return base64.b64encode(cfg.encode("utf-8")).decode("ascii")


class TestVpngateHomeCollector(unittest.TestCase):
    def test_parse_ovpn_valid_tcp(self):
        parsed = collector.parse_ovpn(make_ovpn_b64(proto="tcp", server="198.51.100.5", port=1988, cipher="AES-256-CBC", auth="sha256"))
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["server"], "198.51.100.5")
        self.assertEqual(parsed["port"], 1988)
        self.assertEqual(parsed["proto"], "tcp")
        self.assertEqual(parsed["cipher"], "AES-256-CBC")
        self.assertEqual(parsed["auth"], "SHA256")
        self.assertIn("BEGIN CERTIFICATE", parsed["ca"])

    def test_parse_ovpn_rejects_udp_and_missing_proto(self):
        self.assertIsNone(collector.parse_ovpn(make_ovpn_b64(proto="udp")))
        raw = "client\nremote 203.0.113.10 1194\n<ca>\n" + SAMPLE_CA + "\n</ca>\n"
        self.assertIsNone(collector.parse_ovpn(base64.b64encode(raw.encode()).decode()))

    def test_parse_ovpn_rejects_unsafe_tokens(self):
        self.assertIsNone(collector.parse_ovpn(make_ovpn_b64(server="1.2.3.4\n  evil: true")))
        self.assertIsNone(collector.parse_ovpn(make_ovpn_b64(cipher="AES-128-CBC] #bad")))
        self.assertIsNone(collector.parse_ovpn(make_ovpn_b64(ca="not-a-cert")))

    def test_select_filters_hosting_and_dedups_slash24(self):
        rows = [
            {"CountryShort": "JP", "IP": "203.0.113.10", "HostName": "vpn1", "Speed": "50000000", "NumVpnSessions": "10", "OpenVPN_ConfigData_Base64": make_ovpn_b64(server="203.0.113.10", port=1443)},
            {"CountryShort": "JP", "IP": "203.0.113.20", "HostName": "vpn2", "Speed": "90000000", "NumVpnSessions": "5", "OpenVPN_ConfigData_Base64": make_ovpn_b64(server="203.0.113.20", port=1443)},
            {"CountryShort": "JP", "IP": "198.51.100.10", "HostName": "dc1", "Speed": "999000000", "NumVpnSessions": "1", "OpenVPN_ConfigData_Base64": make_ovpn_b64(server="198.51.100.10", port=1443)},
            {"CountryShort": "KR", "IP": "192.0.2.15", "HostName": "kr1", "Speed": "40000000", "NumVpnSessions": "8", "OpenVPN_ConfigData_Base64": make_ovpn_b64(server="192.0.2.15", port=1536, cipher="AES-128-CBC")},
            {"CountryShort": "US", "IP": "198.18.0.10", "HostName": "us1", "Speed": "90000000", "NumVpnSessions": "1", "OpenVPN_ConfigData_Base64": make_ovpn_b64(server="198.18.0.10", port=1443)},
        ]
        cands = collector.extract_candidates(rows)
        self.assertEqual(len(cands), 4)  # US dropped
        verdicts = {
            "203.0.113.10": {"hosting": False, "proxy": False},
            "203.0.113.20": {"hosting": False, "proxy": True},
            "198.51.100.10": {"hosting": True, "proxy": False},
            "192.0.2.15": {"hosting": False, "proxy": False},
        }
        rtts = {
            ("203.0.113.10", 1443): 120.0,
            ("203.0.113.20", 1443): 90.0,
            ("198.51.100.10", 1443): 30.0,
            ("192.0.2.15", 1536): 110.0,
        }
        selected = collector.select_nodes(cands, verdicts, rtts)
        ips = [n["ip"] for n in selected]
        self.assertNotIn("198.51.100.10", ips)  # hosting=True excluded
        self.assertIn("203.0.113.10", ips)      # clean residential beats proxy-flagged same /24
        self.assertNotIn("203.0.113.20", ips)   # same /24 deduped
        self.assertIn("192.0.2.15", ips)

        yaml_text = collector.render_mihomo_yaml(selected)
        stats = collector.validate_yaml_text(yaml_text, min_count=2)
        self.assertEqual(stats, {"total": 2, "jp": 1, "kr": 1})
        self.assertNotIn("dialer-proxy", yaml_text)
        self.assertIn("data-ciphers: [AES-128-CBC]", yaml_text)
        self.assertIn("data-ciphers-fallback: AES-128-CBC", yaml_text)

    def test_validate_rejects_cipher_mismatch(self):
        bad_yaml = (
            'proxies:\n'
            '  - name: "JP-test-0001"\n'
            '    type: openvpn\n'
            '    server: 203.0.113.10\n'
            '    port: 1443\n'
            '    proto: tcp\n'
            '    udp: false\n'
            '    cipher: AES-128-CBC\n'
            '    data-ciphers: [AES-128-GCM]\n'
            '    data-ciphers-fallback: AES-128-CBC\n'
            '    ca: |\n'
            '      -----BEGIN CERTIFICATE-----\n'
            '      AAA\n'
            '      -----END CERTIFICATE-----\n'
        )
        with self.assertRaises(ValueError):
            collector.validate_yaml_text(bad_yaml, min_count=1)

    def test_fallback_keeps_existing_file_when_pool_too_small(self):
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "vpngate-home.yaml"
            sentinel = "proxies:\n  # existing\n"
            out.write_text(sentinel, encoding="utf-8")
            with mock.patch.object(collector, "fetch_vpngate_rows", return_value=[]):
                rc = collector.collect(out, min_count=2)
            self.assertEqual(rc, 0)
            self.assertEqual(out.read_text(encoding="utf-8"), sentinel)


if __name__ == "__main__":
    unittest.main()
