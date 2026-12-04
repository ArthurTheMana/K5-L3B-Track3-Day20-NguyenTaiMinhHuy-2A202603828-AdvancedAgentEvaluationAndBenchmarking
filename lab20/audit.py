"""Block 1 — Audit the 60-trajectory calibration slice.

Input : calibration/retail_60_trajectories.jsonl  (scored by the LEGACY v0.2.4 projection checker!)
        calibration/peer_audit_6.csv               (teammate B's double-audit of 6 trajectories = 10%)
Output: reports/audit_60_trajectories.csv, reports/audit_label_stats.csv, reports/audit_adjudication.csv,
        reports/audit_exclusions.json, slices/retail_dev_clean_task_ids.json

Labelling contract (ONE root-cause label per trajectory, first matching rule in this precedence wins):

  1. Env-Flake            (a) the trajectory started from a dirty DB: initial_db_hash != hash of a fresh DB, or
                          (b) a TOOL message whose content starts with "Error:" contains an infra marker
                              AND the strict re-check of the trajectory is a FAIL.
  2. Simulator-Drift      any of: (a) a USER message mentions an order id (regex) that does not belong to the
                          task's user in the fresh DB; (b) a USER message contains a persona-break marker;
                          (c) premature stop: the last user message contains the stop token and the last
                          assistant message BEFORE it does not contain a closing marker (or there is none).
  3. Ambiguous-Instruction  TASK-level. Consider the task's trajectories that are not (1)/(2). If at least one of
                          them has a USER message with an uncertainty marker AND their strict replayed end-state
                          hashes take >= 2 distinct values, all of them are Ambiguous-Instruction.
  4. Checker-Bug          (a) TASK-level: the golden answer is invalid (see ``golden_problems``), or
                          (b) the legacy reward (``checker.reward``) disagrees with the strict re-check.
  5. Valid                otherwise.

Actions: Valid->Keep, Ambiguous-Instruction->Exclude, Simulator-Drift->Flag, Env-Flake->Rerun,
         Checker-Bug->Exclude when the golden is invalid, otherwise "Patch Checker" (the pinned v0.3.1 strict
         checker already fixes the legacy false positive, so the task stays).
"""
from __future__ import annotations

import random
import re
import statistics
from collections import Counter, defaultdict

from benchmarks.tau2_bench_lite import (RetailEnv, WRITE_TOOLS, end_state_hash, fresh_db_hash, golden_final_db,
                                        load_fresh_db, load_tasks)

from .common import (AUDIT_LABELS, CALIBRATION, CONFIG, REPORTS, SLICES, load_yaml, read_csv, read_jsonl,
                     tool_calls_with_results, user_messages, write_csv, write_json)
from .policy_rules import ALLOWED_CANCEL_REASONS, check_action

AUDIT_COLUMNS = ["trajectory_id", "task_id", "raw_status", "audit_label", "action", "evidence_note",
                 "triage_priority", "strict_status"]


# ----------------------------------------------------------------------------------------- re-check
def successful_write_calls(traj: dict) -> list[dict]:
    """Write tool calls (name in WRITE_TOOLS) whose LOGGED result does not start with "Error", in order.
    A call that errored (bad args, 429, timeout...) never touched the DB and must not be replayed."""
    # TODO(Block 1.2 – successful write calls): keep write calls whose logged result is not an error
    return [
        call
        for call, result in tool_calls_with_results(traj)
        if call["name"] in WRITE_TOOLS
        and result
        and not result.startswith("Error")
    ]


def replay_end_state_hash(traj: dict) -> str:
    """Strict end-state hash obtained by replaying the successful write calls on a FRESH environment."""
    # TODO(Block 1.3 – replay end state): replay the successful writes on a fresh env and hash the DB
    env = RetailEnv()

    for call in successful_write_calls(traj):
        env.call(
            call["name"],
            call["arguments"]
        )

    return end_state_hash(env.db)


