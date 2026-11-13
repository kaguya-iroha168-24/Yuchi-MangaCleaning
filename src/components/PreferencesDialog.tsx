import { useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Check, Download, Eye, EyeOff, Loader2, Sparkles, X } from 'lucide-react';
import type { Api, DetectionMode } from '../api';
import { AtelierSelect, getModelOptionBadge, type AtelierSelectOption } from './AtelierSelect';
import {
  DEFAULT_ATELIER_SETTINGS,
  loadAtelierSettings,
  saveAtelierSettings,
  type AtelierSettings,
} from '../utils/settingsStorage';

export type Density = 'Balanced' | 'Compact' | 'Comfortable';
export type TranslationSettings = {
  configured: boolean;
  model: string;
  endpointModel?: string;
  style: string;
  providerName?: string;
  langPair?: string;
  translationMode?: string;
  rememberKey?: boolean;
  autoPickCheapest?: boolean;
  modelStrategy?: 'cheapest' | 'balanced' | 'manual';
  keyPreview?: string;
  configPath?: string;
  latencyMs?: number;
  availableModels?: string[];
  modelAdjusted?: boolean;
};

const MODEL_CHOICES: Record<AtelierSettings['translate']['providerName'], string[]> = {
  gemini: [
    'gemini-3.5-flash-lite',
    'gemini-2.5-flash-lite',
    'gemini-2.5-flash',
    'gemini-2.5-pro',
    'gemini-2.0-flash-lite',
    'gemini-2.0-flash',
  ],
  openai: ['gpt-4o-mini', 'gpt-4.1-mini', 'gpt-4.1-nano', 'gpt-4o', 'gpt-4.1'],
  deepseek: ['deepseek-chat', 'deepseek-reasoner'],
  ollama: ['qwen2.5:14b', 'gemma3:12b', 'llama3.1:8b'],
};

const DETECTION_OPTIONS: AtelierSelectOption[] = [
  { value: 'yolo_shima', label: 'YOLO Shima (Bubble & Text Detector)', sublabel: 'Detects speech bubbles & contours' },
  { value: 'ogkalu', label: 'Ogkalu ONNX (High-Precision Text Detector)', sublabel: 'Tight text-line localization' },
];

const INPAINT_OPTIONS: AtelierSelectOption[] = [
  { value: 'opencv', label: 'OpenCV Telea', sublabel: 'Fast contour PDE restoration' },
  { value: 'lama', label: 'LaMa AI Inpainter', sublabel: 'Texture-aware contextual fill' },
];

const PROVIDER_OPTIONS: AtelierSelectOption[] = [
  { value: 'gemini', label: 'Google Gemini', sublabel: 'v1beta live discovery' },
  { value: 'openai', label: 'OpenAI / Compatible API', sublabel: 'GPT-4o & sk- endpoints' },
  { value: 'deepseek', label: 'DeepSeek', sublabel: 'deepseek-chat · OCR + Translate' },
];

const TARGET_LANGUAGE_OPTIONS: AtelierSelectOption[] = [
  { value: 'JA → ID', label: 'Indonesian (ID)', sublabel: 'Japanese → Indonesian' },
  { value: 'JA → EN', label: 'English (EN)', sublabel: 'Japanese → English' },
];

