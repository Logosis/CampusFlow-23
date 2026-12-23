"""One-time setup for the private CampusFlow staging server, run by its owner."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import sys
from ipaddress import IPv4Address

HERE = Path(__file__).resolve().parent
REPO = "Logosis/CampusFlow-23"
HOST = None
SSH = Path(os.environ["SystemRoot"]) / "System32/OpenSSH"
HOME = Path.home() / ".ssh"
ENV = "repos/" + REPO + "/environments/staging"
KEY_NAME = "CampusFlow-Actions-1437"
STATUS = HERE.parent / "tmp/cd-setup.log"
GH = shutil.which("gh.exe", path=os.environ["PATH"])


def note(value):
    print(value, flush=True)
    with STATUS.open("a", encoding="utf-8") as out:
        print(value, file=out)


def run(*cmd, data=b""):
    return subprocess.run(cmd, input=data, stdout=subprocess.PIPE, check=True, timeout=90).stdout


def api(path, method="GET", body=None):
    cmd = [GH, "api", "--hostname", "github.com", "--method", method, path]
    if body is not None:
        cmd += ["--input", "-"]
    return json.loads(run(*cmd, data=json.dumps(body).encode() if body is not None else b"") or b"{}")


def ssh(identity, command, payload=b""):
    return run(SSH/"ssh.exe", "-F", "none", "-T", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
               "-o", "IdentityAgent=none", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=12",
               "-i", str(identity), "root@" + HOST, command, data=payload)


def set_secret(name, value):
    run(GH, "secret", "set", name, "--env", "staging", "--repo", "github.com/" + REPO, data=value)


def prepare_environment():
    environments = api("repos/" + REPO + "/environments?per_page=100")
    existing = [e for e in environments["environments"] if e["name"].lower() == "staging"]
    if not existing:
        api(ENV, "PUT", {"deployment_branch_policy":{"protected_branches":False,"custom_branch_policies":True}})
    policy = api(ENV).get("deployment_branch_policy") or {}
    if not policy.get("custom_branch_policies"):
        raise ValueError("Existing staging has different protection rules")
    endpoint = ENV + "/deployment-branch-policies"
    if not api(endpoint)["total_count"]:
        api(endpoint, "POST", {"name":"main","type":"branch"})
    rules = api(endpoint)
    if rules["total_count"] != 1 or [(p["name"], p.get("type")) for p in rules["branch_policies"]] != [("main","branch")]:
        raise ValueError("Staging must be limited to main")
    names = {s["name"] for s in api(ENV + "/secrets?per_page=100")["secrets"]}
    if "STAGING_KEY" in names or names.intersection({"STAGING_USER", "STAGING_HOST", "STAGING_KNOWN_HOSTS"}):
        raise ValueError("Existing deployment settings left untouched")


def trusted_installer():
    source = (HERE.parent / "scripts/install_staging.py").read_text(encoding="utf-8")
    start = source.index("    sys.path.insert(")
    end = source.index("    config=dict(", start)
    source = source[:start] + """    path=state/'test.env'
    if not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
        raise SystemExit('Missing private staging configuration')
""" + source[end:]
    compile(source, "installer.py", "exec")
    return source.encode()


def install_script(public):
    if not re.fullmatch(rb"ssh-ed25519 [A-Za-z0-9+/]{68} CampusFlow-Actions-1437", public):
        raise ValueError("Invalid deployment public key")
    lines = ["set -eu", "umask 077", 'cd "$HOME"', "test -d .ssh", "test ! -L .ssh/authorized_keys",
             'mkdir -p campusflow-staging/cd', 'cd campusflow-staging/cd']
    for name, data in [("receiver.py",(HERE/"staging_receiver.py").read_bytes()), ("installer.py",trusted_installer())]:
        lines += ["echo " + base64.b64encode(data).decode() + " | base64 -d > " + name + ".new",
                  "python3 -I -m py_compile " + name + ".new", "mv " + name + ".new " + name]
    lines += ['cd "$HOME"', 'printf \'\\n%s\\n\' \'restrict,command="/usr/bin/python3 -I /root/campusflow-staging/cd/receiver.py" ' + public.decode() + "' >> .ssh/authorized_keys"]
    return ("\n".join(lines)+"\n").encode()


def main():
    STATUS.parent.mkdir(exist_ok=True)
    STATUS.write_text("",encoding="utf-8")
    note("Checking GitHub CLI account and staging host")
    if not GH:
        raise ValueError("GitHub CLI not installed")
    os.environ.pop("GH_DEBUG",None)
    os.environ["GH_HOST"]="github.com"
    if api("user")["login"].lower() != "logosis" or not api("repos/"+REPO)["permissions"]["admin"]:
        raise ValueError("Expected repository owner Logosis")
    local = HOME/"id_ed25519_campusflow"
    probe = "set -eu; test $(id -u) = 0; test -x /usr/bin/python3; test -s .local/share/campusflow23-staging/test.env; docker inspect campusflow23-staging-d >/dev/null; echo READY"
    if ssh(local,probe).strip()!=b"READY":
        raise ValueError("Unexpected server")
    records = run(SSH/"ssh-keygen.exe","-F",HOST,"-f",HOME/"known_hosts")
    keys = [l.split()[1:3] for l in records.splitlines() if not l.startswith(b"#") and len(l.split())>=3 and l.split()[1]==b"ssh-ed25519"]
    if len(keys)!=1:
        raise ValueError("Expected one trusted host key")
    known = HOST.encode()+b" "+b" ".join(keys[0])
    note("Configuring main-only GitHub staging environment")
    prepare_environment()
    with tempfile.TemporaryDirectory() as folder:
        key = Path(folder)/"actions"
        run(SSH/"ssh-keygen.exe","-q","-t","ed25519","-N","","-C",KEY_NAME,"-f",str(key))
        public = key.with_suffix(".pub").read_bytes().strip()
        note("Installing dedicated forced-command key")
        ssh(local,"sh -s",install_script(public))
        if ssh(key,"campusflow-check").strip()!=b"CampusFlow receiver ready":
            raise ValueError("Receiver check failed")
        note("Saving staging secrets via GitHub CLI")
        for name,value in [("STAGING_HOST",HOST.encode()),("STAGING_USER",b"root"),("STAGING_KNOWN_HOSTS",known),("STAGING_KEY",key.read_bytes())]:
            set_secret(name,value)
        names={s["name"] for s in api(ENV+"/secrets?per_page=100")["secrets"]}
        if not {"STAGING_HOST","STAGING_USER","STAGING_KEY","STAGING_KNOWN_HOSTS"} <= names:
            raise ValueError("Incomplete staging secrets")
    note("VERIFIED main-only staging, SSH receiver and 4 secret names")


if __name__=="__main__":
    try:
        HOST = str(IPv4Address(sys.argv[1]))
        main()
    except subprocess.CalledProcessError as error:
        note("Failed: "+Path(error.cmd[0]).name+" exit "+str(error.returncode))
        raise SystemExit(1)
    except ValueError as error:
        note("Stopped: "+str(error))
        raise SystemExit(1)
    except Exception as error:
        note("Stopped: "+type(error).__name__)
        raise SystemExit(1)
