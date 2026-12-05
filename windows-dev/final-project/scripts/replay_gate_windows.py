#!/usr/bin/env python3
"""Replay Nexus 6 motion-first dry gates from a trials + standby recovery tar."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime
import hashlib
import io
import json
import shlex
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from walk_negatives import episodes, ordinary_periods, trace_metrics


POLICIES = {
    "fixed_2500": (2500, False, None),
    "fixed_3000": (3000, False, None),
    "renew_2500": (2500, True, None),
    "renew_2500_cap_4000": (2500, True, 4000),
}


def replay(events, start, end, width, renew, cap, audit=None):
    latest_proximity = None
    begin = deadline = float("-inf")
    saw_far = False
    active = 0
    gates = []
    for delivered, sensor_time, event in events:
        if event in ("near", "far"):
            latest_proximity = event
        if not start <= delivered < end:
            continue
        if audit is not None:
            audit.append((delivered, sensor_time, event, begin, deadline, saw_far))
        if event in ("tilt", "pickup"):
            candidate = sensor_time + width
            if delivered >= deadline and delivered < candidate:
                begin = sensor_time
                deadline = min(candidate, end)
                active += deadline - delivered
                saw_far = latest_proximity == "far"
            elif delivered < deadline and renew:
                renewed = min(candidate, end)
                if cap is not None:
                    renewed = min(renewed, begin + cap)
                if renewed > deadline:
                    active += renewed - deadline
                    deadline = renewed
        elif delivered < deadline:
            if event == "far":
                saw_far = True
            elif saw_far and sensor_time >= begin:
                gates.append((delivered, sensor_time))
                active -= deadline - delivered
                deadline = delivered
    return gates, active


def diagnose_misses(audit, marks, hits):
    """Explain the first independently observed near inside each missed attempt."""
    diagnoses = []
    for index, mark in marks:
        if index in hits:
            continue
        cue, until = mark["action_ms"], mark["until_ms"]
        motions = [r for r in audit if r[2] in ("pickup", "tilt")]
        in_attempt = [r for r in motions if cue <= r[0] < until]
        near = next((r for r in audit if r[2] == "near" and cue <= r[1] < until), None)
        row = dict(attempt=index, motion_callbacks_in_attempt=len(in_attempt))
        if near is None:
            row["reason"] = "no_reference_near"
        else:
            delivered, physical, _, begin, deadline, far = near
            row.update(near_physical_ms=round(physical-cue), near_delivered_ms=round(delivered-cue))
            if deadline != float("-inf"):
                row["last_window_end_ms"] = round(deadline-cue)
            # A motion already in an active window was ignored by the fixed policy.
            # Would renewing that motion have covered this edge at callback time?
            masked = [r for r in motions if r[0] < r[4] and r[0] < delivered
                      and r[1] <= physical and r[1] + 3000 > delivered]
            if delivered >= until:
                row["reason"] = "delivered_after_attempt"
            elif physical < deadline <= delivered and physical >= begin:
                row["reason"] = "edge_callback_crossed_deadline"
            elif physical >= deadline and masked:
                row["reason"] = "in_window_motion_ignored"
                row["ignored_motion_ms"] = round(masked[-1][0]-cue)
            elif physical >= deadline and any(cue <= r[0] < delivered for r in in_attempt):
                row["reason"] = "edge_after_window_expired"
            elif not in_attempt:
                row["reason"] = "no_motion_in_attempt"
            else:
                row["reason"] = "unresolved"
        diagnoses.append(row)
    return diagnoses


def score(gates, marks, periods):
    hits = [i for i, mark in marks if any(mark["action_ms"] <= s <= t < mark["until_ms"]
                                          for t, s in gates)]
    ordinary = [t for t, _ in gates if any(a <= t < b for a, b in periods)]
    return hits, len(episodes(ordinary))


def session(archive, entry, meta):
    folder = Path(entry.name).parent.as_posix()
    review_name = folder + "/review.json"
    try:
        review = json.load(archive.extractfile(review_name))["decision"]
    except KeyError:
        review = "pending"
    if review not in ("confirmed_segments", "pending"):
        return None
    trace = archive.extractfile("files/standby/" + meta["session"] + ".csv").read()
    with TemporaryDirectory() as temp:
        (Path(temp) / "b_trace.csv").write_bytes(trace)
        start, end, _, _ = trace_metrics(Path(temp), meta)
    all_marks = meta["walk_attempts"]
    marks = [(i, m) for i, m in enumerate(all_marks, 1)
             if not m["cancelled"] and start <= m["action_ms"] < m["until_ms"] <= end]
    periods = list(ordinary_periods(start, end, all_marks))
    date = datetime.fromtimestamp(entry.mtime, ZoneInfo("America/New_York")).date().isoformat()
    result = dict(session=meta["session"], date=date, participant=meta["participant"],
                  review=review, attempts=len(marks), exposure_ms=end-start,
                  ordinary_ms=sum(b-a for a, b in periods), policies={})
    def ms(value):
        return (int(value) - meta["start_boottime_ns"]) / 1e6

    events = []
    actual = []
    device_attempt_events = []
    device_policy = None
    opened = None
    actual_on_ms = 0
    for row in csv.DictReader(io.StringIO(trace.decode())):
        t, s, kind = ms(row["delivery_boottime_ns"]), ms(row["sensor_boottime_ns"]), row["event"]
        if kind.startswith("fixed_window_ms_"):
            marked_policy = "fixed_" + kind.removeprefix("fixed_window_ms_")
            if marked_policy not in POLICIES or (device_policy and device_policy != marked_policy):
                raise ValueError(f"Unsupported or conflicting device policy in {meta['session']}: {kind}")
            device_policy = marked_policy
        elif kind in ("tilt", "pickup"):
            events.append((t, s, kind))
        elif kind == "dry_gate":
            actual.append((t, s))
        elif kind == "attempt_hit":
            device_attempt_events.append((t, s))
        elif kind == "prox_on":
            opened = max(t, start)
        elif kind == "prox_off" and opened is not None:
            actual_on_ms += max(0, min(t, end) - opened)
            opened = None
    if opened is not None:
        actual_on_ms += max(0, end-opened)
    with io.TextIOWrapper(archive.extractfile(folder + "/events.csv")) as stream:
        for row in csv.DictReader(stream):
            if row["sensor_type"] == "8":
                events.append((ms(row["callback_boottime_ns"]), ms(row["event_boottime_ns"]),
                               "near" if float(row["x"]) < 5 else "far"))
    events.sort()
    alternatives = {"device": (actual, actual_on_ms)}
    fixed3_audit = []
    for name, args in POLICIES.items():
        alternatives[name] = replay(events, start, end, *args,
                                    audit=fixed3_audit if name == "fixed_3000" else None)
    for name, (gates, active) in alternatives.items():
        hits, ordinary = score(gates, marks, periods)
        result["policies"][name] = dict(hit_attempts=hits, ordinary_episodes=ordinary,
                                       proximity_ms=round(active, 3))
    result["fixed_3000_misses"] = diagnose_misses(
        fixed3_audit, marks, result["policies"]["fixed_3000"]["hit_attempts"])
    native_hits, _ = score(device_attempt_events, marks, [])
    if native_hits != result["policies"]["device"]["hit_attempts"]:
        raise ValueError("dry gates disagree with native attempt hits in " + meta["session"])
    result["device_policy"] = device_policy or "fixed_2500"
    projected = result["policies"][result["device_policy"]]["hit_attempts"]
    result["baseline_attempt_mismatches"] = sorted(set(native_hits).symmetric_difference(projected))
    return result


def summarize(sessions):
    ordinary = sum(s["ordinary_ms"] for s in sessions)
    exposure = sum(s["exposure_ms"] for s in sessions)
    policies = {}
    for name in ("device", *POLICIES):
        scores = [s["policies"][name] for s in sessions]
        count = sum(r["ordinary_episodes"] for r in scores)
        hits = sum(len(r["hit_attempts"]) for r in scores)
        on_ms = sum(r["proximity_ms"] for r in scores)
        policies[name] = dict(hits=hits, ordinary_episodes=count,
                              ordinary_per_hour=round(count*3600000/ordinary, 2) if ordinary else None,
                              proximity_seconds=round(on_ms/1000, 3), on_fraction=round(on_ms/exposure, 4))
    return dict(sessions=len(sessions), attempts=sum(s["attempts"] for s in sessions),
                ordinary_minutes=round(ordinary/60000, 3), policies=policies)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    sessions = []
    with tarfile.open(args.archive) as archive:
        for entry in archive:
            if not entry.isfile() or not entry.name.startswith("files/trials/") or not entry.name.endswith("/summary.json"):
                continue
            meta = json.load(archive.extractfile(entry))
            if meta.get("protocol") == "natural-walk-v1" and meta["outcome"] == "complete" and meta.get("walk_attempts"):
                record = session(archive, entry, meta)
                if record:
                    sessions.append(record)
    grouped = defaultdict(list)
    mixed = len({s["device_policy"] for s in sessions}) > 1
    for s in sessions:
        prefix = s["device_policy"] + "_" if mixed else ""
        grouped[prefix + s["review"]].append(s)
        grouped[prefix + s["date"] + "_" + s["review"]].append(s)
    if not sessions:
        raise ValueError("no qualifying sessions")
    mismatches = [s["session"] for s in sessions if s["baseline_attempt_mismatches"]]
    receipt = dict(
        rerun="python3 final-project/scripts/replay_gate_windows.py " + shlex.quote(str(args.archive)),
        device_policies=sorted({s["device_policy"] for s in sessions}),
        archive_sha256=hashlib.sha256(args.archive.read_bytes()).hexdigest(),
        method="Complete marked outings. Legacy unmarked traces use fixed 2.5 s; newer traces declare their device policy. Mixed device policies are grouped separately. Captured motion and independent reference proximity processed in callback order. "
               "Opening a window models an immediate initial proximity sample from latest delivered state. "
               "Renewal extends to latest motion's physical timestamp + 2.5 s; cap applies from initial motion. "
               "Only a fresh near edge after far can fire. Ordinary episodes use 3 s clustering and 3 s mark margins. "
               "Miss audit times are relative to the action cue. Duty is registration time / all valid exposure, not measured energy. Archive mtime sets local date.",
        participants=sorted({s["participant"] for s in sessions}),
        scope="The Nov 30 / Dec 1 P01 outings were reused for tuning. Ordinary episodes are potential false opens. Pending marks are provisional.",
        baseline_attempt_mismatch_sessions=mismatches,
        groups={name: summarize(subset) for name, subset in sorted(grouped.items())},
        sessions=sessions)
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
