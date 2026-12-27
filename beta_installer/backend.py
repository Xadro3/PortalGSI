"""Windows beta installation flows, independent of the lab Portal's serial/backups."""

import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time

import portal_adb_read as adb
from backup_firmware import stream, verify_and_publish, save_json
from dsu_metadata import parse_metadata, raw_hash_command
from probe_fastbootd import adb_states
from stage_dsu import checked_shell, check_empty_dsu, stream_install, status_lines, USERDATA_BYTES
from beta_installer.assets import GIB, MIB, digest, fetch, prepare_image, verify


STOCK_FINGERPRINT = "pimax/kona/kona:10/QKQ1.211001.001/eng.robot.20240429.122808:user/release-keys"
CRDROID = "crDroidAndroid-14.0--v10.13"
DSU_ROOT = "/metadata/gsi/dsu"
VARIANTS = ("Portal QLED (256 GB)", "Portal LCD (128 or 256 GB)", "Portal Retro (128 GB)", "Unsure / other Portal")
PROPERTIES = {
    "manufacturer": "ro.product.manufacturer", "model": "ro.product.model",
    "device": "ro.product.device", "board": "ro.board.platform", "fingerprint": "ro.build.fingerprint",
    "release": "ro.build.version.release", "sdk": "ro.build.version.sdk",
    "abi": "ro.product.cpu.abi", "treble": "ro.treble.enabled",
    "vndk": "ro.vndk.version", "vendor_sdk": "ro.vendor.build.version.sdk",
    "slot": "ro.boot.slot_suffix", "locked": "ro.boot.flash.locked",
    "dynamic": "ro.boot.dynamic_partitions", "boot_completed": "sys.boot_completed",
    "dsu": "ro.gsid.image_running", "crdroid": "ro.crdroid.display.version",
}


class Cancelled(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def parse_properties(text):
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def parse_battery(text):
    fields = {}
    for line in text.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    level = fields.get("level", "").strip()
    scale = fields.get("scale", "100").strip()
    percent = None
    if level.isdecimal() and scale.isdecimal() and 0 <= int(level) <= int(scale) and int(scale) > 0:
        percent = int(level) * 100 // int(scale)
    sources = [name for name in ("AC", "USB", "Wireless", "Dock")
               if fields.get(name + " powered", "").strip().lower() == "true"]
    return {"battery": percent, "usb_power": "USB" in sources, "power_sources": sources}


def battery_blocker(battery):
    if battery is None:
        return "Cannot read the Portal's battery level. Reconnect USB and check again."
    if battery < 60:
        return f"Battery is at {battery}%. Charge to at least 60% before installing or trying Android 14."
    return None


def compatibility(props, variant):
    """Variant/firmware deviations warn. Genuine mechanical prerequisites gate writes."""
    blockers, warnings = [], []
    if props.get("manufacturer", "").lower() != "pimax" or "portal" not in props.get("model", "").lower():
        blockers.append("The connected device must identify as a Pimax Portal.")
    if "kona" not in (props.get("device"), props.get("board")) or props.get("abi") != "arm64-v8a":
        blockers.append("Expected the Portal's Qualcomm kona / ARM64 platform.")
    elif props.get("device") != "kona":
        warnings.append("Device identifier differs from the lab Portal, although the Qualcomm board matches.")
    if props.get("treble") != "true" or props.get("vndk") != "29" or props.get("dynamic") != "true":
        blockers.append("Expected Treble, VNDK 29 and dynamic partitions.")
    if props.get("slot") not in ("_a", "_b"):
        blockers.append("An active A/B slot could not be determined.")
    if props.get("boot_completed") != "1":
        blockers.append("Wait for the current Android system to finish booting.")
    stock = props.get("release") == "10" and props.get("dsu") != "1"
    if stock and props.get("locked") != "0":
        blockers.append("Unlock the Portal bootloader using its established device-specific procedure first.")
    if not stock and not (props.get("release") == "14" and props.get("crdroid") == CRDROID):
        blockers.append("Expected stock Android 10 or this project's crDroid 10.13.")
    if variant != VARIANTS[0]:
        warnings.append("This variant has not been tested by the project. Display, controls and cooling may differ.")
    if stock and props.get("fingerprint") != STOCK_FINGERPRINT:
        warnings.append("Stock firmware differs from the lab Portal's April 2024 firmware.")
    if props.get("slot") == "_a":
        warnings.append("Your Portal is on slot A. The installer will use slot A and leave slot B intact. "
                        "The lab tested slot B; slot A remains experimental.")
    return {"stock": stock, "blockers": blockers, "warnings": warnings}


def parse_layout(text, slot, image_bytes):
    """Read the physical extent/group budget for the active logical system."""
    text = "\n".join(text.splitlines())
    require(slot in ("_a", "_b"), "An active A/B slot is required to inspect super.")
    require(all(header in text for header in ("Partition table:", "Block device table:", "Group table:")),
            "The logical partition report is incomplete. Export compatibility feedback for investigation.")
    parts, rest = text.split("Partition table:", 1)[1].split("Block device table:", 1)
    parts = parts.split("Super partition layout:", 1)[0]
    devices, group_text = rest.split("Group table:", 1)
    names = re.findall(r"^\s*Partition name:\s*(\w+)\s*$", devices, re.M)
    require(names == ["super"], "Expected one physical super container.")
    size_match = re.search(r"^\s*Size:\s*(\d+) bytes", devices, re.M)
    first_match = re.search(r"^\s*First sector:\s*(\d+)", devices, re.M)
    require(size_match and first_match, "Super size or first sector is missing.")
    total, first = int(size_match.group(1)), int(first_match.group(1))
    require(total % 512 == 0 and 0 < first * 512 < total, "Invalid super geometry.")
    groups = {name: int(size) for name, size in re.findall(
        r"Name:\s*(\S+)\s*\n\s*Maximum size:\s*(\d+) bytes", group_text)}
    partitions, spans = {}, []
    for section in re.split(r"^-+\s*$", parts, flags=re.M):
        if not section.strip():
            continue
        name = re.search(r"^\s*Name:\s*(\w+)\s*$", section, re.M)
        require(name is not None, "A logical partition name could not be read.")
        name = name.group(1)
        group = re.search(r"^\s*Group:\s*(\w+)\s*$", section, re.M)
        require(group is not None and group.group(1) in groups, f"Unknown logical partition group for {name}.")
        # AOSP prints an empty Extents section for zero-size logical partitions,
        # including placeholders for an inactive slot. Only actual extent rows
        # consume space. Reject unrecognized rows instead of counting them as empty.
        extent_header = re.search(r"^[ \t]*Extents:[ \t]*$", section, re.M)
        require(extent_header is not None, f"Extent information is missing for {name}.")
        extent_lines = section[extent_header.end():].splitlines()
        logical_end = 0
        for line in extent_lines:
            if not line.strip():
                continue
            match = re.fullmatch(r"\s*(\d+)\s*\.\.\s*(\d+)\s+linear\s+super\s+(\d+)\s*", line)
            require(match is not None, f"Unsupported extent format in {name}. Export compatibility feedback.")
            start, end, physical = map(int, match.groups())
            length = end - start + 1
            require(start == logical_end and length > 0 and physical >= first and (physical + length) * 512 <= total,
                    f"Invalid logical extent geometry in {name}.")
            logical_end += length
            spans.append((physical, physical + length))
        require(name not in partitions, f"Duplicate logical partition {name}.")
        partitions[name] = {"bytes": logical_end * 512, "group": group.group(1)}
    spans.sort()
    require(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), "Overlapping logical extents.")
    for name in ("system" + slot, "vendor" + slot):
        require(partitions.get(name, {}).get("bytes", 0) > 0,
                f"Required active logical partition {name} is missing or empty.")
    system = partitions["system" + slot]
    growth = max(0, image_bytes - system["bytes"])
    group_use = sum(p["bytes"] for p in partitions.values() if p["group"] == system["group"])
    free = total - first * 512 - sum(p["bytes"] for p in partitions.values())
    require(system["group"] in groups and (groups[system["group"]] == 0 or group_use + growth <= groups[system["group"]]),
            "The active partition group cannot fit the pinned Android 14 image.")
    require(growth <= free, "Super lacks free extents for the image. No partition deletion is attempted.")
    return {"super_bytes": total, "system_bytes": system["bytes"], "growth_bytes": growth,
            "group": system["group"], "partitions": partitions}


