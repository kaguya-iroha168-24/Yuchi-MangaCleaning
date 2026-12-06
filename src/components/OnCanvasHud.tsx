import { useEffect, useRef, useState } from 'react';
import { Check, Maximize2, Sparkles } from 'lucide-react';
import type { Dialogue, TypographyRender } from '../api';
import type { TypographySession } from '../ui/typography';
import { HfButton, HfStatusChip } from './ui/HyperFlowControls';

export function OnCanvasHud({
  badgeLabel,
  sourceText,
  onSourceChange,
  onSourceFocus,
  onSourceBlur,
  dialogue,
  liveDialogue,
  liveLayer,
  session,
  isApproved,
  isOverflow,
  disabled,
  canPolish,
  polishBusy,
  expandBusy,
  canDraftEmpty,
  draftAnchorKey,
  onEnsureDialogue,
  onPolish,
  onAutoFit,
  onApprove,
  onTextEdited,
}: {
  badgeLabel: string;
  sourceText: string;
  onSourceChange?: (val: string) => void;
  onSourceFocus?: () => void;
  onSourceBlur?: () => void;
  dialogue: Dialogue | null;
  liveDialogue: Dialogue | null;
  liveLayer?: TypographyRender | null;
  session: TypographySession;
  boxBounds?: [number, number] | null;
  isApproved: boolean;
  isOverflow: boolean;
  disabled: boolean;
  canPolish: boolean;
  polishBusy?: boolean;
  expandBusy?: boolean;
  canDraftEmpty: boolean;
  draftAnchorKey: string | null;
  onEnsureDialogue?: (
    initialPatch: Partial<Dialogue>,
    consumeQueuedPatch?: () => Partial<Dialogue> | null,
  ) => Promise<Dialogue | null>;
  onPolish?: () => void;
  onAutoFit?: () => void;
  onApprove: () => void;
  onTextEdited?: () => void;
}) {
  const [draftText, setDraftText] = useState('');
  const [editingSource, setEditingSource] = useState(false);
  const pendingPatchRef = useRef<Partial<Dialogue> | null>(null);
  const creatingRef = useRef(false);

  useEffect(() => {
    setDraftText('');
    setEditingSource(false);
    pendingPatchRef.current = null;
    creatingRef.current = false;
  }, [draftAnchorKey, dialogue?.id]);

  const active = liveDialogue ?? dialogue;
  const textValue = active ? active.text : draftText;
  const hasText = textValue.trim().length > 0;
  const effectiveOverflow = isOverflow || Boolean(liveLayer?.overflow);
  const fittedPx = liveLayer && !liveLayer.overflow && liveLayer.effectiveSize ? Math.round(liveLayer.effectiveSize) : null;

  const statusChip = effectiveOverflow
    ? { variant: 'err' as const, label: 'Overflow' }
    : isApproved
      ? { variant: 'ok' as const, label: fittedPx ? `Fit ${fittedPx}px` : 'Approved' }
      : hasText
        ? { variant: 'ok' as const, label: fittedPx ? `Fit ${fittedPx}px` : 'Ready' }
        : { variant: 'warn' as const, label: 'Draft' };

  const handleTextChange = (nextText: string) => {
    onTextEdited?.();
    if (active) {
      // Keep backend Pillow renderer as the single source of truth for auto-fit sizing
      session.edit(active.id, { text: nextText });
      return;
    }

    if (!canDraftEmpty || !onEnsureDialogue) return;
    setDraftText(nextText);
    pendingPatchRef.current = { text: nextText };
    if (!creatingRef.current) {
      creatingRef.current = true;
      void onEnsureDialogue({ text: nextText }, () => {
        const queued = pendingPatchRef.current;
        pendingPatchRef.current = null;
        return queued;
      }).finally(() => {
        creatingRef.current = false;
      });
    }
  };

  return (
    <section
      className="hf-oncanvas-hud"
      aria-label="On-canvas quick edit HUD"
      onPointerDown={e => e.stopPropagation()}
    >
      <div className="hf-hud-header">
        <div className="hf-hud-ident">
          <span className="hf-hud-badge">{badgeLabel}</span>
          {onSourceChange && editingSource ? (
            <input
              type="text"
              aria-label="Source OCR text"
              value={sourceText}
              autoFocus
              disabled={disabled}
              onFocus={onSourceFocus}
              onBlur={() => {
                onSourceBlur?.();
                setEditingSource(false);
              }}
              onChange={e => onSourceChange(e.target.value)}
              onKeyDown={e => {
                if (e.key === 'Enter' || e.key === 'Escape') {
                  e.currentTarget.blur();
                }
              }}
              style={{
                flex: 1,
                minWidth: 0,
                height: 24,
                padding: '0 6px',
                borderRadius: 6,
                background: 'var(--bg-canvas)',
                border: '1px solid var(--border-control)',
                color: 'var(--text-primary)',
                fontSize: 12,
              }}
            />
          ) : (
            <button
              type="button"
              className="hf-hud-source"
              onClick={() => { if (onSourceChange) setEditingSource(true); }}
              title={sourceText ? `Original OCR: ${sourceText} (click to edit)` : 'Click to edit original OCR text'}
              style={{
                background: 'transparent',
                border: 0,
                padding: 0,
                cursor: onSourceChange ? 'text' : 'default',
                textAlign: 'left',
              }}
            >
              {sourceText || 'Original OCR · Click to add'}
            </button>
          )}
        </div>

        <HfStatusChip variant={statusChip.variant} label={statusChip.label} />
      </div>

      <textarea
        id="typography-text"
        className="hf-hud-textarea"
        aria-label="Translated dialogue text"
        value={textValue}
        disabled={disabled || (!active && !canDraftEmpty)}
        placeholder="Type translation here… (Ctrl+Enter to approve & next)"
        onChange={e => handleTextChange(e.target.value)}
        onBlur={() => {
          if (active) void session.flush();
        }}
        onKeyDown={e => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            onApprove();
          } else if (e.key === 'Escape') {
            e.preventDefault();
            e.currentTarget.blur();
          }
        }}
      />

      <div className="hf-hud-actions">
        <div className="hf-hud-actions-left">
          <HfButton
            variant="secondary"
            disabled={disabled || !canPolish || polishBusy}
            onClick={onPolish}
            title="Translate or polish active bubble with AI"
          >
            <Sparkles size={14} strokeWidth={1.5} aria-hidden="true" />
            <span>{polishBusy ? 'Polishing…' : 'AI Polish'}</span>
          </HfButton>
          <HfButton
            variant="secondary"
            disabled={disabled || !onAutoFit || expandBusy}
            onClick={onAutoFit}
            title="Fit text cleanly inside bubble without resizing box"
          >
            <Maximize2 size={14} strokeWidth={1.5} aria-hidden="true" />
            <span>Auto-Fit</span>
          </HfButton>
        </div>

        {/* Strictly 1 Primary Vermilion CTA on Typeset screen */}
        <HfButton
          variant="primary"
          shortcut="Ctrl+↵"
          disabled={disabled}
          onClick={onApprove}
          title="Render text, mark Approved, and jump to next bubble (Ctrl+Enter)"
        >
          <Check size={14} strokeWidth={2} aria-hidden="true" />
          <span>Approve</span>
        </HfButton>
      </div>
    </section>
  );
}
