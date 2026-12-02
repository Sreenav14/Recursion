"""Run the M4 knowledge worker process (ingestion job loop + findings outbox)."""

from research.knowledge.worker import main

if __name__ == "__main__":
    main()
