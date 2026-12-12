"""The learning loop's fit: your logged outcomes → a ``CalibrationState`` for the engine.

``fit_calibration(records, now, interpreter, learn_from=...)`` interprets every outcome
(``observe.py``), fits your speed factors and per-pair corrections (``fit.py``) and returns them
with what they rest on. ``pair_history`` summarises your outcomes per platform pair
(``history.py``). Everything here is pure: the caller passes the records, the current time and a
``TransferInterpreter`` over the timetable; nothing reads a clock or a file.
"""

from .fit import (
    ALPHA_MAX,
    ALPHA_MIN,
    BETA_MAX_S,
    BETA_MIN_S,
    PRIOR_OUTCOMES,
    CalibrationFit,
    PairEstimate,
    SpeedEstimate,
    fit_calibration,
)
from .history import PairHistory, pair_history
from .observe import (
    Excluded,
    Exclusion,
    ModelParts,
    Observation,
    TransferInterpreter,
    observe,
)

__all__ = [
    "ALPHA_MAX",
    "ALPHA_MIN",
    "BETA_MAX_S",
    "BETA_MIN_S",
    "PRIOR_OUTCOMES",
    "CalibrationFit",
    "Excluded",
    "Exclusion",
    "ModelParts",
    "Observation",
    "PairEstimate",
    "PairHistory",
    "SpeedEstimate",
    "TransferInterpreter",
    "fit_calibration",
    "observe",
    "pair_history",
]
