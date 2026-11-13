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

async function load(path, modules = {}) {
  const source = ts.transpileModule(await readFile(new URL(path, import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.ReactJSX } }).outputText;
  const context = vm.createContext({
    localStorage: { getItem: () => null, setItem: () => {} },
    window: { document: { body: {} }, addEventListener() {}, removeEventListener() {} },
  });
  const module = new vm.SourceTextModule(source, { context });
  await module.link(async name => {
    let value = modules[name];
    if (!value) {
      if (name === './CanvasWorkspace') value = { LoupePreview: () => null, MiniMap: () => null, ViewportReadout: () => null };
      else if (name === 'react-dom') value = { createPortal: children => children };
      else if (name === './MangaCleanIcons') value = iconStubs;
      else if (name === './AtelierSelect') value = { AtelierSelect: ({ value }) => React.createElement('button', { type: 'button' }, String(value)), getModelOptionBadge: () => null };
      else if (name === '../utils/settingsStorage') value = {
        DEFAULT_ATELIER_SETTINGS: {
          bubbleOcr: { detectionModel: 'yolo_shima' },
          inpainting: { defaultEngine: 'lama', autoDilation: 2 },
          translate: { providerName: 'Gemini', langPair: 'ja-id', modelStrategy: 'budget', model: 'gemini-2.5-flash-lite', autoPickCheapest: true },
        },
        loadAtelierSettings: () => ({
          bubbleOcr: { detectionModel: 'yolo_shima' },
          inpainting: { defaultEngine: 'lama', autoDilation: 2 },
          translate: { providerName: 'Gemini', langPair: 'ja-id', modelStrategy: 'budget', model: 'gemini-2.5-flash-lite', autoPickCheapest: true },
        }),
        saveAtelierSettings: () => {},
      };
      else value = await import(name);
    }
    return new vm.SyntheticModule(Object.keys(value), function () { for (const key of Object.keys(value)) this.setExport(key, value[key]); }, { context });
  });
  await module.evaluate();
  return module.namespace;
}
const keys = await load('../src/ui/shortcuts.ts');
const ui = await load('../src/components/StudioShell.tsx');
const event = (key, options = {}) => ({ key, code: key === ' ' ? 'Space' : `Key${key.toUpperCase()}`, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, isComposing: false, ...options });

test('InspectorDock renders a clean unified single-panel inspector without Properties/Layers/Healing tabs', () => {
  const html = renderToStaticMarkup(React.createElement(ui.InspectorDock, {
    document: null,
    selected: new Set(),
    onSelect() {},
    tab: 'Script',
    onTab() {},
    onCollapse() {},
    children: React.createElement('textarea', { 'aria-label': 'Dialogue editor' }),
  }));
  assert.match(html, /<strong>INSPECTOR<\/strong>/);
  assert.match(html, /aria-label="Dialogue editor"/);
  assert.doesNotMatch(html, /role="tablist"/);
  assert.doesNotMatch(html, /id="tab-healing"/);
});

test('Scan and Save shortcuts cannot collide', () => {
  assert.equal(keys.resolveStudioShortcut(event('s', { ctrlKey: true })), 'save');
  assert.equal(keys.resolveStudioShortcut(event('S', { ctrlKey: true, shiftKey: true })), 'scan');
  assert.equal(keys.resolveStudioShortcut(event('z', { metaKey: true, shiftKey: true })), 'redo');
});

test('Icon-only Scan & Clean and Translate share compact 1P / All pipeline scope and show spinner state', () => {
  const scopes = [];
  const props = { document: { sourceName: 'page_001.png' }, canScan: true, onOpen() {}, onSave() {}, onExport() {}, onUndo() {}, onRedo() {}, onSettings() {}, onToggleAll() {}, onProcess() {}, onClean() {}, canClean: false, overlayMode: false, detectionMode: 'bubble', onTranslate: scope => scopes.push(scope), busy: false };
  const render = (pageCount, detectAll = false, extra = {}) => renderToStaticMarkup(React.createElement(ui.StudioHeader, { ...props, pageCount, detectAll, ...extra }));
  assert.match(render(14), /title="Scan &amp; Clean \(Detect \+ Inpaint\)"/);
  assert.match(render(14), /title="Translate \(AI Translation\)"/);
  assert.match(render(14), />1P</);
  assert.match(render(14, true), />All</);
  assert.doesNotMatch(render(14), /1\. Scan &amp; Clean/);
  assert.doesNotMatch(render(14), /2\. Translate/);
  assert.doesNotMatch(render(14), /PCD Pipeline/);
  assert.match(render(1), /<button[^>]*disabled=""[^>]*aria-label="All Pages"[^>]*>All<\/button>/);
  assert.match(render(14, false, { scanBusy: true }), /animate-spin/);
  assert.match(render(14, false, { translateBusy: true }), /animate-spin/);

  const elements = node => React.isValidElement(node) ? [node, ...React.Children.toArray(node.props.children).flatMap(elements)] : [];
  for (const [pageCount, detectAll] of [[14, false], [14, true], [1, true]]) {
    const translateBtn = elements(ui.StudioHeader({ ...props, pageCount, detectAll })).find(node =>
      node.type === 'button' && node.props.title === 'Translate (AI Translation)',
    );
    translateBtn.props.onClick();
  }
  assert.deepEqual(scopes, ['page', 'chapter', 'page']);
});

