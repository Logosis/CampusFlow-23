"""Restricted SSH entry point for the isolated CampusFlow test host."""
from pathlib import Path
import fcntl
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

MAX = 600 * 1024**2


def parse(command):
    short = re.fullmatch(r"campusflow-deploy ([a-f0-9]{40}) ([a-f0-9]{64})", command)
    if short:
        return short.groups()
    raise SystemExit("Only CampusFlow deployment requests are accepted")


def unpack(archive, dest, outer=False):
    allowed = {"postgres.tar.gz", "mailpit.tar.gz", "nginx.tar.gz", "python.tar.gz",
               "release.tar.gz", "fast.py"}
    seen = set()
    total = 0
    with tarfile.open(fileobj=archive) if outer else tarfile.open(archive) as tar:
        for item in tar:
            path = Path(item.name)
            if path.is_absolute() or ".." in path.parts or path in seen or not path.parts:
                raise ValueError("Invalid archive path")
            seen.add(path)
            if outer:
                if item.name not in allowed and not re.fullmatch(r"wheels/[a-zA-Z0-9._+-]+\.whl", item.name):
                    raise ValueError("Unexpected package entry")
            elif path.parts[0] not in {"backend", "scripts", "frontend", "infra", "tests", "Dockerfile",
                                      ".dockerignore", "alembic.ini", "pyproject.toml", "uv.lock",
                                      "compose.yaml", "compose.staging.yaml"}:
                raise ValueError("Unexpected release entry")
            total += item.size
            if total > MAX or len(seen) > 15000:
                raise ValueError("Release too large")
            if item.isdir():
                continue
            if not item.isfile():
                raise ValueError("Non-regular file")
            target = dest / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                shutil.copyfileobj(tar.extractfile(item), stream)
            target.chmod(0o755 if item.mode & 0o111 else 0o644)
    if outer and not {Path(name) for name in allowed} <= seen:
        raise ValueError("Missing deployment files")


def main():
    os.umask(0o077)
    command = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    if command == "campusflow-check":
        print("CampusFlow receiver ready")
        return
    revision, digest = parse(command)
    parent = Path.home() / "campusflow-staging/releases"
    parent.mkdir(parents=True, exist_ok=True)
    with (parent / ".upload.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if shutil.disk_usage(parent).free < 2 * 1024**3:
            raise SystemExit("Less than 2 GiB of free space")
        release = Path(tempfile.mkdtemp(dir=parent, prefix=revision + "."))
        digest_check = hashlib.sha256()
        with tempfile.TemporaryFile(dir=parent) as stream:
            for block in iter(lambda: sys.stdin.buffer.read(1024**2), b""):
                if stream.tell() + len(block) > MAX:
                    raise SystemExit("Package too large")
                stream.write(block)
                digest_check.update(block)
            if digest_check.hexdigest() != digest:
                raise SystemExit("Package checksum mismatch")
            stream.seek(0)
            os.umask(0o022)
            unpack(stream, release, outer=True)
        unpack(release / "release.tar.gz", release)
        os.umask(0o077)
        (release / "REVISION").write_text(revision + "\n")
        # Use the host-installed deployment logic. Do not run the uploaded fast.py.
        script = Path(__file__).with_name("installer.py")
        subprocess.run([sys.executable, "-I", "-u", str(script)], cwd=release, check=True)
        for name in ("python", "nginx", "mailpit", "postgres"):
            (release / (name + ".tar.gz")).unlink()
        print("STAGING_VERIFIED", revision)


if __name__ == "__main__":
    main()
