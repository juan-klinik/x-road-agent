"""Collector implementations.

Each collector is a small async unit that produces a list of ``Metric``
objects. Failures are isolated by ``BaseCollector.safe_collect``.
"""
