import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import clsx from 'clsx';
import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Check,
  Droplets,
  Eraser,
  Flower2,
  Grid3X3,
  Sparkles,
  Trash2,
  Wand2,
  X,
} from 'lucide-react';
import {
  COLOR_SWATCHES,
  FLOWER_CATEGORIES,
  FLOWER_FAMILIES,
  WATER_BONUS_INFO,
  buildBreedingTree,
  evaluateGarden,
  flowerKey,
  generateOptimalLayout,
  getAllBaseFlowerKeys,
  getColorName,
  getFamilyColorTiers,
  getFamilyDef,
  getFamilyRecipes,
  getFlowerDisplayName,
  getNextUnlockableRecipes,
  type BreedingTreeNode,
  type FlowerCategoryId,
  type FlowerColorId,
  type FlowerFamilyId,
  type FlowerPlantCell,
  type FlowerRecipe,
} from '@/utils/flowerHybrid';

const OWNED_STORAGE_KEY = 'maapetit-flower-owned-v1';

type WorkbenchTab = 'recipes' | 'simulator' | 'collection';

interface FlowerWorkbenchModalProps {
  open: boolean;
  onClose: () => void;
}

function loadOwnedSet(): Set<string> {
  try {
    const raw = localStorage.getItem(OWNED_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        return new Set(parsed.filter((item): item is string => typeof item === 'string'));
      }
    }
  } catch {
    // 忽略损坏的本地存储
  }
  return new Set(getAllBaseFlowerKeys());
}

function ColorChip({
  family,
  color,
  size = 'sm',
  showFamily = false,
}: {
  family: FlowerFamilyId;
  color: FlowerColorId;
  size?: 'xs' | 'sm';
  showFamily?: boolean;
}) {
  const sw = COLOR_SWATCHES[color];
  const label = showFamily ? getFlowerDisplayName(family, color) : getColorName(family, color);
  return (
    <span
      className={clsx(
        'inline-flex items-center gap-1.5 rounded-full border border-black/10 font-medium whitespace-nowrap',
        size === 'xs' ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-0.5 text-xs',
      )}
      style={{
        background: sw.accent
          ? `linear-gradient(135deg, ${sw.bg} 55%, ${sw.accent} 100%)`
          : sw.bg,
        color: sw.fg,
      }}
    >
      {label}
    </span>
  );
}

