import { sourceValue } from './ui/sourceText';
import { PageFrames, type PageFrame } from './ui/pageFrames';
import { PageNavigation } from './ui/pageNavigation';
import { processingPageIds, processingMessage, refreshJobImages, textCleanHint } from './ui/processing';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@radix-ui/react-tooltip';
import { ArrowRightLeft, CircleHelp, Combine, Eraser, Eye, FolderOpen, Layers3, Link2, Link2Off, ListOrdered, Paintbrush, Plus, RotateCcw, Sparkles, SplitSquareHorizontal, Trash2, X } from 'lucide-react';
import { MangaCleanLogo } from './components/MangaCleanIcons';
import { Api, ApiError, type DetectionMode, type Dialogue, type ExportPreflight, type Job, type PageComposition, type Preview, type State, type TextRegion, connect } from './api';
import { ChapterNavigator } from './components/ChapterNavigator';
import { AtelierHomeScreen } from './components/AtelierHomeScreen';
import { addOrUpdateRecentProject, updateProjectInfo, createThumbnailDataUrl } from './utils/recentProjectsStorage';
import { loadAtelierSettings } from './utils/settingsStorage';
import { ContextToolbar, DockResizeHandle, FeatureBadge, InspectorDock, PageNavigator, StudioHeader, ToolRail } from './components/StudioShell';
import { PreferencesDialog, QuickExportDialog, type TranslationSettings } from './components/PreferencesDialog';
import { type HealingToolMode } from './components/HealingPanel';
import { blocksStudioShortcuts, resolveStudioShortcut } from './ui/shortcuts';
import { CanvasWorkspace, ViewportModeControls, type CanvasTool, type HealingStroke, type PcdStage } from './components/CanvasWorkspace';
import { SourceTextDialog, sessionForRegion, type TextEditSession } from './components/SourceTextDialog';
import { RegionInteraction, type RegionRect } from './ui/regionEditing';
import { computeAutoFitFontSize, evaluateDialogueOverflow } from './ui/mangaUtils';
import { QolCanvasContext } from './ui/qolContext';
import { TypographySession } from './ui/typography';
import { TypographyControls, TypographyExportNotice, TypographyLayerList } from './components/Typography';
import { ViewportController, type Point } from './ui/viewport';

type Tool = CanvasTool;
type Density = 'Balanced' | 'Compact' | 'Comfortable';
const emptySelection = new Set<string>();

async function applyAutoFitBatch(client: Api, applyState: (next: State) => void) {
  const fresh = await client.get<State>('/v1/state');
  const doc = fresh.document;
  if (!doc || !doc.dialogues.length) return;
  const bubbleById = new Map(doc.bubbles.map(b => [b.id, b]));
  const updates: Array<{ id: string; size: number; minimum_size: number }> = [];
  for (const d of doc.dialogues) {
    if (!d.auto_fit || d.locked || !d.text.trim()) continue;
    const parent = d.bubble_id ? bubbleById.get(d.bubble_id) : undefined;
    const boxW = parent ? parent.rect[2] : d.width;
    const boxH = parent ? parent.rect[3] : d.height;
    const fitted = computeAutoFitFontSize({
      text: d.text,
      boxWidth: boxW,
      boxHeight: boxH,
      fontFamily: d.family,
      fontWeight: d.weight,
      italic: Boolean(d.style?.italic),
      lineHeight: d.style?.line_height ?? 1.15,
      letterSpacing: d.style?.letter_spacing ?? 0,
    });
    if (fitted.fontSize !== d.size) {
      updates.push({ id: d.id, size: fitted.fontSize, minimum_size: Math.min(d.minimum_size, fitted.fontSize) });
    }
  }
  if (updates.length > 0) {
    const next = await client.post<State>('/v1/dialogues/auto-fit-batch', { pageId: doc.pageId, updates });
    applyState(next);
  }
}
function useImage(url: string | null): HTMLImageElement | null {
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  useEffect(() => {
    if (!url) { setImage(null); return; }
    setImage(null);
    const next = new Image();
    next.onload = () => setImage(next);
    next.src = url;
    return () => { next.onload = null; if (url.startsWith('blob:')) URL.revokeObjectURL(url); };
  }, [url]);
  return image;
}

function IconButton({ label, disabled, onClick, children, active = false }: { label: string; disabled?: boolean; onClick: () => void; children: React.ReactNode; active?: boolean }) {
  return <Tooltip><TooltipTrigger asChild><button type="button" className={`icon-button ${active ? 'active' : ''}`} aria-label={label} disabled={disabled} onClick={onClick}>{children}</button></TooltipTrigger><TooltipContent className="tooltip" sideOffset={7}>{label}</TooltipContent></Tooltip>;
}

