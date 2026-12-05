#!/usr/bin/env python3
"""Mine reviewed development outings. Measure B's would-open episodes on untouched outings."""
import argparse
import csv
import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
import tempfile

from pose_dataset import COLUMNS, sequence
from read_trials import DEST

WINDOW_MS = 600
EPISODE_MS = 3000


def spaced(times, limit):
    if len(times) <= limit:
        return times
    return [times[round(i * (len(times) - 1) / (limit - 1))] for i in range(limit)]


def episodes(times):
    return [t for i, t in enumerate(times) if i == 0 or t - times[i - 1] > EPISODE_MS]


def trace_metrics(directory, meta):
    with (directory / "b_trace.csv").open() as f:
        trace = list(csv.DictReader(f))
    events = defaultdict(list)
    last_motion_ms = None
    window_motion_ms = None
    hit_wakes = {}
    for row in trace:
        if row["mode"] != "motion_first":
            raise ValueError("unexpected gate mode")
        ms = (int(row["delivery_boottime_ns"]) - meta["start_boottime_ns"]) // 1_000_000
        event = row["event"]
        events[event].append(ms)
        if event in ("tilt", "pickup"):
            last_motion_ms = (int(row["sensor_boottime_ns"]) - meta["start_boottime_ns"]) // 1_000_000
        elif event == "prox_on":
            window_motion_ms = last_motion_ms
        elif event == "prox_off":
            window_motion_ms = None
        elif event == "attempt_hit":
            hit_wakes[ms] = window_motion_ms
    if not all(k in events for k in ("start_dry", "armed", "stop")) or "voice_trigger" in events:
        raise ValueError("missing dry B coverage")
    if not ("tilt_on" in events or "pickup_on" in events):
        raise ValueError("motion wake sensor unavailable")
    start = max(0, events["armed"][0])
    end = min(events["stop"][-1], (meta["end_boottime_ns"] - meta["start_boottime_ns"]) // 1_000_000,
              meta["duration_limit_ms"])
    if end <= start:
        raise ValueError("no observed exposure")
    gates = [t for t in events["dry_gate"] if start <= t <= end]
    return start, end, gates, hit_wakes


def ordinary_periods(start, end, marks):
    cursor = start
    for mark in marks:
        left = max(start, mark["marked_ms"] - EPISODE_MS)
        right = min(end, mark["until_ms"] + EPISODE_MS)
        if cursor < min(left, end):
            yield cursor, min(left, end)
        cursor = max(cursor, right)
    if cursor < end:
        yield cursor, end


def candidates(directory, meta, start, end, gates, periods):
    def eligible(t):
        return any(a <= t - WINDOW_MS and t < b for a, b in periods)

    far = False
    near = []
    with (directory / "events.csv").open() as f:
        for e in csv.DictReader(f):
            if e["sensor_type"] != "8":
                continue
            close = float(e["x"]) < 5
            t = (int(e["callback_boottime_ns"]) - meta["start_boottime_ns"]) // 1_000_000
            if far and close and eligible(t):
                near.append(t)
            far = not close
    hard = [t for t in episodes(gates) if eligible(t)]
    other = [t for t in episodes(near) if all(abs(t - g) > WINDOW_MS for g in gates)]
    ordinary = [t for t in range(start + 5000, end, 60000)
                if eligible(t) and all(abs(t - h) > EPISODE_MS for h in gates + near)]
    return sorted([(t, "would_open") for t in spaced(hard, 12)] +
                  [(t, "near_edge") for t in spaced(other, 6)] +
                  [(t, "background") for t in spaced(ordinary, 4)])


