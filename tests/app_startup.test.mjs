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

test('actual App renders the Yuchi Home Screen before any page is opened', async () => {
  const source = await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8');
  const homeSource = await readFile(new URL('../src/components/AtelierHomeScreen.tsx', import.meta.url), 'utf8');
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const homeCode = ts.transpileModule(homeSource, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText;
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

  const ast = ts.createSourceFile('App.js', code, ts.ScriptTarget.ES2022, true, ts.ScriptKind.JS);
  const imports = new Map();
  for (const node of ast.statements) if (ts.isImportDeclaration(node)) {
    const names = node.importClause?.namedBindings?.elements?.map(item => item.propertyName?.text ?? item.name.text) ?? [];
    imports.set(node.moduleSpecifier.text, names);
  }
  const homeMod = new vm.SourceTextModule(homeCode, { context });
  await homeMod.link(async name => {
    if (name === 'react') return synth(reactMod);
    if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
    if (name === 'lucide-react') return synth(lucideMod);
    if (name === './MangaCleanIcons') return synth(stubIcons());
    return synth({ loadRecentProjects: () => [], removeRecentProject: () => [], resolveCoverUrl: () => '', validateRecentProjects: async p => p });
  });
  await homeMod.evaluate();

  const app = new vm.SourceTextModule(code, { context });
  await app.link(async name => {
    if (name === 'react') return synth(reactMod);
    if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
    if (name === 'lucide-react') return synth(lucideMod);
    if (name === './components/AtelierHomeScreen') return homeMod;
    if (name === './utils/settingsStorage') return synth(stubSettingsStorage());
    if (name === './components/MangaCleanIcons') return synth(stubIcons());
    const values = Object.fromEntries((imports.get(name) ?? []).map(key => [key, key === 'sourceValue' ? () => '' : /^[A-Z]/.test(key) ? props => props?.children ?? null : () => {}]));
    for (const key of ['PageFrames', 'PageNavigation', 'ViewportController', 'RegionInteraction']) if (key in values) values[key] = class { getSnapshot() { return { mode: 'dual' }; } };
    if ('TypographySession' in values) values.TypographySession = class {
      subscribe = () => () => {};
      getSnapshot = () => ({ drafts: {}, layers: {}, loading: {}, errors: {}, copiedStyle: null });
      configure() {}
      dispose() {}
      select() {}
    };
    if ('ApiError' in values) values.ApiError = class extends Error {};
    return synth(values);
  });
  await app.evaluate();
  const html = renderToStaticMarkup(React.createElement(app.namespace.default));
  assert.match(html, /Yuchi/);
  assert.match(html, /Select Images\.\.\./);
  assert.match(html, /Select Folder \(Batch\)\.\.\./);
});

test('App gates Text only Re-Clean guidance and keeps live Typography active when selecting an empty cleaned bubble', async () => {
  const appCode = ts.transpileModule(await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const procCode = ts.transpileModule(await readFile(new URL('../src/ui/processing.ts', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText;
  const shellCode = ts.transpileModule(await readFile(new URL('../src/components/StudioShell.tsx', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const typoUiCode = ts.transpileModule(await readFile(new URL('../src/ui/typography.ts', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText;
  const regionCode = ts.transpileModule(await readFile(new URL('../src/ui/regionEditing.ts', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText;
  const typoCompCode = ts.transpileModule(await readFile(new URL('../src/components/Typography.tsx', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText;

  async function renderWorkspace({ mode = 'bubble', selectedBubbles = [], dialogues = [], selectedDialogueId = null, activeLayer = null, activeTextId = null } = {}) {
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
    const procMod = new vm.SourceTextModule(procCode, { context }); await procMod.link(() => { throw new Error('Unexpected'); }); await procMod.evaluate();
    const regMod = new vm.SourceTextModule(regionCode, { context }); await regMod.link(() => { throw new Error('Unexpected'); }); await regMod.evaluate();
    const typoUiMod = new vm.SourceTextModule(typoUiCode, { context }); await typoUiMod.link(() => regMod); await typoUiMod.evaluate();
    const typoCompMod = new vm.SourceTextModule(typoCompCode, { context });
    await typoCompMod.link(async name => {
      if (name === 'react') return synth(customReact);
      if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
      if (name === 'lucide-react') return synth(lucideMod);
      if (name.endsWith('/typography')) return typoUiMod;
      return synth({ FontBrowser: ({ value, disabled }) => React.createElement('button', { disabled, 'aria-label': 'Typography font family' }, value), TextRegionOverlay: () => null });
    });
    await typoCompMod.evaluate();
    const shellMod = new vm.SourceTextModule(shellCode, { context });
    await shellMod.link(async name => {
      if (name === 'react') return synth(customReact);
      if (name === 'react/jsx-runtime') return synth(jsxRuntimeMod);
      if (name === 'lucide-react') return synth(lucideMod);
      if (name === './MangaCleanIcons') return synth(stubIcons());
      return synth({ LoupePreview: () => null, MiniMap: () => null, ViewportReadout: () => null });
    });
    await shellMod.evaluate();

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
      if (name === './components/StudioShell') return shellMod;
      if (name === './utils/settingsStorage') return synth(stubSettingsStorage());
      if (name === './components/MangaCleanIcons') return synth(stubIcons());
      if (name === './ui/qolContext') return synth({ QolCanvasContext: React.createContext(null), useQolCanvas: () => null });
      const values = Object.fromEntries((imports.get(name) ?? []).map(key => [key, key === 'sourceValue' ? () => '' : /^[A-Z]/.test(key) ? props => props?.children ?? null : () => {}]));
      for (const key of ['PageFrames', 'PageNavigation', 'ViewportController', 'RegionInteraction']) if (key in values) values[key] = class { getSnapshot() { return { mode: 'dual' }; } };
      if ('ApiError' in values) values.ApiError = class extends Error {};
      return synth(values);
    });
    await app.evaluate();
    return renderToStaticMarkup(React.createElement(app.namespace.default));
  }

  // 1. Nothing selected -> guidance + disabled Typography controls visible, zero raw statusbar or source accordion
  const noneHtml = await renderWorkspace({ selectedBubbles: [], dialogues: [], selectedDialogueId: null });
  assert.match(noneHtml, /Click any cleaned bubble to edit text/);
  assert.match(noneHtml, /class="typography-fields[^"]*is-disabled" aria-disabled="true"/);
  assert.doesNotMatch(noneHtml, />YUCHI PCD</);
  assert.doesNotMatch(noneHtml, /Source &amp; Box Options/);

  // 2. Empty cleaned bubble selected -> 1-row Bubble #01 header, Typography & #typography-text IMMEDIATELY active
  const emptyBubbleHtml = await renderWorkspace({ selectedBubbles: ['bubble-empty'], dialogues: [], selectedDialogueId: null, activeLayer: 'bubble' });
  assert.match(emptyBubbleHtml, /Bubble #01/);
  assert.match(emptyBubbleHtml, /id="typography-text"/);
  assert.doesNotMatch(emptyBubbleHtml, /class="typography-fields[^"]*is-disabled"/);

  // 3. Dialogue selected -> Typography controls active and displaying Dialogue values
  const dlg = { id: 'dlg-1', text: 'Halo Yuchi!', bubble_id: 'bubble-empty', source_region_id: null, x: 15, y: 20, width: 90, height: 60, family: 'Komika Axis', size: 28, weight: 700, minimum_size: 12, color: '#223344', alignment: 'right', visible: true, auto_fit: true, padding: 8, style: {} };
  const activeDlgHtml = await renderWorkspace({ selectedBubbles: ['bubble-empty'], dialogues: [dlg], selectedDialogueId: 'dlg-1', activeLayer: 'dialogue' });
  assert.doesNotMatch(activeDlgHtml, /class="typography-fields[^"]*is-disabled"/);
  assert.match(activeDlgHtml, /<button[^>]*aria-label="Typography font family"[^>]*>Komika Axis<\/button>/);
  assert.match(activeDlgHtml, /Halo Yuchi!/);
});
