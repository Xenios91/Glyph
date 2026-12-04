"""Shared type annotations for FastAPI endpoints."""

from enum import StrEnum
from typing import Annotated

from pydantic import StringConstraints

# Accept header value used to detect HTML browser requests (vs. API/JSON clients).
ACCEPT_TYPE: str = "text/html"


class TaskType(StrEnum):
    """Types of analysis tasks that can be performed on a binary.

    Note: behavioral scans are intentionally synchronous (executed inline by the
    behavioral-scans endpoint) and therefore have no ``TaskType`` member and no
    background runner in ``task_runners.py``.
    """

    CODE_REUSE = "code_reuse"
    DANGEROUS_FUNCTIONS = "dangerous_functions"
    ML_TRAINING = "ml_training"
    ML_PREDICTION = "ml_prediction"
    SIMILARITY_COMPUTATION = "similarity_computation"


ModelName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]

FunctionName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]

TaskName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]

TaskUUID = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]

BinaryName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]

MLClassType = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]

StatusMessage = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
