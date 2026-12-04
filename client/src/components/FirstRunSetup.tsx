import { useRef, useState } from 'react';
import { ArrowRight, Check, ShieldAlert, Sparkles } from 'lucide-react';
import clsx from 'clsx';
import { useAppStore } from '@/stores/appStore';
import { ModalPortal, useModalFocusTrap } from '@/components/ui/Modal';

/** Raise this and the copy in App.tsx when the notice changes materially. */
const SETUP_VERSION = 1;

const TASK_GROUPS = [
  {
    id: 'daily',
    title: '日常一条龙（T0 + T1）',
    detail: '每日 06:00 刷新：月卡、活动签到、免费转盘券、守耕稻草人、星订单、格连菜市、星空街市、小街角、飞件箱与络米足迹领奖',
    tasks: ['daily_routine'],
  },
  {
    id: 'market',
    title: '格连菜市独立查价',
    detail: '每日 12:00 / 20:00 菜价刷新后可单独运行，按涨价阈值自动出货',
    tasks: ['crop_market_check'],
  },
  {
    id: 'fishing',
    title: '定点自动钓鱼',
    detail: '面向水面手持鱼竿后自动抛竿、检测咬钩并提竿收线',
    tasks: ['fishing_spot'],
  },
] as const;

function Toggle({ checked, onChange, title, detail }: {
  checked: boolean; onChange: (value: boolean) => void; title: string; detail?: string;
}) {
  return <label className={clsx('flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition-colors',
    checked ? 'border-accent bg-accent/10' : 'border-border bg-bg-primary hover:bg-bg-hover')}>
    <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} className="mt-0.5 h-4 w-4 accent-[var(--color-accent)]" />
    <span className="min-w-0">
      <span className="block text-sm font-medium text-text-primary">{title}</span>
      {detail && <span className="mt-0.5 block text-xs leading-5 text-text-secondary">{detail}</span>}
    </span>
  </label>;
}

export function FirstRunSetup() {
  const newUser = useAppStore((state) => !state.onboardingCompleted);
  const setSetupVersion = useAppStore((state) => state.setSetupVersion);
  const panelRef = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState(0);
  const [accepted, setAccepted] = useState(false);
  const [groups, setGroups] = useState<Record<string, boolean>>({ daily: true, market: false, fishing: false });
  useModalFocusTrap({ containerRef: panelRef, onEscape: () => {} });

  const finish = () => {
    const state = useAppStore.getState();
    if (newUser) {
      const instance = state.instances.find((item) => item.id === state.activeInstanceId) ?? state.instances[0];
      for (const task of instance?.selectedTasks ?? []) {
        const group = TASK_GROUPS.find((item) => (item.tasks as readonly string[]).includes(task.taskName));
        if (group && task.enabled !== groups[group.id]) state.toggleTaskEnabled(instance.id, task.id);
      }
    }
    setSetupVersion(SETUP_VERSION);
  };

  const notice = <div className="space-y-3 text-sm leading-6 text-text-secondary">
    <div className="flex gap-2.5 rounded-lg border border-warning/30 bg-warning/5 p-3">
      <ShieldAlert className="mt-1 h-4 w-4 shrink-0 text-warning" />
      <p>MaaPetit 是非官方的开源工具，与游戏开发商无关。它只通过截图和模拟键鼠操作《星布谷地》，不修改游戏文件，也不读写内存，但第三方工具仍可能不符合游戏规则。<strong className="font-medium text-text-primary">使用风险由你自行承担。</strong></p>
    </div>
    <Toggle checked={accepted} onChange={setAccepted} title="我已了解以上内容，继续使用" />
  </div>;

  const goals = <div className="space-y-2">
    <p className="text-sm text-text-secondary">选择想让 MaaPetit 处理的内容，之后也可以随时在任务列表中增减或调整。</p>
    {TASK_GROUPS.map((group) => <Toggle key={group.id} checked={groups[group.id]} title={group.title} detail={group.detail}
      onChange={(value) => setGroups((current) => ({ ...current, [group.id]: value }))} />)}
  </div>;

  const preparation = <div className="space-y-3 text-sm leading-6 text-text-secondary">
    <p>开始前请确认：</p>
    <ul className="space-y-2">
      {['游戏画面保持 16:9（推荐 1920×1080 或 1280×720 窗口/无边框），关闭 HDR 与滤镜覆盖层。',
        '已在任务选项中核对「手机键 / 地图键 / 背包键 / 交互键」与游戏内一致。',
        '以管理员权限运行 MaaPetit，以便正常截图与向游戏窗口发送键鼠输入。',
        '《星布谷地》每日 06:00 刷新日常，格连菜市于每日 12:00 / 20:00 刷新菜价。',
      ].map((item) => <li key={item} className="flex gap-2"><Check className="mt-1 h-4 w-4 shrink-0 text-accent" />{item}</li>)}
    </ul>
  </div>;

  const steps = newUser
    ? [{ title: '使用须知', body: notice }, { title: '你想用它做什么', body: goals }, { title: '准备游戏', body: preparation }]
    : [{ title: '使用须知', body: notice }];
  const last = step === steps.length - 1;
  const blocked = step === 0 && !accepted;

  return <ModalPortal>
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm">
      <div ref={panelRef} role="dialog" aria-modal="true" aria-labelledby="first-run-title"
        className="flex max-h-[85vh] w-full max-w-lg flex-col rounded-2xl bg-bg-secondary shadow-2xl">
        <div className="flex items-center gap-2 border-b border-border px-6 py-4">
          <Sparkles className="h-5 w-5 text-accent" />
          <h2 id="first-run-title" className="flex-1 text-lg font-semibold text-text-primary">{steps[step].title}</h2>
          {steps.length > 1 && <span className="text-xs tabular-nums text-text-muted">{step + 1} / {steps.length}</span>}
        </div>
        <div className="flex-1 overflow-y-auto px-6 py-4">{steps[step].body}</div>
        <div className="flex gap-2 border-t border-border px-6 py-4">
          {step > 0 && <button type="button" onClick={() => setStep(step - 1)}
            className="rounded-lg bg-bg-tertiary px-4 py-2.5 text-sm font-medium text-text-secondary hover:bg-bg-hover">上一步</button>}
          <button type="button" disabled={blocked} onClick={() => last ? finish() : setStep(step + 1)}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-accent px-4 py-2.5 text-sm font-medium text-on-accent hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-50">
            {last ? '开始使用' : <>下一步<ArrowRight className="h-4 w-4" /></>}
          </button>
        </div>
      </div>
    </div>
  </ModalPortal>;
}
