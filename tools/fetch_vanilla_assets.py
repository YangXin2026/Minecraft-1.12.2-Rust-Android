#!/usr/bin/env python3
"""Fetch vanilla Minecraft Java 1.12.2 assets straight from Mojang's public CDN.

Produces runtime/assets/minecraft/{blockstates,models,textures,lang,font,sounds,...}
which is exactly the layout tools/build_apk.py expects.

Two sources are merged:
  1. the client jar  -> assets/minecraft/{blockstates,models,textures,lang,font,...}
  2. the asset index -> minecraft/{sounds,textures,...} (everything the jar lacks)

Nothing is taken from third-party mirrors; both URLs are the official
Mojang/piston-data endpoints that every legitimate launcher uses.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import pathlib
import sys
import tempfile
import urllib.request
import zipfile

MANIFEST_URL = "https://launchermeta.mojang.com/mc/game/version_manifest_v2.json"
RESOURCE_BASE = "https://resources.download.minecraft.net"
UA = "mc112-rust-ci/1.0 (+https://github.com)"


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_file(url: str, dest: pathlib.Path, attempts: int = 3) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 0:
        return 0
    last = None
    for _ in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read()
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(data)
            tmp.replace(dest)
            return len(data)
        except Exception as exc:  # noqa: BLE001 - retry on any transport error
            last = exc
    raise RuntimeError(f"failed to download {url}: {last}")


def resolve_version(version: str) -> dict:
    manifest = fetch_json(MANIFEST_URL)
    for entry in manifest.get("versions", []):
        if entry.get("id") == version:
            return fetch_json(entry["url"])
    raise SystemExit(f"version {version} not found in Mojang manifest")


def extract_jar_assets(jar: pathlib.Path, out: pathlib.Path) -> int:
    count = 0
    with zipfile.ZipFile(jar) as archive:
        for info in archive.infolist():
            name = info.filename
            if info.is_dir() or not name.startswith("assets/minecraft/"):
                continue
            rel = name[len("assets/"):]
            target = out / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, open(target, "wb") as dst:
                dst.write(src.read())
            count += 1
    return count


def download_index_objects(index: dict, out: pathlib.Path, workers: int = 16) -> int:
    objects = index.get("objects", {})
    jobs = [
        (key, meta["hash"])
        for key, meta in objects.items()
        if key.startswith("minecraft/")
    ]

    def work(item):
        key, digest = item
        target = out / key
        return fetch_file(f"{RESOURCE_BASE}/{digest[:2]}/{digest}", target)

    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, job): job[0] for job in jobs}
        for fut in concurrent.futures.as_completed(futures):
            fut.result()
            done += 1
            if done % 200 == 0:
                print(f"[assets] {done}/{len(jobs)}", flush=True)
    return len(jobs)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="runtime/assets")
    parser.add_argument("--version", default="1.12.2")
    args = parser.parse_args()

    out = pathlib.Path(args.out)
    meta = resolve_version(args.version)
    print(f"[assets] version json: {meta.get('id')} (protocol {meta.get('protocolVersion')})")

    with tempfile.TemporaryDirectory() as tmp:
        jar = pathlib.Path(tmp) / "client.jar"
        size = fetch_file(meta["downloads"]["client"]["url"], jar)
        print(f"[assets] client.jar {size // (1024 * 1024)} MiB")
        jar_count = extract_jar_assets(jar, out)
        print(f"[assets] extracted {jar_count} files from jar")

    index = fetch_json(meta["assetIndex"]["url"])
    index_count = download_index_objects(index, out)
    print(f"[assets] processed {index_count} index objects")

    total = sum(1 for p in out.rglob("*") if p.is_file())
    print(f"[assets] done: {total} files under {out.resolve()}")
    for required in ("blockstates", "models", "textures", "lang"):
        path = out / "minecraft" / required
        if not path.is_dir():
            print(f"[assets] ERROR missing {required}", file=sys.stderr)
            raise SystemExit(1)


if __name__ == "__main__":
    main()
