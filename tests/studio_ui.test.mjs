import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

const iconStubs = {
  MangaCleanLogo: props => React.createElement('span', { className: 'logo-stub', ...props }),
  ExportTrayIcon: props => React.createElement('span', { className: 'export-icon-stub', ...props }),
  DualCanvasSplitIcon: props => React.createElement('span', { className: 'split-icon-stub', ...props }),
};

const apiStubs = {
  fetchSystemTelemetry: async () => ({
    device: { manufacturer: 'PC', model: 'Studio', displayName: 'Studio' },
    gpu: { name: 'RTX 4070', shortName: 'RTX 4070', driverVersion: '550', cudaVersion: '12.4', mode: 'CUDA', vramTotalGb: 12, vramUsedGb: 2.4, vramPercent: 20 },
    ram: { totalGb: 32, usedGb: 10, percent: 31 },
    engines: { backend: 'ready', yolo: 'ready', ogkalu: 'ready', inpainter: 'ready' },
  }),
  pickExportDirectory: async () => null,
  openExternalUrl: async () => true,
};

const sharedContext = vm.createContext({
  localStorage: { getItem: () => null, setItem: () => {} },
  window: { document: { body: {} }, addEventListener() {}, removeEventListener() {} },
});
const externalModuleCache = new Map();

