from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ErrorCode(str, Enum):
    INVALID_INPUT = "invalid_input"
    AUTHENTICATION_FAILED = "authentication_failed"
    SAFETY_CHECK_UNAVAILABLE = "safety_check_unavailable"
    RESOURCE_DIRECTORY_UNAVAILABLE = "resource_directory_unavailable"
    DELIVERY_FAILED = "delivery_failed"
    PERSISTENCE_FAILED = "persistence_failed"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True)
class ServiceError(Exception):
    code: ErrorCode
    retryable: bool = False

    def __str__(self) -> str:
        return self.code.value
