"""Exercise a real local sdist and a fresh wheel install, without network access."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
# Independent of MANIFEST.in. Missing files must fail even if discovery would
# otherwise quietly find fewer tests or skip the packaged stock exercise.
REQUIRED = {
    "LICENSE", "MANIFEST.in", "pyproject.toml", "setup.cfg", "README.md", "README.zh-CN.md",
    "tools/build-requirements.txt", "tools/check_dist.py",
    *("causal_trace_diff/" + name + ".py" for name in ("__init__", "__main__", "cli", "compare", "trace")),
    *("tests/test_" + name + ".py" for name in ("cli", "graphs", "stateful", "validation", "distribution")),
    *("examples/" + name + ".json" for name in (
        "before", "after", "cycle", "reordered", "reversed-before", "reversed-after")),
    "tests/test_otlp.py",
    *("examples/otlp/" + name for name in (
        "README.md", "README.zh-CN.md", "project.py", "before.json", "after.json",
        "before-select.json", "after-select.json")),
    *("examples/stateful/" + name for name in (
        "README.md", "README.zh-CN.md", "replay.py", "stock_bridge.py",
        "control.json", "changed.json", "full.json", "focus.json")),
}
METADATA = {"PKG-INFO", "causal_trace_diff.egg-info/SOURCES.txt"}
CANARIES = ("examples/private.json", "examples/stateful/debug.json", "tests/test_private.py",
            "causal_trace_diff/private.py", ".env", "build/temporary.txt", ".local/scratch.json")


def verify_members(names):
    missing = (REQUIRED | {"PKG-INFO"}) - names
    extra = names - REQUIRED - METADATA
    if missing or extra:
        raise ValueError(f"sdist missing {sorted(missing)}, unexpected files {sorted(extra)}")


def unpack(archive, dest):
    """Read only expected regular members from the archive just built."""
    prefix = archive.name[:-len(".tar.gz")] + "/"
    files = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            if member.isdir():
                continue
            name = member.name[len(prefix):]
            if (not member.name.startswith(prefix) or not member.isfile()
                    or name in files or member.size > 1024 * 1024):
                raise ValueError("unexpected archive member")
            files[name] = tar.extractfile(member).read()
    verify_members(set(files))
    for name, data in files.items():
        if b"private-canary-content" in data and (name in METADATA or name == "setup.cfg"):
            raise ValueError("scratch data in metadata")
        # Setuptools rewrites setup.cfg to add egg_info settings.
        if name in REQUIRED and name != "setup.cfg" and data != (ROOT / name).read_bytes():
            raise ValueError(f"changed package file {name}")
        path = dest / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)


def run(cwd, *args, expect=0):
    proc = subprocess.run(args, cwd=cwd, timeout=90, capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": "", "PYTHONDONTWRITEBYTECODE": "1"})
    if proc.returncode != expect:
        raise RuntimeError(f"{args} exited {proc.returncode}\n{proc.stderr[-1600:]}")
    return proc


def verify(work, stateful):
    # In a checkout, also catch new tracked files accidentally left out of
    # both lists. An extracted sdist needs no Git installation.
    if (ROOT / ".git").exists():
        tracked = run(ROOT, "git", "ls-files", "-z", "--", "examples", "tests",
                      "tools", "causal_trace_diff").stdout
        omitted = set(tracked.rstrip("\0").split("\0")) - REQUIRED
        if omitted:
            raise ValueError(f"review unlisted tracked files {sorted(omitted)}")
    stage, src, dist = work / "build-src", work / "unpacked", work / "dist"
    dist.mkdir()
    for name in REQUIRED | set(CANARIES):
        target = stage / name
        target.parent.mkdir(exist_ok=True, parents=True)
        if name in REQUIRED:
            shutil.copyfile(ROOT / name, target)
        else:
            target.write_bytes(b"private-canary-content")
    python = sys.executable
    run(stage, python, "-IB", "-c",
        "import sys, setuptools.build_meta as b; b.build_sdist(sys.argv[1])", dist)
    archive, = dist.glob("*.tar.gz")
    unpack(archive, src)
    print(f"{archive.name}: {len(REQUIRED)} source files, {len(CANARIES)} scratch files excluded")
    print(run(src, python, "-BS", "-m", "unittest", "discover", "-s", "tests").stderr.strip())
    pip = ("-Im", "pip", "--isolated", "--disable-pip-version-check")
    offline = ("--no-index", "--no-cache-dir", "--no-deps")
    run(src, python, *pip, "wheel", *offline, "--no-build-isolation", "-w", dist, ".")
    wheel, = dist.glob("*.whl")
    env = work / "install"
    run(work, python, "-Im", "venv", env)
    bin_dir = env / ("Scripts" if os.name == "nt" else "bin")
    installed = bin_dir / ("python.exe" if os.name == "nt" else "python")
    run(work, installed, *pip, "install", *offline, wheel)
    print(run(work, installed, "-IB", src / "tests/test_cli.py", "--installed").stderr.strip())
    cli = bin_dir / ("causal-trace-diff.exe" if os.name == "nt" else "causal-trace-diff")
    version = run(work, cli, "--version").stdout.strip()
    stock = src / "examples/stateful"
    report = run(work, cli, stock / "control.json", stock / "changed.json", "--json", expect=1)
    if json.loads(report.stdout)["after"]["first"] != ["c4"]:
        raise ValueError("unexpected stock result")
    print(f"{version} installed from unpacked sdist, first changed event c4")
    if stateful is not None:
        result = run(work, python, "-BS", stock / "replay.py", stateful)
        print("Verified real replay against", json.loads(result.stdout)["upstream"])
    else:
        print("No --stateful checkout supplied. External replay skipped.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stateful", type=Path, help="pinned local simulator checkout")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory), args.stateful.resolve() if args.stateful else None)


if __name__ == "__main__":
    main()
