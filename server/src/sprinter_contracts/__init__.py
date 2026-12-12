"""Data-file and API contracts, shared by the Python server and builders and the TypeScript app.

These pydantic models are the single source of truth for every data file the builders write
and every payload the API exchanges with the app. JSON Schema is generated from them, and
TypeScript types are generated from that schema (see ``make codegen``).
"""
