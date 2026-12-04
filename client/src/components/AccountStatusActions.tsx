import { useEffect, useState } from 'react';
import clsx from 'clsx';
import {
  Clock,
  MessageSquareMore,
  Store,
} from 'lucide-react';
import {
  cropMarketWindowInfo,
  nextDailyResetCountdown,
  petitServerDayKey,
} from '@/stores/accountStateStore';
import { useAppStore } from '@/stores/appStore';
import {
  explorationStatusLabels,
  setExplorationEnabled,
  useExplorationStore,
} from '@/services/explorationService';
import { isTauri } from '@/utils/paths';
import { SwitchTrack } from './ui/SwitchTrack';

export interface AccountStatusActionsProps {
  compact?: boolean;
}

export function AccountStatusActions({ compact = false }: AccountStatusActionsProps) {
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

  const handleToggleDialogue = (next: boolean) => {
    if (next) {
      useAppStore.getState().setExplorationFeature('AssistDialogue', true);
    }
    setExplorationEnabled(next);
  };

  if (compact) {
    return (
      <div className="flex items-center gap-1.5 px-1">
        <span
          className="inline-flex items-center gap-1 rounded-md border border-border bg-bg-secondary px-2 py-0.5 text-[11px] text-text-secondary tabular-nums"
          title={`游戏日 ${dayKey}（06:00 重置），距下次日切 ${resetCountdown}`}
        >
          <Clock className="h-3 w-3 text-accent" />
          日切 {resetCountdown}
        </span>
        {isTauri() && (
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
              `常驻自动对话（${explorationStatusLabels[dialogueStatus]}，快捷键 ${dialogueHotkey}）`
            }
          >
            <MessageSquareMore className="h-3 w-3" />
            {dialogueEnabled ? `自动对话·${explorationStatusLabels[dialogueStatus]}` : '自动对话'}
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-border bg-bg-secondary p-3 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="text-xs font-semibold text-text-primary">星布谷地 · 快捷辅助</span>
            <span className="rounded bg-accent/12 px-1.5 py-0.5 text-[10px] font-medium text-accent tabular-nums">
              {dayKey}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] text-text-secondary tabular-nums">
            距下次 06:00 日切 {resetCountdown}
          </p>
        </div>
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

      {isTauri() && (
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
            '常驻检测对白推进图标自动按推进键，遇到对话选项自动暂停，任务运行时自动让出窗口'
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
      )}
    </div>
  );
}
