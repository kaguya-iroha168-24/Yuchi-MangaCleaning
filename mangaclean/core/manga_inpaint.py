"""Combined Manga SFX Inpainting: Local Structure/Screentone/LaMa + Optional Gemini AI Lineart."""
from __future__ import annotations

import base64
import http.client
import json
from pathlib import Path
import threading

import cv2
import numpy as np

from .inpainting import inpaint
from .mask_processor import validate_image, validate_mask
from .text_cleaning import AUTO, CleanResult, TELEA, _background_samples, restore_text

_LAMA_SESSION_LOCK = threading.Lock()
_LAMA_SESSION = None
_LAMA_SESSION_PATH: str | None = None

_GEMINI_IMAGE_MODELS = (
    'gemini-2.5-flash-image',
    'gemini-3.1-flash-image',
    'gemini-3.1-flash-lite-image',
    'gemini-3-pro-image',
    'gemini-2.5-flash-image-preview',
    'gemini-2.0-flash-exp-image-generation',
    'gemini-2.0-flash-preview-image-generation',
)


def _find_lama_onnx_path() -> Path | None:
    root = Path(__file__).resolve().parents[2]
    candidates = [
        root / 'models' / 'lama' / 'lama_fp32.onnx',
        root / 'models' / 'lama' / 'anime-lama.onnx',
        root / 'models' / 'lama.onnx',
        Path(r'E:\BagassZx\Models\lama_fp32.onnx'),
        Path(r'E:\BagassZx\Models\anime-lama.onnx'),
    ]
    for folder in (root / 'models', Path(r'E:\BagassZx\Models')):
        if folder.is_dir():
            for match in folder.glob('*lama*.onnx'):
                candidates.append(match)
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _try_local_lama_onnx(image: np.ndarray, mask: np.ndarray) -> np.ndarray | None:
    model_path = _find_lama_onnx_path()
    if model_path is None:
        return None
    global _LAMA_SESSION, _LAMA_SESSION_PATH
    try:
        import onnxruntime as ort
        with _LAMA_SESSION_LOCK:
            if _LAMA_SESSION is None or _LAMA_SESSION_PATH != str(model_path):
                _LAMA_SESSION = ort.InferenceSession(str(model_path), providers=['CPUExecutionProvider'])
                _LAMA_SESSION_PATH = str(model_path)
            session = _LAMA_SESSION
        h, w = image.shape[:2]
        target = 512
        mask_bin = ((mask > 0).astype(np.uint8)) * 255
        scale = min(1.0, target / max(h, w))
        work_img = cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA) if scale < 1 else image
        work_mask = cv2.resize(mask_bin, (work_img.shape[1], work_img.shape[0]), interpolation=cv2.INTER_NEAREST) if scale < 1 else mask_bin
        wh, ww = work_img.shape[:2]
        pad_t = (target - wh) // 2
        pad_b = target - wh - pad_t
        pad_l = (target - ww) // 2
        pad_r = target - ww - pad_l
        img_pad = np.pad(work_img, ((pad_t, pad_b), (pad_l, pad_r), (0, 0)), mode='edge') if work_img.ndim == 3 else np.pad(work_img, ((pad_t, pad_b), (pad_l, pad_r)), mode='edge')
        msk_pad = np.pad(work_mask, ((pad_t, pad_b), (pad_l, pad_r)), mode='constant', constant_values=0)
        bgr_pad = cv2.cvtColor(img_pad, cv2.COLOR_GRAY2BGR) if img_pad.ndim == 2 else img_pad
        rgb = cv2.cvtColor(bgr_pad, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        img_t = np.transpose(rgb, (2, 0, 1))[None, ...]
        msk_t = (msk_pad > 0).astype(np.float32)[None, None, ...]
        img_t = img_t * (1.0 - msk_t)
        inputs = {session.get_inputs()[0].name: img_t, session.get_inputs()[1].name: msk_t}
        out_t = session.run(None, inputs)[0][0]
        out_rgb = np.transpose(out_t, (1, 2, 0))
        if float(out_rgb.max()) <= 1.5:
            out_rgb = out_rgb * 255.0
        out_rgb = np.clip(out_rgb, 0, 255).astype(np.uint8)
        out_bgr = cv2.cvtColor(out_rgb[pad_t:pad_t + wh, pad_l:pad_l + ww], cv2.COLOR_RGB2BGR)
        if image.ndim == 2:
            out_bgr = cv2.cvtColor(out_bgr, cv2.COLOR_BGR2GRAY)
        if scale < 1:
            out_bgr = cv2.resize(out_bgr, (w, h), interpolation=cv2.INTER_CUBIC)
        res = image.copy()
        res[mask_bin > 0] = out_bgr[mask_bin > 0]
        return res
    except Exception:
        return None


def _detect_panel_bridges(gray: np.ndarray, mask_bin: np.ndarray) -> tuple[list[tuple[int, int, int, int, int]], np.ndarray]:
    """Detect horizontal & vertical panel divider lines crossing mask and partition compartments."""
    h, w = gray.shape
    comp = np.zeros((h, w), np.int32)
    bridges: list[tuple[int, int, int, int, int]] = []  # (x0, y0, x1, y1, thickness)
    dark = (gray < 95) & (mask_bin == 0)

    ys, xs = np.where(mask_bin > 0)
    if len(ys) == 0:
        return bridges, comp
    my0, my1 = int(ys.min()), int(ys.max())
    mx0, mx1 = int(xs.min()), int(xs.max())

    # Scan horizontal divider lines intersecting masked band
    row_hits: list[int] = []
    for y in range(max(1, my0), min(h - 1, my1 + 1)):
        m_cols = np.where(mask_bin[y] > 0)[0]
        if len(m_cols) == 0:
            continue
        lx1 = int(m_cols[0])
        rx0 = int(m_cols[-1]) + 1
        left_band = dark[max(0, y - 1):min(h, y + 2), max(0, lx1 - 14):lx1]
        right_band = dark[max(0, y - 1):min(h, y + 2), rx0:min(w, rx0 + 14)]
        if left_band.size >= 12 and right_band.size >= 12:
            if np.mean(np.any(left_band, axis=0)) >= 0.72 and np.mean(np.any(right_band, axis=0)) >= 0.72:
                row_hits.append(y)

    # Group contiguous row hits into distinct horizontal dividers
    if row_hits:
        groups: list[list[int]] = [[row_hits[0]]]
        for r in row_hits[1:]:
            if r <= groups[-1][-1] + 2:
                groups[-1].append(r)
            else:
                groups.append([r])
        for grp in groups:
            yc = int(round(sum(grp) / len(grp)))
            thick = max(2, min(6, len(grp)))
            m_cols = np.where(np.any(mask_bin[max(0, yc - 2):min(h, yc + 3)] > 0, axis=0))[0]
            if len(m_cols) > 0:
                bridges.append((max(0, int(m_cols[0]) - 1), yc, min(w - 1, int(m_cols[-1]) + 1), yc, thick))
                comp[yc:, :] += 1

    # Scan vertical divider lines intersecting masked band
    col_hits: list[int] = []
    for x in range(max(1, mx0), min(w - 1, mx1 + 1)):
        m_rows = np.where(mask_bin[:, x] > 0)[0]
        if len(m_rows) == 0:
            continue
        ty1 = int(m_rows[0])
        by0 = int(m_rows[-1]) + 1
        top_band = dark[max(0, ty1 - 14):ty1, max(0, x - 1):min(w, x + 2)]
        bot_band = dark[by0:min(h, by0 + 14), max(0, x - 1):min(w, x + 2)]
        if top_band.size >= 12 and bot_band.size >= 12:
            if np.mean(np.any(top_band, axis=1)) >= 0.72 and np.mean(np.any(bot_band, axis=1)) >= 0.72:
                col_hits.append(x)

    if col_hits:
        vgroups: list[list[int]] = [[col_hits[0]]]
        for c in col_hits[1:]:
            if c <= vgroups[-1][-1] + 2:
                vgroups[-1].append(c)
            else:
                vgroups.append([c])
        for grp in vgroups:
            xc = int(round(sum(grp) / len(grp)))
            thick = max(2, min(6, len(grp)))
            m_rows = np.where(np.any(mask_bin[:, max(0, xc - 2):min(w, xc + 3)] > 0, axis=1))[0]
            if len(m_rows) > 0:
                bridges.append((xc, max(0, int(m_rows[0]) - 1), xc, min(h - 1, int(m_rows[-1]) + 1), thick))
                comp[:, xc:] += 4

    return bridges, comp


def _directional_line_fill(
    image: np.ndarray,
    mask_bin: np.ndarray,
    gray: np.ndarray,
    comp: np.ndarray,
    seed: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Continue periodic vertical speed-lines (|||) and horizontal hatching coherently across mask."""
    h, w = gray.shape
    out = seed.copy()
    filled_mask = np.zeros((h, w), np.uint8)

    gx = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3))
    gy = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))

    # Vertical continuation per column within same compartment
    ys, xs = np.where(mask_bin > 0)
    if len(ys) == 0:
        return out, filled_mask

    for x in range(int(xs.min()), int(xs.max()) + 1):
        col_mask = np.where(mask_bin[:, x] > 0)[0]
        if len(col_mask) == 0:
            continue
        # Process contiguous vertical mask segments along column x
        splits = np.where(np.diff(col_mask) > 1)[0] + 1
        for seg in np.split(col_mask, splits):
            y0, y1 = int(seg[0]), int(seg[-1])
            cid_top = int(comp[max(0, y0 - 1), x])
            cid_bot = int(comp[min(h - 1, y1 + 1), x])
            t0 = max(0, y0 - 24)
            b1 = min(h, y1 + 25)
            above = [r for r in range(t0, y0) if mask_bin[r, x] == 0 and int(comp[r, x]) == cid_top]
            below = [r for r in range(y1 + 1, b1) if mask_bin[r, x] == 0 and int(comp[r, x]) == cid_bot]
            x_win0, x_win1 = max(0, x - 6), min(w, x + 7)
            ring_mask = (mask_bin[t0:b1, x_win0:x_win1] == 0)
            if np.any(ring_mask):
                vgx = float(np.mean(gx[t0:b1, x_win0:x_win1][ring_mask]))
                vgy = float(np.mean(gy[t0:b1, x_win0:x_win1][ring_mask]))
                is_vert = vgx > max(12.0, vgy * 1.45)
            else:
                is_vert = False
            if not is_vert:
                continue
            for r in seg:
                rcid = int(comp[r, x])
                same_above = [a for a in above if int(comp[a, x]) == rcid]
                same_below = [b for b in below if int(comp[b, x]) == rcid]
                if same_above and same_below:
                    top_ring = (mask_bin[max(0, y0 - 16):y0, x_win0:x_win1] == 0)
                    bot_ring = (mask_bin[y1 + 1:min(h, y1 + 17), x_win0:x_win1] == 0)
                    top_ok = np.any(top_ring) and float(np.mean(gx[max(0, y0 - 16):y0, x_win0:x_win1][top_ring])) > 10.0
                    bot_ok = np.any(bot_ring) and float(np.mean(gx[y1 + 1:min(h, y1 + 17), x_win0:x_win1][bot_ring])) > 10.0
                    if not (top_ok and bot_ok):
                        continue
                    ya = same_above[-1 - ((r - y0) % min(6, len(same_above)))]
                    yb = same_below[(y1 - r) % min(6, len(same_below))]
                    wa = 1.0 / max(1, abs(r - ya))
                    wb = 1.0 / max(1, abs(yb - r))
                    pix = (image[ya, x].astype(np.float32) * wa + image[yb, x].astype(np.float32) * wb) / (wa + wb)
                    out[r, x] = np.clip(pix, 0, 255).astype(np.uint8)
                    filled_mask[r, x] = 255

    # Horizontal continuation on remaining un-filled mask pixels
    rem_ys, rem_xs = np.where((mask_bin > 0) & (filled_mask == 0))
    for y in (np.unique(rem_ys) if len(rem_ys) else ()):
        row_mask = np.where((mask_bin[y] > 0) & (filled_mask[y] == 0))[0]
        if len(row_mask) == 0:
            continue
        splits = np.where(np.diff(row_mask) > 1)[0] + 1
        for seg in np.split(row_mask, splits):
            x0, x1 = int(seg[0]), int(seg[-1])
            y_win0, y_win1 = max(0, y - 6), min(h, y + 7)
            l0, r1 = max(0, x0 - 24), min(w, x1 + 25)
            ring_mask = (mask_bin[y_win0:y_win1, l0:r1] == 0)
            if not np.any(ring_mask):
                continue
            vgx = float(np.mean(gx[y_win0:y_win1, l0:r1][ring_mask]))
            vgy = float(np.mean(gy[y_win0:y_win1, l0:r1][ring_mask]))
            if vgy <= max(12.0, vgx * 1.45):
                continue
            for c in seg:
                rcid = int(comp[y, c])
                left_c = [a for a in range(l0, x0) if mask_bin[y, a] == 0 and int(comp[y, a]) == rcid]
                right_c = [b for b in range(x1 + 1, r1) if mask_bin[y, b] == 0 and int(comp[y, b]) == rcid]
                if left_c and right_c:
                    xa = left_c[-1 - ((c - x0) % min(6, len(left_c)))]
                    xb = right_c[(x1 - c) % min(6, len(right_c))]
                    wa = 1.0 / max(1, abs(c - xa))
                    wb = 1.0 / max(1, abs(xb - c))
                    pix = (image[y, xa].astype(np.float32) * wa + image[y, xb].astype(np.float32) * wb) / (wa + wb)
                    out[y, c] = np.clip(pix, 0, 255).astype(np.uint8)
                    filled_mask[y, c] = 255
                elif left_c:
                    out[y, c] = image[y, left_c[-1 - ((c - x0) % min(8, len(left_c)))]]
                    filled_mask[y, c] = 255
                elif right_c:
                    out[y, c] = image[y, right_c[(x1 - c) % min(8, len(right_c))]]
                    filled_mask[y, c] = 255

    return out, filled_mask


def _shift_fill_patch(image: np.ndarray, mask_bin: np.ndarray, comp: np.ndarray, seed: np.ndarray) -> np.ndarray:
    """Fast vectorized neighborhood-matched texture transfer for screentone & halftone shading."""
    h, w = image.shape[:2]
    out = seed.copy()
    gray_seed = cv2.cvtColor(seed, cv2.COLOR_BGR2GRAY).astype(np.float32)
    guard_ring = cv2.dilate(mask_bin, np.ones((13, 13), np.uint8)) > 0
    valid_src = ~guard_ring
    if not np.any(valid_src):
        valid_src = (mask_bin == 0)

    offsets = []
    for rad in (6, 10, 15, 22, 30):
        for dy, dx in (
            (-rad, 0), (rad, 0), (0, -rad), (0, rad),
            (-rad, -rad), (-rad, rad), (rad, -rad), (rad, rad),
        ):
            offsets.append((dy, dx))

    best_err = np.full((h, w), np.float32(1e12), dtype=np.float32)
    best_img = seed.copy()

    M_src = valid_src.astype(np.float32)
    for dy, dx in offsets:
        M = np.float32([[1, 0, dx], [0, 1, dy]])
        src_shifted = cv2.warpAffine(image, M, (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT)
        gray_shifted = cv2.warpAffine(gray_seed, M, (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT)
        valid_shifted = cv2.warpAffine(M_src, M, (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT) > 0.5
        comp_shifted = cv2.warpAffine(comp.astype(np.float32), M, (w, h), flags=cv2.INTER_NEAREST, borderValue=-1)

        same_comp = valid_shifted & (comp_shifted.astype(np.int32) == comp)
        diff = np.abs(gray_seed - gray_shifted)
        # Measure patch consistency over unmasked neighbors (zero weight inside invalid shifted sources)
        weight = (valid_shifted & (comp_shifted.astype(np.int32) == comp)).astype(np.float32) + 1e-4
        wsum = cv2.boxFilter(weight, cv2.CV_32F, (7, 7), normalize=False)
        err = cv2.boxFilter(diff * weight, cv2.CV_32F, (7, 7), normalize=False) / np.maximum(wsum, 1.0)
        better = same_comp & (mask_bin > 0) & (err < best_err)
        best_err[better] = err[better]
        best_img[better] = src_shifted[better]

    chosen = (best_err < 1e11) & (mask_bin > 0)
    out[chosen] = best_img[chosen]
    return out


def inpaint_manga_local(image: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, str]:
    """Local high-fidelity manga inpainting: white fast-path, panel bridge, speed-line continuation & patch synthesis."""
    validate_image(image)
    validate_mask(mask, image.shape)
    mask_bin = (mask > 0).astype(np.uint8) * 255
    if not np.any(mask_bin):
        return image.copy(), 'White Bubble Clean'

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    vicinity = (cv2.dilate(mask_bin, np.ones((19, 19), np.uint8)) > 0) & (mask_bin == 0)
    ring_gray = gray[vicinity]
    if (
        ring_gray.size >= 24
        and float(np.median(ring_gray)) >= 232.0
        and float(np.percentile(ring_gray, 95) - np.percentile(ring_gray, 5)) <= 18.0
        and float(np.min(ring_gray)) >= 140.0
    ):
        samples, uniform = _background_samples(image, mask_bin, None)
        if uniform and len(samples) > 0:
            bg = np.array([255, 255, 255], dtype=np.uint8) if float(np.median(samples)) >= 238 else np.median(samples, axis=0).astype(np.uint8)
            out = image.copy()
            out[mask_bin > 0] = bg
            return out, 'White Bubble Clean'

    bridges, comp = _detect_panel_bridges(gray, mask_bin)
    seed = inpaint(image, mask_bin, 2.5, cv2.INPAINT_TELEA)
    dir_filled, dir_mask = _directional_line_fill(image, mask_bin, gray, comp, seed)

    # Patch synthesis only on remaining non-directional textured pixels
    rem_mask = ((mask_bin > 0) & (dir_mask == 0)).astype(np.uint8) * 255
    if np.any(rem_mask) and float(np.std(ring_gray)) > 10.0:
        patched = _shift_fill_patch(image, rem_mask, comp, dir_filled)
        dir_filled = patched

    # Paint bridged panel border dividers sharply across mask
    for x0, y0, x1, y1, thick in bridges:
        color = (12, 12, 12) if image.ndim == 3 else 12
        cv2.line(dir_filled, (x0, y0), (x1, y1), color, thickness=thick, lineType=cv2.LINE_AA)

    # Feather strictly inside mask_bin so outside pixels remain 100% unmodified
    edge_soft = cv2.GaussianBlur(dir_filled, (3, 3), 0.7)
    eroded = cv2.erode(mask_bin, np.ones((3, 3), np.uint8))
    seam = (mask_bin > 0) & (eroded == 0)
    result = image.copy()
    result[mask_bin > 0] = dir_filled[mask_bin > 0]
    result[seam] = np.clip(0.65 * dir_filled[seam].astype(np.float32) + 0.35 * edge_soft[seam].astype(np.float32), 0, 255).astype(np.uint8)
    result[mask_bin == 0] = image[mask_bin == 0]
    return result, 'Manga Structure & Screentone'


def _try_gemini_ai_inpaint(image: np.ndarray, mask: np.ndarray, local_draft: np.ndarray) -> tuple[np.ndarray | None, str]:
    try:
        from backend.translation import GOOGLE_HOST, _load_persisted_config
        cfg = _load_persisted_config()
    except Exception:
        return None, 'Konfigurasi AI belum terbaca — memakai mesin lokal.'
    if str(cfg.get('providerName') or 'gemini') != 'gemini':
        return None, 'Provider aktif bukan Gemini — memakai mesin lokal.'
    key = str(cfg.get('key') or '').strip()
    if len(key) < 16:
        return None, 'API Key Gemini belum diisi di Settings (⚙) — memakai Local LaMa ONNX.'

    h, w = image.shape[:2]
    scale = min(1.0, 768.0 / max(h, w))
    if scale < 1.0:
        sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
        src_send = cv2.resize(image, (sw, sh), interpolation=cv2.INTER_AREA)
        draft_send = cv2.resize(local_draft, (sw, sh), interpolation=cv2.INTER_AREA)
        msk_send = cv2.resize(mask, (sw, sh), interpolation=cv2.INTER_NEAREST)
    else:
        src_send, draft_send, msk_send = image, local_draft, mask

    guide = src_send.copy()
    tint = np.array([247, 85, 168], dtype=np.float32)
    m_idx = msk_send > 0
    guide[m_idx] = np.clip(0.45 * guide[m_idx].astype(np.float32) + 0.55 * tint, 0, 255).astype(np.uint8)

    ok1, enc_src = cv2.imencode('.png', src_send)
    ok2, enc_guide = cv2.imencode('.png', guide)
    ok3, enc_draft = cv2.imencode('.png', draft_send)
    if not (ok1 and ok2 and ok3):
        return None, 'Gagal menyiapkan gambar untuk Gemini — memakai mesin lokal.'

    prompt = (
        'In the first manga crop, erase ONLY the SFX/text inside the purple mask (second image), using the third image as rough background reference. '
        'Reconstruct occluded manga lineart (eyebrows, eyes, hair, clothing, panel borders), vertical speed-lines, and monochrome halftone screentone cleanly. '
        'Do not add text or alter unmasked areas. Return ONLY the restored crop image.'
    )
    body = {
        'contents': [{'parts': [
            {'text': prompt},
            {'inlineData': {'mimeType': 'image/png', 'data': base64.b64encode(enc_src).decode('ascii')}},
            {'inlineData': {'mimeType': 'image/png', 'data': base64.b64encode(enc_guide).decode('ascii')}},
            {'inlineData': {'mimeType': 'image/png', 'data': base64.b64encode(enc_draft).decode('ascii')}},
        ]}],
        'generationConfig': {'responseModalities': ['TEXT', 'IMAGE']},
    }

    available_img = [
        str(m) for m in (cfg.get('availableModels') or ())
        if isinstance(m, str) and 'image' in m.lower()
    ]
    model_candidates = list(dict.fromkeys([*available_img, *_GEMINI_IMAGE_MODELS]))
    last_status = 'offline/timeout'
    for model_name in model_candidates:
        client = http.client.HTTPSConnection(GOOGLE_HOST, timeout=22)
        try:
            client.request(
                'POST',
                f'/v1beta/models/{model_name}:generateContent',
                json.dumps(body, separators=(',', ':')).encode('utf-8'),
                {'Content-Type': 'application/json', 'x-goog-api-key': key},
            )
            resp = client.getresponse()
            raw = resp.read(8_000_000)
            if resp.status != 200:
                last_status = f'HTTP {resp.status}'
                continue
            parsed = json.loads(raw)
            for cand in parsed.get('candidates') or ():
                for part in (cand.get('content') or {}).get('parts') or ():
                    inline = part.get('inlineData')
                    if isinstance(inline, dict) and inline.get('data'):
                        img_bytes = base64.b64decode(inline['data'])
                        decoded = cv2.imdecode(np.frombuffer(img_bytes, np.uint8), cv2.IMREAD_COLOR)
                        if decoded is None:
                            continue
                        if decoded.shape[:2] != (h, w):
                            decoded = cv2.resize(decoded, (w, h), interpolation=cv2.INTER_CUBIC)
                        if image.ndim == 2:
                            decoded = cv2.cvtColor(decoded, cv2.COLOR_BGR2GRAY)
                        elif float(np.mean(np.abs(image.astype(np.int16) - image[:, :, :1].astype(np.int16)))) < 4.0:
                            g_ai = cv2.cvtColor(decoded, cv2.COLOR_BGR2GRAY)
                            decoded = cv2.cvtColor(g_ai, cv2.COLOR_GRAY2BGR)
                        res = image.copy()
                        res[mask > 0] = decoded[mask > 0]
                        res[mask == 0] = image[mask == 0]
                        return res, f'Direkonstruksi oleh Gemini AI ({model_name}).'
            last_status = 'no image returned'
        except Exception:
            last_status = 'timeout/network'
            continue
        finally:
            client.close()
    return None, f'Model Gemini Image belum tersedia di API key ini ({last_status}) — memakai Local LaMa ONNX.'


def restore_manga_roi(
    image: np.ndarray,
    mask: np.ndarray,
    *,
    engine: str = 'auto',
    method: str = AUTO,
    radius: float = 2.5,
) -> CleanResult:
    """Unified Video 2 ROI inpainter combining Local LaMa ONNX + Structure/Screentone with optional Gemini AI Lineart."""
    validate_image(image)
    validate_mask(mask, image.shape)
    pixels = cv2.countNonZero(mask)
    if not pixels:
        raise ValueError('No removable pixels found in healing mask.')

    if method == TELEA and engine == 'opencv':
        return restore_text(image, mask, method=TELEA, radius=radius)

    lama_img = _try_local_lama_onnx(image, mask) if engine in ('auto', 'local', 'ai') else None
    if lama_img is not None:
        local_img = lama_img
        chosen_method = 'Local LaMa ONNX'
        reason = 'Dibantu model lokal LaMa ONNX.'
    else:
        local_img, chosen_method = inpaint_manga_local(image, mask)
        reason = f'Dibantu {chosen_method}.'

    final_img = local_img
    if engine in ('ai', 'auto'):
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        vicinity = (cv2.dilate((mask > 0).astype(np.uint8) * 255, np.ones((15, 15), np.uint8)) > 0) & (mask == 0)
        complex_art = float(np.std(gray[vicinity])) > 36.0 if np.any(vicinity) else False
        if engine == 'ai' or complex_art:
            ai_img, ai_note = _try_gemini_ai_inpaint(image, mask, local_img)
            if ai_img is not None:
                final_img = ai_img
                chosen_method = 'Gemini AI Lineart Inpaint'
                reason = ai_note
            elif engine == 'ai' and ai_note:
                reason = ai_note

    final_img[mask == 0] = image[mask == 0]
    difference = cv2.absdiff(final_img, image)
    unchanged = cv2.inRange(difference, (0, 0, 0), (0, 0, 0))
    changed = image.shape[0] * image.shape[1] - cv2.countNonZero(unchanged)
    outside = cv2.countNonZero(((unchanged == 0) & (mask == 0)).astype(np.uint8))
    dark_before = int(np.count_nonzero(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)[mask > 0] < 205))
    dark_after = int(np.count_nonzero(cv2.cvtColor(final_img, cv2.COLOR_BGR2GRAY)[mask > 0] < 205))
    return CleanResult(final_img, pixels, changed, chosen_method, reason, outside, dark_before, dark_after)