function cleanModelId(value: string): string {
  return value.trim().replace(/^models\//i, '').trim();
}

function detectKeySignature(raw: string): 'gemini' | 'openai' | null {
  const trimmed = raw.trim();
  if (/^AIza[0-9A-Za-z_-]{20,}$/.test(trimmed)) return 'gemini';
  if (/^sk-[A-Za-z0-9_-]{16,}$/.test(trimmed)) return 'openai';
  return null;
}

function formatTestErrorBadge(message: string): string {
  if (/404|unavailable/i.test(message)) return 'Model unavailable (404)';
  if (/400|invalid.*key|paste the full api key/i.test(message)) return 'Invalid API key (400)';
  if (/401|unauthorized|rejected the api key/i.test(message)) return 'Unauthorized key (401)';
  if (/403|denied/i.test(message)) return 'Access denied (403)';
  if (/429|quota|rate limit/i.test(message)) return 'Quota / rate limit (429)';
  if (/503|temporarily unavailable/i.test(message)) return 'Service unavailable (503)';
  if (/timeout|reach/i.test(message)) return 'Connection timed out';
  if (/offline/i.test(message)) return 'Engine offline';
  return message.length > 52 ? `${message.slice(0, 49)}…` : message;
}

export function ModalFrame({
  title,
  onClose,
  children,
  className = '',
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  className?: string;
}) {
  const modal = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const previous = window.document.activeElement as HTMLElement | null;
    const initialTarget =
      modal.current?.querySelector<HTMLElement>('[data-autofocus]:not(:disabled)') ??
      modal.current?.querySelector<HTMLElement>('input:not([type="checkbox"]):not(:disabled), select:not(:disabled), button:not(:disabled)');
    initialTarget?.focus();
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (window.document.querySelector('[data-atelier-select-open="true"]')) return;
        event.preventDefault();
        event.stopPropagation();
        close.current();
      }
      if (event.key === 'Tab') {
        const items = [
          ...(modal.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]',
          ) ?? []),
        ];
        const first = items[0];
        const last = items.at(-1);
        if (event.shiftKey && window.document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && window.document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    };
    window.addEventListener('keydown', key, true);
    return () => {
      window.removeEventListener('keydown', key, true);
      previous?.focus();
    };
  }, []);
  return createPortal(
    <div
      className="studio-modal-backdrop"
      onPointerDown={event => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className={`studio-modal ${className}`} ref={modal} role="dialog" aria-modal="true" aria-label={title}>
        {!className.includes('atelier-settings-modal') && (
          <div className="studio-modal-heading">
            <h2>{title}</h2>
            <button aria-label={`Close ${title}`} onClick={onClose}>
              <X size={18} />
            </button>
          </div>
        )}
        {children}
      </div>
    </div>,
    window.document.body,
  );
}

