"""Block 2 — Replicate & OFAT gap attribution.

Run 0 (Local) team harness / local sim / team model
Run 1         REF harness  / local sim / team model     Δ_Harness   = Run1 - Run0
Run 2         ref harness  / REF sim   / team model     Δ_Simulator = Run2 - Run1
Run 3 (Ref)   ref harness  / ref sim   / REF model      Δ_Model     = Run3 - Run2

All four runs MUST use the same task-id file, the same n_trials and finish without hitting the budget cap,
otherwise the attribution is not causal. Scores are computed on integer PASS COUNTS (final attempt of every
(task, trial)), so that Δs add up EXACTLY to the gap — never on rounded floats.
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from eval_runner import run as run_eval  # noqa: E402

from .common import REPORTS, RUNS, SLICES, read_jsonl, write_csv  # noqa: E402

FACTORS = ("harness", "simulator", "model")
DELTA_NAMES = {"harness": "Δ_Harness", "simulator": "Δ_Simulator", "model": "Δ_Model"}
OFAT_COLUMNS = ["run", "harness", "simulator", "model", "changed_factor", "task_set_sha256", "trials", "passes",
                "pass_1", "delta_passes", "delta_pass_1", "attribution"]


def build_ofat_plan(local: dict | None = None, ref: dict | None = None) -> list[dict]:
    """Return the 4 run configs. Each item: {"run": str, "harness", "simulator", "model", "changed_factor"}.
    Run names: "Run 0 (Local)", "Run 1", "Run 2", "Run 3 (Ref)". ``changed_factor`` is None for Run 0, then the
    factor switched from local to ref, in FACTORS order."""
    local = local or {"harness": "team", "simulator": "local", "model": "team"}
    ref = ref or {"harness": "ref", "simulator": "ref", "model": "ref"}
    # TODO(Block 2.1 – OFAT plan): switch one factor at a time, in FACTORS order
    current = {
        factor: local[factor]
        for factor in FACTORS
    }

    plan = [{
        "run": "Run 0 (Local)",
        **current,
        "changed_factor": None,
    }]

    for i, factor in enumerate(FACTORS, start=1):
        current = dict(current)
        current[factor] = ref[factor]

        run_name = (
            "Run 3 (Ref)"
            if i == len(FACTORS)
            else f"Run {i}"
        )

        plan.append({
            "run": run_name,
            **current,
            "changed_factor": factor,
        })

    return plan


def validate_ofat_plan(plan: list[dict]) -> list[str]:
    """Return problems (empty == valid OFAT). A valid plan:
      * has len(FACTORS) + 1 runs and Run 0 has changed_factor None;
      * between run i-1 and run i EXACTLY one of FACTORS differs, and it equals plan[i]["changed_factor"];
      * every factor is changed exactly once (so the last run differs from Run 0 in every factor)."""
    # TODO(Block 2.2 – validate plan): detect confounded or incomplete plans
    problems = []

    if len(plan) != len(FACTORS) + 1:
        return ["Invalid number of OFAT runs"]

    for i, config in enumerate(plan):
        for factor in FACTORS:
            if factor not in config:
                problems.append(
                    f"Run {i}: missing factor {factor}"
                )

    if problems:
        return problems

    if plan[0].get("changed_factor") is not None:
        problems.append(
            "Run 0 must have changed_factor=None"
        )

    changed = []

    for i in range(1, len(plan)):
        previous = plan[i - 1]
        current = plan[i]

        differences = [
            factor
            for factor in FACTORS
            if previous[factor] != current[factor]
        ]

        if len(differences) != 1:
            problems.append(
                f"Run {i}: expected one changed factor, "
                f"found {differences}"
            )
            continue

        factor = differences[0]
        changed.append(factor)

        if current.get("changed_factor") != factor:
            problems.append(
                f"Run {i}: changed_factor mismatch"
            )

    if sorted(changed) != sorted(FACTORS):
        problems.append(
            "Every factor must change exactly once"
        )

    return problems


def final_attempts(records: list[dict]) -> dict[tuple[str, int], dict]:
    """{(task_id, trial): record of the LAST attempt (highest attempt index)} — earlier attempts are retries."""
    # TODO(Block 2.3 – final attempts): keep the last attempt of every (task, trial)
    final = {}

    for record in records:
        key = (
            record["task_id"],
            record["trial"],
        )

        if (
            key not in final
            or record["attempt"] > final[key]["attempt"]
        ):
            final[key] = record

    return final


def score(records: list[dict]) -> tuple[int, int]:
    """(passes, trials) over final attempts; a trial whose final attempt is 'error' counts as a failure."""
    fin = final_attempts(records)
    return sum(r["status"] == "pass" for r in fin.values()), len(fin)


def run_ofat(task_ids_file: Path, n_trials: int, budget_per_run: float, out_root: Path,
             plan: list[dict] | None = None) -> list[dict]:
    """Execute the plan with eval_runner.run (benchmark tau2-bench-retail) — one sub-directory per run named
    ``run{i}_h-<harness>_s-<sim>_m-<model>`` — and return
    [{**plan_item, "summary": summary_dict, "records": records}, ...].

    Raise ValueError if the plan is invalid, if any run stopped early (budget), or if the runs do not cover the
    IDENTICAL set of (task_id, trial) pairs (compare the sets from the logs, not only the summaries)."""
    plan = plan or build_ofat_plan()
    # TODO(Block 2.4 – run OFAT): run the 4 configs and prove they cover the same (task, trial) pairs
    problems = validate_ofat_plan(plan)

    if problems:
        raise ValueError("; ".join(problems))

    task_data = json.loads(
        Path(task_ids_file).read_text(encoding="utf-8")
    )

    task_ids = (
        task_data["task_ids"]
        if isinstance(task_data, dict)
        else task_data
    )

    expected_pairs = {
        (task_id, trial)
        for task_id in task_ids
        for trial in range(n_trials)
    }

    results = []
    reference_pairs = None

    for i, config in enumerate(plan):
        harness = config["harness"]
        simulator = config["simulator"]
        model = config["model"]

        out_dir = Path(out_root) / (
            f"run{i}_h-{harness}"
            f"_s-{simulator}"
            f"_m-{model}"
        )

        summary = run_eval(
            benchmark="tau2-bench-retail",
            task_ids_file=task_ids_file,
            n_trials=n_trials,
            max_budget_usd=budget_per_run,
            output_dir=out_dir,
            harness=harness,
            simulator=simulator,
            model=model,
        )

        if summary.get("stopped_early"):
            raise ValueError(
                f"{config['run']} stopped early: budget cap"
            )

        records = read_jsonl(
            out_dir / "results.jsonl"
        )

        pairs = set(final_attempts(records))

        if pairs != expected_pairs:
            raise ValueError(
                f"{config['run']}: incomplete task/trial coverage"
            )

        if reference_pairs is None:
            reference_pairs = pairs

        elif pairs != reference_pairs:
            raise ValueError(
                f"{config['run']}: task/trial pairs differ"
            )

        results.append({
            **config,
            "summary": summary,
            "records": records,
        })

    return results


def attribution_table(results: list[dict], reference: dict) -> list[dict]:
    """Rows (keys = OFAT_COLUMNS) for the 4 runs, then 3 summary rows whose ``run`` is
    "Gap (Run 3 - Run 0)", "Reference (GV)" and "Replication residual (Ref - Run 3)".

    Per run: trials, passes, pass_1 = passes / trials (round 4); for Run i>0 delta_passes = passes_i - passes_{i-1},
    delta_pass_1 = delta_passes / trials (round 4) and attribution = DELTA_NAMES[changed_factor]; Run 0 leaves the
    delta columns empty. The Gap row carries delta_passes = passes_3 - passes_0 (+ delta_pass_1).
    The Reference row carries reference["passes"], reference["trials"], reference["pass_1"].
    The residual row carries delta_passes = reference passes - passes_3 (+ delta_pass_1).
    Raise AssertionError if sum(run deltas) != gap (integers!) or if the trials/task_set differ from the reference.
    """
    # TODO(Block 2.5 – attribution table): pass counts, deltas, gap, reference and residual rows
    assert len(results) == 4, "Expected four OFAT runs"

    rows = []
    previous_passes = None
    total_delta = 0

    expected_trials = reference["trials"]
    expected_sha = reference["task_set_sha256"]

    assert expected_trials > 0

    for result in results:
        passes, trials = score(result["records"])
        task_sha = result["summary"]["task_set_sha256"]

        assert trials == expected_trials, "Trial count mismatch"
        assert task_sha == expected_sha, "Task set mismatch"

        row = {column: "" for column in OFAT_COLUMNS}

        row.update({
            "run": result["run"],
            "harness": result["harness"],
            "simulator": result["simulator"],
            "model": result["model"],
            "changed_factor": result["changed_factor"],
            "task_set_sha256": task_sha,
            "trials": trials,
            "passes": passes,
            "pass_1": round(passes / trials, 4),
        })

        if previous_passes is not None:
            delta = passes - previous_passes
            total_delta += delta

            row.update({
                "delta_passes": delta,
                "delta_pass_1": round(delta / trials, 4),
                "attribution": DELTA_NAMES[
                    result["changed_factor"]
                ],
            })

        rows.append(row)
        previous_passes = passes

    gap = rows[3]["passes"] - rows[0]["passes"]

    assert total_delta == gap, "OFAT deltas do not sum"

    gap_row = {column: "" for column in OFAT_COLUMNS}
    gap_row.update({
        "run": "Gap (Run 3 - Run 0)",
        "task_set_sha256": expected_sha,
        "trials": expected_trials,
        "delta_passes": gap,
        "delta_pass_1": round(
            gap / expected_trials, 4
        ),
    })

    reference_row = {
        column: "" for column in OFAT_COLUMNS
    }

    reference_row.update({
        "run": "Reference (GV)",
        "task_set_sha256": expected_sha,
        "trials": expected_trials,
        "passes": reference["passes"],
        "pass_1": reference["pass_1"],
    })

    residual = (
        reference["passes"] - rows[3]["passes"]
    )

    residual_row = {
        column: "" for column in OFAT_COLUMNS
    }

    residual_row.update({
        "run": "Replication residual (Ref - Run 3)",
        "task_set_sha256": expected_sha,
        "trials": expected_trials,
        "delta_passes": residual,
        "delta_pass_1": round(
            residual / expected_trials, 4
        ),
    })

    rows.extend([
        gap_row,
        reference_row,
        residual_row,
    ])

    return rows


def plot_waterfall(rows: list[dict], path: Path) -> None:
    """Waterfall: Run 0 total bar, one floating bar per Δ (blue = gain, red = loss), Run 3 total bar,
    dashed line at the reference score. Values are pass^1 in [0, 1]."""
    runs = [r for r in rows if r["run"].startswith("Run")]
    ref = next(r for r in rows if r["run"] == "Reference (GV)")
    ink, ink2, grid, gain, loss, total = "#191919", "#666666", "#e6e6e6", "#257de0", "#ec4647", "#8a8a8a"
    labels, bottoms, heights, colors, texts = [], [], [], [], []
    labels.append("Run 0\n(Local)")
    bottoms.append(0)
    heights.append(runs[0]["pass_1"])
    colors.append(total)
    texts.append(f"{runs[0]['pass_1']:.2f}")
    level = runs[0]["passes"]
    trials = runs[0]["trials"]
    for r in runs[1:]:
        d = r["delta_passes"]
        start = level / trials
        level += d
        labels.append(r["attribution"].replace("Δ_", "Δ "))
        bottoms.append(min(start, level / trials))
        heights.append(abs(d) / trials)
        colors.append(gain if d >= 0 else loss)
        texts.append(f"{d / trials:+.2f}")
    labels.append("Run 3\n(Ref)")
    bottoms.append(0)
    heights.append(runs[-1]["pass_1"])
    colors.append(total)
    texts.append(f"{runs[-1]['pass_1']:.2f}")

    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=150)
    x = range(len(labels))
    ax.bar(x, heights, bottom=bottoms, color=colors, width=0.55, edgecolor="white", linewidth=2)
    for i, (b, h, t) in enumerate(zip(bottoms, heights, texts)):
        ax.text(i, b + h + 0.015, t, ha="center", va="bottom", fontsize=9, color=ink)
    lv = runs[0]["pass_1"]
    for i, r in enumerate(runs[1:], start=1):
        ax.plot([i - 1 + 0.275, i - 0.275], [lv, lv], color=ink2, linewidth=0.8)
        lv = r["pass_1"]
    ax.plot([len(runs) - 1 + 0.275, len(runs) - 0.275], [lv, lv], color=ink2, linewidth=0.8)
    ax.axhline(ref["pass_1"], color=ink2, linestyle="--", linewidth=1)
    ax.text(-0.4, ref["pass_1"] + 0.012, f"GV reference {ref['pass_1']:.2f}", ha="left", va="bottom",
            fontsize=8, color=ink2)
    ax.set_xticks(list(x), labels, fontsize=9, color=ink)
    ax.set_ylim(0, 1.08)
    ax.set_ylabel("pass^1 (same task ids, final attempts)", fontsize=9, color=ink2)
    ax.set_title("OFAT gap attribution — tau2-bench-lite retail", fontsize=11, color=ink, loc="left")
    ax.yaxis.grid(True, color=grid, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(grid)
    from matplotlib.patches import Patch
    handles = [Patch(color=total, label="absolute score"), Patch(color=gain, label="gain (Δ > 0)")]
    if any(r["delta_passes"] < 0 for r in runs[1:]):
        handles.append(Patch(color=loss, label="loss (Δ < 0)"))
    ax.legend(handles=handles, frameon=False, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.14),
              ncol=len(handles))
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def commentary(rows: list[dict]) -> str:
    """One technical paragraph (English or Vietnamese) that MUST state:
      * Run 0 and Run 3 pass^1 and the total gap in percentage points;
      * every Δ with its sign and its share of the gap (in %);
      * the LARGEST layer (by |Δ|) and that fixing it is priority #1;
      * the replication residual vs the GV reference.
    The grader checks that the largest layer's name (Harness / Simulator / Model) appears in the sentence that
    contains "priority #1"."""
    # TODO(Block 2.6 – commentary): one paragraph naming the largest layer as priority #1
    runs = [
        row for row in rows
        if row["run"].startswith("Run")
    ]

    reference = next(
        row for row in rows
        if row["run"] == "Reference (GV)"
    )

    residual = next(
        row for row in rows
        if row["run"].startswith("Replication residual")
    )

    trials = runs[0]["trials"]

    gap = (
        runs[-1]["passes"] - runs[0]["passes"]
    )

    gap_pp = gap / trials * 100

    parts = [
        f"Run 0 đạt pass^1={runs[0]['pass_1']:.2%} "
        f"và Run 3 đạt pass^1={runs[-1]['pass_1']:.2%}, "
        f"với tổng chênh lệch {gap_pp:+.2f} điểm phần trăm"
    ]

    for row in runs[1:]:
        delta = row["delta_passes"]
        layer = row["changed_factor"].capitalize()

        share = (
            f"{delta / gap * 100:+.2f}%"
            if gap != 0
            else "không xác định (gap = 0)"
        )

        parts.append(
            f"Δ_{layer}={delta / trials * 100:+.2f} "
            f"điểm phần trăm, "
            f"chiếm {share} tổng chênh lệch"
        )

    largest = max(
        runs[1:],
        key=lambda row: abs(row["delta_passes"])
    )

    layer = largest["changed_factor"].capitalize()

    parts.append(
        f"{layer} có mức ảnh hưởng tuyệt đối lớn nhất "
        f"({largest['delta_passes']:+d} lượt PASS), "
        f"do đó cải thiện {layer} là priority #1"
    )

    residual_pp = (
        residual["delta_passes"] / trials * 100
    )

    parts.append(
        f"Điểm tham chiếu của GV là "
        f"{reference['pass_1']:.2%}, "
        f"với replication residual "
        f"{residual_pp:+.2f} điểm phần trăm"
    )

    return ". ".join(parts) + "."


def run_block2(n_trials: int = 2, budget_per_run: float = 15.0) -> dict:
    task_file = SLICES / "retail_dev_task_ids.json"
    reference = json.loads((SLICES / "reference_score.json").read_text())
    results = run_ofat(task_file, n_trials, budget_per_run, RUNS / "ofat")
    rows = attribution_table(results, reference)
    write_csv(REPORTS / "ofat_attribution.csv", rows, OFAT_COLUMNS)
    plot_waterfall(rows, REPORTS / "waterfall_gap.png")
    text = commentary(rows)
    (REPORTS / "ofat_commentary.md").write_text(text + "\n", encoding="utf-8")
    return {"rows": rows, "commentary": text}
