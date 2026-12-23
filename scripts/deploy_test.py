"""Deploy one immutable checkout to the shared test host. Python 3.9+, Docker Compose v2."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("d", "m1", "m2", "m3")
PROJECT = "campusflow23-staging"
STATE = Path.home() / ".local" / "share" / PROJECT


def credentials(path):
    if path.exists():
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise SystemExit("Expected a private credentials file")
        return
    keys = ["D_SESSION_SECRET", "POSTGRES_PASSWORD"]
    for module in MODULES:
        keys.extend([module.upper() + "_DB_PASSWORD", "SERVICE_CREDENTIAL_" + module.upper()])
    with path.open("x", encoding="ascii") as out:
        for key in keys:
            print(f"{key}={secrets.token_hex(32)}", file=out)


def validate(config, revision):
    services = config["services"]
    if set(services) != {*MODULES, "gateway", "mailpit", "postgres"}:
        raise SystemExit("Unexpected staging services")
    for name, service in services.items():
        ports = service.get("ports", [])
        if name == "gateway":
            if (len(ports) != 1 or ports[0].get("host_ip") != "127.0.0.1"
                    or str(ports[0]["published"]) != "8080"):
                raise SystemExit("Gateway must be local only")
        elif ports:
            raise SystemExit(f"Unexpected host ports on {name}")
        if name in MODULES:
            env = service["environment"]
            if (env.get("APP_ENV") != "test" or env.get("TEST_CLOCK_FILE")
                    or env.get("APP_MODULE") != name or env.get("SMTP_HOST") != "mailpit"
                    or "POSTGRES_PASSWORD" in env or service.get("volumes")
                    or service["image"] != "campusflow-test:" + revision):
                raise SystemExit(f"Unexpected configuration on {name}")


def deploy(revision, envfile, check):
    env = {"PATH": os.environ["PATH"], "CAMPUSFLOW_REVISION": revision}
    for key in ("HOME", "USERPROFILE", "SYSTEMROOT", "XDG_RUNTIME_DIR",
                "PROGRAMFILES", "PROGRAMDATA", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        if key in os.environ:
            env[key] = os.environ[key]

    def compose(*args, capture=False, required=True):
        return subprocess.run(
            ["docker", "compose", "-p", PROJECT, "--env-file", str(envfile),
             "-f", "compose.yaml", "-f", "compose.staging.yaml", *args],
            env=env, cwd=ROOT, check=required, stdout=subprocess.PIPE if capture else None,
        )

    validate(json.loads(compose("config", "--format", "json", capture=True).stdout), revision)
    if check:
        print("Validated local-only staging configuration")
        return
    # Build once. Credentials are kept outside the build context and reused on upgrades.
    compose("build", "d")
    compose("up", "-d", "--no-build", "postgres", "mailpit", *MODULES)
    python = ("uv", "run", "--no-sync", "python")
    # Each container applies its own migrations before it starts listening.
    probe = ("import httpx; "
             "[httpx.get('http://' + name + ':8000/health', timeout=3, trust_env=False)"
             ".raise_for_status() for name in ('d','m1','m2','m3')]")
    for _ in range(60):
        if compose("exec", "-T", "d", *python, "-c", probe, required=False).returncode == 0:
            break
        time.sleep(2)
    else:
        raise SystemExit("Service startup failed")
    for module in MODULES:
        compose("exec", "-T", module, *python, "scripts/manage_db.py", "seed", "--module", module)
    for _ in range(30):
        if compose("exec", "-T", "d", *python, "scripts/check_ready.py", required=False).returncode == 0:
            break
        time.sleep(2)
    else:
        raise SystemExit("Worker readiness failed")
    compose("up", "-d", "--no-build", "--no-deps", "--force-recreate", "gateway")
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(15):
        try:
            with local.open("http://127.0.0.1:8080/", timeout=3) as response:
                if response.status == 200 and response.read(128):
                    break
        except OSError:
            pass
        time.sleep(1)
    else:
        raise SystemExit("Gateway did not serve the frontend")
    (STATE / "last-successful-revision").write_text(revision + "\n", encoding="ascii")
    print("Healthy staging release", revision)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Validate Compose without starting containers")
    args = parser.parse_args()
    os.umask(0o077)
    if args.check:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.env"
            credentials(path)
            deploy("0" * 40, path, True)
    else:
        import fcntl
        version = (ROOT / "REVISION").read_text(encoding="ascii").strip()
        if not re.fullmatch("[0-9a-f]{40}", version):
            raise SystemExit("Missing release SHA")
        STATE.mkdir(parents=True, exist_ok=True)
        with (STATE / "deploy.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            path = STATE / "test.env"
            credentials(path)
            deploy(version, path, False)
