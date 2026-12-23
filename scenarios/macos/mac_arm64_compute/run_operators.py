"""Record each native block and its thread/core evidence in the same Instruments trace."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from protocol import BLOCKS, HERE, SUITES, require, verify_block, verify_smoke


def output(*args):
    return subprocess.check_output(args, text=True, timeout=60).strip()


def find_xcode():
    selected = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=15)
    candidates = [os.environ.get("DEVELOPER_DIR"), selected.stdout.strip()]
    apps = output("/usr/bin/mdfind", 'kMDItemCFBundleIdentifier == "com.apple.dt.Xcode"')
    candidates.extend(str(Path(app) / "Contents/Developer") for app in apps.splitlines())
    for dev in dict.fromkeys(filter(None, candidates)):
        if not (Path(dev) / "usr/bin/xcodebuild").is_file():
            continue
        os.environ["DEVELOPER_DIR"] = dev
        trace = output("/usr/bin/xcrun", "--find", "xctrace")
        if Path(trace).is_file() and "CPU Counters" in {s.strip() for s in output(trace, "list", "templates").splitlines()}:
            return trace
    raise RuntimeError("Full Xcode with the CPU Counters template is required")


def record(recorder, exe, folder, suite, block):
    folder.mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        trace = Path(tmp) / "operators.trace"
        try:
            with (folder / "record.log").open("x") as log:
                subprocess.run([recorder, "record", "--no-prompt", "--template", "CPU Counters",
                                "--time-limit", "60s", "--output", trace, "--launch", "--",
                                exe, suite, str(block), folder / "windows.csv"],
                               stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
        finally:
            if trace.is_dir():
                subprocess.run(["/usr/bin/ditto", "-c", "-k", "--keepParent", trace, folder / "operators.trace.zip"],
                               check=True, timeout=180)
        subprocess.run([recorder, "export", "--input", trace, "--toc", "--output", folder / "toc.xml"],
                       check=True, timeout=180)


def main(root):
    burst = sys.argv[2:] == ['--burst']
    pilot_mode = burst or sys.argv[2:] == ['--pilot']
    require(pilot_mode or len(sys.argv) == 2, 'Unexpected mode')
    if pilot_mode:
        import pilot
    require(sys.platform == "darwin" and platform.machine() == "arm64", "Native Apple Silicon required")
    out = root / "arm64-operators"
    out.mkdir()
    recorder = find_xcode()
    cc = output("/usr/bin/xcrun", "--sdk", "macosx", "--find", "clang")
    require(Path(cc).is_file(), "Missing Xcode compiler")
    print(f"ARM64 tools: {cc}; recorder: {recorder}", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "operators"
        c_file, asm = ('pilot.c','pilot.S') if pilot_mode else ('meter.c','operators.S')
        subprocess.run(["/usr/bin/xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-std=c11",
                        "-O2", "-Wall", "-Wextra", HERE / c_file, HERE / asm,
                        "-framework", "CoreFoundation", "-framework", "IOKit", "-o", exe],
                       check=True, timeout=180)
        subprocess.run([exe, "smoke", "0", out / "smoke.csv"], check=True, timeout=60)
        cases = pilot.verify_smoke(out) if pilot_mode else verify_smoke(out)
        topology = {"hw.nperflevels": int(output("/usr/sbin/sysctl", "-n", "hw.nperflevels"))}
        for i in range(topology["hw.nperflevels"]):
            for field in ("name", "logicalcpu"):
                key = f"hw.perflevel{i}.{field}"
                topology[key] = output("/usr/sbin/sysctl", "-n", key)
        machine = dict(os=platform.system(), system=platform.platform(), host=platform.node(),
                       cpu=output("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"), topology=topology,
                       compiler=output(cc, "--version"), xcode=output("/usr/bin/xcodebuild", "-version"),
                       power=output("/usr/bin/pmset", "-g", "custom"),
                       binary_sha256=hashlib.sha256(exe.read_bytes()).hexdigest())
        (out / "machine.json").write_text(json.dumps(machine, indent=2))
        runtime = 0.0
        for block in (pilot.BLOCKS if pilot_mode else BLOCKS):
            for suite in (('burst' if burst else 'pilot',) if pilot_mode else SUITES):
                folder = out / f"{suite}-{block:02d}"
                print(f"Recording {folder.name}", flush=True)
                record(recorder, exe, folder, suite, block)
                if burst:
                    runtime += pilot.verify_bursts(folder, block)
                elif pilot_mode:
                    runtime += pilot.verify_block(folder, block, mac=True)
                else:
                    runtime += verify_block(folder, suite, block, cases[suite], mac=True)
        print(f"=== ARM64 Operators Metrics Summary: scenario_runtime = {runtime:.9f} s (measure windows) ===")
        (root / "mac_arm64_compute_results.csv").write_text(f"scenario_runtime,{runtime:.9f}\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
