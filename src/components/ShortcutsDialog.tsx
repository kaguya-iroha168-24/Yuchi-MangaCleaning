import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Search, X } from 'lucide-react';
import {
  DEFAULT_SHORTCUT_BINDINGS,
  DEFAULT_SHORTCUT_ITEMS,
} from '../utils/settingsStorage';

export interface ShortcutsDialogProps {
  bindings: Record<string, string>;
  onChangeBindings: (next: Record<string, string>) => void;
  onClose: () => void;
}

const MODIFIER_KEYS = new Set(['Control', 'Shift', 'Alt', 'Meta']);

function formatRecordedShortcut(event: KeyboardEvent): string | null {
  if (MODIFIER_KEYS.has(event.key)) return null;
  const parts: string[] = [];
  if (event.ctrlKey || event.metaKey) parts.push('Ctrl');
  if (event.shiftKey) parts.push('Shift');
  if (event.altKey) parts.push('Alt');

  let keyLabel = event.key;
  if (event.code === 'Space' || keyLabel === ' ') {
    keyLabel = 'Space';
  } else if (keyLabel === 'Enter') {
    keyLabel = 'Enter';
  } else if (keyLabel === 'ArrowUp') {
    keyLabel = 'Up';
  } else if (keyLabel === 'ArrowDown') {
    keyLabel = 'Down';
  } else if (keyLabel === 'ArrowLeft') {
    keyLabel = 'Left';
  } else if (keyLabel === 'ArrowRight') {
    keyLabel = 'Right';
  } else if (keyLabel.length === 1) {
    keyLabel = keyLabel.toUpperCase();
  }
  parts.push(keyLabel);
  return parts.join('+');
}

export function ShortcutsDialog({
  bindings,
  onChangeBindings,
  onClose,
}: ShortcutsDialogProps) {
  const [query, setQuery] = useState('');
  const [recordingId, setRecordingId] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const bindingsRef = useRef(bindings);
  bindingsRef.current = bindings;
  const onChangeRef = useRef(onChangeBindings);
  onChangeRef.current = onChangeBindings;
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const recordingRef = useRef(recordingId);
  recordingRef.current = recordingId;

  useEffect(() => {
    searchRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      const activeRec = recordingRef.current;
      if (activeRec) {
        event.preventDefault();
        event.stopPropagation();
        if (event.key === 'Escape') {
          setRecordingId(null);
          return;
        }
        const combo = formatRecordedShortcut(event);
        if (!combo) return;
        const next = { ...bindingsRef.current, [activeRec]: combo };
        onChangeRef.current(next);
        setRecordingId(null);
        return;
      }
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
      }
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, []);

  const filteredItems = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return DEFAULT_SHORTCUT_ITEMS;
    return DEFAULT_SHORTCUT_ITEMS.filter(item => {
      const key = (bindings[item.id] ?? item.defaultKey).toLowerCase();
      return (
        item.label.toLowerCase().includes(q) ||
        item.description.toLowerCase().includes(q) ||
        key.includes(q)
      );
    });
  }, [bindings, query]);

  const handleResetAll = () => {
    setRecordingId(null);
    onChangeBindings({ ...DEFAULT_SHORTCUT_BINDINGS });
  };

  return createPortal(
    <div
      className="hf-subdialog-backdrop"
      data-settings-subdialog-open="true"
      onPointerDown={event => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="hf-subdialog"
        role="dialog"
        aria-modal="true"
        aria-label="Atur pintasan"
      >
        <div className="hf-subdialog-header">
          <h2 className="hf-subdialog-title">Atur pintasan</h2>
          <button
            type="button"
            className="hf-set-icon-btn"
            aria-label="Tutup Atur pintasan"
            onClick={onClose}
          >
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>

        <div className="hf-shortcuts-toolbar">
          <div className="hf-shortcuts-search-wrap">
            <Search size={14} strokeWidth={1.5} className="hf-shortcuts-search-icon" aria-hidden="true" />
            <input
              ref={searchRef}
              type="text"
              className="hf-set-input hf-shortcuts-search-input"
              aria-label="Cari aksi atau pintasan"
              placeholder="Cari aksi atau pintasan..."
              value={query}
              onChange={event => setQuery(event.target.value)}
            />
          </div>
          <button
            type="button"
            className="hf-set-btn hf-set-btn-ghost"
            onClick={handleResetAll}
          >
            Reset semua
          </button>
        </div>

        <div className="hf-shortcuts-list" role="list">
          {filteredItems.map(item => {
            const isRecording = recordingId === item.id;
            const currentKey = bindings[item.id] ?? item.defaultKey;
            return (
              <div
                key={item.id}
                role="listitem"
                className={`hf-shortcut-row ${isRecording ? 'is-recording' : ''}`}
              >
                <div className="hf-shortcut-meta">
                  <span className="hf-shortcut-label">{item.label}</span>
                  <span className="hf-shortcut-desc">{item.description}</span>
                </div>
                <button
                  type="button"
                  className={`hf-shortcut-chip ${isRecording ? 'is-recording' : ''}`}
                  aria-label={`Ubah pintasan ${item.label}`}
                  aria-pressed={isRecording}
                  onClick={() => setRecordingId(prev => (prev === item.id ? null : item.id))}
                >
                  {isRecording ? 'Tekan tombol...' : currentKey}
                </button>
              </div>
            );
          })}
          {filteredItems.length === 0 && (
            <div className="hf-shortcuts-empty">
              Tidak ada pintasan yang cocok dengan “{query.trim()}”.
            </div>
          )}
        </div>

        <div className="hf-subdialog-footer">
          <span className="hf-set-muted-note">Perubahan pintasan tersimpan otomatis</span>
          <button
            type="button"
            className="hf-set-btn hf-set-btn-secondary"
            onClick={onClose}
          >
            Selesai
          </button>
        </div>
      </div>
    </div>,
    window.document.body,
  );
}
