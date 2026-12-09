"""Explicit 12-state download state machine with transition validation."""

from universal_downloader.core.constants import DownloadStatus
from universal_downloader.core.exceptions import InvalidStateTransitionError

VALID_TRANSITIONS: dict[DownloadStatus, frozenset[DownloadStatus]] = {
    DownloadStatus.QUEUED: frozenset(
        {
            DownloadStatus.ANALYZING,
            DownloadStatus.DOWNLOADING,
            DownloadStatus.PAUSED,
            DownloadStatus.WAITING_FOR_NETWORK,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }
    ),
    DownloadStatus.ANALYZING: frozenset(
        {
            DownloadStatus.DOWNLOADING,
            DownloadStatus.PAUSED,
            DownloadStatus.WAITING_FOR_NETWORK,
            DownloadStatus.RETRYING,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }
    ),
    DownloadStatus.DOWNLOADING: frozenset(
        {
            DownloadStatus.PAUSED,
            DownloadStatus.WAITING_FOR_NETWORK,
            DownloadStatus.RETRYING,
            DownloadStatus.MERGING,
            DownloadStatus.CONVERTING,
            DownloadStatus.VERIFYING,
            DownloadStatus.COMPLETED,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }
    ),
    DownloadStatus.PAUSED: frozenset(
        {
            DownloadStatus.QUEUED,
            DownloadStatus.DOWNLOADING,
            DownloadStatus.CANCELLED,
        }
    ),
    DownloadStatus.WAITING_FOR_NETWORK: frozenset(
        {
            DownloadStatus.QUEUED,
            DownloadStatus.DOWNLOADING,
            DownloadStatus.RETRYING,
            DownloadStatus.PAUSED,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }
    ),
    DownloadStatus.RETRYING: frozenset(
        {
            DownloadStatus.ANALYZING,
            DownloadStatus.DOWNLOADING,
            DownloadStatus.WAITING_FOR_NETWORK,
            DownloadStatus.PAUSED,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }
    ),
    DownloadStatus.MERGING: frozenset(
        {
            DownloadStatus.CONVERTING,
            DownloadStatus.VERIFYING,
            DownloadStatus.COMPLETED,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }
    ),
    DownloadStatus.CONVERTING: frozenset(
        {
            DownloadStatus.VERIFYING,
            DownloadStatus.COMPLETED,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }
    ),
    DownloadStatus.VERIFYING: frozenset(
        {
            DownloadStatus.COMPLETED,
            DownloadStatus.CANCELLED,
            DownloadStatus.FAILED,
        }
    ),
    DownloadStatus.COMPLETED: frozenset(),
    DownloadStatus.CANCELLED: frozenset(),  # Strictly terminal; cannot restart
    DownloadStatus.FAILED: frozenset(
        {
            DownloadStatus.QUEUED,
            DownloadStatus.CANCELLED,
        }
    ),
}


class DownloadStateMachine:
    """Validates transitions between download task states."""

    @staticmethod
    def can_transition(current: DownloadStatus, target: DownloadStatus) -> bool:
        if current == target:
            return True
        return target in VALID_TRANSITIONS.get(current, frozenset())

    @staticmethod
    def assert_transition(current: DownloadStatus, target: DownloadStatus) -> DownloadStatus:
        if current == target:
            return target
        if not DownloadStateMachine.can_transition(current, target):
            raise InvalidStateTransitionError(
                f"Cannot transition download from {current.value} to {target.value}.",
                details=f"Invalid transition: {current.value} -> {target.value}",
            )
        return target

