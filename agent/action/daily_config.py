from __future__ import annotations

from maa.custom_action import CustomAction
from client_config import parse_custom_param
from message_log import write_message
from registration import agent_action


@agent_action("LogMessageAction")
class LogMessageAction(CustomAction):
    def run(self, context, argv):
        params = parse_custom_param(argv.custom_action_param)
        msg = str(params.get("message") or "MaaPetit ready")
        write_message(msg, msg)
        return CustomAction.RunResult(success=True)
