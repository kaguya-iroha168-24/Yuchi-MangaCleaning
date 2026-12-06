"""Offline Manual Translation Bridge (.txt) export, local OCR, validation, import, and batch undo."""
from __future__ import annotations

from collections import Counter, deque
from copy import deepcopy
from dataclasses import replace
import re
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

from fastapi import Body, HTTPException, Request

from backend.translation import (
    MAX_REGIONS,
    TEXT_DETECTION_ORIGIN,
    _target_language_name,
    bubble_text_rect,
    speech_lettering,
    text_layout_rect,
)


_TAG_LINE_RE = re.compile(
    r'^\s*(?:[-*•>]\s*)?\[\s*[Pp](\d{1,3})\s*[-_]\s*[Bb](\d{1,3})\s*\]\s*(.*)$'
)
_LEADING_COORD_RE = re.compile(
    r'^(?:\(\s*x\s*:\s*-?\d+\s*,\s*y\s*:\s*-?\d+\s*\)|px\s*\[[^\]]*\])\s*[:\-]?\s*',
    re.IGNORECASE,
)
_CODE_FENCE_RE = re.compile(r'^\s*```')


def normalize_bridge_tag(page_num: int, bubble_num: int) -> str:
    return f'P{page_num:02d}-B{bubble_num:02d}'


def estimate_bridge_tokens(text: str) -> int:
    trimmed = text.strip()
    if not trimmed:
        return 0
    units = 0.0
    for ch in trimmed:
        units += 0.68 if ord(ch) > 0x2E7F else 0.26
    return max(1, int(round(units)))


def _strip_optional_coords(text: str) -> str:
    cleaned = _LEADING_COORD_RE.sub('', text.strip())
    return cleaned.strip()


