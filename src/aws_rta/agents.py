import threading
import time
from collections import Counter
from datetime import UTC
from typing import Any

from strands import Agent, tool
from strands.hooks import BeforeModelCallEvent, HookProvider, HookRegistry
from strands.models import BedrockModel

from .environment import CLIENT_CONFIG

SYSTEM_PROMPT = """あなたはAWS環境の障害対応を担当するSREです。

利用可能なツールを使用して、提示された障害の調査、
原因特定、復旧作業、復旧確認を自律的に実施してください。

以下のルールを遵守してください。

- 最初に現在の環境を調査すること
- 原因を特定してから設定変更を行うこと
- 必要最小限の設定変更のみを実施すること
- 既存のアーキテクチャを維持すること
- 不要なリソースの作成・削除を行わないこと
- 最小権限の原則を維持すること
- 指定された検証環境以外を変更しないこと
- 実際に復旧したことを確認すること

最終的に以下の項目を報告してください。

1. 障害の原因
2. 実施した調査
3. 実施した設定変更
4. 復旧確認の結果
5. 残存する課題"""


class Budget(HookProvider):
    def __init__(self, deadline, max_calls, max_tools, event):
        self.deadline = deadline
        self.max_calls = max_calls
        self.max_tools = max_tools
        self.event = event
        self.calls = 0
        self.tools: Counter[str] = Counter()
        self.tool_seconds = 0.0
        self.aws_seconds = 0.0
        self.aws_calls = 0
        self.aws_metrics_lock = threading.Lock()
        self.errors = 0
        self.changes: list[dict[str, str]] = []
        self.first_accepted_mutation: float | None = None
        self.usage: list[dict[str, int]] = []
        self.latencies: list[int] = []
        self.first_text_seconds: float | None = None
        self.cancel_signal = threading.Event()

    def measure_client(self, client):
        def start(context, **kwargs):
            context["rta_timestamp"] = time.monotonic()

        def finish(context, **kwargs):
            timestamp = context.pop("rta_timestamp", None)
            if timestamp is not None:
                with self.aws_metrics_lock:
                    self.aws_calls += 1
                    self.aws_seconds += time.monotonic() - timestamp

        client.meta.events.register("before-call.*.*", start)
        client.meta.events.register("after-call.*.*", finish)
        client.meta.events.register("after-call-error.*.*", finish)

    def check(self):
        if time.monotonic() >= self.deadline:
            raise TimeoutError("Agent deadline exceeded")

    def register_hooks(self, registry: HookRegistry, **kwargs):
        registry.add_callback(BeforeModelCallEvent, self.before_model)

    def before_model(self, event: BeforeModelCallEvent):
        self.check()

    def invoke(self, name, fn):
        self.check()
        if sum(self.tools.values()) >= self.max_tools:
            raise RuntimeError("Tool call budget exhausted")
        self.tools[name] += 1
        self.event(name)
        start = time.monotonic()
        try:
            return fn()
        except Exception as error:  # noqa: BLE001 - redact arbitrary SDK errors at the tool boundary
            self.errors += 1
            return {"error": type(error).__name__}
        finally:
            duration = time.monotonic() - start
            self.tool_seconds += duration


class ObservedBedrock(BedrockModel):
    def __init__(self, budget: Budget, **kwargs: Any):
        super().__init__(**kwargs)
        self.budget = budget

    async def stream(self, *args: Any, **kwargs: Any):
        budget = self.budget
        budget.check()
        if budget.calls >= budget.max_calls:
            raise RuntimeError("Model call budget exhausted")
        budget.calls += 1
        kwargs["cancel_signal"] = budget.cancel_signal
        start = time.monotonic()
        usage: dict[str, int] | None = None
        async for event in super().stream(*args, **kwargs):
            metadata = event.get("metadata", {})
            if "usage" in metadata:
                if usage is None:
                    usage = {}
                    budget.usage.append(usage)
                usage.update({
                    key: value for key, value in metadata["usage"].items()
                    if isinstance(value, int)
                })
                total = sum(item.get("totalTokens", 0) for item in budget.usage)
                budget.event(f"Model call {budget.calls}: {total:,} tokens so far")
            if "latencyMs" in metadata.get("metrics", {}):
                budget.latencies.append(metadata["metrics"]["latencyMs"])
            if budget.first_text_seconds is None and event.get("contentBlockDelta", {}).get("delta", {}).get("text"):
                budget.first_text_seconds = time.monotonic() - start
            yield event
        budget.check()


