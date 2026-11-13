import { useRef, type ReactNode } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Download,
  FolderOpen,
  Home,
  Languages,
  Loader2,
  MousePointer2,
  Paintbrush,
  PanelLeftClose,
  PanelRightClose,
  Redo2,
  Save,
  Settings2,
  Sparkles,
  Type,
  Undo2,
} from 'lucide-react';
import type { Bubble, DocumentState, Job } from '../api';
import type { ViewportController } from '../ui/viewport';
import { MangaCleanLogo } from './MangaCleanIcons';

export type StudioTool =
  | 'select'
  | 'pan'
  | 'manual'
  | 'text'
  | 'mask-add'
  | 'mask-erase'
  | 'heal-brush'
  | 'heal-pure'
  | 'heal-restore';
export type WorkflowStep = 1 | 2 | 3 | 4;
export type DockTab = 'Script' | 'Style' | 'Layers' | 'Healing' | 'Image';

export function FeatureBadge({ children = 'PLANNED' }: { children?: ReactNode }) {
  return <span className="feature-badge">{children}</span>;
}

export function ChromeButton({
  label,
  children,
  active,
  disabled,
  onClick,
}: {
  label: string;
  children: ReactNode;
  active?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={`chrome-button ${active ? 'active' : ''}`}
      title={label}
      aria-label={label}
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

export function WorkflowStepper({ step, onStep }: { step: WorkflowStep; onStep: (step: WorkflowStep) => void }) {
  return (
    <nav className="workflow-stepper" aria-label="Workflow stepper">
      {(['Scan & Clean', 'Translate', 'Typeset', 'Export'] as const).map((label, index) => (
        <button
          key={label}
          aria-label={`${index + 1}. ${label}`}
          title={label}
          aria-current={step === index + 1 ? 'step' : undefined}
          onClick={() => onStep((index + 1) as WorkflowStep)}
        >
          <b>{index + 1}</b>
          <span>{label}</span>
        </button>
      ))}
    </nav>
  );
}

export function UndoRedoMenu({
  document,
  busy,
  onUndo,
  onRedo,
  onSave,
  saveBusy,
}: {
  saveBusy?: boolean;
  document: DocumentState | null;
  busy: boolean;
  onUndo: () => void;
  onRedo: () => void;
  onSave: () => void;
}) {
  return (
    <div className="header-history" aria-label="Undo and Redo">
      <ChromeButton label="Undo (Ctrl+Z)" disabled={!document?.canUndo || busy} onClick={onUndo}>
        <Undo2 size={15} />
      </ChromeButton>
      <ChromeButton label="Redo (Ctrl+Shift+Z)" disabled={!document?.canRedo || busy} onClick={onRedo}>
        <Redo2 size={15} />
      </ChromeButton>
      <ChromeButton label="Save Project (Ctrl+S)" disabled={!document || busy || saveBusy} onClick={onSave}>
        <Save size={15} />
      </ChromeButton>
    </div>
  );
}

export function StudioHeader(props: {
  processing?: boolean;
  scanBusy?: boolean;
  translateBusy?: boolean;
  tools?: ReactNode;
  document: DocumentState | null;
  busy: boolean;
  onOpen: () => void;
  onOpenFolder?: () => void;
  onSave: () => void;
  onExport: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onSettings: () => void;
  onTranslate?: (scope: 'page' | 'chapter') => void;
  onProcess: () => void;
  onToggleAll: () => void;
  detectAll: boolean;
  pageCount: number;
  overlayMode: boolean;
  detectionMode: 'bubble' | 'text';
  onClean: () => void;
  canScan: boolean;
  canClean: boolean;
  cleanHint?: string;
  pages?: { number: number; previous?: () => void; next?: () => void };
  view?: ReactNode;
  onHome?: () => void;
  isHome?: boolean;
}) {
  const file = props.document;
  const allPages = props.detectAll && props.pageCount > 1;

  return (
    <header className="studio-header">
      {/* Left: Home icon, Yuchi brand, Compact Page Stepper */}
      <div className="studio-brand">
        {props.onHome && (
          <button
            type="button"
            onClick={props.onHome}
            className="chrome-button header-icon-btn w-8 h-8 inline-flex items-center justify-center rounded-md"
            style={{ width: 32, height: 32, minWidth: 32, minHeight: 32, padding: 0 }}
            title="Back to Home"
            aria-label="Home"
          >
            <Home size={15} />
          </button>
        )}
        <MangaCleanLogo size={18} />
        <strong>Yuchi</strong>
      </div>

      {props.pages && (
        <div className="header-page-stepper" role="group" aria-label="Page navigation">
          <button
            type="button"
            className="stepper-nav-btn"
            aria-label="Previous page"
            disabled={!props.pages.previous}
            onClick={() => props.pages?.previous?.()}
          >
            <ChevronLeft size={14} />
          </button>
          <output aria-label="Current page" className="stepper-display">
            {props.pages.number} / {props.pageCount}
          </output>
          <button
            type="button"
            className="stepper-nav-btn"
            aria-label="Next page"
            disabled={!props.pages.next}
            onClick={() => props.pages?.next?.()}
          >
            <ChevronRight size={14} />
          </button>
        </div>
      )}

      {/* Center: Canvas Tools, Compact Scope Pill (1P | All), Icon-Only Scan & Translate */}
      <div className="header-actions justify-center">
        {props.tools}

        <div
          className="flex items-center bg-[#101218] border border-[#232732] rounded-md p-0.5 gap-0.5"
          role="group"
          aria-label="Pipeline Scope"
          title="Scope: Current Page vs All Pages"
        >
          <button
            type="button"
            onClick={() => { if (allPages) props.onToggleAll(); }}
            disabled={!props.canScan}
            title="Scope: Current Page vs All Pages"
            aria-label="Current Page (1P)"
            aria-pressed={!allPages}
            className={`h-6 px-2 rounded text-[11px] font-medium border-0 cursor-pointer transition-colors ${
              !allPages ? 'bg-[#232836] text-white' : 'bg-transparent text-[#8A909E] hover:text-white'
            }`}
            style={{ minHeight: 24, padding: '0 7px' }}
          >
            1P
          </button>
          <button
            type="button"
            onClick={() => { if (!allPages && props.pageCount > 1) props.onToggleAll(); }}
            disabled={!props.canScan || props.pageCount < 2}
            title="Scope: Current Page vs All Pages"
            aria-label="All Pages"
            aria-pressed={allPages}
            className={`h-6 px-2 rounded text-[11px] font-medium border-0 cursor-pointer transition-colors disabled:opacity-40 ${
              allPages ? 'bg-[#E11D48]/20 text-[#FB7185]' : 'bg-transparent text-[#8A909E] hover:text-white'
            }`}
            style={{ minHeight: 24, padding: '0 7px' }}
          >
            All
          </button>
        </div>

        <div className="header-pipeline-group" role="group" aria-label="Pipeline Actions">
          <button
            type="button"
            className="w-8 h-8 inline-flex items-center justify-center bg-[#1A1E29] hover:bg-[#252B3B] text-[#F59E0B] border border-[#2A3040] rounded-md transition-colors cursor-pointer"
            style={{ width: 32, height: 32, minWidth: 32, minHeight: 32, padding: 0 }}
            disabled={!props.canScan}
            onClick={props.onProcess}
            title="Scan & Clean (Detect + Inpaint)"
            aria-label="Scan & Clean (Detect + Inpaint)"
          >
            {props.scanBusy ? <Loader2 size={15} className="animate-spin" /> : <Sparkles size={15} />}
          </button>
          <button
            type="button"
            className="w-8 h-8 inline-flex items-center justify-center bg-[#E11D48] hover:bg-[#BE123C] text-white rounded-md shadow-sm transition-colors cursor-pointer"
            style={{ width: 32, height: 32, minWidth: 32, minHeight: 32, padding: 0, borderColor: '#E11D48' }}
            title="Translate (AI Translation)"
            aria-label="Translate (AI Translation)"
            disabled={!props.onTranslate || props.busy || props.processing}
            onClick={() => props.onTranslate?.(allPages ? 'chapter' : 'page')}
          >
            {props.translateBusy ? <Loader2 size={15} className="animate-spin" /> : <Languages size={15} />}
          </button>
        </div>
      </div>

      {/* Right: Undo, Redo, Save, Export Icon, Settings */}
      <div className="header-document-actions">
        <UndoRedoMenu
          document={file}
          saveBusy={props.processing}
          busy={props.busy}
          onUndo={props.onUndo}
          onRedo={props.onRedo}
          onSave={props.onSave}
        />
        <button
          type="button"
          className="chrome-button header-icon-btn w-8 h-8 inline-flex items-center justify-center rounded-md"
          style={{ width: 32, height: 32, minWidth: 32, minHeight: 32, padding: 0 }}
          disabled={!file || props.busy || props.processing}
          onClick={props.onExport}
          title="Export"
          aria-label="Export"
        >
          <Download size={15} />
        </button>
        <ChromeButton label="Settings (Ctrl+,)" onClick={props.onSettings}>
          <Settings2 size={15} />
        </ChromeButton>
      </div>
    </header>
  );
}

export function ToolRail({
  tool,
  onTool,
  ready,
  busy,
}: {
  tool: StudioTool;
  onTool: (tool: StudioTool) => void;
  ready: boolean;
  hasPreview?: boolean;
  busy: boolean;
  canPreview?: boolean;
  cleanHint?: string;
  onPreview?: () => void;
  onHealing?: () => void;
}) {
  const isHeal = tool === 'heal-brush' || tool === 'heal-pure' || tool === 'heal-restore' || tool.startsWith('mask-');
  return (
    <nav className="tool-rail top-tools segmented-tools" aria-label="Canvas tools">
      <ChromeButton
        label="Select / Edit Bubble (V)"
        active={tool === 'select'}
        disabled={!ready || busy}
        onClick={() => onTool('select')}
      >
        <MousePointer2 size={14} />
      </ChromeButton>
      <ChromeButton
        label="Add Text Box (T)"
        active={tool === 'text'}
        disabled={!ready || busy}
        onClick={() => onTool('text')}
      >
        <Type size={14} />
      </ChromeButton>
      <ChromeButton
        label="Spot Clean Brush (B)"
        active={isHeal}
        disabled={!ready || busy}
        onClick={() => onTool('heal-brush')}
      >
        <Paintbrush size={14} />
      </ChromeButton>
    </nav>
  );
}

export function ContextToolbar(props: {
  children: ReactNode;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
  onToggleLeft: () => void;
  onToggleRight: () => void;
}) {
  return (
    <details
      className="tool-overflow workspace-options"
      onKeyDown={event => {
        if (event.key === 'Escape') {
          event.currentTarget.open = false;
          event.currentTarget.querySelector('summary')?.focus();
        }
      }}
    >
      <summary aria-label="Workspace view and options" title="Workspace view and options">
        <PanelLeftClose size={16} />
      </summary>
      <div>
        {props.children}
        <div className="context-dock-actions">
          <ChromeButton
            label={props.leftCollapsed ? 'Expand Page Strip' : 'Collapse Page Strip'}
            active={!props.leftCollapsed}
            onClick={props.onToggleLeft}
          >
            <PanelLeftClose size={16} />
          </ChromeButton>
          <ChromeButton
            label={props.rightCollapsed ? 'Expand Inspector' : 'Collapse Inspector'}
            active={!props.rightCollapsed}
            onClick={props.onToggleRight}
          >
            <PanelRightClose size={16} />
          </ChromeButton>
        </div>
      </div>
    </details>
  );
}

export function DockResizeHandle({
  side,
  width,
  minimum,
  maximum,
  onResize,
}: {
  side: 'left' | 'right';
  width: number;
  minimum: number;
  maximum: number;
  onResize: (width: number) => void;
}) {
  const start = useRef<{ x: number; width: number } | null>(null);
  const resize = (value: number) => onResize(Math.max(minimum, Math.min(maximum, Math.round(value))));
  return (
    <div
      className={`dock-resize-handle ${side}`}
      role="separator"
      aria-label={`Resize ${side} dock`}
      aria-orientation="vertical"
      aria-valuenow={width}
      aria-valuemin={minimum}
      aria-valuemax={maximum}
      tabIndex={0}
      onPointerDown={event => {
        event.currentTarget.setPointerCapture(event.pointerId);
        start.current = { x: event.clientX, width };
      }}
      onPointerMove={event => {
        if (start.current) resize(start.current.width + (event.clientX - start.current.x) * (side === 'left' ? 1 : -1));
      }}
      onPointerUp={event => {
        start.current = null;
        event.currentTarget.releasePointerCapture(event.pointerId);
      }}
      onPointerCancel={() => {
        start.current = null;
      }}
      onKeyDown={event => {
        if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
          event.preventDefault();
          resize(width + (event.key === 'ArrowRight' ? 8 : -8) * (side === 'left' ? 1 : -1));
        }
      }}
    />
  );
}

export function PageNavigator({
  document,
  originalUrl,
  onOpen,
}: {
  document: DocumentState | null;
  originalUrl: string | null;
  original?: HTMLImageElement | null;
  working?: HTMLImageElement | null;
  controller?: ViewportController;
  onCollapse?: () => void;
  onOpen: () => void;
}) {
  const translated = document?.dialogues.some(d => d.text.trim().length > 0) ?? false;
  const cleaned =
    (document?.bubbles.some(b => b.cleaning === 'Cleaned') ?? false) || (document?.revision ?? 0) > 0;
  const statusClass = translated ? 'status-done' : cleaned ? 'status-draft' : 'status-raw';
  const statusTitle = translated ? 'Translated' : cleaned ? 'Scanned & Cleaned' : 'Raw / Unprocessed';

  return (
    <aside className="chapter-navigator" aria-label="Page Strip">
      <div className="chapter-heading">
        <span className="chapter-title-btn">Pages ({document ? '1/1' : '0/0'})</span>
        <button
          type="button"
          className="chapter-add-btn"
          onClick={onOpen}
          aria-label="Add pages"
          title="Add images"
        >
          +
        </button>
      </div>
      <div className="chapter-pages">
        {document ? (
          <div className="chapter-page active">
            <button type="button" aria-current="page" onClick={() => {}}>
              <div className="chapter-page-thumb">
                {originalUrl && <img src={originalUrl} alt="Page 1 thumbnail" />}
                <span className={`page-status-dot ${statusClass}`} title={statusTitle} />
              </div>
              <span className="chapter-page-label">
                <strong>Page 1</strong>
                <small title={document.sourceName}>{statusTitle}</small>
              </span>
            </button>
          </div>
        ) : (
          <div className="dock-empty">
            No pages loaded.
            <button type="button" className="studio-action" onClick={onOpen}>
              <FolderOpen size={14} /> Open Image
            </button>
          </div>
        )}
      </div>
    </aside>
  );
}

export function InspectorDock({
  onCollapse,
  children,
}: {
  cardTypography?: (bubble: Bubble) => ReactNode;
  document: DocumentState | null;
  selected: Set<string>;
  onSelect: (id: string, multi: boolean) => void;
  tab: DockTab;
  onTab: (tab: DockTab) => void;
  onCollapse: () => void;
  children: ReactNode;
  layerControls?: ReactNode;
  healingControls?: ReactNode;
  imageControls?: ReactNode;
  textControls?: ReactNode;
}) {
  return (
    <aside className="right-dock" aria-label="Inspector">
      <div className="dock-heading">
        <strong>INSPECTOR</strong>
        <ChromeButton label="Collapse Right Inspector" onClick={onCollapse}>
          <ChevronRight size={15} />
        </ChromeButton>
      </div>
      <div className="dock-panel">{children}</div>
    </aside>
  );
}

export function EngineStatusBar({
  connected,
  document,
  job,
  zoom,
  activeBubbleLabel,
  bubbleSummary,
  onCancel,
}: {
  activeBubbleLabel?: string | null;
  bubbleSummary?: string;
  zoom?: ReactNode;
  connected: boolean;
  document: DocumentState | null;
  job: Job | null;
  selected: number;
  tool: StudioTool;
  controller: ViewportController;
  onCancel?: () => void;
}) {
  return (
    <footer className="engine-statusbar" aria-label="Status bar">
      <span className="active-badge">{activeBubbleLabel ? activeBubbleLabel : 'YUCHI PCD'}</span>
      <span className="status-summary">
        {job?.status === 'running'
          ? job.message || 'Processing…'
          : document
            ? `${document.width}×${document.height}px · ${bubbleSummary || `${document.bubbles.length} bubbles · ${document.dialogues.length} layers`}`
            : connected
              ? 'Ready'
              : 'Disconnected'}
      </span>
      {job?.status === 'running' && onCancel && (
        <button
          type="button"
          onClick={onCancel}
          className="h-5 px-2 rounded bg-[#2A181D] border border-[#E11D48]/50 text-[#FDA4AF] text-[10px] cursor-pointer"
        >
          Cancel
        </button>
      )}
      <div className="ml-auto flex items-center gap-2">{zoom}</div>
    </footer>
  );
}
