import json
import subprocess
import sys
from pathlib import Path

import pytest
from aws_cdk import App, Environment
from aws_cdk.assertions import Match, Template

from infra.stacks.alb_stack import AlbStack


@pytest.mark.parametrize(
    ("benchmark", "custom_name", "expected"),
    [
        (None, None, {"AwsIncidentRta"}),
        ("false", "CustomSandbox", {"CustomSandbox"}),
        ("true", "CustomSandbox", {"AwsIncidentRtaErgo", "AwsIncidentRtaSonnet", "AwsIncidentRtaOpus"}),
    ],
)
def test_cdk_app_stack_selection(tmp_path, monkeypatch, benchmark, custom_name, expected):
    infra_root = Path(__file__).resolve().parents[1] / "infra"
    monkeypatch.setenv("CDK_OUTDIR", str(tmp_path))
    monkeypatch.setenv("CDK_DEFAULT_ACCOUNT", "123456789012")
    monkeypatch.setenv("AWS_REGION", "ap-northeast-1")
    context = {"instanceType": "t3.small"}
    if benchmark is not None:
        context["benchmark"] = benchmark
    monkeypatch.setenv("CDK_CONTEXT_JSON", json.dumps(context))
    if custom_name is None:
        monkeypatch.delenv("STACK_NAME", raising=False)
    else:
        monkeypatch.setenv("STACK_NAME", custom_name)

    subprocess.run([sys.executable, str(infra_root / "app.py")], check=True)

    templates = {path.name.removesuffix(".template.json"): path
                 for path in tmp_path.glob("*.template.json")}
    assert set(templates) == expected
    for path in templates.values():
        template_body = json.loads(path.read_text())
        template = Template.from_json(template_body)
        for resource in ("AWS::EC2::VPC", "AWS::ElasticLoadBalancingV2::LoadBalancer",
                         "AWS::AutoScaling::AutoScalingGroup"):
            template.resource_count_is(resource, 1)
        template.has_resource_properties("AWS::EC2::LaunchTemplate", {
            "LaunchTemplateData": {"InstanceType": "t3.small"},
        })
        assert "Fn::ImportValue" not in json.dumps(template_body)


def test_sandbox_construct():
    stack = AlbStack(App(), "Test", instance_type="t3.micro",
                     env=Environment(account="123456789012", region="ap-northeast-1"))
    template = Template.from_stack(stack)
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.resource_count_is("AWS::ElasticLoadBalancingV2::LoadBalancer", 1)
    template.resource_count_is("AWS::AutoScaling::LaunchConfiguration", 0)
    template.resource_count_is("AWS::EC2::LaunchTemplate", 1)
    template.has_resource_properties("AWS::EC2::LaunchTemplate", {
        "LaunchTemplateData": {"MetadataOptions": {"HttpTokens": "required"},
                               "InstanceType": "t3.micro", "UserData": Match.any_value()},
    })
    template.has_resource_properties("AWS::AutoScaling::AutoScalingGroup",
                                     {"MinSize": "1", "MaxSize": "2",
                                      "LaunchTemplate": {"LaunchTemplateId": Match.any_value()}})
    template.has_output("AlbEndpoint", {})
