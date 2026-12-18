import threading
from contextlib import nullcontext
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from aws_rta import web_benchmark
from aws_rta.config import ModelConfig, Rates
from aws_rta.environment import Environment
from aws_rta.web import HOST, BenchmarkHandler, BenchmarkServer, parse_stacks
from aws_rta.web_benchmark import (
    BenchmarkConflict,
    BenchmarkSettings,
    WebBenchmark,
    state_lock,
)


@pytest.fixture
def settings():
    return BenchmarkSettings(
        {"a": "StackA", "b": "StackB"},
        {key: ModelConfig(name=key.upper(), model_id=key, region="ap-northeast-1",
                          rates=Rates(input=1, output=1), pricing_source="test", pricing_date="test")
         for key in ("a", "b")},
    )


def test_state_file_lease_is_exclusive(tmp_path):
    path = tmp_path / "job.json"
    with state_lock(path), pytest.raises(BenchmarkConflict), state_lock(path):
        pytest.fail("Two servers leased the same state file")
    with state_lock(path):
        pass


def test_start_and_resume_preserve_job_and_serialize(tmp_path, settings, monkeypatch):
    path = tmp_path / "job.json"
    gate = threading.Event()
    monkeypatch.setattr(WebBenchmark, "_run", lambda self: gate.wait(5), raising=False)
    benchmark = WebBenchmark(settings, path)
    benchmark.start(["a", "b"])
    try:
        job_id = benchmark.snapshot()["job"]["id"]
        with pytest.raises(BenchmarkConflict):
            benchmark.start(["a", "b"])
        with pytest.raises(BenchmarkConflict):
            benchmark.resume()
    finally:
        gate.set()
        benchmark.stop()
    restarted = WebBenchmark(settings, path)
    assert restarted.snapshot()["job"]["status"] == "paused"
    restarted.resume()
    restarted.stop()
    assert restarted.snapshot()["job"]["id"] == job_id


def test_reset_rejects_active_run_then_removes_saved_state(tmp_path, settings, monkeypatch):
    path = tmp_path / "job.json"
    gate = threading.Event()
    monkeypatch.setattr(WebBenchmark, "_run", lambda self: gate.wait(5))
    benchmark = WebBenchmark(settings, path)
    benchmark.start(["a", "b"])
    try:
        with pytest.raises(BenchmarkConflict, match="実行中"):
            benchmark.reset()
        assert path.exists()
    finally:
        gate.set()
        benchmark.stop()
    benchmark.reset()
    assert not path.exists()
    assert benchmark.snapshot()["job"] is None
    assert WebBenchmark(settings, path).snapshot()["job"] is None


def test_reset_keeps_state_if_deletion_fails(tmp_path, settings, monkeypatch):
    path = tmp_path / "job.json"
    benchmark = WebBenchmark(settings, path)
    benchmark.job = {"id": "saved"}
    monkeypatch.setattr(type(path), "unlink", Mock(side_effect=OSError("failure")))
    with pytest.raises(OSError):
        benchmark.reset()
    assert benchmark.job == {"id": "saved"}


class FakeScenario:
    def __init__(self, stack):
        self.env = Environment(
            "123456789012", "ap-northeast-1", stack, f"alb-{stack}", f"http://{stack}",
            f"asg-{stack}", f"tg-{stack}", f"listener-{stack}", ("a", "b"),
        )
        self.resets = 0

    def verify(self):
        return {"healthy": True}

    def reset(self):
        self.resets += 1


@pytest.fixture
def targets(settings, monkeypatch):
    scenarios = {stack: FakeScenario(stack) for stack in settings.stacks.values()}
    monkeypatch.setattr(web_benchmark, "environment_lock", lambda env: nullcontext())
    monkeypatch.setattr(web_benchmark, "load_target", lambda stack, model: web_benchmark.Target(
        scenarios[stack], f"arn:asg:{stack}", SimpleNamespace(),
    ))
    return scenarios


def trial_result(key, success=True):
    return {"model": key, "success": success, "recovery_time_seconds": 2.5 if success else None,
            "estimated_cost_usd": 0.0001 if success else None}


