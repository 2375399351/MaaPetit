import { useEffect, useState } from 'react';
import clsx from 'clsx';
import {
  CheckCircle2,
  Circle,
  Clock,
  Fish,
  MessageSquareMore,
  RefreshCw,
  Square,
  Store,
  AlertCircle,
} from 'lucide-react';
import {
  cropMarketWindowInfo,
  nextDailyResetCountdown,
  petitDailyProgress,
  petitServerDayKey,
  useAccountStateStore,
} from '@/stores/accountStateStore';
import { useAppStore } from '@/stores/appStore';
import {
  explorationStatusLabels,
  setExplorationEnabled,
  useExplorationStore,
} from '@/services/explorationService';
import { startFishing, stopFishing, useFishingStore } from '@/services/fishingService';
import { isTauri } from '@/utils/paths';
import { SwitchTrack } from './ui/SwitchTrack';

export interface AccountStatusActionsProps {
  compact?: boolean;
}

const TRACKED_MODULES = [
  { id: 'vip_card', label: '月卡' },
  { id: 'activity_center', label: '签到' },
  { id: 'daily_shop', label: '免费券' },
  { id: 'scarecrow_farm', label: '稻草人' },
  { id: 'star_express', label: '星订单' },
  { id: 'crop_market', label: '菜市' },
  { id: 'galactic_bazaar', label: '街市' },
  { id: 'footprint_router', label: '足迹路由' },
  { id: 'little_corner', label: '小街角' },
  { id: 'letter_box', label: '飞件箱' },
  { id: 'lemi_footprints', label: '足迹领奖' },
] as const;

