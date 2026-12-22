import importlib.util
import ipaddress
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


COLLECTOR = load_module(
    'best_cf_ipv4_collector',
    ROOT / 'scripts' / 'best-cf-ipv4-collector.py',
)
VALIDATOR = load_module(
    'validate_output',
    ROOT / 'scripts' / 'validate_output.py',
)

EXPECTED_SOURCES = {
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


class CollectorTests(unittest.TestCase):
    def test_sources_match_reference_commit(self):
        self.assertEqual(COLLECTOR.SOURCES, EXPECTED_SOURCES)

    def test_total_quota_target_20_to_30(self):
        total = COLLECTOR.OFFICIAL_QUOTA + sum(COLLECTOR.REGION_QUOTA.values())
        self.assertGreaterEqual(total, 20)
        self.assertLessEqual(total, 30)

    def test_official_cf_ip_detection(self):
        nets = COLLECTOR.load_cf_networks(session=None)
        self.assertTrue(COLLECTOR.is_official_cf_ip('104.16.0.1', nets))
        self.assertTrue(COLLECTOR.is_official_cf_ip('172.64.155.10', nets))
        self.assertFalse(COLLECTOR.is_official_cf_ip('8.8.8.8', nets))
        self.assertFalse(COLLECTOR.is_official_cf_ip('4.216.52.16', nets))

    def test_extracts_arbitrary_text_and_validates_ipv4(self):
        text = (
            'HTML 1.1.1.1 JSON {"ip":"8.8.8.8"} '
            'invalid 999.1.1.1 duplicate 1.1.1.1'
        )
        self.assertEqual(
            COLLECTOR.extract_ipv4(text),
            {'1.1.1.1', '8.8.8.8'},
        )

    def test_fixed_port_and_retry_strategy(self):
        self.assertEqual(COLLECTOR.PORT, '443')
        session = COLLECTOR._session()
        retry = session.get_adapter('https://').max_retries
        self.assertEqual(retry.total, 3)
        self.assertEqual(retry.backoff_factor, 2.0)
        self.assertEqual(
            retry.status_forcelist,
            {429, 500, 502, 503, 504},
        )
        session.close()

    def test_beijing_timestamp_format(self):
        self.assertRegex(
            COLLECTOR.beijing_timestamp(),
            r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$',
        )

    def test_valid_output_contract(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'best-cf-ipv4.txt'
            path.write_text(
                'bestips updated at#2026-07-26 12:34\n'
                '1.1.1.1:443#AU\n'
                '8.8.8.8:443#US\n',
                encoding='utf-8',
            )
            result = VALIDATOR.validate_pool(path, min_count=2)
            self.assertEqual(result['ipv4Count'], 2)
            self.assertTrue(result['allPorts443'])

    def test_validator_rejects_duplicate_and_non_global_ipv4(self):
        cases = [
            (
                'bestips updated at#2026-07-26 12:34\n'
                '1.1.1.1:443#AU\n'
                '1.1.1.1:443#AU\n'
            ),
            (
                'bestips updated at#2026-07-26 12:34\n'
                '10.0.0.1:443#XX\n'
            ),
        ]
        for content in cases:
            with self.subTest(content=content):
                with tempfile.TemporaryDirectory() as temp_dir:
                    path = Path(temp_dir) / 'best-cf-ipv4.txt'
                    path.write_text(content, encoding='utf-8')
                    with self.assertRaises(ValueError):
                        VALIDATOR.validate_pool(path)

    def test_region_quota_keeps_limits_drops_excluded(self):
        locations = {
            '1.2.3.1': 'JP', '1.2.3.2': 'JP', '1.2.4.1': 'JP',
            '2.2.3.1': 'SG', '2.2.4.1': 'SG',
            '3.2.3.1': 'US',
            '4.2.3.1': 'HK', '5.2.3.1': 'KR', '6.2.3.1': 'TW',
        }
        result = COLLECTOR.apply_region_quota(locations)
        self.assertEqual(
            set(result.values()), {'JP', 'SG', 'US', 'HK', 'KR', 'TW'},
        )
        self.assertIn('1.2.3.1', result)
        self.assertNotIn('1.2.3.2', result)
        self.assertIn('1.2.4.1', result)

    def test_region_quota_dedups_same_slash24_keeps_first(self):
        locations = {
            **{f'1.2.3.{i}': 'JP' for i in range(1, 10)},
            '45.221.115.20': '香港-天诚',
            '45.221.115.182': '香港-天诚',
        }
        result = COLLECTOR.apply_region_quota(locations)
        self.assertEqual(
            result,
            {'1.2.3.1': 'JP', '45.221.115.20': '香港-天诚'},
        )

    def test_region_quota_skips_same_slash24_and_backfills_next(self):
        locations = {
            '10.0.1.1': 'US',
            '10.0.1.2': 'US',
            '10.0.2.1': 'US',
            '10.0.2.9': 'US',
            '10.0.3.1': 'US',
        }
        result = COLLECTOR.apply_region_quota(locations)
        self.assertEqual(
            result,
            {'10.0.1.1': 'US', '10.0.2.1': 'US'},
        )
        self.assertNotIn('10.0.1.2', result)
        self.assertNotIn('10.0.2.9', result)
        self.assertNotIn('10.0.3.1', result)

    def test_official_and_proxy_buckets_with_global_slash24_dedup(self):
        official = {'104.16.1.1', '104.16.1.2', '104.16.2.1'}
        locations = {
            '104.16.1.1': '美国-官方-测速站',
            '104.16.1.2': '美国-官方-天诚',
            '104.16.2.1': '美国-官方-麒麟',
            '104.16.1.9': '美国-天诚',  # 与官方 104.16.1.1 同 /24，应被跳过
            '8.35.1.1': '美国-天诚',
            '8.39.1.1': '美国-心意堂',
        }
        result = COLLECTOR.apply_region_quota(locations, official_ips=official)
        self.assertIn('104.16.1.1', result)
        self.assertIn('104.16.2.1', result)
        self.assertNotIn('104.16.1.2', result)
        self.assertNotIn('104.16.1.9', result)
        self.assertIn('8.35.1.1', result)
        self.assertIn('8.39.1.1', result)

    def test_round_robin_prioritizes_non_bestcf_pages_sources(self):
        locations = {
            '1.0.1.1': '日本-天诚',
            '1.0.2.1': '日本-天诚',
            '1.0.3.1': '日本-天诚',
            '1.0.4.1': '日本-天诚',
            '1.0.5.1': '日本-天诚',
            '50.0.1.1': '日本-IPDB',
            '60.0.1.1': '日本-Gslege',
            '70.0.1.1': '日本-心意堂',
        }
        result = COLLECTOR.apply_region_quota(locations)
        self.assertEqual(len(result), 5)
        self.assertIn('50.0.1.1', result)
        self.assertIn('60.0.1.1', result)
        self.assertIn('70.0.1.1', result)

    def test_region_quota_dedups_same_slash24_across_regions(self):
        locations = {
            '1.2.3.1': 'JP',
            '1.2.3.2': 'SG',
            '1.2.4.1': 'SG',
        }
        result = COLLECTOR.apply_region_quota(locations)
        self.assertEqual(
            result,
            {'1.2.3.1': 'JP', '1.2.4.1': 'SG'},
        )
        self.assertNotIn('1.2.3.2', result)

    def test_query_location_falls_back_to_country_is_on_ipinfo_failure(self):
        session = MagicMock()
        fallback_resp = MagicMock()
        fallback_resp.raise_for_status.return_value = None
        fallback_resp.json.return_value = {'country': 'jp'}
        session.get.side_effect = [
            requests.RequestException('429'),
            fallback_resp,
        ]
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(COLLECTOR.query_location(session, '1.2.3.4'), 'JP')

    def test_all_expected_source_examples_are_global_ipv4(self):
        for ip in ('1.1.1.1', '8.8.8.8', '104.16.0.1'):
            address = ipaddress.ip_address(ip)
            self.assertEqual(address.version, 4)
            self.assertTrue(address.is_global)

    def test_official_only_quota_target_25_to_30(self):
        self.assertGreaterEqual(COLLECTOR.OFFICIAL_ONLY_QUOTA, 25)
        self.assertLessEqual(COLLECTOR.OFFICIAL_ONLY_QUOTA, 30)

    def test_is_official_only_env_parsing(self):
        with patch.dict('os.environ', {}, clear=True):
            self.assertTrue(COLLECTOR.is_official_only())
        for val in ('', '   ', 'true', 'TRUE', '1', 'yes', 'on'):
            with patch.dict('os.environ', {'OFFICIAL_ONLY': val}, clear=True):
                self.assertTrue(COLLECTOR.is_official_only(), f'failed for {val!r}')
        for val in ('false', 'FALSE', '0', 'no', 'off', ' Off '):
            with patch.dict('os.environ', {'OFFICIAL_ONLY': val}, clear=True):
                self.assertFalse(COLLECTOR.is_official_only(), f'failed for {val!r}')

    def test_official_only_excludes_proxies_dedups_slash24_and_caps_at_quota(self):
        official = set()
        locations = {}
        sources = {}
        # 构造超过 OFFICIAL_ONLY_QUOTA (28) 个官方 IP，包含同 /24 重复与多个来源
        for i in range(1, 20):
            ip_a = f'104.16.{i}.1'
            ip_a_dup = f'104.16.{i}.2'
            ip_b = f'172.64.{i}.1'
            official.update((ip_a, ip_a_dup, ip_b))
            locations[ip_a] = '美国-官方-麒麟'
            locations[ip_a_dup] = '美国-官方-天诚'
            locations[ip_b] = '美国-官方-vvHan'
            sources[ip_a] = '麒麟'
            sources[ip_a_dup] = '天诚'
            sources[ip_b] = 'vvHan'
        # 混入反代候选，应全部排除
        for proxy_ip, label in (
            ('8.35.1.1', '日本-天诚'),
            ('8.39.1.1', '新加坡-心意堂'),
            ('45.221.115.20', '香港-CM'),
        ):
            locations[proxy_ip] = label
            sources[proxy_ip] = label.split('-')[-1]

        result = COLLECTOR.apply_region_quota(
            locations,
            official_ips=official,
            sources=sources,
            official_only=True,
        )
        self.assertEqual(len(result), COLLECTOR.OFFICIAL_ONLY_QUOTA)
        self.assertTrue(all(ip in official for ip in result))
        self.assertEqual(len({ip.rsplit('.', 1)[0] for ip in result}), len(result))
        # 验证来源均衡：麒麟与 vvHan 均应被轮询选中
        selected_sources = {sources[ip] for ip in result}
        self.assertIn('麒麟', selected_sources)
        self.assertIn('vvHan', selected_sources)

    def test_official_only_false_restores_dual_bucket_behavior(self):
        official = {f'104.16.{i}.1' for i in range(1, 15)}
        locations = {ip: '美国-官方-麒麟' for ip in official}
        locations['8.35.1.1'] = '日本-天诚'
        locations['8.39.1.1'] = '新加坡-心意堂'
        result = COLLECTOR.apply_region_quota(
            locations,
            official_ips=official,
            official_only=False,
        )
        official_count = sum(1 for ip in result if ip in official)
        self.assertEqual(official_count, COLLECTOR.OFFICIAL_QUOTA)
        self.assertIn('8.35.1.1', result)
        self.assertIn('8.39.1.1', result)

    def test_main_official_only_skips_proxy_probe_and_geo_lookup(self):
        fake_ips = {
            '104.16.1.1': '麒麟',
            '8.35.1.1': '天诚',
        }
        cf_nets = COLLECTOR.load_cf_networks(session=None)
        with tempfile.TemporaryDirectory() as temp_dir:
            out_path = Path(temp_dir) / 'best-cf-ipv4.txt'
            with (
                patch.dict('os.environ', {}, clear=True),
                patch.object(COLLECTOR, 'OUTPUT_FILE', out_path),
                patch.object(COLLECTOR, 'collect_ips', return_value=fake_ips),
                patch.object(COLLECTOR, 'load_cf_networks', return_value=cf_nets),
                patch.object(COLLECTOR, 'probe_alive_ips', side_effect=lambda ips: set(ips)) as mock_probe,
                patch.object(COLLECTOR, 'enrich_locations', return_value={'8.35.1.1': 'JP'}) as mock_enrich,
            ):
                rc = COLLECTOR.main()
            self.assertEqual(rc, 0)
            self.assertEqual(mock_probe.call_count, 1)
            self.assertEqual(mock_probe.call_args[0][0], {'104.16.1.1'})
            mock_enrich.assert_not_called()
            content = out_path.read_text(encoding='utf-8')
            self.assertIn('104.16.1.1:443#美国-官方-麒麟', content)
            self.assertNotIn('8.35.1.1', content)

    def test_main_official_only_false_probes_proxy_and_queries_geo(self):
        fake_ips = {
            '104.16.1.1': '麒麟',
            '8.35.1.1': '天诚',
        }
        cf_nets = COLLECTOR.load_cf_networks(session=None)
        with tempfile.TemporaryDirectory() as temp_dir:
            out_path = Path(temp_dir) / 'best-cf-ipv4.txt'
            with (
                patch.dict('os.environ', {'OFFICIAL_ONLY': 'false'}, clear=True),
                patch.object(COLLECTOR, 'OUTPUT_FILE', out_path),
                patch.object(COLLECTOR, 'collect_ips', return_value=fake_ips),
                patch.object(COLLECTOR, 'load_cf_networks', return_value=cf_nets),
                patch.object(COLLECTOR, 'probe_alive_ips', side_effect=lambda ips: set(ips)) as mock_probe,
                patch.object(COLLECTOR, 'enrich_locations', return_value={'8.35.1.1': 'JP'}) as mock_enrich,
            ):
                rc = COLLECTOR.main()
            self.assertEqual(rc, 0)
            self.assertEqual(mock_probe.call_count, 2)
            mock_enrich.assert_called_once()
            content = out_path.read_text(encoding='utf-8')
            self.assertIn('104.16.1.1:443#美国-官方-麒麟', content)
            self.assertIn('8.35.1.1:443#日本-天诚', content)


if __name__ == '__main__':
    unittest.main()