async function load(path, modules = {}) {
  const baseUrl = new URL(path, import.meta.url);
  const source = ts.transpileModule(await readFile(baseUrl, 'utf8'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const context = sharedContext;
  const cache = new Map();

  async function resolveModule(specifier, fromUrl) {
    if (modules[specifier]) return modules[specifier];
    if (specifier === './CanvasWorkspace') return { LoupePreview: () => null, MiniMap: () => null, ViewportReadout: () => null };
    if (specifier === 'react-dom') return { createPortal: children => children };
    if (specifier === './MangaCleanIcons') return iconStubs;
    if (specifier === '../api') return apiStubs;
    if (specifier === './AtelierSelect') return { AtelierSelect: ({ value }) => React.createElement('button', { type: 'button' }, String(value)), getModelOptionBadge: () => null };
    if (specifier === '../utils/settingsStorage') {
      const shortcutItems = [
        { id: 'auto-clean', label: 'Auto-Clean halaman', description: 'Deteksi bubble & bersihkan halaman aktif', defaultKey: 'D' },
        { id: 'translate-chapter', label: 'Terjemahkan chapter', description: 'Jalankan terjemahan seluruh halaman chapter', defaultKey: 'Ctrl+Shift+T' },
        { id: 'touchup-brush', label: 'Bubble touch-up', description: 'Hapus sisa huruf aman di dalam garis bubble', defaultKey: 'W' },
      ];
      const shortcutBindings = Object.fromEntries(shortcutItems.map(i => [i.id, i.defaultKey]));
      const defaults = {
        bubbleOcr: { detectionModel: 'yolo_shima' },
        inpainting: { defaultEngine: 'lama', autoDilation: 2 },
        appearance: { theme: 'sumi-dark', defaultExportFormat: 'cbz', exportFolder: '~/Yuchi/Exports', uiLanguage: 'id' },
        typography: { defaultFont: 'CC Wild Words', defaultPresetSlot: 1, autoFitDefault: true, defaultFontSize: 22, defaultLineHeight: 1.15, autoDiamondWrap: true, defaultStrokeWidth: 2 },
        shortcuts: { approveNext: 'Ctrl+Enter', healingBrush: 'B', rectRepair: 'L', restoreBrush: 'W', peekRaw: 'Space', bindings: shortcutBindings },
        translate: {
          providerName: 'gemini',
          langPair: 'JA → ID',
          modelStrategy: 'cheapest',
          model: 'gemini-2.5-flash-lite',
          autoPickCheapest: true,
          activePresetId: 'natural-id',
          customPrompt: '',
          presets: [
            { id: 'natural-id', name: 'Natural Santai', sublabel: 'Dialog manga natural', prompt: 'Gunakan aku/kamu konsisten.', builtin: true },
            { id: 'casual-gaul', name: 'Kasual / Gaul', sublabel: 'Teman akrab', prompt: 'Gunakan gue/lo.', builtin: true },
          ],
        },
      };
      return {
        DEFAULT_ATELIER_SETTINGS: defaults,
        DEFAULT_PRESETS: defaults.translate.presets,
        DEFAULT_SHORTCUT_ITEMS: shortcutItems,
        DEFAULT_SHORTCUT_BINDINGS: shortcutBindings,
        estimatePromptTokens: text => Math.max(0, Math.round(String(text || '').trim().length / 4)),
        resolveTranslationPrompt: (id, custom, presets = defaults.translate.presets) =>
          id === 'custom' ? String(custom || '') : (presets.find(p => p.id === id)?.prompt ?? presets[0].prompt),
        loadAtelierSettings: () => defaults,
        saveAtelierSettings: () => {},
      };
    }
    if (specifier.startsWith('.')) {
      for (const ext of ['.tsx', '.ts', '']) {
        const candidateUrl = new URL(`${specifier}${ext}`, fromUrl);
        if (cache.has(candidateUrl.href)) return cache.get(candidateUrl.href);
        try {
          const text = await readFile(candidateUrl, 'utf8');
          const compiled = ts.transpileModule(text, {
            compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX },
          }).outputText;
          const subMod = new vm.SourceTextModule(compiled, { context });
          await subMod.link(async subName => {
            const val = await resolveModule(subName, candidateUrl);
            if (val instanceof vm.Module) return val;
            return new vm.SyntheticModule(Object.keys(val), function () {
              for (const k of Object.keys(val)) this.setExport(k, val[k]);
            }, { context });
          });
          await subMod.evaluate();
          cache.set(candidateUrl.href, subMod.namespace);
          return subMod.namespace;
        } catch {
          // try next extension
        }
      }
    }
    if (!externalModuleCache.has(specifier)) {
      const value = await import(specifier);
      const synth = new vm.SyntheticModule(Object.keys(value), function () {
        for (const key of Object.keys(value)) this.setExport(key, value[key]);
      }, { context });
      await synth.link(() => { throw new Error('Unexpected link'); });
      await synth.evaluate();
      externalModuleCache.set(specifier, synth);
    }
    return externalModuleCache.get(specifier);
  }

  const module = new vm.SourceTextModule(source, { context });
  await module.link(async name => {
    const value = await resolveModule(name, baseUrl);
    if (value instanceof vm.Module) return value;
    return new vm.SyntheticModule(Object.keys(value), function () {
      for (const key of Object.keys(value)) this.setExport(key, value[key]);
    }, { context });
  });
  await module.evaluate();
  return module.namespace;
}

const keys = await load('../src/ui/shortcuts.ts');
const ui = await load('../src/components/StudioShell.tsx');
const event = (key, options = {}) => ({ key, code: key === ' ' ? 'Space' : `Key${key.toUpperCase()}`, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, isComposing: false, ...options });

test('InspectorDock renders a flat HyperFlow inspector container without legacy UPPERCASE header or tablist', () => {
  const html = renderToStaticMarkup(React.createElement(ui.InspectorDock, {
    document: null,
    selected: new Set(),
    onSelect() {},
    tab: 'Script',
    onTab() {},
    onCollapse() {},
    children: React.createElement('h2', { className: 'hf-inspector-title' }, 'Typography'),
  }));
  assert.match(html, /hf-inspector-inner/);
  assert.match(html, />Typography<\/h2>/);
  assert.doesNotMatch(html, /<strong>INSPECTOR<\/strong>/);
  assert.doesNotMatch(html, /role="tablist"/);
});

test('HyperFlow keyboard shortcuts resolve cleanly without collisions', () => {
  assert.equal(keys.resolveStudioShortcut(event('s', { ctrlKey: true })), 'save');
  assert.equal(keys.resolveStudioShortcut(event('S', { ctrlKey: true, shiftKey: true })), 'scan');
  assert.equal(keys.resolveStudioShortcut(event('C', { ctrlKey: true, shiftKey: true })), 'scan-all');
  assert.equal(keys.resolveStudioShortcut(event('T', { ctrlKey: true, shiftKey: true })), 'translate-chapter');
  assert.equal(keys.resolveStudioShortcut(event('N', { ctrlKey: true, shiftKey: true })), 'next-overflow');
  assert.equal(keys.resolveStudioShortcut(event('k', { ctrlKey: true })), 'command-palette');
  assert.equal(keys.resolveStudioShortcut(event('b', { ctrlKey: true })), 'toggle-left');
  assert.equal(keys.resolveStudioShortcut(event('i', { ctrlKey: true })), 'toggle-right');
  assert.equal(keys.resolveStudioShortcut(event('z', { metaKey: true, shiftKey: true })), 'redo');
  assert.equal(keys.resolveStudioShortcut(event('\\')), 'cycle-view');
  assert.equal(keys.resolveStudioShortcut(event('d')), 'auto-clean');
  assert.equal(keys.resolveStudioShortcut(event('e')), 'eraser');
  assert.equal(keys.resolveStudioShortcut(event('l')), 'manual-rect');
});

test('StudioHeader renders 4-Stage pipeline switcher, neutral 1P|All scope, single StatusChip, Ctrl+K, and zero-padded Page Stepper', () => {
  const stages = [];
  const props = {
    document: { sourceName: 'Ch. 6 · Rain', projectName: 'Ch. 6 · Rain' },
    canScan: true,
    onOpen() {},
    onSave() {},
    onExport() {},
    onUndo() {},
    onRedo() {},
    onSettings() {},
    onToggleAll() {},
    onProcess() {},
    onClean() {},
    onHome() {},
    onCommandPalette() {},
    stage: 'typeset',
    onStageChange: next => stages.push(next),
    chapterChip: { variant: 'warn', label: '14/16 approved' },
    canClean: false,
    overlayMode: false,
    detectionMode: 'bubble',
    busy: false,
    pages: { number: 7, previous() {}, next() {} },
  };
  const html = renderToStaticMarkup(React.createElement(ui.StudioHeader, { ...props, pageCount: 11, detectAll: false }));
  assert.match(html, /aria-label="Home"/);
  assert.match(html, /Ch\. 6 · Rain/);
  assert.match(html, /aria-label="Current page"[^>]*>07 \/ 11</);
  assert.match(html, /aria-label="Pipeline stage"/);
  assert.match(html, />Clean</);
  assert.match(html, />Translate</);
  assert.match(html, />Typeset</);
  assert.match(html, />QA</);
  assert.match(html, />1P</);
  assert.match(html, />All</);
  assert.match(html, /14\/16 approved/);
  assert.match(html, /Ctrl\+K/);
  assert.match(html, />Export</);

  const singlePageHtml = renderToStaticMarkup(React.createElement(ui.StudioHeader, { ...props, pageCount: 1, detectAll: false }));
  assert.match(singlePageHtml, /disabled=""[^>]*title="Apply pipeline actions to all chapter pages"/);
});

test('Yuchi Settings v2 renders 560x640 single-column layout, jump bar, 5 sections with Font komik & Kelola model deep-links, single API key status chip, and 520x540 sub-dialogs', async () => {
  const { PreferencesDialog } = await load('../src/components/PreferencesDialog.tsx');
  const commonProps = {
    api: null,
    onClose() {},
    density: 'Balanced',
    onDensity() {},
    exportFormat: 'png',
    onExportFormat() {},
    provider: 'shima_v1',
    onProvider() {},
    detectionMode: 'bubble',
    onDetectionMode() {},
    textMode: 'clean',
    busy: false,
    onReset() {},
  };
  const html = renderToStaticMarkup(React.createElement(PreferencesDialog, {
    ...commonProps,
    initialSection: 'translation',
  }));
  // Dialog a11y & header
  assert.match(html, /aria-labelledby="hf-set-dialog-title"/);
  assert.match(html, /id="hf-set-dialog-title"/);
  assert.match(html, /data-settings-dialog="v2"/);
  assert.match(html, />Pengaturan</);
  // Jump bar: <nav> with <a href="#section-..."> and NO role="tablist"
  assert.match(html, /<nav class="hf-set-jumpbar"/);
  assert.doesNotMatch(html, /role="tablist"/);
  assert.match(html, /href="#section-translation"[^>]*aria-current="location"/);
  assert.match(html, /href="#section-engine"/);
  assert.match(html, /href="#section-fonts"/);
  assert.match(html, /href="#section-display"/);
  assert.match(html, /href="#section-advanced"/);
  // 5 sections in exact order: Terjemahan -> Engine -> Font komik -> Tampilan & Ekspor -> Lanjutan
  const posTranslate = html.indexOf('id="section-translation"');
  const posEngine = html.indexOf('id="section-engine"');
  const posFonts = html.indexOf('id="section-fonts"');
  const posDisplay = html.indexOf('id="section-display"');
  const posAdvanced = html.indexOf('id="section-advanced"');
  assert.ok(posTranslate > 0 && posTranslate < posEngine && posEngine < posFonts && posFonts < posDisplay && posDisplay < posAdvanced);
  // Engine Kelola model collapsed by default, Lanjutan collapsed with updated hint
  assert.match(html, /aria-expanded="false"[^>]*aria-controls="set-engine-models-list"/);
  assert.match(html, /Kelola model/);
  assert.match(html, /aria-expanded="false"[^>]*>[\s\S]*Lanjutan/);
  assert.match(html, /Auto-Fit default, Pintasan keyboard, Tentang YuchiVers/);
  // Standalone Font komik section: dropdown, 20px bilingual preview, presets 1..5 + caption, Tambah font + mono count
  assert.match(html, /id="yuchi-default-font-trigger"/);
  assert.match(html, /hf-set-font-preview/);
  assert.match(html, /Saking kagetnya semua, turun hujan deras\./);
  assert.match(html, /Preset 1/);
  assert.match(html, /Tambah font/);
  assert.match(html, /accept="\.ttf,\.otf"/);
  assert.match(html, /12 font terpasang/);
  // Single API key status chip + ... menu + helper row with Dapatkan key link
  assert.match(html, />Belum diisi</);
  assert.match(html, /aria-label="Aksi API key"/);
  assert.match(html, /Terenkripsi di perangkat ini/);
  assert.match(html, /Dapatkan key/);
  // Rich model dropdown with neutral 3-dot meters & zero emojis
  assert.match(html, /gemini-2\.5-flash-lite/);
  assert.match(html, />Disarankan</);
  assert.match(html, />Cepat</);
  assert.match(html, />Biaya</);
  assert.doesNotMatch(html, /[💰🧠⚡]/u);
  // Prompt row & compact 1-line sample tester
  assert.match(html, />Kustomisasi</);
  assert.match(html, /Uji kalimat/);
  assert.match(html, /みんなの驚きで土砂降りになった/);
  // Engine 2-col dropdowns + Tampilan & Ekspor rows
  assert.match(html, /YOLO Shima/);
  assert.match(html, /Auto LaMa \(ONNX\)/);
  assert.match(html, /Sumi Dark/);
  assert.match(html, /Washi Light/);
  assert.match(html, /~\/Yuchi\/Exports/);
  // Sticky footer clean state -> single primary CTA Simpan disabled
  assert.equal((html.match(/hf-set-btn-primary/g) ?? []).length, 1);
  assert.match(html, /Semua perubahan tersimpan/);
  assert.match(html, /disabled=""[^>]*>[\s\S]*Simpan/);
  assert.match(html, /Ctrl\+↵/);

  // Deep-link initialSection="engine" -> Kelola model expanded by default with detection/OCR/inpainting models
  const engineHtml = renderToStaticMarkup(React.createElement(PreferencesDialog, {
    ...commonProps,
    initialSection: 'engine',
  }));
  assert.match(engineHtml, /href="#section-engine"[^>]*aria-current="location"/);
  assert.match(engineHtml, /aria-expanded="true"[^>]*aria-controls="set-engine-models-list"/);
  assert.match(engineHtml, /id="set-engine-models-list"/);
  assert.match(engineHtml, /YOLO Shima V1/);
  assert.match(engineHtml, /Manga OCR \(JP\)/);
  assert.match(engineHtml, /PP-OCRv4 English/);
  assert.match(engineHtml, /Perlu GPU/);
  assert.match(engineHtml, />Unduh</);

  // Deep-link initialSection="fonts" -> Font komik jump chip active
  const fontsHtml = renderToStaticMarkup(React.createElement(PreferencesDialog, {
    ...commonProps,
    initialSection: 'fonts',
  }));
  assert.match(fontsHtml, /href="#section-fonts"[^>]*aria-current="location"/);

  // Sub-dialog 05.1f: PromptEditorDialog
  const { PromptEditorDialog } = await load('../src/components/PromptEditorDialog.tsx');
  const promptHtml = renderToStaticMarkup(React.createElement(PromptEditorDialog, {
    initialPrompt: 'Pakai aku/kamu konsisten untuk {source} ke {target_lang}.',
    presetDefaultPrompt: 'Default preset text.',
    presetName: 'Natural Santai',
    onSave() {},
    onSaveAsPreset() {},
    onClose() {},
  }));
  assert.match(promptHtml, /data-settings-subdialog-open="true"/);
  assert.match(promptHtml, />Editor prompt</);
  assert.match(promptHtml, /token</);
  assert.match(promptHtml, /Sisipkan variabel/);
  assert.match(promptHtml, /\{source\}/);
  assert.match(promptHtml, /\{glossary\}/);
  assert.match(promptHtml, /\{speaker\}/);
  assert.match(promptHtml, /\{target_lang\}/);
  assert.match(promptHtml, /Reset ke preset/);
  assert.match(promptHtml, /Simpan sebagai preset baru/);

  // Sub-dialog 05.1g: ShortcutsDialog
  const { ShortcutsDialog } = await load('../src/components/ShortcutsDialog.tsx');
  const shortcutsHtml = renderToStaticMarkup(React.createElement(ShortcutsDialog, {
    bindings: { 'auto-clean': 'D', 'translate-chapter': 'Ctrl+Shift+T', 'touchup-brush': 'W' },
    onChangeBindings() {},
    onClose() {},
  }));
  assert.match(shortcutsHtml, /data-settings-subdialog-open="true"/);
  assert.match(shortcutsHtml, />Atur pintasan</);
  assert.match(shortcutsHtml, /Cari aksi atau pintasan\.\.\./);
  assert.match(shortcutsHtml, /Reset semua/);
  assert.match(shortcutsHtml, /Auto-Clean halaman/);
  assert.match(shortcutsHtml, /Bubble touch-up/);
  assert.match(shortcutsHtml, /Perubahan pintasan tersimpan otomatis/);
  assert.match(shortcutsHtml, />Selesai</);
});

test('IME, input, menus and modal scopes block editor shortcuts', () => {
  assert.equal(keys.blocksStudioShortcuts(null, true), true);
  for (const scope of ['input', 'textarea', 'select', '[role="dialog"]', '[role="menu"]', '[contenteditable="true"]']) {
    assert.equal(keys.blocksStudioShortcuts({ closest: selector => selector.includes(scope) ? {} : null }, false), true);
  }
  assert.equal(keys.blocksStudioShortcuts({ closest: () => null }, false), false);
  assert.equal(keys.resolveStudioShortcut(event('b', { isComposing: true })), undefined);
  assert.equal(keys.resolveStudioShortcut(event('m', { altKey: true })), undefined);
});

test('ToolRail renders the 3 focused canvas tools and respects ready/busy state', () => {
  const html = renderToStaticMarkup(React.createElement(ui.ToolRail, { tool: 'select', ready: false, busy: false, onTool() {} }));
  const buttons = html.match(/<button\b[\s\S]*?<\/button>/g);
  assert.equal(buttons.length, 3);
  assert.ok(buttons.some(b => b.includes('Select / Edit Bubble (V)') && b.includes('disabled=""')));
  assert.ok(buttons.some(b => b.includes('Add Text Box (T)') && b.includes('disabled=""')));
  assert.ok(buttons.some(b => b.includes('Spot Clean Brush (B)') && b.includes('disabled=""')));
});

test('EngineStatusBar renders minimal 3-slot HyperFlow status bar (active context, zoom %, error count)', () => {
  const doc = { sourceName: 'fixture.png', width: 800, height: 1200, dirty: false, savedPath: null, bubbles: [], textRegions: [], dialogues: [] };
  const okHtml = renderToStaticMarkup(React.createElement(ui.EngineStatusBar, {
    document: doc,
    connected: true,
    selected: 1,
    tool: 'select',
    controller: {},
    job: null,
    activeContext: 'Bubble #03',
    zoomPercent: 48,
    errorCount: 0,
  }));
  assert.match(okHtml, /Bubble #03/);
  assert.match(okHtml, /48%/);
  assert.match(okHtml, /0 errors/);
  assert.doesNotMatch(okHtml, /YUCHI PCD/);

  const errHtml = renderToStaticMarkup(React.createElement(ui.EngineStatusBar, {
    document: doc,
    connected: true,
    selected: 1,
    tool: 'select',
    controller: {},
    job: null,
    activeContext: 'Bubble #04',
    zoomPercent: 54,
    errorCount: 2,
    onJumpError() {},
  }));
  assert.match(errHtml, /2 errors/);
  assert.match(errHtml, /hf-status-err-btn is-err/);
});

test('FloatingCanvasToolbar renders neutral Split | Curtain | Focus view modes, Raw/Mask/Clean/Final stages, and zoom controls', async () => {
  let mode = 'dual';
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({ mode, peek: false }),
    subscribeMetrics: () => () => {},
    getMetrics: () => ({ scale: 0.59 }),
    update: next => { if (next.mode) mode = next.mode; },
    zoomBy() {},
    actualScale() {},
    fit() {},
  };
  const cw = await load('../src/components/CanvasWorkspace.tsx', {
    'react-konva': { Stage: () => null, Layer: () => null, Image: () => null, Rect: () => null, Line: () => null, Group: () => null, Circle: () => null },
    './TextRegionOverlay': { TextRegionOverlay: () => null },
    './Typography': { TypographyOverlay: () => null },
    '../ui/selection': { bubbleAt: () => null, selectionLayer: () => null },
    '../ui/qolContext': { useQolCanvas: () => null },
    '../ui/viewport': { ViewportController: class {}, fitScale: () => 1, imageOffset: () => ({ x: 0, y: 0 }), roundedImageRect: () => ({ x: 0, y: 0, width: 1, height: 1 }), toImage: () => ({ x: 0, y: 0 }), visibleImageRect: () => ({ x: 0, y: 0, width: 1, height: 1 }), zoomAt: () => ({}) },
  });
  const html = renderToStaticMarkup(React.createElement(cw.FloatingCanvasToolbar, {
    controller,
    pcdStage: 'final',
    onPcdStage() {},
  }));
  assert.match(html, /hf-view-pill/);
  assert.match(html, />Split</);
  assert.match(html, />Curtain</);
  assert.match(html, />Focus</);
  assert.match(html, />Raw</);
  assert.match(html, />Mask</);
  assert.match(html, />Clean</);
  assert.match(html, />Final</);
  assert.match(html, />59%</);
  assert.match(html, />Fit</);

  // Curtain wipe divider, drag range, and labels stay strictly bounded to the manga page panel
  const mid = cw.computeCurtainMetrics(0.5, 1000, 1600, { x: 250, y: 50 }, 0.5, { width: 1000, height: 900 });
  assert.equal(mid.dividerX, 500);
  assert.equal(mid.visTop, 50);
  assert.equal(mid.visHeight, 800);
  assert.equal(mid.showDivider, true);
  assert.equal(mid.showLeftLabel, true);
  assert.equal(mid.showRightLabel, true);

  assert.equal(cw.curtainSplitFromClientX(10, 0, 250, 500, 1000), 0);
  assert.equal(cw.curtainSplitFromClientX(990, 0, 250, 500, 1000), 1);
  assert.equal(cw.curtainSplitFromClientX(500, 0, 250, 500, 1000), 0.5);

  const leftEdge = cw.computeCurtainMetrics(0, 1000, 1600, { x: 250, y: 50 }, 0.5, { width: 1000, height: 900 });
  assert.equal(leftEdge.dividerX, 250);
  assert.equal(leftEdge.showLeftLabel, false);
  assert.equal(leftEdge.showRightLabel, true);

  const rightEdge = cw.computeCurtainMetrics(1, 1000, 1600, { x: 250, y: 50 }, 0.5, { width: 1000, height: 900 });
  assert.equal(rightEdge.dividerX, 750);
  assert.equal(rightEdge.showLeftLabel, true);
  assert.equal(rightEdge.showRightLabel, false);
});

test('ChapterNavigator renders HyperFlow Page Rail with 4 visual states, neutral filter, drag-reorder, and multi-select toolbar', async () => {
  const { ChapterNavigator } = await load('../src/components/ChapterNavigator.tsx', {
    '../utils/fileDrop': { PAGE_DRAG_MIME: 'application/x-yuchi-page-id' },
  });
  const chapter = {
    id: 'ch1',
    activePageId: 'p2',
    dirty: false,
    savedPath: null,
    pages: [
      { id: 'p1', name: 'page_1.png', width: 100, height: 140, revision: 1, dirty: false, bubbles: 12, cleaned: true, translated: true, thumbnail: '' },
      { id: 'p2', name: 'page_2.png', width: 100, height: 140, revision: 1, dirty: false, bubbles: 16, cleaned: true, translated: false, thumbnail: '' },
      { id: 'p3', name: 'page_3.png', width: 100, height: 140, revision: 1, dirty: false, bubbles: 10, cleaned: true, translated: false, thumbnail: '' },
    ],
  };
  const pageStats = {
    p1: { total: 12, done: 12, errors: 0, cleaned: true },
    p2: { total: 16, done: 14, errors: 0, cleaned: true },
    p3: { total: 10, done: 8, errors: 1, cleaned: true },
  };
  const html = renderToStaticMarkup(React.createElement(ChapterNavigator, {
    chapter,
    pageStats,
    selected: new Set(['p1', 'p2']),
    expanded: false,
    disabled: false,
    onExpand() {},
    onPage() {},
    onAdd() {},
    onFolder() {},
    onSelected() {},
    onSetSelected() {},
    onDeletePage() {},
    onDeletePages() {},
    onReorderPages() {},
    onScanSelected() {},
  }));
  assert.match(html, /hf-page-rail/);
  assert.match(html, />Pages</);
  assert.match(html, /2 \/ 3/);
  assert.match(html, /All 3/);
  assert.match(html, /Todo 2/);
  assert.match(html, /Page 01/);
  assert.match(html, /12\/12/);
  assert.match(html, /14\/16/);
  assert.match(html, /1 error/);
  assert.match(html, /draggable="true"/);
  assert.match(html, /2 selected/);
  assert.match(html, />Scan</);
  assert.match(html, />Delete</);
  assert.match(html, /data-selected="true"/);
});

test('CleanInspector, OnCanvasHud, QALightbox, and CommandPalette render according to Yuchi Hyper-Flow v2.0 spec', async () => {
  const { CleanInspector } = await load('../src/components/CleanInspector.tsx');
  const cleanHtml = renderToStaticMarkup(React.createElement(CleanInspector, {
    healEngineMode: 'auto',
    onHealEngineMode() {},
    canScan: true,
    scanBusy: false,
    onAutoCleanPage() {},
    hasManualStrokes: false,
    onApplyStrokes() {},
    onClearStrokes() {},
    canReCleanRegion: false,
    onReCleanRegion() {},
    healBrushMode: 'add',
    onHealBrushMode() {},
    brushRadius: 20,
    onBrushRadius() {},
    brushHardness: 85,
    onBrushHardness() {},
    dilation: 2,
    onDilation() {},
    autoHealOnRelease: true,
    onAutoHealOnRelease() {},
    showMaskOverlay: false,
    onShowMaskOverlay() {},
    zenCollapse: false,
    onZenCollapse() {},
    layerOpacity: { working: 100, mask: 60, original: 100 },
    onLayerOpacityChange() {},
    showWorking: true,
    onToggleWorking() {},
    artworkLocked: true,
    onToggleArtworkLock() {},
    disabled: false,
    openCard: 'mask',
  }));
  assert.match(cleanHtml, /Clean &amp; Inpaint/);
  assert.match(cleanHtml, /Auto LaMa/);
  assert.match(cleanHtml, /Auto-Clean Page/);
  assert.match(cleanHtml, /Mask &amp; behavior/);
  assert.match(cleanHtml, /Auto-Heal on release/);
  assert.match(cleanHtml, /Zen collapse while painting/);
  assert.match(cleanHtml, /Page layers/);
  // Strictly 1 Vermilion primary CTA on Clean screen
  assert.equal((cleanHtml.match(/hf-btn-primary/g) ?? []).length, 1);

  const { QALightbox } = await load('../src/components/QALightbox.tsx');
  const qaHtml = renderToStaticMarkup(React.createElement(QALightbox, {
    pages: [
      { id: 'p1', name: '01.png', width: 1114, height: 1600, revision: 1, dirty: false, bubbles: 10, cleaned: true, translated: true },
      { id: 'p2', name: '02.png', width: 1114, height: 1600, revision: 1, dirty: false, bubbles: 8, cleaned: true, translated: false },
    ],
    activePageId: 'p1',
    pageStats: { p1: { total: 10, done: 10, errors: 0, cleaned: true }, p2: { total: 8, done: 6, errors: 1, cleaned: true } },
    onOpenPage() {},
    onExportChapter() {},
  }));
  assert.match(qaHtml, /QA Lightbox/);
  assert.match(qaHtml, /Export Chapter/);
  assert.match(qaHtml, /Ctrl\+E/);
  assert.match(qaHtml, /Page 01/);
  assert.match(qaHtml, /Page 02/);
  assert.equal((qaHtml.match(/hf-btn-primary/g) ?? []).length, 1);

  const { CommandPalette } = await load('../src/components/CommandPalette.tsx');
  const palHtml = renderToStaticMarkup(React.createElement(CommandPalette, {
    open: true,
    onClose() {},
    commands: [
      { id: 'c1', group: 'Pipeline', title: 'Auto-Clean Page', shortcut: 'D', icon: React.createElement('span'), run() {} },
      { id: 'c2', group: 'View & Typography', title: 'Open QA Lightbox', icon: React.createElement('span'), run() {} },
    ],
  }));
  assert.match(palHtml, /hf-palette-modal/);
  assert.match(palHtml, />Pipeline</);
  assert.match(palHtml, /Auto-Clean Page/);
  assert.match(palHtml, /View &amp; Typography/);
  assert.match(palHtml, /↑↓ Navigate/);
});

test('QuickExportDialog renders Krita (.ora), Layered .PSD, .CBZ, and .PDF options', async () => {
  const { QuickExportDialog } = await load('../src/components/PreferencesDialog.tsx');
  const html = renderToStaticMarkup(React.createElement(QuickExportDialog, {
    onClose() {},
    onExport() {},
    width: 800,
    height: 1200,
    busy: false,
    chapterCount: 5,
    onExportZip() {},
    onExportCbz() {},
    onExportPdf() {},
    onExportKrita() {},
    onExportPsd() {},
    onExportPages() {},
  }));
  assert.match(html, /Krita \(\.ora\)/);
  assert.match(html, /Layered \.PSD/);
  assert.match(html, /All Pages Krita \(\.zip\)/);
  assert.match(html, /All Pages \.PSD \(\.zip\)/);
  assert.match(html, /Export \.CBZ/);
  assert.match(html, /Export \.PDF/);
});

test('AtelierHomeScreen renders Studio Home Redesign v3 with single Vermilion CTA, clean sidebar, dropzone, shelf, and bottom status bar', async () => {
  let storedProjects = [];
  const recentStorageStub = {
    loadRecentProjects: () => storedProjects,
    removeRecentProject: id => {
      storedProjects = storedProjects.filter(p => p.id !== id);
      return storedProjects;
    },
    restoreRecentProject: proj => {
      storedProjects = [proj, ...storedProjects.filter(p => p.id !== proj.id)];
      return storedProjects;
    },
    updateProjectInfo: (id, patch) => {
      storedProjects = storedProjects.map(p => (p.id === id ? { ...p, ...patch } : p));
      return storedProjects;
    },
    resolveCoverUrl: cover => cover || null,
    validateRecentProjects: async p => p,
  };
  const { AtelierHomeScreen } = await load('../src/components/AtelierHomeScreen.tsx', {
    sonner: { toast: () => {} },
    '../utils/fileDrop': { extractDroppedFiles: async () => [] },
    '../utils/recentProjectsStorage': recentStorageStub,
    '../../utils/recentProjectsStorage': recentStorageStub,
  });

  const baseProps = {
    currentProject: null,
    state: { schema: 1, document: null, job: null, chapter: null },
    connected: true,
    api: null,
    onOpenProject() {},
    onOpenFolder() {},
    onNewProject() {},
    onResumeSession() {},
    onReconnect() {},
    onSelectProjectCard() {},
    onOpenSettings() {},
  };

  const emptyHtml = renderToStaticMarkup(React.createElement(AtelierHomeScreen, baseProps));
  assert.equal((emptyHtml.match(/hf-btn-primary/g) ?? []).length, 1);
  assert.match(emptyHtml, /Buka manga/);
  assert.match(emptyHtml, /Buka folder/);
  assert.match(emptyHtml, /Seret folder, arsip, atau proyek ke sini/);
  assert.match(emptyHtml, /aria-describedby="hf-home-drop-formats"/);
  assert.match(emptyHtml, /PNG/);
  assert.match(emptyHtml, /\.mangaclean/);
  assert.match(emptyHtml, /Beranda/);
  assert.match(emptyHtml, /Semua bab/);
  assert.match(emptyHtml, /Font komik/);
  assert.match(emptyHtml, /Model AI/);
  assert.doesNotMatch(emptyHtml, /Local Engine/);
  assert.doesNotMatch(emptyHtml, /hf-home-hero/);
  assert.match(emptyHtml, /Rak studio/);
  assert.match(emptyHtml, /Belum ada proyek\. Buka manga pertama untuk mulai\./);
  assert.match(emptyHtml, /LaMa ONNX/);
  assert.match(emptyHtml, /Local-first/);
  assert.match(emptyHtml, /Ctrl K/);
  assert.match(emptyHtml, /Ctrl O/);
  assert.doesNotMatch(emptyHtml, /·/);

  const offlineHtml = renderToStaticMarkup(React.createElement(AtelierHomeScreen, { ...baseProps, connected: false }));
  assert.match(offlineHtml, /Engine offline/);
  assert.match(offlineHtml, /Coba lagi/);

  storedProjects = [
    {
      id: 'proj-1',
      seriesTitle: 'Shimeji Simulation',
      chapterTitle: 'Chapter 1',
      chapterNumber: 1,
      pagesCount: 12,
      completedPages: 12,
      progressPercent: 100,
      status: 'approved',
      statusLabel: 'Done',
      sourceLang: 'ja',
      targetLang: 'id',
      lastEdited: '2 days ago',
      lastEditedTimestamp: 1,
      folderPath: 'E:/Manga/Shimeji',
      preset: 'natural-id',
    },
  ];
  const activeHtml = renderToStaticMarkup(React.createElement(AtelierHomeScreen, {
    ...baseProps,
    currentProject: {
      pageId: 'p1', revision: 1, width: 1114, height: 1600, sourceName: '04.png', dirty: false, savedPath: null,
      bubbles: [], textRegions: [], dialogues: [], readingOrder: [],
    },
    state: {
      schema: 1,
      document: null,
      job: null,
      chapter: {
        id: 'ch-1',
        activePageId: 'p1',
        dirty: false,
        savedPath: null,
        pages: Array.from({ length: 12 }, (_, idx) => ({
          id: `p${idx + 1}`, name: `${idx + 1}.png`, width: 1114, height: 1600, revision: 1, dirty: false, bubbles: 0, thumbnail: '',
        })),
      },
    },
  }));
  assert.equal((activeHtml.match(/hf-btn-primary/g) ?? []).length, 1);
  assert.match(activeHtml, /Lanjutkan/);
  assert.match(activeHtml, /Hal 1\/12/);
  assert.match(activeHtml, /Clean/);
  assert.match(activeHtml, /Translate/);
  assert.match(activeHtml, /Typeset/);
  assert.match(activeHtml, /Shimeji Simulation/);
  assert.match(activeHtml, /12 hal/);
  assert.match(activeHtml, /2 hari lalu/);
  assert.match(activeHtml, /Selesai/);
  assert.match(activeHtml, /aria-label="Menu aksi Shimeji Simulation"/);
  assert.doesNotMatch(activeHtml, /·/);
});

test('LiveProgressDock renders non-blocking live per-bubble counter, pipeline steps, engine badge, and W shortcut', async () => {
  assert.equal(keys.resolveStudioShortcut(event('w')), 'touchup-brush');
  const { LiveProgressDock, formatLiveCounter } = await load('../src/components/LiveProgressDock.tsx');
  const activeJob = {
    id: 'job-live-1',
    type: 'process',
    status: 'running',
    stage: 'clean',
    phase: 'clean',
    phaseLabel: 'Analyzing bubble mask',
    itemCurrent: 2,
    itemTotal: 11,
    itemUnit: 'bubble',
    pageCurrent: 1,
    pageTotal: 11,
    engineLabel: 'LaMa ONNX',
    progress: 0.42,
    cancelRequested: false,
  };
  assert.equal(formatLiveCounter(activeJob), '2 / 11 bubble');
  const html = renderToStaticMarkup(React.createElement(LiveProgressDock, {
    job: activeJob,
    operationMessage: 'Page 1/11 · Analyzing bubble mask (2/11)',
    onCancel() {},
  }));
  assert.match(html, /hf-progress-backdrop/);
  assert.match(html, /hf-progress-dock is-centered/);
  assert.match(html, /Analyzing bubble mask/);
  assert.match(html, /2 \/ 11 bubble/);
  assert.match(html, /Page 1\/11/);
  assert.match(html, /42%/);
  assert.match(html, /LaMa ONNX/);
  assert.match(html, />Detect</);
  assert.match(html, />Clean</);
  assert.match(html, /Cancel/);
  assert.doesNotMatch(html, /<progress/);
});

test('Manual Bridge (.txt) renders Inspector entry button, 560x640 Export/Import modal, OCR running bar, and Undo Toast', async () => {
  const { TranslateInspector } = await load('../src/components/TranslateInspector.tsx');
  const inspectorHtml = renderToStaticMarkup(React.createElement(TranslateInspector, {
    document: {
      sourceName: 'page_07.png',
      projectName: 'Ch. 6',
      pageId: 'p7',
      width: 1114,
      height: 1600,
      revision: 1,
      dirty: false,
      canUndo: false,
      canRedo: false,
      savedPath: null,
      bubbles: [],
      textRegions: [],
      dialogues: [],
      readingOrder: [],
      detectionRuns: [],
    },
    detectAll: false,
    pageCount: 11,
    activeBubbleId: null,
    activeTextId: null,
    overflowIds: new Set(),
    approvedIds: new Set(),
    translateBusy: false,
    disabled: false,
    includeFreeText: true,
    onIncludeFreeText() {},
    onTranslate() {},
    onSelectBubble() {},
    onSelectTextRegion() {},
    onOpenSettings() {},
    onOpenManualBridge() {},
  }));
  assert.match(inspectorHtml, /hf-mb-entry-btn/);
  assert.match(inspectorHtml, /Manual Bridge \(\.txt\)/);

  const { ManualBridgeModal, ManualBridgeToast } = await load('../src/components/ManualBridgeModal.tsx');
  const modalHtml = renderToStaticMarkup(React.createElement(ManualBridgeModal, {
    api: null,
    initialScope: 'page',
    pageCount: 11,
    activePageNumber: 7,
    includeFreeText: true,
    activeJob: {
      id: 'job-ocr-1',
      type: 'manual-ocr',
      status: 'running',
      progress: 0.66,
      cancelRequested: false,
      itemCurrent: 4,
      itemTotal: 6,
      engineLabel: 'Manga OCR',
    },
    sourceName: 'page_07.png',
    onClose() {},
    onApplied() {},
  }));
  assert.match(modalHtml, /data-manual-bridge-modal="true"/);
  assert.match(modalHtml, />Manual Bridge</);
  assert.match(modalHtml, /Terjemahkan lewat LLM web, lalu tempel hasilnya/);
  assert.match(modalHtml, />Export</);
  assert.match(modalHtml, />Import</);
  assert.match(modalHtml, /Halaman aktif \(1P\)/);
  assert.match(modalHtml, /Semua halaman \(All\)/);
  assert.match(modalHtml, /OCR 4\/6 · Manga OCR/);
  assert.match(modalHtml, /Sertakan posisi piksel \(x,y\)/);
  assert.match(modalHtml, /Simpan \.txt/);
  assert.match(modalHtml, /Salin ke Clipboard/);
  assert.match(modalHtml, /Tempel ke Gemini web, lalu kembali ke tab Import/);
  assert.doesNotMatch(modalHtml, /[💰🧠⚡🚀🔥]/u);

  const toastHtml = renderToStaticMarkup(React.createElement(ManualBridgeToast, {
    appliedCount: 12,
    skippedExistingCount: 2,
    onUndo() {},
    onDismiss() {},
  }));
  assert.match(toastHtml, /data-manual-bridge-toast="true"/);
  assert.match(toastHtml, /12 bubble diterapkan · 2 dilewati/);
  assert.match(toastHtml, /Urungkan/);
  assert.match(toastHtml, /Ctrl\+Z/);
});