function BreedingTreeView({
  node,
  owned,
  onSimulateRecipe,
  depth = 0,
}: {
  node: BreedingTreeNode;
  owned: ReadonlySet<string>;
  onSimulateRecipe: (recipe: FlowerRecipe) => void;
  depth?: number;
}) {
  const isOwned = owned.has(flowerKey(node.family, node.color));
  return (
    <div className={clsx('space-y-1.5', depth > 0 && 'ml-4 pl-3 border-l border-border/80')}>
      <div className="flex flex-wrap items-center gap-2">
        <ColorChip family={node.family} color={node.color} showFamily={depth === 0} />
        <span className="text-[11px] text-text-muted">
          {node.isBase ? '基础花种' : '杂交花色'}
        </span>
        {isOwned && (
          <span className="inline-flex items-center gap-0.5 rounded bg-success/15 px-1.5 py-0.5 text-[10px] font-medium text-success">
            <Check className="h-2.5 w-2.5" />
            已拥有
          </span>
        )}
      </div>
      {node.recipes.map(({ recipe, parentA, parentB }) => (
        <div
          key={recipe.id}
          className="rounded-lg border border-border/70 bg-bg-primary/60 p-2.5 space-y-2"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <ColorChip family={recipe.family} color={recipe.parentA} size="xs" />
              <span className="text-text-muted font-semibold">+</span>
              <ColorChip family={recipe.family} color={recipe.parentB} size="xs" />
              <ArrowRight className="h-3.5 w-3.5 text-text-muted" />
              <ColorChip family={recipe.family} color={recipe.result} size="xs" />
            </div>
            <button
              type="button"
              onClick={() => onSimulateRecipe(recipe)}
              className="inline-flex items-center gap-1 rounded-md border border-accent/40 bg-accent/12 px-2 py-0.5 text-[11px] font-medium text-accent hover:bg-accent/20 transition-colors"
            >
              <Wand2 className="h-3 w-3" />
              去摆最优阵
            </button>
          </div>
          {(!parentA.isBase || !parentB.isBase) && (
            <div className="space-y-1.5 pt-1">
              {!parentA.isBase && (
                <BreedingTreeView
                  node={parentA}
                  owned={owned}
                  onSimulateRecipe={onSimulateRecipe}
                  depth={depth + 1}
                />
              )}
              {!parentB.isBase && parentB.color !== parentA.color && (
                <BreedingTreeView
                  node={parentB}
                  owned={owned}
                  onSimulateRecipe={onSimulateRecipe}
                  depth={depth + 1}
                />
              )}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

export function FlowerWorkbenchModal({ open, onClose }: FlowerWorkbenchModalProps) {
  const [tab, setTab] = useState<WorkbenchTab>('recipes');
  const [category, setCategory] = useState<FlowerCategoryId | 'all'>('all');
  const [selectedFamily, setSelectedFamily] = useState<FlowerFamilyId>('moon_rose');
  const [selectedTargetColor, setSelectedTargetColor] = useState<FlowerColorId>('black_velvet');

  // 收集进度（本地持久化）
  const [owned, setOwned] = useState<Set<string>>(() => loadOwnedSet());

  // 模拟器状态
  const [rows, setRows] = useState(5);
  const [cols, setCols] = useState(5);
  const [simFamily, setSimFamily] = useState<FlowerFamilyId>('moon_rose');
  const [brushColor, setBrushColor] = useState<FlowerColorId | null>('pink');
  const [cells, setCells] = useState<Array<FlowerPlantCell | null>>(() =>
    generateOptimalLayout(5, 5, 'moon_rose', 'pink', 'blue'),
  );
  const [isPainting, setIsPainting] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(OWNED_STORAGE_KEY, JSON.stringify(Array.from(owned)));
    } catch {
      // 忽略存储限制
    }
  }, [owned]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    const onMouseUp = () => setIsPainting(false);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('mouseup', onMouseUp);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('mouseup', onMouseUp);
    };
  }, [open, onClose]);

  const filteredFamilies = useMemo(
    () =>
      category === 'all'
        ? FLOWER_FAMILIES
        : FLOWER_FAMILIES.filter((f) => f.category === category),
    [category],
  );

  const familyTiers = useMemo(() => getFamilyColorTiers(selectedFamily), [selectedFamily]);
  const familyRecipes = useMemo(() => getFamilyRecipes(selectedFamily), [selectedFamily]);

  // 切换花系时自动选中该花系最高代的稀有色作为默认反查目标
  const handleSelectFamily = (fam: FlowerFamilyId) => {
    setSelectedFamily(fam);
    const tiers = getFamilyColorTiers(fam);
    const rarest = tiers[tiers.length - 1];
    if (rarest) setSelectedTargetColor(rarest.color);
  };

  const breedingTree = useMemo(
    () => buildBreedingTree(selectedFamily, selectedTargetColor),
    [selectedFamily, selectedTargetColor],
  );

  const simTiers = useMemo(() => getFamilyColorTiers(simFamily), [simFamily]);
  const simRecipes = useMemo(() => getFamilyRecipes(simFamily), [simFamily]);
  const evaluation = useMemo(() => evaluateGarden(rows, cols, cells), [rows, cols, cells]);

  const handleResizeGarden = (nextRows: number, nextCols: number) => {
    const r = Math.max(3, Math.min(9, nextRows));
    const c = Math.max(3, Math.min(9, nextCols));
    setRows(r);
    setCols(c);
    setCells((prev) => {
      const next = new Array<FlowerPlantCell | null>(r * c).fill(null);
      for (let y = 0; y < Math.min(r, rows); y++) {
        for (let x = 0; x < Math.min(c, cols); x++) {
          next[y * c + x] = prev[y * cols + x] ?? null;
        }
      }
      return next;
    });
  };

  const applyBrushAt = (index: number, forceErase = false) => {
    setCells((prev) => {
      const nextVal: FlowerPlantCell | null =
        forceErase || brushColor === null ? null : { family: simFamily, color: brushColor };
      const curr = prev[index];
      if (
        (curr === null && nextVal === null) ||
        (curr !== null && nextVal !== null && curr.family === nextVal.family && curr.color === nextVal.color)
      ) {
        return prev;
      }
      const copy = [...prev];
      copy[index] = nextVal;
      return copy;
    });
  };

  const handleSimulateRecipe = (recipe: FlowerRecipe) => {
    setSimFamily(recipe.family);
    setBrushColor(recipe.parentA);
    setCells(generateOptimalLayout(rows, cols, recipe.family, recipe.parentA, recipe.parentB));
    setTab('simulator');
  };

  const toggleOwned = (family: FlowerFamilyId, color: FlowerColorId) => {
    const key = flowerKey(family, color);
    setOwned((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const totalCatalogColors = useMemo(
    () => FLOWER_FAMILIES.reduce((sum, fam) => sum + getFamilyColorTiers(fam.id).length, 0),
    [],
  );
  const nextUnlockables = useMemo(() => getNextUnlockableRecipes(owned), [owned]);

  if (!open) return null;

  return createPortal(
    <div
      className="fixed inset-0 z-[130] flex items-center justify-center bg-black/55 backdrop-blur-[2px] p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-border bg-bg-secondary shadow-2xl">
        {/* 顶部标题栏 */}
        <div className="flex items-center justify-between gap-3 border-b border-border px-5 py-3.5">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent/15 text-accent shrink-0">
              <Flower2 className="h-4.5 w-4.5" />
            </div>
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-text-primary">花朵杂交工作台</h2>
              <p className="text-[11px] text-text-muted truncate">
                全花系多代配方反查 · 十字空位+九宫格判定模拟 · 一键最优阵型生成
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            {(
              [
                { id: 'recipes', label: '配方与反查', icon: BookOpen },
                { id: 'simulator', label: '花田模拟器', icon: Grid3X3 },
                {
                  id: 'collection',
                  label: `收集进度 (${owned.size}/${totalCatalogColors})`,
                  icon: Sparkles,
                },
              ] as const
            ).map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTab(item.id)}
                  className={clsx(
                    'inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors',
                    active
                      ? 'bg-accent text-on-accent'
                      : 'bg-bg-tertiary text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                  )}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{item.label}</span>
                </button>
              );
            })}
            <button
              type="button"
              onClick={onClose}
              className="ml-1 rounded-lg p-1.5 text-text-muted hover:bg-bg-hover hover:text-text-primary"
              aria-label="关闭花朵杂交工作台"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* 主体滚动区 */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {/* ── Tab 1: 配方与目标反查 ── */}
          {tab === 'recipes' && (
            <div className="space-y-4">
              {/* 分类与花系选择 */}
              <div className="space-y-2.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  {FLOWER_CATEGORIES.map((cat) => (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => {
                        setCategory(cat.id);
                        const list =
                          cat.id === 'all'
                            ? FLOWER_FAMILIES
                            : FLOWER_FAMILIES.filter((f) => f.category === cat.id);
                        if (list.length > 0 && !list.some((f) => f.id === selectedFamily)) {
                          handleSelectFamily(list[0].id);
                        }
                      }}
                      className={clsx(
                        'rounded-md px-2.5 py-1 text-xs font-medium transition-colors',
                        category === cat.id
                          ? 'bg-accent/15 text-accent border border-accent/40'
                          : 'bg-bg-tertiary text-text-secondary border border-transparent hover:bg-bg-hover',
                      )}
                    >
                      {cat.label}
                    </button>
                  ))}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {filteredFamilies.map((fam) => {
                    const active = fam.id === selectedFamily;
                    return (
                      <button
                        key={fam.id}
                        type="button"
                        onClick={() => handleSelectFamily(fam.id)}
                        className={clsx(
                          'rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors',
                          active
                            ? 'border-accent bg-accent text-on-accent'
                            : 'border-border bg-bg-primary text-text-secondary hover:bg-bg-hover hover:text-text-primary',
                        )}
                      >
                        {fam.name}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
                {/* 左侧：该花系全部花色与全部配方 */}
                <div className="md:col-span-5 space-y-3 rounded-xl border border-border bg-bg-primary p-3.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-text-primary">
                      {getFamilyDef(selectedFamily).name} · 选择目标花色反查
                    </span>
                    <span className="text-[11px] text-text-muted">{familyTiers.length} 色</span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {familyTiers.map(({ color, generation }) => {
                      const isTarget = selectedTargetColor === color;
                      return (
                        <button
                          key={color}
                          type="button"
                          onClick={() => setSelectedTargetColor(color)}
                          className={clsx(
                            'inline-flex items-center gap-1 rounded-lg border px-2 py-1 text-xs transition-all',
                            isTarget
                              ? 'border-accent ring-2 ring-accent/35 bg-accent/10'
                              : 'border-border bg-bg-secondary hover:bg-bg-hover',
                          )}
                        >
                          <ColorChip family={selectedFamily} color={color} size="xs" />
                          <span className="text-[10px] text-text-muted">
                            {generation === 0 ? '基础' : `${generation}代`}
                          </span>
                        </button>
                      );
                    })}
                  </div>

                  <div className="border-t border-border pt-3 space-y-1.5">
                    <p className="text-[11px] font-medium text-text-secondary">该花系全部配方</p>
                    {familyRecipes.map((recipe) => (
                      <div
                        key={recipe.id}
                        className="flex items-center justify-between gap-2 rounded-lg bg-bg-secondary px-2.5 py-1.5 text-xs border border-border/60"
                      >
                        <div className="flex flex-wrap items-center gap-1">
                          <ColorChip family={recipe.family} color={recipe.parentA} size="xs" />
                          <span className="text-text-muted">+</span>
                          <ColorChip family={recipe.family} color={recipe.parentB} size="xs" />
                          <ArrowRight className="h-3 w-3 text-text-muted" />
                          <ColorChip family={recipe.family} color={recipe.result} size="xs" />
                        </div>
                        <button
                          type="button"
                          onClick={() => handleSimulateRecipe(recipe)}
                          className="shrink-0 text-[11px] text-accent hover:underline"
                        >
                          排阵
                        </button>
                      </div>
                    ))}
                  </div>
                </div>

                {/* 右侧：递归多代反查路线树 */}
                <div className="md:col-span-7 rounded-xl border border-border bg-bg-primary p-3.5 space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-text-primary">
                      多代繁育路线树 · {getFlowerDisplayName(selectedFamily, selectedTargetColor)}
                    </span>
                  </div>
                  <BreedingTreeView
                    node={breedingTree}
                    owned={owned}
                    onSimulateRecipe={handleSimulateRecipe}
                  />
                  <div className="rounded-lg border border-border/60 bg-bg-secondary/70 p-2.5 text-[11px] text-text-muted space-y-1">
                    <div className="flex items-center gap-1.5 font-medium text-text-secondary">
                      <Droplets className="h-3.5 w-3.5 text-accent" />
                      <span>官方浇水杂交加成速查（核验自客户端配置表）</span>
                    </div>
                    <p>
                      好友帮浇水 1～4 次：
                      {WATER_BONUS_INFO.guest.map((g) => `+${g.percent}%`).join(' / ')}
                      ；友邻(NPC)帮浇水 1～4 次：
                      {WATER_BONUS_INFO.npc.map((n) => `+${n.percent}%`).join(' / ')}。
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* ── Tab 2: 花田模拟 & 一键最优阵型 ── */}
          {tab === 'simulator' && (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
              {/* 左侧画布与统计 */}
              <div className="lg:col-span-7 space-y-3">
                {/* 尺寸与清空 */}
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-bg-primary px-3 py-2">
                  <div className="flex items-center gap-2 text-xs">
                    <span className="text-text-secondary font-medium">花田尺寸</span>
                    <select
                      value={rows}
                      onChange={(e) => handleResizeGarden(Number(e.target.value), cols)}
                      className="rounded-md border border-border bg-bg-secondary px-2 py-1 text-xs text-text-primary"
                    >
                      {[3, 4, 5, 6, 7, 8, 9].map((n) => (
                        <option key={n} value={n}>
                          {n} 行
                        </option>
                      ))}
                    </select>
                    <span className="text-text-muted">×</span>
                    <select
                      value={cols}
                      onChange={(e) => handleResizeGarden(rows, Number(e.target.value))}
                      className="rounded-md border border-border bg-bg-secondary px-2 py-1 text-xs text-text-primary"
                    >
                      {[3, 4, 5, 6, 7, 8, 9].map((n) => (
                        <option key={n} value={n}>
                          {n} 列
                        </option>
                      ))}
                    </select>
                  </div>
                  <button
                    type="button"
                    onClick={() => setCells(new Array(rows * cols).fill(null))}
                    className="inline-flex items-center gap-1 rounded-md border border-border bg-bg-secondary px-2.5 py-1 text-xs text-text-secondary hover:bg-bg-hover hover:text-text-primary"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    清空花田
                  </button>
                </div>

                {/* 交互式花田网格 */}
                <div className="rounded-xl border border-border bg-bg-primary p-3 select-none">
                  <div
                    className="mx-auto grid gap-1.5"
                    style={{
                      gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))`,
                      maxWidth: `${Math.min(cols * 66, 540)}px`,
                    }}
                  >
                    {cells.map((cell, idx) => {
                      const info = evaluation.perCell[idx];
                      const sw = cell ? COLOR_SWATCHES[cell.color] : null;
                      return (
                        <button
                          key={idx}
                          type="button"
                          onMouseDown={(e) => {
                            e.preventDefault();
                            setIsPainting(true);
                            applyBrushAt(idx, e.button === 2);
                          }}
                          onMouseEnter={(e) => {
                            if (isPainting) applyBrushAt(idx, (e.buttons & 2) !== 0);
                          }}
                          onContextMenu={(e) => {
                            e.preventDefault();
                            applyBrushAt(idx, true);
                          }}
                          title={
                            cell
                              ? `${getFlowerDisplayName(cell.family, cell.color)}：${
                                  info?.blocked
                                    ? '十字 4 格无空位，无法参与杂交判定！'
                                    : `有效杂交判定 ${info?.judgments ?? 0} 次`
                                }`
                              : '空地（可为周围十字花朵提供杂交生长位，点击种植）'
                          }
                          className={clsx(
                            'relative aspect-square rounded-lg border transition-all flex flex-col items-center justify-center p-1 text-center',
                            cell
                              ? info?.blocked
                                ? 'border-error ring-1 ring-error/50'
                                : 'border-black/15 shadow-xs'
                              : 'border-dashed border-border bg-bg-secondary/50 hover:bg-bg-hover/70',
                          )}
                          style={
                            sw
                              ? {
                                  background: sw.accent
                                    ? `linear-gradient(135deg, ${sw.bg} 55%, ${sw.accent} 100%)`
                                    : sw.bg,
                                  color: sw.fg,
                                }
                              : undefined
                          }
                        >
                          {cell ? (
                            <>
                              <span className="text-[11px] font-semibold leading-tight truncate max-w-full">
                                {getColorName(cell.family, cell.color)}
                              </span>
                              {info?.blocked ? (
                                <span className="mt-0.5 rounded bg-error px-1 text-[9px] font-semibold text-white">
                                  无空位
                                </span>
                              ) : (
                                <span className="mt-0.5 rounded bg-black/20 px-1 text-[10px] font-mono font-semibold">
                                  ×{info?.judgments ?? 0}
                                </span>
                              )}
                            </>
                          ) : (
                            <span className="text-[10px] text-text-muted/60">空</span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                  <p className="mt-2.5 text-center text-[10px] text-text-muted">
                    左键点击或拖曳种植当前画笔花色 · 右键直接擦除为空位
                  </p>
                </div>

                {/* 实时统计摘要 */}
                <div className="grid grid-cols-3 gap-2">
                  <div className="rounded-xl border border-border bg-bg-primary px-3 py-2">
                    <p className="text-[11px] text-text-muted">总杂交判定次数</p>
                    <p className="mt-0.5 text-lg font-bold text-accent tabular-nums">
                      {evaluation.totalJudgments}
                    </p>
                  </div>
                  <div className="rounded-xl border border-border bg-bg-primary px-3 py-2">
                    <p className="text-[11px] text-text-muted">已种株数 / 空位</p>
                    <p className="mt-0.5 text-lg font-bold text-text-primary tabular-nums">
                      {evaluation.plantedCount}{' '}
                      <span className="text-xs font-normal text-text-muted">
                        / {rows * cols - evaluation.plantedCount}
                      </span>
                    </p>
                  </div>
                  <div className="rounded-xl border border-border bg-bg-primary px-3 py-2">
                    <p className="text-[11px] text-text-muted">无十字空位受阻</p>
                    <p
                      className={clsx(
                        'mt-0.5 text-lg font-bold tabular-nums',
                        evaluation.blockedCount > 0 ? 'text-error' : 'text-success',
                      )}
                    >
                      {evaluation.blockedCount}
                    </p>
                  </div>
                </div>

                {evaluation.outcomeCounts.length > 0 && (
                  <div className="rounded-xl border border-border bg-bg-primary p-3 space-y-2">
                    <p className="text-xs font-semibold text-text-primary">本阵型可触发杂交产出分布</p>
                    <div className="flex flex-wrap gap-2">
                      {evaluation.outcomeCounts.map((item) => (
                        <div
                          key={flowerKey(item.family, item.color)}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-bg-secondary px-2 py-1 text-xs"
                        >
                          <ColorChip family={item.family} color={item.color} size="xs" showFamily />
                          <span className="font-mono font-semibold text-accent">
                            {item.judgments} 次判定
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* 右侧：画笔与一键最优阵型 */}
              <div className="lg:col-span-5 space-y-3">
                <div className="rounded-xl border border-border bg-bg-primary p-3.5 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-text-primary">当前种植花系与画笔</span>
                    <select
                      value={simFamily}
                      onChange={(e) => {
                        const fam = e.target.value as FlowerFamilyId;
                        setSimFamily(fam);
                        const first = getFamilyColorTiers(fam)[0];
                        if (first) setBrushColor(first.color);
                      }}
                      className="rounded-md border border-border bg-bg-secondary px-2 py-1 text-xs text-text-primary"
                    >
                      {FLOWER_FAMILIES.map((f) => (
                        <option key={f.id} value={f.id}>
                          {f.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      onClick={() => setBrushColor(null)}
                      className={clsx(
                        'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors',
                        brushColor === null
                          ? 'border-accent bg-accent text-on-accent'
                          : 'border-border bg-bg-secondary text-text-secondary hover:bg-bg-hover',
                      )}
                    >
                      <Eraser className="h-3.5 w-3.5" />
                      空位橡皮
                    </button>
                    {simTiers.map(({ color }) => (
                      <button
                        key={color}
                        type="button"
                        onClick={() => setBrushColor(color)}
                        className={clsx(
                          'rounded-lg border p-0.5 transition-all',
                          brushColor === color
                            ? 'border-accent ring-2 ring-accent/40'
                            : 'border-transparent hover:border-border',
                        )}
                      >
                        <ColorChip family={simFamily} color={color} size="xs" />
                      </button>
                    ))}
                  </div>
                </div>

                {/* 一键生成最优阵型 */}
                <div className="rounded-xl border border-border bg-bg-primary p-3.5 space-y-2.5">
                  <div className="flex items-center gap-1.5">
                    <Wand2 className="h-4 w-4 text-accent" />
                    <span className="text-xs font-semibold text-text-primary">
                      一键生成 {rows}×{cols} 最优高判定阵型
                    </span>
                  </div>
                  <p className="text-[11px] text-text-muted leading-relaxed">
                    自动采用稀疏十字空位晶格 + 局部搜索，兼顾「每株保留十字空位」与「最大化九宫格配对数」，比传统棋盘摆法判定次数更高。
                  </p>
                  <div className="space-y-1.5">
                    {simRecipes.map((recipe) => (
                      <button
                        key={recipe.id}
                        type="button"
                        onClick={() =>
                          setCells(
                            generateOptimalLayout(
                              rows,
                              cols,
                              recipe.family,
                              recipe.parentA,
                              recipe.parentB,
                            ),
                          )
                        }
                        className="flex w-full items-center justify-between gap-2 rounded-lg border border-border bg-bg-secondary px-2.5 py-2 text-left text-xs hover:border-accent/50 hover:bg-accent/8 transition-colors"
                      >
                        <div className="flex flex-wrap items-center gap-1">
                          <ColorChip family={recipe.family} color={recipe.parentA} size="xs" />
                          <span className="text-text-muted">+</span>
                          <ColorChip family={recipe.family} color={recipe.parentB} size="xs" />
                          <ArrowRight className="h-3 w-3 text-text-muted" />
                          <ColorChip family={recipe.family} color={recipe.result} size="xs" />
                        </div>
                        <span className="shrink-0 text-[11px] font-medium text-accent">生成</span>
                      </button>
                    ))}
                  </div>
                  {evaluation.blockedCount > 0 && (
                    <div className="flex items-start gap-1.5 rounded-lg border border-error/30 bg-error/10 p-2 text-[11px] text-error">
                      <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0" />
                      <span>
                        当前有 {evaluation.blockedCount} 株花四周（上下左右）没有空位，它们当天不会参与杂交判定。
                      </span>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* ── Tab 3: 收集进度 & 下一步推荐 ── */}
          {tab === 'collection' && (
            <div className="space-y-4">
              {/* 下一步可直接杂交出的新花 */}
              <div className="rounded-xl border border-accent/35 bg-accent/8 p-3.5 space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <Sparkles className="h-4 w-4 text-accent" />
                    <span className="text-xs font-semibold text-text-primary">
                      当前可直接一步杂交出的未解锁新花（{nextUnlockables.length} 种）
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setOwned(new Set(getAllBaseFlowerKeys()))}
                    className="text-[11px] text-text-muted hover:text-text-primary underline"
                  >
                    重置为仅基础色
                  </button>
                </div>
                {nextUnlockables.length > 0 ? (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {nextUnlockables.map((recipe) => (
                      <div
                        key={recipe.id}
                        className="flex items-center justify-between gap-2 rounded-lg border border-border bg-bg-secondary px-2.5 py-2"
                      >
                        <div className="flex flex-wrap items-center gap-1 text-xs">
                          <span className="font-medium text-text-secondary mr-0.5">
                            {getFamilyDef(recipe.family).name}
                          </span>
                          <ColorChip family={recipe.family} color={recipe.parentA} size="xs" />
                          <span className="text-text-muted">+</span>
                          <ColorChip family={recipe.family} color={recipe.parentB} size="xs" />
                          <ArrowRight className="h-3 w-3 text-text-muted" />
                          <ColorChip family={recipe.family} color={recipe.result} size="xs" />
                        </div>
                        <button
                          type="button"
                          onClick={() => handleSimulateRecipe(recipe)}
                          className="shrink-0 inline-flex items-center gap-1 rounded-md bg-accent/15 px-2 py-0.5 text-[11px] font-medium text-accent hover:bg-accent/25"
                        >
                          <Wand2 className="h-3 w-3" />
                          排阵
                        </button>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-text-muted">
                    当前暂无可直接一步解锁的新花色（请先勾选你已拥有的基础花色，或你已全图鉴毕业！）。
                  </p>
                )}
              </div>

              {/* 全花系收集勾选表 */}
              <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                {FLOWER_FAMILIES.map((fam) => {
                  const tiers = getFamilyColorTiers(fam.id);
                  const famOwned = tiers.filter((t) => owned.has(flowerKey(fam.id, t.color))).length;
                  return (
                    <div
                      key={fam.id}
                      className="rounded-xl border border-border bg-bg-primary p-3 space-y-2"
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-text-primary">{fam.name}</span>
                        <span className="text-[11px] text-text-muted tabular-nums">
                          {famOwned} / {tiers.length}
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {tiers.map(({ color }) => {
                          const checked = owned.has(flowerKey(fam.id, color));
                          return (
                            <button
                              key={color}
                              type="button"
                              onClick={() => toggleOwned(fam.id, color)}
                              className={clsx(
                                'inline-flex items-center gap-1 rounded-lg border px-1.5 py-0.5 text-xs transition-all',
                                checked
                                  ? 'border-success/50 bg-success/10 opacity-100'
                                  : 'border-border bg-bg-secondary opacity-50 hover:opacity-85',
                              )}
                            >
                              <ColorChip family={fam.id} color={color} size="xs" />
                              {checked && <Check className="h-3 w-3 text-success" />}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
