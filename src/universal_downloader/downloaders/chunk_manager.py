"""Multi-connection byte-range chunk planning, validation, and streaming merge."""

from pathlib import Path

from universal_downloader.core.constants import STREAM_CHUNK_SIZE_BYTES
from universal_downloader.core.exceptions import FileIntegrityError
from universal_downloader.models.download import ChunkRecord


class ChunkManager:
    """Manages splitting files into non-overlapping chunks and merging part files."""

    @staticmethod
    def plan_chunks(
        task_id: str,
        total_bytes: int,
        num_chunks: int,
        temp_dir: Path,
    ) -> list[ChunkRecord]:
        if total_bytes <= 0:
            raise ValueError("total_bytes must be positive for chunk planning.")
        count = max(1, min(num_chunks, total_bytes))
        base_size, remainder = divmod(total_bytes, count)
        chunks: list[ChunkRecord] = []
        offset = 0

        for idx in range(count):
            span = base_size + (1 if idx < remainder else 0)
            start = offset
            end = offset + span - 1
            part_path = temp_dir / f"chunk_{idx:03d}.part"
            chunks.append(
                ChunkRecord(
                    task_id=task_id,
                    chunk_index=idx,
                    start_byte=start,
                    end_byte=end,
                    downloaded_bytes=0,
                    part_path=str(part_path),
                    status="pending",
                )
            )
            offset = end + 1

        return chunks

    @staticmethod
    def validate_existing_chunks(
        chunks: list[ChunkRecord],
        expected_total_bytes: int,
    ) -> tuple[list[ChunkRecord], bool]:
        """Verify existing .part files against chunk byte bounds.

        Returns (repaired_chunks, is_compatible).
        If total byte span doesn't match expected_total_bytes or a chunk exceeded its range,
        returns is_compatible=False so the caller can restart cleanly without corruption.
        """
        if not chunks:
            return [], False

        covered = sum(c.total_bytes for c in chunks)
        if covered != expected_total_bytes:
            return [], False

        validated: list[ChunkRecord] = []
        for chunk in sorted(chunks, key=lambda c: c.chunk_index):
            part = Path(chunk.part_path)
            if not part.exists():
                validated.append(
                    chunk.model_copy(update={"downloaded_bytes": 0, "status": "pending"})
                )
                continue

            actual_size = part.stat().st_size
            if actual_size > chunk.total_bytes:
                # Part file is corrupted or oversized; reset this chunk safely
                part.unlink(missing_ok=True)
                validated.append(
                    chunk.model_copy(update={"downloaded_bytes": 0, "status": "pending"})
                )
                continue

            status = "completed" if actual_size == chunk.total_bytes else "pending"
            validated.append(
                chunk.model_copy(update={"downloaded_bytes": actual_size, "status": status})
            )

        return validated, True

    @staticmethod
    def merge_chunks(
        chunks: list[ChunkRecord],
        output_path: Path,
        expected_total_bytes: int | None = None,
    ) -> Path:
        """Stream all completed chunk files in index order into output_path."""
        ordered = sorted(chunks, key=lambda c: c.chunk_index)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        written = 0

        with output_path.open("wb") as out_fh:
            for chunk in ordered:
                part = Path(chunk.part_path)
                if not part.exists():
                    raise FileIntegrityError(
                        f"Missing partial chunk {chunk.chunk_index} during merge.",
                        details=f"Expected {part}",
                    )
                part_size = part.stat().st_size
                if part_size != chunk.total_bytes:
                    raise FileIntegrityError(
                        f"Partial chunk {chunk.chunk_index} size mismatch "
                        f"({part_size} != {chunk.total_bytes}).",
                        details=f"part={part}, expected={chunk.total_bytes}, actual={part_size}",
                    )
                with part.open("rb") as in_fh:
                    while True:
                        buf = in_fh.read(STREAM_CHUNK_SIZE_BYTES)
                        if not buf:
                            break
                        out_fh.write(buf)
                        written += len(buf)

        if expected_total_bytes is not None and written != expected_total_bytes:
            output_path.unlink(missing_ok=True)
            raise FileIntegrityError(
                f"Merged file size mismatch ({written} != {expected_total_bytes}).",
                details=f"output={output_path}",
            )

        return output_path

