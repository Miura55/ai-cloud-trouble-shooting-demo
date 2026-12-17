import json
import os
import secrets
import time
from pathlib import Path
from typing import Annotated

import boto3
import typer
from rich.console import Console
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel

from .benchmark import environment_lock, run_trial, save_results, schedule
from .config import load_models
from .environment import CLIENT_CONFIG, Environment
from .reports import charts, table
from .scenarios import SCENARIOS

app = typer.Typer(no_args_is_help=True)
models_app = typer.Typer()
scenario_app = typer.Typer()
app.add_typer(models_app, name="models")
app.add_typer(scenario_app, name="scenario")
console = Console()
DEFAULT_CONFIG = Path("config/models.yaml")
DEFAULT_OUTPUT = Path("results/benchmark.json")


@models_app.command("list")
def models_list(config: Path = DEFAULT_CONFIG):
    for key, model in load_models(config).items():
        console.print(f"{key}: {model.name}  {model.model_id}  {model.region}")


@scenario_app.command("list")
def scenarios_list():
    console.print("\n".join(SCENARIOS))


def environment(scenario_name):
    if scenario_name not in SCENARIOS:
        raise typer.BadParameter(f"Unknown scenario {scenario_name}")
    account = os.environ.get("AWS_RTA_ACCOUNT_ID", "")
    region = os.environ.get("AWS_RTA_REGION", "ap-northeast-1")
    stack = os.environ.get("AWS_RTA_STACK", "AwsIncidentRta")
    session = boto3.Session()
    env = Environment.load(session, account, region, stack)
    return env, SCENARIOS[scenario_name](
        env, session.client("autoscaling", region_name=region, config=CLIENT_CONFIG),
        session.client("elbv2", region_name=region, config=CLIENT_CONFIG),
    )


def require_permission(allow):
    if not allow:
        raise typer.BadParameter("Explicit --allow-change is required")


@scenario_app.command()
def inject(name: str, allow_change: bool = False):
    require_permission(allow_change)
    env, scenario = environment(name)
    with environment_lock(env):
        try:
            scenario.inject()
        except BaseException:
            if scenario.mutation_attempted:
                scenario.reset()
            raise
    console.print("HTTP 503 confirmed")


@scenario_app.command()
def reset(name: str, allow_change: bool = False):
    require_permission(allow_change)
    env, scenario = environment(name)
    with environment_lock(env):
        scenario.reset()
    console.print("Healthy baseline restored")


@scenario_app.command()
def status(name: str):
    _, scenario = environment(name)
    console.print_json(data=scenario.verify())


def execute(scenario_name, keys, runs, seed, shuffle, timeout, max_calls, max_tools,
            config, output, allow_change):
    require_permission(allow_change)
    models = load_models(config)
    if not keys or any(key not in models for key in keys):
        raise typer.BadParameter("Select configured model aliases")
    profile = os.environ.get("AWS_RTA_AGENT_PROFILE")
    if not profile or profile == os.environ.get("AWS_PROFILE", "default"):
        raise typer.BadParameter("Set an independent AWS_RTA_AGENT_PROFILE")
    env, scenario = environment(scenario_name)
    session = boto3.Session(profile_name=profile)
    identity = session.client("sts", region_name=env.region, config=CLIENT_CONFIG).get_caller_identity()
    if identity["Account"] != env.account:
        raise typer.BadParameter("Agent profile account mismatch")
    if identity["UserId"].split(":", 1)[0] == env.controller_principal:
        raise typer.BadParameter("Agent and controller must use different IAM principals")
    results: list[dict] = []
    used_seed = secrets.randbits(32) if seed is None and shuffle else seed

    def save(row):
        row["schedule"] = {
            "seed": used_seed, "shuffle": shuffle, "trial_index": len(results) + 1,
            "model_aliases": keys, "repetitions": runs,
        }
        row["limits"] = {"timeout_seconds": timeout, "model_calls": max_calls, "tool_calls": max_tools}
        results.append(row)
        save_results(output, results)

    with environment_lock(env):
        for key in schedule(keys, runs, used_seed, shuffle):
            model = models[key]
            trial_session = boto3.Session(profile_name=profile, region_name=model.region)
            start = time.monotonic()
            events: list[str] = []
            with Live(console=console) as live:
                def show(message, start=start, events=events, model=model):
                    elapsed = time.monotonic() - start
                    events.append(f"{elapsed:06.2f}  {escape(message)}")
                    live.update(Panel(
                        f"{escape(scenario_name)}  {escape(model.name)}  ·  RUNNING\n"
                        + "\n".join(events[-12:]), title="AWS INCIDENT RESPONSE RTA",
                    ), refresh=True)

                show("Preparing environment")
                row = run_trial(key, model, scenario_name, scenario, trial_session, timeout,
                                max_calls, max_tools, show, save)
                live.update(Panel(
                    f"{'SUCCESS' if row['success'] else 'FAILED'}"
                    f"  ·  Recovery {row['recovery_time_seconds']} s"
                    f"  ·  Task {row['total_time_seconds']:.2f} s"
                    f"  ·  Tokens {row['total_tokens']}  ·  USD {row['estimated_cost_usd']}"
                    f"  ·  Tools {row['tool_calls']}", title=escape(model.name),
                ), refresh=True)


@app.command()
def run(scenario: Annotated[str, typer.Option()], model: Annotated[str, typer.Option()],
        allow_change: bool = False,
        timeout: Annotated[float, typer.Option(min=1)] = 120,
        max_calls: Annotated[int, typer.Option(min=1)] = 20,
        max_tools: Annotated[int, typer.Option(min=1)] = 40,
        config: Path = DEFAULT_CONFIG, output: Path = DEFAULT_OUTPUT):
    execute(scenario, [model], 1, None, False, timeout, max_calls, max_tools,
            config, output, allow_change)


@app.command()
def benchmark(scenario: Annotated[str, typer.Option()], models: Annotated[str, typer.Option()],
              allow_change: bool = False,
              runs: Annotated[int, typer.Option(min=1)] = 1, seed: int | None = None,
              shuffle: bool = True, timeout: Annotated[float, typer.Option(min=1)] = 120,
              max_calls: Annotated[int, typer.Option(min=1)] = 20,
              max_tools: Annotated[int, typer.Option(min=1)] = 40,
              config: Path = DEFAULT_CONFIG, output: Path = DEFAULT_OUTPUT):
    execute(scenario, [k.strip() for k in models.split(",")], runs, seed, shuffle, timeout,
            max_calls, max_tools, config, output, allow_change)


@app.command()
def report(input: Path = DEFAULT_OUTPUT, format: str = "table",
           output: Path = Path("results/charts")):
    runs = json.loads(input.read_text(encoding="utf-8"))
    if format == "table":
        console.print(table(runs))
    elif format == "chart":
        charts(runs, output)
    else:
        raise typer.BadParameter("Expected table or chart")
