"""Unit boundaries for shared restricted lab roles (no database or guest startup)."""
from contextlib import nullcontext
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from research.development import scoped_lab_execution as lab
from research.kernel import Scope


class LabScopeTests(TestCase):
    def test_fixture_confirmation_is_scoped_and_uses_independent_slot(self):
        workspace, project = uuid4(), uuid4()
        cursor, discovery, evaluator = Mock(), Mock(), Mock()
        discovery.transaction.return_value = nullcontext()
        discovery.cursor.return_value = nullcontext(cursor)
        for rows, acquired in (([], True), ([(project,)], False), ([(project,)], True)):
            cursor.fetchall.return_value = rows
            connect = Mock(return_value=nullcontext(evaluator))
            with (
                patch.object(lab, "experiment_slot", return_value=nullcontext(acquired)),
                patch.object(lab, "work_repository_confirmation") as confirm,
            ):
                lab._confirm_fixtures([workspace], lambda: nullcontext(discovery), connect, "worker")
                self.assertEqual(cursor.execute.call_args.args[1], (workspace,))
                self.assertEqual(connect.called, bool(rows))
                if rows and acquired:
                    confirm.assert_called_once_with(evaluator, scope=Scope(
                        workspace_id=workspace, project_id=project), worker_id="worker")
                else:
                    confirm.assert_not_called()

    def test_discovery_refuses_any_wrong_workspace_before_dispatch(self):
        workspace = uuid4()
        valid = Scope(workspace_id=workspace, project_id=uuid4())
        other = Scope(workspace_id=uuid4(), project_id=uuid4())
        with patch.object(lab, "active_project_scopes", return_value=iter((valid, other))):
            with self.assertRaises(PermissionError):
                lab._scopes(Mock(), workspace)

    def test_discovery_boundary_refuses_duplicate_and_overflow(self):
        workspace = uuid4()
        scopes = [Scope(workspace_id=workspace, project_id=uuid4()) for _ in range(lab._MAX_ACTIVE_PROJECTS + 1)]
        for bad in (scopes, [scopes[0], scopes[0]]):
            with self.subTest(case=len(bad)), patch.object(lab, "active_project_scopes", return_value=iter(bad)):
                with self.assertRaises(PermissionError):
                    lab._scopes(Mock(), workspace)


class LabExecutionTests(IsolatedAsyncioTestCase):
    async def test_reuses_existing_native_exclusive_gate_and_discovers_late_project(self):
        workspace = uuid4()
        first, late = [Scope(workspace_id=workspace, project_id=uuid4()) for _ in range(2)]
        with (
            patch.object(lab, "active_project_scopes", side_effect=[iter((first,)), iter((first, late))]),
            patch("workers.execution.sandbox_fixtures.claim_native_slot",
                  side_effect=lambda *args, **kwargs: nullcontext()) as slot,
            patch("workers.execution.sandbox_fixtures.run_restricted_once", new_callable=AsyncMock) as execute,
        ):
            execute.return_value = False
            role = lab.RestrictedLabExecution(workspace_id=workspace, discover_connect=Mock(),
                                              execution_connect=Mock(), provider=Mock(), home="sandbox",
                                              runtime_idle=AsyncMock())
            self.assertFalse(await role.poll())
            self.assertFalse(await role.poll())
        self.assertEqual([args.args[0].scope for args in execute.await_args_list], [first, first, late])
        self.assertTrue(all(args.kwargs.get("exclusive") is True and args.args[1] == 1
                            for args in slot.call_args_list))
        self.assertTrue(all(set(args.kwargs) == {"readiness"} for args in execute.await_args_list))

    async def test_slot_contention_publishes_not_ready_and_never_claims(self):
        workspace = uuid4()
        scope = Scope(workspace_id=workspace, project_id=uuid4())
        role = lab.RestrictedLabExecution(workspace_id=workspace, discover_connect=Mock(),
                                          execution_connect=Mock(), provider=Mock(), home="sandbox",
                                          runtime_idle=AsyncMock())
        ready = Mock(publish=AsyncMock())
        role._readiness[scope] = ready
        with (
            patch.object(lab, "active_project_scopes", return_value=iter((scope,))),
            patch("workers.execution.sandbox_fixtures.claim_native_slot", return_value=None),
            patch("workers.execution.sandbox_fixtures.run_restricted_once", new_callable=AsyncMock) as execute,
        ):
            self.assertFalse(await role.poll())
        ready.publish.assert_awaited_once_with(False)
        execute.assert_not_awaited()


