"""Trusted file-channel setup and egress sealing inside an isolated Linux guest.

The control script is not generated and runs with a different guest identity
from the candidate. It is never called with candidate-supplied paths.
"""

import asyncio
import json
from tempfile import TemporaryFile

from .research_objects import collect_sealed_stream

CONTROL_ROOT = "/tmp/recursion-research-v2"
PREDICTIONS_PATH = CONTROL_ROOT + "/candidate/predictions.json"
ARTIFACT_PATH = CONTROL_ROOT + "/candidate/model.bin"
SEALED_PATH = CONTROL_ROOT + "/sealed"
FEATURE_PATH = CONTROL_ROOT + "/input"

_FS_CONTROL = r"""
import json
import os
import pwd
import stat
import sys

root, action = sys.argv[1:3]
if os.geteuid() != 0:
    raise PermissionError("Guest transfer controller must be root")
uid = pwd.getpwnam("nobody").pw_uid

if action == "prepare":
    os.umask(0o077)
    os.mkdir(root, 0o755)
    os.chmod(root, 0o755)
    for name in ("candidate", "sealed", "input"):
        os.mkdir(root + "/" + name, 0o700 if name != "input" else 0o755)
    os.chown(root + "/candidate", uid, -1)
    os.chmod(root + "/input", 0o755)
elif action == "seal":
    expected=dict(zip(("predictions.json", "model.bin"), map(int, sys.argv[3:]), strict=True))
    required_flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    rfd = os.open(root, os.O_RDONLY | required_flags)
    src = os.open("candidate", os.O_RDONLY | required_flags, dir_fd=rfd)
    dest = os.open("sealed", os.O_RDONLY | required_flags, dir_fd=rfd)
    if os.fstat(rfd).st_uid != 0 or os.fstat(src).st_uid != uid or os.fstat(dest).st_uid != 0:
        raise PermissionError("Unexpected file transfer ownership")
    copied=[]
    for name, limit in expected.items():
        if limit == 0:
            continue
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=src)
        except FileNotFoundError:
            if name == "model.bin":
                continue
            raise
        with os.fdopen(fd,"rb") as f:
            before = os.fstat(f.fileno())
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != uid or before.st_nlink != 1
                    or not 1 <= before.st_size <= limit):
                raise ValueError("Candidate output is not an approved bounded regular file")
            outfd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dest)
            with os.fdopen(outfd,"wb") as out:
                count=0
                while True:
                    block=f.read(min(65536, limit-count+1))
                    if not block:
                        break
                    count+=len(block)
                    if count>limit:
                        raise ValueError("Candidate output exceeded its approved cap")
                    out.write(block)
            after=os.fstat(f.fileno())
            if (count != before.st_size or before.st_size != after.st_size
                    or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
                raise ValueError("Candidate output changed during sealing")
            copied.append(name)
    print(json.dumps(copied,separators=(",",":")))
else:
    raise ValueError("Unrecognized guest transfer action")
"""


async def prepare_guest_transfer(guest, *, timeout=4):
    async with asyncio.timeout(timeout):
        result = await guest.exec("/usr/local/bin/python3",
            ["-I", "-B", "-c", _FS_CONTROL, CONTROL_ROOT, "prepare"], user="root", timeout=timeout)
        if result.exit_code or result.stdout_bytes or result.stderr_bytes:
            raise RuntimeError("The guest transfer directory could not be initialized")


async def seal_guest_outputs(guest, resources, *, timeout=4):
    if not 0 <= resources.max_artifacts <= 1:
        raise ValueError("This guest collector supports at most one model artifact")
    async with asyncio.timeout(timeout):
        result = await guest.exec("/usr/local/bin/python3", ["-I", "-B", "-c", _FS_CONTROL,
            CONTROL_ROOT, "seal", str(resources.max_prediction_bytes), str(resources.max_artifact_bytes)],
            user="root", timeout=timeout)
        if result.exit_code or result.stderr_bytes or len(result.stdout_bytes) > 64:
            raise RuntimeError("The guest rejected candidate output")
        allowed = json.loads(result.stdout_text)
        if allowed not in (["predictions.json"], ["predictions.json", "model.bin"]):
            raise ValueError("Unexpected sealed guest output paths")
        return tuple(allowed)


async def spool_sealed_guest_output(guest, name, resources, *, timeout=4):
    caps = {"predictions.json": resources.max_prediction_bytes, "model.bin": resources.max_artifact_bytes}
    if name not in caps or not caps[name]:
        raise ValueError("This output is not allowed in the approved guest profile")
    spool = TemporaryFile()
    try:
        async with asyncio.timeout(timeout):
            stream = await guest.fs.read_stream(f"{SEALED_PATH}/{name}")
            receipt = await collect_sealed_stream(stream, spool, max_bytes=caps[name])
            return receipt, spool
    except BaseException:
        spool.close()
        raise