def analyze(source, destination, heldout_person=None):
    destination.mkdir(parents=True, exist_ok=True)
    summary = []
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        tmp = Path(tmp)
        with ExitStack() as files:
            def writer(name, header):
                w = csv.writer(files.enter_context((tmp / name).open("w", newline="")))
                w.writerow(header)
                return w
            features = writer("X_walk_train.csv", ["window", *COLUMNS])
            labels = writer("y_walk_train.csv", ["window", "session", "participant", "anchor_ms", "source", "intent_face"])
            attempt_x = {}
            attempt_y = {}
            for role in ("development", "evaluation"):
                attempt_x[role] = writer("X_face_" + role + ".csv", ["attempt", *COLUMNS])
                attempt_y[role] = writer("y_face_" + role + ".csv", ["attempt", "session", "participant",
                                         "action_ms", "until_ms", "intent_face", "b_covered", "b_hit_ms",
                                         "arming_motion_ms", "arming_motion_near_cue"])
            for p in sorted(source.glob("*/summary.json")):
                m = json.loads(p.read_text())
                if m.get("protocol") != "natural-walk-v1":
                    continue
                d = p.parent
                if m["session"] != d.name:
                    raise ValueError(f"mismatched session in {p}")
                review = d / "review.json"
                checked = json.loads(review.read_text()) if review.is_file() else {}
                decision = checked.get("decision", "pending")
                role = "evaluation" if m["participant"] == heldout_person else m["role"]
                row = dict(session=d.name, participant=m["participant"], role=role, review=decision,
                           outcome=m["outcome"])
                summary.append(row)
                if (decision not in ("confirmed_negative", "confirmed_segments") or checked.get("session") != d.name
                        or m["outcome"] not in ("complete", "stopped_by_user")):
                    continue
                marks = m.get("walk_attempts", [])
                if (decision == "confirmed_segments" and "walk_attempts" not in m) or (decision == "confirmed_negative" and marks):
                    row["excluded"] = "review does not match marked intervals"
                    continue
                span = min(m["duration_limit_ms"], (m["end_boottime_ns"] - m["start_boottime_ns"]) // 1_000_000)
                try:
                    start, end, gates, hits = trace_metrics(d, m)
                except (FileNotFoundError, ValueError) as e:
                    row["gate_coverage_error"] = str(e)
                    start, end, gates, hits = 0, 0, [], {}
                periods = list(ordinary_periods(start, end, marks))
                ordinary_gates = [t for t in gates if any(a <= t < b for a, b in periods)]
                if end > start:
                    row.update(exposure_seconds=sum(b-a for a, b in periods) / 1000, raw_gates=len(ordinary_gates),
                               episodes=len(episodes(ordinary_gates)), episode_times_ms=episodes(ordinary_gates))
                frames = list(sequence(d, m))
                grid = [f[1] for f in frames]
                row["attempts"] = []
                for i, mark in enumerate(marks, 1):
                    a, b = mark["action_ms"], mark["until_ms"]
                    if mark["cancelled"] or a < 0 or b > span:
                        continue
                    hit = next((t for t in hits if a <= t < b), None)
                    wake = hits.get(hit)
                    # The 140 ms preparation cue ends at a. A stationary Nexus 6 reported
                    # pickup 14 ms later twice. Flag temporal coincidence for separate analysis.
                    near_cue = a - 140 <= wake <= a + 250 if wake is not None else None
                    covered = start <= a and b <= end
                    key = f"{d.name}/face-{i}"
                    row["attempts"].append(dict(attempt=i, b_detected=(hit is not None) if covered else None,
                                                arming_motion_near_cue=near_cue))
                    attempt_y[role].writerow([key, d.name, m["participant"], a, b, 1, int(covered),
                                              hit if covered and hit is not None else "", wake,
                                              int(near_cue) if near_cue is not None else ""])
                    interval = frames[bisect_left(grid, a):bisect_left(grid, b)]
                    attempt_x[role].writerows([key, *f] for f in interval)
                if role != "development" or not periods:
                    continue
                for t, kind in candidates(d, m, start, end, ordinary_gates, periods):
                    interval = frames[bisect_right(grid, t - WINDOW_MS):bisect_right(grid, t)]
                    if len(interval) != WINDOW_MS // 20 or any("" in f[2:8] for f in interval):
                        continue
                    key = f"{d.name}/{t}"
                    features.writerows([key, *f] for f in interval)
                    labels.writerow([key, d.name, m["participant"], t, kind, 0])
        for role in ("development", "evaluation"):
            subset = [s for s in summary if s["role"] == role and "exposure_seconds" in s]
            seconds = sum(s["exposure_seconds"] for s in subset)
            n = sum(s["episodes"] for s in subset)
            rate = f"{3600 * n / seconds:.2f}/h" if seconds else "no confirmed exposure"
            print(f"{role}: {seconds:.1f}s, {n} B episodes, {rate}")
        (tmp / "walk_sessions.json").write_text(json.dumps(summary, indent=2) + "\n")
        for path in tmp.iterdir():
            path.replace(destination / path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEST)
    parser.add_argument("--output", type=Path, default=DEST.parent / "walk_dataset")
    parser.add_argument("--holdout-person", help="Exclude this person's development outings from training")
    args = parser.parse_args()
    analyze(args.source, args.output, args.holdout_person)