USB_HELP = (
    "Unlock the Portal. In Android 14, open Settings > About phone (or About device) and tap Build number "
    "seven times. Open Settings > System > Developer options, enable USB debugging and accept this PC's "
    "authorization prompt. Reconnect the USB data cable if needed. If the wizard timed out on Android 14, "
    "select Finish Android 14 setup. A first DSU boot has its own debugging settings."
)


class Transport:
    def __init__(self, bundle, log):
        self.tools = bundle / "platform-tools"
        self.log = log

    def run(self, tool, args, timeout=30):
        result = subprocess.run([str(self.tools / (tool + ".exe")), *map(str, args)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                errors="replace", timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise RuntimeError(f"{tool} command failed ({result.returncode}): {result.stdout[-1500:]}")
        return result.stdout.strip()

    def start(self):
        try:
            adb_states()
        except (OSError, ConnectionError):
            self.run("adb", ["start-server"], timeout=30)

    def fast_devices(self):
        return [line.split()[0] for line in self.run("fastboot", ["devices"]).splitlines() if line.strip()]

    def only_android(self):
        states = adb_states()
        require(states, "No Android device detected. " + USB_HELP)
        require(len(states) == 1 and not self.fast_devices(), "Connect exactly one Portal by USB.")
        serial, state = next(iter(states.items()))
        require(state == "device", f"ADB state: {state}. " + USB_HELP)
        require(re.fullmatch(r"[A-Za-z0-9._-]+", serial), "Use a USB connection, not network ADB.")
        return serial

    def wait_fast(self, serial, seconds=100):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            devices = self.fast_devices()
            if devices == [serial]:
                return
            require(not devices, "A different or multiple fastboot devices appeared.")
            time.sleep(2)
        raise RuntimeError("Fastboot USB did not appear. Check Device Manager and the on-device screen.")

    def fast(self, serial, *args, timeout=120):
        require(self.fast_devices() == [serial], "Fastboot device identity changed.")
        output = self.run("fastboot", ["-s", serial, *args], timeout)
        self.log(output.replace(serial, "[Portal]")[-3000:])
        return output

    def getvar(self, serial, name):
        text = self.run("fastboot", ["-s", serial, "getvar", name], timeout=15)
        match = re.search(r"^" + re.escape(name) + r":\s*(\S+)", text, re.M)
        require(match is not None, "Missing fastboot variable: " + name)
        return match.group(1)

    def wait_android(self, serial, seconds=180, previous_boot_id=None):
        end = time.monotonic() + seconds
        states = {}
        while time.monotonic() < end:
            states = adb_states()
            require(not set(states) - {serial}, "Another Android device appeared during the transition.")
            fast = self.fast_devices()
            if fast:
                raise RuntimeError("Portal is in fastboot. Inspect the screen before continuing.")
            if states.get(serial) == "device":
                try:
                    values = adb.shell(serial, "getprop sys.boot_completed; cat /proc/sys/kernel/random/boot_id", timeout=5).splitlines()
                    if len(values) == 2 and values[0] == "1" and values[1] != previous_boot_id:
                        return
                except (OSError, RuntimeError):
                    pass
            time.sleep(3)
        raise RuntimeError(f"Android startup timed out. ADB state: {states.get(serial, 'disconnected')}. " + USB_HELP)


class Installer:
    def __init__(self, bundle, cache, backup_root, log, confirm):
        self.bundle, self.cache, self.backup_root = map(Path, (bundle, cache, backup_root))
        self.profile = json.loads((self.bundle / "profile.json").read_text(encoding="utf-8"))
        self.log, self.confirm = log, confirm
        self.transport = Transport(self.bundle, self.log)
        self.serial = None
        self.journal = None
        self.feedback = {}

    def ask(self, title, text):
        if not self.confirm(title, text):
            raise Cancelled("Stopped at the owner's request.")

    def checkpoint(self, state, **values):
        if self.journal:
            data = json.loads(self.journal.read_text(encoding="utf-8"))
            data.update(state=state, **values)
            save_json(self.journal, data)

    def start_journal(self, action, props, variant):
        folder = self.backup_root / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        folder.mkdir(parents=True, exist_ok=False)
        self.journal = folder / "run.json"
        save_json(self.journal, {"action": action, "state": "started", "serial": self.serial,
                                "properties": props, "variant": variant})
        return folder

    def check_payload(self):
        for record in self.profile["tools"]:
            verify(self.bundle / "platform-tools" / record["filename"], record)
        for record in self.profile["modules"]:
            verify(self.bundle / "payload" / record["filename"], record)
        record = self.profile["diagnostic"]
        verify(self.bundle / "payload" / record["filename"], record)

    def detect(self, variant):
        self.check_payload()
        self.transport.start()
        self.serial = self.transport.only_android()
        script = "\n".join(f'printf "{key}="; getprop {prop}' for key, prop in PROPERTIES.items())
        props = parse_properties(adb.shell(self.serial, script))
        props["kernel"] = adb.shell(self.serial, "uname -r").strip()
        result = compatibility(props, variant)
        result.update(parse_battery(adb.shell(self.serial, "dumpsys battery")))
        if result["stock"]:
            blocker = battery_blocker(result["battery"])
            if blocker:
                result["blockers"].append(blocker)
            elif not result["power_sources"]:
                result["warnings"].append(
                    "Android does not report external charging power. The battery level is sufficient. "
                    "Keep the USB data cable connected and make sure the Portal stays charged.")
        result["properties"] = props
        result["variant"] = variant
        if props["kernel"] != "4.19.81-perf":
            result["warnings"].append("Kernel differs from lab; the fan module's hardware safety checks may decline activation.")
        self.feedback = result
        return result

    def check_stock(self, variant):
        result = self.detect(variant)
        require(not result["blockers"], "\n".join(result["blockers"]))
        require(result["stock"], "Return to stock Android 10 before beginning another installation or trial.")
        require(battery_blocker(result["battery"]) is None, battery_blocker(result["battery"]))
        if result["warnings"]:
            self.ask("Experimental Portal configuration", "\n\n".join(result["warnings"]) +
                     "\n\nContinue with this experimental beta path?")
        version = self.root_access()
        if not version.startswith("30.7"):
            self.log(f"WARNING: Installed Magisk daemon is {version}; the lab used 30.7.")
        return result["properties"]

    def recheck_battery(self):
        reading = parse_battery(adb.shell(self.serial, "dumpsys battery"))
        self.feedback["battery_before_reboot"] = reading
        blocker = battery_blocker(reading["battery"])
        require(blocker is None, blocker)
        power = ", ".join(reading["power_sources"]) or "external power not reported"
        self.log(f"Battery before reboot: {reading['battery']}% ({power}).")

    def root_access(self):
        try:
            result = adb.shell(self.serial, "su -c id", timeout=10)
        except OSError:
            result = ""
        if "uid=0(" not in result:
            self.ask("Magisk access", "This beta expects an unlocked Portal with a working Magisk-patched boot. "
                     "Open Magisk > Superuser and temporarily allow Shell, then press Continue. "
                     "If Magisk is not installed, complete device-specific rooting first.")
        require("uid=0(" in checked_shell(self.serial, "id", timeout=30), "Magisk Shell root was not granted.")
        version = checked_shell(self.serial, "magisk -v", timeout=10).strip()
        require(bool(version), "A working Magisk daemon is required to activate the Portal modules.")
        return version

    def stock_layout(self, props):
        index = 0 if props["slot"] == "_a" else 1
        raw = checked_shell(self.serial, f"lpdump --slot={index}")
        try:
            layout = parse_layout(raw, props["slot"], self.profile["image"]["bytes"])
        except RuntimeError as exc:
            # lpdump describes partition names, extents and group sizes. Keep
            # the report reviewable and remove any occurrence of the USB ID.
            self.feedback["layout_error"] = str(exc)
            self.feedback["lpdump"] = raw.replace(self.serial, "[Portal]") if self.serial else raw
            raise RuntimeError(f"{exc}\nUse Export compatibility feedback to share the partition report.") from exc
        self.feedback["layout"] = layout
        empty = [name for name, part in layout["partitions"].items() if part["bytes"] == 0]
        if empty:
            self.log("Empty logical partition entries: " + ", ".join(empty))
        return raw, layout

    def backup(self, folder, props, layout, lpdump):
        slot = props["slot"]
        parts = {"super": "/dev/block/by-name/super", "system" + slot: "/dev/block/mapper/system" + slot}
        for name in ("boot", "vbmeta"):
            parts[name + slot] = "/dev/block/by-name/" + name + slot
        for name in ("dtbo", "vbmeta_system", "recovery"):
            path = "/dev/block/by-name/" + name + slot
            if checked_shell(self.serial, f"if test -b {path}; then echo present; fi") == "present":
                parts[name + slot] = path
        sizes = {name: int(checked_shell(self.serial, "blockdev --getsize64 " + path)) for name, path in parts.items()}
        require(all(size > 0 for size in sizes.values()), "Unexpected zero-size backup partition.")
        require(sizes["super"] == layout["super_bytes"] and sizes["system" + slot] == layout["system_bytes"],
                "Backup partition sizes do not match the live logical layout.")
        require(shutil.disk_usage(folder).free >= sum(sizes.values()) + 2 * GIB, "Insufficient disk space for verified stock backup.")
        manifest = {"status": "in_progress", "serial": self.serial, "slot": slot, "device": props["device"],
                    "fingerprint": props["fingerprint"], "layout": layout, "files": {}}
        save_json(folder / "stock-backup.json", manifest)
        (folder / "lpdump.txt").write_text(lpdump, encoding="utf-8")
        for name, path in parts.items():
            require(self.transport.only_android() == self.serial, "ADB device changed during backup.")
            self.log(f"Backing up {name} ({sizes[name] / MIB:.0f} MiB)...")
            target = folder / (name + ".img")
            partial, streamed = stream(self.serial, "cat " + path, target, sizes[name], progress=self.log)
            remote = checked_shell(self.serial, "sha256sum " + path, timeout=600).split()[0]
            require(remote == streamed, "Live partition hash differs from streamed backup: " + name)
            verify_and_publish(partial, target, sizes[name], remote)
            manifest["files"][name] = {"filename": target.name, "bytes": sizes[name], "sha256": remote}
            save_json(folder / "stock-backup.json", manifest)
        manifest["status"] = "verified"
        save_json(folder / "stock-backup.json", manifest)
        self.checkpoint("backup_verified")
        self.log(f"Stock firmware backup verified at {folder}. Personal files and apps are outside this backup.")
        return manifest

    def enter_fastbootd(self, slot, from_android=True, expected_product="kona"):
        t = self.transport
        if from_android:
            require(t.only_android() == self.serial, "ADB device changed.")
            self.log("Entering bootloader fastboot. Keep USB connected.")
            t.run("adb", ["-s", self.serial, "reboot", "bootloader"])
        try:
            t.wait_fast(self.serial)
        except RuntimeError:
            self.ask("Fastboot USB driver", "If the Portal shows the bootloader but Windows cannot see it, open Device Manager. "
                     "For the Portal's Android bootloader interface (USB VID 18D1 PID D00D), select the Google Android Bootloader Interface driver. "
                     "Continue once the driver is installed and the Portal remains in fastboot.")
            t.wait_fast(self.serial, 60)
        require(t.getvar(self.serial, "unlocked") == "yes", "Fastboot reports a locked bootloader.")
        require(t.getvar(self.serial, "product") in ("kona", expected_product), "Fastboot product differs from the inspected Portal platform.")
        require(t.getvar(self.serial, "current-slot") == slot[1:], "Active fastboot slot differs from the backup.")
        if t.getvar(self.serial, "is-userspace") != "yes":
            self.log("Entering userspace fastbootd, which supports the Portal's logical partitions.")
            t.fast(self.serial, "reboot", "fastboot", timeout=100)
            t.wait_fast(self.serial)
        require(t.getvar(self.serial, "is-userspace") == "yes" and t.getvar(self.serial, "unlocked") == "yes" and
                t.getvar(self.serial, "current-slot") == slot[1:], "Fastbootd mode, unlock or slot check failed.")

    def flash_guard(self, manifest, current_system_bytes=None):
        t = self.transport
        slot = manifest["slot"]
        require(t.fast_devices() == [self.serial] and t.getvar(self.serial, "is-userspace") == "yes" and
                t.getvar(self.serial, "current-slot") == slot[1:] and t.getvar(self.serial, "unlocked") == "yes",
                "Fastbootd identity changed.")
        require(t.getvar(self.serial, "super-partition-name") == "super" and
                int(t.getvar(self.serial, "partition-size:super"), 0) == manifest["layout"]["super_bytes"],
                "Super partition differs from the verified original layout.")
        require(t.getvar(self.serial, "is-logical:system" + slot) == "yes", "Expected a logical system partition.")
        require(int(t.getvar(self.serial, "partition-size:vbmeta" + slot), 0) == manifest["files"]["vbmeta" + slot]["bytes"],
                "Vbmeta partition size differs from the verified original.")
        if current_system_bytes is not None:
            require(int(t.getvar(self.serial, "partition-size:system" + slot), 0) == current_system_bytes,
                    "System partition size differs from expected.")
        limit = int(t.getvar(self.serial, "max-download-size"), 0)
        require(limit >= 64 * MIB, "Fastbootd download limit is too small for this beta's transfer format.")
        return f"{min(256, limit // (2 * MIB))}M"

    def permanent(self, variant, options, local=None):
        props = self.check_stock(variant)
        raw, layout = self.stock_layout(props)
        image = prepare_image(self.bundle, self.cache, self.profile, self.log, local)
        # Fetch default prerequisites before any destructive operation.
        fetch(self.profile["magisk"], self.cache, self.log)
        if options["daijisho"]:
            fetch(self.profile["frontend"], self.cache, self.log)
        folder = self.start_journal("permanent_install", props, variant)
        manifest = self.backup(folder, props, layout, raw)
        self.ask("Install Android 14 permanently?", "The verified backup contains the original firmware, not apps, saves or personal files. "
                 "The install will erase internal userdata and metadata, including any DSU guest. Make your own personal-file backup first. "
                 "The opposite slot and bootloader partitions will not be flashed. Stock recovery has not been end-to-end tested. "
                 "Continue only if you accept this beta risk.")
        # Ensure no pending guest during the mode transition.
        if checked_shell(self.serial, "if test -x /system/bin/gsi_tool; then echo present; fi") == "present":
            status = status_lines(checked_shell(self.serial, "gsi_tool status"))
            require(status in (("normal",), ("installed", "disabled")), "Disable any armed DSU before a permanent install.")
            if status == ("installed", "disabled"):
                require(checked_shell(self.serial, f"cat {DSU_ROOT}/install_status") == "disabled", "The staged DSU has an armed boot marker.")
        else:
            require(checked_shell(self.serial, f"if test -e {DSU_ROOT}/install_status; then cat {DSU_ROOT}/install_status; fi") in ("", "disabled"),
                    "Existing DSU state could not be verified.")
        require(adb.shell(self.serial, "getprop ro.boot.slot_suffix; getprop ro.build.fingerprint").splitlines() ==
                [props["slot"], props["fingerprint"]], "Stock identity changed after backup.")
        slot = props["slot"]
        verify(image, self.profile["image"])
        vbmeta = verify(folder / manifest["files"]["vbmeta" + slot]["filename"], manifest["files"]["vbmeta" + slot])
        with vbmeta.open("rb") as source:
            require(source.read(4) == b"AVB0", "The saved top-level vbmeta header is invalid.")
        self.recheck_battery()
        self.enter_fastbootd(props["slot"], expected_product=props["device"])
        limit = self.flash_guard(manifest, layout["system_bytes"])
        self.checkpoint("system_flash_requested")
        self.transport.fast(self.serial, "-S", limit, "flash", "system" + slot, image, timeout=900)
        self.flash_guard(manifest, self.profile["image"]["bytes"])
        self.checkpoint("vbmeta_flash_requested")
        self.transport.fast(self.serial, "--disable-verity", "--disable-verification", "flash", "vbmeta" + slot, vbmeta)
        self.flash_guard(manifest, self.profile["image"]["bytes"])
        self.checkpoint("userdata_reset_requested")
        self.transport.fast(self.serial, "-w", timeout=300)
        self.checkpoint("first_boot_requested")
        self.transport.fast(self.serial, "reboot")
        self.first_boot_prompt()
        self.transport.wait_android(self.serial, 240)
        self.finish(options, expected_dsu=False)
        self.checkpoint("android14_verified")

    def first_boot_prompt(self):
        self.ask("First Android 14 startup",
                 "On the Portal, choose your language and continue to Connect to Wi-Fi. "
                 "Leave Wi-Fi disconnected and choose Set up offline (Offline einrichten), then Continue. "
                 "If you already connected to Wi-Fi, go back to the network screen and disconnect it.\n\n"
                 "Approve the USB debugging prompt if available. You can continue here with authorized USB "
                 "even if the Portal is still in Setup Wizard. PortalGSI can help turn off Wi-Fi.\n\n"
                 "If debugging is unavailable, finish offline setup first. " + USB_HELP +
                 "\n\nKeep Wi-Fi disconnected until the fixes are active.")

    def require_crdroid(self, expected_dsu=None):
        values = adb.shell(self.serial, "getprop ro.build.version.release; getprop ro.crdroid.display.version; "
                           "getprop sys.boot_completed; getprop ro.gsid.image_running").splitlines()
        require(values[:3] == ["14", CRDROID, "1"], "Expected completed boot of the pinned crDroid Android 14 image.")
        hardware = adb.shell(self.serial, "getprop ro.product.manufacturer; getprop ro.product.model; getprop ro.product.device; getprop ro.board.platform; getprop ro.product.cpu.abi; getprop ro.vendor.build.version.sdk").splitlines()
        require(len(hardware) == 6 and hardware[0].lower() == "pimax" and "portal" in hardware[1].lower() and
                "kona" in hardware[2:4] and hardware[4:] == ["arm64-v8a", "29"], "Android 14 is not running on the expected Portal platform/vendor.")
        # crDroid SELinux may hide the DSU property from the unprivileged shell.
        flag = values[3].strip() if len(values) == 4 else ""
        if flag not in ("0", "1"):
            if expected_dsu is None:
                return None  # Identity only. Offline setup may precede Magisk authorization.
            self.root_access()
            guest = self.root_boot_mode()
        else:
            guest = flag == "1"
        return self.check_mode(guest, expected_dsu)

    @staticmethod
    def check_mode(guest, expected):
        require(isinstance(guest, bool), "Android boot mode is unknown. No reboot requested.")
        require(expected is None or guest == expected,
                "Expected a temporary DSU guest but detected an internal installation." if expected else
                "Expected an internal installation but detected a temporary DSU guest.")
        return guest

    def root_boot_mode(self):
        # The booted marker belongs to the current DSU boot. A staged image,
        # LP descriptors, Android version or a PC journal alone cannot prove it.
        flag = checked_shell(self.serial, "getprop ro.gsid.image_running")
        if flag in ("0", "1"):
            return flag == "1"
        evidence = checked_shell(self.serial, (
            "test -r /metadata/gsi/dsu && test -x /metadata/gsi/dsu || exit 1; "
            "test ! -L /metadata/gsi/dsu/booted || exit 1; "
            "if test -f /metadata/gsi/dsu/booted; then echo booted; "
            "elif test ! -e /metadata/gsi/dsu/booted; then echo absent; else exit 1; fi; "
            "getprop ro.boot.slot_suffix; "
            "for f in /sys/block/dm-*/dm/name; do cat \"$f\" || exit 1; done"
        )).splitlines()
        require(len(evidence) >= 3 and evidence[1] in ("_a", "_b"), "Cannot verify active logical devices.")
        marker, slot, *mapped = evidence
        if marker == "booted" and "system_gsi" in mapped and "userdata_gsi" in mapped:
            return True
        if (marker == "absent" and "system" + slot in mapped and
                "system_gsi" not in mapped and "userdata_gsi" not in mapped):
            return False
        raise RuntimeError("DSU status is inconclusive. No reboot requested. If you started a one-shot trial "
                           "from Android 10, use Android's normal Restart, then Return to stock (DSU) on Android 10.")

    def connect_crdroid(self, expected_dsu=None):
        self.check_payload()
        self.transport.start()
        connected = self.transport.only_android()
        require(self.serial is None or connected == self.serial, "Different Portal connected.")
        self.serial = connected
        return self.require_crdroid(expected_dsu)

    def setup_complete(self):
        state = adb.shell(self.serial, "settings get global device_provisioned; "
                         "settings --user 0 get secure user_setup_complete").splitlines()
        return state == ["1", "1"]

    def prepare_offline_setup(self):
        # Native setup still needs to finish on the device. Only change
        # networking; the Setup Wizard owns its provisioning state.
        self.transport.run("adb", ["-s", self.serial, "shell", "svc", "wifi", "disable"])
        for _ in range(10):
            if adb.shell(self.serial, "settings get global wifi_on").strip() == "0":
                break
            time.sleep(1)
        else:
            raise RuntimeError("Wi-Fi could not be confirmed off. Disconnect Wi-Fi on the Portal and return to the network screen.")
        self.log("Wi-Fi is off. Return to Connect to Wi-Fi, choose Set up offline, and finish the on-device setup.")
        self.ask("Complete setup offline",
                 "Wi-Fi is now off. On the Portal, use Back to return to Connect to Wi-Fi. "
                 "Disconnect any Ethernet adapter if present. Choose Set up offline (Offline einrichten), "
                 "confirm Continue, and complete the remaining screens until Home appears.\n\n"
                 "Keep Wi-Fi disconnected until the Google compatibility fix is active. "
                 "If the offline option is still unavailable, select No and share the screen for help. "
                 "Select Yes once setup is complete.")
        require(self.setup_complete(), "Android setup is still incomplete. Finish the remaining on-device screens, then use Finish Android 14 setup.")

    def offline_setup_help(self):
        try:
            self.connect_crdroid()
        except (RuntimeError, OSError) as exc:
            raise RuntimeError("Offline setup assistance needs an authorized USB connection to the pinned Android 14 Portal. "
                               "Approve USB debugging if prompted. If unavailable, disconnect Wi-Fi on the Portal and go "
                               "back to Connect to Wi-Fi, then choose Set up offline.\n" + str(exc)) from exc
        if self.setup_complete():
            self.log("Android setup is already complete. Select Finish Android 14 setup to activate the fixes.")
            return
        self.sync_clock()
        self.prepare_offline_setup()
        self.log("Offline setup completed. Select Finish Android 14 setup to activate the compatibility fixes.")

    def finish(self, options, expected_dsu=None):
        guest = self.connect_crdroid()
        if guest is not None:
            self.check_mode(guest, expected_dsu)
        self.sync_clock()
        if not self.setup_complete():
            self.prepare_offline_setup()
        manager = fetch(self.profile["magisk"], self.cache, self.log)
        info = adb.shell(self.serial, "dumpsys package com.topjohnwu.magisk | grep versionName=")
        if "versionName=30.7" not in info:
            try:
                self.log(self.transport.run("adb", ["-s", self.serial, "install", "-r", manager], timeout=120))
            except RuntimeError:
                self.ask("Magisk Manager", "Open the Magisk stub on the Portal and complete its full manager installation. Then continue.")
        self.root_access()
        if guest is None:
            guest = self.check_mode(self.root_boot_mode(), expected_dsu)
        self.log("Verified temporary DSU guest." if guest else "Verified internal Android 14 installation.")
        needs_reboot = self.install_modules(options)
        self.install_diagnostic()
        if options["daijisho"]:
            self.install_frontend(options["daijisho_home"])
        if needs_reboot and guest:
            self.log("Guest modules staged. Return to stock, then use Try Android 14 again to activate them on the next one-shot guest boot.")
            self.checkpoint("guest_modules_staged")
            return False
        if needs_reboot:
            self.ask("Activate hardware fixes", "The boot clock, fan and Google camera-list fixes are staged. Reboot now to activate them?")
            self.checkpoint("module_reboot_requested")
            previous_boot_id = adb.shell(self.serial, "cat /proc/sys/kernel/random/boot_id").strip()
            self.transport.run("adb", ["-s", self.serial, "reboot"])
            time.sleep(5)
            self.transport.wait_android(self.serial, 240, previous_boot_id)
            self.require_crdroid(False)
            self.sync_clock()
            self.root_access()
        self.verify_modules(options)
        self.log("Compatibility fixes are active. Connect Wi-Fi now and sign into Google. "
                 "Use Register Google device to obtain the private GSF ID if certification blocks sign-in. "
                 "Test downloads and your games independently.")
        return True

    def sync_clock(self):
        adb.shell(self.serial, f"cmd alarm set-time {int(time.time() * 1000)}")
        observed = adb.shell(self.serial, "date +%s").strip()
        if observed.isdecimal() and abs(int(observed) - time.time()) <= 30:
            self.log("Android's clock matches this PC (automatic time remains enabled).")
        else:
            self.log("WARNING: Could not verify Android's clock. Check Date & time before connecting Wi-Fi or signing into Google.")

    def selected_modules(self, options):
        return [record for record in self.profile["modules"] if record["required"] or options.get(record["option"], False)]

    def install_modules(self, options):
        changed = False
        for record in self.selected_modules(options):
            mid = record["id"]
            prop = checked_shell(self.serial, f"if test -f /data/adb/modules/{mid}/module.prop; then cat /data/adb/modules/{mid}/module.prop; fi")
            flags = checked_shell(self.serial, f"for flag in disable remove boot-pending; do if test -e /data/adb/modules/{mid}/$flag; then echo $flag; fi; done")
            require(not flags, f"Module {mid} has a disabled/failed/pending state. Inspect it in Magisk before retrying.")
            if f"versionCode={record['version_code']}" in prop.splitlines():
                continue
            asset = verify(self.bundle / "payload" / record["filename"], record)
            remote = "/data/local/tmp/" + asset.name
            self.log(f"Installing {record['name']}...")
            require(self.transport.only_android() == self.serial, "ADB device changed before module installation.")
            self.transport.run("adb", ["-s", self.serial, "push", asset, remote], timeout=180)
            try:
                require(adb.shell(self.serial, "sha256sum " + remote).split()[0] == record["sha256"], "Module transfer hash mismatch.")
                output = checked_shell(self.serial, "magisk --install-module " + shlex.quote(remote), timeout=120)
                require("- Done" in output, "Magisk did not confirm module installation.")
                check = checked_shell(self.serial, f"cat /data/adb/modules_update/{mid}/module.prop")
                require(f"versionCode={record['version_code']}" in check.splitlines(), "Staged module version does not match.")
                changed = True
            finally:
                adb.shell(self.serial, "rm " + shlex.quote(remote))
        return changed

    def install_frontend(self, make_home):
        record = self.profile["frontend"]
        apk = fetch(record, self.cache, self.log)
        self.log(self.transport.run("adb", ["-s", self.serial, "install", "-r", apk], timeout=120))
        info = adb.shell(self.serial, "dumpsys package " + record["package"])
        require(f"versionCode={record['version_code']} " in info, "Daijisho version verification failed.")
        if make_home:
            result = adb.shell(self.serial, "cmd package set-home-activity --user 0 " + record["home_activity"])
            require("Success" in result and adb.shell(self.serial, "cmd role get-role-holders --user 0 android.app.role.HOME").strip() == record["package"],
                    "Unable to verify Daijisho as the Home app.")

    def install_diagnostic(self):
        record = self.profile["diagnostic"]
        info = adb.shell(self.serial, "dumpsys package " + record["package"])
        if f"versionCode={record['version_code']} " not in info:
            path = verify(self.bundle / "payload" / record["filename"], record)
            self.log(self.transport.run("adb", ["-s", self.serial, "install", "-r", path], timeout=120))
            info = adb.shell(self.serial, "dumpsys package " + record["package"])
            require(f"versionCode={record['version_code']} " in info, "Portal Hardware Test version verification failed.")
        self.log("Portal Hardware Test is available in the Android app drawer for controller, display and hardware feedback.")

    def verify_modules(self, options):
        self.require_crdroid()
        require(adb.shell(self.serial, "getenforce").strip() == "Enforcing", "SELinux is not enforcing.")
        for record in self.selected_modules(options):
            prop = checked_shell(self.serial, f"cat /data/adb/modules/{record['id']}/module.prop")
            require(f"versionCode={record['version_code']}" in prop.splitlines(), "Active module version mismatch: " + record["id"])
        framework = adb.shell(self.serial, "sha256sum /system/framework/framework.jar").split()[0]
        require(framework == self.profile["patched_framework_sha256"], "Google camera-list correction is not active.")
        fan = checked_shell(self.serial, "ps -A -o ARGS")
        if not any("/data/adb/modules/portal_dual_sensor_fan/service.sh" in row for row in fan.splitlines()):
            self.log("WARNING: Fan controller service is not running. Cooling remains unverified on this Portal; avoid gaming loads and report this result.")
        else:
            self.log("Fan controller service is running.")
        if options["landscape"]:
            require(adb.shell(self.serial, "wm user-rotation; wm fixed-to-user-rotation").splitlines() == ["lock 1", "enabled"], "Landscape module has not activated.")
        self.log("Android 14, SELinux, required compatibility modules and Google framework verified.")

    def dsu_layout(self):
        encoded = checked_shell(self.serial, f"base64 {DSU_ROOT}/lp_metadata")
        layout = parse_metadata(base64.b64decode("".join(encoded.split()), validate=True))
        require(layout["devices"][0]["bytes"] == int(checked_shell(self.serial, "blockdev --getsize64 /dev/block/by-name/userdata")),
                "DSU backing device differs from native userdata.")
        require(layout["partitions"]["system_gsi"]["bytes"] == self.profile["image"]["bytes"] and
                layout["partitions"]["userdata_gsi"]["bytes"] == USERDATA_BYTES, "DSU guest size differs from the pinned trial.")
        require(checked_shell(self.serial, raw_hash_command(layout, "system_gsi"), timeout=600).split()[0] == self.profile["image"]["sha256"],
                "DSU guest system hash differs from the pinned trial.")
        return layout

    def trial(self, variant, options, local=None):
        props = self.check_stock(variant)
        require(checked_shell(self.serial, "sha256sum /system/bin/gsi_tool").split()[0] == self.profile["dsu_tool_sha256"],
                "The stock native DSU installer differs from the tested implementation. Permanent install is a separate beta path.")
        folder = self.start_journal("dsu_trial", props, variant)
        boot_id = adb.shell(self.serial, "cat /proc/sys/kernel/random/boot_id").strip()
        # Preserve evidence that the underlying firmware is unchanged during staging.
        names = ("super", "boot" + props["slot"], "dtbo" + props["slot"], "vbmeta" + props["slot"])
        baseline = {name: checked_shell(self.serial, "sha256sum /dev/block/by-name/" + name, timeout=600).split()[0] for name in names}
        status = status_lines(checked_shell(self.serial, "gsi_tool status"))
        if status == ("installed", "disabled"):
            require(checked_shell(self.serial, f"cat {DSU_ROOT}/install_status") == "disabled", "Existing guest has an armed boot marker.")
            try:
                self.dsu_layout()
            except (RuntimeError, ValueError):
                self.ask("Replace existing DSU guest?", "The installed disabled guest differs from the pinned image. Removing it will erase that guest's separate data. Continue?")
                checked_shell(self.serial, "gsi_tool wipe")
                status = status_lines(checked_shell(self.serial, "gsi_tool status"))
        if status == ("normal",):
            check_empty_dsu(self.serial, self.profile["image"]["bytes"])
            image = prepare_image(self.bundle, self.cache, self.profile, self.log, local)
            self.checkpoint("dsu_staging")
            self.log("Staging the temporary Android 14 system and separate 8 GiB guest data...")
            try:
                stream_install(self.serial, image, folder / "native-dsu.log", expected_size=self.profile["image"]["bytes"], progress=self.log)
            except Exception:
                if adb_states().get(self.serial) == "device":
                    try:
                        checked_shell(self.serial, "gsi_tool disable")
                    except Exception as cleanup:
                        self.log(f"DSU disable after staging failure could not be verified: {cleanup}")
                raise
        require(status_lines(checked_shell(self.serial, "gsi_tool status")) == ("installed", "disabled") and
                checked_shell(self.serial, f"cat {DSU_ROOT}/install_status") == "disabled", "DSU is not confirmed staged and disabled.")
        layout = self.dsu_layout()
        for name, expected in baseline.items():
            require(checked_shell(self.serial, "sha256sum /dev/block/by-name/" + name, timeout=600).split()[0] == expected,
                    "Original firmware changed during DSU staging.")
        require(adb.shell(self.serial, "cat /proc/sys/kernel/random/boot_id").strip() == boot_id,
                "Android rebooted during DSU preparation.")
        self.checkpoint("dsu_staged_and_verified", baseline=baseline, native_metadata_sha256=layout["metadata_sha256"])
        values = {f"{DSU_ROOT}/active": "dsu", f"{DSU_ROOT}/lp_names": ",".join(layout["partitions"])}
        self.ask("Try Android 14 for one boot?", "The temporary system and separate guest data were verified. The stock slot is preserved. "
                 "The Portal will reboot once into Android 14. A normal reboot should return to stock; some failed trials required user assistance. Continue?")
        self.recheck_battery()
        created = []
        try:
            checked_shell(self.serial, f"test ! -e {DSU_ROOT}/booted && test ! -L {DSU_ROOT}/booted && test ! -e {DSU_ROOT}/dsu/metadata_encryption_dir")
            for path, value in values.items():
                q = shlex.quote(path)
                checked_shell(self.serial, f"test ! -L {q}")
                state = checked_shell(self.serial, f"if test -e {q}; then base64 {q}; else echo ABSENT; fi")
                if state == "ABSENT":
                    checked_shell(self.serial, f"(umask 022; set -C; printf '%s' {shlex.quote(value)} > {q})")
                    created.append(path)
                    self.checkpoint("creating_dsu_descriptors", descriptors=values, created_descriptors=created)
                    checked_shell(self.serial, f"restorecon {q}")
                require(base64.b64decode(checked_shell(self.serial, f"base64 {q}")) == value.encode(), "Unexpected DSU descriptor content.")
                label = checked_shell(self.serial, f"ls -lZ {q}")
                require(label.startswith("-rw-r--r--") and "u:object_r:gsi_metadata_file:s0" in label, "Unexpected DSU descriptor permissions or context.")
            self.checkpoint("dsu_descriptors_ready", descriptors=values, created_descriptors=created)
            checked_shell(self.serial, "gsi_tool enable --single-boot")
            require(checked_shell(self.serial, f"cat {DSU_ROOT}/install_status") == "0" and
                    checked_shell(self.serial, f"cat {DSU_ROOT}/one_shot_boot") == "1", "Native one-shot boot was not verified.")
        except Exception:
            checked_shell(self.serial, "gsi_tool disable")
            for path in created:
                checked_shell(self.serial, f"rm {shlex.quote(path)}")
            raise
        self.checkpoint("dsu_reboot_requested")
        self.transport.run("adb", ["-s", self.serial, "reboot"])
        self.first_boot_prompt()
        self.transport.wait_android(self.serial, 240, boot_id)
        if self.finish(options, expected_dsu=True):
            self.checkpoint("dsu_guest_verified")
            self.log("Try Android 14 completed. Use Return to stock when ready.")

    def return_stock(self):
        self.transport.start()
        self.serial = self.transport.only_android()
        matching = []
        for path in self.backup_root.glob("*/run.json"):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("action") == "dsu_trial" and record.get("serial") == self.serial and record.get("descriptors"):
                matching.append((path, record))
        prior = None
        if matching:
            self.journal, prior = max(matching, key=lambda pair: pair[0].parent.name)
        if adb.shell(self.serial, "getprop ro.build.version.release").strip() == "14":
            self.require_crdroid(True)
            self.ask("Return to original Android?", "Reboot this one-shot guest to return to stock Android 10. The staged guest remains available.")
            previous_boot_id = adb.shell(self.serial, "cat /proc/sys/kernel/random/boot_id").strip()
            self.transport.run("adb", ["-s", self.serial, "reboot"])
            time.sleep(5)
            self.transport.wait_android(self.serial, 180, previous_boot_id)
        require(adb.shell(self.serial, "getprop ro.build.version.release; getprop ro.gsid.image_running").splitlines() == ["10", "0"],
                "Original Android return could not be verified.")
        self.root_access()
        require(status_lines(checked_shell(self.serial, "gsi_tool status")) == ("installed", "disabled"), "Guest is not disabled after stock return.")
        if prior:
            require(adb.shell(self.serial, "getprop ro.build.fingerprint; getprop ro.boot.slot_suffix").splitlines() ==
                    [prior["properties"]["fingerprint"], prior["properties"]["slot"]], "Original stock identity differs from the trial checkpoint.")
            for name, expected in prior["baseline"].items():
                require(name in ("super", "boot" + prior["properties"]["slot"], "dtbo" + prior["properties"]["slot"], "vbmeta" + prior["properties"]["slot"]), "Unexpected recorded trial partition.")
                require(checked_shell(self.serial, "sha256sum /dev/block/by-name/" + name, timeout=600).split()[0] == expected,
                        "Stock partition hash differs from the trial checkpoint.")
            for path in prior["created_descriptors"]:
                require(path in (DSU_ROOT + "/active", DSU_ROOT + "/lp_names"), "Unexpected recorded descriptor path.")
                q = shlex.quote(path)
                encoded = checked_shell(self.serial, f"if test -f {q} && test ! -L {q}; then base64 {q}; fi")
                if encoded:
                    require(base64.b64decode(encoded).decode() == prior["descriptors"][path], "Descriptor differs from the created file.")
                    checked_shell(self.serial, f"rm {q}")
            self.checkpoint("stock_return_verified")
        else:
            self.log("No matching trial checkpoint. Verified stock boot and disabled guest; descriptor files were preserved.")
        self.log("Verified Android 10 returned with the guest disabled.")

    def restore(self, folder):
        self.check_payload()
        folder = Path(folder)
        manifest = json.loads((folder / "stock-backup.json").read_text(encoding="utf-8"))
        require(manifest["status"] == "verified" and manifest["slot"] in ("_a", "_b"), "Expected a verified beta stock backup.")
        self.serial = manifest["serial"]
        require(re.fullmatch(r"[A-Za-z0-9._-]+", self.serial), "Invalid saved serial.")
        slot = manifest["slot"]
        for name in ("system" + slot, "vbmeta" + slot):
            require(manifest["files"][name]["filename"] == name + ".img", "Unexpected backup file name.")
            verify(folder / (name + ".img"), manifest["files"][name])
        with (folder / ("vbmeta" + slot + ".img")).open("rb") as source:
            require(source.read(4) == b"AVB0", "The saved stock vbmeta header is invalid.")
        self.transport.start()
        fast = self.transport.fast_devices()
        if fast:
            require(fast == [self.serial], "Connected fastboot Portal differs from the backup.")
        else:
            require(self.transport.only_android() == self.serial, "Connected Android Portal differs from the backup.")
        self.ask("Experimental stock restore", "Restore this Portal's original active system and vbmeta, then erase internal data. "
                 "This recovery procedure is experimental and has not been end-to-end tested on hardware. "
                 "Only continue if this is the backup from this exact Portal and your personal files are backed up.")
        self.start_journal("stock_restore", {"slot": slot, "fingerprint": manifest["fingerprint"]}, "backup")
        self.checkpoint("restore_confirmed", backup_path=str(folder))
        self.enter_fastbootd(slot, from_android=not fast, expected_product=manifest.get("device", "kona"))
        limit = self.flash_guard(manifest)
        self.checkpoint("restore_system_requested")
        self.transport.fast(self.serial, "-S", limit, "flash", "system" + slot, folder / ("system" + slot + ".img"), timeout=900)
        self.flash_guard(manifest, manifest["layout"]["system_bytes"])
        self.checkpoint("restore_vbmeta_requested")
        self.transport.fast(self.serial, "flash", "vbmeta" + slot, folder / ("vbmeta" + slot + ".img"))
        self.flash_guard(manifest, manifest["layout"]["system_bytes"])
        self.checkpoint("restore_reset_requested")
        self.transport.fast(self.serial, "-w", timeout=300)
        self.checkpoint("restore_reboot_requested")
        self.transport.fast(self.serial, "reboot")
        self.ask("Stock system first boot", "Wait for Android 10, complete any setup, enable USB debugging and authorize this PC, then continue.")
        self.transport.wait_android(self.serial, 240)
        require(adb.shell(self.serial, "getprop ro.build.fingerprint; getprop ro.boot.slot_suffix").splitlines() ==
                [manifest["fingerprint"], slot], "Stock firmware identity could not be verified.")
        self.checkpoint("stock_restored")
        self.log("Original Android firmware and slot verified after logical restore.")

    def registration_id(self):
        self.transport.start()
        self.serial = self.transport.only_android()
        self.require_crdroid()
        self.root_access()
        sql = "SELECT value FROM main WHERE name='android_id';"
        value = checked_shell(self.serial, "sqlite3 -readonly /data/user/0/com.google.android.gsf/databases/gservices.db " + shlex.quote(sql))
        require(re.fullmatch(r"[0-9]{1,20}", value) and int(value) != 0, "Google Services Framework ID is not yet available. Connect Wi-Fi and open Play Store first.")
        return value
