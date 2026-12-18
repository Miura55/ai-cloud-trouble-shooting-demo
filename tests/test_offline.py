import asyncio
import json
from dataclasses import replace
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

import boto3
import pytest
from botocore.stub import Stubber
from strands.models import BedrockModel
from typer.testing import CliRunner

from aws_rta import benchmark as bench
from aws_rta.agents import SYSTEM_PROMPT, Budget, ObservedBedrock, make_agent
from aws_rta.cli import app
from aws_rta.config import load_models
from aws_rta.environment import Environment
from aws_rta.reports import charts, summarize
from aws_rta.scenarios import EXPECTED, Alb503


@pytest.fixture
def session():
    return boto3.Session(aws_access_key_id="offline", aws_secret_access_key="offline",
                         region_name="ap-northeast-1")


@pytest.fixture
def env():
    return Environment("123456789012", "ap-northeast-1", "demo", "alb",
                       "http://example.test", "asg", "target", "listener", ("sg-1", "sg-2"))


@pytest.fixture
def models():
    return load_models(Path("config/models.yaml"))


def test_configuration(models):
    assert set(models) == {"ergo", "sonnet", "opus"}
    assert len({m.max_tokens for m in models.values()}) == 1


def test_agent_factory(session, env, models):
    budget = Budget(monotonic() + 10, 3, 3, lambda _: None)
    ergo = make_agent(models["ergo"], session, env, budget)
    sonnet = make_agent(models["sonnet"], session, env, budget)
    assert ergo.system_prompt == sonnet.system_prompt == SYSTEM_PROMPT
    assert ergo.tool_registry.registry.keys() == sonnet.tool_registry.registry.keys()


def test_tool_rejects_foreign_resources(session, env, models):
    budget = Budget(monotonic() + 10, 3, 3, lambda _: None)
    agent = make_agent(models["ergo"], session, env, budget)
    attach = agent.tool_registry.registry["attach_load_balancer_target_groups"]
    assert attach("foreign-asg", env.target) == {"error": "ValueError"}
    assert not budget.changes


def test_usage_captured_by_stream_without_an_inference_call(session, monkeypatch):
    async def stream(self, *args, **kwargs):
        yield {"contentBlockDelta": {"delta": {"text": "hello"}}}
        yield {"metadata": {"usage": {"inputTokens": 2}}}
        yield {"metadata": {"usage": {"inputTokens": 2, "outputTokens": 3, "totalTokens": 5},
                            "metrics": {"latencyMs": 41}}}

    async def read(model):
        return [event async for event in model.stream([])]

    monkeypatch.setattr(BedrockModel, "stream", stream)
    budget = Budget(monotonic() + 10, 1, 1, lambda _: None)
    model = ObservedBedrock(budget, model_id="global.amazon.ergo-1.0", boto_session=session)
    assert len(asyncio.run(read(model))) == 3
    assert len(budget.usage) == 1
    assert budget.usage[0]["totalTokens"] == 5
    assert budget.latencies == [41]
    assert budget.first_text_seconds is not None


def test_sts_rejects_other_account(session, monkeypatch):
    sts = session.client("sts")
    with Stubber(sts) as stub:
        stub.add_response("get_caller_identity", {"Account": "123456789012"})
        monkeypatch.setattr(session, "client", lambda *a, **kw: sts)
        with pytest.raises(ValueError, match="mismatch"):
            Environment.load(session, "999999999999", "ap-northeast-1", "demo")
        stub.assert_no_pending_responses()


