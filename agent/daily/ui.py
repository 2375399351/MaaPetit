from __future__ import annotations

from pathlib import Path


class GameUI:
    def __init__(self, runtime, resource_dir: Path | None = None):
        self.runtime = runtime
        self.resource_dir = resource_dir

    def is_main_hud(self) -> bool:
        detail = self.runtime.context.run_recognition("MaaPetit_MainDetected", self.runtime.capture())
        return bool(detail and detail.hit)
