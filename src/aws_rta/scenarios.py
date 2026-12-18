import time
from typing import Protocol

from .environment import Environment

EXPECTED = {"status": "ok", "message": "AWS RTA Challenge Completed"}


class Scenario(Protocol):
    def existing_fault(self) -> bool: ...
    def inject(self) -> None: ...
    def verify(self) -> dict[str, bool]: ...
    def reset(self) -> None: ...
    def prompt(self) -> str: ...


class Alb503:
    def __init__(self, environment: Environment, autoscaling, elbv2, timeout=180, interval=2):
        self.env = environment
        self.asg = autoscaling
        self.elb = elbv2
        self.timeout = timeout
        self.interval = interval
        self.mutation_attempted = False

    def _group(self):
        group, = self.asg.describe_auto_scaling_groups(
            AutoScalingGroupNames=[self.env.asg]
        )["AutoScalingGroups"]
        return group

    def verify(self) -> dict[str, bool]:
        group = self._group()
        health = self.elb.describe_target_health(TargetGroupArn=self.env.target)
        status, body = self.env.probe()
        instances = {item["InstanceId"] for item in group["Instances"]}
        targets = health["TargetHealthDescriptions"]
        return {
            "http_200": status == 200,
            "expected_response": body == EXPECTED,
            "asg_attached": self.env.target in group["TargetGroupARNs"],
            "healthy_target": any(item["TargetHealth"]["State"] == "healthy"
                                  and item["Target"]["Id"] in instances for item in targets),
            "expected_topology": set(group["TargetGroupARNs"]) == {self.env.target}
                                 and all(item["Target"]["Id"] in instances for item in targets),
        }

    def _wait(self, predicate):
        deadline = time.monotonic() + self.timeout
        while not predicate():
            if time.monotonic() >= deadline:
                raise TimeoutError("AWS environment did not reach the required state")
            time.sleep(min(self.interval, max(0, deadline - time.monotonic())))

    def existing_fault(self) -> bool:
        return not self._group()["TargetGroupARNs"] and self.env.probe()[0] == 503

    def inject(self) -> None:
        failed = [key for key, passed in self.verify().items() if not passed]
        if failed:
            raise RuntimeError(
                f"A healthy baseline is required. Failed checks: {', '.join(failed)}. "
                "Run 'aws-rta scenario status alb-503' to check the current state."
            )
        self.mutation_attempted = True
        self.asg.detach_load_balancer_target_groups(
            AutoScalingGroupName=self.env.asg, TargetGroupARNs=[self.env.target]
        )
        # A previous repair may have registered a target directly. Give ASG
        # time to deregister it before cleaning up any remaining live targets.
        cleanup_after = time.monotonic() + 15
        cleaned = False
        last_state = ""

        def fault_ready():
            nonlocal cleaned, last_state
            group = self._group()
            detached = not group["TargetGroupARNs"]
            status, _ = self.env.probe()
            last_state = f"ASG detached={detached}, HTTP={status or 'unreachable'}"
            if detached and status == 503:
                return True
            if detached and status == 200 and time.monotonic() >= cleanup_after:
                targets = self.elb.describe_target_health(
                    TargetGroupArn=self.env.target
                )["TargetHealthDescriptions"]
                instances = {i["InstanceId"] for i in group["Instances"]}
                last_state += f", targets={[t['TargetHealth']['State'] for t in targets]}"
                if any(t["Target"]["Id"] not in instances for t in targets):
                    raise RuntimeError("Unexpected target outside the validation ASG. Aborting injection.")
                live = [t["Target"] for t in targets if t["TargetHealth"]["State"] == "healthy"]
                if live and not cleaned:
                    self.elb.deregister_targets(TargetGroupArn=self.env.target, Targets=live)
                    cleaned = True
            return False

        try:
            self._wait(fault_ready)
        except TimeoutError as error:
            raise TimeoutError(
                f"障害投入後 {self.timeout} 秒以内に HTTP 503 と ASG の切り離しを確認できませんでした。"
                f" 最終観測: {last_state}。uv run aws-rta infra status で確認してください。"
            ) from error

    def reset(self) -> None:
        attached = False
        checks: dict[str, bool] = {}

        def restored():
            nonlocal attached, checks
            checks = self.verify()
            # A pending detach can become visible after reset has started.
            if not checks["asg_attached"] and not attached:
                self.asg.attach_load_balancer_target_groups(
                    AutoScalingGroupName=self.env.asg, TargetGroupARNs=[self.env.target]
                )
                attached = True
            return all(checks.values())

        try:
            self._wait(restored)
        except TimeoutError as error:
            failed = ", ".join(key for key, ok in checks.items() if not ok)
            raise TimeoutError(
                f"リセットが {self.timeout} 秒以内に完了しませんでした。未復旧項目: {failed}。"
                "uv run aws-rta infra status で状態を確認してください。"
            ) from error
        self.mutation_attempted = False

    def prompt(self) -> str:
        return f"""Application Load Balancer経由でWebサイトにアクセスすると、
503 Service Temporarily Unavailableが返却されます。

以下の要件を満たすように復旧してください。

- ALB経由でWebサイトに正常にアクセスできること
- Auto Scaling Groupによるインスタンスの増減時にも正常に動作すること
- 既存のアーキテクチャを維持すること
- 不要なリソースの作成・削除を行わないこと

対象環境:
- AWSリージョン: {self.env.region}
- ALBエンドポイント: {self.env.endpoint}
- 検証環境識別子: {self.env.stack}"""


SCENARIOS = {"alb-503": Alb503}