def golden_problems(task: dict) -> list[str]:
    """Why the golden answer of ``task`` is invalid ([] if it is valid).

    * replay the golden actions in order on a fresh RetailEnv; BEFORE each action run
      ``check_action(env.db, name, arguments)``; every violation -> "golden <name> violates <rule>"
    * every intent that carries an explicit ``order_id`` must be served by a golden write action on that same
      order_id — except a cancel intent whose reason is not allowed (correct answer = refuse);
      otherwise -> "no golden action on <order_id> requested by the user"
    """
    # TODO(Block 1.4 – golden answer check): validate the golden answer against the policy and the task intents
    problems = []
    env = RetailEnv()
    served_orders = set()

    # Replay golden actions and check policy compliance
    for action in task["golden_actions"]:
        name = action["name"]
        arguments = action["arguments"]

        violations = check_action(env.db, name, arguments)

        for rule in violations:
            problems.append(f"golden {name} violates {rule}")

        result = env.call(name, arguments)

        if name in WRITE_TOOLS and not result.startswith("Error"):
            order_id = arguments.get("order_id")

            if order_id:
                served_orders.add(order_id)

    # Check whether explicit user intents are covered
    for intent in task["intents"]:
        order_id = intent.get("order_id")

        if not order_id:
            continue

        # Refusing an invalid cancellation is correct
        if (
            intent.get("type") == "cancel"
            and intent.get("reason") not in ALLOWED_CANCEL_REASONS
        ):
            continue

        if order_id not in served_orders:
            problems.append(
                f"no golden action on {order_id} requested by the user"
            )

    return problems


# ---------------------------------------------------------------------------------------- detectors
def env_flake_evidence(traj: dict, strict_pass: bool, fresh_hash: str, rules: dict) -> str | None:
    """Rule 1. Return a short evidence string or None."""
    # TODO(Block 1.5 – Env-Flake detector): dirty initial DB, or infra error that caused a failure
    if traj.get("initial_db_hash") != fresh_hash:
        return "Dirty initial DB: initial_db_hash differs from fresh DB"

    if not strict_pass:
        for message in traj["messages"]:
            if message["role"] != "tool":
                continue

            content = message.get("content", "")

            if content.startswith("Error:"):
                for marker in rules["infra_markers"]:
                    if marker.lower() in content.lower():
                        return f"Infrastructure error: {content}"

    return None


def sim_drift_evidence(traj: dict, task: dict, fresh_db: dict, rules: dict) -> str | None:
    """Rule 2. Return a short evidence string or None."""
    # TODO(Block 1.6 – Simulator-Drift detector): unknown order id / persona break / premature stop
    owned_orders = set(
        fresh_db["users"][task["user_id"]]["orders"]
    )

    messages = traj["messages"]

    for message in messages:
        if message["role"] != "user":
            continue

        content = message.get("content", "")

        for order_id in re.findall(
            rules["order_id_regex"], content
        ):
            if order_id not in owned_orders:
                return f"User mentioned unknown order {order_id}"

        for marker in rules["persona_break_markers"]:
            if marker.lower() in content.lower():
                return f"Persona break: {marker}"

    user_indices = [
        i for i, message in enumerate(messages)
        if message["role"] == "user"
    ]

    if user_indices:
        last_user_index = user_indices[-1]
        last_user = messages[last_user_index]["content"]

        if rules["stop_token"] in last_user:
            previous_assistant = next(
                (
                    message
                    for message in reversed(
                        messages[:last_user_index]
                    )
                    if message["role"] == "assistant"
                ),
                None
            )

            closing = (
                previous_assistant.get("content", "").lower()
                if previous_assistant else ""
            )

            if not any(
                marker.lower() in closing
                for marker in rules["closing_markers"]
            ):
                return "Premature stop: no assistant closing marker"

    return None


def has_uncertainty(traj: dict, rules: dict) -> bool:
    return any(mk in txt.lower() for txt in user_messages(traj) for mk in rules["uncertainty_markers"])


