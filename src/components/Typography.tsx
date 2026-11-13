import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  Bold,
  Italic,
  Scaling,
} from 'lucide-react';
import type { Api, Dialogue, DialogueStyle, FontEntry, LayerPatch, TypographyRender } from '../api';
import { FontBrowser } from './FontBrowser';
import type { Point } from '../ui/viewport';
import {
  autoFitFontSizePatch,
  cardDialogue,
  computeAutoFitFontSize,
  evaluateDialogueOverflow,
  manualFontSizePatch,
  type TypographySession,
} from '../ui/typography';
import { TextRegionOverlay } from './TextRegionOverlay';

const STANDARD_MANGA_FONTS = [
  'CC Wild Words',
  'Anime Ace',
  'Komika Axis',
  'Plus Jakarta Sans',
  'Arial',
] as const;

export function TypographyOverlay(props: {
  session: TypographySession;
  dialogues: Dialogue[];
  selected: string | null;
  visible: boolean;
  coverText?: boolean;
  overflowIds?: Set<string>;
  scale: number;
  offset: Point;
  width: number;
  height: number;
  imageWidth: number;
  imageHeight: number;
  enabled: boolean;
  showSelection: boolean;
  onSelect: (id: string) => void;
  onEdit: (id: string) => void;
  onGesture: (active: boolean) => void;
  onPointer: (point: Point) => void;
  onWheel: (event: WheelEvent) => void;
}) {
  const live = useSyncExternalStore(props.session.subscribe, props.session.getSnapshot);
  const [editor, setEditor] = useState<{ id: string; text: string } | null>(null);
  const editing = editor && editor.id === props.selected && props.dialogues.find(text => text.id === editor.id && !text.locked);
  const cancelled = useRef(false);
  const finish = (text: string) => {
    if (editor && editing && !cancelled.current && text !== editor.text) {
      props.session.edit(editor.id, { text });
      void props.session.flush().catch(() => {});
    }
    setEditor(null);
  };
  if (!props.visible) return null;
  const regions = props.dialogues
    .map(saved => live.drafts[saved.id] ?? saved)
    .filter(text => text.visible)
    .map(text => ({
      id: text.id,
      text: text.text,
      locked: text.locked,
      bubbleBound: Boolean(text.bubble_id),
      overflow: Boolean(
        props.overflowIds?.has(text.id) ||
          (text.bubble_id && props.overflowIds?.has(text.bubble_id)) ||
          (text.source_region_id && props.overflowIds?.has(text.source_region_id)),
      ),
      rect: [Math.floor(text.x), Math.floor(text.y), Math.ceil(text.width), Math.ceil(text.height)],
      livePreview: {
        family: text.family,
        size: text.size,
        weight: text.weight,
        italic: Boolean(text.style?.italic),
        color: text.color,
        alignment: text.alignment,
        lineHeight: text.style?.line_height ?? 1.15,
        strokeWidth: text.style?.stroke_width ?? 0,
        strokeColor: text.style?.stroke_color ?? '#ffffff',
        padding: text.padding ?? 8,
        useLiveFallback: Boolean(live.drafts[text.id] || live.loading[text.id]),
      },
    }));
  const editWidth = editing ? Math.min(props.width, Math.max(180, editing.width * props.scale)) : 0;
  const editHeight = editing ? Math.min(props.height, Math.max(72, Math.min(200, editing.height * props.scale))) : 0;
  return (
    <>
      <TextRegionOverlay
        typography
        regions={regions}
        images={live.layers}
        showCovers={props.coverText}
        selected={props.selected}
        scale={props.scale}
        offset={props.offset}
        width={props.width}
        height={props.height}
        imageWidth={props.imageWidth}
        imageHeight={props.imageHeight}
        enabled={props.enabled && !editing}
        showSelection={props.showSelection && !editing}
        controller={props.session.interaction}
        onSelect={props.onSelect}
        onEdit={text => {
          props.onEdit(text.id);
          cancelled.current = false;
          setEditor({ id: text.id, text: text.text });
        }}
        onCommit={(id, rect) => props.session.pose(id, rect)}
        onGesture={props.onGesture}
        onPointer={props.onPointer}
        onWheel={props.onWheel}
      />
      {editor && editing && (
        <textarea
          key={editor.id}
          className="canvas-dialogue-editor"
          aria-label="Edit dialogue on canvas"
          title="Ctrl+Enter to apply · Escape to cancel"
          autoFocus
          defaultValue={editor.text}
          maxLength={4000}
          style={{
            left: Math.max(0, Math.min(props.width - editWidth, props.offset.x + editing.x * props.scale)),
            top: Math.max(0, Math.min(props.height - editHeight, props.offset.y + editing.y * props.scale)),
            width: editWidth,
            height: editHeight,
          }}
          onBlur={event => finish(event.currentTarget.value)}
          onKeyDown={event => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === 'Escape' || (event.key === 'Enter' && (event.ctrlKey || event.metaKey))) {
              event.preventDefault();
              event.stopPropagation();
              cancelled.current = event.key === 'Escape';
              event.currentTarget.blur();
            }
          }}
        />
      )}
    </>
  );
}

