"""Offline regression tests for the first beta's write gates and image preparation."""

import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from beta_installer.assets import BLOCK, apply_delta, make_delta
from beta_installer import VERSION
from beta_installer.backend import Installer, Cancelled, compatibility, parse_layout, parse_battery, battery_blocker, STOCK_FINGERPRINT, VARIANTS


ROOT = Path(__file__).resolve().parent
BUNDLE = ROOT
PROPS = {"manufacturer": "PIMAX", "model": "portal", "device": "kona", "abi": "arm64-v8a",
         "treble": "true", "vndk": "29", "dynamic": "true", "slot": "_b", "locked": "0",
         "release": "10", "sdk": "29", "boot_completed": "1", "dsu": "0", "fingerprint": STOCK_FINGERPRINT}
OPTIONS = {"landscape": False, "daijisho": False, "daijisho_home": False}


def sample_layout(slot="_a"):
    inactive = "_b" if slot == "_a" else "_a"
    return f"""Partition table:
------------------------
Name: system{slot}
Group: group{slot}
Extents:
0 .. 4194303 linear super 2048
------------------------
Name: vendor{slot}
Group: group{slot}
Extents:
0 .. 2097151 linear super 4196352
------------------------
Name: system{inactive}
Group: group{inactive}
Extents:
------------------------
Name: vendor{inactive}
Group: group{inactive}
Extents:
------------------------
Super partition layout:
------------------------
super: 2048 .. 4196352: system{slot} (4194304 sectors)
super: 4196352 .. 6293504: vendor{slot} (2097152 sectors)
------------------------
Block device table:
Partition name: super
Size: 12884901888 bytes
First sector: 2048
Group table:
Name: group{slot}
Maximum size: 6442450944 bytes
Name: group{inactive}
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

    def test_inactive_empty_entries_on_either_slot(self):
        for slot, inactive in (("_a", "_b"), ("_b", "_a")):
            result = parse_layout(sample_layout(slot).replace("\n", "\r\n"), slot, 3572166656)
            self.assertEqual(result["partitions"]["system" + inactive]["bytes"], 0)
            self.assertEqual(result["partitions"]["vendor" + inactive]["bytes"], 0)
            self.assertEqual(result["system_bytes"], 2 * 1024**3)
            self.assertEqual(result["growth_bytes"], 3572166656 - 2 * 1024**3)
            with self.assertRaisesRegex(RuntimeError, "cannot fit"):
                parse_layout(sample_layout(slot), slot, 6 * 1024**3)

    def test_active_empty_extent_is_rejected(self):
        for start in ("0 .. 4194303 linear super 2048", "0 .. 2097151 linear super 4196352"):
            with self.assertRaisesRegex(RuntimeError, "Required active logical partition"):
                parse_layout(sample_layout().replace(start + "\n", ""), "_a", 3572166656)

    def test_unknown_extent_cannot_be_ignored(self):
        raw = sample_layout().replace("Extents:\n0 .. 4194303", "Extents:\n0 .. 5 zero\n0 .. 4194303")
        with self.assertRaisesRegex(RuntimeError, "Unsupported extent format in system_a"):
            parse_layout(raw, "_a", 3572166656)
        raw = sample_layout().replace("Name: system_b\nGroup: group_b\nExtents:", "Name: system_b\nGroup: group_b")
        with self.assertRaisesRegex(RuntimeError, "Extent information is missing for system_b"):
            parse_layout(raw, "_a", 3572166656)

    def test_synthetic_overlap_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "Overlapping"):
            parse_layout(sample_layout().replace("linear super 4196352", "linear super 2048"), "_a", 3572166656)

    def test_battery_source_and_level(self):
        for source in ("AC", "USB", "Wireless", "Dock", ""):
            battery = f"Current Battery Service state:\n  USB powered: {'true' if source == 'USB' else 'false'}\n"
            if source and source != "USB":
                battery += f"  {source} powered: true\n"
            reading = parse_battery(battery + "  level: 100\n  scale: 100\n")
            self.assertEqual(reading["battery"], 100)
            self.assertEqual(reading["power_sources"], [source] if source else [])
            self.assertIsNone(battery_blocker(reading["battery"]))
        for value in ("level: 59", "level: 101", "level: 0\nscale: 0", "level: unknown", ""):
            self.assertIsNotNone(battery_blocker(parse_battery(value)["battery"]))
        self.assertEqual(parse_battery("level: 120\nscale: 200")["battery"], 60)
        self.assertEqual(parse_battery("AC powered: true\r\n  level: 100\r\n  scale: 100\r\n")["power_sources"], ["AC"])
        self.assertEqual(parse_battery("  level: 100\r\n  scale: 100\r\n")["battery"], 100)

    def test_full_battery_without_reported_charging_can_install(self):
        installer = Installer(BUNDLE, BUNDLE, BUNDLE, lambda _: None, lambda *_: True)
        installer.check_payload = Mock()
        installer.transport = Mock()
        installer.transport.only_android.return_value = "test-portal"
        installer.root_access = Mock(return_value="30.7")
        with patch("beta_installer.backend.adb.shell", side_effect=[
                "\n".join(f"{key}={value}" for key, value in PROPS.items()),
                "4.19.81-perf", "USB powered: false\nAC powered: false\nlevel: 100\nscale: 100"]):
            self.assertEqual(installer.check_stock(VARIANTS[0])["slot"], "_b")
        self.assertTrue(installer.feedback["warnings"])
        self.assertFalse(installer.feedback["blockers"])

    def test_low_battery_is_reported_at_preflight(self):
        installer = Installer(BUNDLE, BUNDLE, BUNDLE, lambda _: None, lambda *_: True)
        installer.check_payload = Mock()
        installer.transport = Mock()
        installer.transport.only_android.return_value = "test-portal"
        installer.root_access = Mock()
        with patch("beta_installer.backend.adb.shell", side_effect=[
                "\n".join(f"{key}={value}" for key, value in PROPS.items()),
                "4.19.81-perf", "USB powered: true\nlevel: 59\nscale: 100"]):
            with self.assertRaisesRegex(RuntimeError, "Battery is at 59%"):
                installer.check_stock(VARIANTS[0])
        installer.root_access.assert_not_called()

    def test_default_and_optional_modules(self):
        installer = Installer(BUNDLE, BUNDLE, BUNDLE, lambda _: None, lambda *_: False)
        self.assertEqual({m["id"] for m in installer.selected_modules(OPTIONS)},
                         {"portal_boot_clock", "portal_dual_sensor_fan", "portal_camera_list_fix"})
        self.assertEqual({m["id"] for m in installer.selected_modules(dict(OPTIONS, landscape=True))},
                         {"portal_boot_clock", "portal_dual_sensor_fan", "portal_camera_list_fix", "portal_landscape"})


class BootModeTests(unittest.TestCase):
    def setUp(self):
        self.w = Installer(BUNDLE, BUNDLE, BUNDLE, Mock(), lambda *_: True)
        self.w.serial = "test-portal"
        self.w.root_access = Mock()
        self.w.transport = Mock()
        self.hardware = "PIMAX\nportal\nkona\nkona\narm64-v8a\n29\n"
        self.boot = "14\ncrDroidAndroid-14.0--v10.13\n1\n"

    def test_denied_guest_property_does_not_imply_internal(self):
        with patch("beta_installer.backend.adb.shell", side_effect=[self.boot + "\n", self.hardware]):
            self.assertIsNone(self.w.require_crdroid())
        self.w.root_access.assert_not_called()

    def test_guest_probe_with_hidden_property(self):
        with patch("beta_installer.backend.adb.shell", side_effect=[self.boot + "\n", self.hardware]), \
             patch("beta_installer.backend.checked_shell", return_value="1"):
            self.assertTrue(self.w.require_crdroid(True))
        self.w.root_access.assert_called_once()

    def test_native_marker_and_logical_devices(self):
        for evidence, mode in (("booted\n_a\nsystem_gsi\nuserdata_gsi", True),
                               ("absent\n_b\nsystem_b\nvendor_b", False)):
            with patch("beta_installer.backend.checked_shell", side_effect=["", evidence]):
                self.assertIs(self.w.root_boot_mode(), mode)

    def test_mismatch_and_uncertain_evidence_never_reboot(self):
        for flag, detail in (("0", ""), ("", "absent\n_b\nsystem_gsi\nuserdata_gsi"),
                             ("", "booted\n_a\nsystem_a"), ("", "absent\n_a\nsystem_b")):
            with patch("beta_installer.backend.adb.shell", side_effect=["14", self.boot + "\n", self.hardware]), \
                 patch("beta_installer.backend.checked_shell", side_effect=[flag, detail]), \
                 self.assertRaises(RuntimeError):
                self.w.return_stock()
            self.w.transport.run.assert_not_called()

    def test_unverified_finish_cannot_stage_modules(self):
        self.w.connect_crdroid = Mock(return_value=None)
        self.w.sync_clock = Mock()
        self.w.setup_complete = Mock(return_value=True)
        self.w.install_modules = Mock()
        self.w.root_boot_mode = Mock(return_value=None)
        with patch("beta_installer.backend.fetch"), patch("beta_installer.backend.adb.shell", return_value="versionName=30.7"), \
             self.assertRaisesRegex(RuntimeError, "unknown"):
            self.w.finish(OPTIONS)
        self.w.install_modules.assert_not_called()
        self.w.transport.run.assert_not_called()

    def test_unauthorized_usb_explains_guest_debugging(self):
        from beta_installer.backend import Transport
        t = Transport(BUNDLE, Mock())
        t.fast_devices = Mock(return_value=[])
        for states in ({}, {"test-portal": "unauthorized"}, {"test-portal": "offline"}):
            with patch("beta_installer.backend.adb_states", return_value=states), self.assertRaisesRegex(RuntimeError, "Build number"):
                t.only_android()


class BetaOfflineSetupTests(unittest.TestCase):
    def setUp(self):
        self.installer = Installer(BUNDLE, BUNDLE, BUNDLE, Mock(), lambda *_: True)
        self.installer.serial = "test-portal"
        self.installer.transport = Mock()
        self.installer.connect_crdroid = Mock(return_value=False)
        self.installer.sync_clock = Mock()

    def test_native_setup_requires_both_flags(self):
        with patch("beta_installer.backend.adb.shell", side_effect=["1\n0\n", "0\n1\n", "1\n1\n"]):
            self.assertFalse(self.installer.setup_complete())
            self.assertFalse(self.installer.setup_complete())
            self.assertTrue(self.installer.setup_complete())

    def test_offline_help_turns_off_wifi_then_waits_for_native_setup(self):
        with patch("beta_installer.backend.adb.shell", side_effect=["0\n0\n", "0\n", "1\n1\n"]) as shell:
            self.installer.offline_setup_help()
        self.installer.connect_crdroid.assert_called_once()
        self.installer.sync_clock.assert_called_once()
        self.installer.transport.run.assert_called_once_with(
            "adb", ["-s", "test-portal", "shell", "svc", "wifi", "disable"])
        self.assertEqual(shell.call_count, 3)
        self.assertTrue(all("settings put" not in call.args[1] for call in shell.call_args_list))

    def test_completed_setup_leaves_wifi_alone(self):
        with patch("beta_installer.backend.adb.shell", return_value="1\n1\n"):
            self.installer.offline_setup_help()
        self.installer.transport.run.assert_not_called()
        self.installer.sync_clock.assert_not_called()

    def test_unverified_device_does_not_change_wifi(self):
        self.installer.connect_crdroid.side_effect = RuntimeError("Not authorized")
        with self.assertRaisesRegex(RuntimeError, "authorized USB"):
            self.installer.offline_setup_help()
        self.installer.transport.run.assert_not_called()
        self.installer.sync_clock.assert_not_called()

    def test_unfinished_setup_stops_before_installs(self):
        with patch("beta_installer.backend.adb.shell", side_effect=["0\n0\n", "0\n", "1\n0\n"]), \
             patch("beta_installer.backend.fetch") as fetch:
            with self.assertRaisesRegex(RuntimeError, "setup is still incomplete"):
                self.installer.finish(OPTIONS)
        fetch.assert_not_called()

    def test_wifi_disable_must_be_verified(self):
        with patch("beta_installer.backend.adb.shell", side_effect=["0\n0\n"] + ["1\n"] * 10), \
             patch("beta_installer.backend.time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "Wi-Fi could not be confirmed off"):
                self.installer.offline_setup_help()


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

    def run_install(self, slot="_b", battery=100):
        def shell(serial, command):
            if command == "dumpsys battery":
                return f"USB powered: false\nlevel: {battery}\nscale: 100"
            return slot + "\n" + STOCK_FINGERPRINT + "\n"

        with patch("beta_installer.backend.prepare_image", return_value=self.image), \
             patch("beta_installer.backend.fetch"), \
             patch("beta_installer.backend.verify", side_effect=lambda path, _: path), \
             patch("beta_installer.backend.checked_shell", side_effect=lambda s, c: "present" if "test -x" in c else "normal"), \
             patch("beta_installer.backend.adb.shell", side_effect=shell):
            self.wizard.permanent(VARIANTS[0], OPTIONS)

    def test_writes_are_ordered_and_slot_specific(self):
        self.run_install()
        calls = [call.args[1:] for call in self.wizard.transport.fast.call_args_list]
        self.assertEqual(calls, [("-S", "256M", "flash", "system_b", self.image),
                                 ("--disable-verity", "--disable-verification", "flash", "vbmeta_b", self.folder / "vbmeta_b.img"),
                                 ("-w",), ("reboot",)])
        self.wizard.backup.assert_called_once()
        self.wizard.finish.assert_called_once_with(OPTIONS, expected_dsu=False)

    def test_slot_a_flash_is_slot_specific(self):
        self.wizard.check_stock.return_value = dict(PROPS, slot="_a")
        self.manifest["slot"] = "_a"
        self.manifest["files"] = {"vbmeta_a": {"filename": "vbmeta_a.img"}}
        (self.folder / "vbmeta_a.img").write_bytes(b"AVB0")
        self.run_install(slot="_a")
        calls = [call.args[1:] for call in self.wizard.transport.fast.call_args_list]
        self.assertEqual(calls, [("-S", "256M", "flash", "system_a", self.image),
                                 ("--disable-verity", "--disable-verification", "flash", "vbmeta_a", self.folder / "vbmeta_a.img"),
                                 ("-w",), ("reboot",)])

    def test_battery_drop_after_backup_blocks_transition(self):
        with self.assertRaisesRegex(RuntimeError, "Battery is at 59%"):
            self.run_install(battery=59)
        self.wizard.backup.assert_called_once()
        self.wizard.enter_fastbootd.assert_not_called()
        self.wizard.transport.fast.assert_not_called()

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
