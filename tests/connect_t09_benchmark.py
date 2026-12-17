#!/usr/bin/env python3
"""Reproducible T09 loopback latency measurements (synthetic data only).

This is not a model benchmark: it measures the real HTTP service response for
``memory_bootstrap``.  Each tier uses a fresh process, private state and target.
"""
from __future__ import annotations

from contextlib import closing
import json
import math
import time

from test_connect_integration import (
    FakeWeKnoraServer,
    IntegrationBase,
    P1,
    build_markdown,
    service_request,
)


TIERS = (0, 30, 1000, 1001, 10001)
WARMUP = 10
SAMPLES = 100


def percentile(values, ratio):
    ordered = sorted(values)
    if not ordered:
        return None
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * ratio) - 1))
    return round(ordered[index], 3)


def call_bootstrap(port, token):
    started = time.perf_counter()
    response = service_request(
        port,
        "POST",
        "/memory-connect/mcp",
        token=token,
        payload={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "memory_bootstrap", "arguments": {}},
        },
    )
    elapsed = (time.perf_counter() - started) * 1000.0
    if response.status != 200 or not isinstance(response.data, dict):
        return elapsed, "http_%s" % response.status, "protocol"
    result = response.data.get("result")
    if not isinstance(result, dict):
        return elapsed, "jsonrpc_error", "protocol"
    content = result.get("structuredContent")
    if not isinstance(content, dict):
        return elapsed, "missing_content", "protocol"
    coverage = content.get("coverage") if isinstance(content.get("coverage"), dict) else {}
    status = str(content.get("status"))
    reason = ",".join(str(item) for item in coverage.get("reasons", [])) or "complete"
    return elapsed, status, reason


def seed_sqlite(config, count, *, include_p1=True):
    backend = config["backend_obj"]
    rows = []
    if include_p1:
        rows.append(("doc-p1", "preference", "global", "回复语言", P1))
    for index in range(max(0, count - 1)):
        rows.append((
            "bench-%05d" % index,
            "project",
            "global",
            "合成干扰项目 %05d" % index,
            "不进入候选的合成内容。",
        ))
    with closing(backend._connect()) as conn, conn:
        for doc_id, memory_type, scope, title, body in rows:
            stored_title, content = build_markdown(memory_type, scope, title, body)
            backend._insert_doc(conn, doc_id, stored_title, content)
        conn.execute("UPDATE docs SET updated_at=?", ("2026-12-01",))


def run_sqlite(case, count):
    config = case.prepare_sqlite_host(
        "bench-sqlite-%d" % count, docs=False
    )
    # Issue the grant against a small manifest, then add same-scope filler rows.
    # This keeps the over-limit tiers measurable as reads instead of preview failures.
    seed_sqlite(config, 1)
    started = time.perf_counter()
    host = case.start_host(config, enabled=True)
    startup_ms = (time.perf_counter() - started) * 1000.0
    connector, _adapter, _creds, _profile = case.connector(
        host.port,
        "onemem",
        profile_name="bench-profile-sqlite-%d" % count,
        source_name="bench-sqlite-%d" % count,
    )
    case.register(connector, host.console, "SQLite 基准 %d" % count)
    request = connector.request_grant("inst-bench", "Codex")
    case.approve_grant(connector, host.console, request, [P1], hours=24)
    token = connector._app_token("inst-bench")
    if count == 0:
        with closing(config["backend_obj"]._connect()) as conn, conn:
            conn.execute("DELETE FROM docs WHERE id='doc-p1'")
    elif count > 1:
        seed_sqlite(config, count, include_p1=False)
    cold_ms, cold_status, cold_reason = call_bootstrap(host.port, token)
    for _ in range(WARMUP):
        call_bootstrap(host.port, token)
    latencies = []
    outcomes = {}
    reasons = {}
    for _ in range(SAMPLES):
        elapsed, status, reason = call_bootstrap(host.port, token)
        latencies.append(elapsed)
        outcomes[status] = outcomes.get(status, 0) + 1
        reasons[reason] = reasons.get(reason, 0) + 1
    host.stop()
    return {
        "backend": "sqlite",
        "tier": count,
        "samples": SAMPLES,
        "warmup": WARMUP,
        "process_start_ms": round(startup_ms, 3),
        "cold_ms": round(cold_ms, 3),
        "cold_status": cold_status,
        "cold_reason": cold_reason,
        "p50_ms": percentile(latencies, 0.50),
        "p95_ms": percentile(latencies, 0.95),
        "outcomes": outcomes,
        "coverage_reasons": reasons,
    }


def run_weknora(case, count):
    fake = FakeWeKnoraServer()
    fake.add_doc("doc-p1", "preference", "global", "回复语言", P1)
    config = case.prepare_weknora_host(fake, name="bench-weknora-%d" % count)
    started = time.perf_counter()
    host = case.start_host(config, enabled=True)
    startup_ms = (time.perf_counter() - started) * 1000.0
    connector, _adapter, _creds, _profile = case.connector(
        host.port,
        "onemem",
        profile_name="bench-profile-weknora-%d" % count,
        source_name="bench-weknora-%d" % count,
    )
    case.register(connector, host.console, "WeKnora 基准 %d" % count)
    request = connector.request_grant("inst-bench", "Codex")
    case.approve_grant(connector, host.console, request, [P1], hours=24)
    token = connector._app_token("inst-bench")
    if count == 0:
        fake.docs.pop("doc-p1", None)
    else:
        for index in range(max(0, count - 1)):
            fake.add_doc(
                "bench-%05d" % index,
                "project",
                "global",
                "合成干扰项目 %05d" % index,
                "不进入候选的合成内容。",
            )
    cold_ms, cold_status, cold_reason = call_bootstrap(host.port, token)
    for _ in range(WARMUP):
        call_bootstrap(host.port, token)
    latencies = []
    outcomes = {}
    reasons = {}
    for _ in range(SAMPLES):
        elapsed, status, reason = call_bootstrap(host.port, token)
        latencies.append(elapsed)
        outcomes[status] = outcomes.get(status, 0) + 1
        reasons[reason] = reasons.get(reason, 0) + 1
    host.stop()
    fake.close()
    return {
        "backend": "simulated_weknora",
        "tier": count,
        "samples": SAMPLES,
        "warmup": WARMUP,
        "process_start_ms": round(startup_ms, 3),
        "cold_ms": round(cold_ms, 3),
        "cold_status": cold_status,
        "cold_reason": cold_reason,
        "p50_ms": percentile(latencies, 0.50),
        "p95_ms": percentile(latencies, 0.95),
        "outcomes": outcomes,
        "coverage_reasons": reasons,
    }


def main():
    case = IntegrationBase(methodName="runTest")
    case.setUp()
    results = []
    try:
        for count in TIERS:
            results.append(run_sqlite(case, count))
            results.append(run_weknora(case, count))
    finally:
        case.tearDown()
        case.doCleanups()
    print(json.dumps({
        "schema": "onemem-t09-loopback-benchmark-v1",
        "samples_per_tier": SAMPLES,
        "warmup_per_tier": WARMUP,
        "results": results,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