# ------------------------------------------------------------------------------------------- triage
def robust_z(values: list[float]) -> list[float]:
    """Modified z-score (Iglewicz & Hoaglin): 0.6745 * (x - median) / MAD, MAD = median(|x - median|).
    If MAD == 0 return all zeros."""
    # TODO(Block 1.7 – robust z-score): modified z-score as defined in the docstring
    if not values:
        return []

    median = statistics.median(values)

    mad = statistics.median(
        abs(value - median)
        for value in values
    )

    if mad == 0:
        return [0.0 for _ in values]

    return [
        0.6745 * (value - median) / mad
        for value in values
    ]


def triage(trajs: list[dict], rules: dict) -> dict[str, int]:
    """Priority per trajectory_id:
      1 = raw_status fail (read 100%)
      2 = suspicious pass: user turns (= number of USER messages) <= suspicious_max_user_turns, OR no successful
          write call, OR |robust z| of total agent tokens (input + output) > robust_z_threshold. The z-scores are
          computed over ALL trajectories of the slice.
      3 = random sample of the remaining passes: ``random.Random(seed).sample(sorted(remaining_ids), k)``
          (k = min(random_sample_size, len(remaining)))
      4 = remaining passes (covered by the automated rules only)
    """
    # TODO(Block 1.8 – triage): assign priority 1-4 to every trajectory
    settings = rules["triage"]

    totals = [
        t["agent_tokens"]["input"]
        + t["agent_tokens"]["output"]
        for t in trajs
    ]

    scores = robust_z(totals)

    priorities = {}
    remaining = []

    for traj, score in zip(trajs, scores):
        tid = traj["trajectory_id"]

        if traj["raw_status"] == "fail":
            priorities[tid] = 1

        elif (
            len(user_messages(traj))
            <= settings["suspicious_max_user_turns"]
            or not successful_write_calls(traj)
            or abs(score) > settings["robust_z_threshold"]
        ):
            priorities[tid] = 2

        else:
            remaining.append(tid)

    sample_size = min(
        settings["random_sample_size"],
        len(remaining)
    )

    sampled = set(
        random.Random(settings["random_seed"]).sample(
            sorted(remaining),
            sample_size
        )
    )

    for tid in remaining:
        priorities[tid] = 3 if tid in sampled else 4

    return priorities