class LabEvaluationTests(TestCase):
    def test_only_independent_restricted_poller_scans_new_selected_projects(self):
        workspace = uuid4()
        first, late = [Scope(workspace_id=workspace, project_id=uuid4()) for _ in range(2)]
        pollers = [Mock(return_value=False), Mock(return_value=True)]
        with (
            patch.object(lab, "active_project_scopes", side_effect=[iter((first,)), iter((late,))]),
            patch.object(lab, "RestrictedTransport") as transport,
            patch.object(lab, "RestrictedEvaluationPoller", side_effect=pollers) as evaluator,
        ):
            worker_connect = Mock()
            role = lab.RestrictedLabEvaluation(workspace_id=workspace, discover_connect=Mock(),
                                               evaluation_connect=worker_connect, image_digest="sha256:" + "a" * 64)
            self.assertFalse(role.poll())
            self.assertTrue(role.poll())
            self.assertEqual([call.args for call in transport.call_args_list],
                             [(worker_connect, first), (worker_connect, late)])
            self.assertEqual([call.kwargs["scope"] for call in evaluator.call_args_list], [first, late])
            transport.return_value.record_readiness.assert_called_once_with(evaluating=True, ready=False)
        for poller in pollers:
            poller.assert_called_once_with()



class LabObjectDispatchTests(IsolatedAsyncioTestCase):
    async def test_native_only_constructs_object_role_for_eligible_project_and_revokes_on_withdrawal(self):
        workspace = uuid4()
        valid, denied = [Scope(workspace_id=workspace, project_id=uuid4()) for _ in range(2)]
        approved = {valid}
        digest = "sha256:" + "a" * 64
        make_store = Mock(return_value=Mock())
        role = lab.RestrictedLabExecution(workspace_id=workspace, discover_connect=Mock(),
                                          execution_connect=Mock(), provider=Mock(), home="sandbox",
                                          runtime_idle=AsyncMock(), object_eligible=approved.__contains__,
                                          object_store_for_scope=make_store, object_image_digest=digest)
        with (
            patch.object(lab, "active_project_scopes", side_effect=lambda *args: iter((valid, denied))),
            patch.object(lab, "ObjectResultTransport") as transport,
            patch("workers.execution.sandbox_fixtures.claim_native_slot",
                  side_effect=lambda *args, **kwargs: nullcontext()) as slot,
            patch("workers.execution.sandbox_fixtures.run_restricted_once", new_callable=AsyncMock) as execute,
        ):
            transport.return_value.record_object_readiness.return_value = True
            execute.return_value = False
            await role.poll()
            self.assertIs(execute.await_args_list[0].kwargs["objects"], transport.return_value)
            self.assertIs(execute.await_args_list[0].kwargs["object_store"], make_store.return_value)
            self.assertNotIn("objects", execute.await_args_list[1].kwargs)
            approved.clear()
            await role.poll()
            transport.return_value.record_object_readiness.assert_called_once_with(
                evaluating=False, ready=False, runtime_version=lab._VERSION, image_digest=digest,
            )
            self.assertTrue(all(c.kwargs == {"exclusive": True} for c in slot.call_args_list))
            self.assertNotIn("objects", execute.await_args_list[-2].kwargs)
        make_store.assert_called_once_with(valid)

    async def test_object_role_cannot_be_partially_enabled(self):
        with self.assertRaises(ValueError):
            lab.RestrictedLabExecution(workspace_id=uuid4(), discover_connect=Mock(), execution_connect=Mock(),
                                       provider=Mock(), home="sandbox", runtime_idle=AsyncMock(),
                                       object_store_for_scope=Mock(), object_image_digest="sha256:" + "a" * 64)


