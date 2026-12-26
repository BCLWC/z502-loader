"""Offline Z50II C1.03 mutation, manifest, and SAPLUGIN v6 rejection tests."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'host'))
import pipeline as api
from zplugin import serialize_v6


class PipelineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.raw = Path(folder.name) / 'bootstrap.bin'
        self.cfg = ROOT / 'profiles/z50ii-c103.toml'
        self.p = dict(
            model='Z50II', firmware=0x00010003, base=0x1000, loader=0x1010,
            control=0x1030, dispatch=0x1040, loader_abi=3, payload_abi=1,
            boot_drives=['A'], has_crc16_trailer=False, member_sha256='00' * 32,
        )
        self.original = bytes(96)
        self.raw.write_bytes(b'test')
        self.raw.with_suffix('.json').write_bytes(
            api.encoded(api.manifest(self.p, b'test', api.sha(self.original)))
        )
        self.body = api.insert(self.p, self.original, self.raw)

    def test_profile(self):
        cfg = api.profile(self.cfg)
        self.assertEqual(api.windows(cfg), (0x9d000, 0x9f000, 0xc0338c))
        self.assertEqual(cfg['original_word'], 0xa9bc63f9)
        self.assertFalse(cfg['has_crc16_trailer'])
        self.assertEqual(cfg['boot_drives'], ['A'])
        with self.assertRaises(ValueError):
            api.stock_body(cfg, self.original)

    def test_profile_build_header_and_identity(self):
        cfg = api.profile(self.cfg)
        body = self.original
        cfg.update(member_sha256=api.sha(body), body_bytes=len(body))
        eg = self.raw.with_suffix('.bi')
        eg.write_bytes(body)
        out = eg.parent / 'build'
        with patch.object(api, 'stock_body', return_value=body) as verify, \
             patch.object(api, 'link_loader', return_value=b'test'):
            report = api.build(cfg, out, eg)
        verify.assert_called_once_with(cfg, body)
        digest = api.sha(body)
        self.assertEqual(report['target'], 'P_' + digest[:6].upper())
        self.assertEqual(report['application_sha256'], digest)
        self.assertFalse(report['includes_crc16'])
        self.assertFalse(report['has_crc16_trailer'])
        self.assertEqual(report['boot_drives'], ['A'])
        header = (out / 'card_boot_profile.h').read_text()
        self.assertIn('FX_BOOT_POWER_STATE 0xa0357a000', header)
        self.assertIn("FX_BOOT_LAST_DRIVE 'A'", header)
        self.assertIn('FX_BOOT_UI_SETUP_PAGE_ID 0x297', header)
        self.assertIn('"' + report['target'] + '"', header)

    def test_changed_profile_rejected(self):
        edited = self.raw.with_suffix('.toml')
        edited.write_text(self.cfg.read_text().replace('0x401fd000', '0x401fc000'))
        with self.assertRaises(ValueError):
            api.profile(edited)

    def test_bad_raw_and_manifest(self):
        for bad in (b'', b'diff', bytes(33)):
            self.raw.write_bytes(bad)
            with self.assertRaises(ValueError):
                api.insert(self.p, self.original, self.raw)
        self.raw.write_bytes(b'test')
        self.raw.with_suffix('.json').write_bytes(
            api.encoded(api.manifest(self.p, b'test', 'ff' * 32))
        )
        with self.assertRaisesRegex(ValueError, 'manifest'):
            api.insert(self.p, self.original, self.raw)

    def test_zplugin_roundtrip_no_crc16(self):
        patch_data = api.plugin(self.p, self.original, self.body)
        replayed = api.replay(self.p, self.original, patch_data)
        self.assertEqual(replayed, self.body)
        self.assertEqual(api.member(self.p, replayed), self.body)

    def test_wrong_target_and_corrupt_patch(self):
        bad = serialize_v6(
            vendor='Nikon', model='Z50II', firmware=0x00010002,
            region='nor-eg', original=self.original, patched=self.body,
        )
        with self.assertRaises(ValueError):
            api.replay(self.p, self.original, bad)
        valid = api.plugin(self.p, self.original, self.body)
        with self.assertRaises(ValueError):
            api.replay(self.p, self.original, valid[:-1])
        with self.assertRaises(ValueError):
            api.replay(self.p, self.body, valid)

    def test_forbidden_byte_rejected(self):
        for off in (0, 15, 48, 63, 68, 95):
            body = bytearray(self.body)
            body[off] = 1
            bad = serialize_v6(
                vendor='Nikon', model='Z50II', firmware=0x00010003,
                region='nor-eg', original=self.original, patched=body,
            )
            with self.assertRaises(ValueError):
                api.replay(self.p, self.original, bad)
