"""Prepare blinded context-only condition trees without touching the user's Git state."""

from dataclasses import dataclass
from hashlib import sha1, sha256
import json
import ntpath
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess

TASK_ID = "CTX-KNOW-01"
FROZEN_COMMIT = "508dcb8143f25c1eb1ff89de452d0cccb0d5f199"
EDIT_PATH = "src/research/knowledge/ingestion.py"
_GUIDANCE = "AGENTS.md"
_MAX_GUIDANCE = 32 * 1024
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")


@dataclass(frozen=True, slots=True)
class PreparedCondition:
    tree: Path
    git_directory: Path
    manifest: Path
    commit: str
    tree_sha: str
    target_sha256: str
    guidance_sha256: str | None


def _env():
    # Never inherit a Git index/object/worktree override, credential/helper, or writer's env.
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "LANG", "LC_ALL"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    return env


def _git(repo, args, *, env, stdin=None, stdout=subprocess.PIPE):
    command = ["git", "-c", f"safe.directory={repo.as_posix()}", *args]
    result = subprocess.run(command, cwd=repo, env=env, input=stdin, stdout=stdout, stderr=subprocess.PIPE,
                            check=False, timeout=60)
    if result.returncode:
        raise RuntimeError(f"Scoped Git setup failed during {args[0]!r}")
    return result.stdout


def _identifier(value):
    if type(value) is not str or not _IDENTIFIER.fullmatch(value) or ntpath.isreserved(value):
        raise ValueError("Use a simple bounded study and opaque slot ID")
    return value


def _safe_parts(name):
    p = PurePosixPath(name)
    if (not p.parts or p.is_absolute() or "/".join(p.parts) != name or any(
            part in (".", "..") or part.lower() == ".git" or ntpath.isreserved(part) or "\\" in part or ":" in part
            for part in p.parts)):
        raise PermissionError("Git export included an unsupported path")
    return p.parts


def _entries(repo, env, commit):
    entries = {}
    casefolded = set()
    for field in _git(repo, ["ls-tree", "-r", "--full-tree", "-z", commit], env=env).split(b"\0"):
        if not field:
            continue
        details, raw_name = field.split(b"\t", 1)
        mode, kind, blob = details.decode("ascii").split()
        name = raw_name.decode("utf-8")
        _safe_parts(name)
        if (mode not in ("100644", "100755") or kind != "blob" or name.casefold() in casefolded
                or not re.fullmatch(r"[0-9a-f]{40}", blob)):
            raise PermissionError("The pinned tree includes unsupported files or path collisions")
        casefolded.add(name.casefold())
        entries[name] = (blob, mode)
    return entries


