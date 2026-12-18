import os

from aws_cdk import App, Environment
from stacks.alb_stack import AlbStack

app = App()
stack_names: tuple[str, ...]
if app.node.try_get_context("benchmark") in (True, "true"):
    stack_names = ("AwsIncidentRtaErgo", "AwsIncidentRtaSonnet", "AwsIncidentRtaOpus")
else:
    stack_names = (os.getenv("STACK_NAME", "AwsIncidentRta"),)

environment = Environment(
    account=os.getenv("CDK_DEFAULT_ACCOUNT"),
    region=os.getenv("AWS_REGION", "ap-northeast-1"),
)
instance_type = app.node.try_get_context("instanceType") or "t3.micro"
for name in stack_names:
    AlbStack(app, name, env=environment, instance_type=instance_type)
app.synth()
