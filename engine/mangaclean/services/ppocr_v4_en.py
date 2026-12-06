"""PP-OCRv4 English (det + rec) local ONNX Runtime inference without external pip dependencies."""
from __future__ import annotations

import math
from pathlib import Path
from threading import RLock
import time

import cv2
import numpy as np
import onnxruntime as ort


DET_MODEL_NAME = 'ch_PP-OCRv4_det_infer.onnx'
REC_MODEL_NAME = 'en_PP-OCRv4_rec_infer.onnx'
DICT_FILE_NAME = 'en_dict.txt'

_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 1, 3)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 1, 3)

_session_lock = RLock()
_cached_engine: dict[str, object] = {}


def close_ppocr_v4_en() -> None:
    with _session_lock:
        _cached_engine.clear()


def _load_vocab(dict_path: Path, num_classes: int) -> list[str]:
    # PaddleOCR CTC convention: index 0 = blank, 1..N = dict lines, optional trailing space
    raw_lines = dict_path.read_text(encoding='utf-8').splitlines()
    chars = [''] + raw_lines
    while len(chars) < num_classes:
        chars.append(' ')
    return chars


def _get_sessions(model_dir: Path):
    det_path = model_dir / DET_MODEL_NAME
    rec_path = model_dir / REC_MODEL_NAME
    dict_path = model_dir / DICT_FILE_NAME
    if not (det_path.is_file() and rec_path.is_file() and dict_path.is_file()):
        raise FileNotFoundError(f'PP-OCRv4 English ONNX model files missing in {model_dir}')

    cache_key = str(model_dir.resolve())
    with _session_lock:
        if _cached_engine.get('key') == cache_key:
            return _cached_engine['det'], _cached_engine['rec'], _cached_engine['vocab']
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        det_sess = ort.InferenceSession(str(det_path), sess_options=opts, providers=['CPUExecutionProvider'])
        rec_sess = ort.InferenceSession(str(rec_path), sess_options=opts, providers=['CPUExecutionProvider'])
        out_shape = rec_sess.get_outputs()[0].shape
        num_classes = int(out_shape[-1]) if isinstance(out_shape[-1], int) else 97
        vocab = _load_vocab(dict_path, num_classes)
        _cached_engine.clear()
        _cached_engine.update(key=cache_key, det=det_sess, rec=rec_sess, vocab=vocab)
        return det_sess, rec_sess, vocab


def _order_quad_points(pts: np.ndarray) -> np.ndarray:
    """Order 4 points clockwise: top-left, top-right, bottom-right, bottom-left."""
    rect = np.zeros((4, 2), dtype=np.float32)
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def _detect_text_boxes(
    det_sess: ort.InferenceSession,
    bgr: np.ndarray,
    *,
    limit_side_len: int = 960,
    thresh: float = 0.30,
    box_thresh: float = 0.50,
    unclip_ratio: float = 1.60,
) -> list[np.ndarray]:
    src_h, src_w = bgr.shape[:2]
    max_side = max(src_h, src_w)
    ratio = 1.0
    if max_side > limit_side_len:
        ratio = limit_side_len / float(max_side)
    resize_h = max(32, int(round(src_h * ratio / 32.0)) * 32)
    resize_w = max(32, int(round(src_w * ratio / 32.0)) * 32)

    resized = cv2.resize(bgr, (resize_w, resize_h), interpolation=cv2.INTER_LINEAR)
    inp = resized.astype(np.float32) / 255.0
    inp = (inp - _IMAGENET_MEAN) / _IMAGENET_STD
    inp = np.transpose(inp, (2, 0, 1))[None, :, :, :]

    input_name = det_sess.get_inputs()[0].name
    prob_map = det_sess.run(None, {input_name: inp})[0][0, 0]
    bitmap = (prob_map > thresh).astype(np.uint8)
    contours, _ = cv2.findContours(bitmap, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)

    scale_x = src_w / float(resize_w)
    scale_y = src_h / float(resize_h)
    boxes: list[np.ndarray] = []

    for contour in contours[:200]:
        if len(contour) < 3:
            continue
        rect = cv2.minAreaRect(contour)
        (cx, cy), (rw, rh), angle = rect
        if min(rw, rh) < 2.5:
            continue

        # Fast mean confidence inside contour bounding rect
        x0, y0, bw, bh = cv2.boundingRect(contour)
        x1 = min(resize_w, x0 + bw)
        y1 = min(resize_h, y0 + bh)
        if x1 <= x0 or y1 <= y0:
            continue
        mask = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
        shifted = contour.copy()
        shifted[:, :, 0] -= x0
        shifted[:, :, 1] -= y0
        cv2.fillPoly(mask, [shifted], 1)
        score = float(cv2.mean(prob_map[y0:y1, x0:x1], mask=mask)[0])
        if score < box_thresh:
            continue

        # Analytical oriented-rectangle unclip (no pyclipper/shapely dependency)
        area = rw * rh
        perim = 2.0 * (rw + rh)
        if perim <= 1e-6:
            continue
        distance = area * unclip_ratio / perim
        expanded = ((cx, cy), (rw + 2.0 * distance, rh + 2.0 * distance), angle)
        quad = cv2.boxPoints(expanded).astype(np.float32)
        quad[:, 0] = np.clip(quad[:, 0] * scale_x, 0, src_w - 1)
        quad[:, 1] = np.clip(quad[:, 1] * scale_y, 0, src_h - 1)
        ordered = _order_quad_points(quad)
        w_est = float(np.linalg.norm(ordered[1] - ordered[0]))
        h_est = float(np.linalg.norm(ordered[3] - ordered[0]))
        if w_est < 4.0 or h_est < 4.0:
            continue
        boxes.append(ordered)

    if not boxes:
        return []

    # Sort top-to-bottom, grouping horizontal fragments on the same visual line left-to-right
    boxes.sort(key=lambda b: (float(b[:, 1].mean()), float(b[:, 0].min())))
    heights = [float(np.linalg.norm(b[3] - b[0])) for b in boxes]
    line_tol = max(6.0, float(np.median(heights)) * 0.55)

    lines: list[list[np.ndarray]] = []
    for box in boxes:
        cy = float(box[:, 1].mean())
        if lines and abs(cy - float(np.mean([b[:, 1].mean() for b in lines[-1]]))) <= line_tol:
            lines[-1].append(box)
        else:
            lines.append([box])

    ordered_boxes: list[np.ndarray] = []
    for line in lines:
        line.sort(key=lambda b: float(b[:, 0].min()))
        ordered_boxes.extend(line)
    return ordered_boxes