class LabObjectEvaluationTests(TestCase):
    def setUp(self):
        self.workspace = uuid4()
        self.scope = Scope(workspace_id=self.workspace, project_id=uuid4())
        self.digest = "sha256:" + "b" * 64

    def role(self, stores):
        return lab.RestrictedLabEvaluation(workspace_id=self.workspace, discover_connect=Mock(),
                                           evaluation_connect=Mock(), image_digest=self.digest,
                                           object_eligible=lambda scope: scope == self.scope,
                                           object_stores_for_scope=stores)

    def test_evaluation_requires_both_role_stores_ready_and_revokes_when_project_gone(self):
        prediction, cases = [Mock() for _ in range(2)]
        prediction.service_ready.return_value = True
        cases.service_ready.side_effect = [False, True]
        role = self.role(Mock(return_value=(prediction, cases)))
        with (
            patch.object(lab, "active_project_scopes",
                         side_effect=[iter((self.scope,)), iter((self.scope,)), iter(())]),
            patch.object(lab, "RestrictedEvaluationPoller", return_value=Mock(return_value=False)),
            patch.object(lab, "ObjectResultTransport") as transport,
            patch.object(lab, "work_object_evaluation", return_value=True) as score,
        ):
            transport.return_value.record_object_readiness.return_value = True
            self.assertFalse(role.poll())
            score.assert_not_called()
            self.assertTrue(role.poll())
            score.assert_called_once_with(transport.return_value, scope=self.scope, worker_id=role.owner,
                                          prediction_store=prediction, case_store=cases,
                                          python_image_digest=self.digest)
            self.assertFalse(role.poll())
            updates = transport.return_value.record_object_readiness.call_args_list
            self.assertEqual([call.kwargs["ready"] for call in updates], [False, True, False])
            self.assertTrue(all(call.kwargs["evaluating"] for call in updates))

    def test_rejects_one_collapsed_store_and_keeps_restricted_mode(self):
        store = Mock()
        role = self.role(Mock(return_value=(store, store)))
        with (
            patch.object(lab, "active_project_scopes", return_value=iter((self.scope,))),
            patch.object(lab, "RestrictedEvaluationPoller", return_value=Mock(return_value=True)) as restricted,
            patch.object(lab, "ObjectResultTransport") as transport,
            patch.object(lab, "work_object_evaluation") as score,
            self.assertLogs(level="WARNING"),
        ):
            self.assertTrue(role.poll())
        restricted.return_value.assert_called_once_with()
        transport.assert_not_called()
        score.assert_not_called()



class NativeRegistryImageTests(IsolatedAsyncioTestCase):
    def make_provider(self, *, expected_digest=None):
        from types import SimpleNamespace
        from research.experiments.microsandbox_local import MicrosandboxLocal

        provider = MicrosandboxLocal.__new__(MicrosandboxLocal)
        provider._python_image_ref = "docker.io/library/python@sha256:" + "f" * 64
        provider._approved_image = Mock(return_value=True)
        provider._configured_provider_kind = Mock(return_value="local")
        provider._sdk = SimpleNamespace(
            Image=SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(
                manifest_digest=expected_digest or "sha256:" + "a" * 64,
                os="linux", architecture="amd64")), oci=Mock()),
            ImageNotFoundError=FileNotFoundError,
            PullPolicy=SimpleNamespace(NEVER="never"),
            Sandbox=SimpleNamespace(create=AsyncMock(return_value="guest")),
            Network=SimpleNamespace(none=Mock()),
        )
        provider._sdk.Sandbox.local = Mock(return_value=SimpleNamespace(create=provider._sdk.Sandbox.create))
        return provider

    async def test_registry_scope_and_exact_platform_must_match_before_native_launch(self):
        ref = "docker.io/library/python@sha256:" + "a" * 64
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        provider = self.make_provider()
        self.assertTrue(await provider.object_python_image_ready(scope, ref))
        self.assertEqual(await provider.create_object_guest(uuid4(), scope=scope, image_ref=ref, budget=None),
                         "guest")
        provider._approved_image.assert_called_with(scope, ref)
        self.assertEqual(provider._sdk.Image.get.await_count, 2)
        self.assertEqual(provider._sdk.Sandbox.create.await_args.kwargs["pull_policy"], "never")
        self.assertIs(provider._sdk.Sandbox.create.await_args.kwargs["network"], provider._sdk.Network.none.return_value)
        provider._sdk.Image.get.return_value.architecture = "arm64"
        self.assertFalse(await provider.object_python_image_ready(scope, ref))
        provider._sdk.Sandbox.create.assert_awaited_once()
        provider._sdk.Sandbox.local.assert_called_once_with()

    async def test_registry_denial_never_falls_back_to_legacy_and_missing_cache_stays_closed(self):
        ref = "docker.io/library/python@sha256:" + "a" * 64
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        provider = self.make_provider()
        provider._approved_image.return_value = False
        self.assertFalse(await provider.object_python_image_ready(scope, provider._python_image_ref))
        provider._sdk.Image.get.assert_not_awaited()
        provider._approved_image.return_value = True
        provider._configured_provider_kind.return_value = "remote"
        self.assertFalse(await provider.object_python_image_ready(scope, ref))
        provider._sdk.Image.get.assert_not_awaited()
        provider._configured_provider_kind.return_value = "local"
        provider._sdk.Image.get.side_effect = FileNotFoundError
        with self.assertRaises(PermissionError):
            await provider.create_object_guest(uuid4(), scope=scope, image_ref=ref, budget=None)
        provider._sdk.Image.get.assert_awaited_once_with(ref)
        provider._sdk.Sandbox.create.assert_not_awaited()

    async def test_old_behavior_does_not_install_a_new_default_pull_policy(self):
        scope = Scope(workspace_id=uuid4(), project_id=uuid4())
        provider = self.make_provider(expected_digest="sha256:" + "f" * 64)
        provider._approved_image = None
        self.assertTrue(await provider.object_python_image_ready(scope, provider._python_image_ref))
        self.assertFalse(await provider.object_python_image_ready(scope, "docker.io/library/python@sha256:" + "a" * 64))
        await provider.create_object_guest(uuid4(), scope=scope, image_ref=provider._python_image_ref, budget=None)
        self.assertNotIn("pull_policy", provider._sdk.Sandbox.create.await_args.kwargs)


