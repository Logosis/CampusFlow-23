"""Validate the staging guardrails without a live Docker engine or SSH credentials."""
import json
import subprocess

import pytest

from scripts import deploy_test as staging


def config():
    services = {
        name: {
            "image": "campusflow-test:test",
            "environment": {"APP_ENV": "test", "SMTP_HOST": "mailpit", "APP_MODULE": name},
        } for name in staging.MODULES
    }
    services["postgres"] = {}
    services["mailpit"] = {}
    services["gateway"] = {"ports": [{"host_ip": "127.0.0.1", "published": "8080"}]}
    return {"services": services}


@pytest.mark.parametrize("name,change", [
    ("gateway", {"ports": [{"host_ip": "0.0.0.0", "published": 8080}]}),
    ("postgres", {"ports": [{"published": 5432}]}),
    ("mailpit", {"ports": [{"published": 8025}]}),
    ("m1", {"volumes": [{"source": "./backend"}]}),
    ("m2", {"image": "campusflow-test:other"}),
])
def test_unsafe_config_refused(name, change):
    data = config()
    staging.validate(data, "test")
    data["services"][name].update(change)
    with pytest.raises(SystemExit):
        staging.validate(data, "test")


@pytest.mark.parametrize("key,value", [
    ("TEST_CLOCK_FILE", "/run/clock"), ("APP_ENV", "production"),
    ("SMTP_HOST", "external"), ("POSTGRES_PASSWORD", "dummy"),
])
def test_test_only_settings(key, value):
    data = config()
    data["services"]["d"]["environment"][key] = value
    with pytest.raises(SystemExit):
        staging.validate(data, "test")


def test_no_success_record_when_initialization_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(staging, "STATE", tmp_path)
    marker = tmp_path / "last-successful-revision"
    marker.write_text("previous")
    commands = []

    def simulate(command, **kwargs):
        commands.append(command)
        if "seed" in command and command[-1] == "m3":
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(config()))

    monkeypatch.setattr(subprocess, "run", simulate)
    with pytest.raises(subprocess.CalledProcessError):
        staging.deploy("test", tmp_path / "dummy", False)
    assert [c[-1] for c in commands if "seed" in c] == ["d", "m1", "m2", "m3"]
    assert not any("gateway" in c or "scripts/check_ready.py" in c for c in commands)
    assert marker.read_text() == "previous"
