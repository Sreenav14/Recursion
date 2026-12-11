"""Inspect a bounded ZIP without extracting, importing, or running its contents."""

import ast
import hashlib
import re
import stat
import unicodedata
from io import BytesIO
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import error as CompressionError

from ..kernel import fingerprint

MAX_ARCHIVE_BYTES = 10 * 1024 * 1024
MAX_EXPANDED_BYTES = 40 * 1024 * 1024
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_ENTRIES = 5_000
MAX_PARSE_BYTES = 256 * 1024
MAX_PARSE_TOTAL_BYTES = 8 * 1024 * 1024
_DEVICE = re.compile(r"(?i)(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)")
_PRIVATE_KEY = re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_SECRET_PATHS = {".netrc", ".npmrc", ".pypirc", ".git-credentials", "credentials.json",
                 "id_rsa", "id_ed25519", "credentials", ".env"}
_NESTED_ARCHIVES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".7z", ".rar")


class InvalidRepository(ValueError):
    """An archive failed repository intake validation."""


def _checked_path(raw: str, is_dir: bool) -> str:
    path = unicodedata.normalize("NFC", raw.removesuffix("/") if is_dir else raw)
    parts = path.split("/")
    if (len(path) > 500 or len(parts) > 32 or any(
        not part or part in (".", "..") or part[-1] in " ."
        or any(char in '\\:<>"|?*' or unicodedata.category(char).startswith("C") for char in part)
        or _DEVICE.match(part) for part in parts
    )):
        raise InvalidRepository("The archive contains an unsafe path.")
    folded = {part.casefold() for part in parts}
    if folded & {".git", ".ssh", ".aws", ".gnupg"} or any(
        part in _SECRET_PATHS or part.startswith(".env.") or part.endswith((".key", ".pfx", ".p12"))
        for part in folded
    ):
        raise InvalidRepository("The archive includes repository metadata or a likely credential file.")
    return path


def _python_evidence(content: bytes) -> dict | None:
    try:
        # Bytes let the standard parser handle declared Python encodings.
        tree = ast.parse(content)
    except (SyntaxError, ValueError, RecursionError, LookupError):
        return None
    symbols, imports, unmodeled = [], [], False
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            symbols.append([node.name, node.lineno])
        elif isinstance(node, ast.Import):
            imports.extend([0, item.name, []] for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append([node.level, node.module or "", [item.name for item in node.names]])
        elif isinstance(node, ast.Call):
            if ((isinstance(node.func, ast.Name) and node.func.id in {"__import__", "getattr", "eval", "exec"})
                or (isinstance(node.func, ast.Attribute) and node.func.attr in {"import_module", "load_module"})):
                unmodeled = True
    return {"symbols": symbols[:80], "imports": imports[:120],
            "unmodeled": unmodeled or len(symbols) > 80 or len(imports) > 120}


def inspect_zip(content: bytes) -> dict:
    if not content or len(content) > MAX_ARCHIVE_BYTES:
        raise InvalidRepository("Provide a ZIP archive no larger than 10 MiB.")
    try:
        with ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > MAX_ENTRIES or sum(entry.file_size for entry in members) > MAX_EXPANDED_BYTES:
                raise InvalidRepository("The archive exceeds the expanded size or entry-count limit.")
            files, directories, implicit_dirs, paths = {}, set(), set(), {}
            parsed_bytes = 0
            for entry in sorted(members, key=lambda item: item.orig_filename):
                path = _checked_path(entry.orig_filename, entry.is_dir())
                mode = entry.external_attr >> 16 if entry.create_system == 3 else 0
                file_type = stat.S_IFMT(mode)
                if (entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or file_type not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
                    or entry.file_size > MAX_FILE_BYTES or (entry.is_dir() and entry.file_size)):
                    raise InvalidRepository("The archive contains an unsupported or oversized entry.")
                if not entry.is_dir() and path.casefold().endswith(_NESTED_ARCHIVES):
                    raise InvalidRepository("Nested source archives are not supported.")
                pieces = path.split("/")
                for i in range(1, len(pieces) + 1):
                    canonical = "/".join(pieces[:i])
                    folded = canonical.casefold()
                    if paths.setdefault(folded, canonical) != canonical or (i < len(pieces) and canonical in files):
                        raise InvalidRepository("The archive has conflicting paths.")
                    if i < len(pieces):
                        implicit_dirs.add(canonical)
                if path in files or path in directories or (not entry.is_dir() and path in implicit_dirs):
                    raise InvalidRepository("The archive has duplicate or conflicting paths.")
                if entry.is_dir():
                    directories.add(path)
                    continue
                with archive.open(entry) as stream:
                    payload = stream.read(entry.file_size + 1)
                if len(payload) != entry.file_size or _PRIVATE_KEY.search(payload):
                    raise InvalidRepository("An entry has inconsistent size or contains a likely private key.")
                if payload.startswith((b"PK\x03\x04", b"7z\xbc\xaf'\x1c", b"Rar!\x1a\x07")):
                    raise InvalidRepository("Nested source archives are not supported.")
                record = {"path": path, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest(),
                          "executable": bool(mode & 0o111)}
                if path.endswith(".py") and len(payload) <= MAX_PARSE_BYTES:
                    if parsed_bytes + len(payload) <= MAX_PARSE_TOTAL_BYTES:
                        parsed_bytes += len(payload)
                        evidence = _python_evidence(payload)
                        if evidence is not None:
                            record["python"] = evidence
                files[path] = record
    except (BadZipFile, CompressionError, EOFError, NotImplementedError, RuntimeError) as error:
        raise InvalidRepository("The ZIP archive could not be read.") from error
    if not files:
        raise InvalidRepository("The ZIP archive contains no files.")
    manifest = [{k: v for k, v in entry.items() if k != "python"} for entry in files.values()]
    return {"manifest_sha256": fingerprint(manifest), "version": 1, "files": list(files.values())}


def read_source_entry(content: bytes, entry: dict) -> str:
    """Read the exact inventoried member as bounded UTF-8 source."""
    limit = 128 * 1024
    if entry["bytes"] > limit:
        raise InvalidRepository("The source file exceeds the 128 KiB preview limit.")
    try:
        with ZipFile(BytesIO(content)) as archive:
            for member in archive.infolist():
                if not member.is_dir() and _checked_path(member.orig_filename, False) == entry["path"]:
                    with archive.open(member) as stream:
                        payload = stream.read(limit + 1)
                    if len(payload) != entry["bytes"] or hashlib.sha256(payload).hexdigest() != entry["sha256"]:
                        break
                    return payload.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise InvalidRepository("Source previews require UTF-8 text.") from error
    raise InvalidRepository("The archive member does not match its immutable manifest.")
