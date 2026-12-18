import json
import math
import os
import secrets
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Annotated

import boto3
import typer
from rich.console import Console
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from .benchmark import (
    ManualFaultRequired,
    environment_lock,
    run_trial,
    save_results,
    schedule,
)
from .config import load_models
from .environment import CLIENT_CONFIG, Environment
from .reports import charts, table
from .scenarios import EXPECTED, SCENARIOS

app = typer.Typer(no_args_is_help=True)
infra_app = typer.Typer()
app.add_typer(infra_app, name="infra")
models_app = typer.Typer()
scenario_app = typer.Typer()
app.add_typer(models_app, name="models")
app.add_typer(scenario_app, name="scenario")
console = Console()
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config/models.yaml"
if not DEFAULT_CONFIG.is_file():
    DEFAULT_CONFIG = Path("config/models.yaml")
RESULTS_DIR = PROJECT_ROOT / "results"
DEFAULT_OUTPUT = RESULTS_DIR / "benchmark.json"


@models_app.command("list")
def models_list(config: Path = DEFAULT_CONFIG):
    for key, model in load_models(config).items():
        console.print(f"{key}: {model.name}  {model.model_id}  {model.region}")


@scenario_app.command("list")
def scenarios_list():
    console.print("\n".join(SCENARIOS))


def load_stack():
    expected_account = os.environ.get("AWS_ACCOUNT_ID") or None
    region = os.environ.get("AWS_REGION", "ap-northeast-1")
    stack = os.environ.get("STACK_NAME", "AwsIncidentRta")
    session = boto3.Session()
    env = Environment.load(session, expected_account, region, stack)
    return env, session


@infra_app.command("status")
def infra_status():
    """Show the deployed stack and live HTTP response without changing resources."""
    env, session = load_stack()

    def client(service):
        return session.client(service, region_name=env.region, config=CLIENT_CONFIG)

    group, = client("autoscaling").describe_auto_scaling_groups(
        AutoScalingGroupNames=[env.asg]
    )["AutoScalingGroups"]
    targets = client("elbv2").describe_target_health(
        TargetGroupArn=env.target
    )["TargetHealthDescriptions"]
    ids = [item["InstanceId"] for item in group["Instances"]]
    states = {}
    if ids:
        reservations = client("ec2").describe_instances(InstanceIds=ids)["Reservations"]
        states = {i["InstanceId"]: i["State"]["Name"] for r in reservations for i in r["Instances"]}
    status_code, _ = env.probe()
    attached = env.target in group["TargetGroupARNs"]
    healthy = sum(t["TargetHealth"]["State"] == "healthy" for t in targets)
    view = Table(title=f"{env.stack} · {env.region}")
    view.add_column("Resource")
    view.add_column("State")
    view.add_column("Details")
    view.add_row("ALB", env.alb_state, env.endpoint)
    view.add_row("ASG", f"{len(ids)} / {group['DesiredCapacity']} desired", env.asg)
    for instance in ids:
        view.add_row("EC2", states.get(instance, "unknown"), instance)
    view.add_row("ASG → TG", "attached" if attached else "detached",
                 env.target.split("/")[-2], style="green" if attached else "red")
    view.add_row("Targets", f"{healthy} healthy", f"{len(targets)} registered")
    for target in targets:
        view.add_row("Target", target["TargetHealth"]["State"], target["Target"]["Id"])
    view.add_row("HTTP", str(status_code) if status_code else "unreachable", "GET /",
                 style="green" if status_code == 200 else "red")
    console.print(view)


def show_probe(env):
    typer.echo(f"GET {env.endpoint}")
    status, body = env.probe()
    if status is None:
        typer.echo("HTTP 応答なし（接続失敗またはタイムアウト）")
    elif status == 200:
        typer.echo("HTTP 200")
        if body == EXPECTED:
            typer.echo(json.dumps(body, ensure_ascii=False))
        else:
            typer.echo("レスポンスが期待値と一致しません。")
    else:
        typer.echo(f"HTTP {status}")
    return status, body == EXPECTED


@infra_app.command("probe")
def infra_probe():
    """Send a GET request to the verified ALB endpoint."""
    env, _ = load_stack()
    if show_probe(env) != (200, True):
        raise typer.Exit(1)


def environment(scenario_name):
    if scenario_name not in SCENARIOS:
        raise typer.BadParameter(f"Unknown scenario {scenario_name}")
    env, session = load_stack()
    region = env.region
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


