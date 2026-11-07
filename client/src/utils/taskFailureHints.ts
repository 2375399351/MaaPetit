interface TaskFailureHintInput {
  entryName: string;
  taskLabel: string;
}

export function buildTaskFailureHint({ entryName }: TaskFailureHintInput): string | null {
  switch (entryName) {
    case '__MXU_PRETASK__start_game':
      return '启动游戏失败：请检查游戏可执行文件或启动器路径配置是否正确，或先手动启动《星布谷地》进入主界面后再运行任务。';
    case 'daily_routine':
      return '一条龙执行中断：请确认游戏窗口处于可识别状态（建议使用 16:9 窗口或无边框全屏，且未开启 HDR 或滤镜覆盖层）。';
    default:
      return null;
  }
}