def test_verifier_refuses_direct_registration(env, monkeypatch):
    monkeypatch.setattr(Environment, "probe", lambda _: (200, EXPECTED))
    group = {"TargetGroupARNs": [], "Instances": [{"InstanceId": "i-1"}]}
    asg = SimpleNamespace(describe_auto_scaling_groups=lambda **kw: {"AutoScalingGroups": [group]})
    elb = SimpleNamespace(describe_target_health=lambda **kw: {"TargetHealthDescriptions": [
        {"Target": {"Id": "i-1"}, "TargetHealth": {"State": "healthy"}}]})
    scenario = Alb503(env, asg, elb)
    assert scenario.verify()["healthy_target"]
    assert not all(scenario.verify().values())
    group["TargetGroupARNs"] = [env.target]
    assert all(scenario.verify().values())


def test_confirm_fault_before_agent(env, session, monkeypatch):
    asg = session.client("autoscaling")
    with Stubber(asg) as stub:
        stub.add_response("detach_load_balancer_target_groups", {},
                          {"AutoScalingGroupName": env.asg, "TargetGroupARNs": [env.target]})
        monkeypatch.setattr(Environment, "probe", lambda _: (503, None))
        scenario = Alb503(env, asg, None)
        monkeypatch.setattr(scenario, "verify", lambda: {"healthy": True})
        monkeypatch.setattr(scenario, "_group", lambda: {"TargetGroupARNs": []})
        scenario.inject()
        assert scenario.mutation_attempted
        stub.assert_no_pending_responses()


def test_baseline_failure_does_not_reset(env, monkeypatch):
    scenario = Alb503(env, None, None)
    monkeypatch.setattr(scenario, "verify", lambda: {"http_200": False, "asg_attached": True, "healthy_target": False})
    with pytest.raises(RuntimeError, match="healthy baseline.*http_200, healthy_target"):
        bench.run_trial("ergo", None, "alb-503", scenario, None, 1, 1, 1, None, None)
    assert not scenario.mutation_attempted


def test_budget_blocks_timed_out_tool():
    budget = Budget(monotonic() - 1, 1, 1, lambda _: None)
    with pytest.raises(TimeoutError):
        budget.invoke("tool", lambda: pytest.fail("tool invoked beyond deadline"))


def test_timeout_timer_and_cleanup(env, models, monkeypatch):
    reset = []

    class Scenario:
        interval = 0.01
        mutation_attempted = False

        def inject(self):
            self.mutation_attempted = True

        def verify(self):
            return {"health": False}

        def reset(self):
            reset.append(True)

        def prompt(self):
            return "fault"

    scenario = Scenario()
    scenario.env = env
    def make(*args):
        budget = args[-1]

        def invoke(prompt):
            assert budget.cancel_signal.wait(1)
            raise TimeoutError
        return invoke

    monkeypatch.setattr(bench, "make_agent", make)
    saved = []
    result = bench.run_trial("ergo", models["ergo"], "alb-503", scenario, None,
                             0.05, 2, 2, lambda _: None, saved.append)
    assert result["timeout"] and not result["success"]
    assert saved == [result] and reset == [True]


def test_opus_global_pricing(models):
    model = models["opus"]
    assert model.model_id == "global.anthropic.claude-opus-4-6-v1"
    usage = [{"inputTokens": 1000, "outputTokens": 100,
              "cacheReadInputTokens": 1000, "cacheWriteInputTokens": 100}]
    assert bench.estimate_cost(model, usage) == pytest.approx(0.008625)


def test_cost_uses_per_request_tiering(models):
    model = models["opus"].model_copy(update={
        "long_context_threshold": 100000,
        "long_context_rates": models["sonnet"].rates,
    })
    assert bench.estimate_cost(model, [
        {"inputTokens": 100000, "outputTokens": 0},
        {"inputTokens": 200000, "outputTokens": 10},
    ]) == pytest.approx(1.10015)


def test_shuffle_is_seeded():
    keys = ["ergo", "sonnet", "opus"]
    first = list(bench.schedule(keys, 5, 42, True))
    assert first == list(bench.schedule(keys, 5, 42, True))
    assert sorted(first) == sorted(keys * 5)


