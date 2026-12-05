"""Compare fixed 3 s gates with stable-down and endpoint-only screen-down vetoes.

Run with Python 3.9+ and a Nexus 6 recovery tar. The handset snapshot and archive
are read only. Only aggregate counts are printed. The veto consumes the baseline
trigger even when it suppresses it; this is a conditional replay of gate decisions.
"""
import argparse
from bisect import bisect_left
from collections import Counter
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
from uuid import UUID

SNAPSHOT = Path(__file__).resolve().parents[1] / "windows-dev" / "final-project"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SNAPSHOT / "scripts"))
from replay_gate_windows import POLICIES, replay, score
from walk_negatives import EPISODE_MS, ordinary_periods, trace_metrics

# Same normalized down axis, plausible gravity, hold and gap as DemoFlip.java.
# No preceding upright pose is required: the question here is current orientation.
HOLD_MS = 350
MAX_GAP_MS = 180
DOWN_STATES = {"stable_down", "down_short_hold"}


def orientation(samples, wake_callback, near_callback, near_physical):
    """Use only acceleration available before NEAR in this specific wake window."""
    samples_in_window = False
    last = None
    state = "no_causal_sample"
    down_since = None
    for delivered, physical, x, y, z in samples:
        if delivered >= near_callback:
            break  # Same callback timestamp has ambiguous ordering across streams.
        if delivered < wake_callback or not wake_callback <= physical <= near_physical:
            continue
        if physical > delivered or (last is not None and physical <= last):
            continue
        samples_in_window = True
        if last is not None and physical - last > MAX_GAP_MS:
            down_since = None
        last = physical
        magnitude = math.sqrt(x*x + y*y + z*z)
        if not 7.5 <= magnitude <= 12.0:
            down_since, state = None, "invalid_gravity"
        elif z / magnitude > -0.88:
            down_since, state = None, "endpoint_not_down"
        else:
            if down_since is None:
                down_since = physical
            state = "stable_down" if physical - down_since >= HOLD_MS else "down_short_hold"
    if samples_in_window and near_callback - last > MAX_GAP_MS:
        return "stale"
    return state


def gate_trace(archive, folder, meta, temp):
    with archive.extractfile("files/standby/" + meta["session"] + ".csv") as trace_file:
        trace = trace_file.read()
    (temp / "b_trace.csv").write_bytes(trace)
    start, end, _, _ = trace_metrics(temp, meta)
    zero = meta["start_boottime_ns"]

    def ms(value):
        return (int(value) - zero) / 1_000_000

    trace_rows = list(csv.DictReader(io.StringIO(trace.decode())))
    events = [(ms(r["delivery_boottime_ns"]), ms(r["sensor_boottime_ns"]), r["event"])
              for r in trace_rows
              if r["event"] in ("tilt", "pickup")]
    samples = []
    with io.TextIOWrapper(archive.extractfile(folder + "/events.csv")) as stream:
        for row in csv.DictReader(stream):
            delivered, physical = ms(row["callback_boottime_ns"]), ms(row["event_boottime_ns"])
            if row["sensor_type"] == "8":
                events.append((delivered, physical, "near" if float(row["x"]) < 5 else "far"))
            elif row["sensor_type"] == "1":
                samples.append((delivered, physical, float(row["x"]), float(row["y"]), float(row["z"])))
    samples.sort(key=lambda s: s[0])
    audit = []
    width, renew, cap = POLICIES["fixed_3000"]
    baseline, _ = replay(sorted(events), start, end, width, renew, cap, audit=audit)
    decisions = []
    wake = None
    for delivered, physical, event, _, deadline, _ in audit:
        if event in ("tilt", "pickup") and delivered >= deadline and delivered < physical + width:
            wake = delivered
        if (event == "near" and len(decisions) < len(baseline)
                and baseline[len(decisions)] == (delivered, physical)):
            if wake is None:
                raise ValueError("Cannot identify opening wake callback")
            decisions.append(orientation(samples, wake, delivered, physical))
    if len(decisions) != len(baseline):
        raise ValueError("Causal windows and baseline gates disagree")
    # Both policies pass insufficient, stale or currently dynamic samples through.
    # Neither looks back past an invalid last sample to find a previous down pose.
    gates = {
        "fixed_3000": baseline,
        "stable_down_350ms": [g for g, state in zip(baseline, decisions) if state != "stable_down"],
        "endpoint_down": [g for g, state in zip(baseline, decisions) if state not in DOWN_STATES],
    }
    return start, end, gates, decisions, trace_rows, samples


