"""Numerical analysis for ``jump_root_forensic_probe.py`` output.

This script uses only the Python standard library.  Its phase classification is
explicitly diagnostic: an "all-paws-clear" frame means all eight shipped canine
contact helper points are more than 2 cm above ``VisualizationY``.  It is not a
production extraction implementation.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics


BODY_SIGNALS = (
    "pelvis_residual_y",
    "chest_residual_y",
    "torso_center_residual_y",
    "hip_center_residual_y",
    "gait_centroid_residual_y",
)
PAW_CLEARANCE_THRESHOLD_CM = 2.0
MIN_CLEAR_RUN_FRAMES = 3


def _read_rows(path):
    rows = []
    with open(path, newline="", encoding="utf-8") as handle:
        for source in csv.DictReader(handle):
            row = {"frame": int(source["frame"])}
            for key, value in source.items():
                if key == "frame":
                    continue
                try:
                    row[key] = float(value) if value != "" else None
                except ValueError:
                    row[key] = value
            rows.append(row)
    return rows


def _runs(frames):
    result = []
    for frame in frames:
        if not result or frame > result[-1][-1] + 1:
            result.append([frame])
        else:
            result[-1].append(frame)
    return [
        {"start": run[0], "end": run[-1], "frames": len(run)}
        for run in result
    ]


def _values(rows, key, start, end):
    return [
        (row["frame"], row[key])
        for row in rows
        if start <= row["frame"] <= end and row.get(key) is not None
    ]


def _signal_metrics(rows, key, jump_start, jump_end, clear_runs):
    pre = _values(rows, key, max(rows[0]["frame"], jump_start - 20), jump_start - 1)
    tag = _values(rows, key, jump_start, jump_end - 1)
    baseline = statistics.median(value for _frame, value in pre)
    first_clear = clear_runs[0]["start"] if clear_runs else jump_start
    last_clear = clear_runs[-1]["end"] if clear_runs else jump_end - 1
    anticipation = _values(rows, key, jump_start, max(jump_start, first_clear - 1))
    landing = _values(
        rows,
        key,
        min(last_clear + 1, rows[-1]["frame"]),
        min(rows[-1]["frame"], jump_end + 24),
    )
    result = {
        "preBaselineMedian": baseline,
        "tagMinimum": {"frame": min(tag, key=lambda item: item[1])[0], "value": min(tag, key=lambda item: item[1])[1]},
        "tagMaximum": {"frame": max(tag, key=lambda item: item[1])[0], "value": max(tag, key=lambda item: item[1])[1]},
    }
    result["tagMinimumDeltaFromBaseline"] = result["tagMinimum"]["value"] - baseline
    result["tagMaximumDeltaFromBaseline"] = result["tagMaximum"]["value"] - baseline
    if anticipation:
        minimum = min(anticipation, key=lambda item: item[1])
        result["anticipationMinimum"] = {
            "frame": minimum[0],
            "value": minimum[1],
            "deltaFromBaseline": minimum[1] - baseline,
        }
    if landing:
        minimum = min(landing, key=lambda item: item[1])
        result["landingMinimum"] = {
            "frame": minimum[0],
            "value": minimum[1],
            "deltaFromBaseline": minimum[1] - baseline,
        }
    return result


def _nojump_metrics(rows):
    result = {}
    for key in BODY_SIGNALS:
        values = [
            row[key]
            for row in rows
            if 25 <= row["frame"] <= 155 and row.get(key) is not None
        ]
        result[key] = {
            "median": statistics.median(values),
            "peakToPeak": max(values) - min(values),
            "populationStdDev": statistics.pstdev(values),
        }
    return result


def _max_path_separation(rows, start, end):
    return max(
        abs(row["visualization_y"] - row["closest_path_y"])
        for row in rows
        if start <= row["frame"] <= end
    )


def _endpoint_chord_metrics(rows, run, key="torso_center_residual_y"):
    """Describe an endpoint-constrained airborne-body excursion candidate."""

    by_frame = {row["frame"]: row for row in rows}
    start = run["start"]
    end = min(run["end"] + 1, rows[-1]["frame"])
    if end <= start:
        return None
    start_value = by_frame[start][key]
    end_value = by_frame[end][key]
    samples = []
    for frame in range(start, end + 1):
        u = float(frame - start) / float(end - start)
        chord = start_value + (end_value - start_value) * u
        excursion = by_frame[frame][key] - chord
        basis = 4.0 * u * (1.0 - u)
        samples.append((frame, basis, excursion))
    denominator = sum(basis * basis for _frame, basis, _value in samples)
    parabola_peak = (
        sum(basis * value for _frame, basis, value in samples) / denominator
        if denominator
        else 0.0
    )
    errors = [value - parabola_peak * basis for _frame, basis, value in samples]
    return {
        "start": start,
        "landingFrame": end,
        "rawExcursionMinimum": min(value for _frame, _basis, value in samples),
        "rawExcursionMaximum": max(value for _frame, _basis, value in samples),
        "fittedParabolaPeak": parabola_peak,
        "fitRmse": math.sqrt(sum(error * error for error in errors) / len(errors)),
        "fitMaxAbsoluteError": max(abs(error) for error in errors),
    }


def analyze(directory):
    with open(os.path.join(directory, "summary.json"), encoding="utf-8") as handle:
        raw_summary = json.load(handle)
    report = {
        "analysisVersion": 1,
        "phaseDiagnostic": {
            "source": "minimum world-Y of eight contact helper locators minus VisualizationY",
            "clearanceThresholdCm": PAW_CLEARANCE_THRESHOLD_CM,
            "minimumRunFrames": MIN_CLEAR_RUN_FRAMES,
            "warning": "Geometric diagnostic only; not a native contact phase signal.",
        },
        "noJumpBodyMotion": {},
        "jumpCases": {},
        "terrainSeparation": {},
        "nativeSignals": {},
    }
    cases = {item["case"]["name"]: item for item in raw_summary["cases"]}
    for name, compact in cases.items():
        rows = _read_rows(os.path.join(directory, name + ".csv"))
        with open(os.path.join(directory, name + ".json"), encoding="utf-8") as handle:
            metadata = json.load(handle)
        report["nativeSignals"][name] = {
            "contactDataElements": compact["contactDataCount"],
            "pathDataElements": compact["pathDataCount"],
            "contactHelpers": compact["contactHelperCount"],
            "visualizationVersions": metadata.get("visualizationVersions", {}),
        }
        if not compact["case"]["jump"]:
            report["noJumpBodyMotion"][name] = _nojump_metrics(rows)
            continue

        jump_start, jump_end = metadata["jumpTagKeyRange"]
        clear_frames = [
            row["frame"]
            for row in rows
            if row["all_helper_min_y"] - row["visualization_y"]
            > PAW_CLEARANCE_THRESHOLD_CM
        ]
        all_runs = _runs(clear_frames)
        clear_runs = [run for run in all_runs if run["frames"] >= MIN_CLEAR_RUN_FRAMES]
        jump_report = {
            "tagKeyInterval": [jump_start, jump_end],
            "tagIntervalSemantics": "[start,end): jump key at start, default key at end",
            "allPawsClearRuns": clear_runs,
            "airborneTorsoEndpointChordCandidates": [
                _endpoint_chord_metrics(rows, run) for run in clear_runs
            ],
            "discardedShortClearRuns": [
                run for run in all_runs if run["frames"] < MIN_CLEAR_RUN_FRAMES
            ],
            "signals": {
                key: _signal_metrics(rows, key, jump_start, jump_end, clear_runs)
                for key in BODY_SIGNALS
            },
            "visualizationYRange": [
                min(row["visualization_y"] for row in rows),
                max(row["visualization_y"] for row in rows),
            ],
            "maxVisualizationVsClosestPathYErrorDuringTag": _max_path_separation(
                rows, jump_start, jump_end
            ),
        }
        report["jumpCases"][name] = jump_report
        report["terrainSeparation"][name] = {
            "tagInterval": [jump_start, jump_end],
            "maxVisualizationVsClosestPathYError": jump_report[
                "maxVisualizationVsClosestPathYErrorDuringTag"
            ],
        }

    flat = _read_rows(os.path.join(directory, "flat_no_jump.csv"))
    jump = _read_rows(os.path.join(directory, "flat_jump.csv"))
    first_divergence = {}
    for key in (
        "visualization_y",
        "pelvis_residual_y",
        "torso_center_residual_y",
        "gait_centroid_residual_y",
        "all_helper_min_y",
    ):
        for threshold in (0.01, 0.1, 1.0):
            frame = next(
                (
                    left["frame"]
                    for left, right in zip(flat, jump)
                    if abs(left[key] - right[key]) > threshold
                ),
                None,
            )
            first_divergence[f"{key}@{threshold}cm"] = frame
    report["flatJumpVersusNoJumpFirstDivergence"] = first_divergence

    output = os.path.join(directory, "analysis.json")
    with open(output, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    return output, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory")
    arguments = parser.parse_args()
    output_path, result = analyze(os.path.abspath(arguments.directory))
    print(output_path)
    print(json.dumps(result, indent=2, sort_keys=True))