def format_cost(row):
    if row["estimated_cost_usd"] is not None:
        return f"Est. USD {row['estimated_cost_usd']:.6f}"
    if row["observed_cost_usd"] is not None:
        return (f"Partial USD {row['observed_cost_usd']:.6f} "
                f"({row['priced_calls']}/{row['llm_calls']} calls)")
    return "USD N/A"


@contextmanager
def benchmark_fault(scenario, label):
    typer.echo(label)
    started = False
    try:
        status, expected = show_probe(scenario.env)
        if status == 200 and expected:
            typer.confirm("ASG からターゲットグループを切り離して障害を投入しますか？",
                          default=False, abort=True)
            scenario.inject()
            status, _ = show_probe(scenario.env)
        if status != 503 or not scenario.existing_fault():
            raise ManualFaultRequired("ASG の切り離しと HTTP 503 を確認できません。調査を開始せずに終了します。")
        typer.echo("障害を確認しました。ASG はターゲットグループから切り離され、ALB は HTTP 503 を返しています。")
        typer.confirm("説明を終えて AI の調査と計測を開始しますか？", default=False, abort=True)
        started = True
        yield
        typer.echo("調査終了時の応答（リセット前）")
        show_probe(scenario.env)
    except BaseException as error:
        if started or scenario.mutation_attempted:
            typer.echo(f"{label} 中断: {error}", err=True)
            scenario.reset()
        raise
    else:
        scenario.reset()


def execute(scenario_name, keys, runs, seed, shuffle, timeout, max_calls, max_tools,
            config, output, allow_change, *, manual_fault=False, resume=False):
    require_permission(allow_change)
    models = load_models(config)
    requested = keys
    keys = [key.strip() for key in requested]
    if not keys or any(key not in models for key in keys):
        raise typer.BadParameter(
            f"Requested {requested!a}. Available aliases: {', '.join(models)}. "
            f"Config: {config.resolve()}",
            param_hint="--model" if manual_fault else "--models",
        )
    profile = os.environ.get("AGENT_PROFILE") or None
    env, scenario = environment(scenario_name)
    session = boto3.Session(profile_name=profile)
    identity = session.client("sts", region_name=env.region, config=CLIENT_CONFIG).get_caller_identity()
    if identity["Account"] != env.account:
        raise typer.BadParameter("Agent profile account mismatch")
    results: list[dict] = []
    used_seed = secrets.randbits(32) if seed is None and shuffle else seed

    limits = {"timeout_seconds": timeout, "model_calls": max_calls, "tool_calls": max_tools}

    def trial_settings(index):
        return {
            "seed": used_seed, "shuffle": shuffle, "trial_index": index,
            "model_aliases": keys, "repetitions": runs,
        }

    def save(row):
        row["schedule"] = trial_settings(len(results) + 1)
        row["limits"] = limits
        results.append(row)
        save_results(output, results)

    with environment_lock(env):
        if resume:
            try:
                results = json.loads(output.read_text(encoding="utf-8"))
                if not isinstance(results, list) or not results or len(results) > len(keys) * runs:
                    raise ValueError
                if seed is None:
                    used_seed = results[0]["schedule"]["seed"]
                order = schedule(keys, runs, used_seed, shuffle)
                for i, row in enumerate(results, 1):
                    key = next(order)
                    if (row["schedule"] != trial_settings(i) or row["scenario"] != scenario_name
                            or row["limits"] != limits or row["model"] != key
                            or row["model_settings"] != models[key].model_dump()):
                        raise ValueError
            except (OSError, TypeError, ValueError, KeyError) as error:
                raise typer.BadParameter(
                    f"{output} の記録と実行条件を確認してください。再開できません。"
                ) from error
            typer.echo(f"保存済みの {len(results)} 試行をスキップします。")
        completed = len(results)
        for index, key in enumerate(schedule(keys, runs, used_seed, shuffle), 1):
            if index <= completed:
                continue
            model = models[key]
            trial_session = boto3.Session(profile_name=profile, region_name=model.region)
            label = f"試行 {index}/{len(keys) * runs}  {model.name}"
            preparation = nullcontext() if manual_fault else benchmark_fault(scenario, label)
            with preparation, Live(console=console) as live:
                start = time.monotonic()
                events: list[str] = []
                def show(message, start=start, events=events, model=model):
                    elapsed = time.monotonic() - start
                    events.append(f"{elapsed:06.2f}  {escape(message)}")
                    live.update(Panel(
                        f"{escape(scenario_name)}  {escape(model.name)}  ·  RUNNING\n"
                        + "\n".join(events[-12:]), title="AWS INCIDENT RESPONSE RTA",
                    ), refresh=True)

                show("Preparing environment")
                row = run_trial(key, model, scenario_name, scenario, trial_session, timeout,
                                max_calls, max_tools, show, save, manual_fault=True)
                recovery = row["recovery_time_seconds"]
                recovery_label = f"{recovery:.2f} s" if recovery is not None else "N/A"
                live.update(Panel(
                    f"{'SUCCESS' if row['success'] else 'FAILED'}"
                    f"  ·  Recovery {recovery_label}"
                    f"  ·  Task {row['total_time_seconds']:.2f} s"
                    f"  ·  Tokens {row['total_tokens']}  ·  {format_cost(row)}"
                    f"  ·  Tools {row['tool_calls']}", title=escape(model.name),
                ), refresh=True)
            if row.get("agent_error"):
                console.print(f"Agent error: {row['agent_error']}", markup=False)
                if row.get("aws_error_message"):
                    console.print(row["aws_error_message"], markup=False, highlight=False)


