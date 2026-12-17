import json
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

import boto3
from botocore.config import Config

CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=15, retries={"total_max_attempts": 1})


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Environment:
    account: str
    region: str
    stack: str
    alb: str
    endpoint: str
    asg: str
    target: str
    listener: str
    groups: tuple[str, str]
    alb_state: str = "unknown"

    @classmethod
    def load(cls, session: boto3.Session, account: str, region: str, stack: str):
        if len(account) != 12 or not account.isascii() or not account.isdecimal():
            raise ValueError("Explicit 12-digit AWS account is required")
        identity = session.client("sts", region_name=region, config=CLIENT_CONFIG).get_caller_identity()
        if identity["Account"] != account:
            raise ValueError("AWS account mismatch")
        cf = session.client("cloudformation", region_name=region, config=CLIENT_CONFIG)
        data, = cf.describe_stacks(StackName=stack)["Stacks"]
        if {tag["Key"]: tag["Value"] for tag in data["Tags"]}.get("Project") != "aws-incident-response-rta":
            raise ValueError("Stack project tag mismatch")
        o = {item["OutputKey"]: item["OutputValue"] for item in data["Outputs"]}
        for key in ("AlbArn", "TargetGroupArn", "ListenerArn"):
            parts = o[key].split(":")
            if len(parts) != 6 or parts[2:5] != ["elasticloadbalancing", region, account]:
                raise ValueError("Stack output ARN does not match the configured environment")
        endpoint = urlsplit(o["AlbEndpoint"])
        if (endpoint.scheme != "http" or not endpoint.hostname
                or endpoint.netloc.lower() != endpoint.hostname
                or endpoint.path or endpoint.query or endpoint.fragment):
            raise ValueError("Invalid ALB endpoint")
        elb = session.client("elbv2", region_name=region, config=CLIENT_CONFIG)
        alb, = elb.describe_load_balancers(LoadBalancerArns=[o["AlbArn"]])["LoadBalancers"]
        if alb["DNSName"].lower() != endpoint.hostname:
            raise ValueError("Endpoint does not match the ALB")
        return cls(account, region, stack, o["AlbArn"], o["AlbEndpoint"], o["AsgName"],
                   o["TargetGroupArn"], o["ListenerArn"],
                   (o["AlbSecurityGroupId"], o["Ec2SecurityGroupId"]),
                   alb.get("State", {}).get("Code", "unknown"))

    def probe(self) -> tuple[int | None, object]:
        try:
            with build_opener(NoRedirect()).open(self.endpoint, timeout=5) as response:
                body = response.read(16_384)
                try:
                    return response.status, json.loads(body)
                except (ValueError, UnicodeError):
                    return response.status, None
        except HTTPError as error:
            return error.code, None
        except (OSError, TimeoutError):
            return None, None