const emptyDialogue: Dialogue = {
  id: '',
  text: '',
  bubble_id: null,
  source_region_id: null,
  x: 0,
  y: 0,
  width: 160,
  height: 80,
  family: 'Arial',
  size: 22,
  weight: 400,
  minimum_size: 12,
  color: '#111111',
  alignment: 'center',
  visible: true,
  auto_fit: true,
  padding: 8,
  style: { line_height: 1.15, stroke_color: '#ffffff', stroke_width: 2 },
};

export function TypographyControls({
  api,
  session,
  selected,
  disabled: unavailable,
  sourceControls,
  bubbleHeader,
  onApprove,
  approveDisabled,
  boxBounds,
  onExpandBox,
  expandBusy,
  canDraftEmptyBubble,
  draftAnchorKey,
  onEnsureDialogue,
  spotBrushControls,
}: {
  api: Api | null;
  session: TypographySession;
  selected: Dialogue | null;
  disabled: boolean;
  onCreate?: () => void;
  onDelete?: (id: string) => void;
  sourceControls: React.ReactNode;
  sourceOptions?: React.ReactNode;
  bubbleHeader?: React.ReactNode;
  onApprove?: () => void;
  approveDisabled?: boolean;
  boxBounds?: [number, number] | null;
  onExpandBox?: () => void;
  expandBusy?: boolean;
  canDraftEmptyBubble?: boolean;
  draftAnchorKey?: string | null;
  onEnsureDialogue?: (
    initialPatch: Partial<Dialogue>,
    consumeQueuedPatch?: () => Partial<Dialogue> | null,
  ) => Promise<Dialogue | null> | void;
  spotBrushControls?: ReactNode;
}) {
  const live = useSyncExternalStore(session.subscribe, session.getSnapshot, session.getSnapshot);
  const [fonts, setFonts] = useState<FontEntry[]>([]);
  const [fontError, setFontError] = useState('');
  const [pendingDraftText, setPendingDraftText] = useState('');
  const autoFitTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const ensuringPromiseRef = useRef<Promise<Dialogue | null> | null>(null);
  const resolvedDialogueRef = useRef<Dialogue | null>(null);
  const queuedPatchRef = useRef<Partial<Dialogue> | null>(null);
  const anchorRef = useRef(draftAnchorKey);
  anchorRef.current = draftAnchorKey;

  useEffect(() => {
    if (autoFitTimer.current) {
      clearTimeout(autoFitTimer.current);
      autoFitTimer.current = null;
    }
  }, [selected?.id]);

  useEffect(() => {
    setPendingDraftText('');
    ensuringPromiseRef.current = null;
    resolvedDialogueRef.current = null;
    queuedPatchRef.current = null;
  }, [draftAnchorKey]);

  useEffect(() => {
    if (selected?.id) {
      ensuringPromiseRef.current = null;
      resolvedDialogueRef.current = null;
      setPendingDraftText('');
    }
  }, [selected?.id]);

  useEffect(() => () => {
    if (autoFitTimer.current) clearTimeout(autoFitTimer.current);
  }, []);

  useEffect(() => {
    setFonts([]);
    setFontError('');
    if (!api) return;
    let stale = false;
    let version = 0;
    const load = () => {
      const request = ++version;
      setFonts([]);
      setFontError('');
      api
        .fontCatalog()
        .then(result => {
          if (!stale && request === version) {
            setFonts(result.fonts);
            setFontError('');
          }
        })
        .catch(error => {
          if (!stale && request === version) setFontError(error instanceof Error ? error.message : String(error));
        });
    };
    const unsubscribe = api.subscribeFontCatalog(load);
    load();
    return () => {
      stale = true;
      unsubscribe();
    };
  }, [api]);

  const catalogWithStandard = useMemo<FontEntry[]>(() => {
    const existing = new Set(fonts.map(f => f.family.toLowerCase()));
    const extras: FontEntry[] = STANDARD_MANGA_FONTS.filter(name => !existing.has(name.toLowerCase())).map(name => ({
      family: name,
      weights: [400, 700],
      italicWeights: [400, 700],
      status: 'Available',
      sample: 'Sample Dialogue',
    }));
    return [...extras, ...fonts];
  }, [fonts]);

  const selectedText = selected ? live.drafts[selected.id] ?? selected : null;
  const resolvedDraft = resolvedDialogueRef.current
    ? live.drafts[resolvedDialogueRef.current.id] ?? resolvedDialogueRef.current
    : null;
  const effectiveTarget = selectedText ?? resolvedDraft;
  const canDraftNew = Boolean(!selectedText && canDraftEmptyBubble && onEnsureDialogue && !unavailable);
  const text = effectiveTarget ?? { ...emptyDialogue, text: pendingDraftText };
  const disabled = unavailable || (!selectedText && !canDraftNew) || Boolean(effectiveTarget?.locked);
  const style = text.style ?? {};
  const boxW = Math.max(8, boxBounds?.[0] ?? text.width);
  const boxH = Math.max(8, boxBounds?.[1] ?? text.height);
  const overflowState = effectiveTarget
    ? evaluateDialogueOverflow(text, boxW, boxH)
    : { fontSize: text.size, lines: [], isOverflowing: false, totalTextHeight: 0, maxWordWidth: 0 };
  const lineCount = overflowState.lines.length || (text.text.trim() ? 1 : 0);

  const commit = () => {
    const commitTarget = selectedText ?? resolvedDraft;
    if (commitTarget) void session.flush().catch(() => {});
  };

  const applyWithAutoCreate = (patch: Partial<Dialogue>, immediate = false) => {
    const target = selectedText ?? (resolvedDialogueRef.current
      ? session.getSnapshot().drafts[resolvedDialogueRef.current.id] ?? resolvedDialogueRef.current
      : null);
    if (target) {
      session.edit(target.id, patch);
      if (immediate) void session.flush().catch(() => {});
      return;
    }
    if (!canDraftNew || !onEnsureDialogue) return;
    if (typeof patch.text === 'string') {
      setPendingDraftText(patch.text);
    }
    queuedPatchRef.current = { ...(queuedPatchRef.current ?? {}), ...patch };
    if (ensuringPromiseRef.current) return;
    const startAnchor = anchorRef.current;
    const initial = { text: typeof patch.text === 'string' ? patch.text : (pendingDraftText || ' '), ...queuedPatchRef.current };
    const createdPromise = Promise.resolve(
      onEnsureDialogue(initial, () => {
        const rest = queuedPatchRef.current;
        queuedPatchRef.current = null;
        return rest;
      }) ?? null,
    );
    ensuringPromiseRef.current = createdPromise;
    void createdPromise
      .then(created => {
        if (anchorRef.current !== startAnchor) return;
        if (created) {
          resolvedDialogueRef.current = created;
          const rest = queuedPatchRef.current;
          queuedPatchRef.current = null;
          if (rest) {
            session.edit(created.id, rest);
          }
          void session.flush().catch(() => {});
        } else {
          ensuringPromiseRef.current = null;
        }
      })
      .catch(() => {
        if (anchorRef.current === startAnchor) {
          ensuringPromiseRef.current = null;
          resolvedDialogueRef.current = null;
        }
      });
  };

  const change = (patch: Partial<Dialogue>, immediate = false) => {
    applyWithAutoCreate(patch, immediate);
  };

  const changeStyle = (patch: DialogueStyle, immediate = false) => {
    const base = effectiveTarget ? session.getSnapshot().drafts[text.id] ?? text : text;
    applyWithAutoCreate({ style: { ...base.style, ...patch } }, immediate);
  };

  const currentFont = catalogWithStandard.find(font => font.family === text?.family);
  const supportsBold = Boolean((style.italic ? currentFont?.italicWeights : currentFont?.weights)?.includes(700));
  const layer = effectiveTarget ? live.layers[effectiveTarget.id] : null;
  const strokeWidthVal = Number(style.stroke_width ?? 2);
  const lineHeightVal = Number(style.line_height ?? 1.15);

  return (
    <div className="typography-properties flex flex-col gap-2.5" data-typography-inspector="true">
      {/* 1. Selected Bubble / Region Header + OCR Source + Live Translation Editor */}
      <div className="property-fields flex flex-col gap-1.5">
        {bubbleHeader}
        {sourceControls}
        {(effectiveTarget || canDraftEmptyBubble) && (
          <div className="translation-field-container">
            <div className="field-header-row">
              <label htmlFor="typography-text">Translated / Display Text</label>
              <span className="char-counter">
                {text.text.length} chars · {lineCount} ln
              </span>
            </div>
            <textarea
              id="typography-text"
              aria-label="Typeset dialogue text"
              maxLength={4000}
              value={text.text}
              disabled={disabled}
              onChange={event => {
                const nextText = event.target.value;
                change({ text: nextText });
                if (!effectiveTarget) return;
                if (autoFitTimer.current) {
                  clearTimeout(autoFitTimer.current);
                  autoFitTimer.current = null;
                }
                const id = effectiveTarget.id;
                const targetBoxW = boxW;
                const targetBoxH = boxH;
                autoFitTimer.current = setTimeout(() => {
                  autoFitTimer.current = null;
                  const current = session.getSnapshot().drafts[id] ?? (selected?.id === id ? selected : resolvedDialogueRef.current);
                  if (!current || !current.auto_fit) return;
                  const fitted = computeAutoFitFontSize({
                    text: nextText,
                    boxWidth: targetBoxW,
                    boxHeight: targetBoxH,
                    fontFamily: current.family,
                    fontWeight: current.weight,
                    italic: Boolean(current.style?.italic),
                    lineHeight: current.style?.line_height ?? 1.15,
                    letterSpacing: current.style?.letter_spacing ?? 0,
                  });
                  if (fitted.fontSize !== current.size) {
                    session.edit(id, autoFitFontSizePatch(current, fitted.fontSize));
                  }
                }, 80);
              }}
              onBlur={commit}
              placeholder="Click a cleaned bubble and type translation here…"
            />
            {overflowState.isOverflowing && (
              <div className="overflow-inspector-bar" role="status">
                <span className="overflow-warning-chip">⚠ Text exceeds bubble bounds</span>
                {onExpandBox && (
                  <button
                    type="button"
                    className="fit-box-btn"
                    disabled={disabled || expandBusy}
                    onClick={() => onExpandBox()}
                    title="Expand box padding by 15% and refit"
                  >
                    {expandBusy ? 'Fitting…' : 'Fit Box to Text'}
                  </button>
                )}
              </div>
            )}
          </div>
        )}
        {onApprove && (
          <div className="approve-action">
            <button
              type="button"
              className="approve-button"
              disabled={approveDisabled || disabled}
              onClick={onApprove}
              title="Approve and move to next bubble (Ctrl+Enter)"
            >
              ✓ Approve &amp; Next (Ctrl+Enter)
            </button>
          </div>
        )}
      </div>

      {/* 2. Compact 4-Row Typography Studio */}
      <div className="property-fields border-t border-[#222633] pt-2.5 flex flex-col gap-2">
        <div className="text-[10px] font-bold uppercase tracking-[0.08em] text-[#8A909E]">
          Typography
        </div>
        {fontError && (
          <p role="alert" className="warning-note m-0">
            {fontError}
          </p>
        )}
        {!selectedText && !canDraftNew && (
          <p className="section-note m-0">
            Click any cleaned bubble to edit text &amp; style live.
          </p>
        )}

        <div
          key={selectedText?.id ?? (canDraftNew ? 'drafting-bubble' : 'no-dialogue')}
          className={`typography-fields${selectedText || canDraftNew ? '' : ' is-disabled'}`}
          aria-disabled={disabled}
        >
          {/* Row 1: Font Family Dropdown + Auto-Fit Icon Toggle */}
          <div className="type-row-font flex items-center gap-1.5 min-w-0">
            <div className="flex-1 min-w-0">
              <FontBrowser
                fonts={catalogWithStandard}
                value={text.family}
                disabled={disabled}
                onSelect={family => change({ family }, true)}
              />
            </div>
            <button
              type="button"
              className="type-autofit-btn w-7 h-7 shrink-0 inline-flex items-center justify-center rounded border"
              aria-label="Auto Fit to Bubble"
              title="Auto-Fit to Bubble"
              aria-pressed={text.auto_fit}
              disabled={disabled}
              onClick={() => {
                if (text.auto_fit) {
                  change({ auto_fit: false }, true);
                  return;
                }
                const fitted = computeAutoFitFontSize({
                  text: text.text,
                  boxWidth: boxW,
                  boxHeight: boxH,
                  fontFamily: text.family,
                  fontWeight: text.weight,
                  italic: Boolean(text.style?.italic),
                  lineHeight: lineHeightVal,
                  letterSpacing: text.style?.letter_spacing ?? 0,
                });
                change(autoFitFontSizePatch(text, fitted.fontSize), true);
              }}
            >
              <Scaling size={14} aria-hidden="true" />
            </button>
          </div>

          {/* Row 2: Font Size Slider (px) */}
          <div className="type-row-size flex items-center gap-2 min-w-0">
            <span className="text-[11px] text-[#9CA3AF] shrink-0">Size</span>
            <input
              type="range"
              aria-label="Font size slider"
              min={10}
              max={64}
              step={1}
              disabled={disabled}
              value={Math.max(10, Math.min(64, Math.round(text.size)))}
              onChange={event => change(manualFontSizePatch(text, Number(event.target.value)))}
              onPointerUp={commit}
              onBlur={commit}
              className="flex-1 min-w-0 accent-[#E11D48] h-1.5"
            />
            <span className="text-[11px] font-mono text-[#D0D5DD] tabular-nums shrink-0 w-9 text-right">
              {Math.round(text.size)}px
            </span>
          </div>

          {/* Row 3: Style (B, I) & Alignment (Left, Center, Right) */}
          <div className="type-row-style flex items-center justify-between gap-2 min-w-0">
            <div className="type-quick-actions flex items-center gap-1" role="group" aria-label="Text emphasis">
              <button
                type="button"
                aria-label="Bold text"
                aria-pressed={text.weight >= 600}
                disabled={disabled || (!supportsBold && text.weight < 600)}
                title={supportsBold ? 'Bold' : 'Bold not available for this font'}
                onClick={() => change({ weight: text.weight >= 600 ? 400 : 700 }, true)}
              >
                <Bold size={13} aria-hidden="true" />
              </button>
              <button
                type="button"
                aria-label="Italic text"
                aria-pressed={Boolean(style.italic)}
                disabled={disabled}
                title="Italic"
                onClick={() => changeStyle({ italic: !style.italic }, true)}
              >
                <Italic size={13} aria-hidden="true" />
              </button>
            </div>
            <div className="type-quick-actions flex items-center gap-1" role="group" aria-label="Text alignment">
              {([
                ['left', 'Align left', AlignLeft],
                ['center', 'Align center', AlignCenter],
                ['right', 'Align right', AlignRight],
              ] as const).map(([alignment, label, Icon]) => (
                <button
                  key={alignment}
                  type="button"
                  disabled={disabled}
                  aria-label={label}
                  title={label}
                  aria-pressed={text.alignment === alignment}
                  onClick={() => change({ alignment }, true)}
                >
                  <Icon size={13} aria-hidden="true" />
                </button>
              ))}
            </div>
          </div>

          {/* Row 4: Color & Outline (Fill Dot, Stroke Dot, Stroke Width Slider) */}
          <div className="type-row-color flex items-center gap-2 min-w-0">
            <label
              className="color-dot-control shrink-0"
              title="Fill Color"
              style={{ background: text.color }}
            >
              <input
                type="color"
                aria-label="Typography text color"
                value={text.color}
                disabled={disabled}
                onChange={event => change({ color: event.target.value })}
                onBlur={commit}
                className="color-dot-input"
              />
            </label>
            <label
              className="color-dot-control shrink-0"
              title="Outline Color"
              style={{ background: style.stroke_color ?? '#ffffff' }}
            >
              <input
                type="color"
                aria-label="Typography stroke color"
                value={style.stroke_color ?? '#ffffff'}
                disabled={disabled}
                onChange={event => changeStyle({ stroke_color: event.target.value })}
                onBlur={commit}
                className="color-dot-input"
              />
            </label>
            <input
              type="range"
              aria-label="Stroke width slider"
              title="Outline width (px)"
              min={0}
              max={8}
              step={0.5}
              disabled={disabled}
              value={Math.max(0, Math.min(8, strokeWidthVal))}
              onChange={event => changeStyle({ stroke_width: Number(event.target.value) })}
              onPointerUp={commit}
              onBlur={commit}
              className="flex-1 min-w-0 accent-[#E11D48] h-1.5"
            />
            <span className="text-[11px] font-mono text-[#D0D5DD] tabular-nums shrink-0 w-7 text-right">
              {strokeWidthVal}px
            </span>
          </div>

          {live.loading[text.id] && <p role="status" className="text-[11px] text-[#8A909E] m-0">Rendering text…</p>}
          {layer && (
            <p className="section-note m-0">
              {layer.resolvedFamily} · {layer.resolvedWeight} · {layer.effectiveSize}px
            </p>
          )}
          {live.errors[text.id] && (
            <p role="alert" className="warning-note m-0">
              {live.errors[text.id]}
            </p>
          )}
        </div>
      </div>

      {/* 3. Spot Brush / Re-Clean Selected Bubble */}
      {spotBrushControls && (
        <div className="property-fields border-t border-[#222633] pt-2.5 flex flex-col gap-1.5">
          {spotBrushControls}
        </div>
      )}
    </div>
  );
}

