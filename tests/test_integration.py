import os

import pytest

from aws_rta.cli import environment

pytestmark = pytest.mark.integration


def test_live_inject_and_restore():
    if os.environ.get("AWS_RTA_ALLOW_INTEGRATION_CHANGE") != "1":
        pytest.skip("AWS_RTA_ALLOW_INTEGRATION_CHANGE=1 is required")
    from aws_rta.benchmark import environment_lock

    env, scenario = environment("alb-503")
    with environment_lock(env):
        try:
            scenario.inject()
            assert env.probe()[0] == 503
        finally:
            if scenario.mutation_attempted:
                scenario.reset()
        assert all(scenario.verify().values())