export default function App() {
  const [api, setApi] = useState<Api | null>(null);
  const [state, setState] = useState<State>({ schema: 1, document: null, job: null });
  const [error, setError] = useState('');
  const [exportIssues, setExportIssues] = useState<ExportPreflight | null>(null);
  const [saveNotice, setSaveNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [operation, setOperation] = useState<string | null>(null);
  const [operationProgress, setOperationProgress] = useState<number | undefined>(undefined);
  const initialAtelierSettings = useMemo(() => loadAtelierSettings(), []);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [rightCollapsed, setRightCollapsed] = useState(false);
  const [leftWidth, setLeftWidth] = useState(150);
  const [rightWidth, setRightWidth] = useState(280);
  const [exportOpen, setExportOpen] = useState(false);
  const [showOriginal] = useState(true);
  const [showWorking] = useState(true);
  const [showRegions] = useState(true);
  const [showSelection, setShowSelection] = useState(true);
  const [regionGesture, setRegionGesture] = useState(false);
  const [textEditor, setTextEditor] = useState<TextEditSession | null>(null);
  const [textEditorError, setTextEditorError] = useState('');
  const interaction = useMemo(() => new RegionInteraction(), []);
  const typography = useMemo(() => new TypographySession(), []);
  const typographyLive = useSyncExternalStore(typography.subscribe, typography.getSnapshot, typography.getSnapshot);
  const [typographyDirty, setTypographyDirty] = useState(false);
  const [activeLayer, setActiveLayer] = useState<'bubble' | 'source' | 'dialogue' | null>(null);
  const [selectedDialogueId, setSelectedDialogueId] = useState<string | null>(null);
  const [approvedMap, setApprovedMap] = useState<Record<string, Set<string>>>({});
  const [showTypography, setShowTypography] = useState(true);
  const [density, setDensity] = useState<Density>(() => (localStorage.getItem('yuchi-tauri-density') as Density) || 'Balanced');
  const [settings, setSettings] = useState<boolean | 'gemini-key'>(false);
  const [exportFormat, setExportFormat] = useState<'png' | 'jpeg'>('png');
  const [tool, setTool] = useState<Tool>('select');
  const viewport = useMemo(() => new ViewportController(), []);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [selectedTextIds, setSelectedTextIds] = useState<Set<string>>(new Set());
  const [reorderMode, setReorderMode] = useState(false);
  const [reorderQueue, setReorderQueue] = useState<string[]>([]);
  const [expandBusy, setExpandBusy] = useState(false);
  const qolActionsRef = useRef({
    reorderMode: false,
    canMerge: false,
    canSplit: false,
    toggleReorderMode: async () => {},
    finishReorderMode: async () => {},
    mergeSelectedBoxes: async () => {},
    splitSelectedBox: async () => {},
  });
  const [showBoxes, setShowBoxes] = useState(true);
  const [showRulers, setShowRulers] = useState(false);
  const [showMask, setShowMask] = useState(false);
  const frames = useMemo(() => new PageFrames(undefined, undefined, 200_000_000, 30), []);
  const navigation = useMemo(() => new PageNavigation(), []);
  const [pageFrame, setPageFrame] = useState<PageFrame | null>(null);
  const [pendingPageId, setPendingPageId] = useState<string | null>(null);
  const [activeView, setActiveView] = useState<'home' | 'workspace'>('home');
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const bindingProjectIdRef = useRef<string | null>(null);
  const originalUrl = pageFrame?.originalUrl ?? null;

  const [brushRadius, setBrushRadius] = useState(20);
  const [healingStrokes, setHealingStrokes] = useState<HealingStroke[]>([]);
  const [healBrushMode, setHealBrushMode] = useState<'add' | 'erase'>('add');
  const [healEngineMode, setHealEngineMode] = useState<'auto' | 'local' | 'ai'>('auto');
  const [maskUrl, setMaskUrl] = useState<string | null>(null);
  const [pcdStage, setPcdStage] = useState<PcdStage>('final');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [layerOpacity] = useState({ typeset: 100, mask: 70, working: 100, original: 100 });
  const [, setHealingMode] = useState<HealingToolMode>('ai-brush');
  const [inpaintEngine, setInpaintEngine] = useState<'lama' | 'opencv'>(() => initialAtelierSettings.inpainting.defaultEngine);
  const [healingDilation, setHealingDilation] = useState(() => initialAtelierSettings.inpainting.autoDilation ?? 2);
  const [healingContextPadding] = useState(64);
  const [autoHealOnRelease] = useState(true);
  const [pureColor, setPureColor] = useState<[number, number, number]>([255, 255, 255]);
  const [eyedropperActive, setEyedropperActive] = useState(false);
  const [method, setMethod] = useState(() => initialAtelierSettings.inpainting.defaultEngine === 'opencv' ? 'Telea Inpainting' : 'Auto / Recommended');
  const [provider, setProvider] = useState('shima_v1');
  const [detectionMode, setDetectionMode] = useState<DetectionMode>(() => initialAtelierSettings.bubbleOcr.detectionModel === 'ogkalu' || localStorage.getItem('yuchi-tauri-detection-mode') === 'text' ? 'text' : 'bubble');
  const [includeFreeText, setIncludeFreeText] = useState<boolean>(() => localStorage.getItem('yuchi-tauri-include-free-text') !== 'false');
  const [manualRect, setManualRect] = useState<[number, number, number, number] | null>(null);
  const [text, setText] = useState('');
  const [activeTextId, setActiveTextId] = useState<string | null>(null);
  const [newDialogue, setNewDialogue] = useState('');
  const [queuedPages, setQueuedPages] = useState<Set<string>>(new Set());
  const [detectAll, setDetectAll] = useState(false);
  const [resizeWidth, setResizeWidth] = useState('');
  const [resizeHeight, setResizeHeight] = useState('');
  const [lockAspect, setLockAspect] = useState(true);
  const [navigatorExpanded, setNavigatorExpanded] = useState(false);
  const appendImport = useRef(false);
  const folderInput = useRef<HTMLInputElement>(null);
  const sourceFocused = useRef(false);
  const sourceCommit = useRef<Promise<void>>(Promise.resolve());
  const progressVersion = useRef('');
  const [manualDraft, setManualDraft] = useState('');

  const fileInput = useRef<HTMLInputElement>(null);
  const completedJob = useRef<string | null>(null);
  const heldTool = useRef<Tool | null>(null);
  const original = pageFrame && pageFrame.pageId === state.document?.pageId ? pageFrame.original : null;
  const working = pageFrame && pageFrame.pageId === state.document?.pageId ? pageFrame.working : null;
  const containers = null;
  const mask = useImage(maskUrl);
  const document = state.document;
  const documentFrameKey = document && state.chapter ? `${state.chapter.id}:${document.revision}` : undefined;
  const lastDocumentFrameKey = useRef<string | undefined>(undefined);
  const thumbnailCache = useRef<Map<string, HTMLImageElement>>(new Map());
  useEffect(() => {
    if (!state.chapter) return;
    for (const page of state.chapter.pages) {
      if (page.thumbnail && !thumbnailCache.current.has(page.id)) {
        const img = new Image();
        img.src = `data:image/png;base64,${page.thumbnail}`;
        thumbnailCache.current.set(page.id, img);
      }
    }
  }, [state.chapter?.id, state.chapter?.pages]);
  const pendingPage = state.chapter?.pages.find(page => page.id === pendingPageId && page.id !== document?.pageId);
  const fullCached = pendingPage && state.chapter ? frames.peek(pendingPage.id, `${state.chapter.id}:${pendingPage.revision}`) : null;
  const thumbImg = pendingPage ? thumbnailCache.current.get(pendingPage.id) : null;
  const cachedPreview = fullCached ?? (pendingPage && thumbImg ? {
    pageId: pendingPage.id,
    originalUrl: thumbImg.src,
    workingUrl: thumbImg.src,
    original: thumbImg,
    working: thumbImg,
    bubbles: [],
    textRegions: [],
  } as PageFrame : null);
  const composition = document?.composition ?? {};
  const active = useMemo(() => document?.bubbles.find(bubble => selected.has(bubble.id)) ?? null, [document, selected]);
  const activeText = useMemo(() => document?.textRegions.find(region => region.id === activeTextId) ?? null, [document, activeTextId]);
  const sourceDirty = activeText ? manualDraft !== (sourceValue(activeText)) : Boolean(text);
  const displayDocument = document && (sourceDirty || Boolean(newDialogue && !selectedDialogueId) || regionGesture || textEditor || typographyDirty || state.chapter?.dirty) ? { ...document, dirty: true } : document;
  const linkedDialogues = active ? document?.dialogues.filter(layer => layer.bubble_id === active.id) ?? [] : [];
  const activeDialogue = document?.dialogues?.find(text => text.id === selectedDialogueId)
    ?? (activeLayer === 'source' && activeText
      ? document?.dialogues.find(text => text.source_region_id === activeText.id) ?? null
      : linkedDialogues[0] ?? null);
  const jobActive = state.job?.status === 'queued' || state.job?.status === 'running';
  const running = jobActive && !state.job?.editingAllowed;
  const scanBusy = Boolean((jobActive && ['process', 'detect-bubbles', 'detect-text'].includes(state.job?.type ?? '')) || (busy && operation?.startsWith('Detecting')));
  const translateBusy = Boolean((jobActive && state.job?.type === 'translate') || (busy && operation === 'Preparing translation…'));

  useEffect(() => {
    if (pcdStage !== 'mask' || !api || !document) return;
    let cancelled = false;
    void api.image('mask')
      .then(url => {
        if (cancelled) { URL.revokeObjectURL(url); return; }
        setMaskUrl(url);
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [pcdStage, api, document?.pageId, document?.revision]);

  const reportError = useCallback((reason: unknown) => {
    setError(reason instanceof Error ? reason.message : String(reason));
    setExportIssues(reason instanceof ApiError ? reason.preflight ?? null : null);
    if (reason instanceof ApiError && reason.reconnectable) setApi(null);
  }, []);

  useEffect(() => { typography.configure(api, document, { state: setState, dirty: setTypographyDirty, error: reportError }); if (selectedDialogueId && !document?.dialogues?.some(text => text.id === selectedDialogueId)) setSelectedDialogueId(null); }, [api, document, typography, reportError, selectedDialogueId]);
  useEffect(() => () => typography.dispose(), [typography]);

  useEffect(() => { if(!sourceFocused.current)setManualDraft(sourceValue(activeText)); }, [activeText?.id, activeText?.text, activeText?.sourceEdited, activeText?.ocr?.edited_text]);


  useEffect(() => () => frames.dispose(), [frames]);

  // Preload chapter pages in background so page switching is instant
  useEffect(() => {
    if (!api || !state.chapter || jobActive) return;
    let cancelled = false;
    const preloadPages = async () => {
      const chapter = state.chapter;
      if (!chapter) return;
      const pages = chapter.pages;
      const activeIdx = pages.findIndex(p => p.id === chapter.activePageId);
      const ordered = [...pages].sort((a, b) => {
        const distA = Math.abs(pages.indexOf(a) - activeIdx);
        const distB = Math.abs(pages.indexOf(b) - activeIdx);
        return distA - distB;
      });
      for (const page of ordered) {
        if (cancelled) break;
        if (page.id === chapter.activePageId) continue;
        const cacheKey = `${chapter.id}:${page.revision}`;
        if (frames.peek(page.id, cacheKey)) continue;
        try {
          await frames.preload(api, page.id, cacheKey);
        } catch {
          // Preload error, non-blocking
        }
      }
    };
    const timer = setTimeout(preloadPages, 30);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [api, state.chapter?.id, state.chapter?.activePageId, state.chapter?.pages, jobActive]);
  useLayoutEffect(() => {
    lastDocumentFrameKey.current = documentFrameKey;
    if (document && documentFrameKey) frames.rememberDetections(document.pageId, documentFrameKey, document.bubbles.filter(b => !b.excluded), document.textRegions);
  }, [document, documentFrameKey, frames, pageFrame]);
  const refresh = useCallback(async (client: Api, withImages = false, knownState?: State, ready?: () => void, workingOnly = false, reuseFrame = false, textScanOnly = false) => {
    if (navigation.running && !knownState) return;
    const version = frames.version;
    const previousKey = lastDocumentFrameKey.current;
    const next = knownState ?? await client.get<State>('/v1/state');
    if (version !== frames.version || (navigation.running && !knownState)) return;
    if (withImages && next.document) {
      const publish = (frame: PageFrame) => { setPageFrame(frame); setState(next); ready?.(); };
      const cacheKey = next.chapter ? `${next.chapter.id}:${next.document.revision}` : undefined;
      if (workingOnly) await frames.loadWorking(client, next.document.pageId, publish, cacheKey);
      else await frames.load(client, next.document.pageId, publish, cacheKey, reuseFrame);
    } else if (withImages) {
      frames.dispose(); setPageFrame(null); setState(next);
      setMaskUrl(previous => { if (previous) URL.revokeObjectURL(previous); return null; });
      setPreview(null); setSelected(new Set()); setActiveTextId(null); setManualRect(null);
      ready?.();
    } else {
      if (textScanOnly && next.document && next.chapter && previousKey) {
        frames.rememberTextRegions(next.document.pageId, `${next.chapter.id}:${next.document.revision}`, next.document.textRegions, previousKey);
      }
      setState(next);
    }
  }, [frames, navigation]);

  useEffect(() => {
    let closed = false;
    connect().then(async client => { if (!closed) { await refresh(client, true); if (!closed) setApi(client); } }).catch(reason => { if (!closed) reportError(reason); });
    return () => { closed = true; };
  }, [refresh, reportError]);

  useEffect(() => {
    if (!api) return;
    return api.progress(job => {
      setState(previous => ({ ...previous, job }));
      const version = `${job?.id}:${job?.result?.stateVersion}`;
      if (job?.editingAllowed && job.result?.stateVersion && version !== progressVersion.current) {
        progressVersion.current = version;
        void api.get<State>('/v1/state').then(next => setState(previous => next.document?.pageId === previous.document?.pageId && next.document!.revision >= previous.document!.revision ? { ...next, job: previous.job } : previous)).catch(reportError);
      }
      if (job && (job.status === 'done' || job.status === 'failed' || job.status === 'cancelled') && completedJob.current !== `${job.id}:${job.status}`) {
        completedJob.current = `${job.id}:${job.status}`;
        void refresh(api, refreshJobImages(job), undefined, undefined, job.type === 'detect-text', false, false)
          .then(() => (job.status === 'done' && job.type === 'translate' ? applyAutoFitBatch(api, setState) : undefined))
          .catch(reportError);
        if(job.status==='done' && ['process','detect-bubbles','detect-text'].includes(job.type))setSaveNotice(processingMessage(job));
        if(job.status==='done' && job.type==='translate') {
          const count = Number(job.result?.translatedRegions ?? 0);
          const unreadable = Number(job.result?.unreadableRegions ?? 0);
          setSaveNotice(count || unreadable ? `${count} dialogue region(s) translated${unreadable ? ` · ${unreadable} crops unreadable or without dialogue` : ''}.` : 'No new dialogue to translate. Detect regions first if the page is empty.');
        }
        if (job.status === 'done' && Array.isArray(job.result?.failures) && job.result.failures.length) setError(`${job.result.failures.length} processing item(s) failed. Completed results were retained.`);
        if (job.status === 'failed') setError(job.error ?? 'Pekerjaan gagal.');
      }
    }, () => { setApi(null); setError('Koneksi progress backend terputus. Pilih Reconnect untuk memeriksa sesi dan keadaan proyek.'); });
  }, [api, refresh, reportError]);

  useEffect(() => { localStorage.setItem('yuchi-tauri-density', density); }, [density]);
  useEffect(() => { localStorage.setItem('yuchi-tauri-detection-mode', detectionMode); }, [detectionMode]);
  useEffect(() => { localStorage.setItem('yuchi-tauri-include-free-text', String(includeFreeText)); }, [includeFreeText]);
  useEffect(() => {
    setHealingStrokes([]);
    if (document) {
      setResizeWidth(String(document.width));
      setResizeHeight(String(document.height));
    } else {
      setResizeWidth('');
      setResizeHeight('');
    }
  }, [document?.pageId, document?.width, document?.height]);
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Tab' && document && !settings && !exportOpen && !textEditor && !busy && !running) {
        event.preventDefault();
        cycleBubble(event.shiftKey ? -1 : 1);
        return;
      }
      if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && document && !settings && !exportOpen && !textEditor && !busy && !running) {
        event.preventDefault();
        approveAndAdvance();
        return;
      }
      if (event.key === '\\' && !blocksStudioShortcuts(event.target, event.isComposing) && document) {
        event.preventDefault();
        viewport.toggleDual();
        return;
      }
      if (event.key === 'PageDown' && !blocksStudioShortcuts(event.target, event.isComposing) && canNavigate) {
        const next = goToAdjacentPage(1);
        if (next) { event.preventDefault(); next(); }
        return;
      }
      if (event.key === 'PageUp' && !blocksStudioShortcuts(event.target, event.isComposing) && canNavigate) {
        const prev = goToAdjacentPage(-1);
        if (prev) { event.preventDefault(); prev(); }
        return;
      }
      if (event.key === 'Escape') {
        const activeEl = window.document.activeElement;
        if (activeEl instanceof HTMLTextAreaElement || activeEl instanceof HTMLInputElement) {
          activeEl.blur();
          return;
        }
      }
      if((event.key === 'Delete' || event.key === 'Backspace') && !blocksStudioShortcuts(event.target, event.isComposing) && !settings && !exportOpen && !textEditor && !busy && !running) {
        if (selectedDialogueId) {
          event.preventDefault();
          deleteDialogue(selectedDialogueId);
        } else if (activeTextId) {
          event.preventDefault();
          deleteTextRegion(activeTextId);
        } else if (active) {
          event.preventDefault();
          deleteActiveBubble();
        }
        return;
      }
      if (!blocksStudioShortcuts(event.target, event.isComposing) && activeView === 'workspace' && (event.key === 'Escape' || event.key === 'Enter') && !settings && !exportOpen && !textEditor && !regionGesture && qolActionsRef.current.reorderMode) {
        event.preventDefault();
        event.stopPropagation();
        void qolActionsRef.current.finishReorderMode();
        return;
      }
      if (event.key === 'Escape' && !settings && !exportOpen && !textEditor && !regionGesture) {
        if (eyedropperActive) {
          event.preventDefault();
          setEyedropperActive(false);
          return;
        }
        if (preview && !busy && !running) {
          event.preventDefault();
          setPreview(null);
          setMaskUrl(null);
          setShowMask(false);
          return;
        }
        if (activeView === 'home' && document) {
          event.preventDefault();
          setActiveView('workspace');
          return;
        }
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'n') {
        event.preventDefault();
        chooseFolder();
        return;
      }
      if (!blocksStudioShortcuts(event.target, event.isComposing) && !settings && !exportOpen && !textEditor && !regionGesture && document) {
        if (event.key === '[' || event.key === ']') {
          event.preventDefault();
          const delta = event.key === '[' ? -4 : 4;
          setBrushRadius(prev => Math.max(1, Math.min(120, prev + delta)));
          return;
        }
        if (event.key === 'Enter' && preview && !busy && !running) {
          event.preventDefault();
          clean();
          return;
        }
      }
      const shortcut = resolveStudioShortcut(event);
      if (!shortcut) return;
      if (event.ctrlKey || event.metaKey) event.preventDefault();
      if (blocksStudioShortcuts(event.target, event.isComposing) || settings || exportOpen || textEditor || regionGesture || event.repeat) return;
      event.preventDefault();
      if (shortcut === 'open' && !busy && !running) choose();
      if (shortcut === 'save' && document && !busy && !running) download('project');
      if (shortcut === 'scan' && canScan) scan();
      if (shortcut === 'undo') undo();
      if (shortcut === 'redo') redo();
      if (shortcut === 'export' && document && !busy && !running) setExportOpen(true);
      if (shortcut === 'settings') setSettings(true);
      if (shortcut === 'select') activateTool('select');
      if (shortcut === 'manual') activateTool('manual');
      if (shortcut === 'text') activateTool('text');
      if (shortcut === 'pan') activateTool('pan');
      if (shortcut === 'mask') {
        if (activeView === 'workspace' && qolActionsRef.current.canMerge && !busy && !running) void qolActionsRef.current.mergeSelectedBoxes();
        else activateTool('mask-add');
      }
      if (shortcut === 'reorder' && activeView === 'workspace' && document && !busy && !running) void qolActionsRef.current.toggleReorderMode();
      if (shortcut === 'split' && activeView === 'workspace' && document && !busy && !running && qolActionsRef.current.canSplit) void qolActionsRef.current.splitSelectedBox();
      if (shortcut === 'zoom' && document) viewport.zoomBy(1.2);
      if (shortcut === 'view' && document) viewport.toggleDual();
      if (shortcut === 'pan-hold' && !heldTool.current) { heldTool.current = tool; setTool('pan'); }
    };
    const restoreTool = () => { if (heldTool.current) { setTool(heldTool.current); heldTool.current = null; } };
    const up = (event: KeyboardEvent) => { if (event.code === 'Space') restoreTool(); };
    window.addEventListener('keydown', key); window.addEventListener('keyup', up);
    window.addEventListener('blur', restoreTool);
    return () => { window.removeEventListener('keydown', key); window.removeEventListener('keyup', up); window.removeEventListener('blur', restoreTool); };
  });

  async function action(work: () => Promise<void>, label: string | null = null) { setError(''); setExportIssues(null); setSaveNotice(''); setBusy(true); setOperation(label); try { await work(); } catch (reason) { reportError(reason); } finally { setBusy(false); setOperation(null); setOperationProgress(undefined); } }
  const reconnect = () => void action(async () => { const client = await connect(); frames.clearCache(); await refresh(client, true); setApi(client); });
  async function flushEdits() { await sourceCommit.current; await typography.flush(); }
  const syncActiveProjectProgress = () => {
    if (!activeProjectId || !displayDocument) return;
    const dialogues = displayDocument.dialogues || [];
    const total = dialogues.length;
    const translatedCount = dialogues.filter(d => Boolean(d.text?.trim())).length;
    const approvedPageSet = approvedMap[displayDocument.pageId];
    const approvedCount = approvedPageSet ? approvedPageSet.size : 0;
    const completedCount = Math.max(translatedCount, approvedCount);
    const percent = total > 0 ? Math.min(100, Math.round((completedCount / total) * 100)) : 0;
    const status = percent === 100 ? 'approved' : percent > 0 ? 'in_progress' : 'detected';
    const statusLabel = percent === 100 ? '100% Approved & Cleaned' : percent > 0 ? `${percent}% In Progress` : 'Detected / Ready';
    updateProjectInfo(activeProjectId, {
      progressPercent: percent,
      status,
      statusLabel,
      lastActivePage: displayDocument.sourceName
    });
  };

  const resetSelection = () => { setActiveLayer(null); setSelected(new Set()); setSelectedTextIds(new Set()); setReorderMode(false); setReorderQueue([]); setActiveTextId(null); setSelectedDialogueId(null); typography.select(null); setPreview(null); setMaskUrl(null); setManualRect(null); setNewDialogue(''); };
  const choose = () => { appendImport.current = false; fileInput.current?.click(); };
  const chooseFolder = () => { appendImport.current = false; folderInput.current?.click(); };
  const addPages = () => { appendImport.current = true; fileInput.current?.click(); };
  const addFolder = () => { appendImport.current = true; folderInput.current?.click(); };
  const onFiles = (files: File[]) => {
    if (!files.length || jobActive) return;
    const append = appendImport.current;
    const openingProject = files.length === 1 && files[0].name.toLowerCase().endsWith('.mangaclean');
    const discard = Boolean(displayDocument?.dirty);
    if (!append && discard && !window.confirm('Open another project and discard unsaved changes?')) return;
    void action(async () => {
      await flushEdits();
      await typography.abandon();
      const client = api ?? await connect();
      setApi(client);
      let next: State;
      if (openingProject) {
        setOperation('Opening project…');
        setOperationProgress(undefined);
        next = await client.upload(files[0], discard);
      } else {
        const sortedFiles = [...files].sort((a, b) =>
          ((a as any).webkitRelativePath || a.name).localeCompare(((b as any).webkitRelativePath || b.name), undefined, { numeric: true, sensitivity: 'base' }),
        );
        setOperation(`Importing ${sortedFiles.length} images…`);
        setOperationProgress(undefined);
        next = await client.uploadPages(sortedFiles, append, discard);
      }
      frames.clearCache();
      // Auto-detect project metadata & thumbnail for real persistent card history
      try {
        const sortedFiles = [...files].sort((a, b) =>
          ((a as any).webkitRelativePath || a.name).localeCompare(((b as any).webkitRelativePath || b.name), undefined, { numeric: true, sensitivity: 'base' }),
        );
        const firstFile = sortedFiles[0];
        const relPath = (firstFile as any)?.webkitRelativePath || '';
        const folderName = relPath.includes('/') ? relPath.split('/')[0] : '';
        const seriesTitle = folderName || firstFile.name.replace(/\.[^/.]+$/, '');
        let chapterNumber = 1;
        const numMatch = seriesTitle.match(/(?:ch(?:apter)?|c|#)\s*[-_.]?\s*(\d+)/i) || seriesTitle.match(/(\d+)/);
        if (numMatch) {
          chapterNumber = parseInt(numMatch[1], 10) || 1;
        }
        const rawFolderPath = (firstFile as any)?.path ? ((firstFile as any).path.replace(/\\/g, '/').split('/').slice(0, -1).join('/') || (firstFile as any).path) : '';
        let coverImage: string | undefined = (firstFile as any)?.path;
        if (!coverImage) {
          coverImage = await createThumbnailDataUrl(firstFile);
        }
        if (bindingProjectIdRef.current) {
          const boundId = bindingProjectIdRef.current;
          bindingProjectIdRef.current = null;
          addOrUpdateRecentProject({
            id: boundId,
            seriesTitle,
            chapterTitle: `Chapter ${chapterNumber}`,
            chapterNumber,
            folderPath: rawFolderPath,
            coverImage,
            pagesCount: sortedFiles.length,
            status: 'detected',
            statusLabel: 'Detected / Ready',
            imagePaths: sortedFiles.map(f => (f as any)?.path || f.name)
          });
          setActiveProjectId(boundId);
        } else {
          const list = addOrUpdateRecentProject({
            seriesTitle,
            chapterTitle: `Chapter ${chapterNumber}`,
            chapterNumber,
            folderPath: rawFolderPath,
            coverImage,
            pagesCount: sortedFiles.length,
            status: 'detected',
            statusLabel: 'Detected / Pending Review',
            sourceLang: 'JA',
            targetLang: 'ID',
            preset: 'Seinen High-Detail',
            imagePaths: sortedFiles.map(f => (f as any)?.path || f.name)
          });
          if (list.length > 0) setActiveProjectId(list[0].id);
        }
      } catch {
        // Fallback silently if metadata extraction fails
      }
      await refresh(client, true, next, () => {
        resetSelection();
        setQueuedPages(new Set());
        if (!append) setDetectAll(false);
        setTool('select');
        viewport.reset();
        setActiveView('workspace');
      });
    }, openingProject ? 'Opening project…' : `Importing ${files.length} images…`);
  };
  const switchPage = (id: string) => {
    if (!api || jobActive || (busy && !navigation.running)) return;
    setPendingPageId(id);
    let flushed = false;
    const load = () => navigation.request(id, async (target, current) => {
      if (!flushed) { await flushEdits(); flushed = true; }
      const next = await api.post<State>(`/v1/pages/${target}/activate`);
      if (next.document?.pageId !== target) throw new Error('Backend returned a different page. Retry navigation.');
      if (current()) await refresh(api,true,next,()=>{resetSelection();viewport.reset();},false,true);
    });
    const runNavigation = async () => {
      try {
        await load();
      } catch (reason) {
        setApi(null);
        reportError(reason);
      } finally {
        setPendingPageId(null);
      }
    };
    if (navigation.running) { void load().catch(()=>{}); return; }
    void runNavigation();
  };
  const scan = (scope = detectAll ? 'all' : 'current') => { if (canScan && api) void action(async () => { await flushEdits(); setPreview(null);setMaskUrl(null);
    if (detectionMode === 'bubble') frames.clearCache();
    const ids = processingPageIds(scope,state.chapter,queuedPages);
    const pageIds = ids.length ? ids : (document?.pageId ? [document.pageId] : []);
    const count = pageIds.length || 1;
    const initialLabel = count === 1
      ? (detectionMode === 'text' ? 'Detecting text…' : 'Detecting bubbles…')
      : (detectionMode === 'text' ? `Detecting text (1/${count})…` : `Detecting bubbles (1/${count})…`);
    setOperation(initialLabel);
    setOperationProgress(0);
    const inpaintMethodParam = inpaintEngine === 'opencv' ? 'telea' : 'lama';
    const job = detectionMode === 'text'
      ? await api.post<Job>('/v1/detect-text', { ids, include_free_text: includeFreeText, inpaint_method: inpaintMethodParam })
      : await api.post<Job>('/v1/process', { provider, ids, skip_ocr: true, output_mode: composition.text_mode ?? 'clean', inpaint_method: inpaintMethodParam });
    setState(previous => ({...previous,job}));
  }); };
  const translate = (scope: 'bubble' | 'text' | 'page' | 'chapter') => {
    if (!api || !document || busy || jobActive) return;
    void action(async () => {
      const config = await api.get<TranslationSettings>('/v1/translation/capabilities');
      if (!config.configured) {
        setSettings('gemini-key');
        return;
      }
      await flushEdits(); setPreview(null); setMaskUrl(null);
      const job = await api.post<Job>('/v1/translation/start', { pageId: document.pageId, scope,
        bubbleId: scope === 'bubble' ? active?.id : undefined, regionId: scope === 'text' ? activeText?.id : undefined,
        textOnly: detectionMode === 'text' && scope !== 'bubble' });
      setState(previous => ({ ...previous, job }));
    }, 'Preparing translation…');
  };
  const deleteTextRegion = (id?: string) => {
    const targetId = id || activeText?.id;
    if (!api || !targetId || busy || jobActive) return;
    void action(async () => {
      await flushEdits();
      const next = await api.post<State>(`/v1/text-regions/${encodeURIComponent(targetId)}/delete`);
      setActiveTextId(null);
      resetSelection();
      await refresh(api, true, next, undefined, true);
    });
  };
  const deleteActiveBubble = () => {
    if (!api || !document || !active || busy || jobActive) return;
    void action(async () => {
      await flushEdits();
      const next = await api.post<State>(`/v1/bubbles/${active.id}/delete`, { pageId: document.pageId });
      resetSelection();
      await refresh(api, true, next, undefined, true);
    });
  };
  const addManualBubble = () => {
    if (!api || !document || !manualRect || busy || jobActive) return;
    void action(async () => {
      await flushEdits();
      const next = await api.post<State>('/v1/bubbles/manual', { pageId: document.pageId, rect: manualRect });
      setState(next); setManualRect(null); setTool('select');
      const created = next.document?.bubbles.at(-1);
      if (created) selectFromScript(created.id, false);
    });
  };
  const deleteManualBubble = () => {
    if (!api || !document || !active?.manualRegion || active.hasAppliedMask || busy || jobActive) return;
    void action(async () => {
      await flushEdits();
      setState(await api.post<State>(`/v1/bubbles/${active.id}/delete-manual`, { pageId: document.pageId }));
      resetSelection();
    });
  };
  const saveSource = () => {
    if (!api || busy || running) return;
    const value = activeText ? manualDraft : text;
    const originalValue = activeText ? sourceValue(activeText) : '';
    if (value === originalValue || (!activeText && !active && !manualRect)) return;
    const targetPage = document?.pageId;
    const client = api, identifier = activeText?.id, bubble = active?.id ?? null, rect = manualRect ?? active?.rect;
    const pending = sourceCommit.current.catch(()=>{}).then(async () => {
      const next = identifier ? await client.post<State>(`/v1/text-regions/${identifier}`,{text:value}) : await client.post<State>('/v1/text-regions',{rect,text:value,bubbleId:bubble});
      setState(previous => previous.document?.pageId===targetPage ? {...next,job:previous.job} : previous);
      if(!identifier)setActiveTextId(next.document?.textRegions.at(-1)?.id ?? null);
    });
    sourceCommit.current = pending;void pending.catch(reportError);
  };
  const requestSelectionPreview = (client: Api) => {
    if (detectionMode === 'text' && activeLayer === 'source' && activeText && document) {
      return client.post<Preview>(`/v1/text-regions/${encodeURIComponent(activeText.id)}/preview`, { pageId: document.pageId });
    }
    if (tool === 'manual' && manualRect) return client.post<Preview>('/v1/manual/preview', { rect: manualRect });
    if (selected.size > 1) return client.post<Preview>('/v1/bubbles/preview', { ids: [...selected] });
    return client.post<Preview>(`/v1/bubbles/${active!.id}/preview`);
  };
  const clampPoints = (points: Point[]) =>
    document
      ? points.map(point => [
          Math.max(0, Math.min(document.width - 1, Math.round(point.x))),
          Math.max(0, Math.min(document.height - 1, Math.round(point.y))),
        ])
      : [];
  const editMask = (points: Point[]) => {
    if (!api || !document || busy || running) return;
    const clamped = clampPoints(points);
    if (!clamped.length) return;
    if (tool === 'heal-pure' || tool === 'heal-restore') {
      void action(async () => {
        await flushEdits();
        const mode = tool === 'heal-pure' ? 'paint' : 'restore';
        await api.post('/v1/healing/direct', {
          pageId: document.pageId,
          mode,
          radius: brushRadius,
          points: clamped,
          color: pureColor,
        });
        await refresh(api, true);
      }, tool === 'heal-pure' ? 'Painting pure pixels…' : 'Restoring raw pixels…');
      return;
    }
    if (tool === 'heal-brush') {
      if (!autoHealOnRelease && preview) {
        void action(async () => {
          const result = await api.post<Preview>('/v1/preview/edit', {
            previewId: preview.id,
            mode: 'add',
            radius: brushRadius,
            points: clamped,
          });
          setPreview(result);
          const url = await api.image('preview-overlay');
          setMaskUrl(previous => { if (previous) URL.revokeObjectURL(previous); return url; });
          setShowMask(true);
        });
        return;
      }
      const strokePoints = clamped.map(([x, y]) => ({ x, y }));
      setHealingStrokes(prev => [...prev, { points: strokePoints, radius: brushRadius, mode: healBrushMode }]);
      return;
    }
    if (!preview) return;
    void action(async () => {
      const result = await api.post<Preview>('/v1/preview/edit', {
        previewId: preview.id,
        mode: tool === 'mask-erase' ? 'erase' : 'add',
        radius: brushRadius,
        points: clamped,
      });
      setPreview(result);
      const url = await api.image('preview-overlay');
      setMaskUrl(previous => { if (previous) URL.revokeObjectURL(previous); return url; });
      setShowMask(true);
    });
  };
  const clean = () => { if (api && canClean) void action(async () => {
    await flushEdits();
    const prepared = preview ?? await requestSelectionPreview(api);
    if(!prepared.maskPixels)throw new Error('The selected area has no valid cleaning mask. Correct the mask first.');
    await api.post('/v1/clean/confirm',{
      previewId:prepared.id,
      method,
      radius:3,
      dilation: healingDilation,
      contextPadding: healingContextPadding,
    });
    setPreview(null);setMaskUrl(null);setManualRect(null);setShowMask(false);setTool('select');await refresh(api,true);
  }, 'Cleaning selected pixels…'); };
  const handleRectComplete = (rect: [number, number, number, number]) => {
    setManualRect(rect);
    if (tool === 'text') {
      createDialogue(rect);
      return;
    }
    if (tool === 'manual' && api && document && !composition.artwork_locked && !busy && !running) {
      if (autoHealOnRelease) {
        void action(async () => {
          await flushEdits();
          await api.post('/v1/healing/roi', {
            pageId: document.pageId,
            rect,
            dilation: healingDilation,
            contextPadding: healingContextPadding,
            method,
          });
          await refresh(api, true);
        }, 'Smart ROI Rect Repair…');
      } else {
        void action(async () => {
          await flushEdits();
          setPreview(await api.post<Preview>('/v1/healing/preview', { pageId: document.pageId, rect }));
          setMaskUrl(null);
          setShowMask(true);
          setTool('mask-add');
        });
      }
    }
  };
  const selectBubble = (id: string, multi: boolean) => { if (!multi) setActiveTextId(null); setSelected(previous => { const next = multi ? new Set(previous) : new Set<string>(); if (next.has(id)) next.delete(id); else next.add(id); return next; }); setPreview(null); setMaskUrl(null); };
  const download = (kind: string) => { if (api) void action(async () => { await flushEdits(); const receipt = await api.save(kind); setState(receipt.state); setSaveNotice((kind === 'project' ? 'Saved and verified: ' : 'Exported and verified: ') + receipt.path); }); };
  const exportChapterFolder = (kind: 'png' | 'jpeg') => {
    if (!api || !document) return;
    void action(async () => {
      await flushEdits();
      const result = await api.post<{ directory: string; files: unknown[]; errors: Array<{ pageId: string; message: string }>; state: State }>('/v1/pages/export', { kind });
      setState(result.state);
      if (result.errors?.length) {
        setError(`${result.errors.length} page(s) failed export: ${result.errors[0].message}`);
      } else {
        setSaveNotice(`Exported ${result.files.length} page(s) to ${result.directory}`);
      }
    }, 'Exporting chapter folder…');
  };
  const exportChapterZip = (kind: 'png' | 'jpeg') => {
    if (!api || !document) return;
    void action(async () => {
      await flushEdits();
      await api.exportZip(kind);
      setSaveNotice(`Exported verified ${kind.toUpperCase()} archive (.zip).`);
    }, 'Preparing ZIP archive…');
  };
  const changeComposition = (settings: PageComposition) => {
    if (!api || !document || busy || running || regionGesture) return;
    void action(async () => {
      await flushEdits();
      const next = await api.post<State>('/v1/composition', { pageId: document.pageId, settings });
      setPreview(null); setMaskUrl(null);
      if (tool.startsWith('mask-')) setTool('select');
      await refresh(api, Boolean(next.imagesChanged), next, undefined, true);
    });
  };
  const canScan = Boolean(api && document && !pendingPageId && !busy && !running && !regionGesture && !textEditor && !jobActive);
  const showTextClean = detectionMode === 'text' && activeLayer === 'source' && Boolean(activeText);
  const showsWorkingArtwork = showWorking && composition.text_mode !== 'overlay' && (composition.artwork ?? 'working') === 'working';
  const textCleanGuidance = detectionMode === 'text' ? textCleanHint({ showWorking, textMode: composition.text_mode, artwork: composition.artwork, artworkLocked: composition.artwork_locked }) : '';
  const headerCleanHint = detectionMode === 'text' ? (textCleanGuidance || (!showTextClean ? 'Select a text box on the Original canvas to clean.' : undefined)) : undefined;
  const cleanTarget = detectionMode === 'text' ? showTextClean && showsWorkingArtwork : tool === 'manual' ? manualRect : active;
  const canPrepareClean = Boolean(api && document && !pendingPageId && !composition.artwork_locked && !busy && !running && !regionGesture && !textEditor);
  const canPreview = canPrepareClean && Boolean(cleanTarget);
  const validTextPreview = !preview?.textRegionId || (showTextClean && showsWorkingArtwork && preview.textRegionId === activeText?.id);
  const canClean = canPrepareClean && validTextPreview && Boolean(preview ? preview.maskPixels : cleanTarget);
  const canCleanSelected = canClean && (detectionMode === 'bubble' ||
    showTextClean && showsWorkingArtwork && (!preview || preview.textRegionId === activeText?.id));
  const stepHistory = (direction: 'undo' | 'redo') => {
    if (!api || !(direction === 'undo' ? document?.canUndo : document?.canRedo) || busy || running) return;
    void action(async () => {
      await flushEdits();
      const next = await api.post<State>(`/v1/${direction}`);
      setPreview(null); setMaskUrl(null);
      if (tool.startsWith('mask-')) setTool('select');
      await refresh(api, next.imagesChanged !== false, next, undefined, true);
    });
  };
  const undo = () => stepHistory('undo');
  const redo = () => stepHistory('redo');
  const activateTool = (next: Tool) => {
    if (((next === 'manual' || next === 'text') && (!document || !api || busy || running)) || (next.startsWith('mask-') && (!preview || busy || running)) || (next === 'mask-add' && preview?.textRegionId)) return;
    setTool(next);
    if (next === 'manual' || next === 'text') { setPreview(null); setMaskUrl(null); setRightCollapsed(false); }
  };
  const selectFromScript = (id: string, multi: boolean) => {
    setActiveLayer('bubble');
    setSelectedDialogueId(null); typography.select(null); setText(''); setNewDialogue(''); selectBubble(id, multi);
    const region = document?.textRegions.find(item => item.bubbleId === id);
    if (!multi) setSelectedTextIds(region ? new Set([region.id]) : new Set());
    setActiveTextId(region?.id ?? null);
    setRightCollapsed(false);
  };
  const selectTextRegion = (id: string) => {
    setActiveLayer('source');
    const region = document?.textRegions.find(item => item.id === id);
    if (!region) return;
    setSelectedDialogueId(null); typography.select(null); setActiveTextId(id); setSelectedTextIds(new Set([id])); setSelected(new Set(region.bubbleId ? [region.bubbleId] : []));
    setPreview(null); setMaskUrl(null); setManualRect(null); setTool('select');
    setRightCollapsed(false);
  };
  const selectTextMulti = (id: string, multi: boolean) => {
    if (!multi) { selectTextRegion(id); return; }
    setActiveLayer('source');
    setSelectedDialogueId(null); typography.select(null);
    setSelectedTextIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
    setActiveTextId(id);
    setPreview(null); setMaskUrl(null);
  };
  const selectDialogue = (id: string) => {
    setActiveLayer('dialogue');
    const dialogue = document?.dialogues.find(layer => layer.id === id);
    const sources = document?.textRegions.filter(region => region.bubbleId === dialogue?.bubble_id) ?? [];
    setSelectedDialogueId(id); typography.select(id);
    setActiveTextId(dialogue?.source_region_id ?? (sources.length === 1 ? sources[0].id : null));
    setSelected(new Set(dialogue?.bubble_id ? [dialogue.bubble_id] : [])); setText(''); setPreview(null); setMaskUrl(null); setManualRect(null);
    setTool('select'); setRightCollapsed(false);
  };
  const editDialogue = (id: string) => { selectDialogue(id); requestAnimationFrame(() => window.document.getElementById('typography-text')?.focus()); };
  const createDialogue = (rect?: RegionRect, value = '') => {
    if (!api || !document || busy || running) return;
    void action(async () => {
      await flushEdits();
      const region = rect ? null : activeText;
      const bubble = rect ? null : active;
      const area = rect ?? region?.rect ?? bubble?.rect ?? [Math.max(0, Math.floor((document.width-240)/2)), Math.max(0, Math.floor((document.height-160)/2)), Math.min(240, document.width), Math.min(160, document.height)];
      const result = await api.post<State>('/v1/dialogues', { x: area[0], y: area[1], width: area[2], height: area[3], text: value, source_region_id: region?.id ?? null, bubble_id: region?.bubbleId ?? bubble?.id ?? null });
      const created = result.document?.dialogues.find(text => !document.dialogues?.some(old => old.id === text.id));
      setState(result); if (created) editDialogue(created.id);
    });
  };
  const ensuringDialogueRef = useRef<{ key: string; promise: Promise<Dialogue | null> } | null>(null);
  const ensureDialogueForSelection = (
    initialPatch: Partial<Dialogue>,
    consumeQueuedPatch?: () => Partial<Dialogue> | null,
  ): Promise<Dialogue | null> => {
    if (!api || !document || running) return Promise.resolve(null);
    const targetPageId = document.pageId;
    const region = manualRect ? null : activeText;
    const bubble = manualRect ? null : (active ?? (region?.bubbleId ? document.bubbles.find(b => b.id === region.bubbleId) ?? null : null));
    const anchorKey = `${targetPageId}:${manualRect ? manualRect.join(',') : (region?.id ?? bubble?.id ?? 'free')}`;
    if (ensuringDialogueRef.current?.key === anchorKey) {
      return ensuringDialogueRef.current.promise;
    }
    const area = manualRect ?? region?.rect ?? bubble?.rect ?? [
      Math.max(0, Math.floor((document.width - 240) / 2)),
      Math.max(0, Math.floor((document.height - 160) / 2)),
      Math.min(240, document.width),
      Math.min(160, document.height),
    ];
    const requestPromise = (async (): Promise<Dialogue | null> => {
      try {
        const result = await api.post<State>('/v1/dialogues', {
          x: area[0],
          y: area[1],
          width: area[2],
          height: area[3],
          text: typeof initialPatch.text === 'string' ? initialPatch.text : '',
          source_region_id: region?.id ?? null,
          bubble_id: bubble?.id ?? region?.bubbleId ?? null,
        });
        const existingIds = new Set(document.dialogues.map(item => item.id));
        const created = result.document?.dialogues.find(item => !existingIds.has(item.id)) ?? null;
        if (result.document && result.document.pageId === targetPageId) {
          const remainingPatch = consumeQueuedPatch?.();
          typography.configure(api, result.document, { state: setState, dirty: setTypographyDirty, error: reportError });
          if (created) {
            typography.select(created.id);
            if (remainingPatch && Object.keys(remainingPatch).length > 0) {
              typography.edit(created.id, remainingPatch);
            }
            setSelectedDialogueId(created.id);
          }
        }
        setState(previous => (previous.document?.pageId === targetPageId ? { ...result, job: previous.job } : previous));
        return created;
      } catch (reason) {
        reportError(reason);
        return null;
      } finally {
        if (ensuringDialogueRef.current?.key === anchorKey) {
          ensuringDialogueRef.current = null;
        }
      }
    })();
    ensuringDialogueRef.current = { key: anchorKey, promise: requestPromise };
    return requestPromise;
  };
  const deleteDialogue = (id: string) => { if (api) void action(async () => { await flushEdits(); setState(await api.post<State>(`/v1/dialogues/${encodeURIComponent(id)}/delete`)); setSelectedDialogueId(null); }); };

  const currentPageId = document?.pageId ?? '';
  const approvedBubbles = useMemo(() => approvedMap[currentPageId] ?? new Set<string>(), [approvedMap, currentPageId]);
  const bubbleStatuses = useMemo(() => {
    const map: Record<string, 'raw' | 'draft' | 'done' | 'error' | 'excluded'> = {};
    if (!document) return map;
    for (const b of document.bubbles) {
      if (b.excluded) { map[b.id] = 'excluded'; continue; }
      const d = document.dialogues?.find(item => item.bubble_id === b.id);
      const render = d ? typography.getSnapshot().layers[d.id] : undefined;
      if (render?.overflow) { map[b.id] = 'error'; continue; }
      if (approvedBubbles.has(b.id)) { map[b.id] = 'done'; continue; }
      if (d?.text?.trim() || b.cleaning === 'Cleaned') { map[b.id] = 'draft'; continue; }
      map[b.id] = 'raw';
    }
    return map;
  }, [document, approvedBubbles, typography]);

  const cycleBubble = (offset: 1 | -1) => {
    if (!document || !document.bubbles.length) return;
    const validBubbles = document.bubbles.filter(b => !b.excluded);
    if (!validBubbles.length) return;
    const currentIndex = active ? validBubbles.findIndex(b => b.id === active.id) : -1;
    const nextIndex = currentIndex < 0
      ? (offset > 0 ? 0 : validBubbles.length - 1)
      : (currentIndex + offset + validBubbles.length) % validBubbles.length;
    const target = validBubbles[nextIndex];
    if (target) {
      selectFromScript(target.id, false);
      const [bx, by, bw, bh] = target.rect;
      viewport.update({
        pan: {
          x: bx + bw / 2 - document.width / 2,
          y: by + bh / 2 - document.height / 2,
        }
      });
      requestAnimationFrame(() => {
        const input = window.document.getElementById('typography-text') as HTMLTextAreaElement | null;
        if (input) {
          input.focus();
          input.setSelectionRange(input.value.length, input.value.length);
        }
      });
    }
  };

  const approveAndAdvance = () => {
    if (!active || !document) return;
    const bubbleId = active.id;
    setApprovedMap(prev => {
      const set = new Set(prev[currentPageId] ?? []);
      set.add(bubbleId);
      return { ...prev, [currentPageId]: set };
    });
    if (newDialogue.trim() && !activeDialogue) {
      createDialogue(undefined, newDialogue);
    } else if (activeDialogue) {
      void typography.flush().catch(() => {});
    }
    cycleBubble(1);
  };

  const unapproveActiveBubble = () => {
    if (active && approvedBubbles.has(active.id)) {
      setApprovedMap(prev => {
        const set = new Set(prev[currentPageId] ?? []);
        set.delete(active.id);
        return { ...prev, [currentPageId]: set };
      });
    }
  };

  const currentBubbleNumber = active && document ? document.bubbles.indexOf(active) + 1 : null;
  const overflowIds = useMemo(() => {
    const ids = new Set<string>();
    if (!document?.dialogues?.length) return ids;
    const bubbleById = new Map(document.bubbles.map(b => [b.id, b]));
    const regionById = new Map(document.textRegions.map(r => [r.id, r]));
    for (const rawDlg of document.dialogues) {
      const d = typographyLive.drafts[rawDlg.id] ?? rawDlg;
      if (!d.visible || !d.text.trim()) continue;
      const parentBubble = d.bubble_id ? bubbleById.get(d.bubble_id) : undefined;
      const parentRegion = d.source_region_id ? regionById.get(d.source_region_id) : undefined;
      const boxW = parentBubble ? parentBubble.rect[2] : parentRegion ? parentRegion.rect[2] : d.width;
      const boxH = parentBubble ? parentBubble.rect[3] : parentRegion ? parentRegion.rect[3] : d.height;
      if (evaluateDialogueOverflow(d, boxW, boxH).isOverflowing) {
        if (d.bubble_id) ids.add(d.bubble_id);
        if (d.source_region_id) ids.add(d.source_region_id);
        ids.add(d.id);
      }
    }
    return ids;
  }, [document, typographyLive.drafts]);

  const activeOrderIds = useMemo(() => {
    if (!document) return [] as string[];
    if (detectionMode === 'text') {
      const visibleSet = new Set(
        document.textRegions
          .filter(r => r.origin === 'automatic_text_detection' || r.origin === 'manual')
          .map(r => r.id),
      );
      const ordered = (document.readingOrder ?? []).filter(id => visibleSet.has(id));
      for (const id of visibleSet) if (!ordered.includes(id)) ordered.push(id);
      return ordered.length ? ordered : document.textRegions.map(r => r.id);
    }
    return document.bubbles.filter(b => !b.excluded).map(b => b.id);
  }, [document, detectionMode]);

  const readingOrderMap = useMemo(() => {
    const map: Record<string, number> = {};
    const order = document?.readingOrder ?? [];
    order.forEach((id, idx) => { map[id] = idx + 1; });
    return map;
  }, [document?.readingOrder]);

  const reorderOrderMap = useMemo(() => {
    const map: Record<string, number> = {};
    reorderQueue.forEach((id, idx) => { map[id] = idx + 1; });
    return map;
  }, [reorderQueue]);

  useEffect(() => {
    setReorderMode(false);
    setReorderQueue([]);
  }, [document?.pageId, detectionMode]);

  const selectedBoxBounds = useMemo<[number, number] | null>(() => {
    if (!activeDialogue || !document) return null;
    const bubble = activeDialogue.bubble_id ? document.bubbles.find(b => b.id === activeDialogue.bubble_id) : undefined;
    if (bubble) return [bubble.rect[2], bubble.rect[3]];
    const region = activeDialogue.source_region_id ? document.textRegions.find(r => r.id === activeDialogue.source_region_id) : undefined;
    if (region) return [region.rect[2], region.rect[3]];
    return [activeDialogue.width, activeDialogue.height];
  }, [activeDialogue, document]);

  const canMergeBoxes = detectionMode === 'text' ? selectedTextIds.size >= 2 : selected.size >= 2;
  const canSplitBox = detectionMode === 'text' ? (selectedTextIds.size === 1 || (selectedTextIds.size === 0 && Boolean(activeTextId))) : selected.size === 1;

  const commitReorder = async (queue: string[]) => {
    setReorderMode(false);
    setReorderQueue([]);
    if (!api || !document || queue.length === 0) return;
    await action(async () => {
      await flushEdits();
      if (detectionMode === 'text') {
        const allIds = document.readingOrder?.length ? document.readingOrder : document.textRegions.map(r => r.id);
        const remaining = allIds.filter(id => !queue.includes(id));
        const next = await api.post<State>('/v1/reading-order', { ids: [...queue, ...remaining] });
        setState(next);
      } else {
        const allIds = document.bubbles.map(b => b.id);
        const remaining = allIds.filter(id => !queue.includes(id));
        const next = await api.post<State>('/v1/bubbles/reorder', { pageId: document.pageId, ids: [...queue, ...remaining] });
        setState(next);
      }
      setSaveNotice('Reading order updated.');
    });
  };

  const finishReorderMode = async () => { await commitReorder(reorderQueue); };

  const toggleReorderMode = async () => {
    if (reorderMode) { await finishReorderMode(); return; }
    if (!document || !activeOrderIds.length) return;
    setTool('select');
    setReorderQueue([]);
    setReorderMode(true);
  };

  const handleReorderClick = (id: string) => {
    const existingIdx = reorderQueue.indexOf(id);
    if (existingIdx >= 0) {
      setReorderQueue(reorderQueue.slice(0, existingIdx));
      return;
    }
    const nextQueue = [...reorderQueue, id];
    if (activeOrderIds.length > 0 && nextQueue.length >= activeOrderIds.length) {
      void commitReorder(nextQueue);
    } else {
      setReorderQueue(nextQueue);
    }
  };

  const sortRtlNow = async () => {
    if (!api || !document) return;
    setReorderMode(false);
    setReorderQueue([]);
    await action(async () => {
      await flushEdits();
      const route = detectionMode === 'text' ? '/v1/text-regions/sort-rtl' : '/v1/bubbles/sort-rtl';
      const next = await api.post<State>(route, { pageId: document.pageId });
      setState(next);
      setSaveNotice('Bounding boxes sorted into Manga RTL reading order.');
    });
  };

  const mergeSelectedBoxes = async () => {
    if (!api || !document) return;
    const ids = detectionMode === 'text' ? [...selectedTextIds] : [...selected];
    if (ids.length < 2) return;
    await action(async () => {
      await flushEdits();
      const route = detectionMode === 'text' ? '/v1/text-regions/merge' : '/v1/bubbles/merge';
      const res = await api.post<State & { mergedId: string }>(route, { pageId: document.pageId, ids });
      setState(res);
      await applyAutoFitBatch(api, setState);
      if (detectionMode === 'text') {
        setSelectedTextIds(new Set([res.mergedId]));
        setActiveTextId(res.mergedId);
        const linkedDlg = res.document?.dialogues.find(d => d.source_region_id === res.mergedId);
        setSelectedDialogueId(linkedDlg?.id ?? null);
        typography.select(linkedDlg?.id ?? null);
      } else {
        setSelected(new Set([res.mergedId]));
        const region = res.document?.textRegions.find(r => r.bubbleId === res.mergedId);
        setActiveTextId(region?.id ?? null);
        setSelectedTextIds(region ? new Set([region.id]) : new Set());
        const linkedDlg = res.document?.dialogues.find(d => d.bubble_id === res.mergedId || (region && d.source_region_id === region.id));
        setSelectedDialogueId(linkedDlg?.id ?? null);
        typography.select(linkedDlg?.id ?? null);
      }
      setSaveNotice('Merged selected boxes cleanly.');
    });
  };

  const splitSelectedBox = async () => {
    if (!api || !document) return;
    const targetId = detectionMode === 'text'
      ? (selectedTextIds.size === 1 ? [...selectedTextIds][0] : activeTextId)
      : (selected.size === 1 ? [...selected][0] : null);
    if (!targetId) return;
    await action(async () => {
      await flushEdits();
      const route = detectionMode === 'text' ? '/v1/text-regions/split' : '/v1/bubbles/split';
      const res = await api.post<State & { splitIds: string[]; focusId: string }>(route, { pageId: document.pageId, id: targetId });
      setState(res);
      await applyAutoFitBatch(api, setState);
      const focusId = res.focusId || res.splitIds?.[1] || res.splitIds?.[0];
      if (focusId) {
        if (detectionMode === 'text') {
          setSelectedTextIds(new Set([focusId]));
          setActiveTextId(focusId);
          setActiveLayer('source');
          const linkedDlg = res.document?.dialogues.find(d => d.source_region_id === focusId);
          setSelectedDialogueId(linkedDlg?.id ?? null);
          typography.select(linkedDlg?.id ?? null);
        } else {
          setSelected(new Set([focusId]));
          setActiveLayer('bubble');
          const region = res.document?.textRegions.find(r => r.bubbleId === focusId);
          setActiveTextId(region?.id ?? null);
          setSelectedTextIds(region ? new Set([region.id]) : new Set());
          const linkedDlg = res.document?.dialogues.find(d => d.bubble_id === focusId || (region && d.source_region_id === region.id));
          setSelectedDialogueId(linkedDlg?.id ?? null);
          typography.select(linkedDlg?.id ?? null);
        }
        setRightCollapsed(false);
        requestAnimationFrame(() => window.document.getElementById('typography-text')?.focus());
      }
      setSaveNotice('Split bounding box into two regions.');
    });
  };

  const expandSelectedBox = async () => {
    if (!api || !document) return;
    const bubbleTarget = activeDialogue?.bubble_id ?? (detectionMode === 'bubble' && selected.size === 1 ? [...selected][0] : null);
    const regionTarget = activeDialogue?.source_region_id ?? (activeText?.id ?? null);
    if (!bubbleTarget && !regionTarget) return;
    setExpandBusy(true);
    try {
      await action(async () => {
        await flushEdits();
        const route = bubbleTarget ? `/v1/bubbles/${bubbleTarget}/expand` : `/v1/text-regions/${regionTarget}/expand`;
        const next = await api.post<State>(route, { pageId: document.pageId, paddingRatio: 0.15 });
        setState(next);
        await applyAutoFitBatch(api, setState);
        setSaveNotice('Expanded bounding box by 15% and refitted font.');
      });
    } finally {
      setExpandBusy(false);
    }
  };

  qolActionsRef.current = {
    reorderMode,
    canMerge: canMergeBoxes,
    canSplit: canSplitBox,
    toggleReorderMode,
    finishReorderMode,
    mergeSelectedBoxes,
    splitSelectedBox,
  };

  const qolContextValue = {
    reorderMode,
    reorderOrder: reorderOrderMap,
    reorderNextNumber: reorderQueue.length + 1,
    reorderTotal: activeOrderIds.length,
    readingOrderMap,
    onReorderClick: handleReorderClick,
    onFinishReorder: () => { void finishReorderMode(); },
    overflowIds,
    selectedTextIds,
    onTextMultiSelect: selectTextMulti,
  };

  const currentTextNumber = activeText && document ? Math.max(1, document.textRegions.indexOf(activeText) + 1) : null;
  const inspectorItemLabel = active && currentBubbleNumber !== null
    ? `Bubble #${String(currentBubbleNumber).padStart(2, '0')}`
    : currentTextNumber !== null
      ? `Text #${String(currentTextNumber).padStart(2, '0')}`
      : activeDialogue
        ? 'Box'
        : 'Inspector';

  const bubbleHeaderNode = (
    <div className="bubble-header-row">
      <span className="text-[11px] font-semibold tracking-tight text-[#F3F4F6] truncate">{inspectorItemLabel}</span>
      <div className="flex items-center gap-0.5 shrink-0" role="group" aria-label="Box actions">
        <button
          type="button"
          className="bubble-header-icon-btn"
          style={{ width: 28, height: 28, minWidth: 28, minHeight: 28, padding: 0 }}
          disabled={!api || busy || running || activeOrderIds.length < 2}
          onClick={() => void sortRtlNow()}
          title="Sort RTL"
          aria-label="Sort RTL"
        >
          <ArrowRightLeft size={13} />
        </button>
        <button
          type="button"
          className="bubble-header-icon-btn"
          style={{ width: 28, height: 28, minWidth: 28, minHeight: 28, padding: 0 }}
          aria-pressed={reorderMode}
          disabled={!api || busy || running || activeOrderIds.length === 0}
          onClick={() => void toggleReorderMode()}
          title="Reorder Bubbles (O)"
          aria-label="Reorder Bubbles (O)"
        >
          <ListOrdered size={13} />
        </button>
        <button
          type="button"
          className="bubble-header-icon-btn"
          style={{ width: 28, height: 28, minWidth: 28, minHeight: 28, padding: 0 }}
          disabled={!api || busy || running || !canMergeBoxes}
          onClick={() => void mergeSelectedBoxes()}
          title="Merge Selected (M)"
          aria-label="Merge Selected (M)"
        >
          <Combine size={13} />
        </button>
        <button
          type="button"
          className="bubble-header-icon-btn"
          style={{ width: 28, height: 28, minWidth: 28, minHeight: 28, padding: 0 }}
          disabled={!api || busy || running || !canSplitBox}
          onClick={() => void splitSelectedBox()}
          title="Split Bubble (S)"
          aria-label="Split Bubble (S)"
        >
          <SplitSquareHorizontal size={13} />
        </button>
        <button
          type="button"
          className="bubble-header-icon-btn"
          style={{ width: 28, height: 28, minWidth: 28, minHeight: 28, padding: 0 }}
          disabled={!api || !document || busy || running}
          onClick={() => createDialogue()}
          title="New Box"
          aria-label="New Box"
        >
          <Plus size={13} />
        </button>
        <button
          type="button"
          className="bubble-header-icon-btn danger"
          style={{ width: 28, height: 28, minWidth: 28, minHeight: 28, padding: 0 }}
          disabled={!api || busy || running || !(active || activeText || activeDialogue)}
          onClick={() => {
            if (activeDialogue && !active && !activeText) deleteDialogue(activeDialogue.id);
            else if (detectionMode === 'text' && activeText) deleteTextRegion(activeText.id);
            else if (active) deleteActiveBubble();
          }}
          title="Delete Box (Del)"
          aria-label="Delete Box (Del)"
        >
          <Trash2 size={13} />
        </button>
      </div>
    </div>
  );

  const parsedResizeW = Math.round(Number(resizeWidth));
  const parsedResizeH = Math.round(Number(resizeHeight));
  const resizeValid = Number.isFinite(parsedResizeW) && Number.isFinite(parsedResizeH) && parsedResizeW >= 64 && parsedResizeH >= 64 && parsedResizeW <= 12000 && parsedResizeH <= 12000;
  const resizeDirty = Boolean(document && (parsedResizeW !== document.width || parsedResizeH !== document.height));
  const resizeScopeAll = Boolean(detectAll && (state.chapter?.pages.length ?? 1) > 1);
  const applyPageResize = () => {
    if (!api || !document || busy || running || !resizeValid) return;
    const scope = resizeScopeAll ? 'chapter' : 'page';
    void action(async () => {
      await flushEdits();
      const next = await api.post<State>('/v1/page/resize', { width: parsedResizeW, height: parsedResizeH, scope });
      frames.clearCache();
      await refresh(api, true, next, () => viewport.reset());
      setSaveNotice(`Resized ${scope === 'chapter' ? 'all pages' : 'page'} to ${parsedResizeW} × ${parsedResizeH}px.`);
    }, `Resizing ${scope === 'chapter' ? 'all pages' : 'page'}…`);
  };
  const pageDimensionsNode = document ? (
    <div className="spot-brush-section flex flex-col gap-2 pt-2 border-t border-[#222633]">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[10px] font-semibold uppercase tracking-wider text-[#8A909E]">Dimensions (px)</span>
        <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-[#1A1E29] border border-[#2A3040] text-[#D0D5DD] tabular-nums">
          {resizeScopeAll ? 'All Pages' : `${document.width}×${document.height}`}
        </span>
      </div>
      <div className="flex items-end gap-1.5">
        <label className="flex flex-col gap-1 flex-1 min-w-0 m-0">
          <span className="text-[9px] font-semibold uppercase tracking-wider text-[#6B7280] text-center">Width</span>
          <input
            type="number"
            aria-label="Page width (px)"
            min={64}
            max={12000}
            value={resizeWidth}
            disabled={!api || busy || running}
            onChange={event => {
              const raw = event.target.value;
              setResizeWidth(raw);
              if (lockAspect && document.width > 0) {
                const n = Number(raw);
                if (Number.isFinite(n) && n > 0) {
                  setResizeHeight(String(Math.max(64, Math.min(12000, Math.round((n * document.height) / document.width)))));
                }
              }
            }}
            className="w-full h-7 px-2 rounded bg-[#14171F] border border-[#2A3040] text-[#F3F4F6] text-[11px] font-semibold text-center tabular-nums"
          />
        </label>
        <button
          type="button"
          aria-label="Lock aspect ratio"
          aria-pressed={lockAspect}
          disabled={!api || busy || running}
          onClick={() => setLockAspect(value => !value)}
          title={lockAspect ? 'Aspect ratio locked (click to unlock)' : 'Aspect ratio unlocked (click to lock)'}
          className={`h-7 w-7 shrink-0 inline-flex items-center justify-center rounded border transition-colors ${lockAspect ? 'bg-[#E11D48] border-[#E11D48] text-white' : 'bg-[#1A1E29] border-[#2A3040] text-[#8A909E] hover:text-[#F3F4F6]'}`}
        >
          {lockAspect ? <Link2 size={12} /> : <Link2Off size={12} />}
        </button>
        <label className="flex flex-col gap-1 flex-1 min-w-0 m-0">
          <span className="text-[9px] font-semibold uppercase tracking-wider text-[#6B7280] text-center">Height</span>
          <input
            type="number"
            aria-label="Page height (px)"
            min={64}
            max={12000}
            value={resizeHeight}
            disabled={!api || busy || running}
            onChange={event => {
              const raw = event.target.value;
              setResizeHeight(raw);
              if (lockAspect && document.height > 0) {
                const n = Number(raw);
                if (Number.isFinite(n) && n > 0) {
                  setResizeWidth(String(Math.max(64, Math.min(12000, Math.round((n * document.width) / document.height)))));
                }
              }
            }}
            className="w-full h-7 px-2 rounded bg-[#14171F] border border-[#2A3040] text-[#F3F4F6] text-[11px] font-semibold text-center tabular-nums"
          />
        </label>
      </div>
      <div className="control-pair">
        <button
          type="button"
          className={`studio-action ${resizeDirty && resizeValid ? 'primary' : ''}`}
          disabled={!api || busy || running || !resizeValid || (!resizeDirty && !resizeScopeAll)}
          onClick={applyPageResize}
        >
          Apply
        </button>
        <button
          type="button"
          className="studio-action"
          disabled={!api || busy || running || !resizeDirty}
          onClick={() => {
            setResizeWidth(String(document.width));
            setResizeHeight(String(document.height));
          }}
        >
          Reset
        </button>
      </div>
    </div>
  ) : null;

  const applyHealingRemove = () => {
    if (!api || !document || busy || running) return;
    if (!healingStrokes.some(s => s.mode === 'add')) {
      if (canCleanSelected) clean();
      return;
    }
    const progressLabel =
      healEngineMode === 'local'
        ? 'Local LaMa Inpainting…'
        : healEngineMode === 'ai'
          ? 'Gemini AI Lineart Inpainting…'
          : 'Smart Inpainting (Local LaMa / AI)…';
    void action(async () => {
      await flushEdits();
      const healed = await api.post<{ state: State; result: { method: string; reason?: string; changedPixels: number } }>('/v1/healing/roi', {
        pageId: document.pageId,
        strokes: healingStrokes.map(s => ({
          points: s.points.map(p => [Math.round(p.x), Math.round(p.y)]),
          radius: s.radius,
          mode: s.mode,
        })),
        radius: brushRadius,
        dilation: healingDilation,
        contextPadding: healingContextPadding,
        method,
        engine: healEngineMode,
      });
      setHealingStrokes([]);
      await refresh(api, true);
      setSaveNotice(healed.result?.reason || `Removed via ${healed.result?.method || 'Local LaMa ONNX'}.`);
    }, progressLabel);
  };

  const spotBrushControlsNode = (
    <div className="spot-brush-section flex flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[10px] font-semibold uppercase tracking-wider text-[#8A909E]">
          {healEngineMode === 'local' ? 'Spot Clean & Local LaMa' : healEngineMode === 'ai' ? 'Spot Clean & AI Remove' : 'Spot Clean & Smart Remove'}
        </span>
        <span className="text-[10px] text-[#6B7280] tabular-nums">{brushRadius} px</span>
      </div>
      <div className="grid grid-cols-3 gap-1 p-0.5 rounded-md bg-[#0E1015] border border-[#222633]" role="group" aria-label="Inpaint Engine">
        {([
          { id: 'auto', label: 'Auto' },
          { id: 'local', label: 'Local' },
          { id: 'ai', label: 'AI Art' },
        ] as const).map(opt => (
          <button
            key={opt.id}
            type="button"
            aria-pressed={healEngineMode === opt.id}
            onClick={() => setHealEngineMode(opt.id)}
            title={opt.id === 'local' ? 'Local Manga Structure, Screentone & LaMa ONNX' : opt.id === 'ai' ? 'Gemini AI Lineart Reconstruction' : 'Auto: Local Screentone + AI Lineart on complex areas'}
            className={`text-[10px] font-semibold py-1 rounded transition-colors ${healEngineMode === opt.id ? 'bg-[#E11D48] text-white' : 'text-[#8A909E] hover:text-[#F3F4F6]'}`}
          >
            {opt.label}
          </button>
        ))}
      </div>
      <div className="control-pair">
        <button
          type="button"
          className={`studio-action flex items-center justify-center gap-1.5 ${tool === 'heal-brush' ? 'primary' : ''}`}
          aria-pressed={tool === 'heal-brush'}
          disabled={!api || !document || busy || running}
          onClick={() => {
            setHealingMode('ai-brush');
            setHealBrushMode('add');
            activateTool(tool === 'heal-brush' ? 'select' : 'heal-brush');
          }}
          title="Paint purple mask over SFX or artifacts, then click Remove (Shortcut: B)"
        >
          <Paintbrush size={12} /> Spot Brush (B)
        </button>
        <button
          type="button"
          className="studio-action flex items-center justify-center gap-1.5"
          disabled={!canCleanSelected || busy || running}
          onClick={clean}
          title={showTextClean && textCleanGuidance ? textCleanGuidance : 'Re-run inpainting inside the selected region'}
        >
          <RotateCcw size={12} /> Re-Clean
        </button>
      </div>
      <div className="flex items-center justify-between gap-1">
        {[10, 20, 40, 60, 100].map(sz => (
          <button
            key={sz}
            type="button"
            disabled={!api || !document || busy || running}
            onClick={() => {
              setBrushRadius(sz);
              if (tool !== 'heal-brush') activateTool('heal-brush');
            }}
            className={`flex-1 py-1 text-[10px] font-semibold rounded border transition-colors tabular-nums ${brushRadius === sz ? 'bg-[#E11D48] border-[#E11D48] text-white' : 'bg-[#14171F] border-[#262B38] text-[#8A909E] hover:text-[#F3F4F6]'}`}
          >
            {sz}
          </button>
        ))}
      </div>
      <label className="flex flex-col gap-1 text-[11px] text-[#8A909E] m-0">
        <span>Brush Size: <strong className="text-[#D0D5DD] font-semibold tabular-nums">{brushRadius}px</strong></span>
        <input
          type="range"
          aria-label="Spot brush size"
          min={4}
          max={100}
          value={brushRadius}
          disabled={!api || !document || busy || running}
          onChange={event => setBrushRadius(Number(event.target.value))}
          className="w-full accent-[#E11D48] cursor-pointer"
        />
      </label>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          title="Paint purple SFX mask"
          aria-label="Purple mask brush"
          aria-pressed={tool === 'heal-brush' && healBrushMode === 'add'}
          disabled={!api || !document || busy || running}
          onClick={() => { setHealBrushMode('add'); activateTool('heal-brush'); }}
          className={`h-8 w-8 shrink-0 inline-flex items-center justify-center rounded border ${tool === 'heal-brush' && healBrushMode === 'add' ? 'bg-[#A855F7]/25 border-[#A855F7] text-[#E9D5FF]' : 'bg-[#14171F] border-[#262B38] text-[#8A909E]'}`}
        >
          <Paintbrush size={13} />
        </button>
        <button
          type="button"
          title="Erase purple mask"
          aria-label="Erase healing mask"
          aria-pressed={tool === 'heal-brush' && healBrushMode === 'erase'}
          disabled={!api || !document || busy || running}
          onClick={() => { setHealBrushMode('erase'); activateTool('heal-brush'); }}
          className={`h-8 w-8 shrink-0 inline-flex items-center justify-center rounded border ${tool === 'heal-brush' && healBrushMode === 'erase' ? 'bg-[#F43F5E]/20 border-[#F43F5E] text-[#FDA4AF]' : 'bg-[#14171F] border-[#262B38] text-[#8A909E]'}`}
        >
          <Eraser size={13} />
        </button>
        <button
          type="button"
          title="Clear purple mask strokes"
          aria-label="Clear purple mask strokes"
          disabled={!healingStrokes.length || busy || running}
          onClick={() => setHealingStrokes([])}
          className="h-8 w-8 shrink-0 inline-flex items-center justify-center rounded border bg-[#14171F] border-[#262B38] text-[#8A909E] hover:text-[#F3F4F6] disabled:opacity-40"
        >
          <X size={13} />
        </button>
        <button
          type="button"
          disabled={!api || !document || busy || running || !healingStrokes.some(s => s.mode === 'add')}
          onClick={applyHealingRemove}
          className="flex-1 h-8 inline-flex items-center justify-center gap-1.5 rounded bg-[#E11D48] hover:bg-[#BE123C] disabled:opacity-40 text-white text-[11px] font-semibold transition-colors"
          title={healEngineMode === 'local' ? 'Remove masked SFX using Local LaMa ONNX' : healEngineMode === 'ai' ? 'Remove masked SFX using Gemini AI Lineart Reconstruction' : 'Remove masked SFX using Smart Auto (Local LaMa ONNX / Gemini AI)'}
        >
          <Sparkles size={12} /> Remove
        </button>
      </div>
      {preview && (
        <div className="flex flex-col gap-1 pt-1 border-t border-[#222633]">
          <p className="text-[11px] text-[#8A909E] m-0">Inspect the mask before confirming cleaning.</p>
          {Array.isArray(preview.analysis.warnings) && preview.analysis.warnings.map((warning, i) => (
            <p className="warning-note m-0" key={i}>{String(warning)}</p>
          ))}
        </div>
      )}
    </div>
  );
  const commitBubbleRect = async (id: string, rect: RegionRect) => {
    if (!api || busy || running) throw new Error('Wait until the editor is ready.');
    setBusy(true); setPreview(null); setMaskUrl(null);
    try { setState(await api.post<State>(`/v1/bubbles/${encodeURIComponent(id)}/geometry`, { rect })); }
    catch (reason) { reportError(reason); throw reason; }
    finally { setBusy(false); }
  };
  const commitRegionRect = async (id: string, rect: RegionRect) => {
    if (!api || busy || running) throw new Error('Wait until the local engine is ready.');
    setBusy(true); setError(''); setSaveNotice('');
    try { setState(await api.post<State>(`/v1/text-regions/${encodeURIComponent(id)}`, { rect })); }
    catch (reason) { reportError(reason); throw reason; }
    finally { setBusy(false); }
  };
  const editTextRegion = (region: TextRegion) => { if (!busy && !running) { selectTextRegion(region.id); setTextEditorError(''); setTextEditor(sessionForRegion(region)); } };
  const saveEditorText = async (value: string) => {
    if (!api || !textEditor || busy || running) return;
    setBusy(true); setError(''); setSaveNotice(''); setTextEditorError('');
    try {
      const previousIds = new Set(document?.textRegions.map(region => region.id));
      const next = textEditor.id ? await api.post<State>(`/v1/text-regions/${encodeURIComponent(textEditor.id)}`, { text: value }) : await api.post<State>('/v1/text-regions', { rect: textEditor.rect, text: value, bubbleId: null });
      setState(next); setTextEditor(null); setTool('select'); setManualRect(null);
      const id = textEditor.id ?? next.document?.textRegions.find(region => !previousIds.has(region.id))?.id ?? null;
      setActiveTextId(id); setRightCollapsed(false);
    } catch (reason) { reportError(reason); setTextEditorError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setBusy(false); }
  };
  const preparePreview = () => { if (api && canPreview) void action(async () => {
    setRightCollapsed(false);
    await flushEdits();
    const result = await requestSelectionPreview(api);
    const url = await api.image('preview-overlay');
    setPreview(result); setMaskUrl(url); setShowMask(true);
  }); };
  const activeJob = jobActive ? state.job : null;
  const operationMessage = activeJob?.message || operation;
  const pages = state.chapter?.pages;
  const pageCount = pages?.length ?? 1;
  const pageIndex = pages?.findIndex(page => page.id === (pendingPageId ?? state.chapter?.activePageId)) ?? 0;
  const canNavigate = Boolean(api) && !jobActive && (!busy || navigation.running);
  const goToAdjacentPage = (offset: number) => {
    const page = pages?.[pageIndex + offset];
    return page && canNavigate ? () => switchPage(page.id) : undefined;
  };

  return <TooltipProvider delayDuration={350}><div className={`app density-${density.toLowerCase()}`}>
    <input ref={fileInput} className="visually-hidden" type="file" accept=".png,.jpg,.jpeg,.webp,.mangaclean" multiple onChange={event => { onFiles([...event.target.files ?? []]); event.target.value = ''; }} />
    <input ref={folderInput} className="visually-hidden" type="file" multiple {...{webkitdirectory:''}} onChange={event=>{const images=[...event.target.files ?? []].filter(file=>/\.(png|jpe?g|webp)$/i.test(file.name)); if (images.length) onFiles(images); else setError('No PNG, JPEG, or WEBP images were found in that folder.'); event.target.value='';}} />
    {activeView === 'home' ? (
      <AtelierHomeScreen
        currentProject={displayDocument}
        state={state}
        connected={Boolean(api)}
        api={api}
        activeProjectId={activeProjectId}
        onOpenProject={choose}
        onOpenFolder={chooseFolder}
        onNewProject={(details) => {
          const list = addOrUpdateRecentProject({
            seriesTitle: details.series,
            chapterTitle: `Chapter ${details.chapter}`,
            chapterNumber: parseInt(details.chapter, 10) || 1,
            sourceLang: details.sourceLang,
            targetLang: details.targetLang,
            preset: details.preset,
            coverImage: details.coverImage,
            folderPath: details.folderPath || '',
            pagesCount: details.files?.length || 0,
            status: 'detected',
            statusLabel: 'Initialized / Ready',
            imagePaths: details.files?.map(f => (f as any)?.path || f.name)
          });
          const projId = list[0]?.id;
          if (projId) setActiveProjectId(projId);
          if (details.files && details.files.length > 0) {
            bindingProjectIdRef.current = projId || null;
            onFiles(details.files);
          } else {
            bindingProjectIdRef.current = projId || null;
            setSaveNotice(`Project "${details.series} - Ch. ${details.chapter}" initialized (${details.preset}). Select chapter images.`);
            chooseFolder();
          }
        }}
        onResumeSession={() => setActiveView('workspace')}
        onSelectProjectCard={async (project) => {
          if (activeProjectId === project.id && displayDocument) {
            setActiveView('workspace');
            return;
          }
          if (project.folderPath) {
            void action(async () => {
              await flushEdits();
              await typography.abandon();
              const client = api ?? await connect();
              setApi(client);
              setOperation(`Opening ${project.seriesTitle}…`);
              const next = await client.openPath(project.folderPath!, true);
              frames.clearCache();
              setActiveProjectId(project.id);
              await refresh(client, true, next, () => {
                resetSelection();
                setQueuedPages(new Set());
                setTool('select');
                viewport.reset();
                setActiveView('workspace');
              });
            }, `Opening ${project.seriesTitle}…`);
            return;
          }
          bindingProjectIdRef.current = project.id;
          setSaveNotice(`Link raw manga folder to "${project.seriesTitle} - Ch. ${project.chapterNumber}".`);
          chooseFolder();
        }}
        onOpenSettings={() => setSettings(true)}
        onDropFiles={onFiles}
      />
    ) : (
      <>
        <StudioHeader
          onHome={() => {
            syncActiveProjectProgress();
            setActiveView('home');
          }}
          isHome={false}
          processing={jobActive}
          scanBusy={scanBusy}
          translateBusy={translateBusy}
          document={displayDocument}
          busy={busy || running || regionGesture || Boolean(textEditor)}
      tools={document && <ToolRail tool={tool} onTool={activateTool} ready={Boolean(api)} hasPreview={Boolean(preview && !preview.textRegionId)} busy={busy || running || regionGesture || Boolean(textEditor)} canPreview={canPreview} cleanHint={headerCleanHint} onPreview={preparePreview} onHealing={() => { setRightCollapsed(false); setHealingMode('ai-brush'); setTool('heal-brush'); }} />}
      onOpen={choose} onOpenFolder={chooseFolder} onSave={() => download('project')} onExport={() => { void flushEdits().finally(() => setExportOpen(true)); }} onUndo={undo} onRedo={redo} onSettings={() => setSettings(true)}
      onTranslate={api && document && !pendingPageId ? translate : undefined} onProcess={()=>scan()}
      onToggleAll={()=>setDetectAll(value=>!value)} detectAll={detectAll && pageCount > 1}
      pageCount={pageCount} pages={document ? {number:pageIndex + 1,previous:goToAdjacentPage(-1),next:goToAdjacentPage(1)} : undefined}
      view={document && <ContextToolbar leftCollapsed={leftCollapsed} rightCollapsed={rightCollapsed} onToggleLeft={() => setLeftCollapsed(value => !value)} onToggleRight={() => setRightCollapsed(value => !value)}>
        <ViewportModeControls controller={viewport} disabled={false} />
        <label><input type="checkbox" checked={showRulers} onChange={event=>setShowRulers(event.target.checked)} /> Show pixel rulers</label>
        {state.chapter && queuedPages.size > 0 && <button disabled={!canScan} onClick={()=>scan('selected')}>Process selected pages</button>}
        <IconButton label={detectionMode === "text" ? "Toggle text boxes" : "Toggle bubble overlays"} active={showBoxes} onClick={() => setShowBoxes(value => !value)}><Layers3 size={16} /></IconButton>
        <IconButton label="Toggle mask preview" active={showMask} disabled={!maskUrl} onClick={() => setShowMask(value => !value)}><Eye size={16} /></IconButton>
      </ContextToolbar>}
      detectionMode={detectionMode} overlayMode={composition.text_mode === 'overlay'} onClean={clean} canScan={canScan} canClean={canCleanSelected} cleanHint={headerCleanHint} />
    {document && (tool === 'manual' || tool === 'text' || tool.startsWith('mask-')) && <div className="context-toolbar"><div className="context-controls">
      {(tool === 'manual' || tool === 'text') && <><span className="context-rect">{manualRect ? `Native area: ${manualRect.join(', ')}` : 'Draw a native text rectangle on either canvas'}</span><FeatureBadge>BOX</FeatureBadge></>}
      {tool.startsWith('mask-') && <><label>Radius <input aria-label="Mask brush radius" type="range" min="1" max="40" value={brushRadius} onChange={event => setBrushRadius(Number(event.target.value))} />{brushRadius}px</label><select aria-label="Preview brush mode" value={tool} onChange={event => activateTool(event.target.value as Tool)}><option value="mask-add">Add to preview mask</option><option value="mask-erase">Erase from preview mask</option></select></>}
    </div></div>}
    <main className="workarea">

      {document && !leftCollapsed && (state.chapter ? <ChapterNavigator pendingPageId={pendingPageId} processingPageId={jobActive ? state.job?.currentPageId : null} chapter={state.chapter} selected={queuedPages} expanded={navigatorExpanded} disabled={busy || jobActive} onExpand={()=>setNavigatorExpanded(value=>!value)} onPage={switchPage} onAdd={addPages} onFolder={addFolder} onSelected={(id,checked)=>setQueuedPages(previous=>{const next=new Set(previous);if(checked)next.add(id);else next.delete(id);return next;})} /> : <div className="left-dock-container" style={{width:leftWidth}}><PageNavigator document={document} originalUrl={originalUrl} original={original} working={working} controller={viewport} onCollapse={()=>setLeftCollapsed(true)} onOpen={addPages}/><button disabled={busy || jobActive} onClick={addPages}>Add pages</button></div>)}
      <div className="canvas-column">
        {saveNotice && <div className="save-notice" role="status">{saveNotice}</div>}
        {error && <div className="error-banner" role="alert"><CircleHelp size={17} /><div><span>{error}</span>{exportIssues && <><p>Halaman {exportIssues.pageNumber}: {exportIssues.pageName}. Proyek tetap dapat disimpan.</p><ul style={{ maxHeight: 160, overflowY: 'auto' }}>{exportIssues.issues.map(issue => <li key={issue.dialogueId}><strong>{issue.dialogueLabel}</strong> · {issue.candidateNumber ? `Candidate ${String(issue.candidateNumber).padStart(2, '0')}` : 'Tanpa kandidat terhubung'}<br />{issue.reason}<br />Requested: {issue.requestedFamily} / {issue.requestedWeight} / {issue.requestedSize}px · Actual: {issue.resolvedFamily ?? 'tidak tersedia'} / {issue.resolvedWeight ?? '—'} / {issue.resolvedSize ?? '—'}px<br /><small>Dialogue ID: {issue.dialogueId} · Bubble ID: {issue.bubbleId ?? '—'}</small><br /><button disabled={busy || running || document?.pageId !== exportIssues.pageId || !document?.dialogues.some(text => text.id === issue.dialogueId)} onClick={() => { const text = document?.dialogues.find(text => text.id === issue.dialogueId); if (!text || document?.pageId !== exportIssues.pageId) return; selectDialogue(text.id); setShowTypography(true); setShowSelection(true); viewport.update({ pan: { x: text.x + text.width / 2 - document.width / 2, y: text.y + text.height / 2 - document.height / 2 } }); }}>Pilih dan perbaiki Dialogue</button></li>)}</ul></>}</div>{!api && !exportIssues && <button disabled={busy} onClick={reconnect}>Reconnect</button>}<button aria-label="Dismiss error" onClick={() => { setError(''); setExportIssues(null); }}><X size={16} /></button></div>}
        {document ? <QolCanvasContext.Provider value={qolContextValue}><CanvasWorkspace bubbleStatuses={bubbleStatuses} detectionMode={detectionMode} showRulers={showRulers} activeLayer={cachedPreview ? null : activeLayer} pcdStage={pcdStage} onPcdStage={stage => { setPcdStage(stage); if (stage !== 'mask' && !preview) setShowMask(false); }} healingStrokes={cachedPreview ? undefined : healingStrokes} healBrushMode={healBrushMode} typography={{ session: typography, dialogues: cachedPreview ? [] : document.dialogues ?? [], selected: selectedDialogueId, visible: !cachedPreview && showTypography, coverText: composition.text_mode === 'overlay', onSelect: selectDialogue, onEdit: selectDialogue }} interaction={interaction} editable={Boolean(api) && !pendingPageId && !busy && !running && !textEditor} showRegions={showRegions} showSelection={!cachedPreview && showSelection} onEditText={editTextRegion} onDeselect={() => { setActiveLayer(null);setSelected(new Set()); setSelectedTextIds(new Set()); setActiveTextId(null); setSelectedDialogueId(null); typography.select(null); setPreview(null); setMaskUrl(null); }} onCommitBubble={commitBubbleRect} onCommitRegion={commitRegionRect} onGesture={value => { setRegionGesture(value); if (value) { setSaveNotice(''); setPreview(null); setMaskUrl(null); } }} controller={viewport} original={cachedPreview?.original ?? original} working={cachedPreview?.working ?? working} containers={containers} mask={cachedPreview ? null : mask} width={cachedPreview ? pendingPage!.width : document.width} height={cachedPreview ? pendingPage!.height : document.height} name={cachedPreview ? pendingPage!.name : document.sourceName} bubbles={cachedPreview ? (cachedPreview.bubbles ?? []) : document.bubbles.filter(bubble=>!bubble.excluded)} textRegions={cachedPreview ? cachedPreview.textRegions ?? [] : document.textRegions} selected={cachedPreview ? emptySelection : selected} selectedTextId={cachedPreview ? null : activeTextId} tool={pendingPageId ? 'select' : tool} brushRadius={brushRadius} showBoxes={showBoxes} showMask={!cachedPreview && showMask} showOriginal={showOriginal} showWorking={showWorking} layerOpacity={layerOpacity} eyedropperActive={eyedropperActive} pureColor={pureColor} onBrushRadiusChange={setBrushRadius} onSampleColor={rgb => { setPureColor(rgb); setEyedropperActive(false); setHealingMode('pure-paint'); setTool('heal-pure'); }} onBubble={selectFromScript} onRect={handleRectComplete} onBrush={editMask} onText={selectTextRegion} /></QolCanvasContext.Provider> : <div className="empty-workspace"><div className="empty-content"><div className="empty-icon"><MangaCleanLogo size={48} /></div><h1>Open a page to get started</h1><p>Press Ctrl+O, or choose a chapter folder.</p><div className="empty-actions"><button className="text-command primary large" onClick={choose}><FolderOpen size={18} /> Open Image or Project</button><button className="text-command large" onClick={chooseFolder}>Open Chapter Folder</button></div><span className="empty-hint">PNG, JPEG, WEBP, or .mangaclean · Processing stays on this computer</span></div></div>}
      </div>
      {document && !rightCollapsed && <div className="right-dock-container" inert={Boolean(pendingPageId)} style={{ width: rightWidth }}><InspectorDock document={document} selected={selected} onSelect={selectFromScript} tab="Script" onTab={() => {}} onCollapse={() => setRightCollapsed(true)}>
        <section className="selection-properties" aria-label="Selected object properties">
          {active || activeText || activeDialogue || manualRect ? <>
            {tool === 'manual' && manualRect && <button disabled={!api || busy || jobActive} onClick={addManualBubble}>Add manual bubble region</button>}
            {active?.manualRegion && <button disabled={!api || busy || jobActive || active.hasAppliedMask} title={active.hasAppliedMask ? 'Undo cleaning before deleting this region' : 'Keep linked text and artwork'} onClick={deleteManualBubble}>Delete manual bubble region</button>}
            {document && <>{linkedDialogues.length > 1 && <TypographyLayerList session={typography} dialogues={linkedDialogues} selected={activeDialogue?.id ?? null} onSelect={selectDialogue} />}
              <TypographyControls
                api={api}
                session={typography}
                selected={activeDialogue}
                disabled={!api || busy || running || regionGesture}
                onCreate={() => createDialogue()}
                onDelete={deleteDialogue}
                bubbleHeader={bubbleHeaderNode}
                onApprove={approveAndAdvance}
                boxBounds={selectedBoxBounds}
                onExpandBox={() => void expandSelectedBox()}
                expandBusy={expandBusy}
                canDraftEmptyBubble={Boolean((selected.size === 1 || activeText || manualRect) && !activeDialogue && api)}
                draftAnchorKey={active?.id ?? activeText?.id ?? (manualRect ? manualRect.join(',') : null)}
                onEnsureDialogue={ensureDialogueForSelection}
                spotBrushControls={spotBrushControlsNode}
                sourceControls={(activeText || active) ? (
                  <div className="source-field-container">
                    <label htmlFor="source-ocr-text">Original OCR</label>
                    <textarea id="source-ocr-text" rows={2} aria-label="Source transcription" value={activeText ? manualDraft : text} onFocus={()=>{sourceFocused.current=true;}} onBlur={()=>{sourceFocused.current=false;saveSource();}} onChange={event => { unapproveActiveBubble(); if (activeText) setManualDraft(event.target.value); else setText(event.target.value); }} disabled={busy || running} placeholder="Original OCR text…" />
                  </div>
                ) : null}
              /></>}
          </> : <>
            <TypographyControls
              api={api}
              session={typography}
              selected={null}
              disabled={true}
              bubbleHeader={bubbleHeaderNode}
              onCreate={() => createDialogue()}
              onDelete={deleteDialogue}
              sourceControls={null}
              spotBrushControls={spotBrushControlsNode}
            />
          </>}
          {pageDimensionsNode}
        </section>
      </InspectorDock><DockResizeHandle side="right" width={rightWidth} minimum={280} maximum={320} onResize={setRightWidth} /></div>}
    </main>
    </>
    )}
    {operationMessage && <div className="operation-overlay"><div className="operation-card"><div className="operation-spinner" role="progressbar" /><p role="status">{operationMessage}</p><progress aria-label="Operation progress" max={1} value={activeJob && typeof activeJob.progress === 'number' && activeJob.progress > 0 ? Math.min(1, activeJob.progress) : operationProgress} />{activeJob && <button disabled={activeJob.cancelRequested} onClick={() => { if (api) void api.post(`/v1/jobs/${activeJob.id}/cancel`).catch(reportError); }}>{activeJob.cancelRequested ? 'Cancelling…' : 'Cancel'}</button>}</div></div>}
    {textEditor && <SourceTextDialog session={textEditor} busy={busy} error={textEditorError} onClose={() => { if (!busy) setTextEditor(null); }} onSave={value => void saveEditorText(value)} />}
    {settings && <PreferencesDialog api={api} needsGeminiKey={settings === 'gemini-key'} onClose={() => setSettings(false)} density={density} onDensity={setDensity} exportFormat={exportFormat} onExportFormat={setExportFormat} provider={provider} onProvider={setProvider} detectionMode={detectionMode} onDetectionMode={mode => { setDetectionMode(mode); setShowBoxes(true); resetSelection(); if (tool.startsWith('mask-')) setTool('select'); }} textMode={composition.text_mode ?? 'clean'} onTextMode={document && api ? mode => changeComposition({text_mode:mode}) : undefined} includeFreeText={includeFreeText} onIncludeFreeText={setIncludeFreeText} busy={busy || jobActive || regionGesture || Boolean(textEditor)} onAtelierSettingsApplied={nextSettings => { setInpaintEngine(nextSettings.inpainting.defaultEngine); setHealingDilation(nextSettings.inpainting.autoDilation); setMethod(nextSettings.inpainting.defaultEngine === 'opencv' ? 'Telea Inpainting' : 'Auto / Recommended'); }} onReset={() => { setDensity('Balanced'); setLeftCollapsed(false); setRightCollapsed(false); setLeftWidth(150); setRightWidth(280); viewport.reset(); }} />}
    {exportOpen && document && api && (
      <QuickExportDialog
        onClose={() => setExportOpen(false)}
        onExport={kind => { setExportOpen(false); download(kind); }}
        width={document.width}
        height={document.height}
        busy={busy || running}
        chapterCount={state.chapter?.pages.length ?? 1}
        onExportZip={kind => { setExportOpen(false); exportChapterZip(kind); }}
        onExportPages={state.chapter ? kind => { setExportOpen(false); exportChapterFolder(kind); } : undefined}
        typographyNotice={<TypographyExportNotice session={typography} count={document.dialogues.filter(d => d.visible).length} />}
      />
    )}
  </div></TooltipProvider>;
}