@app.command()
def run(scenario: Annotated[str, typer.Option()], model: Annotated[str, typer.Option()],
        allow_change: bool = False,
        timeout: Annotated[float, typer.Option(min=1)] = 120,
        max_calls: Annotated[int, typer.Option(min=1)] = 20,
        max_tools: Annotated[int, typer.Option(min=1)] = 40,
        config: Path = DEFAULT_CONFIG, output: Path = DEFAULT_OUTPUT):
    """Investigate a manually injected fault without automatic injection or reset."""
    try:
        execute(scenario, [model], 1, None, False, timeout, max_calls, max_tools,
                config, output, allow_change, manual_fault=True)
    except ManualFaultRequired as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command()
def benchmark(scenario: Annotated[str, typer.Option()], models: Annotated[str, typer.Option()],
              allow_change: bool = False,
              resume: bool = False,
              runs: Annotated[int, typer.Option(min=1)] = 1, seed: int | None = None,
              shuffle: bool = True, timeout: Annotated[float, typer.Option(min=1)] = 120,
              max_calls: Annotated[int, typer.Option(min=1)] = 20,
              max_tools: Annotated[int, typer.Option(min=1)] = 40,
              config: Path = DEFAULT_CONFIG, output: Path = DEFAULT_OUTPUT):
    """Confirm fault injection and investigation separately for each trial."""
    try:
        execute(scenario, [k.strip() for k in models.split(",")], runs, seed, shuffle, timeout,
                max_calls, max_tools, config, output, allow_change, resume=resume)
    except (ManualFaultRequired, TimeoutError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command()
def web(
    stack: Annotated[list[str], typer.Option(help="モデルと検証スタックの割当（MODEL=STACK）")],
    runs: Annotated[int, typer.Option(min=1)] = 1,
    timeout: Annotated[float, typer.Option(min=1)] = 120,
    max_calls: Annotated[int, typer.Option(min=1)] = 20,
    max_tools: Annotated[int, typer.Option(min=1)] = 40,
    config: Path = DEFAULT_CONFIG,
    state_file: Path = RESULTS_DIR / "web-benchmark.json",
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8000,
):
    """ローカルブラウザでモデル別のベンチマークを並列実行する。"""
    from .web import parse_stacks, serve
    from .web_benchmark import BenchmarkConflict, BenchmarkSettings

    try:
        if not math.isfinite(timeout):
            raise ValueError("制限時間に有限の秒数を指定してください。")
        models = load_models(config)
        stacks = parse_stacks(stack, models)
        settings = BenchmarkSettings(stacks, models, runs, timeout, max_calls, max_tools)
        serve(settings, state_file, port, typer.echo)
    except (BenchmarkConflict, OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error


@app.command()
def report(input: Path = DEFAULT_OUTPUT, format: str = "table",
           output: Path = RESULTS_DIR / "charts"):
    runs = json.loads(input.read_text(encoding="utf-8"))
    if format == "table":
        console.print(table(runs))
    elif format == "chart":
        charts(runs, output)
    else:
        raise typer.BadParameter("Expected table or chart")
