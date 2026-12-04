from __future__ import annotations

from maa.custom_action import CustomAction
from client_config import parse_custom_param
from daily.runtime import Executors
from registration import agent_action
from task_control import task_time as time


@agent_action("maapetit.start_game", stop_on_failure=True)
class StartGameAction(CustomAction):
    def __init__(self):
        super().__init__()
        self.elapsed_seconds = 0.0
        self.restart_requested = False

    def run(self, context, argv):
        started = time.monotonic()
        self.elapsed_seconds = 0.0
        self.restart_requested = False
        runtime = Executors(context, allow_background=True)
        options = parse_custom_param(argv.custom_action_param)
        timeout = int(options.get("timeout", 900))
        runtime.log(f"正在检测《星布谷地》窗口状态（超时上限 {timeout} 秒）……")
        deadline = time.monotonic() + max(30, min(timeout, 900))
        try:
            while time.monotonic() < deadline and not runtime.stopped:
                try:
                    frame = runtime.capture()
                    if frame is not None:
                        runtime.log("已成功获取《星布谷地》1280×720 基准画面。")
                        return True
                except Exception:
                    pass
                time.sleep(2.0)
            runtime.log("等待《星布谷地》画面超时，请确认游戏窗口已打开且保持 16:9 比例。")
            context.tasker.post_stop()
            return False
        finally:
            self.elapsed_seconds = max(0.0, time.monotonic() - started)
