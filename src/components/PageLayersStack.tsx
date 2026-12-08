import { useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  Eye,
  EyeOff,
  Image as ImageIcon,
  Layers,
  Lock,
  MessageSquare,
  Sparkles,
  Trash2,
  Type,
  Unlock,
  X,
} from 'lucide-react';
import type { Bubble, Dialogue, TextRegion } from '../api';
import type { TypographySession } from '../ui/typography';

export interface PageLayersStackProps {
  bubbles: Bubble[];
  dialogues: Dialogue[];
  textRegions?: TextRegion[];
  typography?: TypographySession;
  selectedBubbleIds: Set<string>;
  selectedDialogueId: string | null;
  showTypography: boolean;
  onToggleTypography: () => void;
  showBoxes: boolean;
  onToggleBoxes: () => void;
  showWorking: boolean;
  onToggleWorking: () => void;
  showMask: boolean;
  onToggleMask: () => void;
  artworkLocked: boolean;
  onToggleArtworkLock: () => void;
  layerOpacity: { working: number; mask: number; original: number };
  onLayerOpacityChange: (key: 'working' | 'mask' | 'original', value: number) => void;
  onSelectBubble: (bubbleId: string) => void;
  onSelectDialogue: (dialogueId: string) => void;
  onReorderBubble?: (bubbleId: string, direction: 'up' | 'down') => void;
  onDeleteBubble?: (bubbleId: string) => void;
  onDeleteDialogue?: (dialogueId: string) => void;
  onToggleDialogueVisible?: (dialogueId: string, nextVisible: boolean) => void;
  disabled?: boolean;
  compact?: boolean;
}