def replay_session(archive, folder, meta, temp):
    start, end, gates, decisions, _, _ = gate_trace(archive, folder, meta, temp)
    marks = [(i, m) for i, m in enumerate(meta["walk_attempts"], 1)
             if not m["cancelled"] and start <= m["action_ms"] < m["until_ms"] <= end]
    periods = list(ordinary_periods(start, end, meta["walk_attempts"]))
    scores = {rule: score(edges, marks, periods) for rule, edges in gates.items()}
    hits, ordinary = scores["fixed_3000"]
    shadow_hits, shadow_ordinary = scores["stable_down_350ms"]
    clusters = []
    previous_time = None
    states_by_scope = {k: Counter() for k in ("marked", "ordinary", "excluded")}
    for (t, s), state in zip(gates["fixed_3000"], decisions):
        if any(a <= t < b for a, b in periods):
            scope = "ordinary"
            if previous_time is None or t - previous_time > EPISODE_MS:
                clusters.append([])
            clusters[-1].append(state)
            previous_time = t
        elif any(m["action_ms"] <= s <= t < m["until_ms"] for _, m in marks):
            scope = "marked"
        else:
            scope = "excluded"
        states_by_scope[scope][state] += 1
    if len(clusters) != ordinary:
        raise ValueError("Baseline ordinary clustering does not match scoring function")
    return {
        "marked": len(marks), "hits": hits, "retained_hits": shadow_hits,
        "ordinary_ms": sum(b-a for a, b in periods),
        "ordinary": ordinary, "shadow_ordinary": shadow_ordinary,
        "rejected_clusters": sum(all(s == "stable_down" for s in c) for c in clusters),
        "rule_scores": scores,
        "states": states_by_scope,
    }