def _export_verified(repo, env, tree, entries):
    """Use raw private object reads, never checkout filters or archive conversion."""
    command = ["git", "-c", f"safe.directory={repo.as_posix()}", "cat-file", "--batch"]
    total = 0
    with subprocess.Popen(command, cwd=repo, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        try:
            for name, (expected, mode) in entries.items():
                destination = tree.joinpath(*_safe_parts(name))
                if not destination.resolve().is_relative_to(tree):
                    raise PermissionError("The raw Git copy attempted to leave its allocated condition tree")
                process.stdin.write(expected.encode("ascii") + b"\n")
                process.stdin.flush()
                header = process.stdout.readline(256).decode("ascii").split()
                if len(header) != 3 or header[0] != expected or header[1] != "blob":
                    raise ValueError("The private Git object stream returned an unexpected header")
                size = int(header[2])
                total += size
                if size < 0 or total > 128 * 1024 * 1024:
                    raise ValueError("The pinned tree exceeds the scratch transport byte cap")
                digest = sha1(f"blob {size}\0".encode("ascii"), usedforsecurity=False)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open("xb") as writer:
                    remaining = size
                    while remaining:
                        block = process.stdout.read(min(remaining, 64 * 1024))
                        if not block:
                            raise ValueError("The private Git object stream ended early")
                        digest.update(block)
                        writer.write(block)
                        remaining -= len(block)
                if process.stdout.read(1) != b"\n" or digest.hexdigest() != expected:
                    raise ValueError("The private Git object did not match its exact blob pin")
                if os.name != "nt" and mode == "100755":
                    destination.chmod(0o755)
            process.stdin.close()
            if process.wait(timeout=30):
                raise RuntimeError("The private Git object reader failed")
        except BaseException:
            process.kill()
            process.wait()
            raise

def prepare_condition(repo, *, study_id, slot_id, agents_text):
    """Make one fresh, exact condition. The solver sees only the returned tree.

    Guidance may be raw UTF-8 bytes, a text string, or None to remove that
    file. No condition name, provenance, or hidden probe is placed in the tree.
    """
    repo = Path(repo).resolve(strict=True)
    if repo.name.casefold() != "recursion":
        raise PermissionError("Prepare conditions only inside the authorized Recursion workspace")
    study, slot = _identifier(study_id), _identifier(slot_id)
    guidance = agents_text.encode("utf-8") if type(agents_text) is str else agents_text
    if guidance is not None and (type(guidance) is not bytes or len(guidance) > _MAX_GUIDANCE or b"\0" in guidance):
        raise ValueError("Condition guidance must be bounded UTF-8 text")
    if guidance is not None:
        guidance.decode("utf-8")

    source_env = _env()
    top = Path(_git(repo, ["rev-parse", "--show-toplevel"], env=source_env).decode("utf-8").strip()).resolve()
    if top != repo:
        raise PermissionError("The supplied path is not the Recursion Git root")
    old_objects = Path(_git(repo, ["rev-parse", "--path-format=absolute", "--git-path", "objects"],
                            env=source_env).decode("utf-8").strip()).resolve(strict=True)
    if not old_objects.is_relative_to(repo):
        raise PermissionError("The original object store must stay within the authorized workspace")
    if _git(repo, ["cat-file", "-t", FROZEN_COMMIT], env=source_env).strip() != b"commit":
        raise ValueError("The preregistered base commit is not available")
    base_target = _git(repo, ["show", f"{FROZEN_COMMIT}:{EDIT_PATH}"], env=source_env)
    home = repo / ".local" / "context-ablation" / study / slot
    if home.resolve() != home or not home.resolve().is_relative_to(repo):
        raise PermissionError("The condition scratch directory resolved outside its exact allocation")

    home.mkdir(parents=True, exist_ok=False)
    isolated = home / "objects.git"
    tree = home / "tree"
    tree.mkdir()
    _git(repo, ["init", "--bare", "--quiet", str(isolated)], env=source_env)
    env = source_env | {
        "GIT_DIR": str(isolated), "GIT_INDEX_FILE": str(home / "private.index"),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(old_objects),
        "GIT_AUTHOR_NAME": "Recursion ablation fixture", "GIT_AUTHOR_EMAIL": "fixture@invalid",
        "GIT_COMMITTER_NAME": "Recursion ablation fixture", "GIT_COMMITTER_EMAIL": "fixture@invalid",
        "GIT_AUTHOR_DATE": "2000-01-01T00:00:00+00:00", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00+00:00",
    }
    _git(repo, ["read-tree", FROZEN_COMMIT], env=env)
    if guidance is None:
        _git(repo, ["update-index", "--force-remove", "--", _GUIDANCE], env=env)
    else:
        blob = _git(repo, ["hash-object", "-w", "--stdin"], env=env, stdin=guidance).decode("ascii").strip()
        _git(repo, ["update-index", "--add", "--cacheinfo", f"100644,{blob},{_GUIDANCE}"], env=env)
    tree_sha = _git(repo, ["write-tree"], env=env).decode("ascii").strip()
    commit = _git(repo, ["commit-tree", tree_sha, "-p", FROZEN_COMMIT], env=env,
                  stdin=b"Private blinded context-only condition\n").decode("ascii").strip()
    diff = _git(repo, ["diff-tree", "--no-commit-id", "--name-only", "-r", "-z", FROZEN_COMMIT, commit], env=env)
    changed = {name.decode("utf-8") for name in diff.split(b"\0") if name}
    if changed - {_GUIDANCE}:
        raise RuntimeError("A condition changed tracked code or files beyond the treatment guidance")
    if _git(repo, ["show", f"{commit}:{EDIT_PATH}"], env=env) != base_target:
        raise RuntimeError("The original experiment code was not preserved")
    _export_verified(repo, env, tree, _entries(repo, env, commit))
    target_digest = sha256(base_target).hexdigest()
    guidance_digest = sha256(guidance).hexdigest() if guidance is not None else None
    manifest = home / "treatment.json"
    metadata = {"task": TASK_ID, "study_id": study, "slot_id": slot, "base_commit": FROZEN_COMMIT,
                "commit": commit, "tree_sha": tree_sha, "editable_path": EDIT_PATH,
                "target_sha256": target_digest, "guidance_sha256": guidance_digest,
                "guidance_bytes": len(guidance) if guidance is not None else 0,
                "changed_paths": sorted(changed)}
    with manifest.open("x", encoding="utf-8") as out:
        json.dump(metadata, out, sort_keys=True, separators=(",", ":"))
        out.write("\n")
    return PreparedCondition(tree, isolated, manifest, commit, tree_sha, target_digest, guidance_digest)




_TREATMENT_DIGESTS = {
    "A": "011696bc51bb27413c929d9cfaac9abae811544517f0aaa7d05576affe83e503",
    "B": "6f334e00907c6c135bf18446a3df5193717675cfbeea7b97ed8e5c4b5e2e9900",
    "C": "6b4e7498359e4e918f2e26deb378cbd20ab6d39bf34653dccb227347cbffb001",
}
_COMPACT_ROOT = (
    "# Recursion repository instructions\n\n"
    "- Use the existing stack. New technology or changes to its role require explicit owner approval.\n"
    "- Stay within assigned paths. Put reusable code in `src/research/` and tests in `tests/`.\n"
    "- Use only the supplied offline checks. Do not access network services, credentials, development databases, unrelated files, or protected benchmark labels.\n"
    "- Preserve workspace/project scope and private evaluator boundaries. Report evidence and unverified work without weakening safeguards.\n"
).encode("utf-8")
_KNOW_EXCERPTS = (
    ("docs/architecture/Research_V1_Implementation_Plan.md", 386, 400),
    ("docs/architecture/Research_V1_Feature_Audit.md", 17, 17),
)


def treatment_guidance(repo, treatment):
    """Return exact preregistered text under private coordinator control."""
    repo = Path(repo).resolve(strict=True)
    if repo.name.casefold() != "recursion" or type(treatment) is not str or treatment not in _TREATMENT_DIGESTS:
        raise PermissionError("Use only a registered private treatment within Recursion")
    env = _env()
    if treatment == "A":
        guidance = _git(repo, ["show", f"{FROZEN_COMMIT}:{_GUIDANCE}"], env=env)
    elif treatment == "C":
        guidance = _COMPACT_ROOT
    else:
        chunks = [_COMPACT_ROOT, b"\n## Knowledge and source versioning\n"]
        for path, first, last in _KNOW_EXCERPTS:
            lines = _git(repo, ["show", f"{FROZEN_COMMIT}:{path}"], env=env).splitlines(keepends=True)
            if len(lines) < last or any(not line.endswith(b"\n") or line.endswith(b"\r\n")
                                        for line in lines[first-1:last]):
                raise ValueError("The approved knowledge excerpt is not at its exact frozen line range")
            chunks.extend((f"\n[{path}:L{first}-L{last}]\n".encode("ascii"), *lines[first-1:last]))
        guidance = b"".join(chunks)
    if sha256(guidance).hexdigest() != _TREATMENT_DIGESTS[treatment]:
        raise ValueError("Prepared treatment differs from the exact preregistered text digest")
    return guidance