test('StudioHeader exposes Home button, Yuchi branding, and compact page stepper with boundary states', () => {
  const html = renderToStaticMarkup(React.createElement(ui.StudioHeader, {
    document: { sourceName: 'page_001.png' },
    busy: false,
    canScan: true,
    canClean: false,
    overlayMode: false,
    detectionMode: 'bubble',
    detectAll: false,
    onHome() {},
    onOpen() {},
    onOpenFolder() {},
    onSave() {},
    onExport() {},
    onUndo() {},
    onRedo() {},
    onSettings() {},
    onProcess() {},
    onToggleAll() {},
    onClean() {},
    pages: { number: 1, next() {} },
    pageCount: 14,
  }));
  assert.match(html, /aria-label="Home"/);
  assert.match(html, /<strong>Yuchi<\/strong>/);
  assert.match(html, /aria-label="Previous page" disabled=""/);
  assert.match(html, /aria-label="Current page"[^>]*>1 \/ 14</);
  assert.doesNotMatch(html, /aria-label="Next page" disabled=""/);
});

test('Yuchi Settings renders clean 2-section configuration without legacy tabs', async () => {
  const { PreferencesDialog } = await load('../src/components/PreferencesDialog.tsx');
  const html = renderToStaticMarkup(React.createElement(PreferencesDialog, {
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
    onReset() {},
  }));
  assert.match(html, /Yuchi Settings/);
  assert.match(html, /Detection &amp; Cleaning Engine/);
  assert.match(html, /Translation API/);
  assert.match(html, /aria-label="Show API key"/);
  assert.doesNotMatch(html, /Troubleshooting &amp; Cache/);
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

test('ToolRail renders the 3 focused PCD canvas tools and respects ready/busy state', () => {
  const html = renderToStaticMarkup(React.createElement(ui.ToolRail, { tool: 'select', ready: false, busy: false, onTool() {} }));
  const buttons = html.match(/<button\b[\s\S]*?<\/button>/g);
  assert.equal(buttons.length, 3);
  assert.ok(buttons.some(b => b.includes('Select / Edit Bubble (V)') && b.includes('disabled=""')));
  assert.ok(buttons.some(b => b.includes('Add Text Box (T)') && b.includes('disabled=""')));
  assert.ok(buttons.some(b => b.includes('Spot Clean Brush (B)') && b.includes('disabled=""')));
});

test('EngineStatusBar displays active bubble label, image dimensions, and connection status', () => {
  const doc = { sourceName: 'fixture.png', width: 800, height: 1200, dirty: false, savedPath: null, bubbles: [], textRegions: [], dialogues: [] };
  const render = (document, connected = true) => renderToStaticMarkup(React.createElement(ui.EngineStatusBar, {
    document, connected, selected: 0, tool: 'select', controller: {}, job: null, onCancel() {},
  }));
  assert.match(render(doc), />YUCHI PCD<\/span>/);
  assert.match(render(doc), /800×1200px/);
  assert.match(render(null, true), />Ready<\/span>/);
  assert.match(render(null, false), />Disconnected<\/span>/);
});

test('FloatingCanvasToolbar renders compact single/dual toggle, Raw/Mask/Clean/Final stages, and zoom controls without box ops', async () => {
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
  assert.match(html, />Raw</);
  assert.match(html, />Mask</);
  assert.match(html, />Clean</);
  assert.match(html, />Final</);
  assert.match(html, />59%</);
  assert.match(html, />Fit</);
  assert.match(html, /Switch to Single Focus View/);
  assert.doesNotMatch(html, />(Sort RTL|# Reorder|Merge|Split|Onion|Detection Mask|Cleaned Only|Cleaned \+ Text)</);
});
