import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ClipboardPaste,
  Copy,
  Download,
  FileText,
  Info,
  Loader2,
  RotateCcw,
  Upload,
  X,
} from 'lucide-react';
import type { Api, Job, State } from '../api';
import {
  DEFAULT_PRESETS,
  loadAtelierSettings,
  resolveTranslationPrompt,
} from '../utils/settingsStorage';
import { ModalFrame } from './PreferencesDialog';

export interface ManualBridgeExportItem {
  tag: string;
  pageId: string;
  pageNumber: number;
  x: number;
  y: number;
  text: string;
  needsOcr: boolean;
  hasTranslation: boolean;
}

export interface ManualBridgeExportResponse {
  scope: 'page' | 'chapter';
  pageCount: number;
  activePageNumber: number;
  totalBubbles: number;
  missingOcrCount: number;
  ocrEngineLabel: string;
  promptPresetName: string;
  instructionBlock: string;
  items: ManualBridgeExportItem[];
  fullText: string;
  estimatedTokens: number;
}

export interface ManualBridgeIssue {
  tag: string;
  kind: 'unknown' | 'duplicate' | 'empty' | 'missing' | 'locked';
  reason: string;
}

export interface ManualBridgeValidationResponse {
  scope: 'page' | 'chapter';
  pageCount: number;
  activePageNumber: number;
  totalScopeBubbles: number;
  parsedCount: number;
  matchedCount: number;
  willApplyCount: number;
  skippedExistingCount: number;
  missingCount: number;
  unknownCount: number;
  duplicateCount: number;
  emptyCount: number;
  lockedCount: number;
  issuesCount: number;
  issues: ManualBridgeIssue[];
  allMatched: boolean;
}

export interface ManualBridgeApplyReceipt {
  batchId: string;
  appliedCount: number;
  skippedExistingCount: number;
  affectedPages: number;
  state: State;
}

export interface ManualBridgeModalProps {
  api: Api | null;
  initialScope: 'page' | 'chapter';
  pageCount: number;
  activePageNumber: number;
  includeFreeText: boolean;
  activeJob: Job | null;
  sourceName?: string;
  onClose: () => void;
  onJobStarted?: (job: Job) => void;
  onApplied: (receipt: ManualBridgeApplyReceipt) => void;
}

function formatTokenCount(count: number): string {
  if (count >= 1000) {
    return `${(count / 1000).toFixed(1).replace('.', ',')}k`;
  }
  return String(count);
}

function formatFileSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1).replace('.', ',')} KB`;
  return `${bytes} B`;
}

export function ManualBridgeModal({
  api,
  initialScope,
  pageCount,
  activePageNumber,
  includeFreeText,
  activeJob,
  sourceName,
  onClose,
  onJobStarted,
  onApplied,
}: ManualBridgeModalProps) {
  const [tab, setTab] = useState<'export' | 'import'>('export');
  const [scope, setScope] = useState<'page' | 'chapter'>(pageCount > 1 ? initialScope : 'page');
  const [includeCoords, setIncludeCoords] = useState(false);

  // Export state
  const [exportData, setExportData] = useState<ManualBridgeExportResponse | null>(null);
  const [exportLoading, setExportLoading] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [cancelledScopes, setCancelledScopes] = useState<Record<string, boolean>>({});
  const autoOcrTriggeredRef = useRef<Record<string, boolean>>({});
  const prevJobStatusRef = useRef<string | null>(null);

  // Import state
  const [importText, setImportText] = useState('');
  const [loadedFile, setLoadedFile] = useState<{ name: string; size: number } | null>(null);
  const [overwriteExisting, setOverwriteExisting] = useState(false);
  const [validation, setValidation] = useState<ManualBridgeValidationResponse | null>(null);
  const [validating, setValidating] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [applying, setApplying] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement>(null);

  const activePromptInfo = useMemo(() => {
    const settings = loadAtelierSettings();
    const presets = settings.translate?.presets?.length ? settings.translate.presets : DEFAULT_PRESETS;
    const presetId = settings.translate?.activePresetId || 'natural-id';
    const matched = presets.find(p => p.id === presetId);
    const presetName = presetId === 'custom' ? 'Kustom' : (matched?.name || 'Natural Santai');
    const style = resolveTranslationPrompt(presetId, settings.translate?.customPrompt || '', presets);
    const langPair = settings.translate?.langPair || 'JA → ID';
    return { presetName, style, langPair };
  }, []);

  const isOcrRunning = Boolean(
    activeJob &&
      activeJob.type === 'manual-ocr' &&
      (activeJob.status === 'running' || activeJob.status === 'queued'),
  );

  const fetchExport = useCallback(async () => {
    if (!api) return;
    setExportLoading(true);
    setExportError(null);
    try {
      const res = await api.post<ManualBridgeExportResponse>('/v1/translation/manual/export', {
        scope,
        includeCoords,
        includeFreeText,
        promptPresetName: activePromptInfo.presetName,
        promptStyle: activePromptInfo.style,
        langPair: activePromptInfo.langPair,
      });
      setExportData(res);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : 'Gagal menyiapkan ekspor teks.');
    } finally {
      setExportLoading(false);
    }
  }, [api, scope, includeCoords, includeFreeText, activePromptInfo]);

  useEffect(() => {
    void fetchExport();
  }, [fetchExport]);

  const startLocalOcr = useCallback(async () => {
    if (!api || isOcrRunning) return;
    setExportError(null);
    try {
      const job = await api.post<Job>('/v1/translation/manual/ocr/start', {
        scope,
        includeFreeText,
      });
      onJobStarted?.(job);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : 'Gagal menjalankan OCR lokal.');
    }
  }, [api, isOcrRunning, scope, includeFreeText, onJobStarted]);

  // Auto-run local OCR once per scope when missing bubbles exist and user hasn't cancelled
  useEffect(() => {
    if (tab !== 'export' || !api || !exportData || isOcrRunning) return;
    if (exportData.missingOcrCount <= 0) return;
    if (cancelledScopes[scope] || autoOcrTriggeredRef.current[scope]) return;
    autoOcrTriggeredRef.current[scope] = true;
    void startLocalOcr();
  }, [tab, api, exportData, isOcrRunning, cancelledScopes, scope, startLocalOcr]);

  // Refresh export preview automatically when manual-ocr job completes or cancels
  useEffect(() => {
    const status = activeJob?.type === 'manual-ocr' ? activeJob.status : null;
    const prev = prevJobStatusRef.current;
    prevJobStatusRef.current = status;
    if (prev && (prev === 'running' || prev === 'queued') && status && status !== prev) {
      if (status === 'cancelled') {
        setCancelledScopes(s => ({ ...s, [scope]: true }));
      }
      void fetchExport();
    }
  }, [activeJob?.status, activeJob?.type, fetchExport, scope]);

  const handleCancelOcr = async () => {
    if (!api || !activeJob || activeJob.type !== 'manual-ocr') return;
    setCancelledScopes(prev => ({ ...prev, [scope]: true }));
    try {
      await api.post(`/v1/jobs/${activeJob.id}/cancel`);
    } catch {
      // Ignore cancel race if job already ended
    }
  };

  // Automatic live validation in Import tab (debounced 120ms)
  useEffect(() => {
    if (tab !== 'import' || !api) return;
    if (!importText.trim()) {
      setValidation(null);
      setImportError(null);
      setDetailsOpen(false);
      return;
    }
    let alive = true;
    const timer = window.setTimeout(() => {
      setValidating(true);
      setImportError(null);
      void api
        .post<ManualBridgeValidationResponse>('/v1/translation/manual/validate', {
          scope,
          rawText: importText,
          overwriteExisting,
          includeFreeText,
        })
        .then(res => {
          if (alive) setValidation(res);
        })
        .catch(err => {
          if (alive) {
            setImportError(err instanceof Error ? err.message : 'Gagal memvalidasi teks.');
            setValidation(null);
          }
        })
        .finally(() => {
          if (alive) setValidating(false);
        });
    }, 120);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [tab, api, scope, importText, overwriteExisting, includeFreeText]);

  const handleCopy = async () => {
    if (!exportData || isOcrRunning || !exportData.fullText) return;
    try {
      await navigator.clipboard?.writeText(exportData.fullText);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setExportError('Gagal menyalin ke clipboard.');
    }
  };

  const handleDownloadTxt = () => {
    if (!exportData || isOcrRunning || !exportData.fullText) return;
    const base = (sourceName || 'yuchi-manga').replace(/\.[^.]+$/, '');
    const suffix = scope === 'chapter' ? 'chapter' : `p${String(activePageNumber).padStart(2, '0')}`;
    const filename = `${base}_${suffix}_manual-bridge.txt`;
    const blob = new Blob([exportData.fullText], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = window.document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const handleLoadTxtFile = async (file: File | null | undefined) => {
    if (!file) return;
    try {
      const content = await file.text();
      setImportText(content);
      setLoadedFile({ name: file.name, size: file.size });
      setImportError(null);
    } catch {
      setImportError('Gagal membaca file .txt.');
    }
  };

  const handleApplyImport = async () => {
    if (!api || !importText.trim() || applying || !validation || validation.willApplyCount <= 0) return;
    setApplying(true);
    setImportError(null);
    try {
      const receipt = await api.post<ManualBridgeApplyReceipt>('/v1/translation/manual/import', {
        scope,
        rawText: importText,
        overwriteExisting,
        includeFreeText,
      });
      onApplied(receipt);
      onClose();
    } catch (err) {
      setImportError(err instanceof Error ? err.message : 'Gagal menerapkan hasil terjemahan.');
    } finally {
      setApplying(false);
    }
  };

  const metaChipText = useMemo(() => {
    const bubbles = exportData?.totalBubbles ?? 0;
    if (scope === 'chapter') {
      return `${pageCount} halaman · ${bubbles} bubble`;
    }
    return `Page ${String(exportData?.activePageNumber ?? activePageNumber).padStart(2, '0')} · ${bubbles} bubble`;
  }, [exportData, scope, pageCount, activePageNumber]);

  const ocrPct = useMemo(() => {
    if (!activeJob || activeJob.type !== 'manual-ocr') return 0;
    if (activeJob.itemTotal && activeJob.itemTotal > 0) {
      return Math.min(100, Math.round(((activeJob.itemCurrent ?? 0) / activeJob.itemTotal) * 100));
    }
    return Math.min(100, Math.round((activeJob.progress ?? 0) * 100));
  }, [activeJob]);

  const validationSummaryText = useMemo(() => {
    if (!validation) return '';
    if (validation.allMatched) {
      return `Semua ${validation.matchedCount} bubble cocok & siap diterapkan`;
    }
    if (validation.matchedCount === 0) {
      return 'Belum ada tag [Pxx-Bxx] yang cocok';
    }
    const parts: string[] = [`${validation.matchedCount} cocok`];
    if (validation.missingCount > 0) parts.push(`${validation.missingCount} terlewat`);
    if (validation.unknownCount > 0) parts.push(`${validation.unknownCount} tidak ditemukan`);
    if (validation.duplicateCount > 0) parts.push(`${validation.duplicateCount} duplikat`);
    if (validation.emptyCount > 0) parts.push(`${validation.emptyCount} kosong`);
    return parts.join(' · ');
  }, [validation]);

  const exportBlocked = isOcrRunning || exportLoading || !exportData || exportData.totalBubbles === 0;
  const applyCount = validation?.willApplyCount ?? 0;
  const importBlocked = applying || validating || !importText.trim() || applyCount <= 0;

  return (
    <ModalFrame title="Manual Bridge" onClose={onClose} className="atelier-settings-modal">
      <div className="hf-mb-modal" data-manual-bridge-modal="true">
        {/* Sticky Header */}
        <header className="hf-mb-header">
          <div className="hf-mb-header-copy">
            <h2 className="hf-mb-title">Manual Bridge</h2>
            <p className="hf-mb-subtitle">Terjemahkan lewat LLM web, lalu tempel hasilnya</p>
          </div>
          <div className="hf-mb-header-actions">
            <kbd className="hf-mb-kbd">Esc</kbd>
            <button
              type="button"
              className="hf-mb-icon-btn"
              aria-label="Tutup Manual Bridge"
              onClick={onClose}
            >
              <X size={16} strokeWidth={1.5} />
            </button>
          </div>
        </header>

        {/* Tab Switcher (Export | Import — Neutral active --bg-elevated, NOT accented) */}
        <div className="hf-mb-tabs-wrap">
          <div className="hf-mb-tabs" role="tablist" aria-label="Mode Manual Bridge">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'export'}
              className={`hf-mb-tab ${tab === 'export' ? 'is-active' : ''}`}
              onClick={() => setTab('export')}
            >
              Export
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'import'}
              className={`hf-mb-tab ${tab === 'import' ? 'is-active' : ''}`}
              onClick={() => setTab('import')}
            >
              Import
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="hf-mb-body">
          {tab === 'export' ? (
            <>
              {/* Row 1: Scope Segmented + Mono Meta Chip */}
              <div className="hf-mb-scope-row">
                <div className="hf-mb-scope-seg" role="group" aria-label="Cakupan halaman ekspor">
                  <button
                    type="button"
                    className={`hf-mb-scope-btn ${scope === 'page' ? 'is-active' : ''}`}
                    aria-pressed={scope === 'page'}
                    disabled={isOcrRunning}
                    onClick={() => setScope('page')}
                  >
                    Halaman aktif (1P)
                  </button>
                  <button
                    type="button"
                    className={`hf-mb-scope-btn ${scope === 'chapter' ? 'is-active' : ''}`}
                    aria-pressed={scope === 'chapter'}
                    disabled={isOcrRunning || pageCount <= 1}
                    title={pageCount <= 1 ? 'Buka multi-halaman untuk mengaktifkan Semua halaman' : undefined}
                    onClick={() => setScope('chapter')}
                  >
                    Semua halaman (All)
                  </button>
                </div>
                <span className="hf-mb-meta-chip">{metaChipText}</span>
              </div>

              {/* Row 2: Compact 1-Row OCR Status (3 states) */}
              {isOcrRunning ? (
                <div className="hf-mb-ocr-bar is-running" role="status" aria-live="polite">
                  <div className="hf-mb-ocr-progress-col">
                    <div className="hf-mb-ocr-progress-head">
                      <span className="hf-mb-ocr-mono">
                        OCR {activeJob?.itemCurrent ?? 0}/{activeJob?.itemTotal || exportData?.missingOcrCount || 0} ·{' '}
                        {activeJob?.engineLabel || 'Manga OCR'}
                      </span>
                      <span className="hf-mb-ocr-pct">{ocrPct}%</span>
                    </div>
                    <div className="hf-mb-progress-track">
                      <div className="hf-mb-progress-fill" style={{ width: `${Math.max(4, ocrPct)}%` }} />
                    </div>
                  </div>
                  <button
                    type="button"
                    className="hf-mb-btn hf-mb-btn-ghost hf-mb-btn-xs"
                    onClick={() => void handleCancelOcr()}
                  >
                    Batal
                  </button>
                </div>
              ) : exportData && exportData.missingOcrCount > 0 ? (
                <div className="hf-mb-ocr-bar is-need" role="status">
                  <div className="hf-mb-ocr-msg">
                    <Info size={14} strokeWidth={1.5} className="hf-mb-icon-muted" aria-hidden="true" />
                    <span>
                      {exportData.missingOcrCount} bubble belum di-OCR. OCR lokal siap dijalankan (
                      {exportData.ocrEngineLabel})
                    </span>
                  </div>
                  <button
                    type="button"
                    className="hf-mb-btn hf-mb-btn-secondary hf-mb-btn-xs"
                    onClick={() => {
                      setCancelledScopes(prev => ({ ...prev, [scope]: false }));
                      void startLocalOcr();
                    }}
                  >
                    Jalankan OCR
                  </button>
                </div>
              ) : (
                <div className="hf-mb-ocr-bar is-ready" role="status">
                  <div className="hf-mb-ocr-msg">
                    <CheckCircle2 size={14} strokeWidth={1.5} className="hf-mb-icon-ok" aria-hidden="true" />
                    <span>
                      {exportData && exportData.totalBubbles === 0
                        ? 'Belum ada bubble terdeteksi pada cakupan ini'
                        : 'Semua bubble sudah punya teks OCR'}
                    </span>
                  </div>
                </div>
              )}

              {/* Row 3: Optional Pixel Coordinates Toggle (Default OFF, Neutral ON) */}
              <div className="hf-mb-toggle-row">
                <div className="hf-mb-toggle-copy">
                  <span className="hf-mb-toggle-label">Sertakan posisi piksel (x,y)</span>
                  <span className="hf-mb-toggle-desc">Menambah token. Diabaikan otomatis saat import</span>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-label="Sertakan posisi piksel (x,y)"
                  aria-checked={includeCoords}
                  className={`hf-mb-toggle ${includeCoords ? 'is-on' : ''}`}
                  onClick={() => setIncludeCoords(prev => !prev)}
                >
                  <span className="hf-mb-toggle-knob" />
                </button>
              </div>

              {/* Row 4: Preview .txt Box (200px, --bg-canvas, internal scroll) */}
              <div className="hf-mb-preview-box" aria-label="Pratinjau teks ekspor">
                <div className="hf-mb-preview-scroll">
                  <div className="hf-mb-preview-instruction">
                    <span className="hf-mb-preview-instruction-label">
                      Instruksi · {exportData?.promptPresetName || activePromptInfo.presetName}
                    </span>
                    <p className="hf-mb-preview-instruction-text">
                      {exportData?.instructionBlock ||
                        'Pertahankan tag [Pxx-Bxx] di awal setiap baris persis seperti aslinya.'}
                    </p>
                  </div>

                  <div className="hf-mb-preview-lines">
                    {exportLoading && !exportData ? (
                      <div className="hf-mb-preview-empty">
                        <Loader2 size={14} strokeWidth={1.5} className="hf-set-spin" />
                        <span>Memuat daftar bubble…</span>
                      </div>
                    ) : exportData && exportData.items.length > 0 ? (
                      exportData.items.map(item => (
                        <div key={item.tag} className="hf-mb-preview-line">
                          <span className="hf-mb-line-tag">[{item.tag}]</span>
                          {includeCoords && (
                            <span className="hf-mb-line-coord">
                              (x:{item.x}, y:{item.y})
                            </span>
                          )}
                          <span className={`hf-mb-line-text ${!item.text ? 'is-empty' : ''}`}>
                            {item.text || '(belum ada teks OCR)'}
                          </span>
                        </div>
                      ))
                    ) : (
                      <div className="hf-mb-preview-empty">
                        Belum ada bubble terdeteksi. Jalankan Deteksi di tahap Clean terlebih dahulu.
                      </div>
                    )}
                  </div>
                </div>

                <div className="hf-mb-preview-foot">
                  <span className="hf-mb-preview-counter">
                    {exportData?.totalBubbles ?? 0} bubble · ±
                    {formatTokenCount(exportData?.estimatedTokens ?? 0)} token
                  </span>
                </div>
              </div>

              {exportError && (
                <div className="hf-mb-inline-error" role="alert">
                  <AlertCircle size={14} strokeWidth={1.5} />
                  <span>{exportError}</span>
                </div>
              )}
            </>
          ) : (
            <>
              {/* Import Scope Row (keeps scope visible & switchable when multi-page) */}
              <div className="hf-mb-scope-row">
                <div className="hf-mb-scope-seg" role="group" aria-label="Cakupan halaman impor">
                  <button
                    type="button"
                    className={`hf-mb-scope-btn ${scope === 'page' ? 'is-active' : ''}`}
                    aria-pressed={scope === 'page'}
                    onClick={() => setScope('page')}
                  >
                    Halaman aktif (1P)
                  </button>
                  <button
                    type="button"
                    className={`hf-mb-scope-btn ${scope === 'chapter' ? 'is-active' : ''}`}
                    aria-pressed={scope === 'chapter'}
                    disabled={pageCount <= 1}
                    onClick={() => setScope('chapter')}
                  >
                    Semua halaman (All)
                  </button>
                </div>
                <span className="hf-mb-meta-chip">{metaChipText}</span>
              </div>

              {/* Loaded .txt file chip */}
              {loadedFile && (
                <div className="hf-mb-file-chip">
                  <FileText size={14} strokeWidth={1.5} className="hf-mb-icon-muted" aria-hidden="true" />
                  <span className="hf-mb-file-name">{loadedFile.name}</span>
                  <span className="hf-mb-file-size">· {formatFileSize(loadedFile.size)}</span>
                  <button
                    type="button"
                    className="hf-mb-file-clear"
                    aria-label="Hapus file yang dimuat"
                    onClick={() => {
                      setLoadedFile(null);
                      setImportText('');
                      setValidation(null);
                      if (fileInputRef.current) fileInputRef.current.value = '';
                    }}
                  >
                    <X size={13} strokeWidth={1.5} />
                  </button>
                </div>
              )}

              {/* Textarea + Load .txt trigger (160px, --bg-canvas, --accent-text 2px focus ring) */}
              <div className="hf-mb-textarea-wrap">
                {!importText && (
                  <span className="hf-mb-paste-cue" aria-hidden="true">
                    <ClipboardPaste size={14} strokeWidth={1.5} />
                  </span>
                )}
                <textarea
                  className={`hf-mb-textarea ${!importText ? 'is-empty' : ''}`}
                  aria-label="Tempel jawaban terjemahan dari LLM"
                  placeholder="Tempel jawaban dari LLM di sini, mis.&#10;[P01-B01] Hasil terjemahan bubble pertama..."
                  value={importText}
                  onChange={event => {
                    setImportText(event.target.value);
                    if (!event.target.value) setLoadedFile(null);
                  }}
                  spellCheck={false}
                />
                <div className="hf-mb-textarea-corner">
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".txt,text/plain"
                    className="hf-mb-hidden-file"
                    onChange={event => {
                      void handleLoadTxtFile(event.target.files?.[0]);
                      event.target.value = '';
                    }}
                  />
                  <button
                    type="button"
                    className="hf-mb-btn hf-mb-btn-ghost hf-mb-btn-xs"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <Upload size={13} strokeWidth={1.5} />
                    <span>atau muat file .txt</span>
                  </button>
                </div>
              </div>

              {/* Automatic Validation Summary + Collapsible Accordion */}
              {importText.trim() && (
                <div className="hf-mb-validation-wrap">
                  {validating && !validation ? (
                    <div className="hf-mb-val-bar is-neutral" role="status">
                      <Loader2 size={14} strokeWidth={1.5} className="hf-set-spin" />
                      <span>Memvalidasi tag…</span>
                    </div>
                  ) : validation ? (
                    <>
                      <div
                        className={`hf-mb-val-bar ${
                          validation.allMatched
                            ? 'is-ok'
                            : validation.matchedCount === 0
                              ? 'is-error'
                              : 'is-warn'
                        }`}
                        role="status"
                      >
                        <div className="hf-mb-val-msg">
                          {validation.allMatched ? (
                            <CheckCircle2 size={14} strokeWidth={1.5} className="hf-mb-icon-ok" aria-hidden="true" />
                          ) : validation.matchedCount === 0 ? (
                            <AlertCircle size={14} strokeWidth={1.5} className="hf-mb-icon-error" aria-hidden="true" />
                          ) : (
                            <AlertTriangle size={14} strokeWidth={1.5} className="hf-mb-icon-warn" aria-hidden="true" />
                          )}
                          <span>{validationSummaryText}</span>
                        </div>

                        {validation.issuesCount > 0 && (
                          <button
                            type="button"
                            className="hf-mb-val-toggle"
                            aria-expanded={detailsOpen}
                            onClick={() => setDetailsOpen(prev => !prev)}
                          >
                            <span>Lihat detail ({validation.issuesCount})</span>
                            <ChevronDown
                              size={13}
                              strokeWidth={1.5}
                              className={`hf-mb-chevron ${detailsOpen ? 'is-open' : ''}`}
                            />
                          </button>
                        )}
                      </div>

                      {detailsOpen && validation.issues.length > 0 && (
                        <div className="hf-mb-val-details" role="list" aria-label="Detail masalah validasi">
                          {validation.issues.map((issue, idx) => (
                            <div key={`${issue.tag}-${issue.kind}-${idx}`} className="hf-mb-val-detail-row" role="listitem">
                              <span className={`hf-mb-detail-tag is-${issue.kind}`}>[{issue.tag}]</span>
                              <span className="hf-mb-detail-reason">{issue.reason}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </>
                  ) : null}
                </div>
              )}

              {/* Overwrite Toggle (Default OFF, Neutral ON) */}
              <div className="hf-mb-toggle-row">
                <div className="hf-mb-toggle-copy">
                  <span className="hf-mb-toggle-label">Timpa bubble yang sudah diterjemahkan</span>
                  <span className="hf-mb-toggle-desc">
                    Saat nonaktif, terjemahan manual yang sudah ada tidak akan ditimpa
                  </span>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-label="Timpa bubble yang sudah diterjemahkan"
                  aria-checked={overwriteExisting}
                  className={`hf-mb-toggle ${overwriteExisting ? 'is-on' : ''}`}
                  onClick={() => setOverwriteExisting(prev => !prev)}
                >
                  <span className="hf-mb-toggle-knob" />
                </button>
              </div>

              {importError && (
                <div className="hf-mb-inline-error" role="alert">
                  <AlertCircle size={14} strokeWidth={1.5} />
                  <span>{importError}</span>
                </div>
              )}
            </>
          )}
        </div>

        {/* Sticky Footer */}
        <footer className="hf-mb-footer">
          {tab === 'export' ? (
            <>
              <span className="hf-mb-footer-hint">
                Tempel ke Gemini web, lalu kembali ke tab Import
              </span>
              <div className="hf-mb-footer-actions">
                <button
                  type="button"
                  className="hf-mb-btn hf-mb-btn-secondary"
                  disabled={exportBlocked}
                  title={isOcrRunning ? 'Menunggu OCR lokal selesai…' : undefined}
                  onClick={handleDownloadTxt}
                >
                  <Download size={14} strokeWidth={1.5} />
                  <span>Simpan .txt</span>
                </button>
                <button
                  type="button"
                  className={`hf-mb-btn hf-mb-btn-primary ${copied ? 'is-copied' : ''}`}
                  disabled={exportBlocked}
                  title={isOcrRunning ? 'Menunggu OCR lokal selesai…' : undefined}
                  onClick={() => void handleCopy()}
                >
                  {copied ? <Check size={14} strokeWidth={1.75} /> : <Copy size={14} strokeWidth={1.5} />}
                  <span>{copied ? 'Tersalin' : 'Salin ke Clipboard'}</span>
                </button>
              </div>
            </>
          ) : (
            <>
              <span className="hf-mb-footer-hint">
                {!overwriteExisting && validation && validation.skippedExistingCount > 0
                  ? `${validation.skippedExistingCount} bubble sudah terisi akan dilewati`
                  : scope === 'chapter'
                    ? `Target: Semua halaman (${pageCount} halaman)`
                    : `Target: Halaman aktif (Page ${String(activePageNumber).padStart(2, '0')})`}
              </span>
              <div className="hf-mb-footer-actions">
                <button
                  type="button"
                  className="hf-mb-btn hf-mb-btn-ghost"
                  disabled={applying}
                  onClick={onClose}
                >
                  Batal
                </button>
                <button
                  type="button"
                  className="hf-mb-btn hf-mb-btn-primary"
                  disabled={importBlocked}
                  onClick={() => void handleApplyImport()}
                >
                  {applying && <Loader2 size={13} strokeWidth={1.5} className="hf-set-spin" />}
                  <span>
                    {applying
                      ? 'Menerapkan…'
                      : applyCount > 0
                        ? `Terapkan ke ${applyCount} bubble`
                        : 'Terapkan ke Halaman'}
                  </span>
                </button>
              </div>
            </>
          )}
        </footer>
      </div>
    </ModalFrame>
  );
}

export function ManualBridgeToast({
  appliedCount,
  skippedExistingCount,
  undoBusy,
  onUndo,
  onDismiss,
}: {
  appliedCount: number;
  skippedExistingCount: number;
  undoBusy?: boolean;
  onUndo: () => void;
  onDismiss: () => void;
}) {
  return (
    <div className="hf-mb-toast" role="status" aria-live="polite" data-manual-bridge-toast="true">
      <CheckCircle2 size={15} strokeWidth={1.5} className="hf-mb-icon-ok" aria-hidden="true" />
      <span className="hf-mb-toast-text">
        {appliedCount} bubble diterapkan
        {skippedExistingCount > 0 ? ` · ${skippedExistingCount} dilewati` : ''}
      </span>
      <button
        type="button"
        className="hf-mb-toast-undo"
        disabled={undoBusy}
        onClick={onUndo}
      >
        <RotateCcw size={13} strokeWidth={1.5} aria-hidden="true" />
        <span>Urungkan</span>
        <kbd className="hf-mb-kbd">Ctrl+Z</kbd>
      </button>
      <button
        type="button"
        className="hf-mb-toast-close"
        aria-label="Tutup notifikasi"
        onClick={onDismiss}
      >
        <X size={14} strokeWidth={1.5} />
      </button>
    </div>
  );
}
