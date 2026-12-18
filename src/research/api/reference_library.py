"""Promote only server-collected excerpts approved for project reuse."""

import asyncio
from hashlib import sha256
import logging
import re
from urllib.parse import quote, urlsplit

from starlette.concurrency import run_in_threadpool

from ..kernel import Problem, fingerprint
from .contracts import CorpusCreate
from .durable_content import reference_ids


def check_index(index):
    if index.settings.get("embedding_model") is not None and not index.local_embedding:
        raise Problem(409, "LOCAL_INDEX_REQUIRED", "Conflict", "Saving references requires local indexing.")


def documents(run):
    lane = run.investigation
    receipt = lane.evidence or {}
    if type(receipt) is not dict:
        raise Problem(409, "INVALID_REFERENCE", "Conflict", "The saved passage or its provenance is inconsistent.")
    if (run.control_state == "cancelled" or lane.status != "succeeded"
            or receipt.get("review_kind") != "live_objective_study"
            or receipt.get("save_public_references") is not True):
        raise Problem(409, "REFERENCE_SAVE_UNAVAILABLE", "Conflict", "No approved reference receipt is available.")
    rows = receipt.get("collected_public_sources", [])
    if type(rows) is not list or len(rows) > 3:
        raise Problem(409, "INVALID_REFERENCE", "Conflict", "The saved passage or its provenance is inconsistent.")
    result = {}
    for item in rows:
        if type(item) is not dict or any(
            not isinstance(item.get(key), str)
            for key in ("url", "name", "excerpt", "excerpt_sha256", "id", "retrieved_at")
        ):
            raise Problem(409, "INVALID_REFERENCE", "Conflict", "The saved passage or its provenance is inconsistent.")
        url, excerpt = item["url"], item["excerpt"]
        try:
            parts = urlsplit(url)
            port = parts.port
            digest = sha256(excerpt.encode()).hexdigest()
        except (ValueError, UnicodeEncodeError):
            raise Problem(409, "INVALID_REFERENCE", "Conflict", "The saved passage or its provenance is inconsistent.") from None
        kind = item.get("source_kind")
        name_matches = parts.hostname == item["name"]
        if kind == "publisher_deposited_abstract":
            doi = item.get("doi")
            name_matches = (parts.hostname == "api.crossref.org" and type(doi) is str
                and len(doi) <= 240 and re.fullmatch(r"10\.[0-9]{4,9}/[^\s?#<>\\]+", doi) is not None
                and parts.path == "/works/" + quote(doi, safe="/")
                and type(item["name"]) is str and 1 <= len(item["name"].strip()) <= 240)
        elif kind == "pdf_extracted_passage":
            page, pages = item.get("page_number"), item.get("extracted_pages")
            name_matches = (name_matches and type(page) is int and type(pages) is int and 1 <= page <= pages
                and type(item.get("document_sha256")) is str
                and re.fullmatch(r"[a-f0-9]{64}", item["document_sha256"]) is not None)
        elif kind is not None:
            name_matches = False
        if (parts.scheme != "https" or not parts.hostname or not name_matches
                or parts.username is not None or parts.password is not None or port not in (None, 443)
                or parts.query or parts.fragment or len(url) > 1000 or not item.get("retrieved_at")
                or not excerpt.strip() or len(excerpt) > 2200 or item["excerpt_sha256"] != digest
                or item["id"] != f"public:{digest}"):
            raise Problem(409, "INVALID_REFERENCE", "Conflict", "The saved passage or its provenance is inconsistent.")
        passages = result.setdefault(url, {})
        if digest in passages and content_bytes(url, excerpt, passages[digest]) != content_bytes(url, excerpt, item):
            raise Problem(409, "INVALID_REFERENCE", "Conflict", "Conflicting provenance for a saved passage.")
        passages[digest] = item
    payloads = {}
    for url, passages in result.items():
        items = sorted(passages.items())
        if len(items) == 1:
            _, item = items[0]
            payloads[url] = content_bytes(url, item["excerpt"], item)
            continue
        if any(item.get("source_kind") is not None for _, item in items) or sum(
                len(item["excerpt"]) for _, item in items) > 2200:
            raise Problem(409, "INVALID_REFERENCE", "Conflict", "The saved passages exceeded their source policy.")
        # One document per URL: the corpus permits only one source revision.
        # The investigation still retains the separately quotable receipts.
        payloads[url] = (f"Public excerpts from {url}\n\n" + "\n\n".join(
            f"--- Excerpt SHA-256: {digest} ---\n{item['excerpt']}" for digest, item in items)).encode()
    return payloads


