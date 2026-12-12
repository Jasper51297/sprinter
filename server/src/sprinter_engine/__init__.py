"""Sprinter's routing engine (Python, numpy, numba).

The engine does no I/O and never reads the clock or randomness (CLAUDE.md rule 6): the caller
loads the snapshot, station artefacts, delay model and overlay and passes them in. Its results
must match ``web/engine`` exactly while that engine is the parity reference; ``make
engine-parity`` checks this. docs/engine.md describes the whole engine.
"""

from .profiles import DEFAULT_PROFILES, PROFILE_ORDER
from .risk import create_risk_model
from .transfer import create_transfer_models

__all__ = ["DEFAULT_PROFILES", "PROFILE_ORDER", "create_risk_model", "create_transfer_models"]
