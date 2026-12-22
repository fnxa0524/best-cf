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


if __name__ == '__main__':
    unittest.main()