class LabCatalogObjectEvaluationTests(TestCase):
    def test_rolls_readiness_forward_without_reusing_stale_digest(self):
        w = uuid4()
        scope = Scope(workspace_id=w, project_id=uuid4())
        refs = ["docker.io/library/python@sha256:" + digit * 64 for digit in ("a", "b")]
        prediction, cases = Mock(), Mock()
        prediction.service_ready.return_value = cases.service_ready.return_value = True
        transports = [Mock(), Mock()]
        for transport in transports:
            transport.record_object_readiness.return_value = True
        approve = Mock()
        role = lab.RestrictedLabEvaluation(
            workspace_id=w, discover_connect=Mock(), evaluation_connect=Mock(), image_digest=None,
            object_eligible=lambda _: True, object_stores_for_scope=lambda _: (prediction, cases),
            object_image_for_scope=Mock(side_effect=[refs[0], refs[1], None]),
            object_approved_environment=approve,
        )
        with (
            patch.object(lab, "active_project_scopes", side_effect=lambda *args: iter((scope,))),
            patch.object(lab, "RestrictedEvaluationPoller", return_value=Mock(return_value=False)),
            patch.object(lab, "ObjectResultTransport", side_effect=transports) as transport_type,
            patch.object(lab, "work_object_evaluation", return_value=True) as score,
        ):
            self.assertTrue(role.poll())
            self.assertTrue(role.poll())
            self.assertFalse(role.poll())
        self.assertEqual([c.kwargs for c in transport_type.call_args_list],
                         [dict(expected_image_ref=ref, approved_environment=approve) for ref in refs])
        self.assertEqual([c.kwargs["python_image_digest"] for c in score.call_args_list],
                         [ref.partition("@")[2] for ref in refs])
        for transport, ref in zip(transports, refs, strict=True):
            self.assertEqual([c.kwargs["ready"] for c in transport.record_object_readiness.call_args_list],
                             [True, False])
            self.assertTrue(all(c.kwargs["image_digest"] == ref.partition("@")[2]
                                for c in transport.record_object_readiness.call_args_list))



