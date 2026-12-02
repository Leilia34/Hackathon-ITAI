"""Summarize benchmark CSVs and create presentation-ready PNG charts."""

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent
METHODS = {"reference_auto": ("Reference (automatic)", "automatic"),
           "reference_explicit": ("Reference (explicit)", "explicit"),
           "team": ("Team solver", "explicit")}
METRICS = ("distance_km", "makespan_minutes", "runtime_ms")
ORDER = ("edge", "easy", "medium", "hard")


def load_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"case_id", "difficulty", "period", "method", "path_mode",
                    "status", "complete", *METRICS}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"Missing columns: {required - set(reader.fieldnames or [])}")
        rows = list(reader)
    if not rows:
        raise ValueError("No benchmark rows")
    seen, metadata = set(), {}
    for row in rows:
        case_id, method = row["case_id"], row["method"]
        key = (case_id, method)
        if not case_id or key in seen:
            raise ValueError(f"Empty or duplicate case/method: {key}")
        seen.add(key)
        if method not in METHODS or row["path_mode"] != METHODS[method][1]:
            raise ValueError(f"Unexpected method/path mode: {key}")
        meta = (row["difficulty"], row["period"])
        if metadata.setdefault(case_id, meta) != meta:
            raise ValueError(f"Conflicting case metadata: {case_id}")
        if row["status"] not in ("ok", "incomplete", "error"):
            raise ValueError(f"Invalid status: {key}")
        flag = row["complete"].strip().lower()
        if flag not in ("true", "false") or (flag == "true") != (row["status"] == "ok"):
            raise ValueError(f"Inconsistent completion flag: {key}")
        if row["status"] == "ok":
            for metric in METRICS:
                value = float(row[metric])
                if not math.isfinite(value) or value < 0:
                    raise ValueError(f"Invalid {metric}: {key}")
                row[metric] = value
    return rows


def groups(rows, field):
    names = {r[field] for r in rows}
    order = ORDER if field == "difficulty" else ("morning", "daytime", "evening", "night")
    return [g for g in order if g in names] + sorted(names - set(order))


def summarize(rows):
    methods, pairs = [], []
    for dimension in ("overall", "difficulty", "period"):
        names = ["all"] if dimension == "overall" else groups(rows, dimension)
        for name in names:
            subset = [r for r in rows if dimension == "overall" or r[dimension] == name]
            for method in METHODS:
                selected = [r for r in subset if r["method"] == method]
                if not selected:
                    continue
                valid = [r for r in selected if r["status"] == "ok"]
                item = {"dimension": dimension, "group": name, "method": method,
                        "cases": len(selected), "complete": len(valid),
                        "incomplete": sum(r["status"] == "incomplete" for r in selected),
                        "errors": sum(r["status"] == "error" for r in selected),
                        "completion_percent": 100 * len(valid) / len(selected)}
                for metric in METRICS:
                    item[f"mean_{metric}"] = mean(r[metric] for r in valid) if valid else None
                    item[f"median_{metric}"] = median(r[metric] for r in valid) if valid else None
                methods.append(item)
            # Pair exactly the same scenarios, only when both explicit replays complete.
            team = {r["case_id"]: r for r in subset if r["method"] == "team"}
            ref = {r["case_id"]: r for r in subset if r["method"] == "reference_explicit"}
            if not team or not ref:
                continue
            common = team.keys() & ref.keys()
            valid_ids = sorted(c for c in common if team[c]["status"] == ref[c]["status"] == "ok")
            item = {"dimension": dimension, "group": name, "team_cases": len(team),
                    "reference_cases": len(ref), "common_cases": len(common),
                    "paired_complete_cases": len(valid_ids)}
            for metric in METRICS[:2]:
                a = sum(team[c][metric] for c in valid_ids)
                b = sum(ref[c][metric] for c in valid_ids)
                item[f"team_mean_{metric}"] = a / len(valid_ids) if valid_ids else None
                item[f"reference_mean_{metric}"] = b / len(valid_ids) if valid_ids else None
                item[f"reduction_percent_{metric}"] = 100 * (b - a) / b if valid_ids and b else None
            pairs.append(item)
    return methods, pairs


def save_csv(path, rows):
    if rows:
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    elif path.exists():
        path.unlink()


