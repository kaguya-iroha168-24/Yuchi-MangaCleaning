import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Search } from 'lucide-react';
import { HfCommandRow, HfKbd } from './ui/HyperFlowControls';

export interface PaletteCommand {
  id: string;
  group: 'Pipeline' | 'View & Typography' | 'Pages';
  title: string;
  keywords?: string;
  shortcut?: string;
  icon: ReactNode;
  disabled?: boolean;
  run: () => void;
}

const GROUP_ORDER: ReadonlyArray<PaletteCommand['group']> = ['Pipeline', 'View & Typography', 'Pages'];

export function CommandPalette({
  open,
  commands,
  onClose,
}: {
  open: boolean;
  commands: PaletteCommand[];
  onClose: () => void;
}) {
  const [query, setQuery] = useState('');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setSelectedIndex(0);
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [open]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = commands.filter(cmd => {
      if (cmd.disabled) return false;
      if (!q) return true;
      return (
        cmd.title.toLowerCase().includes(q) ||
        cmd.group.toLowerCase().includes(q) ||
        (cmd.keywords?.toLowerCase().includes(q) ?? false)
      );
    });
    return list;
  }, [commands, query]);

  useEffect(() => {
    setSelectedIndex(prev => (filtered.length === 0 ? 0 : Math.min(prev, filtered.length - 1)));
  }, [filtered.length]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex(prev => (filtered.length ? (prev + 1) % filtered.length : 0));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex(prev => (filtered.length ? (prev - 1 + filtered.length) % filtered.length : 0));
      } else if (e.key === 'Enter') {
        e.preventDefault();
        const chosen = filtered[selectedIndex];
        if (chosen) {
          onClose();
          chosen.run();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [open, filtered, selectedIndex, onClose]);

  if (!open) return null;

  let flatIdx = 0;

  return (
    <div
      className="hf-palette-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Command Palette"
      onClick={onClose}
    >
      <div className="hf-palette-modal" onClick={e => e.stopPropagation()}>
        <div className="hf-palette-search">
          <Search size={16} strokeWidth={1.5} style={{ color: 'var(--text-secondary)', flex: 'none' }} aria-hidden="true" />
          <input
            ref={inputRef}
            type="text"
            className="hf-palette-input"
            aria-label="Search commands"
            placeholder="Run a command, switch stage, or jump to a page…"
            value={query}
            onChange={e => {
              setQuery(e.target.value);
              setSelectedIndex(0);
            }}
          />
          <HfKbd>Esc</HfKbd>
        </div>

        <div className="hf-palette-list" role="listbox" aria-label="Commands">
          {filtered.length === 0 ? (
            <div style={{ padding: '24px 12px', textAlign: 'center', fontSize: 12, color: 'var(--text-muted)' }}>
              No matching commands
            </div>
          ) : (
            GROUP_ORDER.map(group => {
              const items = filtered.filter(cmd => cmd.group === group);
              if (items.length === 0) return null;
              return (
                <div key={group}>
                  <div className="hf-palette-group">{group}</div>
                  {items.map(cmd => {
                    const idx = flatIdx++;
                    return (
                      <HfCommandRow
                        key={cmd.id}
                        icon={cmd.icon}
                        title={cmd.title}
                        shortcut={cmd.shortcut}
                        selected={idx === selectedIndex}
                        onHover={() => setSelectedIndex(idx)}
                        onSelect={() => {
                          onClose();
                          cmd.run();
                        }}
                      />
                    );
                  })}
                </div>
              );
            })
          )}
        </div>

        <div className="hf-palette-footer">
          <span>↑↓ Navigate</span>
          <span>·</span>
          <span>↵ Run</span>
          <span>·</span>
          <span>Esc Close</span>
        </div>
      </div>
    </div>
  );
}
