interface TaskFailureHintInput {
  entryName: string;
  taskLabel: string;
}

export function buildTaskFailureHint({ entryName }: TaskFailureHintInput): string | null {
  switch (entryName) {
    case '__MXU_PRETASK__start_game':
      return '启动游戏失败：请检查游戏可执行文件或启动器路径配置是否正确，或先手动启动《星布谷地》进入主界面后再运行任务。';
    case 'daily_routine':
      return '一条龙执行中断：请确认游戏窗口处于可识别状态（建议使用 16:9 窗口或无边框全屏，关闭 HDR/滤镜，并核对手机键位）。';
    case 'crop_market_check':
      return '格连菜市任务未完成：请确认已解锁格连菜市并配置正确的地图键与交互键。';
    case 'galactic_bazaar_daily':
      return '星空街市日常未完成：请确认地图已解锁星空街市且处于可传送状态。';
    case 'fishing_spot':
      return '定点自动钓鱼已中断：请面向水面站定、手持鱼竿并确保背包留有空位。';
    default:
      return null;
  }
}