def test_reports_and_csv(tmp_path):
    first = {
        "model": "ergo", "success": True, "recovery_time_seconds": 4,
        "estimated_cost_usd": 0.1, "validation_result": {"http_200": True},
    }
    second = dict(first, success=False, recovery_time_seconds=90, estimated_cost_usd=0.2)
    models = summarize([first, second])
    assert models["ergo"]["recovery_median"] == 4
    assert models["ergo"]["cost_per_success"] == pytest.approx(0.3)
    assert models["ergo"]["failed_cost"] == pytest.approx(0.2)
    path = tmp_path / "result.json"
    bench.save_results(path, [first, second])
    assert json.loads(path.read_bytes()) == [first, second]
    assert "validation_result" in path.with_suffix(".csv").read_text(encoding="utf-8-sig")
    charts([first, second], tmp_path / "charts")
    assert len(list((tmp_path / "charts").iterdir())) == 12


def test_mutating_cli_requires_explicit_authorization():
    result = CliRunner().invoke(app, ["scenario", "inject", "alb-503"])
    assert result.exit_code == 2
    assert "allow-change" in result.output


def test_documented_model_options_are_accepted(monkeypatch):
    from aws_rta import cli

    invocations = []
    monkeypatch.setattr(cli, "execute", lambda *args, manual_fault=False, resume=False: invocations.append((*args, manual_fault)))
    runner = CliRunner()
    assert runner.invoke(app, ["run", "--scenario", "alb-503", "--model", "ergo"]).exit_code == 0
    assert runner.invoke(app, ["benchmark", "--scenario", "alb-503",
                               "--models", "ergo,sonnet", "--runs", "5", "--seed", "42"]).exit_code == 0
    assert invocations[0][:2] == ("alb-503", ["ergo"])
    assert invocations[0][-1] is True
    assert invocations[1][-1] is False
    assert invocations[1][:4] == ("alb-503", ["ergo", "sonnet"], 5, 42)


def test_lock_contention(env):
    with bench.environment_lock(env), pytest.raises(OSError), bench.environment_lock(replace(env)):
        pytest.fail("locked environment operated concurrently")


@pytest.mark.parametrize("override", [None, "work", "agent"])
def test_agent_profile(monkeypatch, env, override):
    from unittest.mock import Mock

    from aws_rta import cli

    monkeypatch.setenv("AWS_PROFILE", "work")
    if override is None:
        monkeypatch.delenv("AGENT_PROFILE", raising=False)
    else:
        monkeypatch.setenv("AGENT_PROFILE", override)
    monkeypatch.setattr(cli, "environment", lambda _: (env, None))
    session = Mock()
    session.client.return_value.get_caller_identity.return_value = {"Account": env.account}
    factory = Mock(return_value=session)
    monkeypatch.setattr(cli.boto3, "Session", factory)
    monkeypatch.setattr(cli, "run_trial", Mock(side_effect=RuntimeError("trial reached")))
    with pytest.raises(RuntimeError, match="trial reached"):
        cli.execute("demo", ["ergo"], 1, None, False, 120, 20, 40,
                    Path("config/models.yaml"), None, True, manual_fault=True)
    factory.assert_any_call(profile_name=override)
    factory.assert_called_with(profile_name=override, region_name=env.region)


