"""Build and sign the offline Portal Hardware Test APK using the local Android SDK."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import zipfile


def build(sdk, java):
    source = Path(__file__).resolve().parent
    output = source.parent / "artifacts" / "hardware-test"
    classes = output / "classes"
    classes.mkdir(parents=True, exist_ok=True)
    tools = sdk / "build-tools" / "36.0.0"
    android = output / "android-36.jar"
    platform = sdk / "platforms" / "android-36" / "android.jar"
    if not android.exists() or android.stat().st_mtime_ns != platform.stat().st_mtime_ns:
        shutil.copy2(platform, android)
    env = dict(os.environ, JAVA_HOME=str(java),
               PATH=str(java / "bin") + os.pathsep + os.environ["PATH"])

    def run(*args):
        subprocess.run([str(arg) for arg in args], cwd=output, env=env, check=True)

    unsigned = output / "unsigned.apk"
    aligned = output / "aligned.apk"
    apk = output / "PortalHardwareTest.apk"
    key = output / "local-test-signing.p12"
    run(tools / "aapt2.exe", "link", "-I", android, "--manifest",
        source / "AndroidManifest.xml", "-o", unsigned)
    run(java / "bin" / "javac.exe", "--release", "11", "-encoding", "UTF-8",
        "-classpath", android, "-d", classes, source / "HardwareTestActivity.java")
    run(tools / "d8.bat", "--lib", android, "--min-api", "29", "--output", output,
        *sorted((classes / "dev" / "portalgsi" / "hardwaretest").glob("*.class")))
    with zipfile.ZipFile(unsigned, "a", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(output / "classes.dex", "classes.dex")
    run(tools / "zipalign.exe", "-f", "4", unsigned, aligned)
    if not key.exists():
        run(java / "bin" / "keytool.exe", "-genkeypair", "-keystore", key,
            "-storetype", "PKCS12", "-storepass", "android", "-alias", "portal-test",
            "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
            "-dname", "CN=Portal Hardware Test")
    run(tools / "apksigner.bat", "sign", "--ks", key, "--ks-pass", "pass:android",
        "--out", apk, aligned)
    run(tools / "apksigner.bat", "verify", "--verbose", apk)
    print(apk)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, default=(
        Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk"))
    parser.add_argument("--java", type=Path, default=Path(
        r"C:\Program Files\Android\Android Studio\jbr"))
    args = parser.parse_args()
    build(args.sdk.resolve(), args.java.resolve())
