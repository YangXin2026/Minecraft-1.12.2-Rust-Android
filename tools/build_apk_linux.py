#!/usr/bin/env python3
"""Build and sign the Minecraft 1.12.2 Rust Android APK on Linux.

Same pipeline as tools/build_apk.py, but the Android SDK tools are the POSIX
binaries shipped in build-tools/<ver>/ (aapt2, zipalign) and apksigner is run
through `java -jar lib/apksigner.jar`. Run from the repository root:
    python3 tools/build_apk_linux.py
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
STAGE = DIST / "stage"
ASSETS_STAGE = STAGE / "mcassets"
LIST_FILE = STAGE / "mcassets.list"

LIB_NAME = "libminecraft_1_12_2_rust_vulkan.so"


def find_sdk() -> pathlib.Path:
    candidates = []
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(key)
        if value:
            candidates.append(pathlib.Path(value))
    candidates.append(pathlib.Path("/usr/local/lib/android/sdk"))
    for candidate in candidates:
        if (candidate / "build-tools").is_dir():
            return candidate
    raise SystemExit("Android SDK not found (set ANDROID_HOME)")


def build_tools_dir(sdk: pathlib.Path) -> pathlib.Path:
    dirs = [p for p in (sdk / "build-tools").iterdir() if p.is_dir()]
    if not dirs:
        raise SystemExit("no build-tools installed")
    return sorted(dirs, key=lambda p: p.name)[-1]


def tool(sdk: pathlib.Path, name: str) -> pathlib.Path:
    path = build_tools_dir(sdk) / name
    if not path.is_file():
        raise SystemExit(f"{name} not found in {build_tools_dir(sdk)}")
    return path


def platform_jar(sdk: pathlib.Path) -> pathlib.Path:
    dirs = [p for p in (sdk / "platforms").iterdir() if p.is_dir()]
    if not dirs:
        raise SystemExit("no android platforms installed")
    return sorted(dirs, key=lambda p: p.name)[-1] / "android.jar"


def run(cmd) -> None:
    print("[APK]", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True)


def stage_assets(src: pathlib.Path) -> None:
    shutil.rmtree(ASSETS_STAGE, ignore_errors=True)
    ASSETS_STAGE.mkdir(parents=True)
    entries = []
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(src).as_posix()
        # aapt2 drops dotfiles from APK assets; keep the manifest consistent.
        if any(part.startswith(".") for part in rel.split("/")):
            continue
        target = ASSETS_STAGE / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        entries.append(rel)
    LIST_FILE.write_text("\n".join(entries) + "\n", encoding="utf-8")
    print(f"[APK] staged {len(entries)} asset files", flush=True)


def find_libcpp_shared(sdk: pathlib.Path) -> pathlib.Path | None:
    ndk_dir = sdk / "ndk"
    if not ndk_dir.is_dir():
        return None
    candidates = sorted(
        list(ndk_dir.glob("*/sources/cxx-stl/llvm-libc++/libs/arm64-v8a/libc++_shared.so"))
        + list(ndk_dir.glob(
            "*/toolchains/llvm/prebuilt/*/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so"
        ))
    )
    return candidates[-1] if candidates else None


def add_native_libs(sdk: pathlib.Path, apk: pathlib.Path) -> None:
    so_src = ROOT / "target" / "android" / "arm64-v8a" / LIB_NAME
    if not so_src.is_file():
        raise SystemExit(f"native lib not built at {so_src}; run cargo ndk first")
    with zipfile.ZipFile(apk, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.write(so_src, f"lib/arm64-v8a/{LIB_NAME}")
    print(f"[APK] added native lib ({so_src.stat().st_size // 1024} KiB)", flush=True)

    # oboe (AAudio via cpal) links the shared C++ runtime; without this the
    # game .so fails to dlopen with "cannot locate symbol __cxa_pure_virtual".
    libcpp = find_libcpp_shared(sdk)
    if libcpp is not None:
        with zipfile.ZipFile(apk, "a", zipfile.ZIP_DEFLATED) as archive:
            archive.write(libcpp, "lib/arm64-v8a/libc++_shared.so")
        print(f"[APK] added libc++_shared.so ({libcpp.stat().st_size // 1024} KiB)", flush=True)
    else:
        print("[APK] warning: libc++_shared.so not found in the Android NDK", flush=True)


def debug_keystore() -> pathlib.Path:
    standard = pathlib.Path.home() / ".android" / "debug.keystore"
    if standard.is_file():
        return standard
    keystore = DIST / "debug.keystore"
    if keystore.is_file():
        return keystore
    keytool = shutil.which("keytool")
    if keytool is None:
        raise SystemExit("keytool not found; install a JDK or add it to PATH")
    run([keytool, "-genkeypair", "-v", "-keystore", keystore, "-alias", "androiddebugkey",
         "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
         "-storepass", "android", "-keypass", "android",
         "-dname", "CN=Android Debug,O=Android,C=US"])
    return keystore


def main() -> None:
    assets_src = ROOT / "runtime" / "assets"
    if not (assets_src / "minecraft").is_dir():
        raise SystemExit("runtime/assets not imported yet")

    sdk = find_sdk()
    aapt2 = tool(sdk, "aapt2")
    zipalign = tool(sdk, "zipalign")
    apksigner_jar = build_tools_dir(sdk) / "lib" / "apksigner.jar"
    if not apksigner_jar.is_file():
        raise SystemExit(f"apksigner.jar not found at {apksigner_jar}")
    android_jar = platform_jar(sdk)

    DIST.mkdir(exist_ok=True)
    stage_assets(assets_src)

    unaligned = DIST / "base.unaligned.apk"
    link_args = [aapt2, "link", "-o", unaligned, "-I", android_jar,
                 "--manifest", ROOT / "AndroidManifest.xml",
                 "--min-sdk-version", "31", "--target-sdk-version", "34",
                 "--version-code", "1", "--version-name", "0.1", "-A", STAGE]
    res_dir = ROOT / "res"
    if res_dir.is_dir():
        compiled_res = DIST / "res.zip"
        run([aapt2, "compile", "--dir", res_dir, "-o", compiled_res])
        link_args += ["-R", compiled_res]
    run(link_args)

    add_native_libs(sdk, unaligned)

    aligned = DIST / "base.aligned.apk"
    run([zipalign, "-f", "4", unaligned, aligned])

    keystore = debug_keystore()

    final = DIST / "Minecraft112Rust.apk"
    run(["java", "-jar", apksigner_jar, "sign", "--ks", keystore,
         "--ks-pass", "pass:android", "--out", final, aligned])
    print(f"[APK] done: {final} ({final.stat().st_size // (1024 * 1024)} MiB)", flush=True)


if __name__ == "__main__":
    main()
