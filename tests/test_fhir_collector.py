"""Tests for the FHIR health probe.

We use ``httpx.MockTransport`` to fake the FHIR server. The collector itself
opens its own ``AsyncClient`` so we monkey-patch ``httpx.AsyncClient`` to
inject our mock transport for the duration of each test.
"""
from __future__ import annotations

import httpx
import pytest

from agent.collectors import fhir_health as fhir_module
from agent.collectors.fhir_health import FhirHealthCollector
from agent.config import AgentSettings


def _make_collector_with_transport(
    monkeypatch: pytest.MonkeyPatch,
    transport: httpx.MockTransport,
    settings: AgentSettings,
) -> FhirHealthCollector:
    real_async_client = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(fhir_module.httpx, "AsyncClient", patched)
    return FhirHealthCollector(settings)


@pytest.mark.asyncio
async def test_404_is_healthy(
    monkeypatch: pytest.MonkeyPatch, mock_settings: AgentSettings
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    collector = _make_collector_with_transport(monkeypatch, transport, mock_settings)
    metrics = await collector.safe_collect()
    assert collector.last_status == "ok"
    by_type = {m.metric_type: m for m in metrics}
    assert by_type["fhir_patient"].value == 1.0
    assert by_type["fhir_ips"].value == 1.0


@pytest.mark.asyncio
async def test_empty_bundle_is_healthy(
    monkeypatch: pytest.MonkeyPatch, mock_settings: AgentSettings
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/Patient" in str(request.url):
            return httpx.Response(
                200, json={"resourceType": "Bundle", "total": 0, "entry": []}
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    collector = _make_collector_with_transport(monkeypatch, transport, mock_settings)
    metrics = await collector.collect()
    by_type = {m.metric_type: m for m in metrics}
    assert by_type["fhir_patient"].value == 1.0
    assert by_type["fhir_ips"].value == 1.0


@pytest.mark.asyncio
async def test_non_empty_bundle_is_failure(
    monkeypatch: pytest.MonkeyPatch, mock_settings: AgentSettings
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/Patient" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "total": 1,
                    "entry": [{"resource": {"resourceType": "Patient", "id": "x"}}],
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    collector = _make_collector_with_transport(monkeypatch, transport, mock_settings)
    metrics = await collector.collect()
    by_type = {m.metric_type: m for m in metrics}
    # Real-looking data must be treated as a failure of the probe.
    assert by_type["fhir_patient"].value == 0.0
    assert by_type["fhir_ips"].value == 1.0


@pytest.mark.asyncio
async def test_timeout_is_failure(
    monkeypatch: pytest.MonkeyPatch, mock_settings: AgentSettings
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("simulated", request=request)

    transport = httpx.MockTransport(handler)
    collector = _make_collector_with_transport(monkeypatch, transport, mock_settings)
    metrics = await collector.collect()
    by_type = {m.metric_type: m for m in metrics}
    assert by_type["fhir_patient"].value == 0.0
    assert by_type["fhir_ips"].value == 0.0
    assert by_type["fhir_patient"].metadata.get("error")
