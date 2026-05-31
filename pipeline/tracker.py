"""
Visitor session tracking (proto).

When real clips arrive, this module maps per-frame track IDs to visitor_id:
- ENTRY assigns new VIS_* token
- EXIT closes session
- Re-ID links REENTRY to same visitor_id (not a second ENTRY)

Design: explicit state machine — easy to explain in follow-up interviews.
"""

from dataclasses import dataclass, field
from enum import Enum


class TrackState(str, Enum):
    OUTSIDE = "OUTSIDE"
    INSIDE = "INSIDE"


@dataclass
class VisitorSession:
    visitor_id: str
    state: TrackState = TrackState.OUTSIDE
    session_seq: int = 0
    exited_once: bool = False


class SessionTracker:
    def __init__(self) -> None:
        self._track_to_visitor: dict[int, str] = {}
        self._sessions: dict[str, VisitorSession] = {}
        self._counter = 0

    def _new_visitor_id(self) -> str:
        self._counter += 1
        return f"VIS_{self._counter:06d}"

    def on_entry(self, track_id: int) -> tuple[str, str]:
        """Returns (visitor_id, event_type) — ENTRY or REENTRY."""
        if track_id in self._track_to_visitor:
            vid = self._track_to_visitor[track_id]
            session = self._sessions[vid]
            if session.exited_once:
                session.state = TrackState.INSIDE
                session.session_seq += 1
                return vid, "REENTRY"
            return vid, "ENTRY"

        vid = self._new_visitor_id()
        self._track_to_visitor[track_id] = vid
        self._sessions[vid] = VisitorSession(visitor_id=vid, state=TrackState.INSIDE)
        self._sessions[vid].session_seq = 1
        return vid, "ENTRY"

    def on_exit(self, track_id: int) -> str | None:
        vid = self._track_to_visitor.get(track_id)
        if not vid:
            return None
        session = self._sessions[vid]
        session.state = TrackState.OUTSIDE
        session.exited_once = True
        session.session_seq += 1
        return vid

    def next_seq(self, visitor_id: str) -> int:
        s = self._sessions[visitor_id]
        s.session_seq += 1
        return s.session_seq