export function PageLayersStack({
  bubbles,
  dialogues,
  textRegions = [],
  typography,
  selectedBubbleIds,
  selectedDialogueId,
  showTypography,
  onToggleTypography,
  showBoxes,
  onToggleBoxes,
  showWorking,
  onToggleWorking,
  showMask,
  onToggleMask,
  artworkLocked,
  onToggleArtworkLock,
  layerOpacity,
  onLayerOpacityChange,
  onSelectBubble,
  onSelectDialogue,
  onReorderBubble,
  onDeleteBubble,
  onDeleteDialogue,
  onToggleDialogueVisible,
  disabled = false,
  compact = false,
}: PageLayersStackProps) {
  const [openGroups, setOpenGroups] = useState<{
    translated: boolean;
    bubbles: boolean;
    inpainting: boolean;
    base: boolean;
  }>({
    translated: false,
    bubbles: true,
    inpainting: true,
    base: compact,
  });

  const toggleGroup = (key: keyof typeof openGroups) =>
    setOpenGroups(prev => ({ ...prev, [key]: !prev[key] }));

  const activeBubbles = bubbles.filter(b => !b.excluded);
  const cleanedBubbles = activeBubbles.filter(b => b.cleaning === 'Cleaned');
  const translatedDialogues = dialogues.filter(d => d.text.trim().length > 0);
  const totalTargets = Math.max(activeBubbles.length, dialogues.length);
  const liveDrafts = typography?.getSnapshot().drafts ?? {};

  const getBubblePreview = (bubble: Bubble, index: number): string => {
    const linkedDlg = dialogues.find(d => d.bubble_id === bubble.id);
    const liveText = linkedDlg ? (liveDrafts[linkedDlg.id]?.text ?? linkedDlg.text) : '';
    if (liveText && liveText.trim()) return liveText.trim();
    const linkedSrc = textRegions.find(r => r.bubbleId === bubble.id && r.text?.trim());
    if (linkedSrc?.text?.trim()) return linkedSrc.text.trim();
    return `Bubble #${index + 1}`;
  };

  return (
    <div className="hf-layers-stack" role="region" aria-label="Page layers">
      {/* 1. Translated Text Layer Group */}
      <div className={`hf-layer-group ${openGroups.translated ? 'is-open' : ''}`}>
        <div className="hf-layer-group-head">
          <button
            type="button"
            className={`hf-layer-eye ${showTypography ? 'is-visible' : ''}`}
            aria-label={showTypography ? 'Hide Translated Text layer' : 'Show Translated Text layer'}
            aria-pressed={showTypography}
            onClick={onToggleTypography}
            title={showTypography ? 'Hide Translated Text' : 'Show Translated Text'}
          >
            {showTypography ? <Eye size={13} strokeWidth={1.75} /> : <EyeOff size={13} strokeWidth={1.75} />}
          </button>

          <button
            type="button"
            className="hf-layer-group-toggle"
            aria-expanded={openGroups.translated}
            onClick={() => toggleGroup('translated')}
          >
            <Type size={13} strokeWidth={1.75} className="hf-layer-group-icon" aria-hidden="true" />
            <span className="hf-layer-group-copy">
              <span className="hf-layer-group-title">Translated Text</span>
              <span className="hf-layer-group-sub">
                {translatedDialogues.length}/{totalTargets} Translated
              </span>
            </span>
            <ChevronDown size={13} strokeWidth={1.75} className="hf-layer-group-chevron" aria-hidden="true" />
          </button>
        </div>

        {openGroups.translated && (
          <div className="hf-layer-group-body">
            {dialogues.length === 0 ? (
              <div className="hf-layer-empty">Belum ada layer teks terjemahan di halaman ini.</div>
            ) : (
              dialogues.map((dlg, idx) => {
                const text = (liveDrafts[dlg.id]?.text ?? dlg.text).trim();
                const isSelected = selectedDialogueId === dlg.id;
                return (
                  <div key={dlg.id} className={`hf-layer-item ${isSelected ? 'is-selected' : ''}`}>
                    <button
                      type="button"
                      className="hf-layer-item-eye"
                      aria-label={dlg.visible ? `Hide text #${idx + 1}` : `Show text #${idx + 1}`}
                      disabled={disabled}
                      onClick={() => onToggleDialogueVisible?.(dlg.id, !dlg.visible)}
                    >
                      {dlg.visible ? <Eye size={12} /> : <EyeOff size={12} />}
                    </button>
                    <button
                      type="button"
                      className="hf-layer-item-main"
                      onClick={() => onSelectDialogue(dlg.id)}
                    >
                      <span className={`hf-layer-num ${isSelected ? 'is-selected' : ''}`}>{idx + 1}</span>
                      <span className="hf-layer-item-label">{text || 'Empty dialogue'}</span>
                    </button>
                    {onDeleteDialogue && (
                      <button
                        type="button"
                        className="hf-layer-item-action is-danger"
                        aria-label={`Delete translated text #${idx + 1}`}
                        title="Hapus teks terjemahan"
                        disabled={disabled || Boolean(dlg.locked)}
                        onClick={() => onDeleteDialogue(dlg.id)}
                      >
                        <Trash2 size={12} />
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>

      {/* 2. Speech Bubbles Layer Group */}
      <div className={`hf-layer-group ${openGroups.bubbles ? 'is-open' : ''}`}>
        <div className="hf-layer-group-head">
          <button
            type="button"
            className={`hf-layer-eye ${showBoxes ? 'is-visible' : ''}`}
            aria-label={showBoxes ? 'Hide Speech Bubbles overlay' : 'Show Speech Bubbles overlay'}
            aria-pressed={showBoxes}
            onClick={onToggleBoxes}
            title={showBoxes ? 'Hide Speech Bubbles' : 'Show Speech Bubbles'}
          >
            {showBoxes ? <Eye size={13} strokeWidth={1.75} /> : <EyeOff size={13} strokeWidth={1.75} />}
          </button>

          <button
            type="button"
            className="hf-layer-group-toggle"
            aria-expanded={openGroups.bubbles}
            onClick={() => toggleGroup('bubbles')}
          >
            <MessageSquare size={13} strokeWidth={1.75} className="hf-layer-group-icon" aria-hidden="true" />
            <span className="hf-layer-group-copy">
              <span className="hf-layer-group-title">Speech Bubbles</span>
              <span className="hf-layer-group-sub">
                {activeBubbles.length} {activeBubbles.length === 1 ? 'Bubble' : 'Bubbles'}
              </span>
            </span>
            <ChevronDown size={13} strokeWidth={1.75} className="hf-layer-group-chevron" aria-hidden="true" />
          </button>
        </div>

        {openGroups.bubbles && (
          <div className="hf-layer-group-body">
            {activeBubbles.length === 0 ? (
              <div className="hf-layer-empty">Belum ada bubble terdeteksi. Jalankan Auto-Clean atau gambar kotak manual.</div>
            ) : (
              activeBubbles.map((bubble, idx) => {
                const isSelected = selectedBubbleIds.has(bubble.id);
                const label = getBubblePreview(bubble, idx);
                return (
                  <div key={bubble.id} className={`hf-layer-item ${isSelected ? 'is-selected' : ''}`}>
                    <button
                      type="button"
                      className="hf-layer-item-main"
                      onClick={() => onSelectBubble(bubble.id)}
                    >
                      <span className={`hf-layer-num ${isSelected ? 'is-selected' : ''}`}>{idx + 1}</span>
                      <span className="hf-layer-item-label">{label}</span>
                    </button>
                    <div className="hf-layer-item-actions">
                      {onReorderBubble && (
                        <>
                          <button
                            type="button"
                            className="hf-layer-item-action"
                            aria-label={`Move Bubble #${idx + 1} up`}
                            title="Naikkan urutan baca"
                            disabled={disabled || idx === 0}
                            onClick={() => onReorderBubble(bubble.id, 'up')}
                          >
                            <ArrowUp size={11} />
                          </button>
                          <button
                            type="button"
                            className="hf-layer-item-action"
                            aria-label={`Move Bubble #${idx + 1} down`}
                            title="Turunkan urutan baca"
                            disabled={disabled || idx === activeBubbles.length - 1}
                            onClick={() => onReorderBubble(bubble.id, 'down')}
                          >
                            <ArrowDown size={11} />
                          </button>
                        </>
                      )}
                      {onDeleteBubble && (
                        <button
                          type="button"
                          className="hf-layer-item-action is-danger"
                          aria-label={`Delete Bubble #${idx + 1}`}
                          title="Hapus bubble & pulihkan area asli"
                          disabled={disabled}
                          onClick={() => onDeleteBubble(bubble.id)}
                        >
                          <X size={12} />
                        </button>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>

      {/* 3. AI Inpainting / Clean Patches Layer Group */}
      <div className={`hf-layer-group ${openGroups.inpainting ? 'is-open' : ''}`}>
        <div className="hf-layer-group-head">
          <button
            type="button"
            className={`hf-layer-eye ${showWorking ? 'is-visible' : ''}`}
            aria-label={showWorking ? 'Hide AI Inpainting layer' : 'Show AI Inpainting layer'}
            aria-pressed={showWorking}
            onClick={onToggleWorking}
            title={showWorking ? 'Hide AI Inpainting' : 'Show AI Inpainting'}
          >
            {showWorking ? <Eye size={13} strokeWidth={1.75} /> : <EyeOff size={13} strokeWidth={1.75} />}
          </button>

          <button
            type="button"
            className="hf-layer-group-toggle"
            aria-expanded={openGroups.inpainting}
            onClick={() => toggleGroup('inpainting')}
          >
            <Sparkles size={13} strokeWidth={1.75} className="hf-layer-group-icon" aria-hidden="true" />
            <span className="hf-layer-group-copy">
              <span className="hf-layer-group-title">AI Inpainting</span>
              <span className="hf-layer-group-sub">
                {cleanedBubbles.length} {cleanedBubbles.length === 1 ? 'Patch' : 'Patches'} · {layerOpacity.working}%
              </span>
            </span>
            <ChevronDown size={13} strokeWidth={1.75} className="hf-layer-group-chevron" aria-hidden="true" />
          </button>
        </div>

        {openGroups.inpainting && (
          <div className="hf-layer-group-body">
            <div className="hf-layer-opacity-bar">
              <span>Opacity</span>
              <input
                type="range"
                min={0}
                max={100}
                value={layerOpacity.working}
                aria-label="AI Inpainting opacity"
                onChange={e => onLayerOpacityChange('working', Number(e.target.value))}
              />
              <span className="hf-layer-opacity-val">{layerOpacity.working}%</span>
            </div>

            {cleanedBubbles.length === 0 ? (
              <div className="hf-layer-empty">Belum ada patch inpainting aktif.</div>
            ) : (
              cleanedBubbles.map(bubble => {
                const bubbleIdx = activeBubbles.findIndex(b => b.id === bubble.id);
                const num = bubbleIdx >= 0 ? bubbleIdx + 1 : 1;
                const isSelected = selectedBubbleIds.has(bubble.id);
                return (
                  <div key={bubble.id} className={`hf-layer-item ${isSelected ? 'is-selected' : ''}`}>
                    <span className="hf-layer-patch-dot" aria-hidden="true" />
                    <button
                      type="button"
                      className="hf-layer-item-main"
                      onClick={() => onSelectBubble(bubble.id)}
                    >
                      <span className={`hf-layer-num ${isSelected ? 'is-selected' : ''}`}>{num}</span>
                      <span className="hf-layer-item-label">Bubble #{num}</span>
                    </button>
                    {onDeleteBubble && (
                      <button
                        type="button"
                        className="hf-layer-item-action is-danger"
                        aria-label={`Remove inpaint patch Bubble #${num}`}
                        title="Hapus patch & kembalikan gambar asli"
                        disabled={disabled}
                        onClick={() => onDeleteBubble(bubble.id)}
                      >
                        <X size={12} />
                      </button>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>

      {/* 4. Manual Heal Mask & Base Artwork */}
      <div className={`hf-layer-group ${openGroups.base ? 'is-open' : ''}`}>
        <div className="hf-layer-group-head">
          <button
            type="button"
            className={`hf-layer-eye ${showMask ? 'is-visible' : ''}`}
            aria-label={showMask ? 'Hide Manual Heal Mask' : 'Show Manual Heal Mask'}
            aria-pressed={showMask}
            onClick={onToggleMask}
            title="Toggle Manual Heal Mask"
          >
            {showMask ? <Eye size={13} strokeWidth={1.75} /> : <EyeOff size={13} strokeWidth={1.75} />}
          </button>

          <button
            type="button"
            className="hf-layer-group-toggle"
            aria-expanded={openGroups.base}
            onClick={() => toggleGroup('base')}
          >
            <Layers size={13} strokeWidth={1.75} className="hf-layer-group-icon" aria-hidden="true" />
            <span className="hf-layer-group-copy">
              <span className="hf-layer-group-title">Mask &amp; Base Artwork</span>
              <span className="hf-layer-group-sub">
                Mask {layerOpacity.mask}% · Raw {layerOpacity.original}%
              </span>
            </span>
            <ChevronDown size={13} strokeWidth={1.75} className="hf-layer-group-chevron" aria-hidden="true" />
          </button>
        </div>

        {openGroups.base && (
          <div className="hf-layer-group-body">
            <div className="hf-layer-opacity-bar">
              <span>Heal Mask</span>
              <input
                type="range"
                min={0}
                max={100}
                value={layerOpacity.mask}
                aria-label="Manual Heal Mask opacity"
                onChange={e => onLayerOpacityChange('mask', Number(e.target.value))}
              />
              <span className="hf-layer-opacity-val">{layerOpacity.mask}%</span>
            </div>

            <div className="hf-layer-base-row">
              <span className="hf-layer-base-ident">
                <ImageIcon size={12} strokeWidth={1.75} aria-hidden="true" />
                <span>Original Raw Scan</span>
              </span>
              <button
                type="button"
                className={`hf-layer-item-action ${artworkLocked ? 'is-active' : ''}`}
                aria-label={artworkLocked ? 'Unlock artwork' : 'Lock artwork'}
                aria-pressed={artworkLocked}
                title={artworkLocked ? 'Artwork terkunci' : 'Kunci artwork asli'}
                disabled={disabled}
                onClick={onToggleArtworkLock}
              >
                {artworkLocked ? <Lock size={12} /> : <Unlock size={12} />}
              </button>
            </div>
            <div className="hf-layer-opacity-bar">
              <span>Raw Opacity</span>
              <input
                type="range"
                min={0}
                max={100}
                value={layerOpacity.original}
                aria-label="Original Raw Scan opacity"
                onChange={e => onLayerOpacityChange('original', Number(e.target.value))}
              />
              <span className="hf-layer-opacity-val">{layerOpacity.original}%</span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