class SharedPythonNamespaceTests(IsolatedAsyncioTestCase):
    async def test_hot_evaluator_rebuilds_clients_when_same_scope_credentials_rotate(self):
        legacy_workspace, workspace = uuid4(), uuid4()
        scope = Scope(workspace_id=workspace, project_id=uuid4())
        choose = Mock(return_value="docker.io/library/python@sha256:" + "a" * 64)
        transports = (Mock(), Mock())
        first = (Mock(), Mock())
        second = (Mock(), Mock())
        for store in (*first, *second):
            store.service_ready.return_value = True
        stores = Mock(side_effect=[first, second])
        for transport in transports:
            transport.record_object_readiness.return_value = True
        evaluator = lab.RestrictedLabEvaluation(
            workspace_id=legacy_workspace, discover_connect=Mock(), evaluation_connect=Mock(), image_digest=None,
            object_eligible=lambda value: value == scope, object_stores_for_scope=stores,
            object_image_for_scope=choose, object_approved_environment=Mock(),
            additional_python_scopes=lambda: (scope,),
            object_storage_generation_for_scope=Mock(side_effect=["generation-a", "generation-b"]),
        )
        with (
            patch.object(lab, "active_project_scopes", side_effect=lambda *_: iter(())),
            patch.object(lab, "ObjectResultTransport", side_effect=transports),
            patch.object(lab, "work_object_evaluation", return_value=True) as score,
        ):
            self.assertTrue(evaluator.poll())
            self.assertTrue(evaluator.poll())
        self.assertEqual([call.kwargs["prediction_store"] for call in score.call_args_list],
                         [first[0], second[0]])
        self.assertEqual([call.kwargs["ready"] for call in transports[0].record_object_readiness.call_args_list],
                         [True, False])

    async def test_new_projects_use_python_only_and_revoked_scope_is_retired(self):
        old_workspace, workspace = uuid4(), uuid4()
        first, second, denied = [Scope(workspace_id=workspace, project_id=uuid4()) for _ in range(3)]
        choose = Mock(return_value="docker.io/library/python@sha256:" + "a" * 64)
        role = lab.RestrictedLabExecution(
            workspace_id=old_workspace, discover_connect=Mock(), execution_connect=Mock(),
            provider=Mock(), home="sandbox", runtime_idle=AsyncMock(),
            object_eligible={first, second}.__contains__, object_store_for_scope=Mock(return_value=Mock()),
            object_image_for_scope=choose, object_approved_environment=Mock(),
            additional_python_scopes=Mock(side_effect=[(first, denied), (second, denied)]),
        )
        with (
            patch.object(lab, "active_project_scopes", side_effect=lambda *_: iter(())),
            patch.object(lab, "RestrictedTransport") as legacy,
            patch.object(lab, "ObjectResultTransport"),
            patch("workers.execution.sandbox_fixtures.claim_native_slot", side_effect=lambda *_a, **_kw: nullcontext()),
            patch("workers.execution.sandbox_fixtures.run_restricted_once", new_callable=AsyncMock) as run,
        ):
            run.return_value = True
            self.assertTrue(await role.poll())
            self.assertTrue(await role.poll())
        self.assertEqual([call.args[0] for call in choose.call_args_list], [first, second])
        self.assertEqual(set(role._objects), {second})
        self.assertEqual(len(run.await_args_list), 2)
        self.assertTrue(all(args.kwargs["object_only"] and args.kwargs["readiness"] is None for args in run.await_args_list))
        legacy.assert_not_called()

    async def test_evaluator_does_not_claim_legacy_jobs_in_additional_python_projects(self):
        legacy_workspace, workspace = uuid4(), uuid4()
        first, second = [Scope(workspace_id=workspace, project_id=uuid4()) for _ in range(2)]
        evaluator = lab.RestrictedLabEvaluation(
            workspace_id=legacy_workspace, discover_connect=Mock(), evaluation_connect=Mock(), image_digest=None,
            object_eligible=Mock(), object_stores_for_scope=Mock(), object_image_for_scope=Mock(),
            object_approved_environment=Mock(), additional_python_scopes=Mock(return_value=(first, second)),
        )
        with (
            patch.object(lab, "active_project_scopes", return_value=iter(())),
            patch.object(lab, "RestrictedEvaluationPoller") as legacy,
            patch.object(evaluator, "_poll_object", side_effect=[False, True]) as independent,
        ):
            self.assertTrue(evaluator.poll())
        legacy.assert_not_called()
        self.assertEqual([call.args[0] for call in independent.call_args_list], [first, second])


class DevelopmentImportSchedulingTests(TestCase):
    def test_import_poll_runs_while_evaluator_tick_is_blocked(self):
        from threading import Event
        from unittest.mock import Mock, patch

        from research.development.scoped_lab_execution import serve_lab_evaluation

        stop, scoring, imported = Event(), Event(), Event()

        def handle_import(event):
            if scoring.wait(timeout=2):
                imported.set()
                event.set()

        def handle_scoring(_):
            scoring.set()
            if not imported.wait(timeout=3):
                stop.set()

        poller = Mock()
        poller.poll.side_effect = handle_scoring
        with (patch("research.development.scoped_lab_execution.RestrictedLabEvaluation", return_value=poller),
              patch("research.development.scoped_lab_execution.validate_python_image", return_value="sha")):
            serve_lab_evaluation(workspace_id=uuid4(), discover_connect=Mock(),
                evaluation_connect=Mock(), stop=stop, object_image_for_scope=Mock(),
                import_development=handle_import)
        self.assertTrue(imported.is_set())
        poller.close.assert_called_once()
