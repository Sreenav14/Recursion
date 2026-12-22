from unittest import TestCase

from research.agents.resource_allocation import AgentResources, SpecialistRequirement, allocate_agent_resources


def resource(tokens=100, calls=1, seconds=10, tools=0, context=100, workspace=0):
    return AgentResources(tokens, calls, seconds, tools, context, workspace)


class AgentResourceAllocationTests(TestCase):
    def test_weighted_ceiling_and_reserved_budget(self):
        min_ = resource()
        limits = resource(2000, 5, 100, 6, 1000, 2000)
        request = resource(2000, 5, 100, 6, 1000, 1200)
        team = [SpecialistRequirement("code", 8, min_, request),
                SpecialistRequirement("audit", 2, min_, resource(1000, 2, 50, 0, 1000, 0))]
        args = dict(campaign=limits, per_agent=resource(1600, 3, 80, 4, 800, 1024),
                    already_reserved=resource(200, 1, 10, 1, 100, 0), max_active=1)
        result = allocate_agent_resources(**args, requirements=team)
        self.assertEqual(result, allocate_agent_resources(**args, requirements=team[::-1]))
        self.assertEqual(result.max_active, 1)
        grants = dict(result.grants)
        self.assertGreater(grants["code"].model_tokens, grants["audit"].model_tokens)
        self.assertEqual(grants["audit"].tool_calls, 0)
        for i, limit in enumerate(limits.quantities()):
            total = args["already_reserved"].quantities()[i] + sum(g.quantities()[i] for g in grants.values())
            self.assertLessEqual(total, limit)
        self.assertLessEqual(grants["code"].workspace_bytes, 1024)

    def test_defers_agent_that_cannot_get_valid_minimum(self):
        min_ = resource()
        team = [SpecialistRequirement("priority", 10, min_, min_),
                SpecialistRequirement("later", 1, min_, min_)]
        result = allocate_agent_resources(campaign=min_, per_agent=min_,
                    already_reserved=AgentResources(0,0,0,0,0,0),max_active=3,requirements=team)
        self.assertEqual(result.grants, (("priority", min_),))
        self.assertEqual(result.deferred, ("later",))
        self.assertEqual(result.max_active, 1)

    def test_rejects_impossible_or_ambiguous_reservations(self):
        min_ = resource()
        need = SpecialistRequirement("priority", 10, min_, min_)
        with self.assertRaises(ValueError):
            allocate_agent_resources(campaign=min_, per_agent=min_, already_reserved=resource(101),
                                     max_active=1,requirements=[need])
        with self.assertRaises(ValueError):
            allocate_agent_resources(campaign=min_, per_agent=min_, already_reserved=min_,
                                     max_active=1,requirements=[need,need])



    def test_context_packing_counts_utf8_without_changing_instructions(self):
        import json
        from research.agents.resource_allocation import pack_agent_context
        payload = {"task": "keep this", "evidence": ["short", "é" * 120], "earlier_audit": []}
        expected = {"task": "keep this", "evidence": ["short"], "earlier_audit": []}
        cap = len(json.dumps(expected, ensure_ascii=False).encode("utf-8"))
        self.assertEqual(pack_agent_context(payload, max_bytes=cap), expected)
        self.assertEqual(len(payload["evidence"]), 2)
        with self.assertRaises(ValueError):
            pack_agent_context(payload, max_bytes=2)

    def test_insufficient_context_reports_final_char_count_after_optional_trimming(self):
        import json
        from research.agents.resource_allocation import AgentContextTooLarge, pack_agent_context

        payload = {"task": "line\n" + chr(0x1F600), "evidence": ["discard this"], "earlier_audit": []}
        required = len(json.dumps(payload | {"evidence": []}, ensure_ascii=False))
        with self.assertRaises(AgentContextTooLarge) as refusal:
            pack_agent_context(payload, max_bytes=1024, max_text_chars=required - 1)
        self.assertEqual(refusal.exception.required_chars, required)
        self.assertEqual(refusal.exception.limit_chars, required - 1)
        self.assertNotIn(payload["task"], str(refusal.exception))

    def test_versioned_compact_builder_fits_without_changing_unicode_or_constraints(self):
        import json
        from research.agents.resource_allocation import AgentContextTooLarge, pack_agent_context

        payload = {"objective": "Estimate " + chr(0x3bc), "criteria": ["MAE", "no web"], "features": ["b", "a"]}
        compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        size = len(compact.encode("utf-8"))
        seen = []

        def measure(text):
            seen.append(text)
            return len(text.encode("utf-8"))

        result = pack_agent_context(payload, max_bytes=size, compact_json=True, measure_bytes=measure)
        self.assertEqual(seen, [compact])
        self.assertEqual(json.loads(seen[0]), result)
        self.assertEqual(result, payload)
        with self.assertRaises(AgentContextTooLarge):
            pack_agent_context(payload, max_bytes=size - 1, compact_json=True)
        with self.assertRaises(AgentContextTooLarge):
            pack_agent_context(payload, max_bytes=size)

    def test_compact_builder_obeys_full_gateway_envelope_limit(self):
        import json
        from research.agents.resource_allocation import AgentContextTooLarge, pack_agent_context
        from research.intelligence.gateway import GatewayRequest, ModelGateway
        from research.orchestration.objective_research import WorkspaceSpecialistResult

        gateway = ModelGateway({"qa": object()}, None, {"qa": object()})

        def measure(text):
            request = GatewayRequest("specialist", structured_input=text,
                                     structured_contract=WorkspaceSpecialistResult, max_output_tokens=256)
            return gateway.operation_context_bytes("qa", request)

        payload = {"objective": chr(0x1f600), "criteria": ["MAE", "no web"]}
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        cap = measure(text)
        self.assertGreater(cap, len(text.encode("utf-8")))
        self.assertEqual(pack_agent_context(payload, max_bytes=cap, compact_json=True, measure_bytes=measure), payload)
        with self.assertRaises(AgentContextTooLarge):
            pack_agent_context(payload, max_bytes=cap - 1, compact_json=True, measure_bytes=measure)
