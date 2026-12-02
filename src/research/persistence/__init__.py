"""Adapters for durable research records.

protocols.py states the repository contracts (the SQL semantics of
migrations 0001-0007); the modules beside it are the PostgreSQL
implementations (jobs.py and tasks.py). In-memory implementations elsewhere in the tree are test
doubles behind the same protocols, kept honest by the parity suite in
tests/integration/test_store_parity.py.
"""
