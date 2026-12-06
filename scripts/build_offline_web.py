"""Build the existing UI, exact product source and local API into an offline web bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
BUILTIN_PACKAGES = ("numpy", "scipy", "pyyaml", "micropip", "cryptography")


def copy_runtime(distribution, target):
    lock = json.loads((distribution / "pyodide-lock.json").read_text(encoding="utf-8"))
    packages = lock["packages"]
    needed = set()

    def add(name):
        key = name.lower().replace("_", "-")
        if key in needed:
            return
        needed.add(key)
        for dependency in packages[key].get("depends", []):
            add(dependency)

    for name in BUILTIN_PACKAGES:
        add(name)
    target.mkdir()
    for path in distribution.iterdir():
        if path.is_file() and path.suffix not in {".whl", ".gz", ".bz2", ".map", ".tar"}:
            shutil.copy2(path, target / path.name)
    for name in sorted(needed):
        filename = packages[name]["file_name"]
        shutil.copy2(distribution / filename, target / filename)


def archive_product(output):
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for directory in ("src/horticalc", "api", "data", "recipes"):
            for path in sorted((ROOT / directory).rglob("*")):
                if path.is_file() and path.suffix in {".py", ".json", ".yml", ".csv"}:
                    archive.write(path, path.relative_to(ROOT).as_posix())
        for name in ("frontend/index.html", "frontend/preferences.json", "LICENSE"):
            archive.write(ROOT / name, name)
        for path in sorted((ROOT / "licenses").glob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(ROOT).as_posix())


def build(distribution, wheelhouse, output):
    if output.exists():
        raise ValueError(f"Output directory already exists: {output}")
    shutil.copytree(ROOT / "frontend", output)
    copy_runtime(distribution, output / "pyodide")
    wheels = output / "wheels"
    wheels.mkdir()
    for path in sorted(wheelhouse.glob("*.whl")):
        shutil.copy2(path, wheels / path.name)
    wheel_names = sorted(path.name for path in wheels.iterdir())
    if not any(name.startswith("pydantic_core-") and "wasm32" in name for name in wheel_names):
        raise ValueError("Missing WebAssembly Pydantic core wheel")
    (output / "runtime-wheels.json").write_text(json.dumps(wheel_names), encoding="utf-8")
    archive_product(output / "product.zip")
    shutil.copy2(ROOT / "assets/horticalc.ico", output / "favicon.ico")
    shutil.copy2(ROOT / "assets/horticalc.svg", output / "horticalc.svg")
    for size in (192, 512):
        subprocess.run(
            [
                "rsvg-convert",
                "-w",
                str(size),
                "-h",
                str(size),
                "-o",
                str(output / f"icon-{size}.png"),
                str(output / "horticalc.svg"),
            ],
            check=True,
        )
    shutil.copy2(ROOT / "LICENSE", output / "LICENSE")
    html = output / "index.html"
    markup = html.read_text(encoding="utf-8")
    csp = (
        "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self' https://earth-search.aws.element84.com https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com https://planetarycomputer.microsoft.com https://maps.isric.org https://titiler.terrascope.be https://api.explorer.eopf.copernicus.eu; worker-src 'self' blob:; object-src 'none'; base-uri 'none'"
    )
    markup = markup.replace(
        "<head>",
        '<head>\n    <meta name="horticalc-runtime" content="local" />\n'
        f'    <meta http-equiv="Content-Security-Policy" content="{csp}" />\n'
        '    <link rel="manifest" href="manifest.webmanifest" />\n'
        '    <link rel="apple-touch-icon" href="icon-192.png" />\n'
        '    <meta name="theme-color" content="#e9edf7" />',
        1,
    )
    html.write_text(markup, encoding="utf-8")
    manifest = {
        "id": "./",
        "name": "Agrinest NutriLab",
        "short_name": "NutriLab",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "background_color": "#f1f5fc",
        "theme_color": "#e9edf7",
        "icons": [{"src": f"icon-{size}.png", "sizes": f"{size}x{size}", "type": "image/png"} for size in (192, 512)],
    }
    (output / "manifest.webmanifest").write_text(json.dumps(manifest), encoding="utf-8")
    hashes = {
        path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(output.rglob("*"))
        if path.is_file()
    }
    (output / "bundle-integrity.json").write_text(json.dumps(hashes, sort_keys=True), encoding="utf-8")
    names = [*hashes, "bundle-integrity.json"]
    cache = "horticalc-" + hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()[:20]
    sw = (ROOT / "scripts/offline_service_worker.js").read_text(encoding="utf-8")
    (output / "offline-sw.js").write_text(
        f"const CACHE = {json.dumps(cache)};\nconst ASSETS = {json.dumps(names)};\n" + sw, encoding="utf-8"
    )
    size = sum(path.stat().st_size for path in output.rglob("*") if path.is_file())
    print("P0_WEB_BUNDLE", json.dumps({"cache": cache, "files": len(names), "bytes": size}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distribution", type=Path, required=True)
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.distribution.resolve(), args.wheelhouse.resolve(), args.output.resolve())
