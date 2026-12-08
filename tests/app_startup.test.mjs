import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import ts from 'typescript';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { readFile } from 'node:fs/promises';

const stubSettingsStorage = () => ({
  loadAtelierSettings: () => ({
    bubbleOcr: { detectionModel: 'yolo_shima' },
    inpainting: { defaultEngine: 'lama', autoDilation: 2 },
    translate: { providerName: 'Gemini', langPair: 'ja-id', modelStrategy: 'budget', model: 'gemini-2.5-flash-lite', autoPickCheapest: true },
  }),
  saveAtelierSettings: () => {},
});

const stubIcons = () => ({
  MangaCleanLogo: props => React.createElement('span', { className: 'logo-stub', ...props }),
  ExportTrayIcon: props => React.createElement('span', { className: 'export-icon-stub', ...props }),
  DualCanvasSplitIcon: props => React.createElement('span', { className: 'split-icon-stub', ...props }),
});

const stubApi = () => ({
  ApiError: class extends Error {},
  connect: async () => null,
  pickExportDirectory: async () => null,
  fetchSystemTelemetry: async () => ({
    device: { manufacturer: 'PC', model: 'Studio', displayName: 'Studio' },
    gpu: { name: 'Local GPU', shortName: 'Local GPU', driverVersion: 'N/A', cudaVersion: 'N/A', mode: 'CUDA', vramTotalGb: 8, vramUsedGb: 2, vramPercent: 25 },
    ram: { totalGb: 16, usedGb: 8, percent: 50 },
    engines: { backend: 'ready', yolo: 'ready', ogkalu: 'ready', inpainter: 'ready' },
  }),
});

