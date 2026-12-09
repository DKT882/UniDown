"""Safe task-scoped temporary file cleanup and unused cache management."""

import shutil
from pathlib import Path

from universal_downloader.core.config import ConfigManager
from universal_downloader.database.repositories import DownloadRepository
from universal_downloader.models.download import DownloadTask
from universal_downloader.utils.file_utils import ensure_within_directory
from universal_downloader.utils.logging import get_logger

logger = get_logger("services.cleanup")


class CleanupService:
    """Deletes temporary chunks/conversion files safely without touching completed files."""

    def __init__(self, repo: DownloadRepository, config: ConfigManager) -> None:
        self._repo = repo
        self._config = config

    def cleanup_task_temp(self, task: DownloadTask) -> None:
        """Delete only the task's dedicated temporary directory and chunk records."""
        self._repo.delete_chunks(task.id)
        temp_root = Path(self._config.settings.temp_dir).resolve()
        task_temp = Path(task.temp_dir).resolve()

        if not task_temp.exists():
            return

        try:
            # Verify task_temp is strictly a subdirectory inside temp_root before rmtree
            if task_temp != temp_root:
                ensure_within_directory(temp_root, task_temp)
            else:
                logger.warning("Refusing to delete root temp_dir for task %s", task.id)
                return
        except Exception as exc:
            logger.warning("Skipped unsafe temp cleanup for task %s: %s", task.id, exc)
            return

        shutil.rmtree(task_temp, ignore_errors=True)
        logger.debug("Cleaned temporary workspace for task %s", task.id)

    def clear_unused_cache(self) -> int:
        """Remove orphaned task temp folders that no longer correspond to active/paused tasks."""
        temp_root = Path(self._config.settings.temp_dir).resolve()
        if not temp_root.exists():
            return 0

        active_temp_dirs = {
            Path(t.temp_dir).resolve()
            for t in self._repo.list_tasks()
            if t.status.value not in {"COMPLETED", "CANCELLED"}
        }

        removed = 0
        for child in temp_root.iterdir():
            if not child.is_dir():
                continue
            resolved = child.resolve()
            if resolved not in active_temp_dirs:
                shutil.rmtree(resolved, ignore_errors=True)
                removed += 1
        logger.info("Cleared %d unused temporary cache folders.", removed)
        return removed
