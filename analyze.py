# analyze.py
# Read the logs of all runs and make the numbers and charts for the report.
#
# Input (on the desktop):
#   runs/<condition>/rep<k>/checkpoint.json   turns the engine really did + narrations
#   runs/<condition>/rep<k>/p*.csv            what each player sent and got back
#
# Numbers for each run:
#   sent          actions the players tried
#   applied       turns the engine saved
#   lost          action with no answer and not saved
#   duplicated    same request_id saved more than one time (extra times)
#   wrong_reply   player was told REJECTED but the action was saved
#   anomalies     lost + duplicated + wrong_reply  (main number)
#   no_narration  saved turns that never got a story text
#   contra_draft  turns where the first LLM text was wrong (validator)
#   contra_final  turns where the text sent to the player was wrong
#   fallbacks     turns where we used the engine facts instead of the LLM
#   lat_mean/p95  time for one action in ms (only answered ones)
#   failover_ms   time of the slowest action that needed a retry
#   fenced        writes refused because the epoch was old
#
# Output: results/runs.csv, results/summary.csv, results/*.png

import collections
import csv
import glob
import json
import os
import statistics as st

import matplotlib
matplotlib.use("Agg")  # no window, only save png
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
INK, MUTED, GRID, BLUE = "#1f2328", "#6e7781", "#d8dee4", "#2f6db5"


def read_player_rows(folder):
    rows = []
    for f in glob.glob(os.path.join(folder, "p*.csv")):
        with open(f) as fh:
            rows += list(csv.DictReader(fh))
    return rows


def analyze_run(folder):
    with open(os.path.join(folder, "checkpoint.json")) as f:
        cp = json.load(f)
    rows = read_player_rows(folder)
    nar = cp["narrations"]

    times_applied = collections.Counter(e["request_id"] for e in cp["log"])
    answered = [r for r in rows if r["status"] != "LOST"]
    lat = sorted(float(r["latency_ms"]) for r in answered)
    retried = [float(r["latency_ms"]) for r in rows if int(r["attempts"]) > 1]

    lost = sum(r["status"] == "LOST" and r["request_id"] not in times_applied for r in rows)
    duplicated = sum(c - 1 for c in times_applied.values() if c > 1)
    wrong_reply = sum(r["status"] in ("REJECTED", "INVALID") and r["request_id"] in times_applied
                      for r in rows)
    return {
        "sent": len(rows),
        "applied": len(cp["log"]),
        "rejected": sum(r["status"] in ("REJECTED", "INVALID") for r in rows),
        "lost": lost,
        "duplicated": duplicated,
        "wrong_reply": wrong_reply,
        "anomalies": lost + duplicated + wrong_reply,
        "no_narration": sum(str(e["turn"]) not in nar for e in cp["log"]),
        "contra_draft": sum(n["contradictions_first"] > 0 for n in nar.values()),
        "contra_final": sum(n["contradictions_final"] > 0 for n in nar.values()),
        "fallbacks": sum(bool(n["fallback"]) for n in nar.values()),
        "lat_mean": round(st.mean(lat), 1) if lat else 0,
        "lat_p95": round(lat[int(0.95 * (len(lat) - 1))], 1) if lat else 0,
        "failover_ms": round(max(retried), 1) if retried else 0,
        "fenced": cp.get("stale_rejected", 0),
        "epoch": cp["epoch"],
    }


def style(ax, title, ylabel):
    ax.set_title(title, color=INK, fontsize=11, loc="left")
    ax.set_ylabel(ylabel, color=MUTED)
    ax.tick_params(colors=MUTED)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def bar_chart(summary, metric, title, ylabel, fname):
    names = list(summary)
    means = [summary[n][metric + "_mean"] for n in names]
    stds = [summary[n][metric + "_std"] for n in names]
    lower = [min(m, s) for m, s in zip(means, stds)]  # error bar don't go under 0
    fig, ax = plt.subplots(figsize=(6.4, 3.4), dpi=150)
    ax.bar(names, means, yerr=[lower, stds], color=BLUE, width=0.55, capsize=4,
           error_kw={"ecolor": MUTED, "linewidth": 1})
    for i, m in enumerate(means):
        ax.text(i + 0.30, m, f"{m:g}", ha="left", va="bottom", color=INK, fontsize=9)
    style(ax, title, ylabel)
    ax.tick_params(axis="x", labelsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(RES, fname))
    plt.close(fig)


