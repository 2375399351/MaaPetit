from pathlib import Path
import sys

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

agent_dir = Path(__file__).resolve().parent
project_dir = agent_dir.parent
for candidate in (str(project_dir), str(agent_dir)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from maa.agent.agent_server import AgentServer
from maa.toolkit import Toolkit

import agent.action.daily_config
import agent.action.daily_tasks
import agent.action.fishing
import agent.action.game_key
import agent.action.start_game
import agent.recognition.ui_template


def main():
    Toolkit.init_option(str(project_dir))
    if len(sys.argv) < 2:
        print("Usage: python main.py <socket_id>")
        print("socket_id is provided by AgentIdentifier.")
        sys.exit(1)
    socket_id = sys.argv[-1]
    AgentServer.start_up(socket_id)
    AgentServer.join()
    AgentServer.shut_down()


if __name__ == "__main__":
    main()
