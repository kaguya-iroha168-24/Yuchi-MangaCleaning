"""One bounded Scan & Detect queue. Detection, OCR and cleaning stay distinct."""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from typing import Literal
from uuid import uuid4
import json
import threading
import time
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field
import cv2
import numpy as np
from backend.automatic_processing import clean_page
from YuchiClean.core.manga_inpaint import lama_is_dynamic, restore_manga_roi, warmup_local_lama_async
from YuchiClean.core.text_cleaning import restore_text, AUTO, TELEA, WHITE, NS, _background_samples, synthesize_texture_block
from YuchiClean.services.cleaning_pipeline import prepare_lama_text_mask, prepare_text_selection
from YuchiClean.services.manga_order import sort_items_manga_rtl
from YuchiClean.services.text_regions import locate_text, merge_text_candidates


class ScanRequest(BaseModel):
    provider: str='shima_v1'
    device: str='auto'
    ids: list[str]=Field(default_factory=list,max_length=200)
    retry_ocr: bool=False
    automatic_clean: bool=False
    detect_only: bool=False
    skip_ocr: bool=False
    output_mode: Literal['clean', 'overlay']='clean'
    include_free_text: bool=True
    inpaint_method: Literal['auto', 'telea', 'opencv', 'lama']='auto'


def _resolve_inpaint_method(name: str | None) -> str:
    val = (name or 'auto').strip().lower()
    if val in ('telea', 'opencv', 'opencv_telea'):
        return TELEA
    return AUTO


def _is_region_healed(candidate, source: np.ndarray, working_snap: np.ndarray, healed_snap: np.ndarray | None) -> bool:
    """Return True when a detected region overlaps manually healed pixels or cleared free text."""
    rect, bubble_id, _ = candidate
    H, W = source.shape[:2]
    rx, ry, rw, rh = [int(v) for v in rect]
    x0, y0 = max(0, rx), max(0, ry)
    x1, y1 = min(W, rx + rw), min(H, ry + rh)
    if x1 <= x0 or y1 <= y0:
        return False
    area = float((x1 - x0) * (y1 - y0))
    src_patch = source[y0:y1, x0:x1]
    src_gray = cv2.cvtColor(src_patch, cv2.COLOR_BGR2GRAY) if src_patch.ndim == 3 else src_patch
    src_ink = src_gray < 140
    ink_total = int(np.count_nonzero(src_ink))

    if healed_snap is not None and healed_snap.shape[:2] == (H, W):
        h_patch = healed_snap[y0:y1, x0:x1] > 0
        if (np.count_nonzero(h_patch) / area) >= 0.15:
            return True
        if ink_total > 0 and (np.count_nonzero(h_patch & src_ink) / float(ink_total)) >= 0.25:
            return True

    if bubble_id is None and ink_total >= 20 and working_snap.shape[:2] == (H, W):
        wrk_patch = working_snap[y0:y1, x0:x1]
        wrk_gray = cv2.cvtColor(wrk_patch, cv2.COLOR_BGR2GRAY) if wrk_patch.ndim == 3 else wrk_patch
        wrk_ink = int(np.count_nonzero(wrk_gray < 140))
        if wrk_ink < 12 and np.any(np.abs(wrk_gray[src_ink].astype(np.int16) - src_gray[src_ink].astype(np.int16)) > 20):
            return True
    return False


def bubble_text_rect(bubble):
    x,y,w,h=bubble.rect
    regions=[r for r in bubble.text_regions if r[2]>0 and r[3]>0 and r[0]>=x and r[1]>=y and r[0]+r[2]<=x+w and r[1]+r[3]<=y+h]
    if not regions:return tuple(bubble.rect)
    margin=max(4,round(min(w,h)*.08))
    left=max(x,min(r[0] for r in regions)-margin);top=max(y,min(r[1] for r in regions)-margin)
    right=min(x+w,max(r[0]+r[2] for r in regions)+margin);bottom=min(y+h,max(r[1]+r[3] for r in regions)+margin)
    return left,top,right-left,bottom-top


