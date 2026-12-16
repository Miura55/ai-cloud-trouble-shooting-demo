from collections import defaultdict
from pathlib import Path
from statistics import mean, median

from rich.table import Table


def summarize(runs):
    groups = defaultdict(list)
    for run in runs:
        groups[run["model"]].append(run)
    summaries = {}
    for key, items in groups.items():
        successes = [r for r in items if r["success"]]
        failures = [r for r in items if not r["success"]]
        recovery = [r["recovery_time_seconds"] for r in successes]
        costs = [r["estimated_cost_usd"] for r in items]
        failed_costs = [r["estimated_cost_usd"] for r in failures]
        complete_cost = all(c is not None for c in costs)

        def average(field, items=items):
            values = [r.get(field) for r in items]
            known = [v for v in values if v is not None]
            return mean(known) if known else None

        summaries[key] = {
            "runs": len(items), "failed": len(failures),
            "success_rate": len(successes) / len(items),
            "recovery_median": median(recovery) if recovery else None,
            "recovery_min": min(recovery) if recovery else None,
            "recovery_max": max(recovery) if recovery else None,
            "task_time": average("total_time_seconds"),
            "llm_time": average("llm_time_seconds"),
            "aws_time": average("aws_api_time_seconds"),
            "tool_calls": average("tool_calls"),
            "mean_cost": mean(costs) if complete_cost else None,
            "failed_cost": sum(failed_costs) if all(c is not None for c in failed_costs) else None,
            "cost_per_success": sum(costs) / len(successes) if complete_cost and successes else None,
        }
    return summaries


def table(runs):
    columns = (
        ("runs", "Runs"), ("failed", "Failed"), ("success_rate", "Success %"),
        ("recovery_median", "Recovery median (s)"), ("recovery_min", "Min (s)"),
        ("recovery_max", "Max (s)"), ("task_time", "Task (s)"), ("llm_time", "LLM (s)"),
        ("tool_calls", "Tools"), ("mean_cost", "Mean USD"), ("failed_cost", "Failed USD"),
        ("cost_per_success", "USD / success"),
    )
    result = Table("Model", *(title for _, title in columns))
    for model, data in summarize(runs).items():
        result.add_row(model, *(
            "N/A" if data[k] is None else f"{data[k] * 100:.1f}" if k == "success_rate"
            else f"{data[k]:.6g}" for k, _ in columns
        ))
    return result


def charts(runs, output: Path):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    output.mkdir(parents=True, exist_ok=True)
    stats = summarize(runs)
    keys = list(stats)
    if not keys:
        raise ValueError("No benchmark results")
    charts_spec = (
        ("recovery", "Recovery time", "Seconds", ["recovery_median"]),
        ("task", "Agent task time", "Seconds", ["task_time"]),
        ("processing", "LLM latency and AWS API time", "Seconds", ["llm_time", "aws_time"]),
        ("success", "Recovery success rate", "Percent", ["success_rate"]),
        ("cost", "Mean inference cost", "USD", ["mean_cost"]),
        ("tools", "Mean tool calls", "Calls", ["tool_calls"]),
    )
    for stem, title, units, fields in charts_spec:
        fig, ax = plt.subplots(figsize=(12.8, 7.2), layout="constrained")
        for j, field in enumerate(fields):
            for i, key in enumerate(keys):
                value = stats[key][field]
                x = i + (j - (len(fields) - 1) / 2) * 0.34
                if value is None:
                    ax.annotate("N/A", (x, 0), ha="center", xytext=(0, 3),
                                textcoords="offset points")
                    continue
                errors = None
                if field == "recovery_median":
                    errors = [[value - stats[key]["recovery_min"]],
                              [stats[key]["recovery_max"] - value]]
                value = value * 100 if field == "success_rate" else value
                ax.bar(x, value, width=0.28 if len(fields) > 1 else 0.55,
                       color="#e46b18" if key == "ergo" else "#325776",
                       alpha=1 if j == 0 else 0.5, yerr=errors, capsize=4)
        ax.set(title=title, ylabel=units)
        ax.set_xticks(range(len(keys)), keys)
        if stem == "processing":
            ax.set_xlabel("Left: LLM latency  |  Right: AWS API time")
        if stem == "success":
            ax.set_ylim(0, 105)
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.2)
        for extension in ("png", "svg"):
            fig.savefig(output / f"{stem}.{extension}", dpi=150)
        plt.close(fig)
