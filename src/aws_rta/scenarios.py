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
        self._wait(lambda: self.env.probe()[0] == 503)

    def reset(self) -> None:
        if self.env.target not in self._group()["TargetGroupARNs"]:
            self.asg.attach_load_balancer_target_groups(
                AutoScalingGroupName=self.env.asg, TargetGroupARNs=[self.env.target]
            )
        self._wait(lambda: all(self.verify().values()))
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