def register(namespace):
    m=SimpleNamespace(**namespace);store=m.store

    def check(job,page_id=None):
        if not store.job or store.job['id']!=job:raise m.DetectionCancelled('Cancelled')
        if store.cancel_requested_job==job:store.cancel.set()
        if store.cancel.is_set():raise m.DetectionCancelled('Cancelled')
        if page_id is not None and (not store.document or store.document.region_graph.page_id!=page_id):raise m.DetectionCancelled('Page changed')

    def run(job,payload,ids,chapter,original,output_mode,text_only):
        failures=[];detected=0;reused=0;recognized=0;cached=0;version=0
        processed=0;cleaned=0;skipped=0;already=0;page_results=[];text_regions=0
        def record_failure(page_id,error,region_id=None):
            item=dict(pageId=page_id,stage=store.job.get('stage','unknown'),errorKind=type(error).__name__,error=str(error).splitlines()[0][:300] if str(error) else type(error).__name__)
            if region_id is not None:item['regionId']=region_id
            failures.append(item)
            try:(m.CACHE/'last-scan-failure.json').write_text(json.dumps(dict(jobId=job,**item)),encoding='utf-8')
            except OSError:pass  # Diagnostic I/O must never replace the original failure.
        cumulative_text_regions = 0
        chapter = getattr(store, 'chapter', None)
        total_bubbles_in_chapter = 0
        if chapter:
            total_bubbles_in_chapter = sum(p.get('bubbles', 0) for p in chapter.pages if p['id'] in ids)
        try:
            for page_number,page_id in enumerate(ids):
                with store.lock:
                    check(job)
                    if chapter:chapter.activate(store,page_id);m.clear_render_cache()
                    check(job,page_id);doc=store.require()
                    page_slice = 1.0 / len(ids)
                    base_progress = page_number * page_slice
                    action_label = ('Detecting text' if len(ids) == 1 else f'Detecting text ({page_number+1}/{len(ids)})') if text_only else f'Detecting bubbles ({page_number+1}/{len(ids)})'
                    store.job.update(
                        stage='detect',
                        phase='detect',
                        phaseLabel='Detecting text regions' if text_only else 'Detecting speech bubbles',
                        pageCurrent=page_number + 1,
                        pageTotal=len(ids),
                        itemCurrent=0,
                        itemTotal=0,
                        itemUnit='region' if text_only else 'bubble',
                        engineLabel='Ogkalu Text' if text_only else ('YOLO Shima' if payload.provider == m.SHIMA else 'OpenCV'),
                        currentPageId=page_id,
                        editingAllowed=False,
                        message=f'{action_label}…',
                        progress=base_progress + page_slice * 0.06,
                    )
                    if text_only:
                        source, bubbles = doc.source, tuple(doc.bubbles)
                        working_snap = doc.working.copy()
                        healed_snap = doc.healed_mask.copy() if doc.healed_mask is not None else None
                if text_only:
                    try:
                        with store.lock:
                            check(job, page_id)
                            if store.job and store.job['id'] == job:
                                store.job.update(message=f'{action_label}…', progress=base_progress + page_slice * 0.15)
                        candidates = [
                            cand for cand in locate_text(source, bubbles, include_free_text=getattr(payload, 'include_free_text', True))
                            if not _is_region_healed(cand, source, working_snap, healed_snap)
                        ]
                        captured_text_scan_undo = False
                        with store.lock:
                            check(job, page_id)
                            if store.job and store.job['id'] == job:
                                store.job.update(message=f'{action_label}…', progress=base_progress + page_slice * 0.30)
                            doc = store.require()
                            graph = deepcopy(doc.region_graph)
                            count = merge_text_candidates(graph, candidates, doc.dialogues, image=source, bubbles=doc.bubbles)
                            graph.reading_order = [r.id for r in sort_items_manga_rtl(graph.text_regions, lambda r: r.rect)]
                            graph.validate(doc.source.shape, doc.bubbles)
                            if graph != doc.region_graph:
                                store.capture(('region_graph', 'working', 'text_clean_mask'))
                                captured_text_scan_undo = True
                                doc.region_graph = graph
                                doc.revision += 1
                                doc.dirty = True
                                store.preview = None
                            working_img = doc.working.copy()
                            scan_start_rev = doc.revision
                            scan_shape = working_img.shape[:2]
                            artwork_locked = doc.composition.get('artwork_locked')
                            doc_bubbles = tuple(doc.bubbles)

                        total_regions = len(graph.text_regions)
                        version += 1
                        clean_label = 'Cleaning text' if len(ids) == 1 else f'Cleaning text ({page_number+1}/{len(ids)})'
                        if len(ids) == 1:
                            init_msg = f'{clean_label} (1/{max(1, total_regions)})…'
                            with store.lock:
                                if store.job and store.job['id'] == job:
                                    store.job.update(stage='clean', editingAllowed=True, result=dict(stateVersion=version),
                                                     message=init_msg, progress=0.30 if total_regions > 0 else 1.0)
                        else:
                            est_total = max(total_bubbles_in_chapter, cumulative_text_regions + total_regions + (len(ids) - page_number - 1) * max(1, total_regions))
                            global_idx = cumulative_text_regions + 1
                            global_total = max(global_idx, est_total)
                            with store.lock:
                                if store.job and store.job['id'] == job:
                                    store.job.update(stage='clean', editingAllowed=False, result=dict(stateVersion=version),
                                                     message=f'{clean_label} · ({global_idx}/{global_total})…', progress=base_progress + page_slice * 0.30)

                        inpaint_req = (getattr(payload, 'inpaint_method', 'auto') or 'auto').strip().lower()
                        use_lama = inpaint_req == 'lama'
                        clean_method = _resolve_inpaint_method(inpaint_req)
                        text_mask_accum = np.zeros(working_img.shape[:2], np.uint8)
                        working_changed = False
                        if not artwork_locked and total_regions > 0:
                            last_prog_ts = 0.0
                            H, W = working_img.shape[:2]
                            lama_pending: list[tuple[int, int, int, int, np.ndarray]] = []
                            done_regions = 0

                            def _report_clean_progress(done_count: int, force: bool = False):
                                nonlocal last_prog_ts
                                now = time.monotonic()
                                if not force and (now - last_prog_ts) < 0.05:
                                    return
                                last_prog_ts = now
                                shown = max(1, min(total_regions, done_count))
                                if len(ids) == 1:
                                    msg = f'{clean_label} ({shown}/{total_regions})…'
                                    step_prog = 0.30 + 0.70 * (done_count / max(1, total_regions))
                                else:
                                    global_idx = cumulative_text_regions + shown
                                    global_total = max(global_idx, est_total)
                                    msg = f'{clean_label} · ({global_idx}/{global_total})…'
                                    step_prog = base_progress + page_slice * (0.30 + 0.70 * (done_count / max(1, total_regions)))
                                with store.lock:
                                    if store.job and store.job['id'] == job:
                                        store.job.update(
                                            stage='clean',
                                            phase='clean',
                                            phaseLabel='Cleaning text regions',
                                            itemCurrent=shown,
                                            itemTotal=total_regions,
                                            itemUnit='region',
                                            pageCurrent=page_number + 1,
                                            pageTotal=len(ids),
                                            engineLabel='LaMa ONNX' if use_lama else 'Fast Local',
                                            message=msg,
                                            progress=step_prog,
                                        )

                            # Phase A: clean all uniform-light bubbles immediately (~2ms each)
                            # and collect textured/free-text masks for clustered LaMa inference.
                            for reg_idx, region in enumerate(graph.text_regions, 1):
                                with store.lock:
                                    check(job, page_id)

                                rect = tuple(region.rect)
                                linked_bubble = None
                                if region.bubble_id:
                                    b = next((b for b in doc_bubbles if b.id == region.bubble_id), None)
                                    if b is not None:
                                        bx, by, bw, bh = b.rect
                                        rx, ry, rw, rh = rect
                                        if (rx + rw > bx and rx < bx + bw and ry + rh > by and ry < by + bh):
                                            linked_bubble = b

                                try:
                                    cr = region.provenance.get('corner_radius')
                                    rx, ry, rw, rh = rect
                                    roi_pad = 48
                                    cx0, cy0 = max(0, rx - roi_pad), max(0, ry - roi_pad)
                                    cx1, cy1 = min(W, rx + rw + roi_pad), min(H, ry + rh + roi_pad)
                                    crop_img = working_img[cy0:cy1, cx0:cx1].copy()
                                    local_rect = (rx - cx0, ry - cy0, rw, rh)
                                    local_bubble = None
                                    if linked_bubble is not None:
                                        bx, by, bw, bh = linked_bubble.rect
                                        local_bubble = SimpleNamespace(
                                            rect=(bx - cx0, by - cy0, bw, bh),
                                            interior=linked_bubble.interior,
                                        )

                                    handled_uniform = False
                                    local_mask = None
                                    local_interior = None
                                    try:
                                        local_mask, local_interior = prepare_text_selection(
                                            crop_img, local_rect, bubble=local_bubble, corner_radius=cr,
                                        )
                                    except ValueError:
                                        if not use_lama:
                                            raise

                                    if use_lama:
                                        is_uniform_light = False
                                        if local_mask is not None and cv2.countNonZero(local_mask) > 0:
                                            crop_gray = cv2.cvtColor(crop_img, cv2.COLOR_BGR2GRAY) if crop_img.ndim == 3 else crop_img
                                            mask_bin = (local_mask > 0).astype(np.uint8) * 255
                                            vicinity = (cv2.dilate(mask_bin, np.ones((9, 9), np.uint8)) > 0) & (mask_bin == 0)
                                            if local_interior is not None and local_interior.shape == vicinity.shape:
                                                in_vic = vicinity & (local_interior > 0)
                                                if int(np.count_nonzero(in_vic)) >= 20:
                                                    vicinity = in_vic
                                            ring_gray = crop_gray[vicinity]
                                            if ring_gray.size >= 20 and float(np.median(ring_gray)) >= 232.0:
                                                spread = float(np.percentile(ring_gray, 90) - np.percentile(ring_gray, 10))
                                                bright_frac = float(np.mean(ring_gray >= 235))
                                                midtone_frac = float(np.mean((ring_gray >= 95) & (ring_gray <= 228)))
                                                if spread <= 20.0 or (bright_frac >= 0.80 and midtone_frac <= 0.06):
                                                    _, bg_uniform = _background_samples(crop_img, local_mask, local_interior)
                                                    is_uniform_light = bool(bg_uniform)

                                        if is_uniform_light:
                                            text_mask_accum[cy0:cy1, cx0:cx1] |= local_mask
                                            res = restore_text(crop_img, local_mask, method=WHITE, radius=2.0, interior=local_interior)
                                            if res.changed_pixels > 0:
                                                working_img[cy0:cy1, cx0:cx1] = res.image
                                                working_changed = True
                                            handled_uniform = True
                                            done_regions += 1
                                            _report_clean_progress(done_regions)

                                        if not handled_uniform:
                                            pad_m = 24
                                            mx0, my0 = max(0, rx - pad_m), max(0, ry - pad_m)
                                            mx1, my1 = min(W, rx + rw + pad_m), min(H, ry + rh + pad_m)
                                            sub_crop = working_img[my0:my1, mx0:mx1]
                                            sub_rect = (rx - mx0, ry - my0, rw, rh)
                                            sub_bubble = None
                                            if linked_bubble is not None:
                                                bx, by, bw, bh = linked_bubble.rect
                                                sub_bubble = SimpleNamespace(
                                                    rect=(bx - mx0, by - my0, bw, bh),
                                                    interior=linked_bubble.interior,
                                                )
                                            lama_sub = prepare_lama_text_mask(
                                                sub_crop, sub_rect, bubble=sub_bubble,
                                                corner_radius=cr if linked_bubble is not None else 0,
                                            )
                                            if cv2.countNonZero(lama_sub) > 0:
                                                lama_pending.append((mx0, my0, mx1, my1, lama_sub))
                                            else:
                                                done_regions += 1
                                    elif local_mask is not None and cv2.countNonZero(local_mask) > 0:
                                        text_mask_accum[cy0:cy1, cx0:cx1] |= local_mask
                                        res = restore_text(crop_img, local_mask, method=clean_method, radius=2.0, interior=local_interior)
                                        if res.changed_pixels > 0:
                                            working_img[cy0:cy1, cx0:cx1] = res.image
                                            working_changed = True
                                        done_regions += 1
                                        _report_clean_progress(done_regions, force=(reg_idx == 1 or reg_idx == total_regions))
                                    else:
                                        done_regions += 1
                                except Exception:
                                    done_regions += 1

                            # Phase B: cluster nearby LaMa masks into single 512x512 native-resolution windows
                            if use_lama and lama_pending:
                                warmup_local_lama_async()
                                _report_clean_progress(done_regions + 1, force=True)
                                max_cluster_span = 416
                                clusters: list[list[tuple[int, int, int, int, np.ndarray]]] = []
                                cluster_boxes: list[list[int]] = []
                                for item in sorted(lama_pending, key=lambda t: (t[1], t[0])):
                                    ix0, iy0, ix1, iy1, _ = item
                                    placed = False
                                    for c_idx, cbox in enumerate(cluster_boxes):
                                        ux0 = min(cbox[0], ix0)
                                        uy0 = min(cbox[1], iy0)
                                        ux1 = max(cbox[2], ix1)
                                        uy1 = max(cbox[3], iy1)
                                        if (ux1 - ux0) <= max_cluster_span and (uy1 - uy0) <= max_cluster_span:
                                            clusters[c_idx].append(item)
                                            cluster_boxes[c_idx] = [ux0, uy0, ux1, uy1]
                                            placed = True
                                            break
                                    if not placed:
                                        clusters.append([item])
                                        cluster_boxes.append([ix0, iy0, ix1, iy1])

                                dynamic_lama = lama_is_dynamic()
                                for cluster, (ux0, uy0, ux1, uy1) in zip(clusters, cluster_boxes):
                                    with store.lock:
                                        check(job, page_id)
                                    cw, ch = ux1 - ux0, uy1 - uy0
                                    if dynamic_lama and cw <= 192 and ch <= 192:
                                        win_w, win_h = min(W, 256), min(H, 256)
                                    elif dynamic_lama and cw <= 304 and ch <= 304:
                                        win_w, win_h = min(W, 384), min(H, 384)
                                    else:
                                        win_w = min(W, 512 if cw <= 432 else cw + 160)
                                        win_h = min(H, 512 if ch <= 432 else ch + 160)
                                    cx_m, cy_m = (ux0 + ux1) // 2, (uy0 + uy1) // 2
                                    lx0 = max(0, min(W - win_w, cx_m - win_w // 2))
                                    ly0 = max(0, min(H - win_h, cy_m - win_h // 2))
                                    lx1, ly1 = lx0 + win_w, ly0 + win_h
                                    wide_crop = working_img[ly0:ly1, lx0:lx1].copy()
                                    cluster_mask = np.zeros((win_h, win_w), np.uint8)
                                    for ix0, iy0, ix1, iy1, sub_m in cluster:
                                        ox0, oy0 = ix0 - lx0, iy0 - ly0
                                        ox1, oy1 = ix1 - lx0, iy1 - ly0
                                        cluster_mask[oy0:oy1, ox0:ox1] |= sub_m
                                    try:
                                        if cv2.countNonZero(cluster_mask) > 0:
                                            text_mask_accum[ly0:ly1, lx0:lx1] |= cluster_mask
                                            res = restore_manga_roi(wide_crop, cluster_mask, engine='local', method=AUTO, radius=2.0)
                                            if res.changed_pixels > 0:
                                                working_img[ly0:ly1, lx0:lx1] = res.image
                                                working_changed = True
                                    except Exception:
                                        pass
                                    done_regions += len(cluster)
                                    _report_clean_progress(done_regions, force=True)

                        with store.lock:
                            check(job, page_id)
                            doc = store.require()
                            mask_found = bool(np.any(text_mask_accum))
                            if (working_changed or mask_found) and doc.working.shape[:2] == scan_shape:
                                concurrent_edit = doc.revision != scan_start_rev
                                if not captured_text_scan_undo or concurrent_edit:
                                    store.capture(('working', 'text_clean_mask'))
                                if working_changed:
                                    if concurrent_edit:
                                        apply_mask = text_mask_accum > 0
                                        if doc.healed_mask is not None and doc.healed_mask.shape[:2] == scan_shape:
                                            apply_mask &= (doc.healed_mask == 0)
                                        doc.working[apply_mask] = working_img[apply_mask]
                                    else:
                                        doc.working = working_img
                                if mask_found:
                                    if doc.text_clean_mask is None or doc.text_clean_mask.shape[:2] != scan_shape:
                                        doc.text_clean_mask = text_mask_accum
                                    else:
                                        doc.text_clean_mask = doc.text_clean_mask | text_mask_accum
                                doc.revision += 1
                                doc.dirty = True
                                store.preview = None

                            if store.job and store.job['id'] == job:
                                if len(ids) == 1:
                                    final_msg = f'Detecting text ({total_regions}/{total_regions})…' if total_regions > 0 else 'Detecting text…'
                                    store.job.update(message=final_msg, progress=1.0)
                                else:
                                    cumulative_text_regions += total_regions
                                    store.job.update(message=f'{action_label} · ({cumulative_text_regions}/{max(cumulative_text_regions, est_total)})…', progress=base_progress + page_slice * 1.0)
                            text_regions += count
                            processed += 1
                    except (m.OCRCancelled, m.DetectionCancelled):
                        raise
                    except Exception as error:
                        record_failure(page_id, error)
                    continue
                with store.lock:
                    check(job, page_id)
                    doc = store.require()
                    manual_bubbles=[bubble for bubble in doc.bubbles if bubble.provenance.get('manual_region') is True]
                    needs_detection=len(manual_bubbles)==len(doc.bubbles)
                    if needs_detection:
                        config=m.detection_config(m.SHIMA) if payload.provider==m.SHIMA else {}
                        source_digest=sha256(m.np.ascontiguousarray(doc.source)).hexdigest()
                        identity=sha256((source_digest+json.dumps(dict(provider=payload.provider,device=payload.device,config=config),sort_keys=True)).encode()).hexdigest()
                        needs_detection=not any(r.get('cache_key')==identity for r in doc.detection_runs)
                    source=doc.source.copy() if needs_detection else None
                    working=doc.working.copy() if needs_detection else None
                try:
                    action_label = f'Detecting bubbles ({page_number+1}/{len(ids)})'
                    detect_cap = 1.0 if payload.detect_only else (0.45 if (payload.skip_ocr or not payload.automatic_clean) else 0.35)
                    engine_detect_label = 'YOLO Shima' if payload.provider == m.SHIMA else 'OpenCV'
                    if needs_detection:
                        with store.lock:
                            if store.job and store.job['id'] == job:
                                store.job.update(
                                    stage='detect',
                                    phase='detect',
                                    phaseLabel='Running bubble detector',
                                    pageCurrent=page_number + 1,
                                    pageTotal=len(ids),
                                    itemCurrent=0,
                                    itemTotal=0,
                                    itemUnit='bubble',
                                    engineLabel=engine_detect_label,
                                    message=f'{action_label}…',
                                    progress=base_progress + page_slice * (detect_cap * 0.15),
                                )
                        def on_detect_progress(subprogress, text=None):
                            with store.lock:
                                if store.job and store.job['id'] == job:
                                    val = float(subprogress) if isinstance(subprogress, (int, float)) else 0.5
                                    frac = detect_cap * (0.15 + 0.80 * max(0.0, min(1.0, val)))
                                    sub_label = str(text).strip() if text else 'Detecting bubbles'
                                    store.job.update(
                                        stage='detect',
                                        phase='detect',
                                        phaseLabel=sub_label,
                                        pageCurrent=page_number + 1,
                                        pageTotal=len(ids),
                                        engineLabel=engine_detect_label,
                                        message=f'{action_label} · {sub_label}' if text else f'{action_label}…',
                                        progress=base_progress + page_slice * frac,
                                    )
                        batch = namespace['detect_with_fallback'](payload.provider, source, working, payload.device, store.cancel, None, None, None, on_detect_progress)
                        with store.lock:
                            check(job,page_id);doc=store.require();store.capture()
                            raw_bubbles=[*manual_bubbles, *batch.bubbles[:200-len(manual_bubbles)]] if manual_bubbles else list(batch.bubbles[:200])
                            doc.bubbles=sort_items_manga_rtl(raw_bubbles, lambda b: b.rect)
                            batch.metadata.update(cache_key=identity,displayed_count=len(doc.bubbles))
                            doc.detection_runs.append(batch.metadata);doc.revision+=1;doc.dirty=True;store.preview=None;detected+=1
                    else:reused+=1
                    with store.lock:
                        detected_count = len(store.require().bubbles)
                        if store.job and store.job['id'] == job:
                            store.job.update(
                                phase='detect',
                                phaseLabel=f'Detected {detected_count} bubble{"s" if detected_count != 1 else ""}',
                                itemCurrent=detected_count,
                                itemTotal=detected_count,
                                itemUnit='bubble',
                                pageCurrent=page_number + 1,
                                pageTotal=len(ids),
                                message=f'{action_label} · {detected_count} bubbles',
                                progress=base_progress + page_slice * detect_cap,
                            )
                    with store.lock:
                        check(job,page_id);doc=store.require();graph=deepcopy(doc.region_graph)
                        for bubble in doc.bubbles:
                            if bubble.provenance.get('excluded'):continue
                            if not any(r.bubble_id==bubble.id for r in graph.text_regions):
                                graph.add(m.TextRegion(rect=bubble_text_rect(bubble),bubble_id=bubble.id,provenance=dict(origin='automatic_bubble_text_region')))
                        if needs_detection and graph.text_regions:
                            graph.reading_order = [
                                r.id for r in sort_items_manga_rtl(
                                    graph.text_regions,
                                    lambda r: next((b.rect for b in doc.bubbles if b.id == r.bubble_id), r.rect),
                                )
                            ]
                        graph.validate(doc.source.shape,doc.bubbles)
                        if len(graph.text_regions)!=len(doc.region_graph.text_regions):
                            if not needs_detection:
                                store.capture(('region_graph',));doc.revision+=1;doc.dirty=True;store.preview=None
                            doc.region_graph=graph
                        if payload.detect_only:
                            processed+=1
                            continue
                        region_ids=[] if payload.skip_ocr else [r.id for r in graph.text_regions if not r.bubble_id or not next((b.provenance.get('excluded') for b in doc.bubbles if b.id==r.bubble_id),False)]
                        if not payload.skip_ocr:
                            version+=1
                            store.job.update(stage='ocr',editingAllowed=(len(ids)==1),currentPageId=page_id,result=dict(stateVersion=version),message=f'Processing page {page_number+1} of {len(ids)} · text recognition')
                    for index,identifier in enumerate(region_ids):
                        with store.lock:
                            check(job,page_id);doc=store.require();region=doc.region_graph.region(identifier)
                            if region is None:continue
                            if region.bubble_id and any(b.id==region.bubble_id and b.provenance.get('excluded') for b in doc.bubbles):continue
                            rect=tuple(region.rect);crop=m.crop_region(doc.source,rect);config=m.ocr_config();config['provider']='auto'
                            crop_digest=sha256(crop.tobytes()).hexdigest()
                            key=sha256((crop_digest+json.dumps(dict(rect=rect,config=config),sort_keys=True)).encode()).hexdigest()
                            previous=region.provenance.get('ocr');previous_text=region.source_text
                            valid=bool(previous and previous.get('status')!='Stale' and tuple(previous.get('region_rect',()))==rect
                                and previous.get('raw_text') is not None and previous.get('source_crop_sha256',crop_digest)==crop_digest
                                and previous.get('cache_key',key)==key)
                            if valid and not payload.retry_ocr:cached+=1;continue
                            ocr_end = 0.65 if payload.automatic_clean else 1.0
                            ocr_prog = base_progress + page_slice * (detect_cap + (ocr_end - detect_cap) * ((index + 1) / max(1, len(region_ids))))
                            store.job.update(
                                stage='ocr',
                                phase='ocr',
                                phaseLabel='Reading text (OCR)',
                                itemCurrent=index + 1,
                                itemTotal=len(region_ids),
                                itemUnit='bubble',
                                pageCurrent=page_number + 1,
                                pageTotal=len(ids),
                                engineLabel='Manga OCR',
                                message=f'Page {page_number+1}/{len(ids)} · OCR bubble {index+1}/{len(region_ids)}',
                                progress=ocr_prog,
                            )
                        try:
                            if config.get('device') == 'cuda':
                                m.close_detector()
                            result=namespace['recognize'](crop,config,store.cancel)
                            with store.lock:
                                check(job,page_id);doc=store.require();current=doc.region_graph.region(identifier)
                                if current is None or tuple(current.rect)!=rect:continue
                                if current.bubble_id and any(b.id==current.bubble_id and b.provenance.get('excluded') for b in doc.bubbles):continue
                                data=dict(result);raw=data.pop('text')
                                graph=deepcopy(doc.region_graph);updated=graph.region(identifier)
                                updated.provenance=dict(updated.provenance,ocr=dict(data,status='Needs Review',raw_text=raw,edited_text=raw,
                                    region_rect=list(rect),source_crop_sha256=crop_digest,source_text_at_request_sha256=m.source_text_digest(previous_text),cache_key=key))
                                graph.validate(doc.source.shape,doc.bubbles);doc.region_graph=graph;doc.revision+=1;doc.dirty=True
                                # OCR metadata cannot make an unchanged cleaning mask stale.
                                if store.preview is not None:store.preview['revision']=doc.revision
                                recognized+=1;version+=1;store.job['result']=dict(stateVersion=version)
                        except (m.OCRCancelled,m.DetectionCancelled):raise
                        except Exception as error:record_failure(page_id,error,identifier)
                    with store.lock:
                        check(job,page_id);doc=store.require()
                        if output_mode and doc.composition.get('text_mode', 'clean') != output_mode:
                            store.capture(('composition',))
                            doc.composition = m.page_composition({**doc.composition, 'text_mode': output_mode})
                            doc.revision += 1; doc.dirty = True; store.preview = None
                        if payload.automatic_clean:
                            version+=1
                            clean_start = detect_cap if payload.skip_ocr else 0.65
                            clean_method_resolved = _resolve_inpaint_method(getattr(payload, 'inpaint_method', 'auto'))
                            clean_engine_label = 'LaMa ONNX' if clean_method_resolved == m.AUTO else 'Local Inpaint'
                            total_doc_bubbles = len(doc.bubbles)
                            store.job.update(
                                stage='clean',
                                phase='clean',
                                phaseLabel='Cleaning bubbles',
                                itemCurrent=0,
                                itemTotal=total_doc_bubbles,
                                itemUnit='bubble',
                                pageCurrent=page_number + 1,
                                pageTotal=len(ids),
                                engineLabel=clean_engine_label,
                                editingAllowed=(len(ids)==1),
                                currentPageId=page_id,
                                result=dict(stateVersion=version),
                                message=f'Page {page_number+1}/{len(ids)} · Cleaning bubbles (0/{total_doc_bubbles})',
                                progress=base_progress + page_slice * clean_start,
                            )
                            def on_clean_progress(sub_phase, cur, tot, label):
                                if store.job and store.job['id'] == job:
                                    if sub_phase == 'analyze':
                                        local_frac = 0.60 * (cur / max(1, tot))
                                    elif sub_phase == 'inpaint':
                                        local_frac = 0.78
                                    else:
                                        local_frac = 0.98
                                    prog = base_progress + page_slice * (clean_start + (1.0 - clean_start) * local_frac)
                                    store.job.update(
                                        stage='clean',
                                        phase='clean',
                                        phaseLabel=label,
                                        itemCurrent=cur,
                                        itemTotal=tot,
                                        itemUnit='bubble',
                                        pageCurrent=page_number + 1,
                                        pageTotal=len(ids),
                                        engineLabel=clean_engine_label,
                                        message=f'Page {page_number+1}/{len(ids)} · {label} ({cur}/{tot})',
                                        progress=min(0.99, prog),
                                    )
                            summary=clean_page(m,lambda:check(job,page_id), method=clean_method_resolved, on_progress=on_clean_progress)
                            cleaned+=len(summary['cleanedIds']);skipped+=len(summary['skipped']);already+=len(summary['alreadyProcessedIds'])
                            page_results.append(dict(pageId=page_id,cleaned=len(summary['cleanedIds']),skipped=len(summary['skipped']),alreadyProcessed=len(summary['alreadyProcessedIds'])))
                            if summary.get('failure'):record_failure(page_id,RuntimeError(summary['failure']))
                        processed+=1
                except (m.OCRCancelled,m.DetectionCancelled):raise
                except Exception as error:record_failure(page_id,error)
                with store.lock:
                    if chapter:chapter.flush(store)
            with store.lock:
                check(job)
                if chapter:chapter.flush(store);chapter.activate(store,original);m.clear_render_cache()
                failed=bool(failures and not (processed if text_only else detected or reused))
                status='failed' if failed else 'done'
                if failed:store.job['error']=('Scan could not locate text: ' if text_only else 'Scan could not detect bubbles: ')+failures[0]['error']
                try:
                    (m.CACHE/'last-scan-result.json').write_text(json.dumps(dict(jobId=job,status=status,detectedPages=detected,reusedPages=reused,recognizedRegions=recognized,cachedRegions=cached,errorCount=len(failures),processedPages=processed,cleanedRegions=cleaned,skippedRegions=skipped,alreadyProcessedRegions=already)),encoding='utf-8')
                except OSError:pass
                if status=='done' and (cleaned or detected):
                    from backend.chapter_routes import autosave_linked_yui
                    autosave_linked_yui(m)
                store.job.update(status=status,stage='done',editingAllowed=False,progress=1,result=dict(detectedPages=detected,reusedPages=reused,recognizedRegions=recognized,cachedRegions=cached,failures=failures,processedPages=processed,attemptedPages=len(ids),cleanedRegions=cleaned,skippedRegions=skipped,alreadyProcessedRegions=already,pages=page_results,translationStatus='unavailable' if payload.automatic_clean else None,outputMode=output_mode))
                if text_only:
                    store.job['result']['textRegionsDetected'] = text_regions
        except (m.OCRCancelled,m.DetectionCancelled):
            with store.lock:
                try:
                    if chapter and getattr(store,'chapter',None) is chapter:
                        chapter.flush(store);chapter.activate(store,original);m.clear_render_cache()
                except Exception:
                    pass
                if store.job and store.job['id']==job:store.job.update(status='cancelled',editingAllowed=False,progress=1,result=dict(failures=failures,processedPages=processed,cleanedRegions=cleaned,skippedRegions=skipped))
        except Exception as error:
            with store.lock:
                if store.job and store.job['id']==job:store.job.update(status='failed',editingAllowed=False,progress=1,error=str(error).splitlines()[0][:300])

    def start(payload, request, output_mode, *, text_only=False):
        m.require_auth(request.headers.get('authorization'))
        if payload.provider not in {m.SHIMA,m.OPENCV} or payload.device not in {'auto','cpu','cuda:0'}:raise HTTPException(422,'Invalid detector or device.')
        with store.lock:
            m.check_idle();doc=store.require();chapter=getattr(store,'chapter',None);original=doc.region_graph.page_id
            ids=payload.ids or [original]
            allowed=[p['id'] for p in chapter.pages] if chapter else [original]
            if len(set(ids))!=len(ids) or any(i not in allowed for i in ids):raise HTTPException(422,'Invalid pages.')
            job=uuid4().hex;store.cancel.clear()
            kind='detect-text' if text_only else 'detect-bubbles' if payload.detect_only else 'process' if output_mode else 'scan-detect'
            store.job=dict(
                id=job,
                type=kind,
                status='running',
                stage='detect',
                phase='detect',
                phaseLabel='Initializing pipeline',
                pageCurrent=1,
                pageTotal=len(ids),
                itemCurrent=0,
                itemTotal=0,
                itemUnit='region' if text_only else 'bubble',
                engineLabel='Ogkalu Text' if text_only else ('YOLO Shima' if payload.provider == m.SHIMA else 'OpenCV'),
                startedAt=int(time.time() * 1000),
                editingAllowed=False,
                progress=0,
                cancelRequested=False,
            )
            threading.Thread(target=run,args=(job,payload,ids,chapter,original,output_mode,text_only),daemon=True).start()
            return store.job

    @m.app.post('/v1/scan-detect')
    def scan(payload: ScanRequest,request: Request):
        return start(payload, request, 'clean' if payload.automatic_clean and not payload.detect_only else None)

    @m.app.post('/v1/process')
    def process(payload: ScanRequest,request: Request):
        return start(payload.model_copy(update={'automatic_clean': payload.output_mode == 'clean', 'detect_only': False}), request, payload.output_mode)

    @m.app.post('/v1/detect-text')
    def detect_text(payload: ScanRequest, request: Request):
        return start(payload, request, None, text_only=True)
