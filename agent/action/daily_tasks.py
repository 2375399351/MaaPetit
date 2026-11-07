from __future__ import annotations

from maa.custom_action import CustomAction
from client_config import parse_custom_param
from daily.runtime import Executors
from registration import agent_action


@agent_action("DailyRoutineAction", stop_on_failure=True)
class DailyRoutineAction(CustomAction):
    def run(self, context, argv):
        runtime = Executors(context)
        params = parse_custom_param(argv.custom_action_param)
        check_main_ui = bool(params.get("check_main_ui", True))
        runtime.log("开始执行《星布谷地》日常一条龙框架流程……")
        frame = runtime.capture()
        if check_main_ui and frame is not None:
            if runtime.ui.is_main_hud():
                runtime.log("已识别到游戏主界面 HUD。")
            else:
                runtime.log("已连接游戏画面（当前为基础框架，主界面具体模板待后续接入）。")
        runtime.log("《星布谷地》日常一条龙基础框架检查完成。")
        return True