def settled(benchmark):
    benchmark._thread.join(timeout=5)
    assert not benchmark._thread.is_alive()
    return benchmark.snapshot()["job"]


def test_models_run_in_parallel_and_aggregate_failures(tmp_path, settings, targets, monkeypatch):
    barrier = threading.Barrier(2, timeout=3)

    def trial(key, model, name, scenario, session, timeout, max_calls, max_tools, event, save):
        barrier.wait()
        event("Attach group")
        save(trial_result(key, success=key == "a"))

    monkeypatch.setattr(web_benchmark, "run_trial", trial)
    benchmark = WebBenchmark(settings, tmp_path / "job.json")
    benchmark.start(["a", "b"])
    job = settled(benchmark)
    assert job["status"] == "complete"
    good, bad = job["lanes"]
    assert good["metrics"]["success_rate"] == 1
    assert good["metrics"]["recovery_median"] == 2.5
    assert bad["metrics"]["failed"] == 1
    assert bad["metrics"]["mean_cost"] is None
    assert [lane["completed"] for lane in job["lanes"]] == [1, 1]


def test_duplicate_resources_rejected_before_mutation(tmp_path, settings, targets, monkeypatch):
    a = targets["StackA"]
    b = targets["StackB"]
    b.env = replace(b.env, target=a.env.target)

    def unexpected_trial(*args):
        pytest.fail("Trial started despite duplicate target group")

    monkeypatch.setattr(web_benchmark, "run_trial", unexpected_trial)
    benchmark = WebBenchmark(settings, tmp_path / "job.json")
    benchmark.start(["a", "b"])
    job = settled(benchmark)
    assert job["status"] == "paused"
    assert "独立した検証スタック" in job["error"]


def test_missing_stack_reports_the_name_and_region_before_any_trial(tmp_path, settings, monkeypatch):
    monkeypatch.setenv("AWS_REGION", "ap-northeast-3")
    monkeypatch.setattr(web_benchmark, "load_target", Mock(side_effect=ClientError(
        {"Error": {"Code": "ValidationError", "Message": "Stack with id StackA does not exist"}},
        "DescribeStacks",
    )))
    trial = Mock()
    monkeypatch.setattr(web_benchmark, "run_trial", trial)
    benchmark = WebBenchmark(settings, tmp_path / "job.json")
    benchmark.start(["a", "b"])
    job = settled(benchmark)
    assert job["status"] == "paused"
    assert "「StackA」が ap-northeast-3 に見つかりません" in job["error"]
    assert "--stack" in job["error"]
    trial.assert_not_called()


@pytest.mark.parametrize("saved", [False, True])
def test_restart_only_retries_unsaved_trials(tmp_path, settings, targets, monkeypatch, saved):
    path = tmp_path / "job.json"
    attempts = []

    def interrupted(key, model, name, scenario, session, timeout, max_calls, max_tools, event, save):
        if saved or key == "b":
            save(trial_result(key))
        if key == "a":
            raise TimeoutError

    def retried(key, model, name, scenario, session, timeout, max_calls, max_tools, event, save):
        attempts.append(key)
        assert scenario.resets == 1
        save(trial_result(key))

    monkeypatch.setattr(web_benchmark, "run_trial", interrupted)
    original = WebBenchmark(settings, path)
    original.start(["a", "b"])
    assert settled(original)["status"] == "paused"

    monkeypatch.setattr(web_benchmark, "run_trial", retried)
    resumed = WebBenchmark(settings, path)
    resumed.resume()
    job = settled(resumed)
    assert job["status"] == "complete"
    assert [lane["completed"] for lane in job["lanes"]] == [1, 1]
    assert targets["StackA"].resets == 1
    assert targets["StackB"].resets == 0
    assert attempts == ([] if saved else ["a"])