export function AccountStatusActions({ compact = false }: AccountStatusActionsProps) {
  const data = useAccountStateStore((state) => state.data);
  const loading = useAccountStateStore((state) => state.loading);
  const refresh = useAccountStateStore((state) => state.refresh);
  const fishingStatus = useFishingStore((state) => state.status);
  const rawDialogueHotkey = useAppStore((state) => state.hotkeys?.toggleDialogue || 'F9');
  const dialogueHotkey =
    rawDialogueHotkey === 'MouseX1'
      ? '侧键1'
      : rawDialogueHotkey === 'MouseX2'
        ? '侧键2'
        : rawDialogueHotkey === 'MouseMiddle'
          ? '中键'
          : rawDialogueHotkey;
  const { enabled: dialogueEnabled, status: dialogueStatus, error: dialogueError } = useExplorationStore();
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  const dayKey = petitServerDayKey(now);
  const resetCountdown = nextDailyResetCountdown(now);
  const market = cropMarketWindowInfo(now);
  const progress = petitDailyProgress(data, now);
  const doneCount = TRACKED_MODULES.filter((m) => progress[m.id]?.outcome === 'done').length;
  const fishingActive = fishingStatus !== 'idle';

  const handleToggleDialogue = (next: boolean) => {
    if (next) {
      useAppStore.getState().setExplorationFeature('AssistDialogue', true);
    }
    setExplorationEnabled(next);
  };

  const handleFishingClick = () => {
    if (fishingActive) {
      stopFishing();
    } else {
      void startFishing();
    }
  };

  if (compact) {
    return (
      <div className="flex items-center gap-1.5 px-1">
        <span
          className="inline-flex items-center gap-1 rounded-md border border-border bg-bg-secondary px-2 py-0.5 text-[11px] text-text-secondary tabular-nums"
          title={`游戏日 ${dayKey}（06:00 重置），距下次日切 ${resetCountdown}`}
        >
          <Clock className="h-3 w-3 text-accent" />
          今日 {doneCount}/{TRACKED_MODULES.length}
        </span>
        {isTauri() && (
          <>
            <button
              type="button"
              onClick={() => handleToggleDialogue(!dialogueEnabled)}
              className={clsx(
                'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors',
                dialogueEnabled
                  ? dialogueStatus === 'error'
                    ? 'border-warning/50 bg-warning/15 text-warning hover:bg-warning/25'
                    : 'border-accent/50 bg-accent/15 text-accent hover:bg-accent/25'
                  : 'border-border bg-bg-secondary text-text-primary hover:bg-bg-hover',
              )}
              title={
                dialogueError ||
                `常驻自动对话（${explorationStatusLabels[dialogueStatus]}）：出现推进图标自动继续，遇到选项自动暂停`
              }
            >
              <MessageSquareMore className="h-3 w-3" />
              {dialogueEnabled ? `自动对话·${explorationStatusLabels[dialogueStatus]}` : '自动对话'}
            </button>
            <button
              type="button"
              onClick={handleFishingClick}
              className={clsx(
                'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium transition-colors',
                fishingActive
                  ? 'border-warning/50 bg-warning/15 text-warning hover:bg-warning/25'
                  : 'border-border bg-bg-secondary text-text-primary hover:bg-bg-hover',
              )}
              title="使用当前位置自动抛竿钓鱼（MaaPetit_Fishing）"
            >
              {fishingActive ? <Square className="h-3 w-3" /> : <Fish className="h-3 w-3 text-accent" />}
              {fishingActive ? '停止钓鱼' : '钓鱼'}
            </button>
          </>
        )}
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-border bg-bg-secondary p-3 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="text-xs font-semibold text-text-primary">星布谷地 · 今日概览</span>
            <span className="rounded bg-accent/12 px-1.5 py-0.5 text-[10px] font-medium text-accent tabular-nums">
              {dayKey}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] text-text-secondary tabular-nums">
            06:00 日切倒计时 {resetCountdown} · 已完成 {doneCount}/{TRACKED_MODULES.length}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void refresh().catch(() => {})}
          disabled={loading}
          className="rounded-lg p-1.5 text-text-secondary hover:bg-bg-hover hover:text-text-primary transition-colors disabled:opacity-50"
          title="刷新今日执行进度"
        >
          <RefreshCw className={clsx('h-3.5 w-3.5', loading && 'animate-spin')} />
        </button>
      </div>

      <div className="flex items-center justify-between gap-2 rounded-lg border border-border/60 bg-bg-primary/60 px-2.5 py-1.5 text-[11px]">
        <span className="inline-flex items-center gap-1.5 text-text-secondary">
          <Store className="h-3.5 w-3.5 text-accent shrink-0" />
          <span>
            格连菜市：<strong className="font-medium text-text-primary">{market.label}</strong>
          </span>
        </span>
        <span className="text-text-muted tabular-nums">
          距 {market.nextLabel} {market.countdown}
        </span>
      </div>

      <div className="grid grid-cols-3 gap-1">
        {TRACKED_MODULES.map((mod) => {
          const item = progress[mod.id];
          const status = item?.outcome;
          const isDone = status === 'done';
          const isFailed = status === 'failed';
          return (
            <div
              key={mod.id}
              title={item?.summary ? `${mod.label}：${item.summary}` : `${mod.label}：今日尚未执行`}
              className={clsx(
                'flex items-center gap-1 rounded-md border px-1.5 py-1 text-[11px] truncate',
                isDone
                  ? 'border-accent/40 bg-accent/10 text-text-primary'
                  : isFailed
                    ? 'border-warning/40 bg-warning/10 text-warning'
                    : 'border-border/50 bg-bg-primary/40 text-text-muted',
              )}
            >
              {isDone ? (
                <CheckCircle2 className="h-3 w-3 shrink-0 text-accent" />
              ) : isFailed ? (
                <AlertCircle className="h-3 w-3 shrink-0 text-warning" />
              ) : (
                <Circle className="h-3 w-3 shrink-0 opacity-50" />
              )}
              <span className="truncate">{mod.label}</span>
            </div>
          );
        })}
      </div>

      {isTauri() && (
        <div className="space-y-1.5">
          <label
            className={clsx(
              'flex cursor-pointer items-center justify-between gap-2 rounded-lg border px-2.5 py-2 transition-colors',
              dialogueEnabled
                ? dialogueStatus === 'error'
                  ? 'border-warning/50 bg-warning/10'
                  : 'border-accent/40 bg-accent/10'
                : 'border-border bg-bg-primary hover:bg-bg-hover/60',
            )}
            title={
              dialogueError ||
              '常驻检测对白推进图标自动按推进键，遇到对话选项自动暂停，日常或钓鱼运行时自动让出窗口'
            }
          >
            <div className="min-w-0 flex items-center gap-2">
              <MessageSquareMore
                className={clsx(
                  'h-4 w-4 shrink-0',
                  dialogueEnabled
                    ? dialogueStatus === 'error'
                      ? 'text-warning'
                      : 'text-accent'
                    : 'text-text-secondary',
                )}
              />
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs font-medium text-text-primary">常驻自动对话</span>
                  <span className="rounded bg-bg-tertiary px-1 py-0.5 text-[10px] font-mono text-text-secondary">
                    {dialogueHotkey}
                  </span>
                  <span
                    className={clsx(
                      'rounded px-1.5 py-0.5 text-[10px] font-medium',
                      dialogueStatus === 'running'
                        ? 'bg-accent/15 text-accent'
                        : dialogueStatus === 'error'
                          ? 'bg-warning/15 text-warning'
                          : 'bg-bg-secondary text-text-muted',
                    )}
                  >
                    {explorationStatusLabels[dialogueStatus]}
                  </span>
                </div>
                <p className="truncate text-[10px] text-text-muted">
                  {dialogueError || '对白中自动按 F 加速推进，选项分支自动暂停'}
                </p>
              </div>
            </div>
            <input
              type="checkbox"
              role="switch"
              className="peer sr-only"
              checked={dialogueEnabled}
              onChange={(event) => handleToggleDialogue(event.target.checked)}
            />
            <SwitchTrack checked={dialogueEnabled} />
          </label>

          <button
            type="button"
            onClick={handleFishingClick}
            className={clsx(
              'w-full flex items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors',
              fishingActive
                ? 'border-warning/50 bg-warning/15 text-warning hover:bg-warning/25'
                : 'border-border bg-bg-primary text-text-primary hover:bg-bg-hover',
            )}
          >
            {fishingActive ? (
              <>
                <Square className="h-3.5 w-3.5" />
                {fishingStatus === 'stopping' ? '正在停止钓鱼…' : '停止当前位置钓鱼'}
              </>
            ) : (
              <>
                <Fish className="h-3.5 w-3.5 text-accent" />
                当前位置自动钓鱼
              </>
            )}
          </button>
        </div>
      )}
    </div>
  );
}
