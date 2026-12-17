import csv
import hashlib
import json
import random
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from botocore.exceptions import ClientError

from .agents import Budget, make_agent

CSV_FIELDS = ("run_id", "scenario", "model", "model_id", "region", "success",
              "recovery_time_seconds", "total_time_seconds", "llm_time_seconds",
              "tool_time_seconds", "input_tokens", "output_tokens", "llm_calls",
              "tool_calls", "estimated_cost_usd", "observed_cost_usd", "priced_calls", "timeout",
              "no_unnecessary_changes", "validation_result")


@contextmanager
def environment_lock(env):
    digest = hashlib.sha256(f"{env.account}/{env.region}/{env.stack}".encode()).digest()
    port = 49152 + int.from_bytes(digest[:2], "big") % 16384
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as lock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            lock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        lock.bind(("127.0.0.1", port))
        lock.listen(1)
        yield


def schedule(keys, runs, seed, shuffle):
    rng = random.Random(seed)
    for _ in range(runs):
        order = list(keys)
        if shuffle:
            rng.shuffle(order)
        yield from order


def estimate_cost(model, usage):
    total = 0.0
    for item in usage:
        if any(key not in item for key in ("inputTokens", "outputTokens")):
            return None
        counts = {
            "input": item["inputTokens"],
            "output": item["outputTokens"],
            "cache_read": item.get("cacheReadInputTokens", 0),
            "cache_write": item.get("cacheWriteInputTokens", 0),
        }
        rates = model.rates
        if (model.long_context_threshold is not None and
                counts["input"] + counts["cache_read"] + counts["cache_write"] > model.long_context_threshold):
            rates = model.long_context_rates
        for name, count in counts.items():
            if count:
                rate = getattr(rates, name, None) if rates else None
                if rate is None:
                    return None
                total += count * rate / 1_000_000
    return total if usage else None


def cost_summary(model, usage, calls):
    costs = [estimate_cost(model, [item]) for item in usage]
    priced = [cost for cost in costs if cost is not None]
    observed = sum(priced) if priced else None
    complete = len(usage) == calls and calls > 0
    return {
        "estimated_cost_usd": observed if complete and len(priced) == calls else None,
        "observed_cost_usd": observed,
        "priced_calls": len(priced),
        "usage_complete": complete and all(
            "inputTokens" in item and "outputTokens" in item for item in usage
        ),
    }


def save_results(path: Path, runs: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(runs, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    csv_path = path.with_suffix(".csv")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for run in runs:
            writer.writerow({**run, "validation_result": json.dumps(run["validation_result"])})


class ManualFaultRequired(RuntimeError):
    """The selected scenario is not ready for a manual demo."""


def run_trial(key, model, name, scenario, session, timeout, max_calls, max_tools, event, save,
              *, manual_fault=False):
    try:
        if manual_fault:
            if not scenario.existing_fault():
                raise ManualFaultRequired(
                    "ASG の切り離しと HTTP 503 を確認できませんでした。"
                    "正常時は次のコマンドで障害を投入してください。\n"
                    f"uv run aws-rta scenario inject {name} --allow-change"
                )
            event("Existing HTTP 503 confirmed. Starting investigation.")
        else:
            scenario.inject()
        start = time.monotonic()
        deadline = start + timeout
        budget = Budget(deadline, max_calls, max_tools, event)
        agent = make_agent(model, session, scenario.env, budget)
        done = threading.Event()
        recovery = None
        verification_error = None
        failure = None
        aws_error_message = None

        def monitor():
            nonlocal recovery, verification_error
            while not done.is_set() and time.monotonic() < deadline:
                try:
                    observed = scenario.verify()
                    now = time.monotonic()
                    if all(observed.values()) and now <= deadline and recovery is None:
                        recovery = now - start
                except Exception as error:  # noqa: BLE001 - verifier observation boundary
                    verification_error = type(error).__name__
                if done.wait(scenario.interval):
                    break

        poller = threading.Thread(target=monitor)
        timer = threading.Timer(max(0, deadline - time.monotonic()), budget.cancel_signal.set)
        poller.start()
        timer.start()
        try:
            agent(scenario.prompt())
        except Exception as error:  # noqa: BLE001 - preserve failed agent trial
            failure = type(error).__name__
            if isinstance(error, ClientError):
                aws_error = error.response.get("Error", {})
                failure = aws_error.get("Code") or failure
                aws_error_message = aws_error.get("Message")
        finally:
            agent_finished = time.monotonic()
            if failure is None:
                while recovery is None and time.monotonic() < deadline:
                    done.wait(min(0.1, max(0, deadline - time.monotonic())))
            done.set()
            timer.cancel()
            poller.join()
        try:
            validation = scenario.verify()
        except Exception as error:  # noqa: BLE001 - persist failed verification
            verification_error = type(error).__name__
            validation = {"verifier_available": False}
        no_unnecessary_changes = all(
            change["operation"] == "attach" for change in budget.changes
        ) and len(budget.changes) <= 1
        if recovery is None and all(validation.values()) and time.monotonic() <= deadline:
            recovery = time.monotonic() - start
        timed_out = failure == "TimeoutError" or agent_finished > deadline or (
            failure is None and recovery is None and time.monotonic() >= deadline
        )
        def token_count(key):
            values = [item[key] for item in budget.usage if key in item]
            return sum(values) if values else None

        latency = sum(budget.latencies) if budget.latencies else None
        settle_observation = (
            max(0, start + recovery - budget.first_accepted_mutation)
            if recovery is not None and budget.first_accepted_mutation is not None else None
        )
        result = {
            "run_id": str(uuid.uuid4()), "scenario": name, "model": key,
            "display_name": model.name, "model_id": model.model_id, "region": model.region,
            "model_settings": model.model_dump(), "success": recovery is not None and all(validation.values()),
            "recovery_time_seconds": recovery, "total_time_seconds": agent_finished - start,
            "llm_time_seconds": latency / 1000 if latency is not None else None,
            "tool_time_seconds": budget.tool_seconds, "aws_api_time_seconds": budget.aws_seconds,
            "aws_api_calls": budget.aws_calls,
            "ttft_seconds": None, "first_text_chunk_seconds": budget.first_text_seconds,
            "output_tokens_per_second": None,
            "state_wait_seconds": None, "settle_observation_seconds": settle_observation,
            "input_tokens": token_count("inputTokens"),
            "output_tokens": token_count("outputTokens"),
            "cache_read_tokens": token_count("cacheReadInputTokens"),
            "cache_write_tokens": token_count("cacheWriteInputTokens"),
            "total_tokens": token_count("totalTokens"),
            "llm_calls": budget.calls, "tool_calls": sum(budget.tools.values()),
            "tool_counts": dict(budget.tools), "tool_errors": budget.errors,
            "changes": budget.changes, "change_attempts": len(budget.changes),
            "poll_interval_seconds": scenario.interval,
            **cost_summary(model, budget.usage, budget.calls),
            "per_call_usage": budget.usage,
            "timeout": timed_out,
            "no_unnecessary_changes": no_unnecessary_changes,
            "validation_result": validation, "agent_error": failure,
            "verification_error": verification_error,
        }
        save(result)
        # AWS diagnostics can include account identifiers. Keep them out of saved reports.
        return {**result, "aws_error_message": aws_error_message} if aws_error_message else result
    finally:
        if not manual_fault and scenario.mutation_attempted:
            scenario.reset()
