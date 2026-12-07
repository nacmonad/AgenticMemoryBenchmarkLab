"""Host-side hook for the oracle condition: injects oracle_text read-only into /memlab/memory/NOTES.md."""

from __future__ import annotations

import os

from membench.memsys import MemorySystem, MemorySystemError, SessionHookContext


class OracleMemorySystem(MemorySystem):
    def before_session(self, ctx: SessionHookContext) -> None:
        if ctx.oracle_text is None:
            raise MemorySystemError(
                f"scenario {ctx.scenario_id!r} has no oracle_text; cannot run 'oracle' condition"
            )
        target = ctx.memory_dir / "NOTES.md"
        if target.exists():
            os.chmod(target, 0o644)
        target.write_text(ctx.oracle_text, encoding="utf-8")
        os.chmod(target, 0o444)
