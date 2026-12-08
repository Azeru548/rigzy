"""Ingestion jobs. M2 provides ``discover``; later milestones add resolve/observe.

The package is deliberately thin: a job owns its rules, the source client owns transport.
"""

from backend.jobs.discover import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_PARTIAL,
    DEFAULT_PAGES,
    DiscoveryOptions,
    DiscoveryResult,
    make_run_id,
    run_discovery,
)

__all__ = [
    "EXIT_FAILED",
    "EXIT_OK",
    "EXIT_PARTIAL",
    "DEFAULT_PAGES",
    "DiscoveryOptions",
    "DiscoveryResult",
    "make_run_id",
    "run_discovery",
]