def paired_labels(archive, labels, temp):
    """Evaluate accepted independent cues in their own completed dry session."""
    from collect_face_table import FACE, TABLE, candidate_edges, order, score as cue_score

    session = labels["session"]
    if (labels.get("protocol") != "face-table-v1" or labels.get("state") != "complete"
            or labels.get("clock") != "phone_boottime_ms" or labels.get("role") not in ("development", "evaluation")
            or labels.get("native_role", labels["role"]) != labels["role"]
            or labels.get("purpose", "controlled_face_table") != "controlled_face_table"
            or str(UUID(session)) != session or labels.get("hand") not in ("left", "right", "unspecified")):
        raise ValueError("Expected a completed face-table-v1 record on the phone clock")
    attempts = labels["attempts"]
    planned = order(labels["hand"], session)
    accepted = [(a["pair"], a["condition"]) for a in attempts if a["review"] == "accepted"]
    if (accepted != planned or list(map(tuple, labels["plan"])) != planned
            or any(a["condition"] not in (FACE, TABLE) for a in attempts)):
        raise ValueError("Completed labels do not match the independent six-movement schedule")
    folder = "files/trials/" + session
    result = {"session": session, "status": "scored", "hand": labels["hand"], "native_role": labels["role"]}
    try:
        with archive.extractfile(folder + "/summary.json") as stream:
            meta = json.load(stream)
    except KeyError:
        return {**result, "status": "missing_raw_session"}
    if (meta.get("session") != session or meta.get("protocol") != "natural-walk-v1"
            or meta.get("role") != labels["role"]
            or meta.get("outcome") not in ("complete", "stopped_by_user")):
        return {**result, "status": "raw_session_incomplete_or_mismatched"}
    registered = {s["type"] for s in meta["registrations"] if s["registered"]}
    if not {1, 8} <= registered:
        return {**result, "status": "missing_reference_sensor_registration"}
    try:
        start, end, gates, orientations, trace, samples = gate_trace(archive, folder, meta, temp)
    except (KeyError, ValueError) as exc:
        return {**result, "status": "missing_or_invalid_raw_trace", "detail": str(exc)}
    origin = meta["start_boottime_ns"]

    def absolute_ms(relative_ms):
        return (origin + round(relative_ms * 1_000_000)) // 1_000_000

    def clock_edges(gates):
        return [("dry_gate", absolute_ms(s), absolute_ms(t)) for t, s in gates]

    native = [(r["event"], int(r["sensor_boottime_ns"]) // 1_000_000,
               int(r["delivery_boottime_ns"]) // 1_000_000) for r in trace]
    ticks = [absolute_ms(s[0]) for s in samples]
    reference_prox_present = int(meta["event_counts"].get("8", 0)) > 0
    policy_edges = {rule: clock_edges(edges) for rule, edges in gates.items()}
    # Preserve the original paired_scored/ambiguity counters for older reports.
    # The three-rule comparison has its own common, unambiguous denominator.
    comparison = {c: dict(scored=0, boundary_uncertain=0,
                          hits={rule: 0 for rule in gates}) for c in (FACE, TABLE)}
    exclusions = {FACE: Counter(), TABLE: Counter()}
    orientation_counts = {condition: Counter() for condition in exclusions}
    counts = {c: dict(recorded=0, accepted=0, paired_scored=0, phone_dry_hits=0,
                      fixed_3000_hits=0, shadow_hits=0, ambiguous=0) for c in exclusions}
    last_accepted_end = -1
    for a in attempts:
        condition = a["condition"]
        counter = counts[condition]
        counter["recorded"] += 1
        if a["review"] != "accepted":
            exclusions[condition]["review_" + a["review"]] += 1
            continue
        counter["accepted"] += 1
        cue, stop = a.get("cue_boottime_ms", []), a.get("end_boottime_ms", [])
        if (len(cue) != 2 or len(stop) != 2 or any(type(t) is not int for t in cue + stop)
                or not 0 <= cue[1]-cue[0] <= 750 or not 0 <= stop[1]-stop[0] <= 750
                or not 4900 <= stop[0]-cue[1] <= 6500 or cue[0] <= last_accepted_end):
            raise ValueError("Invalid, overlapping or out-of-order action clock brackets")
        last_accepted_end = stop[1]
        left, right = bisect_left(ticks, cue[0]), bisect_left(ticks, stop[1])
        covered_ticks = ticks[max(0, left-1):right+1]
        # The collector permits a 3-second-old heartbeat. Require accelerometer
        # callback coverage within the same tolerance across the entire cue.
        if (a.get("coverage_verified") is not True or not reference_prox_present
                or not absolute_ms(start) <= cue[0] <= stop[1] < absolute_ms(end)
                or not covered_ticks or covered_ticks[0] > cue[0] or covered_ticks[-1] < stop[1]
                or any(y-x > 3000 for x, y in zip(covered_ticks, covered_ticks[1:]))):
            exclusions[condition]["inadequate_raw_or_recorded_coverage"] += 1
            continue
        stored_edges = [{"sensor_boottime_ms": s, "delivery_boottime_ms": t}
                        for s, t in candidate_edges(native, cue, stop)]
        actual = cue_score(native, cue, stop)
        if stored_edges != a.get("dry_gate_edges") or actual != a.get("dry_gate"):
            exclusions[condition]["phone_receipt_disagrees_with_archive"] += 1
            continue
        decisions = {rule: cue_score(edges, cue, stop) for rule, edges in policy_edges.items()}
        base, shadow = decisions["fixed_3000"], decisions["stable_down_350ms"]
        if "suppressed" in (actual, base, shadow):
            exclusions[condition]["suppressed"] += 1
        elif "boundary_uncertain" in (actual, base, shadow):
            counter["ambiguous"] += 1
            comparison[condition]["boundary_uncertain"] += 1
            exclusions[condition]["boundary_uncertain"] += 1
        else:
            counter["paired_scored"] += 1
            counter["phone_dry_hits"] += int(actual == "hit")
            counter["fixed_3000_hits"] += int(base == "hit")
            counter["shadow_hits"] += int(shadow == "hit")
            if decisions["endpoint_down"] == "boundary_uncertain":
                comparison[condition]["boundary_uncertain"] += 1
            else:
                comparison[condition]["scored"] += 1
                for rule, decision in decisions.items():
                    comparison[condition]["hits"][rule] += int(decision == "hit")
            for (_, sensed, delivered), orientation_state in zip(policy_edges["fixed_3000"], orientations):
                if cue[1] <= sensed <= delivered < stop[0]:
                    orientation_counts[condition][orientation_state] += 1
    result["conditions"] = {
        condition: {**counts[condition], "excluded": dict(exclusions[condition]),
                    "orientation_by_scored_baseline_gate": dict(orientation_counts[condition]),
                    "rule_comparison": comparison[condition]}
        for condition in counts
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--labels", type=Path, help="Score one complete face-table-v1 collection against its raw outing")
    args = parser.parse_args()
    if args.labels:
        labels = json.loads(args.labels.read_text(encoding="utf-8"))
        with TemporaryDirectory() as temp, tarfile.open(args.archive) as archive:
            result = paired_labels(archive, labels, Path(temp))
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "scored" else 2
    reference = json.loads((SNAPSHOT / "runs" / "nexus6-window-replay-20261204.json").read_text())
    with args.archive.open("rb") as source:
        digest = hashlib.sha256()
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    pinned = digest.hexdigest() == reference["archive_sha256"]
    expected = {s["session"]: s for s in reference["sessions"] if s["review"] == "confirmed_segments"}
    reports = {}
    with TemporaryDirectory() as temp, tarfile.open(args.archive) as archive:
        for entry in archive:
            if not entry.name.startswith("files/trials/") or not entry.name.endswith("/summary.json"):
                continue
            with archive.extractfile(entry) as f:
                meta = json.load(f)
            if (meta.get("protocol") != "natural-walk-v1" or meta.get("outcome") != "complete"
                    or not meta.get("walk_attempts")):
                continue
            folder = entry.name.rsplit("/", 1)[0]
            try:
                with archive.extractfile(folder + "/review.json") as f:
                    review = json.load(f)
            except KeyError:
                continue
            if review.get("decision") != "confirmed_segments":
                continue
            session = meta["session"]
            result = replay_session(archive, folder, meta, Path(temp))
            reports[session] = result
            if pinned:
                prior = expected[session]["policies"]["fixed_3000"]
                if (result["hits"] != prior["hit_attempts"]
                        or result["ordinary"] != prior["ordinary_episodes"]):
                    raise ValueError("Fixed 3 s baseline differs from historical receipt")
    if not reports or (pinned and reports.keys() != expected.keys()):
        raise ValueError("Missing reviewed sessions")
    rows = list(reports.values())
    hits = sum(len(r["hits"]) for r in rows)
    retained_hits = sum(len(r["retained_hits"]) for r in rows)
    episodes = sum(r["ordinary"] for r in rows)
    rejected = sum(r["rejected_clusters"] for r in rows)
    totals = {
        "archive_sha256": digest.hexdigest(), "matches_historical_archive": pinned,
        "reviewed_sessions": len(rows), "marked_attempts": sum(r["marked"] for r in rows),
        "baseline_marked_hits": hits, "retained_marked_hits": retained_hits,
        "rejected_marked_hits": hits - retained_hits,
        "ordinary_minutes": round(sum(r["ordinary_ms"] for r in rows) / 60000, 3),
        "baseline_ordinary_episodes": episodes, "retained_baseline_ordinary_episodes": episodes - rejected,
        "rejected_baseline_ordinary_episodes": rejected,
        "shadow_reclustered_ordinary_episodes": sum(r["shadow_ordinary"] for r in rows),
        "rule_comparison": {
            rule: {"marked_hits": sum(len(r["rule_scores"][rule][0]) for r in rows),
                   "ordinary_episodes": sum(r["rule_scores"][rule][1] for r in rows)}
            for rule in rows[0]["rule_scores"]
        },
        "orientation_by_baseline_gate": {
            scope: dict(sum((r["states"][scope] for r in rows), Counter()))
            for scope in ("marked", "ordinary", "excluded")
        },
    }
    print(json.dumps(totals, indent=2))


if __name__ == "__main__":
    sys.exit(main())