@pytest.mark.parametrize("host, error", [
    ("Demo-ALB.example.com", None),
    ("other.example.com", "does not match"),
    ("user@demo-alb.example.com", "Invalid ALB endpoint"),
    ("demo-alb.example.com:8080", "Invalid ALB endpoint"),
])
def test_alb_dns_validation(env, host, error):
    from unittest.mock import Mock

    client = Mock()
    client.get_caller_identity.return_value = {"Account": env.account}
    arn = f"arn:aws:elasticloadbalancing:{env.region}:{env.account}:"
    outputs = {"AlbArn": arn + "alb", "TargetGroupArn": arn + "tg", "ListenerArn": arn + "listener",
                   "AlbEndpoint": f"http://{host}", "AsgName": "asg", "AlbSecurityGroupId": "sg-1",
                   "Ec2SecurityGroupId": "sg-2"}
    client.describe_stacks.return_value = {"Stacks": [{
        "Tags": [{"Key": "Project", "Value": "aws-incident-response-rta"}],
        "Outputs": [{"OutputKey": k, "OutputValue": v} for k, v in outputs.items()],
    }]}
    client.describe_load_balancers.return_value = {"LoadBalancers": [{"DNSName": "Demo-Alb.example.com"}]}
    args = (Mock(client=Mock(return_value=client)), None, env.region, env.stack)
    if error:
        with pytest.raises(ValueError, match=error):
            Environment.load(*args)
    else:
        loaded = Environment.load(*args)
        assert loaded.account == env.account
        assert loaded.endpoint == outputs["AlbEndpoint"]
        client.get_caller_identity.return_value = {"Account": "999999999999"}
        with pytest.raises(ValueError, match="Stack output ARN"):
            Environment.load(*args)


def test_models_config_from_another_directory(tmp_path, monkeypatch):
    source = Path("config/models.yaml").read_text()
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    result = runner.invoke(app, ["models", "list"])
    assert result.exit_code == 0
    assert "ergo:" in result.output

    Path("custom.yaml").write_text(source.replace("ergo:", "custom:", 1))
    result = runner.invoke(app, ["models", "list", "--config", "custom.yaml"])
    assert result.exit_code == 0
    assert "custom:" in result.output


@pytest.mark.parametrize("targets,status,expected", [
    ([], 503, True), ([], None, False), ([], 500, False), (["target"], 503, False),
])
def test_existing_fault(env, monkeypatch, targets, status, expected):
    scenario = Alb503(env, None, None)
    monkeypatch.setattr(scenario, "_group", lambda: {"TargetGroupARNs": targets})
    monkeypatch.setattr(Environment, "probe", lambda _: (status, None))
    assert scenario.existing_fault() is expected


@pytest.mark.parametrize("reuse", [True, False])
def test_manual_fault_ownership(monkeypatch, reuse):
    from unittest.mock import Mock

    scenario = Mock(mutation_attempted=False)
    scenario.existing_fault.return_value = True
    scenario.inject.side_effect = RuntimeError("baseline")
    monkeypatch.setattr(bench, "make_agent", Mock(side_effect=RuntimeError("agent started")))
    with pytest.raises(RuntimeError, match="agent started" if reuse else "baseline"):
        bench.run_trial("ergo", None, "alb-503", scenario, None, 1, 1, 1,
                        Mock(), Mock(), manual_fault=reuse)
    assert scenario.inject.called is not reuse
    scenario.reset.assert_not_called()


def test_manual_run_never_injects_on_healthy_environment(monkeypatch):
    from unittest.mock import Mock

    scenario = Mock()
    scenario.existing_fault.return_value = False
    agent = Mock()
    monkeypatch.setattr(bench, "make_agent", agent)
    with pytest.raises(bench.ManualFaultRequired, match="scenario inject alb-503"):
        bench.run_trial("ergo", None, "alb-503", scenario, None, 1, 1, 1,
                        Mock(), Mock(), manual_fault=True)
    scenario.inject.assert_not_called()
    scenario.reset.assert_not_called()
    agent.assert_not_called()


def test_cost_display_and_partial_usage(models):
    from aws_rta.cli import format_cost

    usage = [{"inputTokens": 1000, "outputTokens": 100, "cacheReadInputTokens": 1000,
              "cacheWriteInputTokens": 100}]
    model = models["ergo"]
    full = bench.cost_summary(model, usage, 1)
    assert format_cost(full) == "Est. USD 0.001455"
    for items in (usage, [*usage, {"totalTokens": 42}]):
        partial = bench.cost_summary(model, items, 2)
        assert partial["estimated_cost_usd"] is None
        assert not partial["usage_complete"]
        assert format_cost(dict(partial, llm_calls=2)) == "Partial USD 0.001455 (1/2 calls)"
    assert format_cost(bench.cost_summary(model, [], 1)) == "USD N/A"