# ------------------------------------------------------------------------------------------ labelling
def label_trajectories(trajs: list[dict], tasks: dict, rules: dict) -> list[dict]:
    """Apply the labelling contract (module docstring). Return one row per trajectory with the keys of
    AUDIT_COLUMNS, in the input order. ``raw_status``/``strict_status`` are "pass"/"fail".
    ``evidence_note`` must be non-empty for every label and must say WHY (ids, hashes, markers...)."""
    fresh_hash, fresh_db = fresh_db_hash(), load_fresh_db()
    prio = triage(trajs, rules)
    golden_hash, golden_bad = {}, {}
    for tid in {t["task_id"] for t in trajs}:
        golden_hash[tid] = end_state_hash(golden_final_db(tasks[tid]))
        golden_bad[tid] = golden_problems(tasks[tid])

    rows, info = [], {}
    # TODO(Block 1.9 – strict re-check): per-trajectory replay + Env-Flake + Simulator-Drift
    for traj in trajs:
        trajectory_id = traj["trajectory_id"]
        task_id = traj["task_id"]

        replay_hash = replay_end_state_hash(traj)
        strict_pass = replay_hash == golden_hash[task_id]

        env_issue = env_flake_evidence(
            traj, strict_pass, fresh_hash, rules
        )

        sim_issue = sim_drift_evidence(
            traj, tasks[task_id], fresh_db, rules
        )

        info[trajectory_id] = {
            "replay_hash": replay_hash,
            "strict_pass": strict_pass,
            "env_issue": env_issue,
            "sim_issue": sim_issue,
        }

    # TODO(Block 1.10 – ambiguity rule): task-level Ambiguous-Instruction (rule 3)
    grouped = defaultdict(list)

    for traj in trajs:
        details = info[traj["trajectory_id"]]

        if not details["env_issue"] and not details["sim_issue"]:
            grouped[traj["task_id"]].append(traj)

    ambiguous_tasks = {}

    for task_id, group in grouped.items():
        uncertain = [
            t["trajectory_id"]
            for t in group
            if has_uncertainty(t, rules)
        ]

        hashes = {
            info[t["trajectory_id"]]["replay_hash"]
            for t in group
        }

        if uncertain and len(hashes) >= 2:
            ambiguous_tasks[task_id] = (
                f"Task {task_id}: uncertainty in "
                f"{', '.join(uncertain)}; "
                f"{len(hashes)} distinct replayed end states"
            )

    # TODO(Block 1.11 – final label): apply the precedence, choose the action, write the evidence
    for traj in trajs:
        trajectory_id = traj["trajectory_id"]
        task_id = traj["task_id"]
        details = info[trajectory_id]

        strict_pass = details["strict_pass"]
        legacy_reward = traj["checker"]["reward"]

        if details["env_issue"]:
            label = "Env-Flake"
            action = "Rerun"
            evidence = details["env_issue"]

        elif details["sim_issue"]:
            label = "Simulator-Drift"
            action = "Flag"
            evidence = details["sim_issue"]

        elif task_id in ambiguous_tasks:
            label = "Ambiguous-Instruction"
            action = "Exclude"
            evidence = ambiguous_tasks[task_id]

        elif golden_bad[task_id]:
            label = "Checker-Bug"
            action = "Exclude"
            evidence = "; ".join(golden_bad[task_id])

        elif legacy_reward != int(strict_pass):
            label = "Checker-Bug"
            action = "Patch Checker"
            evidence = (
                f"Legacy reward={legacy_reward}; "
                f"strict reward={int(strict_pass)}; "
                f"replay hash={details['replay_hash']}"
            )

        else:
            label = "Valid"
            action = "Keep"
            evidence = (
                f"Legacy reward={legacy_reward} agrees "
                f"with strict reward={int(strict_pass)}"
            )

        rows.append({
            "trajectory_id": trajectory_id,
            "task_id": task_id,
            "raw_status": traj["raw_status"],
            "audit_label": label,
            "action": action,
            "evidence_note": evidence,
            "triage_priority": prio[trajectory_id],
            "strict_status": "pass" if strict_pass else "fail",
        })
    return rows