export function PreferencesDialog(props: {
  api: Api | null;
  onClose: () => void;
  needsGeminiKey?: boolean;
  density: Density;
  onDensity: (value: Density) => void;
  exportFormat: 'png' | 'jpeg';
  onExportFormat: (value: 'png' | 'jpeg') => void;
  provider: string;
  onProvider: (value: string) => void;
  detectionMode: DetectionMode;
  onDetectionMode: (mode: DetectionMode) => void;
  textMode: 'clean' | 'overlay';
  onTextMode?: (mode: 'clean' | 'overlay') => void;
  busy: boolean;
  onReset: () => void;
  includeFreeText?: boolean;
  onIncludeFreeText?: (value: boolean) => void;
  onAtelierSettingsApplied?: (settings: AtelierSettings) => void;
}) {
  const [draft, setDraft] = useState<AtelierSettings>(() => {
    const loaded = loadAtelierSettings();
    return {
      ...loaded,
      bubbleOcr: {
        ...loaded.bubbleOcr,
        detectionModel: props.detectionMode === 'text' ? 'ogkalu' : (loaded.bubbleOcr.detectionModel || 'yolo_shima'),
      },
      translate: {
        ...loaded.translate,
        providerName:
          loaded.translate.providerName === 'openai' || loaded.translate.providerName === 'deepseek'
            ? loaded.translate.providerName
            : 'gemini',
        langPair: loaded.translate.langPair?.endsWith('EN') ? 'JA → EN' : 'JA → ID',
      },
    };
  });

  const [apiKeyInput, setApiKeyInput] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [configInfo, setConfigInfo] = useState<TranslationSettings | null>(null);
  const [discoveredModels, setDiscoveredModels] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [testPending, setTestPending] = useState(false);
  const [verifiedForKey, setVerifiedForKey] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const verifySeqRef = useRef(0);

  useEffect(() => {
    if (!props.api) return;
    let alive = true;
    void props.api
      .get<TranslationSettings>('/v1/translation/capabilities')
      .then(info => {
        if (!alive) return;
        setConfigInfo(info);
        if (Array.isArray(info.availableModels) && info.availableModels.length > 0) {
          setDiscoveredModels(info.availableModels);
        }
        const backendProvider = info.providerName;
        const normalizedProvider: AtelierSettings['translate']['providerName'] =
          backendProvider === 'openai' || backendProvider === 'deepseek' || backendProvider === 'gemini'
            ? backendProvider
            : 'gemini';
        const normalizedLang = info.langPair?.toUpperCase().endsWith('EN') ? 'JA → EN' : 'JA → ID';
        setDraft(prev => ({
          ...prev,
          translate: {
            ...prev.translate,
            providerName: normalizedProvider,
            langPair: normalizedLang,
            model: info.model ? cleanModelId(info.model) : prev.translate.model,
          },
        }));
        if (info.configured) {
          setStatusMsg({ ok: true, text: `Saved · ${info.model} (${info.keyPreview || 'configured'})` });
        }
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [props.api]);

  const activeProvider = draft.translate.providerName;
  const curatedModels = MODEL_CHOICES[activeProvider] ?? MODEL_CHOICES.gemini;
  const liveModels = discoveredModels.length > 0 ? discoveredModels : curatedModels;
  const cleanSelectedModel = cleanModelId(draft.translate.model);
  const selectModelIds =
    cleanSelectedModel && !liveModels.includes(cleanSelectedModel)
      ? [cleanSelectedModel, ...liveModels]
      : liveModels;

  const modelOptions: AtelierSelectOption[] = selectModelIds.map(id => {
    const meta = getModelOptionBadge(id);
    return {
      value: id,
      label: id,
      badge: meta?.badge,
      badgeTone: meta?.badgeTone,
    };
  });

  const handleProviderChange = (nextVal: string) => {
    const nextProvider = nextVal as AtelierSettings['translate']['providerName'];
    const fallbackModel = (MODEL_CHOICES[nextProvider] ?? MODEL_CHOICES.gemini)[0];
    setDiscoveredModels([]);
    setVerifiedForKey(null);
    setDraft(prev => ({
      ...prev,
      translate: {
        ...prev.translate,
        providerName: nextProvider,
        model: fallbackModel,
      },
    }));
  };

  const handleKeyChange = (raw: string) => {
    setApiKeyInput(raw);
    setVerifiedForKey(null);
    const sig = detectKeySignature(raw);
    if (sig === 'gemini' && activeProvider !== 'gemini') {
      handleProviderChange('gemini');
    } else if (sig === 'openai' && activeProvider === 'gemini') {
      handleProviderChange('openai');
    }
  };

  const runTest = async () => {
    if (!props.api) {
      setStatusMsg({ ok: false, text: 'Backend engine offline' });
      return;
    }
    const trimmedKey = apiKeyInput.trim();
    if (!trimmedKey && !configInfo?.configured) {
      setStatusMsg({ ok: false, text: 'Paste an API key first' });
      return;
    }
    const sig = trimmedKey ? detectKeySignature(trimmedKey) : null;
    const targetProvider =
      sig === 'gemini'
        ? 'gemini'
        : sig === 'openai' && activeProvider === 'gemini'
          ? 'openai'
          : activeProvider;
    const seq = ++verifySeqRef.current;
    setTestPending(true);
    setStatusMsg(null);
    try {
      const result = await props.api.post<{
        ok: boolean;
        latencyMs?: number;
        model?: string;
        endpointModel?: string;
        availableModels?: string[];
        modelAdjusted?: boolean;
      }>('/v1/translation/test', {
        providerName: targetProvider,
        langPair: draft.translate.langPair,
        model: cleanModelId(draft.translate.model),
        ...(trimmedKey ? { key: trimmedKey } : {}),
        preferCheapest: Boolean(trimmedKey),
      });
      if (seq !== verifySeqRef.current) return;
      const models = Array.isArray(result.availableModels) ? result.availableModels : [];
      if (models.length > 0) setDiscoveredModels(models);
      const resolvedModel = cleanModelId(result.model || draft.translate.model);
      setDraft(prev => ({
        ...prev,
        translate: {
          ...prev.translate,
          providerName: targetProvider,
          model: resolvedModel,
        },
      }));
      setVerifiedForKey(trimmedKey || '__saved__');
      setStatusMsg({
        ok: true,
        text: `Verified · ${resolvedModel} (${result.latencyMs ?? 0}ms)`,
      });
    } catch (reason) {
      if (seq !== verifySeqRef.current) return;
      const msg = reason instanceof Error ? reason.message : 'Verification failed';
      setStatusMsg({ ok: false, text: formatTestErrorBadge(msg) });
    } finally {
      if (seq === verifySeqRef.current) setTestPending(false);
    }
  };

  const handleClearKey = async () => {
    if (!props.api) return;
    setSaving(true);
    try {
      const next = await props.api.post<TranslationSettings>('/v1/translation/settings', { clear: true });
      setConfigInfo(next);
      setApiKeyInput('');
      setDiscoveredModels([]);
      setVerifiedForKey(null);
      setStatusMsg({ ok: true, text: 'Stored API key cleared' });
    } catch (err) {
      setStatusMsg({ ok: false, text: err instanceof Error ? err.message : 'Could not clear key' });
    } finally {
      setSaving(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setStatusMsg(null);
    try {
      const nextSettings: AtelierSettings = {
        ...DEFAULT_ATELIER_SETTINGS,
        ...draft,
        bubbleOcr: { ...DEFAULT_ATELIER_SETTINGS.bubbleOcr, ...draft.bubbleOcr },
        inpainting: { ...DEFAULT_ATELIER_SETTINGS.inpainting, ...draft.inpainting },
        translate: { ...DEFAULT_ATELIER_SETTINGS.translate, ...draft.translate },
      };

      const nextDetectionMode: DetectionMode = nextSettings.bubbleOcr.detectionModel === 'ogkalu' ? 'text' : 'bubble';
      if (props.detectionMode !== nextDetectionMode) {
        props.onDetectionMode(nextDetectionMode);
      }

      if (props.api) {
        const trimmedKey = apiKeyInput.trim();
        const shouldSendToBackend = Boolean(trimmedKey) || Boolean(configInfo?.configured);
        if (shouldSendToBackend) {
          const alreadyVerified = verifiedForKey === (trimmedKey || '__saved__');
          const res = await props.api.post<TranslationSettings>('/v1/translation/settings', {
            providerName: nextSettings.translate.providerName,
            langPair: nextSettings.translate.langPair,
            translationMode: 'per_page',
            rememberKey: true,
            autoPickCheapest: nextSettings.translate.autoPickCheapest,
            modelStrategy: nextSettings.translate.modelStrategy,
            model: cleanModelId(nextSettings.translate.model),
            ...(trimmedKey ? { key: trimmedKey } : {}),
            skipVerify: alreadyVerified || !trimmedKey,
            discoverModels: Boolean(trimmedKey) && !alreadyVerified,
            preferCheapest: Boolean(trimmedKey) && !alreadyVerified,
          });
          setConfigInfo(res);
          if (res.model) {
            nextSettings.translate.model = cleanModelId(res.model);
          }
        }
      }

      saveAtelierSettings(nextSettings);
      props.onAtelierSettingsApplied?.(nextSettings);
      props.onClose();
    } catch (reason) {
      const msg = reason instanceof Error ? reason.message : 'Could not save settings';
      setStatusMsg({ ok: false, text: formatTestErrorBadge(msg) });
    } finally {
      setSaving(false);
    }
  };

  return (
    <ModalFrame title="Yuchi Settings" onClose={props.onClose} className="atelier-settings-modal">
      <div
        className="w-[460px] max-w-[94vw] bg-[#13161E] border border-[#232730] rounded-xl shadow-2xl overflow-hidden flex flex-col text-[#F3F4F6]"
        data-testid="yuchi-settings-modal"
      >
        {/* Header */}
        <div className="h-[46px] px-4 border-b border-[#20242F] flex items-center justify-between bg-[#111319]">
          <div className="flex items-center gap-2">
            <Sparkles size={14} className="text-[#E11D48]" />
            <h2 className="text-[13px] font-semibold tracking-tight m-0 text-[#F3F4F6]">Yuchi Settings</h2>
          </div>
          <button
            type="button"
            onClick={props.onClose}
            aria-label="Close Yuchi Settings"
            className="w-7 h-7 rounded-md grid place-items-center text-[#8A909E] hover:text-white hover:bg-[#1E222D] transition-colors cursor-pointer"
          >
            <X size={15} />
          </button>
        </div>

        {/* Body (Zero Scroll) */}
        <div className="p-4 flex flex-col gap-4">
          {/* Section 1: Detection & Cleaning Engine */}
          <section className="bg-[#0F1117] border border-[#20242F] rounded-lg p-3 flex flex-col gap-2.5">
            <div className="text-[10px] font-bold uppercase tracking-[0.08em] text-[#8A909E]">
              1. Detection &amp; Cleaning Engine
            </div>
            <div className="flex flex-col gap-1">
              <label className="text-[11px] font-medium text-[#C8CDD6]">Detection Model</label>
              <AtelierSelect
                value={draft.bubbleOcr.detectionModel}
                options={DETECTION_OPTIONS}
                onChange={val =>
                  setDraft(prev => ({
                    ...prev,
                    bubbleOcr: { ...prev.bubbleOcr, detectionModel: val as 'yolo_shima' | 'ogkalu' },
                  }))
                }
                ariaLabel="Detection Model"
                testId="setting-detection-model"
              />
            </div>
            <div className="flex flex-col gap-1">
              <label className="text-[11px] font-medium text-[#C8CDD6]">Inpainting Mode</label>
              <AtelierSelect
                value={draft.inpainting.defaultEngine}
                options={INPAINT_OPTIONS}
                onChange={val =>
                  setDraft(prev => ({
                    ...prev,
                    inpainting: { ...prev.inpainting, defaultEngine: val as 'opencv' | 'lama' },
                  }))
                }
                ariaLabel="Inpainting Mode"
                testId="setting-inpaint-mode"
              />
            </div>
          </section>

          {/* Section 2: Translation API */}
          <section className="bg-[#0F1117] border border-[#20242F] rounded-lg p-3 flex flex-col gap-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-bold uppercase tracking-[0.08em] text-[#8A909E]">
                2. Translation API
              </span>
              {configInfo?.configured && (
                <button
                  type="button"
                  onClick={handleClearKey}
                  disabled={saving || props.busy}
                  className="text-[10px] text-[#8A909E] hover:text-[#FB7185] underline bg-transparent border-0 p-0 cursor-pointer"
                >
                  Clear saved key
                </button>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2.5">
              <div className="flex flex-col gap-1 min-w-0">
                <label className="text-[11px] font-medium text-[#C8CDD6]">Provider</label>
                <AtelierSelect
                  value={activeProvider}
                  options={PROVIDER_OPTIONS}
                  onChange={handleProviderChange}
                  ariaLabel="Translation Provider"
                  testId="setting-provider"
                />
              </div>
              <div className="flex flex-col gap-1 min-w-0">
                <label className="text-[11px] font-medium text-[#C8CDD6]">Target Language</label>
                <AtelierSelect
                  value={draft.translate.langPair.endsWith('EN') ? 'JA → EN' : 'JA → ID'}
                  options={TARGET_LANGUAGE_OPTIONS}
                  onChange={val =>
                    setDraft(prev => ({
                      ...prev,
                      translate: { ...prev.translate, langPair: val },
                    }))
                  }
                  ariaLabel="Target Language"
                  testId="setting-target-language"
                />
              </div>
            </div>

            <div className="flex flex-col gap-1">
              <label className="text-[11px] font-medium text-[#C8CDD6]">API Key</label>
              <div className="flex items-center gap-1.5">
                <div className="relative flex-1 min-w-0">
                  <input
                    data-autofocus
                    type={showKey ? 'text' : 'password'}
                    value={apiKeyInput}
                    onChange={event => handleKeyChange(event.target.value)}
                    placeholder={
                      configInfo?.configured
                        ? `Saved (${configInfo.keyPreview || 'verified'}) — paste to replace`
                        : 'Paste API key (AIza… or sk-…)'
                    }
                    className="w-full h-8 pl-2.5 pr-8 rounded-md bg-[#0B0D12] border border-[#262A36] text-[12px] text-[#F3F4F6] placeholder:text-[#666C7C] focus:outline-none focus:border-[#E11D48] font-mono"
                    aria-label="Translation API Key"
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey(v => !v)}
                    aria-label={showKey ? 'Hide API key' : 'Show API key'}
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 w-6 h-6 grid place-items-center text-[#8A909E] hover:text-white bg-transparent border-0 cursor-pointer"
                  >
                    {showKey ? <EyeOff size={13} /> : <Eye size={13} />}
                  </button>
                </div>
                <button
                  type="button"
                  onClick={runTest}
                  disabled={testPending || !props.api || (!apiKeyInput.trim() && !configInfo?.configured)}
                  className="h-8 px-3 rounded-md bg-[#1A1E28] hover:bg-[#232836] disabled:opacity-45 border border-[#2C3242] text-[11px] font-medium text-[#E5E7EB] flex items-center gap-1.5 shrink-0 cursor-pointer transition-colors"
                >
                  {testPending && <Loader2 size={12} className="animate-spin" />}
                  <span>Test</span>
                </button>
              </div>
            </div>

            <div className="flex flex-col gap-1">
              <label className="text-[11px] font-medium text-[#C8CDD6]">Model</label>
              <AtelierSelect
                value={cleanSelectedModel}
                options={modelOptions}
                onChange={val =>
                  setDraft(prev => ({
                    ...prev,
                    translate: { ...prev.translate, model: val },
                  }))
                }
                ariaLabel="Translation Model"
                testId="setting-model"
                showTriggerBadge
              />
            </div>

            {statusMsg && (
              <div
                className={`text-[11px] px-2.5 py-1.5 rounded-md border flex items-center gap-1.5 ${
                  statusMsg.ok
                    ? 'bg-[#10B981]/10 border-[#10B981]/30 text-[#34D399]'
                    : 'bg-[#E11D48]/10 border-[#E11D48]/30 text-[#FB7185]'
                }`}
              >
                {statusMsg.ok ? <Check size={12} className="shrink-0" /> : null}
                <span className="truncate">{statusMsg.text}</span>
              </div>
            )}
          </section>
        </div>

        {/* Footer */}
        <div className="px-4 py-2.5 border-t border-[#20242F] bg-[#111319] flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={props.onClose}
            className="h-8 px-3.5 rounded-md bg-transparent hover:bg-[#1E222D] border border-[#262A36] text-[12px] font-medium text-[#9CA3AF] hover:text-white transition-colors cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={saving || props.busy}
            className="h-8 px-4 rounded-md bg-[#E11D48] hover:bg-[#BE123C] disabled:opacity-50 text-[12px] font-semibold text-white flex items-center gap-1.5 transition-colors cursor-pointer border-0"
          >
            {saving && <Loader2 size={12} className="animate-spin" />}
            <span>Save</span>
          </button>
        </div>
      </div>
    </ModalFrame>
  );
}

export function QuickExportDialog({
  onClose,
  onExport,
  width,
  height,
  busy,
  typographyNotice,
  chapterCount,
  onExportPages,
  onExportZip,
}: {
  chapterCount?: number;
  onExportPages?: (kind: 'png' | 'jpeg') => void;
  onExportZip?: (kind: 'png' | 'jpeg') => void;
  typographyNotice?: ReactNode;
  onClose: () => void;
  onExport: (kind: 'png' | 'jpeg') => void;
  width: number;
  height: number;
  busy: boolean;
}) {
  return (
    <ModalFrame title="Export Output" onClose={onClose} className="atelier-settings-modal">
      <div className="w-[420px] max-w-[92vw] bg-[#13161E] border border-[#232730] rounded-xl shadow-2xl overflow-hidden flex flex-col text-[#F3F4F6]">
        <div className="h-[46px] px-4 border-b border-[#20242F] flex items-center justify-between bg-[#111319]">
          <h2 className="text-[13px] font-semibold m-0">Export Result</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Export"
            className="w-7 h-7 rounded-md grid place-items-center text-[#8A909E] hover:text-white hover:bg-[#1E222D] bg-transparent border-0 cursor-pointer"
          >
            <X size={15} />
          </button>
        </div>
        <div className="p-4 flex flex-col gap-3">
          <p className="text-[12px] text-[#9CA3AF] m-0">
            Bake cleaned background + all visible translation typography layers at native resolution (
            <strong className="text-[#E5E7EB] font-mono">{width} × {height}</strong>).
          </p>
          {typographyNotice}
          <div className="flex flex-col gap-1.5">
            <span className="text-[10px] font-bold uppercase tracking-[0.08em] text-[#8A909E]">Current Page</span>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => onExport('png')}
                className="h-9 rounded-md bg-[#E11D48] hover:bg-[#BE123C] disabled:opacity-50 text-white text-[12px] font-semibold flex items-center justify-center gap-1.5 border-0 cursor-pointer"
              >
                <Download size={14} /> Export .PNG
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => onExport('jpeg')}
                className="h-9 rounded-md bg-[#1A1E28] hover:bg-[#232836] disabled:opacity-50 border border-[#2C3242] text-[#E5E7EB] text-[12px] font-medium flex items-center justify-center gap-1.5 cursor-pointer"
              >
                <Download size={14} /> Export .JPG
              </button>
            </div>
          </div>

          {chapterCount && chapterCount > 1 && (
            <div className="flex flex-col gap-1.5 pt-2 border-t border-[#20242F]">
              <span className="text-[10px] font-bold uppercase tracking-[0.08em] text-[#8A909E]">
                All Pages ({chapterCount} pages)
              </span>
              <div className="grid grid-cols-2 gap-2">
                {onExportZip && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onExportZip('png')}
                    className="h-8 rounded-md bg-[#1A1E28] hover:bg-[#232836] disabled:opacity-50 border border-[#2C3242] text-[#E5E7EB] text-[11px] font-medium flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <Download size={13} /> Download .ZIP (PNG)
                  </button>
                )}
                {onExportPages && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onExportPages('png')}
                    className="h-8 rounded-md bg-[#1A1E28] hover:bg-[#232836] disabled:opacity-50 border border-[#2C3242] text-[#E5E7EB] text-[11px] font-medium flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <Download size={13} /> Export to Folder
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </ModalFrame>
  );
}
