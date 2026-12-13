"""Opt-in bounded text extraction for approved, publicly retrieved PDFs.

The deployment operator supplies a trusted Poppler pdftotext executable.
This is an ordinary document parser process, not a generated-code sandbox.
It is never selected by the model or passed a model-authored command.
"""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from pathlib import Path
import os
import subprocess
import tempfile

MAX_PDF_BYTES = 8 * 1024 * 1024
MAX_TEXT_BYTES = 2 * 1024 * 1024
EXTRACTION_TIMEOUT_SECONDS = 12


def configured_pdf_extractor():
    raw = os.environ.get("RECURSION_PDFTOTEXT", "").strip()
    if not raw:
        return None
    executable = Path(raw)
    if (not executable.is_absolute() or executable.name.casefold() not in ("pdftotext", "pdftotext.exe")
            or not executable.is_file()):
        return None
    return executable.resolve()


def extract_pdf_text(body, executable):
    """Read all extractable pages or reject the entire document on a limit.

    A scanned or encrypted PDF with no usable text stays unavailable. No
    partial/truncated output is promoted to complete document extraction.
    """
    if (type(body) is not bytes or not 1 <= len(body) <= MAX_PDF_BYTES
            or not body.startswith(b"%PDF-") or executable is None):
        raise ValueError("A bounded PDF and configured text extractor are required.")
    with tempfile.TemporaryDirectory(prefix="recursion-pdf-") as directory:
        source = Path(directory) / "source.pdf"
        source.write_bytes(body)
        # Do not pass application credentials, proxy settings, or model
        # configuration to the document parser.
        environment = {key: value for key, value in os.environ.items()
                       if key.upper() in {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE"}}
        environment.update({"HOME": directory, "TMP": directory, "TEMP": directory,
                            "TMPDIR": directory, "LANG": "C.UTF-8"})
        try:
            with subprocess.Popen([str(executable), "-enc", "UTF-8", str(source), "-"],
                                  cwd=directory, env=environment, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False) as process:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    reading = pool.submit(process.stdout.read, MAX_TEXT_BYTES + 1)
                    try:
                        raw = reading.result(timeout=EXTRACTION_TIMEOUT_SECONDS)
                        if len(raw) > MAX_TEXT_BYTES:
                            raise ValueError("PDF text exceeded the extraction bound.")
                        if process.wait(timeout=1) != 0:
                            raise ValueError("The PDF could not be extracted.")
                    except (TimeoutError, subprocess.TimeoutExpired) as error:
                        raise ValueError("PDF extraction timed out.") from error
                    finally:
                        if process.poll() is None:
                            process.kill()
                        process.wait()
        except OSError as error:
            raise ValueError("The configured PDF parser is unavailable.") from error
    try:
        text = raw.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("PDF extraction did not return UTF-8 text.") from error
    pages = text.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if not any(page.strip() for page in pages):
        raise ValueError("The PDF has no extractable text.")
    return pages
