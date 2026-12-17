from aws_cdk import CfnOutput, Stack, Tags
from aws_cdk import aws_autoscaling as autoscaling
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_elasticloadbalancingv2 as elb
from constructs import Construct

USER_DATA = """#!/bin/bash
mkdir -p /opt/rta
cat >/opt/rta/server.py <<'PY'
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAYLOAD = b'{"status":"ok","message":"AWS RTA Challenge Completed"}'

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD)

ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
PY
cat >/etc/systemd/system/rta.service <<'EOF'
[Unit]
Description=AWS RTA HTTP service
[Service]
ExecStart=/usr/bin/python3 /opt/rta/server.py
Restart=on-failure
User=nobody
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now rta
"""


class AlbStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, instance_type: str, **kwargs):
        super().__init__(scope, construct_id, **kwargs)
        Tags.of(self).add("Project", "aws-incident-response-rta")
        vpc = ec2.Vpc(
            self, "Vpc", max_azs=2, nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(name="Alb", subnet_type=ec2.SubnetType.PUBLIC),
                ec2.SubnetConfiguration(name="Ec2", subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            ],
        )
        alb_sg = ec2.SecurityGroup(self, "AlbSg", vpc=vpc, allow_all_outbound=False)
        ec2_sg = ec2.SecurityGroup(self, "Ec2Sg", vpc=vpc, allow_all_outbound=False)
        alb_sg.add_ingress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(80))
        alb_sg.add_egress_rule(ec2_sg, ec2.Port.tcp(8080))
        ec2_sg.add_ingress_rule(alb_sg, ec2.Port.tcp(8080))
        alb = elb.ApplicationLoadBalancer(
            self, "Alb", vpc=vpc, internet_facing=True, security_group=alb_sg,
        )
        user_data = ec2.UserData.for_linux()
        user_data.add_commands(USER_DATA.removeprefix("#!/bin/bash\n"))
        launch_template = ec2.LaunchTemplate(
            self, "LaunchTemplate",
            instance_type=ec2.InstanceType(instance_type),
            machine_image=ec2.MachineImage.latest_amazon_linux2023(),
            security_group=ec2_sg, user_data=user_data, require_imdsv2=True,
        )
        asg = autoscaling.AutoScalingGroup(
            self, "Asg", vpc=vpc, min_capacity=1, max_capacity=2, desired_capacity=1,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_ISOLATED),
            launch_template=launch_template,
        )
        listener = alb.add_listener("Listener", port=80, open=False)
        target = listener.add_targets(
            "Targets", port=8080, protocol=elb.ApplicationProtocol.HTTP, targets=[asg],
            health_check=elb.HealthCheck(path="/"),
        )
        for key, value in {
            "AlbArn": alb.load_balancer_arn,
            "AlbEndpoint": "http://" + alb.load_balancer_dns_name,
            "AsgName": asg.auto_scaling_group_name,
            "TargetGroupArn": target.target_group_arn,
            "ListenerArn": listener.listener_arn,
            "VpcId": vpc.vpc_id,
            "AlbSecurityGroupId": alb_sg.security_group_id,
            "Ec2SecurityGroupId": ec2_sg.security_group_id,
        }.items():
            CfnOutput(self, key, value=value)
