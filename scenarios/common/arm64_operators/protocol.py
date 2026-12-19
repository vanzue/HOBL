"""Validate the frozen workload and capture inventory, not counter eligibility."""
import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path


HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE / "operators.json").read_text(encoding="utf-8"))
PHASES = ("empty", "half", "measure")
SUITES = ("lookup", "loads")
BLOCKS = range(1, 13)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verify_code(row):
    require(PIN["kernels"][row["kernel"]] == {
        "bytes": int(row["code_bytes"]), "sha256": row["code_sha256"]
    } and int(row["pc"], 16) % 64 == 0 and int(row["buffer"], 16) % 16384 == 0,
        f'{row["kernel"]}: loaded bytes or alignment changed')


def verify_smoke(out):
    data = rows(out / "smoke.csv")
    fields = ("id", "kernel", "phase", "iterations", "operations", "model_instructions",
              "checksum", "input_sha256", "code_sha256")
    work = json.dumps([[r[k] for k in fields] for r in data]).encode()
    require(hashlib.sha256(work).hexdigest() == PIN["smoke_work"], "Smoke work differs from freeze")
    for row in data:
        require(row["block"] == "0", "Not a smoke block")
        verify_code(row)
    return {s: [r for r in data if r["suite"] == s and r["phase"] == "measure"] for s in SUITES}


def verify_block(folder, suite, block, cases, mac):
    data = rows(folder / "windows.csv")
    require(len(data) == len(PHASES) * len(cases), f"{folder}: incomplete capture")
    require(len({(r["pid"], r["kernel_tid"], r["buffer"], r["ns_num"], r["ns_den"])
                 for r in data}) == 1, f"{folder}: inconsistent thread or clock")
    shift = (block - 1) // 2
    order = cases[shift:] + cases[:shift]
    if block % 2 == 0:
        order.reverse()
    seconds = 0.0
    for i, row in enumerate(data):
        scale, pos = divmod(i, len(cases))
        expected = order[pos]
        require((row["suite"], int(row["block"]), row["phase"], int(row["position"])) ==
                (suite, block, PHASES[scale], pos) and all(row[k] == expected[k] for k in
                ("id", "kernel", "lanes", "data_bytes", "input_sha256")), f"{folder}: unexpected window {i}")
        verify_code(row)
        iterations = (65536 if suite == "lookup" else 4194321) * scale
        require(int(row["iterations"]) == iterations and
                int(row["operations"]) == iterations * (124 if suite == "lookup" else 8),
                f"{folder}: wrong work count")
        require(row["ac_before"] == row["ac_after"] == "1", f"{folder}: AC required")
        pre, start, end, post = (int(row[k + "_tick"]) for k in ("pre", "start", "end", "post"))
        require(pre < start <= end < post and (not scale or end > start), f"{folder}: invalid clock")
        if mac and scale:
            require(int(row["self_instructions"] or 0) > 0 and int(row["self_cycles"] or 0) > 0,
                    f"{folder}: no thread counters")
        if row["phase"] == "measure":
            seconds += (end - start) * int(row["ns_num"]) / int(row["ns_den"]) / 1e9
    return seconds


def verify_archive(root, mac):
    out = Path(root) / "arm64-operators"
    cases = verify_smoke(out)
    require([len(cases[s]) for s in SUITES] == [6, 12], "Incomplete smoke cases")
    machine = json.loads((out / "machine.json").read_text(encoding="utf-8-sig"))
    require(machine["os"] == ("Darwin" if mac else "Windows"), "Wrong operator platform")
    if not mac:
        require(rows(out / "topology.csv"), "Missing CPU topology")
        text = (out / "sources.txt").read_text(encoding="utf-8-sig")
        sources = {name: sid for sid, name in re.findall(r"(?m)^\s*(\d+)\s+(InstructionRetired|CycleCount)\s+", text)}
        require(len(set(sources.values())) == 2, "Missing distinct instruction/cycle sources")
    total = 0.0
    for block in BLOCKS:
        for suite in SUITES:
            folder = out / f"{suite}-{block:02d}"
            total += verify_block(folder, suite, block, cases[suite], mac)
            if mac:
                trace = folder / "operators.trace.zip"
                tables = {t.get("schema") for t in ET.parse(folder / "toc.xml").iter("table")}
                require({"thread-info", "CoreTypeByThread", "kdebug-counters-with-kdebug-sample"} <= tables,
                        f"{folder}: missing Instruments tables")
            else:
                trace = folder / "operators.etl"
                before, during = ((folder / f"sessions-{when}.txt").read_text(encoding="utf-8-sig").strip()
                                  for when in ("before", "during"))
                active = re.findall(r"\b(\w+)\((\d+)\)", during)
                require(before == "No PMC profile sources are being used." and during.count("Logger Id") == 1
                        and len(active) == 2 and dict(active) == sources, f"{folder}: nonexclusive PMCs")
            require(trace.stat().st_size > 0, f"{folder}: empty recording")
    name = "mac_arm64_compute" if mac else "arm64_compute"
    key, seconds = (Path(root) / f"{name}_results.csv").read_text(encoding="utf-8-sig").strip().split(",")
    require(key == "scenario_runtime" and abs(float(seconds) - total) < 1e-8, "Wrong timed interval")
    return total
