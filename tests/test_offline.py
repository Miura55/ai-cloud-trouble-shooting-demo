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
    assert set(models) == {"ergo", "sonnet", "haiku"}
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
        yield {"metadata": {"usage": {"inputTokens": 2, "outputTokens": 3, "totalTokens": 5},
                            "metrics": {"latencyMs": 41}}}

    async def read(model):
        return [event async for event in model.stream([])]

    monkeypatch.setattr(BedrockModel, "stream", stream)
    budget = Budget(monotonic() + 10, 1, 1, lambda _: None)
    model = ObservedBedrock(budget, model_id="global.amazon.ergo-1.0", boto_session=session)
    assert len(asyncio.run(read(model))) == 2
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
        scenario.inject()
        assert scenario.mutation_attempted
        stub.assert_no_pending_responses()


def test_baseline_failure_does_not_reset(env, monkeypatch):
    scenario = Alb503(env, None, None)
    monkeypatch.setattr(scenario, "verify", lambda: {"baseline": False})
    with pytest.raises(RuntimeError, match="healthy baseline"):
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


def test_cost_uses_per_request_tiering(models):
    model = models["haiku"]
    assert bench.estimate_cost(model, [
        {"inputTokens": 100000, "outputTokens": 0},
        {"inputTokens": 200000, "outputTokens": 10},
    ]) == pytest.approx(0.110025)


def test_shuffle_is_seeded():
    keys = ["ergo", "sonnet", "haiku"]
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
    monkeypatch.setattr(cli, "execute", lambda *args: invocations.append(args))
    runner = CliRunner()
    assert runner.invoke(app, ["run", "--scenario", "alb-503", "--model", "ergo"]).exit_code == 0
    assert runner.invoke(app, ["benchmark", "--scenario", "alb-503",
                               "--models", "ergo,sonnet", "--runs", "5", "--seed", "42"]).exit_code == 0
    assert invocations[0][:2] == ("alb-503", ["ergo"])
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
                    Path("config/models.yaml"), None, True)
    factory.assert_any_call(profile_name=override)
    factory.assert_called_with(profile_name=override, region_name=env.region)
