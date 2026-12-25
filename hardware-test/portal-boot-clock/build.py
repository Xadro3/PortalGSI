"""Create a reproducible Magisk app / CLI module archive."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED


def build():
    root = Path(__file__).resolve().parent
    target = root.parents[1] / "artifacts/releases/PortalBootClock-0.1-test.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(target, "w") as archive:
        for name in ("module.prop", "customize.sh", "clock.sh", "service.sh"):
            data = (root / name).read_text(encoding="utf-8").rstrip() + "\n"
            entry = ZipInfo(name, (2026, 12, 25, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100755 if name == "service.sh" else 0o100644) << 16
            archive.writestr(entry, data.encode(), compress_type=ZIP_DEFLATED)
    print(target.name, sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    build()