def _warp_text_box(bgr: np.ndarray, quad: np.ndarray) -> np.ndarray:
    w = max(4, int(round(max(np.linalg.norm(quad[1] - quad[0]), np.linalg.norm(quad[2] - quad[3])))))
    h = max(4, int(round(max(np.linalg.norm(quad[3] - quad[0]), np.linalg.norm(quad[2] - quad[1])))))
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
    mat = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
    crop = cv2.warpPerspective(
        bgr,
        mat,
        (w, h),
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )
    if h / float(max(1, w)) >= 1.8:
        crop = cv2.rotate(crop, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return crop


def _recognize_strip(
    rec_sess: ort.InferenceSession,
    vocab: list[str],
    strip_bgr: np.ndarray,
    *,
    img_h: int = 48,
    max_w: int = 1280,
) -> tuple[str, float]:
    h, w = strip_bgr.shape[:2]
    if h < 2 or w < 2:
        return '', 0.0
    ratio = w / float(h)
    target_w = max(16, min(max_w, int(math.ceil(img_h * ratio))))
    resized = cv2.resize(strip_bgr, (target_w, img_h), interpolation=cv2.INTER_CUBIC if h < img_h else cv2.INTER_AREA)
    inp = resized.astype(np.float32) / 255.0
    inp = (inp - 0.5) / 0.5
    inp = np.transpose(inp, (2, 0, 1))[None, :, :, :]

    input_name = rec_sess.get_inputs()[0].name
    probs = rec_sess.run(None, {input_name: inp})[0][0]  # (T, num_classes)
    indices = np.argmax(probs, axis=1)
    max_probs = np.max(probs, axis=1)

    chars: list[str] = []
    confs: list[float] = []
    prev_idx = -1
    vocab_len = len(vocab)
    for idx, prob in zip(indices, max_probs):
        i = int(idx)
        if i != 0 and i != prev_idx and i < vocab_len:
            chars.append(vocab[i])
            confs.append(float(prob))
        prev_idx = i

    text = ''.join(chars).strip()
    conf = float(np.mean(confs)) if confs else 0.0
    return text, conf


def recognize_ppocr_v4_en(prepared_bgr: np.ndarray, model_dir: Path) -> dict:
    """Run PP-OCRv4 English det + rec on an already preprocessed BGR bubble crop."""
    started = time.monotonic()
    det_sess, rec_sess, vocab = _get_sessions(model_dir)
    boxes = _detect_text_boxes(det_sess, prepared_bgr)

    lines: list[str] = []
    scores: list[float] = []

    if boxes:
        # Group recognized fragments back into visual lines so hyphenation & reading order stay crisp
        heights = [float(np.linalg.norm(b[3] - b[0])) for b in boxes]
        line_tol = max(6.0, float(np.median(heights)) * 0.55)
        current_line_parts: list[str] = []
        current_line_y: float | None = None

        for quad in boxes:
            strip = _warp_text_box(prepared_bgr, quad)
            txt, conf = _recognize_strip(rec_sess, vocab, strip)
            if not txt or conf < 0.30:
                continue
            cy = float(quad[:, 1].mean())
            if current_line_y is not None and abs(cy - current_line_y) <= line_tol:
                current_line_parts.append(txt)
            else:
                if current_line_parts:
                    lines.append(' '.join(current_line_parts))
                current_line_parts = [txt]
                current_line_y = cy
            scores.append(conf)
        if current_line_parts:
            lines.append(' '.join(current_line_parts))
    else:
        # Fallback for tiny single-word or ellipsis crops where DBNet returns no contour
        txt, conf = _recognize_strip(rec_sess, vocab, prepared_bgr)
        if txt and conf >= 0.30:
            lines.append(txt)
            scores.append(conf)

    raw_text = '\n'.join(lines)
    confidence = round(float(np.mean(scores)), 4) if scores else 0.0
    return {
        'text': raw_text,
        'provider': 'ppocr_v4_en',
        'model_id': 'PP-OCRv4-en-onnx',
        'device': 'cpu',
        'confidence': confidence,
        'line_count': len(lines),
        'request_duration_s': time.monotonic() - started,
    }
