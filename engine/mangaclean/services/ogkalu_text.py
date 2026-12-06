"""Local Ogkalu inference for source lettering inside speech bubbles."""
from hashlib import file_digest
from math import ceil, floor, hypot, isfinite
import os
from pathlib import Path
import threading

import cv2
import numpy as np


DETECTOR = 'ogkalu_v4_s_int8'
CONFIDENCE = .175
SFX_CONFIDENCE = .19
MODEL = Path(__file__).resolve().parents[3] / 'resources/models/ogkalu/detector-v4-s_int8.onnx'
MODEL_SHA256 = '5fe9e4f576e49d4e7e8b0e029d6d3cdc252abd4694113e1cae120e62c931ea79'


def _iou(box_a, box_b):
    ax, ay, aw, ah = box_a
    bx, by, bw, bh = box_b
    ix0, iy0 = max(ax, bx), max(ay, by)
    ix1, iy1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    iw, ih = max(0, ix1 - ix0), max(0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _nms_candidates(candidates, iou_threshold=0.55):
    """Deduplicate overlapping detections across label 1 and label 2."""
    ordered = sorted(candidates, key=lambda item: item[2], reverse=True)
    kept = []
    for rect, label, score in ordered:
        rx, ry, rw, rh = rect
        r_area = float(max(1, rw * rh))
        duplicate = False
        for k_rect, k_label, k_score in kept:
            if _iou(rect, k_rect) >= iou_threshold:
                duplicate = True
                break
            # Drop redundant lower-confidence box mostly nested inside a higher-confidence box
            kx, ky, kw, kh = k_rect
            ix0, iy0 = max(rx, kx), max(ry, ky)
            ix1, iy1 = min(rx + rw, kx + kw), min(ry + rh, ky + kh)
            inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
            if inter > 0 and score < 0.45 and (inter / r_area) >= 0.85 and (k_label == label or k_score >= score + 0.10):
                duplicate = True
                break
        if duplicate:
            continue
        kept.append((rect, label, score))
    return kept


def _is_plausible_text_box(image, rect, label, score):
    """Reject clear non-text false positives (artwork outlines, connected fragments, hatching, hollow emotes, margin page numbers)."""
    if label == 1 and score >= 0.72:
        return True
    H, W = image.shape[:2]
    x, y, w, h = rect
    if w < 8 or h < 8:
        return False
    pad = 12
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
    rw, rh = x1 - x0, y1 - y0
    roi = image[y0:y1, x0:x1]
    roi_gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
    rx0, ry0 = x - x0, y - y0
    rx1, ry1 = rx0 + w, ry0 + h
    crop_gray = roi_gray[ry0:ry1, rx0:rx1]
    if crop_gray.size == 0:
        return False

    otsu_val, _ = cv2.threshold(crop_gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    thresh = min(200, max(50, int(otsu_val)))
    ink_roi = cv2.inRange(roi_gray, 0, thresh)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink_roi)
    if count <= 1:
        return False

    keep = np.zeros(count, dtype=np.uint8)
    for k in range(1, count):
        cx, cy, cw, ch, area = map(int, stats[k])
        touches_outer = (cx == 0 or cy == 0 or cx + cw >= rw or cy + ch >= rh)
        outside = max(rx0 - cx, (cx + cw) - rx1, ry0 - cy, (cy + ch) - ry1, 0)
        if touches_outer or outside >= 8 or area > 0.45 * rw * rh:
            continue
        keep[k] = 255

    isolated_roi = keep[labels]
    isolated_crop = isolated_roi[ry0:ry1, rx0:rx1]
    isolated_pixels = int(np.count_nonzero(isolated_crop))
    box_area = float(max(1, w * h))
    bright_bubble = label == 1 and score >= 0.50 and float(np.mean(crop_gray >= 210)) >= 0.65
    min_pixels = 8 if bright_bubble else 12
    min_ratio = 0.006 if bright_bubble else 0.010
    if isolated_pixels < min_pixels or (isolated_pixels / box_area) < min_ratio:
        return False

    n_crop, _, crop_stats, _ = cv2.connectedComponentsWithStats(isolated_crop)
    comps = [crop_stats[k] for k in range(1, n_crop) if int(crop_stats[k][4]) >= 3]
    if not comps:
        return False

    # High-confidence free-text (e.g. wide multi-line English narration/lyrics >= 0.78) with real ink is valid.
    if label == 2 and score >= 0.78:
        return True

    # Reject connected artwork fragments (e.g. guitar/hands, partial eyeglasses) where almost all ink leaks outside the box
    total_ink_crop = int(np.count_nonzero(ink_roi[ry0:ry1, rx0:rx1]))
    iso_frac = float(isolated_pixels) / float(max(1, total_ink_crop))
    if (label == 2 and score < 0.50) and iso_frac < 0.22:
        return False

    # Reject bottom outer-margin page numbers (e.g. '227' in pure white margin below the panel border)
    if label == 2 and score < 0.35 and H >= 400 and (y / float(H)) >= 0.93 and w <= 0.12 * W and h <= 0.05 * H:
        ring = np.zeros((rh, rw), dtype=bool)
        ring[max(0, ry0 - 3):min(rh, ry1 + 3), max(0, rx0 - 3):min(rw, rx1 + 3)] = True
        ring[ry0:ry1, rx0:rx1] = False
        if np.any(ring) and float(np.mean(roi_gray[ring] >= 220)) >= 0.95:
            return False

    # Reject whole illustrated objects (eyeglasses, pencil case, food plate, detailed props)
    # where one large hollow connected line-art outline spans most of the box
    if (label == 2 and score < 0.48) or (label == 1 and score < 0.40):
        lc = max(comps, key=lambda c: int(c[4]))
        lc_w, lc_h, lc_area = int(lc[2]), int(lc[3]), int(lc[4])
        lc_share = float(lc_area) / float(max(1, isolated_pixels))
        lc_cov = float(lc_w * lc_h) / box_area
        lc_fill = float(lc_area) / float(max(1, lc_w * lc_h))
        if (
            (lc_share >= 0.82 and lc_cov >= 0.42 and max(lc_w, lc_h) >= 28 and lc_fill <= 0.48)
            or (len(comps) >= 4 and lc_share >= 0.45 and lc_cov >= 0.50 and max(lc_w, lc_h) >= 48 and lc_fill <= 0.26)
        ):
            return False

    # Reject parallel hatching / blush / fence strips (||||| or /////)
    gx = cv2.Sobel(crop_gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(crop_gray, cv2.CV_32F, 0, 1, ksize=3)
    nb_mask = cv2.dilate(isolated_crop, np.ones((3, 3), np.uint8)) > 0
    if not np.any(nb_mask):
        coherence = 0.0
        gx_ratio = 0.0
    else:
        jxx = float(np.sum(gx[nb_mask] * gx[nb_mask]))
        jyy = float(np.sum(gy[nb_mask] * gy[nb_mask]))
        jxy = float(np.sum(gx[nb_mask] * gy[nb_mask]))
        denom = jxx + jyy + 1e-6
        coherence = float(hypot(jxx - jyy, 2.0 * jxy) / denom)
        gx_ratio = float(jxx / denom)
    if coherence >= 0.62 and w >= 1.35 * h and len(comps) >= 4:
        return False

    # Reject thin vertical blush/hatching lines without killing wide horizontal English sentences
    if score < 0.65 and w >= 1.5 * h and len(comps) >= 6:
        med_cw = float(np.median([int(c[2]) for c in comps]))
        med_ch = float(np.median([int(c[3]) for c in comps]))
        ink_ratio = float(isolated_pixels) / box_area
        med_stroke_ar = med_cw / max(1.0, med_ch)
        if med_cw <= 4.0 and med_stroke_ar <= 0.36 and gx_ratio >= 0.65 and coherence >= 0.45:
            return False
        if w >= 2.2 * h and len(comps) >= 8 and ink_ratio < 0.095 and med_cw <= 4.0 and med_stroke_ar <= 0.38 and coherence >= 0.45:
            return False
        # Low-confidence wide clutter/crowd strips where components are tiny relative to box height
        if score < 0.35 and med_cw <= max(3.5, 0.22 * h) and med_ch <= 0.28 * h and gx_ratio >= 0.60:
            return False

    # Reject single large hollow outline icon (e.g. crown emote)
    if (label == 2 or score < 0.55) and len(comps) == 1:
        _, _, cw, ch, area = comps[0]
        if cw >= 16 and ch >= 14 and (float(area) / float(max(1, cw * ch))) <= 0.30:
            return False

    # Reject hollow symmetric multi-arc emote (e.g. anger vein 💢)
    if (label == 2 or score < 0.60) and 2 <= len(comps) <= 4 and min(w, h) >= 24:
        ar = w / max(1.0, float(h))
        if 0.68 <= ar <= 1.45:
            med_fill = float(np.median([float(c[4]) / float(max(1, int(c[2]) * int(c[3]))) for c in comps]))
            if med_fill <= 0.34:
                return False

    return True


_SESSION_LOCK = threading.Lock()
_SESSION = None
_WARMUP_LOCK = threading.Lock()
_WARMUP_STARTED = False


def _session():
    global _SESSION
    if _SESSION is not None:
        return _SESSION
    with _SESSION_LOCK:
        if _SESSION is not None:
            return _SESSION
        if not MODEL.is_file():
            raise RuntimeError('Ogkalu model missing. Restore the resources/models/ogkalu folder for Text only.')
        with MODEL.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != MODEL_SHA256:
                raise RuntimeError('Ogkalu model checksum mismatch. Restore the verified model for Text only.')
        try:
            import onnxruntime as ort
        except ImportError as error:
            raise RuntimeError('Ogkalu runtime is unavailable. Install the Text only runtime dependencies.') from error
        options = ort.SessionOptions()
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        options.intra_op_num_threads = min(8, max(4, (os.cpu_count() or 4) // 2))
        options.inter_op_num_threads = 1
        options.add_session_config_entry('session.intra_op.allow_spinning', '1')
        _SESSION = ort.InferenceSession(str(MODEL), options, providers=['CPUExecutionProvider'])
        return _SESSION


def warmup_ogkalu_async() -> bool:
    """Start non-blocking background initialization and warmup pass of Ogkalu ONNX."""
    global _WARMUP_STARTED
    if _SESSION is not None or not MODEL.is_file():
        return False
    with _WARMUP_LOCK:
        if _WARMUP_STARTED or _SESSION is not None:
            return False
        _WARMUP_STARTED = True

    def _warm():
        try:
            session = _session()
            dummy = np.zeros((1, 3, 640, 640), dtype=np.float32)
            sizes = np.array([[640, 640]], dtype=np.int64)
            session.run(None, {'images': dummy, 'orig_target_sizes': sizes})
        except Exception:
            pass

    threading.Thread(target=_warm, daemon=True, name='ogkalu-warmup').start()
    return True


def _run_tile(session, tile_bgr, allowed_labels, y_offset=0):
    th, tw = tile_bgr.shape[:2]
    if tile_bgr.ndim == 2:
        rgb = cv2.cvtColor(tile_bgr, cv2.COLOR_GRAY2RGB)
    elif tile_bgr.shape[2] == 4:
        rgb = cv2.cvtColor(tile_bgr, cv2.COLOR_BGRA2RGB)
    else:
        rgb = cv2.cvtColor(tile_bgr, cv2.COLOR_BGR2RGB)
    interp = cv2.INTER_AREA if (th > 640 or tw > 640) else cv2.INTER_CUBIC
    resized = cv2.resize(rgb, (640, 640), interpolation=interp)
    tensor = resized.astype(np.float32).transpose(2, 0, 1)[None] / 255.0
    labels, boxes, scores = session.run(None, {
        'images': tensor, 'orig_target_sizes': np.array([[tw, th]], dtype=np.int64),
    })
    candidates = []
    for label, box, score in zip(labels[0], boxes[0], scores[0]):
        min_thresh = SFX_CONFIDENCE if label == 2 else CONFIDENCE
        if label not in allowed_labels or not isfinite(score) or score < min_thresh or not np.isfinite(box).all():
            continue
        x1, y1, x2, y2 = box
        left, top = max(0, floor(x1)), max(0, floor(y1))
        right, bottom = min(tw, ceil(x2)), min(th, ceil(y2))
        if left < right and top < bottom:
            rect = (left, top + y_offset, right - left, bottom - top)
            candidates.append((rect, int(label), float(score)))
    return candidates


def detect_text_bubbles(image, include_free_text=True):
    """Return scored text boxes in native page coordinates."""
    session = _session()
    height, width = image.shape[:2]
    allowed_labels = (1, 2) if include_free_text else (1,)
    if height > int(width * 1.85) and height >= 1400:
        tile_h = min(height, max(800, int(width * 1.4)))
        stride = max(1, int(tile_h * 0.8))
        y_starts = list(range(0, max(1, height - tile_h + 1), stride))
        if not y_starts or y_starts[-1] + tile_h < height:
            y_starts.append(max(0, height - tile_h))
        raw_candidates = []
        for y0 in y_starts:
            raw_candidates.extend(_run_tile(session, image[y0:min(height, y0 + tile_h), :], allowed_labels, y_offset=y0))
    else:
        raw_candidates = _run_tile(session, image, allowed_labels, y_offset=0)
    deduped = _nms_candidates(raw_candidates, iou_threshold=0.55)
    return [
        (rect, score)
        for rect, label, score in deduped
        if _is_plausible_text_box(image, rect, label, score)
    ]
