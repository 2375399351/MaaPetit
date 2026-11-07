from __future__ import annotations

from pathlib import Path
from diagnostics import FailureEvidence
from game_keys import GameKeys
from game_view import require_game_frame
from message_log import write_message
from task_control import active_session

ROOT = Path(__file__).resolve().parents[2]
RESOURCE = ROOT / "resource"


class Runtime:
    def __init__(self, context):
        self.context = context
        session = active_session()
        self.controller = session.controller if session else context.tasker.controller
        self.game_keys = GameKeys(context)
        self._evidence = FailureEvidence()
        from .ui import GameUI
        self.ui = GameUI(self, RESOURCE)

    @property
    def stopped(self) -> bool:
        return bool(self.context.tasker.stopping)

    def log(self, text: str, *, detail: bool = False, ui_text: str | None = None) -> None:
        stopped = self.stopped
        display = None if detail or stopped else (text if ui_text is None else ui_text)
        saved = write_message(text, display)
        if not stopped and (display or not saved):
            self.context.run_task(
                "MaaPetit_Daily_Message",
                {"MaaPetit_Daily_Message": {"focus": {"Node.Action.Starting": display if saved else text}}},
            )

    def capture(self):
        job = self.controller.post_screencap()
        job.wait()
        frame = self.controller.cached_image
        return require_game_frame(frame)

    def diagnostic(self, category: str, reason: str, image=None, details=None):
        return self._evidence.save(category, reason, image=image, details=details)


class Executors(Runtime):
    pass