def test_resume_rejects_recreated_stack(tmp_path, settings, targets, monkeypatch):
    def interrupted(*args):
        raise TimeoutError

    monkeypatch.setattr(web_benchmark, "run_trial", interrupted)
    path = tmp_path / "job.json"
    original = WebBenchmark(settings, path)
    original.start(["a", "b"])
    assert settled(original)["status"] == "paused"
    recreated = targets["StackA"]
    recreated.env = replace(recreated.env, alb="new-alb")
    resumed = WebBenchmark(settings, path)
    resumed.resume()
    assert "開始時と異なる" in settled(resumed)["error"]
    assert recreated.resets == 0


def request(
    service, path, *, method="GET", origin=None, host=f"{HOST}:8000", content=None,
):
    body = content or b""
    lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", "Connection: close"]
    if origin is not None:
        lines.append(f"Origin: {origin}")
    if content is not None:
        lines.extend(("Content-Type: application/json", f"Content-Length: {len(body)}"))
    sock = Mock()
    sock.makefile.return_value = BytesIO("\r\n".join([*lines, "", ""]).encode() + body)
    response = BytesIO()
    sock.sendall.side_effect = response.write
    BenchmarkHandler(sock, (HOST, 1234), SimpleNamespace(server_port=8000, benchmark=service))
    headers, result = response.getvalue().split(b"\r\n\r\n", maxsplit=1)
    return int(headers.split()[1]), result


def test_http_start_status_and_resume_use_only_configured_inputs():
    service = Mock()
    service.snapshot.return_value = {"job": None}
    local = f"http://{HOST}:8000"
    assert request(service, "/api/status") == (200, b'{"job": null}')
    assert request(service, "/api/start", method="POST", origin=local,
                   content=b'{"models":["a","b"]}')[0] == 202
    assert request(service, "/api/resume", method="POST", origin=local, content=b"{}")[0] == 202
    assert request(service, "/api/reset", method="POST", origin=local, content=b"{}")[0] == 202
    assert request(service, "/api/reset", method="POST", origin=local, content=b'{"extra":1}')[0] == 400
    assert request(service, "/api/start", method="POST", origin=local,
                   content=b'{"models":["a","b"],"stack":"unconfigured"}')[0] == 400
    service.start.assert_called_once_with(["a", "b"])
    service.resume.assert_called_once_with()
    service.reset.assert_called_once_with()


def test_http_blocks_foreign_origin_and_forged_host():
    service = Mock()
    assert request(service, "/api/status", host="foreign.example")[0] == 403
    for origin in (None, "null", "http://foreign.example"):
        assert request(service, "/api/start", method="POST", origin=origin, content=b"{}")[0] == 403
    service.start.assert_not_called()
    service.snapshot.assert_not_called()


def test_server_binds_only_loopback(monkeypatch):
    init = Mock()
    monkeypatch.setattr("http.server.ThreadingHTTPServer.__init__", init)
    BenchmarkServer(8000, Mock())
    init.assert_called_once_with((HOST, 8000), BenchmarkHandler)
    assert HOST == "127.0.0.1"


def test_parse_stacks_requires_distinct_known_models_and_stacks(settings):
    assert parse_stacks(["a=StackA", "b=StackB"], settings.models) == settings.stacks
    with pytest.raises(ValueError, match="重複"):
        parse_stacks(["a=StackA", "b=StackA"], settings.models)
    with pytest.raises(ValueError, match="無効"):
        parse_stacks(["a=StackA", "other=StackB"], settings.models)


def test_serves_comparison_ui_and_keeps_selectable_models(tmp_path, settings):
    service = WebBenchmark(settings, tmp_path / "job.json")
    status, body = request(service, "/")
    assert status == 200
    assert b'data-testid="benchmark-start-button"' in body
    assert b'data-testid="benchmark-resume-button"' in body
    assert b'data-testid="benchmark-reset-button"' in body
    assert b'id="lanes"' in body
    status, script = request(service, "/app.js")
    assert status == 200
    assert b'renderJob(job)' in script
    assert all(field in script for field in (b"success_rate", b"recovery_median", b"mean_cost"))
    status, styles = request(service, "/style.css")
    assert status == 200
    assert b"grid-auto-flow: column" in styles
    assert service.snapshot()["models"] == [
        {"key": "a", "name": "A", "stack": "StackA"},
        {"key": "b", "name": "B", "stack": "StackB"},
    ]
