"""回归检查：PS5 候选发现与 ELF 代发输入边界。"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import serve


class CertTests(unittest.TestCase):
    def test_ensure_https_cert_generates_self_signed_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_cert, old_key = serve.CERT, serve.KEY
            serve.CERT = os.path.join(tmp, "cert.pem")
            serve.KEY = os.path.join(tmp, "key.pem")
            try:
                self.assertTrue(serve.ensure_https_cert())
                self.assertTrue(os.path.exists(serve.CERT))
                self.assertTrue(os.path.exists(serve.KEY))
                # 幂等：已存在时不再重复生成
                self.assertTrue(serve.ensure_https_cert())
            finally:
                serve.CERT, serve.KEY = old_cert, old_key


class LazyPayloadTests(unittest.TestCase):
    def setUp(self):
        import github_fetch
        self.github_fetch = github_fetch
        self._old_download = github_fetch.download_bytes
        self._old_release = serve.latest_release
        self._old_urlopen = serve.urllib.request.urlopen
        self.calls = []
        serve.latest_release = lambda repo, tag="": {"tag": "v1.2.3", "version": "1.2.3", "assets": []}

    def tearDown(self):
        self.github_fetch.download_bytes = self._old_download
        serve.latest_release = self._old_release
        serve.urllib.request.urlopen = self._old_urlopen
        for rel in ("ftpsrv.elf", "library/etaHEN.elf", "../evil.elf"):
            dest = os.path.join(serve.ROOT, "payloads", *rel.split("/"))
            if os.path.exists(dest):
                os.remove(dest)

    def test_fetch_builtin_from_github_release(self):
        elf = b"\x7fELF" + b"\x00" * 100
        self.github_fetch.download_bytes = lambda url, **kw: (
            self.calls.append(url) or elf
        )
        self.assertTrue(serve.fetch_remote_payload("ftpsrv.elf"))
        dest = os.path.join(serve.ROOT, "payloads", "ftpsrv.elf")
        self.assertTrue(os.path.exists(dest))
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(4), b"\x7fELF")
        self.assertTrue(self.calls and self.calls[0].startswith(
            "https://github.com/ps5-payload-dev/ftpsrv/releases/download/"))

    def test_repo_shipped_kstuff_never_lazy_fetched(self):
        # kstuff.elf 随仓库自带（test3 含 fPKG）：GitHub latest 是 1.11（无 fPKG），
        # 绝不能懒拉取覆盖；目录站漂移同样不可信。
        self.github_fetch.download_bytes = lambda url, **kw: (
            self.calls.append(url) or b"\x7fELF" + b"\x09" * 100
        )
        self.assertFalse(serve.fetch_remote_payload("kstuff.elf"))
        self.assertFalse(serve.fetch_remote_payload("elfldr-ps5-1360.elf"))
        self.assertFalse(serve.fetch_remote_payload("kexp_2026_05_25.bin"))
        self.assertEqual(self.calls, [])

    def test_fetch_catalog_item_from_catalog_host(self):
        elf = b"\x7fELF" + b"\x01" * 100

        class Body:
            status = 200

            def __init__(self):
                self.off = 0

            def read(self, n):
                chunk = elf[self.off:self.off + n]
                self.off += len(chunk)
                return chunk

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=60):
            self.calls.append(req.full_url)
            return Body()

        serve.urllib.request.urlopen = fake_urlopen
        self.assertTrue(serve.fetch_remote_payload("library/etaHEN.elf"))
        dest = os.path.join(serve.ROOT, "payloads", "library", "etaHEN.elf")
        self.assertTrue(os.path.exists(dest))
        self.assertTrue(self.calls and self.calls[0].startswith(
            "http://45.56.67.85/payloads/payloads/etaHEN.elf"))

    def test_rejects_garbage_and_unknown_names(self):
        self.github_fetch.download_bytes = lambda url, **kw: b"NOPE" + b"\x00" * 50
        self.assertFalse(serve.fetch_remote_payload("ftpsrv.elf"))
        self.assertFalse(os.path.exists(os.path.join(serve.ROOT, "payloads", "ftpsrv.elf")))
        # 不在白名单（GitHub SPECS + 目录快照）里的名字不下载
        self.github_fetch.download_bytes = lambda url, **kw: elf_ok()
        self.assertFalse(serve.fetch_remote_payload("totally-unknown.elf"))
        self.assertFalse(serve.fetch_remote_payload("../evil.elf"))


def elf_ok():
    return b"\x7fELF" + b"\x02" * 100


class RegressionTests(unittest.TestCase):
    def test_ps5_candidate_discovery_and_elfsend_validation(self):
        with patch.object(serve, "_seen_devices", {}):
            serve.record_ps5_candidate("127.0.0.1", "dns", "回环应忽略")
            self.assertEqual(serve._seen_devices, {})
            serve.record_ps5_candidate("192.168.30.86", "ps5-ua", "PS5 浏览器")
            serve.record_ps5_candidate("192.168.30.105", "dns", "DNS 请求")
            with patch.object(serve, "ranked_lan_ips", return_value=["192.168.30.182"]), \
                 patch.object(serve, "read_arp_neighbors", return_value=["192.168.30.128"]), \
                 patch.object(serve, "probe_ports_map", side_effect=lambda ip, *_a, **_kw: {
                     "9021": ip == "192.168.30.86",
                     "8080": ip in ("192.168.30.86", "192.168.30.105"),
                 }):
                cands = serve.discover_ps5_candidates(client_ip="127.0.0.1", scan_subnet=False)
                self.assertEqual([c["ip"] for c in cands], [
                    "192.168.30.86",
                    "192.168.30.105",
                    "192.168.30.128",
                ])
                self.assertTrue(cands[0]["online"])
                self.assertGreater(cands[0]["score"], cands[1]["score"])

        handler = type("Request", (), {"client_address": ("127.0.0.1", 12345)})()
        with self.assertRaisesRegex(ValueError, "非法 ELF 文件名"):
            serve.SiteHandler._api_elfsend(handler, {"file": ["../serve.py"]})


if __name__ == "__main__":
    unittest.main()
