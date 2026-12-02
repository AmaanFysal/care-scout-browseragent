"""Loop detection for the agent: the same action on the same page, repeated."""

import json
from collections import deque
from typing import Literal

Verdict = Literal["ok", "warn", "abort"]


class LoopDetector:
    """Flags an action that keeps repeating on the same page.

    The third repeat inside the window triggers a warning so the agent can try
    another route. The fifth ends the run.
    """

    def __init__(self, window: int = 10, warn_at: int = 3, abort_at: int = 5):
        self._recent: deque[str] = deque(maxlen=window)
        self.warn_at = warn_at
        self.abort_at = abort_at

    def check(self, url: str, action: str, action_input: dict) -> Verdict:
        signature = f"{url}|{action}|{json.dumps(action_input, sort_keys=True)}"
        self._recent.append(signature)
        count = self._recent.count(signature)
        if count >= self.abort_at:
            return "abort"
        if count >= self.warn_at:
            return "warn"
        return "ok"