export function TypographyLayerList({
  session,
  dialogues,
  selected,
  onSelect,
  onLayer,
  disabled,
}: {
  session: TypographySession;
  dialogues: Dialogue[];
  selected: string | null;
  onSelect: (id: string) => void;
  onLayer?: (id: string, patch: LayerPatch) => void;
  disabled?: boolean;
}) {
  const live = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const ordered = onLayer ? [...dialogues].reverse() : dialogues;
  return (
    <div className="typography-layer-list">
      {ordered.map((saved, row) => {
        const text = live.drafts[saved.id] ?? saved;
        const index = onLayer ? dialogues.length - 1 - row : row;
        const label = `Dialogue ${index + 1}`;
        return (
          <div key={text.id} className={selected === text.id ? 'selected' : ''}>
            <input
              type="checkbox"
              aria-label={`${label} export visibility`}
              checked={text.visible}
              disabled={disabled || (!onLayer && text.locked)}
              onChange={event => {
                const visible = event.target.checked;
                if (onLayer) onLayer(text.id, { visible });
                else {
                  session.edit(text.id, { visible });
                  void session.flush().catch(() => {});
                }
              }}
            />
            <button onClick={() => onSelect(text.id)}>
              {label} · {text.text || 'empty text'}
            </button>
            {onLayer && (
              <div className="layer-order-actions">
                <button
                  aria-label={`${text.locked ? 'Unlock' : 'Lock'} ${label}`}
                  aria-pressed={Boolean(text.locked)}
                  disabled={disabled}
                  onClick={() => onLayer(text.id, { locked: !text.locked })}
                >
                  {text.locked ? 'Unlock' : 'Lock'}
                </button>
                <button
                  aria-label={`Bring ${label} forward`}
                  disabled={disabled || text.locked || row === 0}
                  onClick={() => onLayer(text.id, { move: 'up' })}
                >
                  ↑
                </button>
                <button
                  aria-label={`Send ${label} backward`}
                  disabled={disabled || text.locked || row === ordered.length - 1}
                  onClick={() => onLayer(text.id, { move: 'down' })}
                >
                  ↓
                </button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function TypographyExportNotice({ session, count }: { session: TypographySession; count: number }) {
  const live = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const warnings = Object.values(live.layers).flatMap(layer => layer.warnings);
  const errors = Object.values(live.errors);
  return (
    <div className="typography-export-notice">
      <p>{count} editable text layer(s). Export bakes visible typography onto the cleaned image.</p>
      {[...new Set([...warnings, ...errors])].map((warning, index) => (
        <p className="warning-note" key={index}>
          {warning}
        </p>
      ))}
    </div>
  );
}

export function TypographyCardControls({
  session,
  dialogues,
  bubbleId,
  selected,
  disabled,
  onTarget,
}: {
  session: TypographySession;
  dialogues: Dialogue[];
  bubbleId: string;
  selected: string | null;
  disabled: boolean;
  onTarget: (id: string) => void;
}) {
  const getCardSnapshot = useMemo(() => {
    let previous: { text: Dialogue | null; layer: TypographyRender | undefined; pending: boolean; error: string | undefined } | undefined;
    return () => {
      const live = session.getSnapshot();
      const text = cardDialogue(
        dialogues.map(item => live.drafts[item.id] ?? item),
        bubbleId,
        selected,
      );
      const layer = text ? live.layers[text.id] : undefined;
      const pending = Boolean(text && (live.loading[text.id] || live.drafts[text.id]));
      const error = text ? live.errors[text.id] : undefined;
      if (previous && previous.text === text && previous.layer === layer && previous.pending === pending && previous.error === error) {
        return previous;
      }
      previous = { text, layer, pending, error };
      return previous;
    };
  }, [session, dialogues, bubbleId, selected]);
  const { text, layer, pending, error } = useSyncExternalStore(session.subscribe, getCardSnapshot);
  const unavailable = disabled || !text || !text.visible;
  const reason = !text
    ? 'Select a linked dialogue first.'
    : !text.visible
      ? 'This dialogue is hidden.'
      : `Dialogue ${String(dialogues.findIndex(item => item.id === text.id) + 1).padStart(2, '0')} · ${text.text.slice(0, 40) || 'empty text'}`;
  const change = (delta: number) => {
    if (unavailable || !text) return;
    onTarget(text.id);
    void session.resizeFont(text.id, bubbleId, delta).catch(() => {});
  };
  return (
    <div className="bubble-style-footer" title={reason} data-card-dialogue={text?.id}>
      <button disabled={unavailable || text!.size <= 8} aria-label={`Decrease font size for candidate ${bubbleId}`} onClick={() => change(-1)}>
        −
      </button>
      <span aria-live="polite">{text ? `${text.size} px${text.auto_fit ? ` · Fit ${pending || !layer ? '…' : layer.effectiveSize + ' px'}` : ''}` : '— px'}</span>
      <button disabled={unavailable || text!.size >= 144} aria-label={`Increase font size for candidate ${bubbleId}`} onClick={() => change(1)}>
        +
      </button>
      {text && error && <span role="alert">Preview failed</span>}
    </div>
  );
}