def latency_chart(folder, fname, title):
    rows = sorted(read_player_rows(folder), key=lambda r: float(r["start"]))
    if not rows:
        return
    t0 = float(rows[0]["start"])
    xs = [float(r["start"]) - t0 for r in rows]
    ys = [float(r["latency_ms"]) / 1000 for r in rows]
    fig, ax = plt.subplots(figsize=(6.4, 3.2), dpi=150)
    ax.plot(xs, ys, color=BLUE, linewidth=2, marker="o", markersize=4)
    fx = [x for x, r in zip(xs, rows) if int(r["attempts"]) > 1]
    fy = [y for y, r in zip(ys, rows) if int(r["attempts"]) > 1]
    if fx:
        ax.scatter(fx, fy, s=60, facecolors="white", edgecolors=INK, zorder=3,
                   label="action that needed a failover")
        ax.legend(frameon=False, fontsize=8, labelcolor=INK)
    style(ax, title, "latency (s)")
    ax.set_xlabel("time since start of run (s)", color=MUTED)
    fig.tight_layout()
    fig.savefig(os.path.join(RES, fname))
    plt.close(fig)


def main():
    os.makedirs(RES, exist_ok=True)
    per_run = []
    for cond_dir in sorted(glob.glob(os.path.join(HERE, "runs", "*_*"))):
        for rep_dir in sorted(glob.glob(os.path.join(cond_dir, "rep*"))):
            if os.path.exists(os.path.join(rep_dir, "checkpoint.json")):
                per_run.append({"condition": os.path.basename(cond_dir),
                                "rep": os.path.basename(rep_dir), **analyze_run(rep_dir)})
    if not per_run:
        print("no runs found")
        return

    with open(os.path.join(RES, "runs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(per_run[0]))
        w.writeheader()
        w.writerows(per_run)

    # mean and std for each condition
    keys = [k for k in per_run[0] if k not in ("condition", "rep")]
    summary = {}
    for cond in dict.fromkeys(r["condition"] for r in per_run):
        rs = [r for r in per_run if r["condition"] == cond]
        summary[cond] = {"runs": len(rs)}
        for k in keys:
            vals = [r[k] for r in rs]
            summary[cond][k + "_mean"] = round(st.mean(vals), 2)
            summary[cond][k + "_std"] = round(st.stdev(vals), 2) if len(vals) > 1 else 0.0

    with open(os.path.join(RES, "summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["condition", "runs"] + [f"{k}_{x}" for k in keys for x in ("mean", "std")])
        for cond, s in summary.items():
            w.writerow([cond, s["runs"]] + [s[f"{k}_{x}"] for k in keys for x in ("mean", "std")])

    # print a small table
    cols = ["applied", "anomalies", "lost", "duplicated", "wrong_reply", "no_narration",
            "contra_draft", "contra_final", "lat_mean", "failover_ms", "fenced"]
    print(f"{'condition':16}" + "".join(f"{c:>15}" for c in cols))
    for cond, s in summary.items():
        print(f"{cond:16}" + "".join(f"{s[c + '_mean']:>8} +-{s[c + '_std']:<5}" for c in cols))

    bar_chart(summary, "anomalies", "Lost + duplicated + wrongly answered turns per run",
              "turns", "anomalies.png")
    bar_chart(summary, "duplicated", "Duplicated turns per run (mean, std)", "turns",
              "duplicated.png")
    bar_chart(summary, "lat_mean", "Mean latency per action (mean, std)", "ms", "latency.png")
    bar_chart(summary, "contra_draft", "LLM texts that contradict the state, per run", "turns",
              "contradictions.png")
    for cond in ("C_dedup_crash", "B_naive_crash"):
        d = os.path.join(HERE, "runs", cond, "rep1")
        if os.path.isdir(d):
            latency_chart(d, f"timeline_{cond}.png", f"Latency of each action, {cond} rep1")
    print(f"\nsaved in {RES}: runs.csv, summary.csv, *.png")


if __name__ == "__main__":
    main()