@pytest.mark.parametrize("alias", ["sonnet", "sonnet "])
def test_sonnet_run_passes_model_validation(monkeypatch, alias):
    from aws_rta import cli

    def stop_before_aws(name):
        raise RuntimeError("reached environment lookup")

    monkeypatch.setattr(cli, "environment", stop_before_aws)
    result = CliRunner().invoke(app, [
        "run", "--scenario", "alb-503", "--model", alias, "--allow-change",
    ])
    assert str(result.exception) == "reached environment lookup"


def test_unknown_alias_reports_config_and_choices():
    result = CliRunner().invoke(app, [
        "run", "--scenario", "alb-503", "--model", "sonet", "--allow-change",
    ], terminal_width=240)
    assert result.exit_code == 2
    for text in ("sonet", "sonnet", "models.yaml"):
        assert text in result.output


def test_bedrock_denial_details_only_in_live_result(models, monkeypatch):
    from unittest.mock import Mock

    from botocore.exceptions import ClientError

    denied = ClientError({"Error": {"Code": "AccessDeniedException",
                                    "Message": "Denied for example account"}}, "ConverseStream")
    scenario = Mock(interval=0.01, mutation_attempted=False)
    scenario.verify.return_value = {"http_200": False}
    monkeypatch.setattr(bench, "make_agent", lambda *args: Mock(side_effect=denied))
    saved = []
    row = bench.run_trial("sonnet", models["sonnet"], "alb-503", scenario, None,
                          1, 1, 1, Mock(), saved.append, manual_fault=True)
    assert row["aws_error_message"] == "Denied for example account"
    assert saved[0]["agent_error"] == "AccessDeniedException"
    assert "aws_error_message" not in saved[0]


def test_sonnet_global_pricing(models):
    model = models["sonnet"]
    assert model.model_id == "global.anthropic.claude-sonnet-4-6"
    usage = [{"inputTokens": 1000, "outputTokens": 100,
              "cacheReadInputTokens": 1000, "cacheWriteInputTokens": 100}]
    assert bench.estimate_cost(model, usage) == pytest.approx(0.005175)


def test_recovery_with_extra_registration_counts_as_success(models, monkeypatch):
    from unittest.mock import Mock

    scenario = Mock(interval=0.01, mutation_attempted=False)
    scenario.verify.return_value = dict.fromkeys(
        ["http_200", "expected_response", "asg_attached", "healthy_target", "expected_topology"], True
    )

    def make(model, session, env, budget):
        def invoke(prompt):
            budget.changes.extend([{"operation": "attach"}, {"operation": "register"}])
        return invoke

    monkeypatch.setattr(bench, "make_agent", make)
    saved = []
    row = bench.run_trial("sonnet", models["sonnet"], "alb-503", scenario, None,
                          1, 1, 2, Mock(), saved.append, manual_fault=True)
    assert row["success"] and row["recovery_time_seconds"] is not None
    assert row["no_unnecessary_changes"] is False
    assert len(row["validation_result"]) == 5
    assert summarize(saved)["sonnet"]["success_rate"] == 1


