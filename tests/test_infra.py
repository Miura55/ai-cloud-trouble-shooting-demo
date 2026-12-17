from aws_cdk import App, Environment
from aws_cdk.assertions import Match, Template

from infra.stacks.alb_stack import AlbStack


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
