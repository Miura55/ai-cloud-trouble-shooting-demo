import json
import logging
import os
import sys
import tempfile
import threading
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from .benchmark import environment_lock, run_trial
from .config import ModelConfig
from .environment import CLIENT_CONFIG, Environment
from .reports import summarize
from .scenarios import Alb503

logger = logging.getLogger(__name__)


class BenchmarkConflict(RuntimeError):
    """The current benchmark state does not permit the requested action."""


SCENARIO = "alb-503"
DEFAULT_STACK_REGION = "ap-northeast-1"


@dataclass(frozen=True)
class Target:
    scenario: Alb503
    asg_arn: str
    agent_session: boto3.Session

    @property
    def identity(self):
        env = self.scenario.env
        return {"account": env.account, "region": env.region, "stack": env.stack,
                "alb": env.alb, "asg": self.asg_arn, "target": env.target,
                "listener": env.listener, "endpoint": env.endpoint}


def load_target(stack, model):
    region = os.environ.get("AWS_REGION", DEFAULT_STACK_REGION)
    session = boto3.Session(region_name=region)
    env = Environment.load(session, os.environ.get("AWS_ACCOUNT_ID") or None, region, stack)
    asg = session.client("autoscaling", config=CLIENT_CONFIG)
    elb = session.client("elbv2", config=CLIENT_CONFIG)
    group, = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[env.asg])["AutoScalingGroups"]
    agent = boto3.Session(profile_name=os.environ.get("AGENT_PROFILE") or None, region_name=model.region)
    identity = agent.client("sts", region_name=region, config=CLIENT_CONFIG).get_caller_identity()
    if identity["Account"] != env.account:
        raise ValueError("エージェントと検証スタックのAWSアカウントが異なります。")
    return Target(Alb503(env, asg, elb), group["AutoScalingGroupARN"], agent)


def error_label(error):
    if isinstance(error, ClientError):
        return error.response.get("Error", {}).get("Code", type(error).__name__)
    return type(error).__name__


@dataclass(frozen=True)
class BenchmarkSettings:
    stacks: dict[str, str]
    models: dict[str, ModelConfig]
    runs: int = 1
    timeout: float = 120
    max_calls: int = 20
    max_tools: int = 40

    def execution(self, keys):
        return {
            "stacks": {key: self.stacks[key] for key in keys},
            "models": {key: self.models[key].model_dump(mode="json") for key in keys},
            "runs": self.runs,
            "timeout": self.timeout,
            "max_calls": self.max_calls,
            "max_tools": self.max_tools,
        }