async function compileMod(relPath, context, linkFn) {
  const src = await readFile(new URL(relPath, import.meta.url), 'utf8');
  const code = ts.transpileModule(src, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const mod = new vm.SourceTextModule(code, { context });
  await mod.link(linkFn);
  await mod.evaluate();
  return mod;
}

test('actual App renders the Yuchi Hyper-Flow Home Hub before any page is opened', async () => {
  const reactMod = await import('react');
  const jsxRuntimeMod = await import('react/jsx-runtime');
  const lucideMod = await import('lucide-react');
  const context = vm.createContext({ window: { innerWidth: 1536 }, localStorage: { getItem: () => null } });
  const synthCache = new Map();
  const synth = values => synthCache.get(values) ?? (() => {
    const mod = new vm.SyntheticModule(Object.keys(values), function () { for (const k of Object.keys(values)) this.setExport(k, values[k]); }, { context });
    synthCache.set(values, mod);
    return mod;
  })();

  const hfControlsMod = await compileMod('../src/components/ui/HyperFlowControls.tsx', context, async name => {
    if (name === 'react') return synth(reactMod);
    if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
    if (name === 'lucide-react') return synth(lucideMod);
    return synth({});
  });

  const dropdownMod = await import('@radix-ui/react-dropdown-menu');
  const recentStub = {
    loadRecentProjects: () => [],
    removeRecentProject: () => [],
    restoreRecentProject: p => [p],
    updateProjectInfo: () => [],
    resolveCoverUrl: () => '',
    validateRecentProjects: async p => p,
  };
  const studioShelfMod = await compileMod('../src/components/home/StudioShelf.tsx', context, async name => {
    if (name === 'react') return synth(reactMod);
    if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
    if (name === 'lucide-react') return synth(lucideMod);
    if (name === '@radix-ui/react-dropdown-menu') return synth(dropdownMod);
    if (name === '../ui/HyperFlowControls') return hfControlsMod;
    if (name === '../../utils/recentProjectsStorage') return synth(recentStub);
    return synth({});
  });

  const homeMod = await compileMod('../src/components/AtelierHomeScreen.tsx', context, async name => {
    if (name === 'react') return synth(reactMod);
    if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
    if (name === 'lucide-react') return synth(lucideMod);
    if (name === 'sonner') return synth({ toast: () => {} });
    if (name === './YuchiCleanIcons') return synth(stubIcons());
    if (name === './ui/HyperFlowControls') return hfControlsMod;
    if (name === './home/StudioShelf') return studioShelfMod;
    if (name === '../api') return synth({ ...stubApi(), pickExportDirectory: async () => null });
    if (name === '../utils/fileDrop') return synth({ extractDroppedFiles: async () => [] });
    return synth(recentStub);
  });

  const source = await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8');
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const ast = ts.createSourceFile('App.js', code, ts.ScriptTarget.ES2022, true, ts.ScriptKind.JS);
  const imports = new Map();
  for (const node of ast.statements) if (ts.isImportDeclaration(node)) {
    const names = node.importClause?.namedBindings?.elements?.map(item => item.propertyName?.text ?? item.name.text) ?? [];
    imports.set(node.moduleSpecifier.text, names);
  }

  const app = new vm.SourceTextModule(code, { context });
  await app.link(async name => {
    if (name === 'react') return synth(reactMod);
    if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
    if (name === 'lucide-react') return synth(lucideMod);
    if (name === './components/AtelierHomeScreen') return homeMod;
    if (name === './utils/settingsStorage') return synth(stubSettingsStorage());
    if (name === './components/YuchiCleanIcons') return synth(stubIcons());
    if (name === './api') return synth(stubApi());
    const values = Object.fromEntries((imports.get(name) ?? []).map(key => [key, key === 'sourceValue' ? () => '' : /^[A-Z]/.test(key) ? props => props?.children ?? null : () => {}]));
    for (const key of ['PageFrames', 'PageNavigation', 'ViewportController', 'RegionInteraction']) {
      if (key in values) values[key] = class {
        getSnapshot() { return { mode: 'dual' }; }
        getMetrics() { return { scale: 1 }; }
        subscribe() { return () => {}; }
        subscribeMetrics() { return () => {}; }
      };
    }
    if ('TypographySession' in values) values.TypographySession = class {
      subscribe = () => () => {};
      getSnapshot = () => ({ drafts: {}, layers: {}, loading: {}, errors: {}, copiedStyle: null });
      configure() {}
      dispose() {}
      select() {}
    };
    if ('TYPOGRAPHY_PRESETS' in values) values.TYPOGRAPHY_PRESETS = [];
    if ('ApiError' in values) values.ApiError = class extends Error {};
    return synth(values);
  });
  await app.evaluate();
  const html = renderToStaticMarkup(React.createElement(app.namespace.default));
  assert.match(html, /Yuchi/);
  assert.match(html, /Seret folder, arsip, atau proyek ke sini/);
  assert.match(html, /Buka manga/);
  assert.match(html, /Buka folder/);
  assert.equal((html.match(/hf-btn-primary/g) ?? []).length, 1);
});

test('App renders Style-only Typography Inspector + OnCanvasHud in Typeset stage without duplicate translation box', async () => {
  const appCode = ts.transpileModule(await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText;

  async function renderWorkspace({ mode = 'bubble', stage = 'typeset', selectedBubbles = [], dialogues = [], selectedDialogueId = null, activeLayer = null, activeTextId = null } = {}) {
    let callIndex = 0;
    const doc = {
      pageId: 'page-1', revision: 1, width: 800, height: 1200, sourceName: 'page_001.png', dirty: false, savedPath: null,
      bubbles: [{ id: 'bubble-empty', rect: [10, 10, 120, 100], review: 'Accepted', cleaning: 'Cleaned', kind: 'Speech', source: 'Shima V1', confidence: 0.95 }],
      textRegions: [{ id: 'text-1', rect: [20, 20, 60, 40], text: 'テスト', bubbleId: null, direction: 'vertical' }],
      dialogues, readingOrder: ['text-1'],
      composition: { text_mode: 'clean', artwork: 'working', artwork_locked: false },
    };
    const reactMod = await import('react');
    const jsxRuntimeMod = await import('react/jsx-runtime');
    const lucideMod = await import('lucide-react');
    const customReact = {
      ...reactMod,
      default: { ...reactMod.default },
      useSyncExternalStore: (_sub, get) => get(),
      useState(init) {
        const idx = callIndex++;
        const value = typeof init === 'function' ? init() : init;
        if (idx === 0) return [{ fontCatalog: async () => ({ fonts: [] }), subscribeFontCatalog: () => () => {} }, () => {}]; // api
        if (idx === 1) return [{ schema: 1, document: doc, job: null }, () => {}]; // state
        if (idx === 21) return [activeLayer, () => {}]; // activeLayer
        if (idx === 22) return [selectedDialogueId, () => {}]; // selectedDialogueId
        if (idx === 29) return [new Set(selectedBubbles), () => {}]; // selected
        if (idx === 39) return ['workspace', () => {}]; // activeView
        if (idx === 59) return [activeTextId, () => {}]; // activeTextId
        if (value === 'clean') return [stage, () => {}]; // workspace stage
        return [value, () => {}];
      },
    };
    const context = vm.createContext({ window: { innerWidth: 1536 }, localStorage: { getItem: k => (k === 'yuchi-tauri-detection-mode' ? mode : null) }, setTimeout, clearTimeout });
    const synthCache = new Map();
    const synth = obj => synthCache.get(obj) ?? (() => {
      const mod = new vm.SyntheticModule(Object.keys(obj), function () { for (const k of Object.keys(obj)) this.setExport(k, obj[k]); }, { context });
      synthCache.set(obj, mod);
      return mod;
    })();

    const hfControlsMod = await compileMod('../src/components/ui/HyperFlowControls.tsx', context, async name => {
      if (name === 'react') return synth(customReact);
      if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
      if (name === 'lucide-react') return synth(lucideMod);
      return synth({});
    });
    const procMod = await compileMod('../src/ui/processing.ts', context, () => { throw new Error('Unexpected'); });
    const regMod = await compileMod('../src/ui/regionEditing.ts', context, () => { throw new Error('Unexpected'); });
    const typoUiMod = await compileMod('../src/ui/typography.ts', context, () => regMod);
    const typoCompMod = await compileMod('../src/components/Typography.tsx', context, async name => {
      if (name === 'react') return synth(customReact);
      if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
      if (name === 'lucide-react') return synth(lucideMod);
      if (name === './ui/HyperFlowControls') return hfControlsMod;
      if (name.endsWith('/typography')) return typoUiMod;
      return synth({ FontBrowser: ({ value, disabled }) => React.createElement('button', { disabled, 'aria-label': 'Typography font family' }, value), TextRegionOverlay: () => null });
    });
    const hudMod = await compileMod('../src/components/OnCanvasHud.tsx', context, async name => {
      if (name === 'react') return synth(customReact);
      if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
      if (name === 'lucide-react') return synth(lucideMod);
      if (name === './ui/HyperFlowControls') return hfControlsMod;
      if (name.endsWith('/mangaUtils')) return typoUiMod;
      return synth({});
    });
    const shellMod = await compileMod('../src/components/StudioShell.tsx', context, async name => {
      if (name === 'react') return synth(customReact);
      if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
      if (name === 'lucide-react') return synth(lucideMod);
      if (name === './ui/HyperFlowControls') return hfControlsMod;
      if (name === './YuchiCleanIcons') return synth(stubIcons());
      return synth({ LoupePreview: () => null, MiniMap: () => null, ViewportReadout: () => null });
    });

    const ast = ts.createSourceFile('App.js', appCode, ts.ScriptTarget.ES2022, true, ts.ScriptKind.JS);
    const imports = new Map();
    for (const node of ast.statements) if (ts.isImportDeclaration(node)) {
      const names = node.importClause?.namedBindings?.elements?.map(item => item.propertyName?.text ?? item.name.text) ?? [];
      imports.set(node.moduleSpecifier.text, names);
    }
    const app = new vm.SourceTextModule(appCode, { context });
    await app.link(async name => {
      if (name === 'react') return synth(customReact);
      if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
      if (name === 'lucide-react') return synth(lucideMod);
      if (name === './ui/processing') return procMod;
      if (name === './ui/typography' || name === './ui/mangaUtils') return typoUiMod;
      if (name === './components/Typography') return typoCompMod;
      if (name === './components/OnCanvasHud') return hudMod;
      if (name === './components/StudioShell') return shellMod;
      if (name === './utils/settingsStorage') return synth(stubSettingsStorage());
      if (name === './components/YuchiCleanIcons') return synth(stubIcons());
      if (name === './api') return synth(stubApi());
      if (name === './ui/qolContext') return synth({ QolCanvasContext: React.createContext(null), useQolCanvas: () => null });
      if (name === './components/CanvasWorkspace') {
        return synth({
          CanvasWorkspace: props => React.createElement('div', { className: 'canvas-stub' }, props.verticalToolDock, props.onCanvasHud),
          ViewportModeControls: () => null,
        });
      }
      const values = Object.fromEntries((imports.get(name) ?? []).map(key => [key, key === 'sourceValue' ? () => '' : /^[A-Z]/.test(key) ? props => props?.children ?? null : () => {}]));
      for (const key of ['PageFrames', 'PageNavigation', 'ViewportController', 'RegionInteraction']) {
        if (key in values) values[key] = class {
          getSnapshot() { return { mode: 'dual' }; }
          getMetrics() { return { scale: 0.54 }; }
          subscribe() { return () => {}; }
          subscribeMetrics() { return () => {}; }
        };
      }
      if ('ApiError' in values) values.ApiError = class extends Error {};
      return synth(values);
    });
    await app.evaluate();
    return renderToStaticMarkup(React.createElement(app.namespace.default));
  }

  // 1. Nothing selected -> Style-only Typography inspector rendered with disabled controls, zero OnCanvasHud
  const noneHtml = await renderWorkspace({ selectedBubbles: [], dialogues: [], selectedDialogueId: null });
  assert.match(noneHtml, />Typography<\/h2>/);
  assert.match(noneHtml, /Auto-Fit inside bubble/);
  assert.match(noneHtml, /Advanced/);
  assert.doesNotMatch(noneHtml, /hf-oncanvas-hud/);
  assert.doesNotMatch(noneHtml, /id="typography-text"/);
  assert.match(noneHtml, /54%/);
  assert.match(noneHtml, /0 errors/);

  // 2. Empty cleaned bubble selected -> OnCanvasHud appears with #01 badge, #typography-text, and single Approve CTA
  const emptyBubbleHtml = await renderWorkspace({ selectedBubbles: ['bubble-empty'], dialogues: [], selectedDialogueId: null, activeLayer: 'bubble' });
  assert.match(emptyBubbleHtml, /hf-oncanvas-hud/);
  assert.match(emptyBubbleHtml, />#01</);
  assert.match(emptyBubbleHtml, /id="typography-text"/);
  assert.match(emptyBubbleHtml, /AI Polish/);
  assert.match(emptyBubbleHtml, /Approve/);
  // Strictly ONE translation textarea (#typography-text) — none duplicated in Inspector!
  assert.equal((emptyBubbleHtml.match(/id="typography-text"/g) ?? []).length, 1);

  // 3. Dialogue selected -> Style-only Inspector shows font family, OnCanvasHud displays dialogue text
  const dlg = { id: 'dlg-1', text: 'Halo Yuchi!', bubble_id: 'bubble-empty', source_region_id: null, x: 15, y: 20, width: 90, height: 60, family: 'Komika Axis', size: 28, weight: 700, minimum_size: 12, color: '#223344', alignment: 'right', visible: true, auto_fit: true, padding: 8, style: {} };
  const activeDlgHtml = await renderWorkspace({ selectedBubbles: ['bubble-empty'], dialogues: [dlg], selectedDialogueId: 'dlg-1', activeLayer: 'dialogue' });
  assert.match(activeDlgHtml, /<button[^>]*aria-label="Typography font family"[^>]*>Komika Axis<\/button>/);
  assert.match(activeDlgHtml, /Halo Yuchi!/);
  assert.equal((activeDlgHtml.match(/hf-btn-primary/g) ?? []).length, 1);
});