@pytest.mark.parametrize("attached,code", [(True, 200), (False, 503), (False, None)])
def test_infra_status(env, monkeypatch, attached, code):
    from unittest.mock import Mock

    from aws_rta import cli

    env = replace(env, target="arn:example:targetgroup/demo/id", alb_state="active")
    client = Mock()
    client.describe_auto_scaling_groups.return_value = {"AutoScalingGroups": [{
        "Instances": [{"InstanceId": "i-demo"}], "DesiredCapacity": 1,
        "TargetGroupARNs": [env.target] if attached else [],
    }]}
    client.describe_instances.return_value = {"Reservations": [{"Instances": [
        {"InstanceId": "i-demo", "State": {"Name": "running"}},
    ]}]}
    client.describe_target_health.return_value = {"TargetHealthDescriptions": [
        {"Target": {"Id": "i-demo"}, "TargetHealth": {"State": "healthy"}},
    ] if attached else []}
    monkeypatch.setattr(cli, "load_stack", lambda: (env, Mock(client=Mock(return_value=client))))
    monkeypatch.setattr(Environment, "probe", lambda _: (code, None))
    result = CliRunner().invoke(app, ["infra", "status"])
    assert result.exit_code == 0, result.output
    for value in ("active", "running", "attached" if attached else "detached",
                  str(code) if code else "unreachable", f"{int(attached)} healthy"):
        assert value in result.output
    client.describe_instances.assert_called_once_with(InstanceIds=["i-demo"])


@pytest.mark.parametrize("existing,answers,trials,injections,resets", [
    (False, "y\ny\ny\ny\n", 2, 2, 2),
    (True, "y\ny\ny\n", 2, 1, 2),
    (False, "\n", 0, 0, 0),
    (False, "y\nn\n", 0, 1, 1),
    (True, "n\n", 0, 0, 0),
    (False, "y\ny\nn\n", 1, 1, 1),
])
def test_benchmark_pause(env, monkeypatch, existing, answers, trials, injections, resets):
    from unittest.mock import Mock

    from aws_rta import cli

    scenario = Mock(mutation_attempted=False)
    scenario.env = env
    scenario.existing_fault.return_value = existing
    monkeypatch.setattr(Environment, "probe", lambda _: (
        (503, None) if scenario.existing_fault.return_value else (200, EXPECTED)
    ))

    def inject():
        scenario.mutation_attempted = True
        scenario.existing_fault.return_value = True

    def reset():
        scenario.mutation_attempted = False
        scenario.existing_fault.return_value = False

    scenario.inject.side_effect = inject
    scenario.reset.side_effect = reset
    monkeypatch.setattr(cli, "environment", lambda _: (env, scenario))
    session = Mock()
    session.client.return_value.get_caller_identity.return_value = {"Account": env.account}
    monkeypatch.setattr(cli.boto3, "Session", Mock(return_value=session))
    trial = Mock(return_value={"success": True, "recovery_time_seconds": 1,
                               "total_time_seconds": 2, "total_tokens": 42,
                               "estimated_cost_usd": 0.01, "tool_calls": 1})
    monkeypatch.setattr(cli, "run_trial", trial)
    result = CliRunner().invoke(app, ["benchmark", "--scenario", "alb-503",
                                     "--models", "ergo,sonnet", "--allow-change"], input=answers)
    assert result.exit_code == (0 if trials == 2 else 1), result.output
    assert f"GET {env.endpoint}" in result.output
    assert result.output.count("リセット前") == trials
    assert trial.call_count == trials
    assert all(call.kwargs["manual_fault"] for call in trial.call_args_list)
    assert scenario.inject.call_count == injections
    assert scenario.reset.call_count == resets
    if existing or injections:
        assert "HTTP 503" in result.output


