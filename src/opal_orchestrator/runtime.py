"""Runtime inspection: probe recorded processes and prune stale records."""

from __future__ import annotations

from opal_orchestrator.process import Probe, probe_process
from opal_orchestrator.state import RuntimeRecord, State, save_state


def probe_record(record) -> Probe:
    return probe_process(record.pid, record.create_time)


def refresh(state: State) -> dict[str, tuple[Probe, RuntimeRecord]]:
    """Probe every recorded service; prune NOT_RUNNING/MISMATCH records.

    Callers hold the opal lock when mutation is possible. Returns
    ``name -> (probe, record)`` for every service that had a record,
    including pruned ones so callers can still report what they saw.
    UNKNOWN records are kept: we may be able to verify them later, and we
    never want to forget a process we might own.
    """
    results: dict[str, tuple[Probe, RuntimeRecord]] = {}
    stale: list[str] = []
    for name, record in state.records.items():
        result = probe_record(record)
        results[name] = (result, record)
        if result in (Probe.NOT_RUNNING, Probe.MISMATCH):
            stale.append(name)
    if stale:
        for name in stale:
            state.records.pop(name, None)
        save_state(state)
    return results
