"""Builds the package the owner installs, from a COMMIT (never from loose files).

    python tools/build_release.py <output folder> [--wheels <folder>] [--commit <name>]

Writes into <output folder>: Meowth_v<version>.zip (the code folder, plus the window's two wheels when given),
Install_Meowth.bat, Rollback_Meowth.bat and MANIFEST.json (path, size and SHA-256 of every file in the zip).
It installs nothing.
"""
import argparse
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_tool import NOT_LISTED, file_sha256  # noqa: E402

STAMP = (2026, 1, 1, 0, 0, 0)  # one fixed time in the zip: the same commit gives the same package


def git(*args) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True).stdout


def build(out: Path, wheels: Path | None = None, commit: str = "HEAD") -> dict:
    out.mkdir(parents=True, exist_ok=True)
    source = zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", commit)))
    files = {name: source.read(name) for name in source.namelist() if not name.endswith("/")}
    init = files["meowth/__init__.py"].decode("utf-8")
    version = init.split('__version__ = "', 1)[1].split('"', 1)[0]
    listed = json.loads(files["docs/RELEASE_FILES.json"])
    wrong = [n for n, digest in listed["files"].items() if hashlib.sha256(files.get(n, b"")).hexdigest() != digest]
    if wrong or listed["version"] != version or set(listed["files"]) != set(files) - NOT_LISTED:
        raise SystemExit(f"docs/RELEASE_FILES.json does not describe this commit: {wrong[:5]}")
    pins = files["requirements-window.txt"].decode("utf-8")
    for wheel in sorted(wheels.glob("*.whl")) if wheels else []:
        if file_sha256(wheel) not in pins:
            raise SystemExit(f"{wheel.name} is not one of the pinned files")
        files[f"wheels/{wheel.name}"] = wheel.read_bytes()
    folder, target = f"Meowth_v{version}", out / f"Meowth_v{version}.zip"
    with zipfile.ZipFile(target, "w") as made:
        for name in sorted(files):
            info = zipfile.ZipInfo(f"{folder}/{name}", STAMP)
            info.compress_type = zipfile.ZIP_STORED if name.endswith(".whl") else zipfile.ZIP_DEFLATED
            made.writestr(info, files[name])
    date = git("log", "-1", "--format=%cs", commit).decode().strip()
    for name in ("Install_Meowth.bat", "Rollback_Meowth.bat"):
        text = files[f"tools/{name}.template"].decode("utf-8").replace("\r\n", "\n").replace("@VERSION@", version).replace("@DATE@", date)
        (out / name).write_bytes(text.replace("\n", "\r\n").encode("ascii"))
    manifest = {"version": version, "commit": git("rev-parse", commit).decode().strip(), "package": target.name,
                "package_sha256": file_sha256(target),
                "files": [{"path": n, "size": len(files[n]), "sha256": hashlib.sha256(files[n]).hexdigest()} for n in sorted(files)]}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    asked = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    asked.add_argument("out", type=Path)
    asked.add_argument("--wheels", type=Path)
    asked.add_argument("--commit", default="HEAD")
    a = asked.parse_args()
    done = build(a.out, a.wheels, a.commit)
    print(f"{done['package']}: {len(done['files'])} files, sha256 {done['package_sha256']}")
