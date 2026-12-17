import os

from aws_cdk import App, Environment
from stacks.alb_stack import AlbStack

app = App()
AlbStack(
    app, os.getenv("STACK_NAME", "AwsIncidentRta"),
    env=Environment(
        account=os.getenv("CDK_DEFAULT_ACCOUNT"),
        region=os.getenv("AWS_REGION", "ap-northeast-1"),
    ),
    instance_type=app.node.try_get_context("instanceType") or "t3.micro",
)
app.synth()