def create_charts(methods, pairs, folder):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    def save(fig, ax, name, ylabel, title):
        ax.set_ylabel(ylabel)
        ax.set_title(title, pad=14)
        ax.grid(axis="y", alpha=0.25)
        ax.set_axisbelow(True)
        ax.spines[["top", "right"]].set_visible(False)
        fig.tight_layout()
        fig.savefig(folder / name, dpi=220, bbox_inches="tight")
        plt.close(fig)

    overall = [r for r in methods if r["dimension"] == "overall"]
    fig, ax = plt.subplots(figsize=(8, 4.5))
    labels = [METHODS[r["method"]][0] for r in overall]
    bars = ax.bar(labels, [r["completion_percent"] for r in overall])
    ax.bar_label(bars, labels=[f"{r['complete']}/{r['cases']}" for r in overall], padding=4)
    ax.set_ylim(0, 115)
    save(fig, ax, "completion_rate.png", "Completed cases (%)", "Solution completion — all attempted cases")

    paired = [r for r in pairs if r["dimension"] == "difficulty" and r["paired_complete_cases"]]
    selected = [r for r in methods if r["dimension"] == "difficulty"]
    for metric, name, unit in (("distance_km", "distance", "km"),
                               ("makespan_minutes", "makespan", "min")):
        if paired:
            fig, ax = plt.subplots(figsize=(8, 4.5))
            x = list(range(len(paired)))
            for offset, prefix, label in ((-0.19, "reference", "Reference (explicit)"), (0.19, "team", "Team solver")):
                bars = ax.bar([i + offset for i in x], [r[f"{prefix}_mean_{metric}"] for r in paired], 0.36, label=label)
                ax.bar_label(bars, fmt="%.1f", fontsize=8, padding=3)
            ax.set_xticks(x, [f"{r['group'].title()}\n(n={r['paired_complete_cases']})" for r in paired])
            ax.legend()
            ax.margins(y=0.18)
            save(fig, ax, f"paired_{name}.png", unit, f"Mean {name} — paired complete cases")
        elif len(overall) == 1:
            valid = [r for r in selected if r["complete"]]
            if not valid:
                continue
            fig, ax = plt.subplots(figsize=(8, 4.5))
            bars = ax.bar([f"{r['group'].title()}\n(n={r['complete']})" for r in valid],
                          [r[f"mean_{metric}"] for r in valid])
            ax.bar_label(bars, fmt="%.1f", padding=4)
            ax.margins(y=0.16)
            save(fig, ax, f"{name}_by_difficulty.png", unit,
                 f"Mean {name} — {METHODS[overall[0]['method']][0]}")

    # Runtime includes evaluation and, for the explicit reference, route conversion.
    # Plot each method's own successful runs, without claiming paired speedup.
    fig, ax = plt.subplots(figsize=(8, 4.5))
    names = list(dict.fromkeys(r["group"] for r in selected))
    for method in METHODS:
        valid = {r["group"]: r for r in selected if r["method"] == method and r["complete"]}
        if valid:
            ax.plot(names, [valid[g]["median_runtime_ms"] if g in valid else math.nan for g in names],
                    marker="o", label=METHODS[method][0])
    if any(r["complete"] for r in selected):
        ax.legend()
        save(fig, ax, "runtime_by_difficulty.png", "Median runtime (ms)", "Measured pipeline runtime — completed runs")
    else:
        plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "results/compare/metrics.csv")
    parser.add_argument("--output-dir", type=Path, help="Default: analysis/ next to the input CSV")
    parser.add_argument("--no-plots", action="store_true", help="Write only CSV and JSON (no matplotlib needed)")
    args = parser.parse_args(argv)
    try:
        rows = load_rows(args.input)
        methods, pairs = summarize(rows)
        folder = args.output_dir or args.input.parent / "analysis"
        folder.mkdir(parents=True, exist_ok=True)
        save_csv(folder / "method_summary.csv", methods)
        save_csv(folder / "paired_comparison.csv", pairs)
        (folder / "analysis_summary.json").write_text(json.dumps({"methods": methods, "paired_comparison": pairs},
                                                                  indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for r in methods:
            if r["dimension"] == "overall":
                print(f"{r['method']}: {r['complete']}/{r['cases']} complete; {r['incomplete']} incomplete; {r['errors']} errors")
        for r in pairs:
            if r["dimension"] != "overall":
                continue
            print(f"Paired complete cases: {r['paired_complete_cases']}/{r['common_cases']} common cases")
            for metric in METRICS[:2]:
                value = r[f"reduction_percent_{metric}"]
                print(f"{metric} reduction: {value:.2f}%" if value is not None else f"{metric} reduction: N/A")
        if not pairs:
            print("No explicit team/reference comparison available.")
        if not args.no_plots:
            try:
                create_charts(methods, pairs, folder)
            except ImportError as exc:
                raise ValueError("Charts need matplotlib. Run python -m pip install matplotlib or use --no-plots") from exc
        print(f"Analysis: {folder.resolve()}")
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"Analysis error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