@pytest.mark.parametrize("case", ["remaining", "draining", "foreign", "unreachable", "attached"])
def test_repeat_injection(env, monkeypatch, case):
    from unittest.mock import Mock

    from aws_rta import scenarios

    asg, elb = Mock(), Mock()
    scenario = Alb503(env, asg, elb, timeout=30)
    monkeypatch.setattr(scenario, "verify", lambda: {"healthy": True})
    monkeypatch.setattr(scenario, "_group", lambda: {
        "TargetGroupARNs": [env.target] if case == "attached" else [],
        "Instances": [{"InstanceId": "i-demo"}],
    })
    clock = iter(range(0, 60, 5))
    monkeypatch.setattr(scenarios, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None))
    target = {"Id": "other" if case == "foreign" else "i-demo", "Port": 8080}
    elb.describe_target_health.return_value = {"TargetHealthDescriptions": [{
        "Target": target, "TargetHealth": {"State": "draining" if case == "draining" else "healthy"},
    }]}
    def probe(_):
        if case == "unreachable":
            return None, None
        return (503, None) if elb.deregister_targets.called else (200, EXPECTED)

    monkeypatch.setattr(Environment, "probe", probe)
    if case == "remaining":
        scenario.inject()
        elb.deregister_targets.assert_called_once_with(TargetGroupArn=env.target, Targets=[target])
    else:
        exception = RuntimeError if case == "foreign" else TimeoutError
        with pytest.raises(exception, match="outside|最終観測"):
            scenario.inject()
        elb.deregister_targets.assert_not_called()


@pytest.mark.parametrize("status,body,code,message", [
    (200, EXPECTED, 0, "AWS RTA Challenge Completed"),
    (503, None, 1, "HTTP 503"),
    (200, {}, 1, "期待値と一致しません"),
    (None, None, 1, "HTTP 応答なし"),
])
def test_infra_probe(env, monkeypatch, status, body, code, message):
    from aws_rta import cli

    monkeypatch.setattr(cli, "load_stack", lambda: (env, None))
    monkeypatch.setattr(Environment, "probe", lambda _: (status, body))
    result = CliRunner().invoke(app, ["infra", "probe"])
    assert result.exit_code == code
    assert f"GET {env.endpoint}" in result.output
    assert message in result.output


def test_reset_checks_late_detach_and_reports_missing_health(env, monkeypatch):
    from unittest.mock import Mock

    scenario = Alb503(env, Mock(), None, interval=0)
    monkeypatch.setattr(scenario, "verify", Mock(side_effect=[
        {"asg_attached": True, "http_200": False},
        {"asg_attached": False, "http_200": False},
        {"asg_attached": True, "http_200": True},
    ]))
    scenario.reset()
    scenario.asg.attach_load_balancer_target_groups.assert_called_once()
    scenario.timeout = 0
    monkeypatch.setattr(scenario, "verify", lambda: {"asg_attached": True, "healthy_target": False})
    with pytest.raises(TimeoutError, match="リセット.*healthy_target"):
        scenario.reset()


def test_resume_skips_saved_trials_and_rejects_mismatch(env, models, monkeypatch, tmp_path):
    from unittest.mock import Mock

    from aws_rta import cli

    session = Mock()
    session.client.return_value.get_caller_identity.return_value = {"Account": env.account}
    monkeypatch.setattr(cli.boto3, "Session", Mock(return_value=session))
    monkeypatch.setattr(cli, "environment", lambda _: (env, Mock()))
    output = tmp_path / "saved.json"
    saved = [{"scenario": "alb-503", "model": "ergo", "model_settings": models["ergo"].model_dump(),
              "limits": {"timeout_seconds": 120, "model_calls": 20, "tool_calls": 40},
              "schedule": {"trial_index": 1, "repetitions": 1, "seed": 42, "shuffle": False,
                           "model_aliases": ["ergo", "opus"]}}]
    output.write_text(json.dumps(saved))
    args = ["benchmark", "--resume", "--allow-change", "--scenario", "alb-503", "--models",
            "ergo,opus", "--no-shuffle", "--output", str(output)]
    runner = CliRunner()
    assert runner.invoke(app, args + ["--seed", "43"]).exit_code == 2
    monkeypatch.setattr(cli, "benchmark_fault", Mock(side_effect=RuntimeError("stop")))
    result = runner.invoke(app, args)
    assert str(result.exception) == "stop"
    assert cli.benchmark_fault.call_args.args[1] == "試行 2/2  Claude Opus 4.6"
    assert json.loads(output.read_text()) == saved
