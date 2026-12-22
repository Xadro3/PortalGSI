"""Rebuild the Windows executable with a verified release payload."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

from beta_installer.assets import digest, verify


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "artifacts/beta-build"


def build(payload_source):
    profile_file = ROOT / "profile.json"
    profile = json.loads(profile_file.read_text(encoding="utf-8"))
    dist = ROOT / "artifacts/releases" / ("PortalGSI-" + profile["version"])
    build_files = [
        (Path("payload") / record["filename"], record)
        for record in [*profile["modules"], profile["diagnostic"], profile["delta"]]
    ]
    build_files.extend((Path("platform-tools") / record["filename"], record)
                       for record in profile["tools"])
    for relative, record in build_files:
        verify(payload_source / relative, record)
    for relative, _ in build_files:
        target = dist / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        original = payload_source / relative
        if original.resolve() != target.resolve():
            shutil.copy2(original, target)
    shutil.copy2(profile_file, dist / "profile.json")
    shutil.copy2(ROOT / "beta_installer/README.md", dist / "START HERE.md")
    BUILD.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
         "--windowed", "--name", "PortalGSI", "--paths", str(ROOT), "--distpath",
         str(dist), "--workpath", str(BUILD / "pyinstaller"), "--specpath", str(BUILD),
         str(ROOT / "beta_installer/app.py")],
        cwd=ROOT, check=True,
        env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(BUILD / "pyinstaller-cache")),
    )
    archive_path = dist.parent / (dist.name + ".zip")
    files = [Path("PortalGSI.exe"), Path("START HERE.md"), Path("profile.json")]
    files.extend(relative for relative, _ in build_files)
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=5) as archive:
        for relative in sorted(files):
            archive.write(dist / relative, dist.name + "/" + relative.as_posix())
    print(archive_path, digest(archive_path))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload-source", type=Path, required=True,
                        help="Directory containing the extracted original beta")
    build(parser.parse_args().payload_source.resolve())
