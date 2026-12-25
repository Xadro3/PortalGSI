"""Exercise the actual shell policy against simulated RTC, Android and NTP."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


MODULE = Path(__file__).resolve().parent / "hardware-test/portal-boot-clock"
SH = shutil.which("sh") or "C:/Program Files/Git/usr/bin/sh.exe"


class ClockTests(unittest.TestCase):
    def run_script(self, body):
        # All setters are mocked, including alarm and the network refresh.
        script = """
PATH=/usr/bin:/bin
module=.
wall_time=1741392000
rtc_value=2600000
enabled=true
cached=null
date() { echo "$wall_time"; }
cut() { echo 273065; }
log() { echo "$*"; }
sleep() { :; }
cmd() {
    case "$2" in
        is_auto_detection_enabled) echo "$enabled" ;;
        get_network_time) echo "$cached" ;;
        force_refresh) echo refresh >> requests; cached=$fresh ;;
        set-time) wall_time=${3%???}; echo "$3" >> writes ;;
        *) exit 20 ;;
    esac
}
fresh='NetworkTimeSuggestion{mUnixEpochTime=UnixEpochTime{mElapsedRealtimeMillis=272947517, mUnixEpochTimeMillis=1798226317771}, mUncertaintyMillis=15}'
"""
        script += (MODULE / "clock.sh").read_text() + "\n"
        script += 'rtc_seconds() { echo "$rtc_value"; }\n'
        script += body + "\n"
        with tempfile.TemporaryDirectory(dir=MODULE.parent) as tmp:
            result = subprocess.run([SH, "-s"], cwd=tmp, input=script.encode(),
                                    capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            return {f.name: f.read_text().strip() for f in Path(tmp).iterdir()}

    def boot(self, setup):
        service = (MODULE / "service.sh").read_text()
        return self.run_script(setup + "\n" + service[service.index("for attempt in"):])

    def test_rtc_then_network(self):
        files = self.boot('echo "1798226000 2599900" > anchor')
        self.assertEqual(files["writes"], "1798226100000\n1798226435000")
        self.assertEqual(files["anchor"], "1798226435 2600000")
        self.assertEqual(files["requests"], "refresh")

    def test_disabled_manual_time_and_module(self):
        for reason in ("enabled=false", "touch disable", "touch remove"):
            files = self.boot('echo "1798226000 2599900" > anchor\n' + reason)
            self.assertNotIn("writes", files)
            self.assertNotIn("requests", files)

    def test_invalid_rtc_falls_back_to_saved_floor(self):
        for value in ("0", "12", "40000000"):
            files = self.boot(f'echo "1798226000 2599900" > anchor\nrtc_value={value}\nfresh=null')
            self.assertEqual(files["writes"], "1798226000000")
            self.assertEqual(len(files["requests"].splitlines()), 8)

    def test_wrong_boot_defaults_and_corrupt_state_are_rejected(self):
        for value in ("1741392000 200", "bad data", "1798226100 0001", "1798226100 100 extra"):
            files = self.boot(f'echo "{value}" > anchor\nfresh=null')
            self.assertNotIn("writes", files)

    def test_offline_never_moves_back(self):
        files = self.boot('wall_time=1798226500; echo "1798226000 2599900" > anchor; fresh=null')
        self.assertNotIn("writes", files)

    def test_cached_network_time_needs_no_refresh(self):
        files = self.boot("cached=$fresh; wall_time=1798226434")
        self.assertNotIn("writes", files)
        self.assertNotIn("requests", files)
        self.assertEqual(files["anchor"], "1798226435 2600000")

    def test_bad_future_or_stale_sample_is_ignored(self):
        for elapsed in ("999999999", "1234000", "invalid"):
            files = self.boot(f'fresh=$(echo "$fresh" | sed s/272947517/{elapsed}/)')
            self.assertNotIn("writes", files)
            self.assertNotIn("anchor", files)

    def test_network_can_correct_future_clock(self):
        files = self.boot("wall_time=1890000000")
        self.assertEqual(files["writes"], "1798226435000")
