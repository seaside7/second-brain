"""Workout & Fitness Tracking module (personal workspace).

Deterministic, rule-based logic only: no AI calls anywhere in this package.

Modules
-------
catalog      default exercises, templates, baseline scan and targets
db           SQLite connection, schema and first-run seed
schedule     rolling rotation, auto-skip, recovery checks, projections
progression  double-progression suggestions
service      workout / set / template / scan / settings operations
stats        dashboard aggregates (consistency, strength, body composition)
report       downloadable A4 PDF report
"""
