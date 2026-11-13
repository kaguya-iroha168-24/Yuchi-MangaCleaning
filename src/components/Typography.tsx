import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import {
  AlignCenter,
  AlignLeft,
  AlignRight,
  ArrowDownUp,
  Bold,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Italic,
  LocateFixed,
  MoveHorizontal,
  Pipette,
  Scaling,
  Type,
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

function NativeNumber({
  label,
  value,
  min,
  max,
  disabled,
  onValue,
  onCommit,
  integer = true,
  icon,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  disabled: boolean;
  onValue: (value: number) => void;
  onCommit: () => void;
  integer?: boolean;
  icon?: ReactNode;
}) {
  const [draft, setDraft] = useState(String(value));
  const focused = useRef(false);
  const valid =
    draft.trim() !== '' &&
    Number.isFinite(Number(draft)) &&
    (!integer || Number.isInteger(Number(draft))) &&
    Number(draft) >= min &&
    Number(draft) <= max;
  useEffect(() => {
    if (!focused.current) setDraft(String(value));
  }, [value]);
  return (
    <label className={icon ? 'type-number' : undefined} title={icon ? label : undefined}>
      {icon ? <span aria-hidden="true">{icon}</span> : label}
      <input
        aria-label={label}
        type="number"
        min={min}
        max={max}
        step={integer ? 1 : 'any'}
        value={draft}
        disabled={disabled}
        aria-invalid={!valid}
        onFocus={() => {
          focused.current = true;
        }}
        onChange={event => {
          const raw = event.target.value;
          setDraft(raw);
          const number = Number(raw);
          if (raw.trim() && Number.isFinite(number) && (!integer || Number.isInteger(number)) && number >= min && number <= max) {
            onValue(number);
          }
        }}
        onBlur={() => {
          focused.current = false;
          if (!valid) setDraft(String(value));
          onCommit();
        }}
      />
    </label>
  );
}

function TextColor({
  value,
  disabled,
  onValue,
  onCommit,
  label = 'Text color',
  swatches,
}: {
  value: string;
  disabled: boolean;
  onValue: (value: string) => void;
  onCommit: () => void;
  label?: string;
  swatches?: string[];
}) {
  const [draft, setDraft] = useState(value);
  const [picking, setPicking] = useState(false);
  const [pickError, setPickError] = useState('');
  const Picker =
    typeof window === 'undefined'
      ? undefined
      : (window as Window & { EyeDropper?: new () => { open: () => Promise<{ sRGBHex: string }> } }).EyeDropper;
  useEffect(() => setDraft(value), [value]);
  const valid = /^#[0-9a-f]{6}$/i.test(draft);
  return (
    <div className="type-color" role="group" aria-label={label}>
      <div className="flex items-center justify-between gap-1">
        <span>{label}</span>
        {swatches && swatches.length > 0 && (
          <div className="flex items-center gap-1">
            {swatches.map(hex => (
              <button
                key={hex}
                type="button"
                disabled={disabled}
                aria-label={`${label} swatch ${hex}`}
                title={`Apply ${hex}`}
                onClick={() => {
                  onValue(hex);
                  onCommit();
                }}
                style={{
                  width: 14,
                  height: 14,
                  minWidth: 14,
                  minHeight: 14,
                  padding: 0,
                  borderRadius: 3,
                  background: hex,
                  border: value.toLowerCase() === hex.toLowerCase() ? '2px solid #E11D48' : '1px solid #3F4656',
                }}
              />
            ))}
          </div>
        )}
      </div>
      <div className="type-color-controls">
        <input
          aria-label={`Typography ${label.toLowerCase()}`}
          title={label}
          type="color"
          value={value}
          disabled={disabled}
          onChange={event => onValue(event.target.value)}
          onBlur={onCommit}
        />
        <input
          aria-label={`${label} hex`}
          title={`${label} hex`}
          value={draft}
          maxLength={7}
          disabled={disabled}
          aria-invalid={!valid}
          onChange={event => {
            const next = event.target.value;
            setDraft(next);
            if (/^#[0-9a-f]{6}$/i.test(next)) onValue(next);
          }}
          onBlur={() => {
            if (!valid) setDraft(value);
            onCommit();
          }}
        />
        <button
          type="button"
          aria-label={`Pick ${label.toLowerCase()} from screen`}
          disabled={disabled || picking || !Picker}
          title={Picker ? `Sample ${label.toLowerCase()} from screen (Esc to cancel)` : 'Screen eyedropper is unavailable in this WebView'}
          onClick={async () => {
            if (!Picker || picking) return;
            setPicking(true);
            setPickError('');
            try {
              const result = await new Picker().open();
              if (!/^#[0-9a-f]{6}$/i.test(result.sRGBHex)) throw new Error('The screen picker returned an invalid color.');
              onValue(result.sRGBHex);
              onCommit();
            } catch (error) {
              if ((error as { name?: string })?.name !== 'AbortError') {
                setPickError(error instanceof Error ? error.message : 'Screen color sampling failed.');
              }
            } finally {
              setPicking(false);
            }
          }}
        >
          <Pipette size={14} aria-hidden="true" />
        </button>
      </div>
      {(picking || pickError) && (
        <span className="warning-note" role="status">
          {picking ? 'Pick a screen pixel…' : pickError}
        </span>
      )}
    </div>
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
  onDelete,
  sourceControls,
  sourceOptions,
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
  onDelete: (id: string) => void;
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
  const [caseNotice, setCaseNotice] = useState('');
  const [pendingDraftText, setPendingDraftText] = useState('');
  const caseAction = useRef(0);
  const autoFitTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const ensuringPromiseRef = useRef<Promise<Dialogue | null> | null>(null);
  const resolvedDialogueRef = useRef<Dialogue | null>(null);
  const queuedPatchRef = useRef<Partial<Dialogue> | null>(null);
  const anchorRef = useRef(draftAnchorKey);
  anchorRef.current = draftAnchorKey;
  const caseTarget = useRef(selected?.id);
  caseTarget.current = selected?.id;

  useEffect(() => {
    caseAction.current++;
    setCaseNotice('');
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
      setCaseNotice('');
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

  const bumpSize = (delta: number) => {
    if (!effectiveTarget) {
      if (canDraftNew) change(manualFontSizePatch(text, text.size + delta), true);
      return;
    }
    const current = session.getSnapshot().drafts[effectiveTarget.id] ?? effectiveTarget;
    session.edit(effectiveTarget.id, manualFontSizePatch(current, current.size + delta));
    commit();
  };

  const currentFont = catalogWithStandard.find(font => font.family === text?.family);
  const supportsBold = Boolean((style.italic ? currentFont?.italicWeights : currentFont?.weights)?.includes(700));
  const layer = effectiveTarget ? live.layers[effectiveTarget.id] : null;
  const strokeWidthVal = Number(style.stroke_width ?? 2);
  const lineHeightVal = Number(style.line_height ?? 1.15);

  const fitText = (preset?: 'manga') => {
    if (!effectiveTarget) return;
    const id = text.id;
    setCaseNotice('Checking safe text fit…');
    void session
      .fitInsideBubble(id, preset)
      .then(notice => {
        if (caseTarget.current === id) setCaseNotice(notice ?? '');
      })
      .catch(() => {
        if (caseTarget.current === id) setCaseNotice('Could not fit text. The previous layout was kept.');
      });
  };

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
        {sourceOptions}
      </div>

      {/* 2. Always-Visible Typography & Lettering Controls */}
      <div className="property-fields border-t border-[#222633] pt-2.5 flex flex-col gap-2">
        <div className="text-[10px] font-bold uppercase tracking-[0.08em] text-[#8A909E]">
          Typography &amp; Lettering
        </div>
        {fontError && (
          <p role="alert" className="warning-note">
            {fontError}
          </p>
        )}
        {!selectedText && !canDraftNew && (
          <p className="section-note m-0">
            Click any cleaned bubble or draw a box with T to type &amp; style text live.
          </p>
        )}

        <div
          key={selectedText?.id ?? (canDraftNew ? 'drafting-bubble' : 'no-dialogue')}
          className={`typography-fields${selectedText || canDraftNew ? '' : ' is-disabled'}`}
          aria-disabled={disabled}
        >
          <FontBrowser
            fonts={catalogWithStandard}
            value={text.family}
            disabled={disabled}
            onSelect={family => change({ family }, true)}
          />

          {/* Auto-Fit to Bubble + Font Size Slider & Numeric */}
          <div className="flex flex-col gap-1.5">
            <div className="type-quick-actions" role="group" aria-label="Automatic text layout">
              <button
                type="button"
                aria-label="Auto Fit to Bubble"
                title="Automatically fit text inside bubble"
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
                <Scaling size={13} aria-hidden="true" /> Auto-Fit to Bubble
              </button>
              <button
                type="button"
                aria-label="Auto Width"
                aria-pressed={Boolean(style.auto_width)}
                disabled={disabled}
                onClick={() => changeStyle({ auto_width: !style.auto_width }, true)}
                title="Fit text width inside safe box"
              >
                <MoveHorizontal size={13} aria-hidden="true" /> Auto Width
              </button>
              <button
                type="button"
                title="Apply bold italic manga lettering"
                disabled={disabled || !text.text.trim()}
                onClick={() => fitText('manga')}
              >
                <Type size={13} aria-hidden="true" /> Manga
              </button>
            </div>

            <div className="flex items-center gap-2">
              <input
                type="range"
                aria-label="Font size slider"
                min={10}
                max={48}
                step={1}
                disabled={disabled}
                value={Math.max(10, Math.min(48, Math.round(text.size)))}
                onChange={event => change(manualFontSizePatch(text, Number(event.target.value)))}
                onPointerUp={commit}
                onBlur={commit}
                className="flex-1 accent-[#E11D48] h-1.5"
              />
              <div className="size-stepper shrink-0">
                <button
                  type="button"
                  disabled={disabled || text.size <= 8}
                  aria-label="Decrease requested font size"
                  title="Decrease font size"
                  onClick={() => bumpSize(-1)}
                >
                  −
                </button>
                <NativeNumber
                  label="Font size (px)"
                  icon={<Type size={12} />}
                  value={text.size}
                  min={8}
                  max={144}
                  disabled={disabled}
                  onValue={size => change(manualFontSizePatch(text, size))}
                  onCommit={commit}
                />
                <button
                  type="button"
                  disabled={disabled || text.size >= 144}
                  aria-label="Increase requested font size"
                  title="Increase font size"
                  onClick={() => bumpSize(1)}
                >
                  +
                </button>
              </div>
            </div>
          </div>

          {/* Line Height Slider + Numeric */}
          <div className="flex items-center gap-2">
            <span className="text-[11px] text-[#9CA3AF] shrink-0">Line height</span>
            <input
              type="range"
              aria-label="Line height slider"
              min={1.0}
              max={1.8}
              step={0.05}
              disabled={disabled}
              value={Math.max(1.0, Math.min(1.8, lineHeightVal))}
              onChange={event => changeStyle({ line_height: Number(event.target.value) })}
              onPointerUp={commit}
              onBlur={commit}
              className="flex-1 accent-[#E11D48] h-1.5"
            />
            <div className="w-[74px] shrink-0">
              <NativeNumber
                label="Line height"
                icon={<ArrowDownUp size={12} />}
                value={lineHeightVal}
                min={0.5}
                max={3}
                integer={false}
                disabled={disabled}
                onValue={line_height => changeStyle({ line_height })}
                onCommit={commit}
              />
            </div>
          </div>

          {/* Bold, Italic, Case, Alignment */}
          <div className="type-format-row">
            <div className="type-quick-actions" role="group" aria-label="Dialogue emphasis and letter case">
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
              {(['upper', 'title', 'lower'] as const).map((mode, index) => (
                <button
                  key={mode}
                  type="button"
                  disabled={disabled}
                  aria-label={`${['Uppercase', 'Title case', 'Lowercase'][index]} dialogue`}
                  title={['UPPERCASE', 'Title Case', 'lowercase'][index]}
                  onClick={() => {
                    if (!selectedText) return;
                    const action = ++caseAction.current;
                    const id = text.id;
                    setCaseNotice('Checking case fit…');
                    void session
                      .transformCase(id, mode)
                      .then(notice => {
                        if (caseAction.current === action && caseTarget.current === id) setCaseNotice(notice ?? '');
                      })
                      .catch(() => {
                        if (caseAction.current === action && caseTarget.current === id) {
                          setCaseNotice('Case change was not applied.');
                        }
                      });
                  }}
                >
                  {['AA', 'Aa', 'aa'][index]}
                </button>
              ))}
            </div>
            <div className="type-quick-actions" role="group" aria-label="Text alignment">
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

          {caseNotice && (
            <p role="status" className="section-note m-0">
              {caseNotice}
            </p>
          )}

          {/* Colors + Stroke Width (Always Visible) */}
          <div className="type-metrics">
            <TextColor
              label="Text color"
              swatches={['#111111', '#ffffff']}
              value={text.color}
              disabled={disabled}
              onValue={color => change({ color })}
              onCommit={commit}
            />
            <TextColor
              label="Stroke color"
              swatches={['#ffffff', '#111111']}
              value={style.stroke_color ?? '#ffffff'}
              disabled={disabled}
              onValue={stroke_color => changeStyle({ stroke_color })}
              onCommit={commit}
            />
          </div>

          <div className="flex items-center gap-2">
            <span className="text-[11px] text-[#9CA3AF] shrink-0">Stroke</span>
            <input
              type="range"
              aria-label="Stroke width slider"
              min={0}
              max={8}
              step={0.5}
              disabled={disabled}
              value={Math.max(0, Math.min(8, strokeWidthVal))}
              onChange={event => changeStyle({ stroke_width: Number(event.target.value) })}
              onPointerUp={commit}
              onBlur={commit}
              className="flex-1 accent-[#E11D48] h-1.5"
            />
            <div className="w-[74px] shrink-0">
              <NativeNumber
                label="Stroke width (px)"
                value={strokeWidthVal}
                min={0}
                max={12}
                integer={false}
                disabled={disabled}
                onValue={stroke_width => changeStyle({ stroke_width })}
                onCommit={commit}
              />
            </div>
          </div>

          {/* Fine Position Nudge */}
          <div className="type-position">
            <span>Position</span>
            <div className="type-quick-actions" role="group" aria-label="Nudge dialogue position">
              {([
                ['Left', -1, 0, ChevronLeft],
                ['Up', 0, -1, ChevronUp],
                ['Down', 0, 1, ChevronDown],
                ['Right', 1, 0, ChevronRight],
              ] as const).map(([label, dx, dy, Icon]) => (
                <button
                  key={label}
                  type="button"
                  disabled={disabled}
                  aria-label={`Nudge dialogue ${label.toLowerCase()}`}
                  title={`${label}: 1px · Shift: 10px`}
                  onClick={event => {
                    if (!selectedText) return;
                    void session.nudge(text.id, dx * (event.shiftKey ? 10 : 1), dy * (event.shiftKey ? 10 : 1)).catch(() => {});
                  }}
                >
                  <Icon size={13} aria-hidden="true" />
                </button>
              ))}
              <button
                type="button"
                disabled={disabled}
                aria-label={text.bubble_id ? 'Center in bubble' : 'Center in page'}
                title={text.bubble_id ? 'Center within the linked bubble' : 'Center within the page'}
                onClick={() => {
                  if (!selectedText) return;
                  void session.center(text.id).catch(() => {});
                }}
              >
                <LocateFixed size={13} aria-hidden="true" />
              </button>
            </div>
          </div>

          {layer?.overflow && (
            <button type="button" className="studio-action" disabled={disabled} onClick={() => fitText()}>
              Fit text safely
            </button>
          )}

          <div className="control-pair">
            <button
              type="button"
              disabled={disabled}
              onClick={() => {
                if (selectedText) session.copyStyle(text.id);
              }}
            >
              Copy Style
            </button>
            <button
              type="button"
              disabled={disabled || !live.copiedStyle}
              onClick={() => {
                if (selectedText) void session.pasteStyle(text.id).catch(() => {});
              }}
            >
              Paste Style
            </button>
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
          <button
            type="button"
            className="studio-action"
            disabled={disabled || !selectedText}
            onClick={() => {
              if (selectedText) onDelete(text.id);
            }}
          >
            Delete text layer
          </button>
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
