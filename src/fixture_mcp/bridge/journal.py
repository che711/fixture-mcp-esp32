"""Run journal: one JSON line per event, enough to replay the run without an LLM."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

JOURNAL_FORMAT = 1


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Journal:
    """Appends records to `path` (JSONL) and keeps them in memory for tests."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.records: list[dict[str, Any]] = []
        self._fh: IO[str] | None = None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = self.path.open("a", encoding="utf-8")

    @classmethod
    def in_dir(cls, directory: str | Path, run_id: str) -> Journal:
        return cls(Path(directory) / f"{run_id}.jsonl")

    def write(self, record: dict[str, Any]) -> dict[str, Any]:
        record = {"ts": _now_iso(), **record}
        self.records.append(record)
        if self._fh:
            self._fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            self._fh.flush()
        return record

    def run_start(self, **fields: Any) -> None:
        self.write({"type": "run_start", "format": JOURNAL_FORMAT, **fields})

    def call(
        self,
        *,
        seq: int,
        tool: str,
        source: str,
        params: Any,
        ok: bool,
        duration_ms: float,
        result: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
    ) -> None:
        record: dict[str, Any] = {
            "type": "call",
            "seq": seq,
            "source": source,
            "tool": tool,
            "params": params,
            "ok": ok,
            "duration_ms": round(duration_ms, 2),
        }
        record["result" if ok else "error"] = result if ok else error
        self.write(record)

    def event(self, name: str, **details: Any) -> None:
        self.write({"type": "event", "name": name, **details})

    def run_end(self, **fields: Any) -> None:
        self.write({"type": "run_end", **fields})

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

    @staticmethod
    def read(path: str | Path) -> list[dict[str, Any]]:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]
