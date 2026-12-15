"""Stage machine. Only the next stage in the list is ever allowed."""
from datetime import datetime, timezone

STAGES = ("INIT", "TICKETS_LOADED", "INPUT_VALIDATED", "PREPROCESSING_COMPLETE",
          "RULES_APPLIED", "LLM_TRIAGE_COMPLETE", "DEDUP_CHECK_COMPLETE",
          "RESPONSE_GENERATION_COMPLETE", "VALIDATION_COMPLETE", "RESULTS_FINALISED")


class StageError(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class StageMachine:
    def __init__(self, on_change=None):
        self._on_change = on_change or (lambda history: None)
        self.history = [{"stage": "INIT", "at": now()}]
        self._on_change(self.history)

    @property
    def current(self):
        return self.history[-1]["stage"]

    def advance(self, stage):
        position = STAGES.index(self.current)
        expected = STAGES[position + 1] if position + 1 < len(STAGES) else None
        if stage != expected:
            raise StageError(f"Illegal transition {self.current} -> {stage}, expected {expected}")
        self.history.append({"stage": stage, "at": now()})
        self._on_change(self.history)

    def require(self, stage):
        """Guard: the caller may only run when exactly this stage has just completed."""
        if self.current != stage:
            raise StageError(f"This step needs stage {stage}, but the pipeline is at {self.current}")
