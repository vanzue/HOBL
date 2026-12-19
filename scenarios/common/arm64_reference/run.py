"""Build the native reference outside the timed interval, then archive all samples."""
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile


def build(src, work):
    if platform.machine().lower() not in ("arm64", "aarch64"):
        raise RuntimeError("native ARM64 host required")
    if sys.platform == "darwin":
        cc = subprocess.check_output(["xcrun", "--find", "clang"], text=True).strip()
        exe = work / "reference"
        subprocess.run([cc, "-arch", "arm64", "-O2", "-Wall", "-Werror", str(src / "reference.c"),
                        str(src / "kernels.S"), "-o", str(exe)], check=True)
    elif os.name == "nt":
        where = shutil.which("vswhere") or (Path(os.environ["ProgramFiles(x86)"]) /
                                            "Microsoft Visual Studio/Installer/vswhere.exe")
        vs = subprocess.check_output([where, "-latest", "-products", "*", "-requires",
                                     "Microsoft.VisualStudio.Component.VC.Tools.ARM64",
                                     "-property", "installationPath"], text=True).strip()
        if not vs:
            raise RuntimeError("missing ARM64 MSVC tools")
        dev = Path(vs) / "Common7/Tools/VsDevCmd.bat"
        clang = Path(vs) / "VC/Tools/Llvm/ARM64/bin/clang.exe"
        if not clang.is_file():
            clang = Path(shutil.which("clang") or (Path(vs) / "VC/Tools/Llvm/x64/bin/clang.exe"))
        if not dev.is_file() or not clang.is_file():
            raise RuntimeError("missing VsDevCmd or clang")
        exe = work / "reference.exe"
        cmd = f'call "{dev}" -arch=arm64 >nul && "{clang}" -target aarch64-pc-windows-msvc -O2 -Wall -Werror "{src / "reference.c"}" "{src / "kernels.S"}" -o "{exe}"'
        env = dict(os.environ, PATH=str(Path(where).parent) + os.pathsep + os.environ["PATH"])
        subprocess.run(f'"{os.environ["COMSPEC"]}" /d /s /c "{cmd}"', cwd=work, env=env, check=True)
    else:
        raise RuntimeError("Windows or macOS required")
    return exe


def samples(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        data = list(csv.DictReader(stream))
    expected = {"independent": 12000000000, "dependent": 12000000000, "chase4KiB": 1073742081,
                "chase128MiB": 67109121}
    if len(data) != 36:
        raise ValueError("incomplete sample set")
    result = {}
    for k, ops in expected.items():
        rows = [r for r in data if r["kernel"] == k]
        if [int(r["round"]) for r in rows] != list(range(9)):
            raise ValueError(f"{k}: invalid rounds")
        identity = {(int(r["operations"]), int(r["checksum"]), bytes.fromhex(r["machine_code"])) for r in rows}
        if len(identity) != 1 or next(iter(identity))[0] != ops or not next(iter(identity))[2]:
            raise ValueError(f"{k}: inconsistent work")
        for r in rows:
            if not all(float(r[col]) > 0 for col in ("cpu_s", "wall_s")):
                raise ValueError(f"{k}: invalid timer")
        result[k] = (identity.pop(), [float(r["cpu_s"]) * 1e9 / ops for r in rows[1:]])
    return result


def compare(win, mac):
    wm, mm = (json.loads(p.with_name("machine.json").read_text()) for p in (win, mac))
    if (wm["os"], mm["os"]) != ("Windows", "Darwin") or wm["sources"] != mm["sources"]:
        raise ValueError("require Windows and macOS results from the same reference version")
    w, m = samples(win), samples(mac)
    result = {}
    for k in w:
        if w[k][0] != m[k][0]:
            raise ValueError(f"{k}: different bytes, work count or output; refusing comparison")
        a, b = w[k][1], m[k][1]
        result[k] = dict(win_median_ns=statistics.median(a), mac_median_ns=statistics.median(b),
                         ratio=statistics.median(a)/statistics.median(b),
                         observed_extremes=[min(a)/max(b), max(a)/min(b)])
    return result


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "compare":
        print(json.dumps(compare(Path(sys.argv[2]), Path(sys.argv[3])), indent=2))
    elif len(sys.argv) == 2:
        src = Path(__file__).resolve().parent
        out = Path(sys.argv[1]).resolve() / "arm64-reference"
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as d:
            work = Path(d)
            exe = build(src, work)
            with (work / "samples.csv").open("wb") as stream:
                subprocess.run([exe], stdout=stream, check=True)
            samples(work / "samples.csv")
            os.replace(work / "samples.csv", out / "samples.csv")
        (out / "machine.json").write_text(json.dumps(dict(os=platform.system(), system=platform.platform(), host=platform.node(),
            sources={f: hashlib.sha256((src / f).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for f in
                     ("reference.c", "kernels.S", "run.py")}), indent=2))
    else:
        sys.exit("run.py OUTPUT_DIR | run.py compare WINDOWS.csv MAC.csv")