def content_bytes(url, excerpt, provenance=None):
    # Retrieval times stay in run receipts so equal content hashes identically across runs.
    prefix = f"Public excerpt from {url}"
    provenance = provenance or {}
    if provenance.get("source_kind") == "publisher_deposited_abstract":
        prefix += f"\nPublisher-deposited abstract; DOI: {provenance['doi']}"
    elif provenance.get("source_kind") == "pdf_extracted_passage":
        prefix += (f"\nPDF page {provenance['page_number']} of {provenance['extracted_pages']}"
                   f"; document SHA-256: {provenance['document_sha256']}")
    return f"{prefix}\n\n{excerpt}".encode()


def registration_status(run, catalog, scope, who, index):
    passages = documents(run)
    versions = sorted(reference_ids(scope, url, sha256(content).hexdigest())[1]
                      for url, content in passages.items())
    if not versions:
        return {"status": "empty"}
    with catalog._authorized(scope.workspace_id, who) as authorized:
        if authorized is None:
            raise Problem(403, "REFERENCE_READ_DENIED", "Forbidden", "Project access is required.")
        cursor, _ = authorized
        cursor.execute("""
            SELECT c.id FROM ar.corpus_versions c JOIN ar.corpus_documents d
              ON (d.workspace_id,d.project_id,d.corpus_version_id) = (c.workspace_id,c.project_id,c.id)
            WHERE (c.workspace_id,c.project_id) = (%s,%s) AND c.status = 'frozen' AND c.name = %s
            GROUP BY c.id HAVING array_agg(d.source_version_id ORDER BY d.source_version_id) = %s::uuid[]
        """, (scope.workspace_id, scope.project_id, corpus_name(versions), versions))
        row = cursor.fetchone()
    if not row:
        return {"status": "pending"}
    status = catalog.knowledge_status(scope, who, row[0], index)
    return {"status": status["status"] if status else "unavailable", "corpus_id": row[0]}


def corpus_name(versions):
    return "Research references " + fingerprint(sorted(map(str, versions)))[-12:]


def register(run, catalog, scope, who, storage, index):
    check_index(index)
    passages = documents(run)
    if not passages:
        return {"status": "empty"}
    versions = []
    for url, content in sorted(passages.items()):
        version = catalog.content.upload(scope, who, storage, content, None, name=url[:120],
                                         kind="text", reference_url=url)
        if version is None:
            raise Problem(403, "REFERENCE_WRITE_DENIED", "Forbidden", "Project write access is required.")
        versions.append(version.id)
    key = "references-" + fingerprint(sorted(map(str, versions)))
    body = CorpusCreate(name=corpus_name(versions), source_version_ids=versions)
    corpus = catalog.content.freeze(scope, who, storage, body, key, 100 * 1024 * 1024)
    status = catalog.queue_knowledge_build(scope, who, corpus.id, index) if corpus else None
    if not status:
        raise Problem(409, "REFERENCE_INDEX_UNAVAILABLE", "Conflict", "Cannot index these project references.")
    return {"status": status["status"], "corpus_id": corpus.id, "versions": versions}


async def after_investigation(catalog, scope, who, plan_id, storage, index):
    """Bound the API wait. The signed-in workspace can replay the same promotion after a restart."""
    try:
        for delay in [3, 5, 10] + [15] * 40:
            await asyncio.sleep(delay)
            run = await run_in_threadpool(catalog.research_runs.read, scope, who, plan_id)
            if not run or run.control_state == "cancelled" or run.investigation.status in ("failed", "cancelled"):
                return
            if run.investigation.status == "succeeded":
                await run_in_threadpool(register, run, catalog, scope, who, storage, index)
                return
    except Exception as error:
        logging.warning("Project reference registration needs retry for %s (%s)", plan_id, type(error).__name__)