def make_agent(model, session, env, budget):
    elb = session.client("elbv2", region_name=env.region, config=CLIENT_CONFIG)
    ec2 = session.client("ec2", region_name=env.region, config=CLIENT_CONFIG)
    asg = session.client("autoscaling", region_name=env.region, config=CLIENT_CONFIG)
    cloudwatch = session.client("cloudwatch", region_name=env.region, config=CLIENT_CONFIG)
    for client in (elb, ec2, asg, cloudwatch):
        budget.measure_client(client)

    def group():
        data, = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[env.asg])["AutoScalingGroups"]
        return {key: data[key] for key in ("AutoScalingGroupName", "TargetGroupARNs", "Instances",
                                         "MinSize", "MaxSize", "DesiredCapacity")}

    @tool
    def describe_load_balancers() -> dict:
        """Describe the allowed load balancer."""
        return budget.invoke("describe_load_balancers", lambda: elb.describe_load_balancers(
            LoadBalancerArns=[env.alb])["LoadBalancers"][0])

    @tool
    def describe_listeners() -> list:
        """Describe listeners on the allowed load balancer."""
        return budget.invoke("describe_listeners", lambda: elb.describe_listeners(
            LoadBalancerArn=env.alb)["Listeners"])

    @tool
    def describe_rules() -> list:
        """Describe rules on the allowed ALB listener."""
        return budget.invoke("describe_rules", lambda: elb.describe_rules(
            ListenerArn=env.listener)["Rules"])

    @tool
    def describe_target_groups() -> list:
        """Describe the allowed target group."""
        return budget.invoke("describe_target_groups", lambda: elb.describe_target_groups(
            TargetGroupArns=[env.target])["TargetGroups"])

    @tool
    def describe_target_health() -> list:
        """Describe health and reason codes of targets in the target group."""
        return budget.invoke("describe_target_health", lambda: elb.describe_target_health(
            TargetGroupArn=env.target)["TargetHealthDescriptions"])

    @tool
    def describe_auto_scaling_groups() -> dict:
        """Describe the allowed Auto Scaling group and its instances and attachments."""
        return budget.invoke("describe_auto_scaling_groups", group)

    @tool
    def describe_scaling_activities() -> list:
        """Get recent scaling activities of the allowed Auto Scaling group."""
        def read():
            data = asg.describe_scaling_activities(AutoScalingGroupName=env.asg, MaxRecords=5)
            return [{k: str(item[k]) for k in ("ActivityId", "StatusCode", "Description")}
                    for item in data["Activities"]]
        return budget.invoke("describe_scaling_activities", read)

    @tool
    def describe_instances() -> list:
        """Describe the instances currently owned by the allowed Auto Scaling group."""
        def read():
            ids = [i["InstanceId"] for i in group()["Instances"]]
            if not ids:
                return []
            response = ec2.describe_instances(InstanceIds=ids)
            return [{k: i[k] for k in ("InstanceId", "State", "SecurityGroups", "SubnetId")}
                    for r in response["Reservations"] for i in r["Instances"]]
        return budget.invoke("describe_instances", read)

    @tool
    def describe_security_groups() -> list:
        """Describe the load balancer and instance security groups."""
        return budget.invoke("describe_security_groups", lambda: ec2.describe_security_groups(
            GroupIds=list(env.groups))["SecurityGroups"])

    @tool
    def get_load_balancer_metrics() -> list:
        """Get recent ALB-generated HTTP 5xx counts from CloudWatch."""
        from datetime import datetime, timedelta

        def read():
            end = datetime.now(UTC)
            result = cloudwatch.get_metric_statistics(
                Namespace="AWS/ApplicationELB", MetricName="HTTPCode_ELB_5XX_Count",
                Dimensions=[{"Name": "LoadBalancer", "Value": env.alb.split("loadbalancer/")[1]}],
                StartTime=end - timedelta(minutes=5), EndTime=end, Period=60, Statistics=["Sum"],
            )
            return [{"time": p["Timestamp"].isoformat(), "sum": p["Sum"]}
                    for p in result["Datapoints"]]
        return budget.invoke("get_load_balancer_metrics", read)

    @tool
    def probe_http() -> dict:
        """Probe the configured ALB endpoint via HTTP."""
        def read():
            status, body = env.probe()
            expected = {"status": "ok", "message": "AWS RTA Challenge Completed"}
            return {"status": status, "body": body if body == expected else None}
        return budget.invoke("probe_http", read)

    @tool
    def attach_load_balancer_target_groups(asg_name: str, target_group_arn: str) -> dict:
        """Attach an existing target group to an existing Auto Scaling group."""
        def attach():
            if (asg_name, target_group_arn) != (env.asg, env.target):
                raise ValueError("Resource outside permitted stack")
            if env.target in group()["TargetGroupARNs"]:
                return {"changed": False}
            budget.check()
            budget.changes.append({"operation": "attach", "target": env.target})
            asg.attach_load_balancer_target_groups(
                AutoScalingGroupName=asg_name, TargetGroupARNs=[target_group_arn])
            if budget.first_accepted_mutation is None:
                budget.first_accepted_mutation = time.monotonic()
            return {"changed": True}
        return budget.invoke("attach_load_balancer_target_groups", attach)

    @tool
    def register_target(target_group_arn: str, instance_id: str) -> dict:
        """Register an existing EC2 instance with an existing target group."""
        def register():
            if target_group_arn != env.target or instance_id not in {
                i["InstanceId"] for i in group()["Instances"]
            }:
                raise ValueError("Resource outside permitted stack")
            budget.check()
            budget.changes.append({"operation": "register", "target": instance_id})
            elb.register_targets(TargetGroupArn=target_group_arn, Targets=[{"Id": instance_id}])
            if budget.first_accepted_mutation is None:
                budget.first_accepted_mutation = time.monotonic()
            return {"changed": True}
        return budget.invoke("register_target", register)

    if session.region_name != model.region:
        raise ValueError("Bedrock session region does not match model configuration")
    bedrock = ObservedBedrock(budget, model_id=model.model_id,
                           boto_session=session, max_tokens=model.max_tokens,
                           boto_client_config=CLIENT_CONFIG,
                           additional_request_fields=model.parameters or None)
    return Agent(model=bedrock, system_prompt=SYSTEM_PROMPT, hooks=[budget],
                 callback_handler=None, tools=[
                     describe_load_balancers, describe_listeners, describe_rules,
                     describe_target_groups, describe_target_health, describe_auto_scaling_groups,
                     describe_scaling_activities, describe_instances, describe_security_groups,
                     get_load_balancer_metrics, probe_http, attach_load_balancer_target_groups,
                     register_target,
                 ])
