"""Block 3.4 — build, validate and freeze baseline_manifest.yaml (Gate 4)."""
from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .common import BENCH_DIR, CONFIG, HARNESS_DIR, ROOT, SLICES, load_yaml
from .preflight import check_lockfile, sha256_file, tree_sha256, verify_harness_pin

SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ICT = timezone(timedelta(hours=7))


def harness_commit_sha(path: Path = HARNESS_DIR) -> dict:
    """Commit SHA of the team harness.
    * inside a git work tree whose top level is this lab folder: ``git rev-parse HEAD`` + ``dirty`` =
      (``git status --porcelain -- <path>`` non-empty), source "git";
    * otherwise (e.g. a zip hand-out, or the lab unpacked inside some unrelated outer repository whose HEAD says
      nothing about this harness): sha1 of the tree_sha256 string of the harness folder, source "content-sha1",
      dirty False.
    Return {"sha": 40-hex, "source": ..., "dirty": bool}."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=path, capture_output=True, text=True,
                             check=True).stdout.strip()
        if Path(top).resolve() != ROOT.resolve():
            raise subprocess.CalledProcessError(1, "git")
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=path, capture_output=True,
                               text=True, check=True).stdout.strip() != ""
        if SHA1_RE.match(sha):
            return {"sha": sha, "source": "git", "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        pass
    return {"sha": hashlib.sha1(tree_sha256(path).encode()).hexdigest(), "source": "content-sha1", "dirty": False}


def compute_budget_cap(full_run_cost_usd: float, sprint_plan: dict) -> float:
    """Hard budget cap for N21-N23 = full_run_cost x (sum of sprint full_runs + regression_runs) x (1 + safety_margin),
    rounded UP to the next cent (beware float noise: round to 6 decimals before the ceiling)."""
    # TODO(Block 3.13 – budget cap N21-N23): round up to the cent without float noise
    sprint_runs = sum(
        sprint["full_runs"]
        for sprint in sprint_plan["sprints"].values()
    )

    total_runs = (
        sprint_runs + sprint_plan["regression_runs"]
    )

    budget = (
        full_run_cost_usd
        * total_runs
        * (1 + sprint_plan["safety_margin"])
    )

    return math.ceil(round(budget, 6) * 100) / 100


def build_manifest(team_name: str, baseline: dict, exclusions: list[dict], k: int, n_trials: int,
                   harness: str = "team", simulator: str = "ref", model: str = "team",
                   frozen_at: str | None = None) -> dict:
    """Assemble the manifest following the template in the lab guide (same keys, same order).

    * benchmark.repo_commit_sha  <- PIN.json commit_sha (only if the tree hash still matches PIN.json, else raise)
    * benchmark.task_ids_sha256  <- sha256 of the ORIGINAL slices/retail_dev_task_ids.json (must match SHA256SUMS)
    * benchmark.total_tasks      <- number of ids in that file; also add evaluated_tasks (after exclusions)
    * harness.git_commit_sha     <- harness_commit_sha() (the team's own commit) + sha_source + dirty
    * harness.release_sha / release_tree_match <- agent_harness/PIN.json and verify_harness_pin(HARNESS_DIR)
    * harness.system_prompt_sha256 <- sha256 of the prompt file of the harness used for the baseline
    * models.*                   <- SNAPSHOT ids (never aliases) + params from config/models.yaml
    * protocol.hard_budget_cap_usd_n21_n23 <- compute_budget_cap(baseline full_run_cost_usd, sprint_plan)
    * baseline_metrics           <- rounded: rates 4 d.p., USD 4 d.p., seconds 2 d.p.
    * environment                <- python version, requirements.lock sha256 and the INSTALLED versions
                                    (check_lockfile); refuse to build if the lockfile check fails
    """
    registry = load_yaml(CONFIG / "models.yaml")
    guard = load_yaml(CONFIG / "eval_config.yaml")["guardrails"]
    pin = json.loads((BENCH_DIR / "PIN.json").read_text())
    rel = baseline["reliability"]
    econ = baseline["economics"]
    # TODO(Block 3.14 – build manifest): fill every field; refuse an unpinned benchmark or a wrong lockfile
    # Verify benchmark integrity
    if tree_sha256(BENCH_DIR) != pin["tree_sha256"]:
        raise ValueError("Benchmark tree does not match PIN.json")

    from .preflight import verify_checksums

    checksums = verify_checksums(SLICES / "SHA256SUMS")

    if not checksums or not all(checksums.values()):
        raise ValueError("Original slice checksum mismatch")

    # Verify installed dependencies
    lock_path = ROOT / "requirements.lock"
    lock = check_lockfile(lock_path)

    if not lock["ok"]:
        raise ValueError(
            f"Lockfile mismatch: {lock['mismatches']}"
        )

    # Original benchmark task IDs
    task_file = SLICES / "retail_dev_task_ids.json"

    task_data = json.loads(
        task_file.read_text(encoding="utf-8")
    )

    task_ids = (
        task_data["task_ids"]
        if isinstance(task_data, dict)
        else task_data
    )

    # Harness information
    commit = harness_commit_sha()
    release = verify_harness_pin(HARNESS_DIR)

    prompt_path = ROOT / registry["harnesses"][
        harness
    ]["system_prompt"]

    # Resolve aliases to immutable snapshots
    target = registry["targets"][model]
    user_sim = registry["simulators"][simulator]

    # Compute the future evaluation budget
    sprint_plan = load_yaml(
        CONFIG / "sprint_plan.yaml"
    )

    budget_cap = compute_budget_cap(
        econ["full_run_cost_usd"],
        sprint_plan
    )

    return {
        "team_name": team_name,

        "frozen_at": frozen_at or datetime.now(
            ICT
        ).isoformat(timespec="seconds"),

        "benchmark": {
            "name": "tau2-bench-retail",
            "repo_commit_sha": pin["commit_sha"],
            "task_ids_sha256": sha256_file(task_file),
            "total_tasks": len(task_ids),
            "evaluated_tasks": rel["N_tasks"],
            "audit_exclusions": exclusions,
        },

        "harness": {
            "git_commit_sha": commit["sha"],
            "sha_source": commit["source"],
            "dirty": commit["dirty"],
            "release_sha": release["release_sha"],
            "release_tree_match": release["ok"],
            "system_prompt_sha256": sha256_file(
                prompt_path
            ),
        },

        "models": {
            "target_model": target["snapshot"],
            "target_model_params": target["params"],
            "user_simulator": user_sim["snapshot"],
            "user_simulator_params": user_sim["params"],
        },

        "protocol": {
            "k": k,
            "n_trials": n_trials,
            "max_turns": guard["max_turns"],
            "request_timeout_sec": guard[
                "request_timeout_sec"
            ],
            "max_retries": guard["max_retries"],
            "hard_budget_cap_usd_n21_n23": budget_cap,
        },

        "baseline_metrics": {
            "pass_1": round(rel["pass_1"], 4),
            "pass_k": round(rel["pass_k"], 4),

            "ci_95_pass_k": [
                round(x, 4)
                for x in rel["pass_k_bootstrap_ci"]
            ],

            "cost_per_solved_task_usd": round(
                econ["cost_per_solved_task_usd"], 4
            ),

            "latency_per_solved_task_sec": round(
                econ["latency_per_solved_task_sec"], 2
            ),

            "p95_latency_sec": round(
                econ["p95_latency_sec"], 2
            ),

            "eval_overhead_usd": round(
                econ["eval_overhead_usd"], 4
            ),
        },

        "environment": {
            "python_version": lock["python"],
            "requirements_lock_sha256": sha256_file(
                lock_path
            ),
            "packages": lock["packages"],
        },
    }


def validate_manifest(m: dict) -> list[str]:
    """Gate 4 checks. Return problems (empty == OK):
      * team_name set and not a template placeholder (contains '<' or '>');
      * frozen_at parses as ISO-8601 WITH a timezone offset;
      * benchmark.repo_commit_sha and harness.git_commit_sha are 40 lowercase hex;
        benchmark.task_ids_sha256 and harness.system_prompt_sha256 are 64 lowercase hex;
      * models.target_model / models.user_simulator present and contain neither 'latest' nor 'preview';
      * protocol: 1 <= k <= n_trials (ints) and hard_budget_cap_usd_n21_n23 > 0;
      * baseline_metrics: pass_1, pass_k in [0, 1]; ci_95_pass_k = [lo, hi] with lo <= pass_k <= hi;
        cost/latency/overhead values >= 0;
      * every audit_exclusions entry has id and reason in {Ambiguous-Instruction, Checker-Bug}.
      * harness.dirty is not True: a manifest frozen from uncommitted harness changes is not reproducible.
    """
    # TODO(Block 3.15 – validate manifest): Gate 4 checks listed in the docstring
    problems = []

    def is_number(value):
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )

    def valid_sha(value, pattern):
        return (
            isinstance(value, str)
            and pattern.fullmatch(value) is not None
        )

    if not isinstance(m, dict):
        return ["Manifest must be a dictionary"]

    # Team / individual identity
    name = m.get("team_name")

    if (
        not isinstance(name, str)
        or not name.strip()
        or "<" in name
        or ">" in name
    ):
        problems.append("Invalid team_name")

    # Frozen timestamp
    try:
        stamp = datetime.fromisoformat(m["frozen_at"])

        if stamp.utcoffset() is None:
            problems.append(
                "frozen_at must contain timezone offset"
            )

    except (KeyError, TypeError, ValueError):
        problems.append("Invalid frozen_at")

    # Required sections
    sections = (
        "benchmark",
        "harness",
        "models",
        "protocol",
        "baseline_metrics",
    )

    for section in sections:
        if not isinstance(m.get(section), dict):
            problems.append(
                f"Missing or invalid section: {section}"
            )

    if any(
        not isinstance(m.get(s), dict)
        for s in sections
    ):
        return problems

    benchmark = m["benchmark"]
    harness = m["harness"]
    models = m["models"]
    protocol = m["protocol"]
    metrics = m["baseline_metrics"]

    # SHA validation
    sha_fields = [
        (
            benchmark.get("repo_commit_sha"),
            SHA1_RE,
            "benchmark.repo_commit_sha"
        ),
        (
            benchmark.get("task_ids_sha256"),
            SHA256_RE,
            "benchmark.task_ids_sha256"
        ),
        (
            harness.get("git_commit_sha"),
            SHA1_RE,
            "harness.git_commit_sha"
        ),
        (
            harness.get("system_prompt_sha256"),
            SHA256_RE,
            "harness.system_prompt_sha256"
        ),
    ]

    for value, pattern, field in sha_fields:
        if not valid_sha(value, pattern):
            problems.append(f"Invalid {field}")

    # Harness must not contain uncommitted changes
    if harness.get("dirty") is True:
        problems.append("Harness has uncommitted changes")

    # Model snapshots must be immutable
    for field in ("target_model", "user_simulator"):
        value = models.get(field)

        if (
            not isinstance(value, str)
            or not value.strip()
            or "latest" in value.lower()
            or "preview" in value.lower()
        ):
            problems.append(
                f"Invalid model snapshot: {field}"
            )

    # Validate protocol
    k = protocol.get("k")
    n = protocol.get("n_trials")

    if (
        type(k) is not int
        or type(n) is not int
        or not 1 <= k <= n
    ):
        problems.append("Require 1 <= k <= n_trials")

    budget = protocol.get(
        "hard_budget_cap_usd_n21_n23"
    )

    if not is_number(budget) or budget <= 0:
        problems.append("Invalid hard budget cap")

    # Validate reliability rates
    for field in ("pass_1", "pass_k"):
        value = metrics.get(field)

        if not is_number(value) or not 0 <= value <= 1:
            problems.append(f"Invalid metric: {field}")

    # Validate confidence interval
    ci = metrics.get("ci_95_pass_k")
    pass_k = metrics.get("pass_k")

    if (
        not isinstance(ci, (list, tuple))
        or len(ci) != 2
        or not all(is_number(x) for x in ci)
        or not is_number(pass_k)
        or not 0 <= ci[0] <= pass_k <= ci[1] <= 1
    ):
        problems.append("Invalid ci_95_pass_k")

    # Validate costs and latency
    nonnegative_fields = (
        "cost_per_solved_task_usd",
        "latency_per_solved_task_sec",
        "p95_latency_sec",
        "eval_overhead_usd",
    )

    for field in nonnegative_fields:
        value = metrics.get(field)

        if not is_number(value) or value < 0:
            problems.append(
                f"Invalid baseline metric: {field}"
            )

    # Validate task exclusions
    allowed_reasons = {
        "Ambiguous-Instruction",
        "Checker-Bug",
    }

    exclusions = benchmark.get("audit_exclusions")

    if not isinstance(exclusions, list):
        problems.append("Invalid audit_exclusions")

    else:
        for entry in exclusions:
            if (
                not isinstance(entry, dict)
                or not entry.get("id")
                or entry.get("reason") not in allowed_reasons
            ):
                problems.append(
                    f"Invalid exclusion: {entry}"
                )

    return problems


def write_manifest(m: dict, path: Path) -> None:
    problems = validate_manifest(m)
    if problems:
        raise ValueError("manifest invalid:\n - " + "\n - ".join(problems))
    path.write_text("# Frozen baseline contract — Milestone C-M1. Do NOT edit by hand after the freeze.\n"
                    + yaml.safe_dump(m, sort_keys=False, allow_unicode=True), encoding="utf-8")
