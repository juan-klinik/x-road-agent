"""Agent entry point and main asyncio loop."""
from __future__ import annotations

import asyncio
import signal
import time
from typing import Iterable

from agent import __version__
from agent.buffer import MetricBuffer
from agent.collectors.base import BaseCollector
from agent.collectors.fhir_health import FhirHealthCollector
from agent.collectors.system import SystemCollector
from agent.collectors.xroad_certs import XRoadCertsCollector
from agent.collectors.xroad_config import XRoadConfigCollector
from agent.collectors.xroad_health import XRoadHealthCollector
from agent.collectors.xroad_opmon import XRoadOpmonCollector
from agent.config import AgentSettings
from agent.logging_setup import configure_logging, get_logger
from agent.models import HeartbeatPayload, Metric
from agent.sender import MetricSender
from agent.utils import now_utc

logger = get_logger(__name__)


def build_collectors(settings: AgentSettings) -> list[BaseCollector]:
    """Instantiate every collector. Order is informational only."""
    return [
        SystemCollector(),
        XRoadHealthCollector(settings),
        XRoadCertsCollector(settings),
        XRoadConfigCollector(settings),
        XRoadOpmonCollector(settings),
        FhirHealthCollector(settings),
    ]


async def run_collectors(
    collectors: Iterable[BaseCollector],
) -> list[Metric]:
    """Run all collectors concurrently. Failures are isolated per collector."""
    results = await asyncio.gather(
        *(c.safe_collect() for c in collectors),
        return_exceptions=False,  # safe_collect already swallows
    )
    metrics: list[Metric] = []
    for batch in results:
        metrics.extend(batch)
    return metrics


async def collect_loop(
    settings: AgentSettings,
    collectors: list[BaseCollector],
    sender: MetricSender,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        cycle_started = time.monotonic()
        try:
            # Always try to drain the buffer first.
            flushed = await sender.flush_buffer()
            if flushed:
                logger.info("buffer_flushed", count=flushed)

            metrics = await run_collectors(collectors)
            if metrics:
                await sender.send_metrics(metrics)
                logger.info(
                    "metrics_collected",
                    count=len(metrics),
                    statuses={c.name: c.last_status for c in collectors},
                )

            # Drain pending certificates from any collector that produced them.
            for collector in collectors:
                pending = getattr(collector, "pending_certificates", None)
                if pending:
                    await sender.send_certificates(pending)
                    collector.pending_certificates = []  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            logger.exception("collect_cycle_failed", error=str(exc))

        elapsed = time.monotonic() - cycle_started
        sleep_for = max(1.0, settings.collect_interval - elapsed)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=sleep_for)
        except asyncio.TimeoutError:
            continue


async def heartbeat_loop(
    settings: AgentSettings,
    collectors: list[BaseCollector],
    sender: MetricSender,
    started_monotonic: float,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        payload = HeartbeatPayload(
            clinic_code=settings.clinic_code,
            agent_version=__version__,
            uptime_seconds=time.monotonic() - started_monotonic,
            collectors_status={c.name: c.last_status for c in collectors},
            timestamp=now_utc(),
        )
        try:
            await sender.send_heartbeat(payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("heartbeat_failed", error=str(exc))

        try:
            await asyncio.wait_for(
                stop_event.wait(), timeout=settings.heartbeat_interval
            )
        except asyncio.TimeoutError:
            continue


def install_signal_handlers(stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()

    def _handler(signame: str) -> None:
        logger.info("signal_received", signal=signame)
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, _handler, sig.name)
        except NotImplementedError:
            # Windows / restricted environments — ignore.
            pass


async def main() -> int:
    settings = AgentSettings()
    configure_logging(settings.log_level, settings.clinic_code)
    logger.info(
        "agent_starting",
        version=__version__,
        backend_url=settings.backend_url,
        collect_interval=settings.collect_interval,
        heartbeat_interval=settings.heartbeat_interval,
    )

    buffer = MetricBuffer(
        db_path=settings.buffer_db_path,
        max_age_hours=settings.buffer_max_age_hours,
    )
    sender = MetricSender(settings, buffer)
    collectors = build_collectors(settings)

    stop_event = asyncio.Event()
    install_signal_handlers(stop_event)
    started = time.monotonic()

    collect_task = asyncio.create_task(
        collect_loop(settings, collectors, sender, stop_event), name="collect_loop"
    )
    heartbeat_task = asyncio.create_task(
        heartbeat_loop(settings, collectors, sender, started, stop_event),
        name="heartbeat_loop",
    )

    await stop_event.wait()
    logger.info("agent_stopping")

    for task in (collect_task, heartbeat_task):
        task.cancel()
    for task in (collect_task, heartbeat_task):
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass

    # Best-effort final flush so we don't lose the very last cycle.
    try:
        flushed = await asyncio.wait_for(sender.flush_buffer(), timeout=5.0)
        if flushed:
            logger.info("final_flush", count=flushed)
    except (asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001
        logger.warning("final_flush_failed", error=str(exc))

    await sender.close()
    buffer.close()
    logger.info("agent_stopped")
    return 0
