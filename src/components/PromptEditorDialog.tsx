import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { estimatePromptTokens } from '../utils/settingsStorage';

const PROMPT_VARIABLES = ['{source}', '{glossary}', '{speaker}', '{target_lang}'] as const;

export interface PromptEditorDialogProps {
  initialPrompt: string;
  presetDefaultPrompt: string;
  presetName: string;
  onSave: (nextPrompt: string) => void;
  onSaveAsPreset: (name: string, prompt: string) => void;
  onClose: () => void;
}

export function PromptEditorDialog({
  initialPrompt,
  presetDefaultPrompt,
  presetName,
  onSave,
  onSaveAsPreset,
  onClose,
}: PromptEditorDialogProps) {
  const [text, setText] = useState(initialPrompt);
  const [creatingPreset, setCreatingPreset] = useState(false);
  const [newPresetName, setNewPresetName] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const presetInputRef = useRef<HTMLInputElement>(null);
  const onCloseRef = useRef(onClose);
  const onSaveRef = useRef(onSave);
  onCloseRef.current = onClose;
  onSaveRef.current = onSave;
  const textRef = useRef(text);
  textRef.current = text;
  const creatingRef = useRef(creatingPreset);
  creatingRef.current = creatingPreset;

  const tokenCount = useMemo(() => estimatePromptTokens(text), [text]);

  useEffect(() => {
    textareaRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        if (creatingRef.current) {
          setCreatingPreset(false);
          setNewPresetName('');
          textareaRef.current?.focus();
        } else {
          onCloseRef.current();
        }
        return;
      }
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !creatingRef.current) {
        event.preventDefault();
        event.stopPropagation();
        onSaveRef.current(textRef.current);
      }
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, []);

  useEffect(() => {
    if (creatingPreset) {
      presetInputRef.current?.focus();
    }
  }, [creatingPreset]);

  const insertVariable = (token: string) => {
    const el = textareaRef.current;
    if (!el) {
      setText(prev => `${prev}${prev && !prev.endsWith(' ') ? ' ' : ''}${token}`);
      return;
    }
    const start = el.selectionStart ?? text.length;
    const end = el.selectionEnd ?? text.length;
    const next = `${text.slice(0, start)}${token}${text.slice(end)}`;
    setText(next);
    const caret = start + token.length;
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(caret, caret);
    });
  };

  const commitNewPreset = () => {
    const cleanedName = newPresetName.trim();
    const cleanedPrompt = text.trim();
    if (!cleanedName || !cleanedPrompt) return;
    onSaveAsPreset(cleanedName, cleanedPrompt);
    setCreatingPreset(false);
    setNewPresetName('');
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
        aria-label="Editor prompt"
      >
        <div className="hf-subdialog-header">
          <div className="hf-subdialog-title-group">
            <h2 className="hf-subdialog-title">Editor prompt</h2>
            <span className="hf-set-token-pill" aria-label={`${tokenCount} token`}>
              {tokenCount} token
            </span>
          </div>
          <button
            type="button"
            className="hf-set-icon-btn"
            aria-label="Tutup Editor prompt"
            onClick={onClose}
          >
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>

        <div className="hf-subdialog-body">
          <textarea
            ref={textareaRef}
            className="hf-prompt-textarea"
            aria-label="Instruksi prompt terjemahan"
            value={text}
            onChange={event => setText(event.target.value)}
            placeholder="Tulis instruksi gaya bahasa, konsistensi pronomina, dan glosarium karakter..."
            spellCheck={false}
          />

          <div className="hf-prompt-vars-row">
            <span className="hf-prompt-vars-label">Sisipkan variabel</span>
            <div className="hf-prompt-vars-chips">
              {PROMPT_VARIABLES.map(variable => (
                <button
                  key={variable}
                  type="button"
                  className="hf-set-var-chip"
                  onClick={() => insertVariable(variable)}
                >
                  {variable}
                </button>
              ))}
            </div>
          </div>

          {creatingPreset && (
            <div className="hf-prompt-preset-bar">
              <input
                ref={presetInputRef}
                type="text"
                className="hf-set-input"
                aria-label="Nama preset baru"
                placeholder="Nama preset baru (mis. Isekai Komedi)..."
                value={newPresetName}
                onChange={event => setNewPresetName(event.target.value)}
                onKeyDown={event => {
                  if (event.key === 'Enter') {
                    event.preventDefault();
                    commitNewPreset();
                  }
                }}
              />
              <button
                type="button"
                className="hf-set-btn hf-set-btn-secondary"
                disabled={!newPresetName.trim() || !text.trim()}
                onClick={commitNewPreset}
              >
                Buat
              </button>
              <button
                type="button"
                className="hf-set-btn hf-set-btn-ghost"
                onClick={() => {
                  setCreatingPreset(false);
                  setNewPresetName('');
                }}
              >
                Batal
              </button>
            </div>
          )}
        </div>

        <div className="hf-subdialog-footer">
          <button
            type="button"
            className="hf-set-btn hf-set-btn-ghost"
            title={`Kembalikan ke teks preset ${presetName}`}
            onClick={() => setText(presetDefaultPrompt)}
          >
            Reset ke preset
          </button>

          <div className="hf-set-footer-actions">
            <button
              type="button"
              className="hf-set-btn hf-set-btn-secondary"
              onClick={() => setCreatingPreset(prev => !prev)}
            >
              Simpan sebagai preset baru
            </button>
            <button
              type="button"
              className="hf-set-btn hf-set-btn-primary"
              onClick={() => onSave(text)}
            >
              <span>Simpan</span>
              <kbd className="hf-set-kbd on-primary">Ctrl+↵</kbd>
            </button>
          </div>
        </div>
      </div>
    </div>,
    window.document.body,
  );
}