def parse_manual_bridge_text(raw_text: str) -> dict:
    """Parse LLM-returned tagged text ([P01-B01] ...) with tolerance for fences, preamble, coords, and multi-line text."""
    entries: dict[str, str] = {}
    order: list[str] = []
    duplicate_tags: list[str] = []
    empty_tags: list[str] = []

    current_tag: str | None = None
    current_lines: list[str] = []

    def _flush_current() -> None:
        nonlocal current_tag, current_lines
        if current_tag is None:
            return
        while current_lines and not current_lines[-1].strip():
            current_lines.pop()
        merged = '\n'.join(line.rstrip() for line in current_lines).strip()
        merged = _strip_optional_coords(merged)
        if current_tag in entries:
            duplicate_tags.append(current_tag)
        else:
            order.append(current_tag)
        entries[current_tag] = merged
        current_tag = None
        current_lines = []

    for raw_line in (raw_text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        if _CODE_FENCE_RE.match(raw_line):
            _flush_current()
            continue
        match = _TAG_LINE_RE.match(raw_line)
        if match:
            _flush_current()
            page_num = int(match.group(1))
            bubble_num = int(match.group(2))
            tag = normalize_bridge_tag(page_num, bubble_num)
            rest = _strip_optional_coords(match.group(3) or '')
            current_tag = tag
            current_lines = [rest] if rest else []
        elif current_tag is not None:
            # Stop collecting if user accidentally pasted a divider/instruction footer after entries
            stripped = raw_line.strip()
            if stripped.startswith('===') or stripped.startswith('---'):
                _flush_current()
                continue
            current_lines.append(raw_line)

    _flush_current()

    for tag in order:
        if not entries.get(tag, '').strip():
            empty_tags.append(tag)

    return {
        'entries': entries,
        'order': order,
        'duplicates': duplicate_tags,
        'empty': empty_tags,
    }


def _extract_region_source(region) -> str:
    direct = (getattr(region, 'source_text', '') or '').strip()
    if direct:
        return direct
    ocr = (getattr(region, 'provenance', None) or {}).get('ocr') or {}
    edited = str(ocr.get('edited_text') or '').strip()
    if edited:
        return edited
    return str(ocr.get('raw_text') or '').strip()


def _collect_page_slots(doc, page_id: str, page_number: int, *, include_free_text: bool = True) -> list[dict]:
    """Collect canonical ordered bubble/text slots for a single page without mutating document state."""
    bubbles = {b.id: b for b in doc.bubbles if not b.provenance.get('excluded')}
    graph = doc.region_graph
    regions_by_id = {r.id: r for r in graph.text_regions}
    ordered_regions = [regions_by_id[rid] for rid in graph.reading_order if rid in regions_by_id]
    seen_rids = {r.id for r in ordered_regions}
    ordered_regions.extend(r for r in graph.text_regions if r.id not in seen_rids)

    detected_bubbles = {
        r.bubble_id for r in graph.text_regions
        if r.provenance.get('origin') == TEXT_DETECTION_ORIGIN and r.bubble_id
    }
    by_source = {d.source_region_id: d for d in doc.dialogues if d.source_region_id is not None}
    by_bubble = {}
    for d in doc.dialogues:
        if d.bubble_id and d.bubble_id not in by_bubble:
            by_bubble[d.bubble_id] = d

    slots: list[dict] = []
    represented_bubbles: set[str] = set()

    for region in ordered_regions:
        if region.bubble_id is not None:
            if region.bubble_id not in bubbles:
                continue
            if (
                not _extract_region_source(region)
                and region.id not in by_source
                and region.bubble_id in detected_bubbles
                and region.provenance.get('origin') == 'automatic_bubble_text_region'
            ):
                continue
            represented_bubbles.add(region.bubble_id)
        elif not include_free_text:
            continue

        bubble = bubbles.get(region.bubble_id) if region.bubble_id else None
        rect = list(bubble.rect if bubble else region.rect)
        src = _extract_region_source(region)
        existing = by_source.get(region.id) or (by_bubble.get(region.bubble_id) if region.bubble_id else None)
        current_tx = existing.text.strip() if existing and existing.text else ''
        slots.append({
            'pageId': page_id,
            'pageNumber': page_number,
            'bubbleId': region.bubble_id,
            'regionId': region.id,
            'rect': rect,
            'x': int(rect[0]),
            'y': int(rect[1]),
            'text': src,
            'needsOcr': not bool(src),
            'hasTranslation': bool(current_tx),
            'currentTranslation': current_tx,
            'locked': bool(existing and existing.locked),
        })

    # Include any active bubbles that do not yet have a TextRegion attached
    for bubble in bubbles.values():
        if bubble.id in represented_bubbles:
            continue
        existing = by_bubble.get(bubble.id)
        current_tx = existing.text.strip() if existing and existing.text else ''
        rect = list(bubble.rect)
        slots.append({
            'pageId': page_id,
            'pageNumber': page_number,
            'bubbleId': bubble.id,
            'regionId': None,
            'rect': rect,
            'x': int(rect[0]),
            'y': int(rect[1]),
            'text': '',
            'needsOcr': True,
            'hasTranslation': bool(current_tx),
            'currentTranslation': current_tx,
            'locked': bool(existing and existing.locked),
        })

    for idx, slot in enumerate(slots, 1):
        slot['bubbleNumber'] = idx
        slot['tag'] = normalize_bridge_tag(page_number, idx)
    return slots


def _build_instruction_block(prompt_preset_name: str, prompt_style: str, lang_pair: str) -> str:
    target_lang = _target_language_name(lang_pair or 'JA → ID')
    lines = [
        f'Terjemahkan daftar dialog manga berikut ke {target_lang}.',
    ]
    clean_style = (prompt_style or '').strip()
    if clean_style:
        lines.append(f'Gaya ({prompt_preset_name or "Default"}): {clean_style}')
    lines.append(
        'ATURAN WAJIB: Pertahankan tag [Pxx-Bxx] di awal setiap baris persis seperti aslinya. '
        'Jangan hapus, ubah nomor, atau gabungkan tag. Balas hanya daftar hasil terjemahan.'
    )
    return '\n'.join(lines)


def _format_bridge_line(slot: dict, *, include_coords: bool) -> str:
    prefix = f"[{slot['tag']}]"
    if include_coords:
        prefix = f"{prefix} (x:{slot['x']}, y:{slot['y']})"
    text = (slot.get('text') or '').replace('\r\n', '\n').replace('\n', ' ').strip()
    return f'{prefix} {text}' if text else prefix


def _friendly_ocr_engine_name(provider_key: str) -> str:
    low = (provider_key or '').strip().lower()
    if 'ppocr' in low:
        return 'PP-OCRv4 EN'
    if 'win' in low:
        return 'Windows OCR'
    if 'manga' in low:
        return 'Manga OCR'
    return 'OCR Lokal'


def register(namespace):
    m = SimpleNamespace(**namespace)
    store = m.store
    recent_batches: deque[dict] = deque(maxlen=8)

    def _resolve_pages(scope: str) -> tuple[list[tuple[str, int]], object | None, str]:
        doc = store.require()
        original = doc.region_graph.page_id
        chapter = getattr(store, 'chapter', None)
        if chapter and getattr(chapter, 'pages', None):
            page_ids = [row['id'] for row in chapter.pages]
            if scope == 'chapter':
                return [(pid, idx + 1) for idx, pid in enumerate(page_ids)], chapter, original
            active_num = (page_ids.index(original) + 1) if original in page_ids else 1
            return [(original, active_num)], chapter, original
        return [(original, 1)], None, original

    def _collect_scope_slots(scope: str, *, include_free_text: bool = True) -> tuple[list[dict], int, int]:
        pages_meta, chapter, original = _resolve_pages(scope)
        all_slots: list[dict] = []
        active_page_num = 1
        try:
            for pid, pnum in pages_meta:
                if pid == original:
                    active_page_num = pnum
                if chapter and pid != store.require().region_graph.page_id:
                    chapter.activate(store, pid)
                doc = store.require()
                all_slots.extend(_collect_page_slots(doc, pid, pnum, include_free_text=include_free_text))
        finally:
            if chapter and getattr(store, 'chapter', None) is chapter and chapter.active != original:
                chapter.activate(store, original)
        return all_slots, len(pages_meta), active_page_num

    def _collect_chapter_all_tags(*, include_free_text: bool = True) -> set[str]:
        chapter = getattr(store, 'chapter', None)
        if not chapter or len(getattr(chapter, 'pages', ())) <= 1:
            return set()
        slots, _, _ = _collect_scope_slots('chapter', include_free_text=include_free_text)
        return {s['tag'] for s in slots}

    def _validate_against_slots(
        slots: list[dict],
        raw_text: str,
        *,
        overwrite_existing: bool,
        scope: str,
        include_free_text: bool,
    ) -> dict:
        parsed = parse_manual_bridge_text(raw_text)
        slot_by_tag = {s['tag']: s for s in slots}
        chapter_tags: set[str] | None = None

        matched_entries: list[tuple[dict, str]] = []
        issues: list[dict] = []
        unknown_count = 0
        duplicate_count = len(parsed['duplicates'])
        empty_count = 0
        skipped_existing_count = 0
        locked_count = 0

        dup_set = set(parsed['duplicates'])
        for dup_tag in parsed['duplicates']:
            issues.append({
                'tag': dup_tag,
                'kind': 'duplicate',
                'reason': 'Duplikat — baris terakhir yang dipakai',
            })

        for tag in parsed['order']:
            text = parsed['entries'].get(tag, '').strip()
            slot = slot_by_tag.get(tag)
            if slot is None:
                unknown_count += 1
                reason = 'ID tidak ada di halaman aktif' if scope == 'page' else 'ID tidak ditemukan di chapter'
                if scope == 'page':
                    if chapter_tags is None:
                        chapter_tags = _collect_chapter_all_tags(include_free_text=include_free_text)
                    if tag in chapter_tags:
                        reason = 'ID ada di halaman lain (ubah scope ke All)'
                issues.append({'tag': tag, 'kind': 'unknown', 'reason': reason})
                continue
            if not text:
                empty_count += 1
                issues.append({'tag': tag, 'kind': 'empty', 'reason': 'Teks kosong'})
                continue
            if slot.get('locked'):
                locked_count += 1
                issues.append({'tag': tag, 'kind': 'locked', 'reason': 'Layer terkunci — dilewati'})
                continue
            if slot.get('hasTranslation') and not overwrite_existing:
                skipped_existing_count += 1
            matched_entries.append((slot, text))

        present_tags = set(parsed['entries'].keys())
        missing_tags = [s['tag'] for s in slots if s['tag'] not in present_tags]
        for miss_tag in missing_tags:
            issues.append({
                'tag': miss_tag,
                'kind': 'missing',
                'reason': 'Terlewat — belum ada di hasil terjemahan',
            })

        will_apply_count = sum(
            1 for slot, _ in matched_entries
            if overwrite_existing or not slot.get('hasTranslation')
        )

        return {
            'totalScopeBubbles': len(slots),
            'parsedCount': len(parsed['order']),
            'matchedCount': len(matched_entries),
            'willApplyCount': will_apply_count,
            'skippedExistingCount': skipped_existing_count,
            'missingCount': len(missing_tags),
            'unknownCount': unknown_count,
            'duplicateCount': duplicate_count,
            'emptyCount': empty_count,
            'lockedCount': locked_count,
            'issuesCount': len(issues),
            'issues': issues,
            'allMatched': len(slots) > 0 and len(matched_entries) == len(slots) and len(issues) == 0,
            '_matched_entries': matched_entries,
            '_dup_set': dup_set,
        }

    @m.app.post('/v1/translation/manual/export')
    def manual_export(request: Request, payload: dict | None = Body(default=None)):
        m.require_auth(request.headers.get('authorization'))
        data = payload if isinstance(payload, dict) else {}
        scope = 'chapter' if str(data.get('scope') or 'page') == 'chapter' else 'page'
        include_coords = bool(data.get('includeCoords', False))
        include_free_text = bool(data.get('includeFreeText', True))
        prompt_preset_name = str(data.get('promptPresetName') or 'Natural Santai').strip()[:80]
        prompt_style = str(data.get('promptStyle') or '').strip()[:4000]
        lang_pair = str(data.get('langPair') or 'JA → ID').strip()

        with store.lock:
            slots, page_count, active_page_num = _collect_scope_slots(scope, include_free_text=include_free_text)
            instruction_block = _build_instruction_block(prompt_preset_name, prompt_style, lang_pair)
            formatted_lines = [_format_bridge_line(slot, include_coords=include_coords) for slot in slots]
            body_text = '\n'.join(formatted_lines)
            full_text = f'{instruction_block}\n\n{body_text}' if body_text else instruction_block
            missing_ocr = sum(1 for s in slots if s['needsOcr'])

            return {
                'scope': scope,
                'pageCount': page_count,
                'activePageNumber': active_page_num,
                'totalBubbles': len(slots),
                'missingOcrCount': missing_ocr,
                'ocrEngineLabel': 'Manga OCR / Windows OCR',
                'promptPresetName': prompt_preset_name,
                'instructionBlock': instruction_block,
                'items': [
                    {
                        'tag': s['tag'],
                        'pageId': s['pageId'],
                        'pageNumber': s['pageNumber'],
                        'x': s['x'],
                        'y': s['y'],
                        'text': s['text'],
                        'needsOcr': s['needsOcr'],
                        'hasTranslation': s['hasTranslation'],
                    }
                    for s in slots
                ],
                'fullText': full_text,
                'estimatedTokens': estimate_bridge_tokens(full_text),
            }

    def _run_manual_ocr_job(job_id: str, scope: str, include_free_text: bool, pages_meta: list[tuple[str, int]], chapter, original: str):
        def cancelled() -> bool:
            return store.cancel.is_set() or store.cancel_requested_job == job_id

        completed = 0
        failed_err: str | None = None
        last_engine = 'Manga OCR'
        try:
            # First pass: inspect missing items across scope to compute exact total
            with store.lock:
                plan: list[tuple[str, int, list[dict]]] = []
                total_missing = 0
                for pid, pnum in pages_meta:
                    if chapter and pid != store.require().region_graph.page_id:
                        chapter.activate(store, pid)
                    doc = store.require()
                    slots = [s for s in _collect_page_slots(doc, pid, pnum, include_free_text=include_free_text) if s['needsOcr']]
                    if slots:
                        plan.append((pid, pnum, slots))
                        total_missing += len(slots)
                if chapter and chapter.active != original:
                    chapter.activate(store, original)
                if store.job and store.job['id'] == job_id:
                    store.job.update(
                        itemCurrent=0,
                        itemTotal=total_missing,
                        pageTotal=len(pages_meta),
                        message=f'OCR 0/{total_missing} · {last_engine}' if total_missing else 'Semua bubble sudah punya teks OCR',
                    )

            ocr_cfg = m.ocr_config()
            ocr_cfg['provider'] = 'auto'

            for page_idx, (pid, pnum, missing_slots) in enumerate(plan, 1):
                if cancelled():
                    break
                with store.lock:
                    if chapter and pid != store.require().region_graph.page_id:
                        chapter.activate(store, pid)
                    doc = store.require()
                    source_img = doc.source.copy()
                    graph = deepcopy(doc.region_graph)
                    bubbles = {b.id: b for b in doc.bubbles if not b.provenance.get('excluded')}
                    # Materialize TextRegions for bubbles that had none yet
                    work_items: list[tuple[str, tuple[int, int, int, int]]] = []
                    for slot in missing_slots:
                        rid = slot['regionId']
                        if rid is None and slot['bubbleId'] in bubbles:
                            bubble = bubbles[slot['bubbleId']]
                            if len(graph.text_regions) < MAX_REGIONS:
                                new_region = m.TextRegion(
                                    rect=bubble_text_rect(bubble),
                                    bubble_id=bubble.id,
                                    provenance={'origin': 'automatic_bubble_text_region'},
                                )
                                graph.add(new_region)
                                rid = new_region.id
                        if rid:
                            reg = graph.region(rid)
                            if reg and min(reg.rect[2:]) >= 2:
                                work_items.append((rid, tuple(reg.rect)))

                recognized_rows: list[tuple[str, str, dict]] = []
                for rid, rect in work_items:
                    if cancelled():
                        break
                    crop = m.crop_region(source_img, rect)
                    try:
                        ocr_res = namespace['recognize'](crop, ocr_cfg, store.cancel)
                        text_val = str((ocr_res or {}).get('text') or '').strip()
                        prov_key = str((ocr_res or {}).get('provider') or 'local-ocr')
                        last_engine = _friendly_ocr_engine_name(prov_key)
                        meta = dict(
                            provider=prov_key,
                            model_id=str((ocr_res or {}).get('model_id') or prov_key),
                            device=str((ocr_res or {}).get('device') or 'local'),
                            status='Needs Review',
                            raw_text=text_val,
                            edited_text=text_val,
                            confidence=(ocr_res or {}).get('confidence'),
                            region_rect=list(rect),
                        )
                        recognized_rows.append((rid, text_val, meta))
                    except m.OCRCancelled:
                        break
                    except Exception:
                        recognized_rows.append((rid, '', {}))

                    completed += 1
                    with store.lock:
                        if store.job and store.job['id'] == job_id:
                            store.job.update(
                                pageCurrent=page_idx,
                                pageTotal=max(1, len(plan)),
                                itemCurrent=min(total_missing, completed),
                                itemTotal=total_missing,
                                engineLabel=last_engine,
                                progress=completed / max(1, total_missing),
                                message=f'OCR {min(total_missing, completed)}/{total_missing} · {last_engine}',
                            )

                if recognized_rows and not cancelled():
                    with store.lock:
                        if chapter and pid != store.require().region_graph.page_id:
                            chapter.activate(store, pid)
                        doc = store.require()
                        updated = False
                        for rid, text_val, meta in recognized_rows:
                            reg = graph.region(rid)
                            if reg is None:
                                continue
                            if text_val:
                                reg.source_text = text_val
                            if meta:
                                reg.provenance['ocr'] = meta
                            updated = True
                        if updated:
                            graph.validate(doc.source.shape, doc.bubbles)
                            store.capture(('region_graph',))
                            doc.region_graph = graph
                            doc.revision += 1
                            doc.dirty = True
                            store.preview = None
        except Exception as err:
            failed_err = str(err) or 'OCR lokal gagal dijalankan.'
        finally:
            with store.lock:
                try:
                    if chapter and getattr(store, 'chapter', None) is chapter:
                        if chapter.active != original:
                            chapter.activate(store, original)
                        else:
                            chapter.flush(store)
                except Exception:
                    failed_err = failed_err or 'Gagal mengembalikan halaman aktif setelah OCR.'
                if store.job and store.job['id'] == job_id:
                    status_val = 'cancelled' if cancelled() else ('failed' if failed_err else 'done')
                    store.job.update(
                        status=status_val,
                        progress=1,
                        error=failed_err,
                        engineLabel=last_engine,
                        result={'ocrCompleted': completed},
                    )

    @m.app.post('/v1/translation/manual/ocr/start')
    def manual_ocr_start(request: Request, payload: dict | None = Body(default=None)):
        m.require_auth(request.headers.get('authorization'))
        data = payload if isinstance(payload, dict) else {}
        scope = 'chapter' if str(data.get('scope') or 'page') == 'chapter' else 'page'
        include_free_text = bool(data.get('includeFreeText', True))
        with store.lock:
            m.check_idle()
            pages_meta, chapter, original = _resolve_pages(scope)
            job_id = uuid4().hex
            store.cancel.clear()
            store.job = dict(
                id=job_id,
                type='manual-ocr',
                status='running',
                stage='translate',
                phase='ocr',
                phaseLabel='OCR lokal',
                pageCurrent=1,
                pageTotal=len(pages_meta),
                itemCurrent=0,
                itemTotal=0,
                itemUnit='bubble',
                engineLabel='Manga OCR',
                startedAt=int(time.time() * 1000),
                progress=0,
                cancelRequested=False,
                editingAllowed=False,
                message='Menyiapkan OCR lokal…',
            )
            threading.Thread(
                target=_run_manual_ocr_job,
                args=(job_id, scope, include_free_text, pages_meta, chapter, original),
                daemon=True,
            ).start()
            return dict(store.job)

    @m.app.post('/v1/translation/manual/validate')
    def manual_validate(request: Request, payload: dict | None = Body(default=None)):
        m.require_auth(request.headers.get('authorization'))
        data = payload if isinstance(payload, dict) else {}
        scope = 'chapter' if str(data.get('scope') or 'page') == 'chapter' else 'page'
        raw_text = str(data.get('rawText') or '')
        if len(raw_text) > 500_000:
            raise HTTPException(422, 'Teks impor terlalu besar (maks 500 KB).')
        overwrite_existing = bool(data.get('overwriteExisting', False))
        include_free_text = bool(data.get('includeFreeText', True))

        with store.lock:
            slots, page_count, active_page_num = _collect_scope_slots(scope, include_free_text=include_free_text)
            result = _validate_against_slots(
                slots,
                raw_text,
                overwrite_existing=overwrite_existing,
                scope=scope,
                include_free_text=include_free_text,
            )
            result.pop('_matched_entries', None)
            result.pop('_dup_set', None)
            result['scope'] = scope
            result['pageCount'] = page_count
            result['activePageNumber'] = active_page_num
            return result

    @m.app.post('/v1/translation/manual/import')
    def manual_import(request: Request, payload: dict | None = Body(default=None)):
        m.require_auth(request.headers.get('authorization'))
        data = payload if isinstance(payload, dict) else {}
        scope = 'chapter' if str(data.get('scope') or 'page') == 'chapter' else 'page'
        raw_text = str(data.get('rawText') or '')
        if not raw_text.strip():
            raise HTTPException(422, 'Tempel teks terjemahan atau muat file .txt terlebih dahulu.')
        if len(raw_text) > 500_000:
            raise HTTPException(422, 'Teks impor terlalu besar (maks 500 KB).')
        overwrite_existing = bool(data.get('overwriteExisting', False))
        include_free_text = bool(data.get('includeFreeText', True))

        with store.lock:
            m.check_idle()
            _, chapter, original = _resolve_pages(scope)
            slots, _, _ = _collect_scope_slots(scope, include_free_text=include_free_text)
            validation = _validate_against_slots(
                slots,
                raw_text,
                overwrite_existing=overwrite_existing,
                scope=scope,
                include_free_text=include_free_text,
            )
            matched_entries: list[tuple[dict, str]] = validation['_matched_entries']

            # Group by pageId so each affected page gets one atomic undo snapshot
            by_page: dict[str, list[tuple[dict, str]]] = {}
            for slot, text in matched_entries:
                if not overwrite_existing and slot.get('hasTranslation'):
                    continue
                by_page.setdefault(slot['pageId'], []).append((slot, text))

            applied_count = 0
            affected_page_ids: list[str] = []

            try:
                for pid, page_items in by_page.items():
                    if chapter and pid != store.require().region_graph.page_id:
                        chapter.activate(store, pid)
                    doc = store.require()
                    bubbles = {b.id: b for b in doc.bubbles if not b.provenance.get('excluded')}
                    graph = deepcopy(doc.region_graph)
                    edited = {item.id: item for item in doc.dialogues}
                    by_source = {t.source_region_id: t for t in doc.dialogues if t.source_region_id is not None}
                    by_bubble = {}
                    for t in doc.dialogues:
                        if t.bubble_id and t.bubble_id not in by_bubble:
                            by_bubble[t.bubble_id] = t
                    region_counts = Counter(r.bubble_id for r in graph.text_regions)
                    page_applied = 0

                    for slot, translated_text in page_items:
                        rid = slot['regionId']
                        bid = slot['bubbleId']
                        if rid is None and bid in bubbles:
                            bubble = bubbles[bid]
                            if len(graph.text_regions) < MAX_REGIONS:
                                created = m.TextRegion(
                                    rect=bubble_text_rect(bubble),
                                    bubble_id=bubble.id,
                                    provenance={'origin': 'automatic_bubble_text_region'},
                                )
                                graph.add(created)
                                rid = created.id
                                region_counts[bid] += 1
                        region = graph.region(rid) if rid else None
                        existing = (by_source.get(rid) if rid else None) or (by_bubble.get(bid) if bid else None)
                        if existing and existing.locked:
                            continue
                        if existing and existing.text.strip() and not overwrite_existing:
                            continue

                        if existing:
                            dialogue = replace(existing, text=translated_text, auto_fit=True)
                        else:
                            if len(edited) >= 200:
                                continue
                            bubble = bubbles.get(bid) if bid else None
                            origin = region.provenance.get('origin') if region else None
                            if region and origin == TEXT_DETECTION_ORIGIN:
                                x, y, width, height = text_layout_rect(region, bubble)
                            elif bubble and region_counts.get(bubble.id, 0) <= 1:
                                x, y, width, height = bubble.rect
                            elif region:
                                x, y, width, height = region.rect
                            elif bubble:
                                x, y, width, height = bubble.rect
                            else:
                                continue
                            lettering = speech_lettering(width, height, doc.source.shape)
                            if origin in ('automatic_bubble_dialogue_column', TEXT_DETECTION_ORIGIN):
                                lettering['padding'] = 1
                            dialogue = m.Dialogue(
                                text=translated_text,
                                bubble_id=bid,
                                source_region_id=rid,
                                x=x,
                                y=y,
                                width=width,
                                height=height,
                                **lettering,
                            )
                        dialogue.validate()
                        edited[dialogue.id] = dialogue
                        page_applied += 1

                    if page_applied > 0:
                        graph.validate(doc.source.shape, doc.bubbles)
                        store.capture(('dialogues', 'region_graph'))
                        doc.region_graph = graph
                        doc.dialogues = list(edited.values())
                        doc.revision += 1
                        doc.dirty = True
                        store.preview = None
                        applied_count += page_applied
                        affected_page_ids.append(pid)
            finally:
                if chapter and getattr(store, 'chapter', None) is chapter:
                    if chapter.active != original:
                        chapter.activate(store, original)
                    else:
                        chapter.flush(store)
                m.clear_render_cache()

            batch_id = uuid4().hex
            if affected_page_ids:
                recent_batches.append({'id': batch_id, 'pages': affected_page_ids})

            return {
                'ok': True,
                'batchId': batch_id,
                'appliedCount': applied_count,
                'skippedExistingCount': validation['skippedExistingCount'],
                'affectedPages': len(affected_page_ids),
                'state': m.public_state(),
            }

    @m.app.post('/v1/translation/manual/undo')
    def manual_undo(request: Request, payload: dict | None = Body(default=None)):
        m.require_auth(request.headers.get('authorization'))
        data = payload if isinstance(payload, dict) else {}
        batch_id = str(data.get('batchId') or '').strip()

        with store.lock:
            m.check_idle(editing=True)
            doc = store.require()
            original = doc.region_graph.page_id
            chapter = getattr(store, 'chapter', None)

            batch = next((b for b in reversed(recent_batches) if b['id'] == batch_id), None)
            target_pages = list(batch['pages']) if batch else [original]
            if batch:
                recent_batches.remove(batch)

            undone_pages = 0
            try:
                for pid in target_pages:
                    if chapter and pid != store.require().region_graph.page_id:
                        chapter.activate(store, pid)
                    if not store.undo:
                        continue
                    frame = store.undo.pop()
                    store.redo.append(store.frame(frame.keys()))
                    store.restore(frame)
                    undone_pages += 1
            finally:
                if chapter and getattr(store, 'chapter', None) is chapter:
                    if chapter.active != original:
                        chapter.activate(store, original)
                    else:
                        chapter.flush(store)
                m.clear_render_cache()

            if undone_pages == 0:
                raise HTTPException(409, 'Tidak ada perubahan Manual Bridge untuk diurungkan.')
            return dict(m.public_state(), undonePages=undone_pages)
