"""Offline regression tests for the first beta's write gates and image preparation."""

import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from beta_installer.assets import BLOCK, apply_delta, make_delta
from beta_installer.backend import Installer, Cancelled, compatibility, parse_layout, STOCK_FINGERPRINT, VARIANTS


ROOT = Path(__file__).resolve().parent
BUNDLE = ROOT
PROPS = {"manufacturer": "PIMAX", "model": "portal", "device": "kona", "abi": "arm64-v8a",
         "treble": "true", "vndk": "29", "dynamic": "true", "slot": "_b", "locked": "0",
         "release": "10", "sdk": "29", "boot_completed": "1", "dsu": "0", "fingerprint": STOCK_FINGERPRINT}
OPTIONS = {"landscape": False, "daijisho": False, "daijisho_home": False}


def sample_layout(slot):
    """Synthetic 12 GiB super with a 2 GiB system and 1 GiB vendor."""
    return f"""Partition table:
------------------------
Name: system{slot}
Group: group{slot}
0 .. 4194303 linear super 2048
------------------------
Name: vendor{slot}
Group: group{slot}
0 .. 2097151 linear super 4196352
Block device table:
Partition name: super
Size: 12884901888 bytes
First sector: 2048
Group table:
Name: group{slot}
Maximum size: 6442450944 bytes
"""


class BetaCompatibilityTests(unittest.TestCase):
    def test_reference_and_experimental_variants(self):
        reference = compatibility(PROPS, VARIANTS[0])
        self.assertEqual(reference["blockers"], [])
        self.assertEqual(reference["warnings"], [])
        for variant in VARIANTS[1:]:
            result = compatibility(dict(PROPS, fingerprint="different-stock-build", slot="_a"), variant)
            self.assertEqual(result["blockers"], [])
            self.assertEqual(len(result["warnings"]), 3)

    def test_non_portal_locked_and_incompatible_are_blocked(self):
        for values in ({"manufacturer": "other"}, {"abi": "armeabi-v7a"}, {"locked": "1"},
                       {"slot": ""}, {"vndk": "30"}, {"boot_completed": "0"}):
            self.assertTrue(compatibility(dict(PROPS, **values), VARIANTS[2])["blockers"])

    def test_layout_both_slots(self):
        for slot in ("_a", "_b"):
            raw = sample_layout(slot)
            result = parse_layout(raw, slot, 3572166656)
            self.assertEqual(result["super_bytes"], 12884901888)
            self.assertGreater(result["growth_bytes"], 0)
            with self.assertRaises(RuntimeError):
                parse_layout(raw, slot, 12 * 1024**3)

    def test_layout_overlap_is_rejected(self):
        raw = sample_layout("_b")
        with self.assertRaises(RuntimeError):
            parse_layout(raw.replace("linear super 4196352", "linear super 2048"), "_b", 3572166656)

    def test_default_and_optional_modules(self):
        installer = Installer(BUNDLE, BUNDLE, BUNDLE, lambda _: None, lambda *_: False)
        self.assertEqual({m["id"] for m in installer.selected_modules(OPTIONS)},
                         {"portal_dual_sensor_fan", "portal_camera_list_fix"})
        self.assertEqual({m["id"] for m in installer.selected_modules(dict(OPTIONS, landscape=True))},
                         {"portal_dual_sensor_fan", "portal_camera_list_fix", "portal_landscape"})


class BetaAssetTests(unittest.TestCase):
    def test_delta_roundtrip_and_bounds(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            p = Path(tmp)
            original = p / "source.bin"
            changed = p / "changed.bin"
            original.write_bytes(b"a" * BLOCK + b"b" * 77)
            changed.write_bytes(b"a" * BLOCK + b"c" * 77)
            delta = p / "delta.zip"
            self.assertEqual(make_delta(original, changed, delta), 1)
            apply_delta(original, delta, original.stat().st_size)
            self.assertEqual(original.read_bytes(), changed.read_bytes())
            bad = p / "bad.zip"
            with zipfile.ZipFile(bad, "w") as z:
                z.writestr("ranges.bin", struct.pack("<QI", 2 * BLOCK, 1) + b"x")
            with self.assertRaises(RuntimeError):
                apply_delta(original, bad, original.stat().st_size)


class BetaFlashFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.folder = Path(self.tmp.name)
        self.wizard = Installer(BUNDLE, self.folder, self.folder, lambda _: None, lambda *_: True)
        self.wizard.serial = "test-portal"
        self.wizard.check_stock = Mock(return_value=PROPS)
        self.wizard.stock_layout = Mock(return_value=("layout", {"system_bytes": 100, "super_bytes": 200}))
        self.wizard.start_journal = Mock(return_value=self.folder)
        self.manifest = {"slot": "_b", "layout": {"system_bytes": 100, "super_bytes": 200},
                         "files": {"vbmeta_b": {"filename": "vbmeta_b.img"}}}
        self.wizard.backup = Mock(return_value=self.manifest)
        self.wizard.enter_fastbootd = Mock()
        self.wizard.flash_guard = Mock(return_value="256M")
        self.wizard.transport = Mock()
        self.wizard.first_boot_prompt = Mock()
        self.wizard.finish = Mock(return_value=True)
        (self.folder / "vbmeta_b.img").write_bytes(b"AVB0")
        self.image = self.folder / "system.img"
        self.image.write_bytes(b"image")

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self):
        with patch("beta_installer.backend.prepare_image", return_value=self.image), \
             patch("beta_installer.backend.fetch"), \
             patch("beta_installer.backend.verify", side_effect=lambda path, _: path), \
             patch("beta_installer.backend.checked_shell", side_effect=lambda s, c: "present" if "test -x" in c else "normal"), \
             patch("beta_installer.backend.adb.shell", return_value="_b\n" + STOCK_FINGERPRINT + "\n"):
            self.wizard.permanent(VARIANTS[0], OPTIONS)

    def test_writes_are_ordered_and_slot_specific(self):
        self.run_install()
        calls = [call.args[1:] for call in self.wizard.transport.fast.call_args_list]
        self.assertEqual(calls, [("-S", "256M", "flash", "system_b", self.image),
                                 ("--disable-verity", "--disable-verification", "flash", "vbmeta_b", self.folder / "vbmeta_b.img"),
                                 ("-w",), ("reboot",)])
        self.wizard.backup.assert_called_once()
        self.wizard.finish.assert_called_once_with(OPTIONS, expected_dsu=False)

    def test_cancel_after_backup_never_flashes(self):
        self.wizard.ask = Mock(side_effect=Cancelled("declined"))
        with self.assertRaises(Cancelled):
            self.run_install()
        self.wizard.backup.assert_called_once()
        self.wizard.enter_fastbootd.assert_not_called()
        self.wizard.transport.fast.assert_not_called()

    def test_failure_after_system_flash_stops_before_wipe(self):
        self.wizard.flash_guard.side_effect = ["256M", RuntimeError("Partition size mismatch")]
        with self.assertRaises(RuntimeError):
            self.run_install()
        self.assertEqual(self.wizard.transport.fast.call_count, 1)


if __name__ == "__main__":
    unittest.main()
