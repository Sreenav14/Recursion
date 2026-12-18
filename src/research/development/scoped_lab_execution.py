"""Restricted-development dispatch for one explicitly enrolled lab workspace.

The launcher must provide separately authenticated, pinned disposable catalog,
execution and evaluator connectors. This service deliberately excludes the
legacy global sandbox queue, numeric transport and holdout workers. Object
dispatch is off unless the operator injects workspace-scoped role stores and
an explicit project eligibility policy; the DB still owns exact plan approval.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from functools import partial
from time import monotonic
from types import SimpleNamespace
from threading import Thread
from itertools import islice
from pathlib import Path
from uuid import UUID, uuid4

from ..evaluation.object_research_worker import work_object_evaluation
from ..evaluation.repository_confirmation import work_repository_confirmation
from ..persistence.experiment_slot import experiment_slot
from ..evaluation.restricted_execution_worker import RestrictedEvaluationPoller
from ..experiments.microsandbox_local import _VERSION
from ..experiments.python_workspace import validate_python_image
from ..kernel import Scope
from ..persistence.object_result_transport import ObjectResultTransport
from ..persistence.research_worker_scopes import active_project_scopes
from ..persistence.restricted_transport import RestrictedTransport

_POLL_SECONDS = 1.0
_MAX_ACTIVE_PROJECTS = 32


def _scopes(discover_connect, workspace_id):
    if not isinstance(workspace_id, UUID) or workspace_id.int == 0:
        raise ValueError("An exact enrolled workspace UUID is required")
    scopes = tuple(islice(active_project_scopes(discover_connect, workspace_id), _MAX_ACTIVE_PROJECTS + 1))
    if (len(scopes) > _MAX_ACTIVE_PROJECTS
            or any(type(scope) is not Scope or scope.workspace_id != workspace_id for scope in scopes)
            or len(set(scopes)) != len(scopes)):
        raise PermissionError("Discovered project scopes violate the lab workspace boundary")
    return scopes


def _worker_scopes(discover_connect, workspace_id, additional_scopes):
    legacy = _scopes(discover_connect, workspace_id)
    if additional_scopes is None:
        return legacy, ()
    python = tuple(islice(additional_scopes(), _MAX_ACTIVE_PROJECTS + 1))
    if (len(python) > _MAX_ACTIVE_PROJECTS
            or any(type(scope) is not Scope or scope.workspace_id == workspace_id for scope in python)
            or len(set(python)) != len(python)):
        raise PermissionError("Invalid additional Python-only project discovery")
    return legacy, python


def _object_options(eligible, stores, image_digest, select_image, approved_environment, select_images=None):
    if all(value is None for value in (eligible, stores, select_image, approved_environment, select_images)):
        return False
    if select_images is not None and (not callable(select_images) or not callable(select_image)):
        raise ValueError("Multi-image dispatch needs a bounded scoped catalog")
    if not callable(eligible) or not callable(stores):
        raise ValueError("Object dispatch requires an explicit eligibility policy and scoped stores")
    if select_image is not None or approved_environment is not None:
        if not callable(select_image) or not callable(approved_environment):
            raise ValueError("Catalog dispatch requires scoped selection and full environment validation")
    elif not isinstance(image_digest, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest) is None:
        raise ValueError("Legacy object dispatch needs an exact pinned image digest")
    return True


def _catalog_selections(select_images, scope):
    refs = select_images(scope)
    if type(refs) is not tuple or len(refs) > 8 or any(type(ref) is not str for ref in refs):
        raise PermissionError("Invalid bounded Python runtime readiness response")
    selections = tuple((ref, validate_python_image(ref)) for ref in refs)
    if len({digest for _, digest in selections}) != len(selections):
        raise PermissionError("Ambiguous approved Python image digest")
    return selections


def _object_cache_key(scope, selection, multi):
    return (scope, selection[0]) if multi else scope


def _with_storage_generation(selections, generation_for_scope, scope):
    if selections and generation_for_scope is not None:
        generation = generation_for_scope(scope)
        return tuple((*selection, generation) for selection in selections)
    return selections


def _scope_of_object_key(key):
    return key[0] if type(key) is tuple else key


def _object_ready(transport, image_digest, *, evaluating, ready):
    return transport.record_object_readiness(evaluating=evaluating, ready=ready,
                                             runtime_version=_VERSION, image_digest=image_digest)


class RestrictedLabExecution:
    """One poller process and one exclusive native slot set across all projects."""

    def __init__(self, *, workspace_id, discover_connect, execution_connect, provider, home, runtime_idle,
                 object_eligible=None, object_store_for_scope=None, object_image_digest=None,
                 object_image_for_scope=None, object_approved_environment=None, additional_python_scopes=None,
                 object_images_for_scope=None, workspace_checks_for_scope=None, object_storage_generation_for_scope=None):
        if workspace_checks_for_scope is not None and (
            not callable(workspace_checks_for_scope) or not callable(object_image_for_scope)
        ):
            raise ValueError("Workspace guest checks require an explicit scoped runtime")
        self._workspace_checks_for_scope = workspace_checks_for_scope
        if additional_python_scopes is not None and (
            not callable(additional_python_scopes) or not callable(object_image_for_scope)
        ):
            raise ValueError("Shared Python scopes require bounded discovery and a scoped image catalog")
        self._additional_python_scopes = additional_python_scopes
        if discover_connect is execution_connect:
            raise PermissionError("Discovery and execution require separate connectors")
        self.workspace_id = workspace_id
        self.discover_connect = discover_connect
        self.execution_connect = execution_connect
        self.provider = provider
        self.home = Path(home)
        self.runtime_idle = runtime_idle
        self.owner = f"lab-execution:{uuid4()}"
        self._readiness = {}
        self._objects = {}
        self._object_enabled = _object_options(object_eligible, object_store_for_scope, object_image_digest,
                                               object_image_for_scope, object_approved_environment,
                                               object_images_for_scope)
        self._object_images_for_scope = object_images_for_scope
        self._object_eligible = object_eligible
        self._object_store_for_scope = object_store_for_scope
        self._object_image_digest = object_image_digest
        self._image_rotations = {}
        self._object_image_for_scope = object_image_for_scope
        self._object_approved_environment = object_approved_environment
        self._storage_generation = object_storage_generation_for_scope

    def _object_selection(self, scope):
        if not self._object_enabled or self._object_eligible(scope) is not True:
            return None
        if self._object_image_for_scope is None:
            return (None, self._object_image_digest)
        ref = self._object_image_for_scope(scope)
        return (ref, validate_python_image(ref)) if ref is not None else None

    def _object_selections(self, scope):
        if self._object_images_for_scope is None:
            single = self._object_selection(scope)
            selections = (single,) if single is not None else ()
        elif self._object_enabled and self._object_eligible(scope) is True:
            selections = _catalog_selections(self._object_images_for_scope, scope)
        else:
            selections = ()
        return _with_storage_generation(selections, self._storage_generation, scope)

    def _object_for_scope(self, scope, readiness, selection):
        ref, digest = selection[:2]
        multi = self._object_images_for_scope is not None
        key = _object_cache_key(scope, selection, multi)
        existing = self._objects.get(key)
        options = {} if ref is None else dict(expected_image_ref=ref, approved_environment=self._object_approved_environment)
        if multi:
            options["require_image_claim"] = True
        transport = existing[0] if existing else ObjectResultTransport(self.execution_connect, scope, **options)
        if multi and not transport.supports_image_claim(evaluating=False):
            return None
        if existing is None:
            store = self._object_store_for_scope(scope)
            if not callable(getattr(store, "service_ready", None)):
                raise ValueError("Expected a role-scoped object runner store")
            status = readiness(SimpleNamespace(
                record_readiness=partial(_object_ready, transport, digest)))
            existing = self._objects[key] = (transport, store, status, selection)
        return existing

    async def _retire_object(self, key):
        role = self._objects.pop(key, None)
        if role is not None:
            await role[2].publish(False)

    async def poll(self, stop=None):
        from workers.execution.sandbox_fixtures import NativeReadiness, claim_native_slot, run_restricted_once

        try:
            legacy, python = await asyncio.to_thread(
                _worker_scopes, self.discover_connect, self.workspace_id, self._additional_python_scopes,
            )
            scopes = (*legacy, *python)
        except Exception:
            await self.close()
            raise
        for expired in self._readiness.keys() - set(legacy):
            await self._readiness.pop(expired).publish(False)
        for key in tuple(self._objects):
            if _scope_of_object_key(key) not in scopes:
                await self._retire_object(key)
        for scope in self._image_rotations.keys() - set(scopes):
            self._image_rotations.pop(scope)
        any_work = False
        multi = self._object_images_for_scope is not None
        for scope in scopes:
            if stop is not None and stop.is_set():
                break
            object_only = scope not in legacy
            ready = self._readiness.get(scope)
            if ready is None and not object_only:
                ready = self._readiness[scope] = NativeReadiness(RestrictedTransport(self.execution_connect, scope))
            entries = []
            try:
                selections = await asyncio.to_thread(self._object_selections, scope)
                selected = {_object_cache_key(scope, selection, multi): selection for selection in selections}
                for key, role in tuple(self._objects.items()):
                    if _scope_of_object_key(key) == scope and selected.get(key) != role[3]:
                        await self._retire_object(key)
                for key, selection in selected.items():
                    role = await asyncio.to_thread(self._object_for_scope, scope, NativeReadiness, selection)
                    if role is None:
                        await self._retire_object(key)
                    else:
                        entries.append(role)
                if multi and entries:
                    offset = self._image_rotations.get(scope, 0) % len(entries)
                    entries = entries[offset:] + entries[:offset]
                    self._image_rotations[scope] = offset + 1
            except Exception:
                entries = []
                for key in tuple(self._objects):
                    if _scope_of_object_key(key) == scope:
                        await self._retire_object(key)
                logging.warning("Object lab execution enrollment unavailable; refusing v2 dispatch")
            if object_only and not entries:
                continue
            token = claim_native_slot(self.home, 1, exclusive=True)
            if token is None:
                if ready is not None:
                    await ready.publish(False)
                for objects in entries:
                    await objects[2].publish(False)
                continue
            with token:
                for objects in entries or (None,):
                    if stop is not None and stop.is_set():
                        break
                    object_kw = ({} if objects is None else dict(objects=objects[0], object_store=objects[1],
                                                                 object_readiness=objects[2]))
                    if objects is not None and objects[3][0] is not None:
                        object_kw["object_image_ref"] = objects[3][0]
                    store = objects[0] if object_only else ready.store
                    if object_only:
                        object_kw["object_only"] = True
                    try:
                        if (self._workspace_checks_for_scope is not None and objects is not None
                                and objects[3][0] is not None):
                            object_kw["workspace_checks"] = await asyncio.to_thread(
                                self._workspace_checks_for_scope, scope,
                            )
                        did_work = await run_restricted_once(
                            store, self.provider, self.home, self.owner, self.runtime_idle, readiness=ready,
                            **object_kw,
                        )
                    except Exception:
                        if ready is not None:
                            await ready.publish(False)
                        if objects is not None:
                            await objects[2].publish(False)
                        logging.warning("Restricted lab execution failed; the leased job remains fenced")
                        break
                    any_work = any_work or did_work
                    if did_work:
                        break
        return any_work

    async def close(self):
        for ready in self._readiness.values():
            await ready.publish(False)
        self._readiness.clear()
        for _, _, ready, _ in self._objects.values():
            await ready.publish(False)
        self._objects.clear()
        self._image_rotations.clear()


class RestrictedLabEvaluation:
    """Development scores and bound successors only, using a distinct evaluator role."""

    def __init__(self, *, workspace_id, discover_connect, evaluation_connect, image_digest,
                 object_eligible=None, object_stores_for_scope=None,
                 object_image_for_scope=None, object_approved_environment=None, additional_python_scopes=None,
                 bind_python_reviews=None, object_images_for_scope=None, object_storage_generation_for_scope=None):
        if bind_python_reviews is not None and (
            not callable(bind_python_reviews) or not callable(object_image_for_scope)
            or not callable(object_approved_environment)
        ):
            raise ValueError("Automatic binding requires a separate evaluator policy and pinned runtime")
        self._bind_python_reviews = bind_python_reviews
        if additional_python_scopes is not None and (
            not callable(additional_python_scopes) or not callable(object_image_for_scope)
        ):
            raise ValueError("Shared Python scopes require bounded discovery and a scoped image catalog")
        self._additional_python_scopes = additional_python_scopes
        if discover_connect is evaluation_connect:
            raise PermissionError("Discovery and evaluation require separate connectors")
        self.workspace_id = workspace_id
        self.discover_connect = discover_connect
        self.evaluation_connect = evaluation_connect
        self.image_digest = image_digest
        self.owner = f"lab-evaluator:{uuid4()}"
        self._image_rotations = {}
        self._pollers = {}
        self._objects = {}
        self._object_enabled = _object_options(object_eligible, object_stores_for_scope, image_digest,
                                               object_image_for_scope, object_approved_environment,
                                               object_images_for_scope)
        self._object_images_for_scope = object_images_for_scope
        self._object_eligible = object_eligible
        self._object_stores_for_scope = object_stores_for_scope
        self._object_image_for_scope = object_image_for_scope
        self._object_approved_environment = object_approved_environment
        self._storage_generation = object_storage_generation_for_scope

    def _poll_object(self, scope):
        multi = self._object_images_for_scope is not None
        selections = ()
        if self._object_enabled and self._object_eligible(scope) is True:
            if multi:
                selections = _catalog_selections(self._object_images_for_scope, scope)
            else:
                ref = self._object_image_for_scope(scope) if self._object_image_for_scope is not None else None
                if ref is not None or self._object_image_for_scope is None:
                    selections = ((ref, validate_python_image(ref) if ref is not None else self.image_digest),)
        selections = _with_storage_generation(selections, self._storage_generation, scope)
        selected = {_object_cache_key(scope, selection, multi): selection for selection in selections}
        for key, role in tuple(self._objects.items()):
            if _scope_of_object_key(key) == scope and selected.get(key) != role[4]:
                self._retire_object(key)
        scored = False
        entries = list(selected.items())
        if multi and entries:
            offset = self._image_rotations.get(scope, 0) % len(entries)
            entries = entries[offset:] + entries[:offset]
            self._image_rotations[scope] = offset + 1
        for key, selection in entries:
            scored = self._poll_one_object(scope, key, selection, allow_claim=not scored) or scored
        return scored

    def _poll_one_object(self, scope, key, selection, *, allow_claim):
        ref, digest = selection[:2]
        multi = self._object_images_for_scope is not None
        role = self._objects.get(key)
        if role is None:
            options = {} if ref is None else dict(expected_image_ref=ref, approved_environment=self._object_approved_environment)
            if multi:
                options["require_image_claim"] = True
            transport = ObjectResultTransport(self.evaluation_connect, scope, **options) if multi else None
            if multi and not transport.supports_image_claim(evaluating=True):
                return False
            prediction, cases = self._object_stores_for_scope(scope)
            if prediction is cases or any(not callable(getattr(store, "service_ready", None))
                                          for store in (prediction, cases)):
                raise PermissionError("Expected separate versioned prediction and development-case readers")
            if transport is None:
                transport = ObjectResultTransport(self.evaluation_connect, scope, **options)
            role = self._objects[key] = [transport, prediction, cases, None, selection]
        transport, prediction, cases, ready_until, _ = role
        now = monotonic()
        if ready_until is None or now >= ready_until:
            if multi and not transport.supports_image_claim(evaluating=True):
                self._retire_object(key)
                return False
            ready = prediction.service_ready() is True and cases.service_ready() is True
            wrote = _object_ready(transport, digest, evaluating=True, ready=ready)
            if not ready or wrote is not True:
                role[3] = None
                return False
            role[3] = now + 5
        scored = allow_claim and work_object_evaluation(
            transport, scope=scope, worker_id=self.owner, prediction_store=prediction,
            case_store=cases, python_image_digest=digest,
        )
        if not scored and self._bind_python_reviews is not None:
            try:
                self._bind_python_reviews(transport, scope)
            except Exception:
                logging.warning("Independent Python binding failed closed for an enrolled project")
        return scored

    def _retire_object(self, key):
        role = self._objects.pop(key, None)
        if role is not None:
            try:
                _object_ready(role[0], role[4][1], evaluating=True, ready=False)
            except Exception:
                logging.warning("Object evaluator readiness will expire by TTL")

    def _retire_scope_objects(self, scope):
        for key in tuple(self._objects):
            if _scope_of_object_key(key) == scope:
                self._retire_object(key)

    def poll(self, stop=None):
        try:
            legacy, python = _worker_scopes(self.discover_connect, self.workspace_id, self._additional_python_scopes)
            scopes = (*legacy, *python)
        except Exception:
            self.close()
            raise
        for expired in self._pollers.keys() - set(legacy):
            self._revoke(self._pollers.pop(expired)[0])
        for expired in self._image_rotations.keys() - set(scopes):
            self._image_rotations.pop(expired)
        for key in tuple(self._objects):
            if _scope_of_object_key(key) not in scopes:
                self._retire_object(key)
        any_work = False
        for scope in scopes:
            if stop is not None and stop.is_set():
                break
            if scope not in legacy:
                try:
                    any_work = self._poll_object(scope) or any_work
                except Exception:
                    self._retire_scope_objects(scope)
                    logging.warning("Shared Python evaluation refused; the leased score remains fenced")
                continue
            pair = self._pollers.get(scope)
            if pair is None:
                transport = RestrictedTransport(self.evaluation_connect, scope)
                poller = RestrictedEvaluationPoller(transport, scope=scope, worker_id=self.owner,
                                                    python_image_digest=self.image_digest)
                pair = self._pollers[scope] = transport, poller
            if os.environ.get("RECURSION_ENABLE_REGISTERED_RESTRICTED_CONTRACTS") == "1":
                from ..evaluation.restricted_contract_binding import bind_initial_registered_comparison
                try:
                    any_work = bind_initial_registered_comparison(pair[0]) or any_work
                except Exception:
                    logging.warning("Registered development binding failed closed (%s)", scope.project_id, exc_info=False)
            try:
                did_work = pair[1]()
            except Exception:
                logging.warning("Restricted lab evaluation failed; the leased score remains fenced")
            else:
                any_work = any_work or did_work
            if stop is not None and stop.is_set():
                break
            try:
                did_object_work = self._poll_object(scope)
            except Exception:
                self._retire_scope_objects(scope)
                logging.warning("Object lab evaluation refused or failed; the leased score remains fenced")
            else:
                any_work = any_work or did_object_work
        return any_work

    @staticmethod
    def _revoke(transport):
        try:
            transport.record_readiness(evaluating=True, ready=False)
        except Exception:
            logging.warning("Restricted lab evaluator readiness will expire by TTL")

    def close(self):
        for transport, _ in self._pollers.values():
            self._revoke(transport)
        self._pollers.clear()
        for key in tuple(self._objects):
            self._retire_object(key)
        self._image_rotations.clear()


async def serve_lab_execution(*, workspace_id, discover_connect, execution_connect, stop,
                              object_eligible=None, object_store_for_scope=None,
                              object_image_for_scope=None, approved_image=None, object_approved_environment=None,
                              additional_python_scopes=None, object_images_for_scope=None,
                              workspace_checks_for_scope=None, object_storage_generation_for_scope=None):
    """Windows native role. Requires existing approved MSB_HOME and pinned image env."""
    if os.name != "nt":
        raise RuntimeError("Restricted lab execution needs the existing Windows native runtime")
    home = Path(os.environ["MSB_HOME"]).resolve(strict=True)
    if not home.is_dir():
        raise ValueError("Expected existing verified native runtime home")
    # Existing worker launch path reads the identical pin from the environment.
    image = (os.environ["RECURSION_RESTRICTED_PYTHON_IMAGE"] if object_image_for_scope is None
             else os.environ.get("RECURSION_RESTRICTED_PYTHON_IMAGE"))
    image_digest = validate_python_image(image) if image is not None else None
    if ((object_image_for_scope is None) != (approved_image is None)
            or (approved_image is not None and not callable(approved_image))):
        raise ValueError("Catalog-backed native execution requires scoped selection and image approval together")
    from microsandbox import Sandbox
    from ..experiments.microsandbox_local import MicrosandboxLocal
    from workers.execution.sandbox_fixtures import windows_hypervisor_accessible

    async def runtime_idle():
        if not windows_hypervisor_accessible():
            return False
        try:
            return not (await asyncio.wait_for(Sandbox.list(), timeout=5)).sandboxes
        except Exception:
            return False

    poller = RestrictedLabExecution(workspace_id=workspace_id, discover_connect=discover_connect,
                                    execution_connect=execution_connect,
                                    provider=MicrosandboxLocal(python_image_ref=image, approved_image=approved_image),
                                    home=home, runtime_idle=runtime_idle, object_eligible=object_eligible,
                                    object_store_for_scope=object_store_for_scope, object_image_digest=image_digest,
                                    object_image_for_scope=object_image_for_scope,
                                    object_approved_environment=object_approved_environment,
                                    additional_python_scopes=additional_python_scopes,
                                    object_images_for_scope=object_images_for_scope,
                                    workspace_checks_for_scope=workspace_checks_for_scope,
                                    object_storage_generation_for_scope=object_storage_generation_for_scope)
    try:
        while not stop.is_set():
            try:
                await poller.poll(stop)
            except Exception:
                logging.warning("Restricted lab execution discovery unavailable")
            # Never start a burst or a new guest while the service is shutting down.
            await asyncio.sleep(_POLL_SECONDS)
    finally:
        await poller.close()


def _serve_development_import(import_development, stop):
    """Poll one scoped import at a time, independently of legacy scoring latency."""
    while not stop.is_set():
        try:
            import_development(stop)
        except Exception:
            logging.warning("Trusted development dataset import failed closed")
        stop.wait(_POLL_SECONDS)


def _confirm_fixtures(workspaces, discover_connect, evaluation_connect, worker_id):
    """Discover only due bundled confirmations. Claim and score under the evaluator role."""
    pending = []
    with discover_connect() as discovery:
        for workspace in workspaces:
            with discovery.transaction(), discovery.cursor() as cursor:
                cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(workspace),))
                cursor.execute("""
                    SELECT DISTINCT j.project_id FROM ar.jobs j
                    JOIN ar.projects p ON (p.workspace_id,p.id)=(j.workspace_id,j.project_id)
                    JOIN ar.workspaces w ON w.id=p.workspace_id
                    JOIN ar.research_runs r ON (r.workspace_id,r.project_id,r.confirmation_job_id)
                        =(j.workspace_id,j.project_id,j.id)
                    WHERE j.workspace_id=%s AND p.status='active' AND w.status='active'
                      AND j.job_type='repository_fixture_confirmation' AND r.control_state='running'
                      AND ((j.status='queued' AND j.run_after <= now()) OR j.status='reconciling'
                           OR (j.status='running' AND j.lease_until <= now()))
                """, (workspace,))
                pending.extend(Scope(workspace_id=workspace, project_id=row[0]) for row in cursor.fetchall())
    if pending:
        with evaluation_connect() as evaluator:
            for scope in pending:
                with experiment_slot(evaluator) as acquired:
                    if not acquired:
                        return
                    work_repository_confirmation(evaluator, scope=scope, worker_id=worker_id)


def serve_lab_evaluation(*, workspace_id, discover_connect, evaluation_connect, stop, fixture_workspaces=(),
                         object_eligible=None, object_stores_for_scope=None,
                         object_image_for_scope=None, object_approved_environment=None, additional_python_scopes=None,
                         bind_python_reviews=None, object_images_for_scope=None, import_development=None,
                         object_storage_generation_for_scope=None):
    """Independent role. Requires exact approved image metadata, not guest credentials."""
    if import_development is not None and not callable(import_development):
        raise TypeError("Development dataset import requires the trusted worker adapter")
    image = (os.environ["RECURSION_RESTRICTED_PYTHON_IMAGE"] if object_image_for_scope is None
             else os.environ.get("RECURSION_RESTRICTED_PYTHON_IMAGE"))
    image_digest = validate_python_image(image) if image is not None else None
    poller = RestrictedLabEvaluation(workspace_id=workspace_id, discover_connect=discover_connect,
                                     evaluation_connect=evaluation_connect, image_digest=image_digest,
                                     object_eligible=object_eligible, object_stores_for_scope=object_stores_for_scope,
                                     object_image_for_scope=object_image_for_scope,
                                     object_approved_environment=object_approved_environment,
                                     additional_python_scopes=additional_python_scopes,
                                     bind_python_reviews=bind_python_reviews,
                                     object_images_for_scope=object_images_for_scope,
                                     object_storage_generation_for_scope=object_storage_generation_for_scope)
    importer = (Thread(target=_serve_development_import, args=(import_development, stop),
                       name="scoped-development-import", daemon=True)
                if import_development is not None else None)
    if importer is not None:
        importer.start()
    confirmation_worker = f"private-evaluator:{uuid4()}"
    next_confirmation = 0.0
    try:
        while not stop.is_set():
            if fixture_workspaces and monotonic() >= next_confirmation:
                try:
                    _confirm_fixtures(fixture_workspaces, discover_connect, evaluation_connect, confirmation_worker)
                except Exception as exc:
                    logging.warning("Bundled fixture confirmation unavailable (%s)", type(exc).__name__)
                next_confirmation = monotonic() + 5
            try:
                poller.poll(stop)
            except Exception:
                logging.warning("Restricted lab evaluation discovery unavailable")
            stop.wait(_POLL_SECONDS)
    finally:
        stop.set()
        if importer is not None:
            importer.join(timeout=5)
        poller.close()

