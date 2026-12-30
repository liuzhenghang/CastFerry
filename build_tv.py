"""Build a local debug APK with the Android SDK, without Gradle."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    sdk = os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT")
    if not sdk:
        raise SystemExit("Set ANDROID_HOME to the Android SDK directory.")
    tools = Path(sdk).resolve() / "build-tools" / "34.0.0"
    jar = Path(sdk).resolve() / "platforms/android-30/android.jar"
    if not jar.is_file() or not tools.is_dir():
        raise SystemExit("Install platforms;android-30 and build-tools;34.0.0.")
    for cmd in ("javac", "keytool", "java"):
        if not shutil.which(cmd):
            raise SystemExit(f"Missing {cmd}. Put a JDK on PATH.")

    def tool(name):
        return str(
            tools
            / (
                name + (".bat" if name in ("d8", "apksigner") else ".exe")
                if os.name == "nt"
                else name
            )
        )

    # This is a local development key only. Never distribute it.
    key = Path.home() / ".android/castferry-debug.keystore"
    key.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, CASTFERRY_DEBUG_PASS="android")
    if not key.exists():
        subprocess.run(
            [
                "keytool",
                "-genkeypair",
                "-keystore",
                key,
                "-storepass:env",
                "CASTFERRY_DEBUG_PASS",
                "-alias",
                "androiddebugkey",
                "-keyalg",
                "RSA",
                "-keysize",
                "2048",
                "-validity",
                "10000",
                "-dname",
                "CN=CastFerry Debug",
            ],
            check=True,
            env=env,
        )

    with tempfile.TemporaryDirectory(prefix="castferry-") as tmp:

        def run(*args):
            subprocess.run(args, cwd=tmp, env=env, check=True)

        for filename in ("AndroidManifest.xml", "CastFerryActivity.java"):
            shutil.copy2(ROOT / filename, tmp)
        shutil.copytree(ROOT / "res", Path(tmp) / "res")
        run(
            tool("aapt"),
            "package",
            "-f",
            "-M",
            "AndroidManifest.xml",
            "-I",
            jar,
            "-S",
            "res",
            "-F",
            "raw.apk",
        )
        run(
            "javac",
            "-encoding",
            "UTF-8",
            "-source",
            "8",
            "-target",
            "8",
            "-classpath",
            jar,
            "CastFerryActivity.java",
        )
        run(
            tool("d8"),
            "--lib",
            jar,
            "--min-api",
            "26",
            *(p.name for p in Path(tmp).glob("*.class")),
        )
        run(tool("aapt"), "add", "raw.apk", "classes.dex")
        run(tool("zipalign"), "4", "raw.apk", "aligned.apk")
        run(
            tool("apksigner"),
            "sign",
            "--ks",
            key,
            "--ks-key-alias",
            "androiddebugkey",
            "--ks-pass",
            "env:CASTFERRY_DEBUG_PASS",
            "--out",
            "CastFerry.apk",
            "aligned.apk",
        )
        run(tool("apksigner"), "verify", "CastFerry.apk")
        shutil.copy2(Path(tmp) / "CastFerry.apk", ROOT / "CastFerry.apk")
    print("Created CastFerry.apk (debug)")


if __name__ == "__main__":
    main()