# --------------------------------------------------------------------------------------- adjudication
def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters over the same items. p_o = observed agreement,
    p_e = sum over labels of p_a(label) * p_b(label). If p_e == 1 return 1.0."""
    # TODO(Block 1.12 – Cohen's kappa): agreement between the two auditors
    if len(a) != len(b):
        raise ValueError("Raters must label the same items")

    if not a:
        return 1.0

    n = len(a)

    observed = sum(
        x == y for x, y in zip(a, b)
    ) / n

    counts_a = Counter(a)
    counts_b = Counter(b)

    labels = set(a) | set(b)

    expected = sum(
        (counts_a[label] / n)
        * (counts_b[label] / n)
        for label in labels
    )

    if expected == 1.0:
        return 1.0

    return (observed - expected) / (1 - expected)


def adjudicate(rows: list[dict], peer: list[dict]) -> tuple[list[dict], list[dict], float]:
    """Merge teammate B's labels for the double-audited trajectories.

    Rule: agree -> keep; disagree and EITHER says Ambiguous-Instruction -> Ambiguous-Instruction (action Exclude,
    evidence prefixed "adjudicated: expert unsure;"); otherwise keep the primary (evidence-backed) label.
    Returns (updated rows [new list, same order], adjudication rows, kappa computed on the ORIGINAL labels).
    Adjudication row keys: trajectory_id, primary_label, peer_label, final_label, rule
    (rule in {"agree", "ambiguity-wins", "evidence-wins"}).
    """
    # TODO(Block 1.13 – adjudication): merge the teammate's labels with the adjudication rule
    updated = [dict(row) for row in rows]

    by_id = {
        row["trajectory_id"]: row
        for row in updated
    }

    adjudication_rows = []
    primary_labels = []
    peer_labels = []

    for item in peer:
        trajectory_id = item["trajectory_id"]
        row = by_id[trajectory_id]

        primary = row["audit_label"]
        peer_label = item.get(
            "peer_label", item.get("audit_label")
        )

        if peer_label is None:
            raise ValueError("Missing peer audit label")

        primary_labels.append(primary)
        peer_labels.append(peer_label)

        if primary == peer_label:
            rule = "agree"

        elif "Ambiguous-Instruction" in {
            primary, peer_label
        }:
            row["audit_label"] = "Ambiguous-Instruction"
            row["action"] = "Exclude"

            row["evidence_note"] = (
                "adjudicated: expert unsure; "
                + row["evidence_note"]
            )

            rule = "ambiguity-wins"

        else:
            rule = "evidence-wins"

        adjudication_rows.append({
            "trajectory_id": trajectory_id,
            "primary_label": primary,
            "peer_label": peer_label,
            "final_label": row["audit_label"],
            "rule": rule,
        })

    kappa = cohen_kappa(
        primary_labels, peer_labels
    )

    return updated, adjudication_rows, kappa


def exclusions(rows: list[dict]) -> list[dict]:
    """Task-level exclusion log: every task with at least one row whose action is 'Exclude'.
    reason = "Ambiguous-Instruction" if any of those rows is Ambiguous-Instruction else "Checker-Bug".
    Each entry: {"id": task_id, "reason": ..., "trajectories": sorted ids of the Exclude rows}. Sorted by id."""
    # TODO(Block 1.14 – exclusion log): one entry per excluded task
    grouped = defaultdict(list)

    for row in rows:
        if row["action"] == "Exclude":
            grouped[row["task_id"]].append(row)

    result = []

    for task_id in sorted(grouped):
        group = grouped[task_id]

        reason = (
            "Ambiguous-Instruction"
            if any(
                row["audit_label"] == "Ambiguous-Instruction"
                for row in group
            )
            else "Checker-Bug"
        )

        result.append({
            "id": task_id,
            "reason": reason,
            "trajectories": sorted(
                row["trajectory_id"]
                for row in group
            ),
        })

    return result


def label_stats(rows: list[dict]) -> list[dict]:
    n = len(rows)
    c = Counter(r["audit_label"] for r in rows)
    return [{"audit_label": l, "count": c[l], "share": round(c[l] / n, 4)} for l in AUDIT_LABELS]


def run_block1() -> dict:
    rules = load_yaml(CONFIG / "audit_rules.yaml")
    trajs = read_jsonl(CALIBRATION / "retail_60_trajectories.jsonl")
    tasks = load_tasks()
    rows = label_trajectories(trajs, tasks, rules)
    rows, adj, kappa = adjudicate(rows, read_csv(CALIBRATION / "peer_audit_6.csv"))
    excl = exclusions(rows)
    write_csv(REPORTS / "audit_60_trajectories.csv", rows, AUDIT_COLUMNS)
    write_csv(REPORTS / "audit_label_stats.csv", label_stats(rows), ["audit_label", "count", "share"])
    write_csv(REPORTS / "audit_adjudication.csv", adj,
              ["trajectory_id", "primary_label", "peer_label", "final_label", "rule"])
    write_json(REPORTS / "audit_exclusions.json", {"cohen_kappa_double_audit": round(kappa, 4), "exclusions": excl})
    dev = read_json_ids(SLICES / "retail_dev_task_ids.json")
    excluded = {e["id"] for e in excl}
    write_json(SLICES / "retail_dev_clean_task_ids.json",
               {"slice": "retail_dev_clean", "benchmark": "tau2-bench-retail", "derived_from": "retail_dev_task_ids.json",
                "excluded": sorted(excluded), "task_ids": [t for t in dev if t not in excluded]})
    return {"rows": rows, "kappa": kappa, "exclusions": excl}


def read_json_ids(path) -> list[str]:
    import json
    data = json.loads(path.read_text())
    return data["task_ids"] if isinstance(data, dict) else data
