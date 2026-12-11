"""Boundary contracts shared between the Python server/builders and the TypeScript engine.

These pydantic models are the single source of truth for every artefact or API payload that
crosses the Python <-> TypeScript boundary. JSON Schema is generated from them, and TypeScript
types are generated from that schema (see ``make codegen``).
"""