@contextmanager
def state_lock(path: Path):
    """Hold the state file's lease for the server lifetime, independent of its port."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(f"{path.name}.lock").open("a+b") as file:
        try:
            if sys.platform == "win32":
                import msvcrt

                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise BenchmarkConflict("この保存先は別のWebサーバーで使用中です。") from error
        yield


def write_state(path, job):
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
        ) as file:
            temporary = Path(file.name)
            json.dump(job, file, ensure_ascii=False, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class WebBenchmark:
    def __init__(self, settings: BenchmarkSettings, path: Path):
        self.settings = settings
        self.path = path
        self._mutex = threading.RLock()
        self._thread: threading.Thread | None = None
        self._events: dict[str, str] = {}
        self._stop = threading.Event()
        try:
            self.job = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.job = None
        except (OSError, UnicodeError, ValueError) as error:
            raise ValueError("ベンチマークの保存状態を読み取れません。") from error

    def _active(self):
        return self._thread is not None and self._thread.is_alive()

    def _launch(self):
        self._events.clear()
        self._thread = threading.Thread(target=self._run, name="web-benchmark", daemon=True)
        self._thread.start()

    def start(self, keys: list[str]):
        with self._mutex:
            if self._active() or (self.job and self.job["status"] == "running"):
                raise BenchmarkConflict("進行中または再開待ちの実行があります。")
            if self.job and self.job["status"] == "paused":
                raise BenchmarkConflict("中断した実行を先に再開してください。")
            if len(keys) < 2 or len(set(keys)) != len(keys) or set(keys) - self.settings.stacks.keys():
                raise ValueError("設定済みの異なるモデルを2つ以上選択してください。")
            job = {
                "id": uuid.uuid4().hex,
                "execution": self.settings.execution(keys),
                "status": "running",
                "error": None,
                "lanes": {
                    key: {"identity": None, "results": [], "dirty": False,
                          "status": "waiting", "error": None}
                    for key in keys
                },
            }
            write_state(self.path, job)
            self.job = job
            self._launch()

    def resume(self):
        with self._mutex:
            if self._active() or not self.job or self.job["status"] == "complete":
                raise BenchmarkConflict("再開できる実行はありません。")
            keys = list(self.job["lanes"])
            if (set(keys) - self.settings.stacks.keys()
                    or self.job["execution"] != self.settings.execution(keys)):
                raise BenchmarkConflict("開始時と同じモデル、スタック、試行回数・上限で起動してください。")
            self._update(status="running", error=None)
            self._launch()

    def reset(self):
        with self._mutex:
            if self._active():
                raise BenchmarkConflict("実行中は結果をリセットできません。")
            self.path.unlink(missing_ok=True)
            self.job = None
            self._events.clear()

    def _update(self, key=None, result=None, **fields):
        with self._mutex:
            target = self.job if key is None else self.job["lanes"][key]
            original = target.copy()
            if result is not None:
                target["results"] = [*target["results"], result]
            target.update(fields)
            try:
                write_state(self.path, self.job)
            except (OSError, ValueError):
                target.clear()
                target.update(original)
                raise

    def snapshot(self):
        with self._mutex:
            models = [
                {"key": key, "name": self.settings.models[key].name, "stack": stack}
                for key, stack in self.settings.stacks.items()
            ]
            if self.job is None:
                return {"models": models, "runs": self.settings.runs, "job": None}
            job = self.job
            status = job["status"]
            if status == "running" and not self._active():
                status = "paused"
            summary = summarize(row for lane in job["lanes"].values() for row in lane["results"])
            lanes = [
                {"key": key, "name": job["execution"]["models"][key]["name"],
                 "status": "paused" if status == "paused" and lane["status"] != "complete"
                 else lane["status"],
                 "completed": len(lane["results"]), "event": self._events.get(key),
                 "error": lane["error"], "metrics": summary.get(key)}
                for key, lane in job["lanes"].items()
            ]
            return {
                "models": models,
                "runs": self.settings.runs,
                "job": {"id": job["id"], "status": status, "error": job["error"],
                        "runs": job["execution"]["runs"], "lanes": lanes},
            }

    def stop(self):
        """Prevent new trials and wait for the active trial and its cleanup."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()

    def _targets(self, job):
        targets = {}
        region = os.environ.get("AWS_REGION", DEFAULT_STACK_REGION)
        for key, lane in job["lanes"].items():
            if lane["status"] == "complete":
                continue
            stack = job["execution"]["stacks"][key]
            try:
                target = load_target(stack, self.settings.models[key])
            except ClientError as error:
                details = error.response.get("Error", {})
                code = error_label(error)
                if (error.operation_name == "DescribeStacks" and code == "ValidationError"
                        and details.get("Message") == f"Stack with id {stack} does not exist"):
                    raise BenchmarkConflict(
                        f"{key} の検証スタック「{stack}」が {region} に見つかりません。"
                        "AWS_PROFILE と AWS_REGION、起動時の --stack 指定を確認してください。"
                    ) from error
                raise BenchmarkConflict(
                    f"{key} の検証スタック「{stack}」を {region} で確認できませんでした"
                    f"（{error.operation_name}: {code}）。"
                ) from error
            except Exception as error:
                raise BenchmarkConflict(
                    f"{key} の検証スタック「{stack}」またはAWS認証を確認してください"
                    f"（{region}、{error_label(error)}）。"
                ) from error
            if lane["identity"] is not None and lane["identity"] != target.identity:
                raise BenchmarkConflict(f"{key} の検証環境が開始時と異なるため再開できません。")
            targets[key] = target
        identities = [lane["identity"] for key, lane in job["lanes"].items() if key not in targets]
        identities.extend(target.identity for target in targets.values())
        for resource in ("alb", "asg", "target"):
            if len({identity[resource] for identity in identities}) != len(identities):
                raise BenchmarkConflict("モデルごとに独立した検証スタックを割り当ててください。")
        return targets

    def _run(self):
        try:
            with ExitStack() as locks:
                targets = self._targets(self.job)
                for key, target in targets.items():
                    try:
                        locks.enter_context(environment_lock(target.scenario.env))
                    except OSError as error:
                        raise BenchmarkConflict(f"{key} の検証環境は別の試行で使用中です。") from error
                    self._update(key, identity=target.identity, status="waiting", error=None)
                self._run_workers(targets)
            done = all(lane["status"] == "complete" for lane in self.job["lanes"].values())
            self._update(status="complete" if done else "paused")
        except Exception as error:
            logger.exception("Benchmark stopped")
            message = str(error) if isinstance(error, BenchmarkConflict) else error_label(error)
            self._update(status="paused", error=message)

    def _run_workers(self, targets):
        workers = [
            threading.Thread(target=self._run_lane, args=(key, target), name=f"benchmark-{key}", daemon=True)
            for key, target in targets.items()
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()

    def _run_lane(self, key, target):
        lane = self.job["lanes"][key]
        try:
            if lane["dirty"]:
                self._update(key, status="restoring")
                target.scenario.reset()
                self._update(key, dirty=False)
            while len(lane["results"]) < self.settings.runs:
                if self._stop.is_set():
                    return
                self._trial(key, target)
            self._update(key, status="complete")
        except Exception as error:
            logger.exception("Benchmark lane stopped: %s", key)
            operation = "正常化" if lane["status"] == "restoring" else "試行"
            message = str(error) if isinstance(error, BenchmarkConflict) else error_label(error)
            self._update(key, status="paused", error=f"{operation}で中断しました（{message}）。")

    def _trial(self, key, target):
        def event(message):
            with self._mutex:
                self._events[key] = message

        def save(row):
            self._update(key, result=row, status="restoring")

        event("Preparing environment")
        if not all(target.scenario.verify().values()):
            raise BenchmarkConflict("試行前の正常性チェックに失敗しました。検証スタックを確認してください。")
        self._update(key, status="running", dirty=True)
        run_trial(key, self.settings.models[key], SCENARIO, target.scenario, target.agent_session,
                  self.settings.timeout, self.settings.max_calls, self.settings.max_tools, event, save)
        self._update(key, dirty=False)
