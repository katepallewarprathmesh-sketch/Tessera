"""Tessera Genesis: a typed architecture description that turns into real hardware.

The package is small on purpose. `schema` is the only door to RTL, `emit` is the only
writer of RTL, `mutations` is the only source of changes, and `lab` is the only source of
numbers. Nothing in here predicts; everything measures. See internal/GENESIS_PLAN.md.
"""
