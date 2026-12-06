"""Locate lettering separately from bubble containers."""
import cv2
import numpy as np

from mangaclean.core.region_graph import MAX_REGIONS, TextRegion
from mangaclean.core.suggestions import overlap
from mangaclean.services.cleaning_pipeline import enclosed_bubble_interior
from mangaclean.services.ogkalu_text import DETECTOR, detect_text_bubbles


TEXT_DETECTION_ORIGIN = 'automatic_text_detection'


def split_dialogue_columns(bubble, ink=None):
    """Use a strong gutter in the existing interior ink to separate two blocks."""
    x, y, width, height = bubble.rect
    if ink is None:
        ink = cv2.bitwise_and(bubble.text, bubble.interior)
    if width < 90 or cv2.countNonZero(ink) < 100:
        return ()
    count, _, stats, centroids = cv2.connectedComponentsWithStats(ink)
    if count < 7:
        return ()
    glyph_height = float(np.median(stats[1:, cv2.CC_STAT_HEIGHT]))
    edge = max(18, round(2 * glyph_height))
    window = max(3, round(.35 * glyph_height))
    if width <= 2 * edge:
        return ()
    projection = np.count_nonzero(ink, axis=0)
    smooth = np.convolve(projection, np.ones(window) / window, mode='same')
    cumulative = np.cumsum(projection)
    total = cumulative[-1]
    left_peak = np.maximum.accumulate(smooth)
    right_peak = np.maximum.accumulate(smooth[::-1])[::-1]
    cuts = []
    for col in range(edge, width - edge):
        if min(cumulative[col-1], total - cumulative[col-1]) < .17 * total:
            continue
        peak = min(left_peak[col-1], right_peak[col])
        if peak and smooth[col] <= .18 * peak:
            cuts.append((smooth[col] / peak, col))
    if not cuts:
        return ()
    best = min(score for score, _ in cuts)
    # Prefer the middle of a wide, empty gutter.
    middle = int(np.median([col for score, col in cuts if score == best]))
    cut = min(cuts, key=lambda item: (item[0], abs(item[1]-middle)))[1]
    left_components = np.count_nonzero(centroids[1:, 0] < cut)
    if min(left_components, count-1-left_components) < 3:
        return ()
    regions = []
    for left, right in ((0, cut), (cut, width)):
        _, top, ink_width, ink_height = cv2.boundingRect(ink[:, left:right])
        if min(ink_width, ink_height) < 2 * glyph_height:
            return ()
        padding = max(8, round(1.2 * glyph_height))
        upper, lower = max(0, top-padding), min(height, top+ink_height+padding)
        regions.append((x+left, y+upper, right-left, lower-upper))
    return tuple(regions)


def text_layout_rect(region, bubble):
    provenance = region.provenance
    layout = provenance.get('layout_rect')
    if (bubble is not None and isinstance(layout, (list, tuple)) and len(layout) == 4
            and all(type(v) is int for v in layout) and provenance.get('detected_rect') == list(region.rect)):
        x, y, w, h = layout
        bx, by, bw, bh = bubble.rect
        rx, ry, rw, rh = region.rect
        if bx <= x <= rx < rx+rw <= x+w <= bx+bw and by <= y <= ry < ry+rh <= y+h <= by+bh:
            return tuple(layout)
    return region.rect


def _extend_vertical_column(image, rect):
    x, y, w, h = rect
    H, W = image.shape[:2]
    if h < 2.2 * w or y + h >= H - 5:
        return rect
    col_x0 = max(0, x - 2)
    col_x1 = min(W, x + w + 2)
    max_down = min(H, y + h + int(h * 0.6) + 80)
    strip = image[y+h:max_down, col_x0:col_x1]
    if strip.size == 0:
        return rect
    strip_gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY) if strip.ndim == 3 else strip
    otsu_val, _ = cv2.threshold(strip_gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    thresh = min(205, max(30, int(otsu_val)))
    ink = cv2.inRange(strip_gray, 0, thresh)
    row_counts = np.count_nonzero(ink, axis=1)
    extended_h = h
    consecutive_empty = 0
    for r_idx, cnt in enumerate(row_counts):
        if cnt >= 2:
            extended_h = h + r_idx + 1
            consecutive_empty = 0
        else:
            consecutive_empty += 1
            if consecutive_empty > 24:
                break
    return (x, y, w, extended_h)


def locate_text(image, bubbles, include_free_text=True):
    """Detect on the original page and link to a containing bubble when available."""
    detections = detect_text_bubbles(image, include_free_text=include_free_text)
    for rect, score in detections:
        containing = [bubble for bubble in bubbles if overlap(rect, bubble.rect)[1] == 1]
        bubble = min(containing, key=lambda b: b.rect[2] * b.rect[3], default=None)
        if bubble is not None:
            bx, by, bw, bh = bubble.rect
            x, y, w, h = rect
            pad = 3
            x0 = max(bx + pad, x)
            y0 = max(by + pad, y)
            x1 = min(bx + bw - pad, x + w)
            y1 = min(by + bh - pad, y + h)
            if x1 > x0 and y1 > y0:
                rect = (x0, y0, x1 - x0, y1 - y0)
        if bubble is None or not bubble.provenance.get('excluded'):
            yield rect, bubble.id if bubble is not None else None, score


def bubble_shape_radius(mask, rect):
    """Classify a bubble mask as sharp 'rect' or blunt 'rounded' with adaptive native corner radius."""
    x, y, w, h = [int(v) for v in rect]
    min_dim = min(w, h)
    if min_dim < 12 or mask is None or not np.any(mask):
        return 'rect', 0
    contours, _ = cv2.findContours((mask > 0).astype(np.uint8) * 255, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return 'rect', 0
    cnt = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(cnt))
    if area < 64.0:
        return 'rect', 0
    _, _, bw_c, bh_c = cv2.boundingRect(cnt)
    rectangularity = area / max(1.0, float(bw_c * bh_c))
    perim = float(cv2.arcLength(cnt, True))
    approx = cv2.approxPolyDP(cnt, max(2.0, 0.02 * perim), True)
    if rectangularity >= 0.89 and len(approx) <= 5:
        return 'rect', 0
    return 'rounded', max(4, int(round(min_dim * 0.25)))


def _rounded_rect_mask(height: int, width: int, radius: int) -> np.ndarray:
    rmask = np.zeros((height, width), np.uint8)
    r = max(0, min(int(radius), min(height, width) // 2))
    if r <= 0:
        rmask[:] = 255
        return rmask
    if height - r > r:
        rmask[r:height - r, :] = 255
    if width - r > r:
        rmask[:, r:width - r] = 255
    for cx_e, cy_e in (
        (r, r),
        (width - r - 1, r),
        (r, height - r - 1),
        (width - r - 1, height - r - 1),
    ):
        cv2.ellipse(rmask, (cx_e, cy_e), (r, r), 0, 0, 360, 255, -1)
    return rmask


def _clamp_expansion_against_siblings(orig_rect, lim_local, x0, y0, sibling_rects):
    """Stop bubble interior expansion cleanly before overlapping any sibling text box (double/joined bubbles)."""
    if not sibling_rects:
        return lim_local
    ox, oy, ow, oh = orig_rect
    ox1, oy1 = ox + ow, oy + oh
    lx0, ly0, lx1, ly1 = lim_local
    # Work in page coordinates
    px0, py0, px1, py1 = x0 + lx0, y0 + ly0, x0 + lx1, y0 + ly1
    gap = 2
    for sib in sibling_rects:
        sx, sy, sw, sh = [int(v) for v in sib]
        if sw <= 0 or sh <= 0:
            continue
        sx1, sy1 = sx + sw, sy + sh
        # Skip if already overlapping the original box significantly (not a separate neighbor lobe)
        o_ix = max(0, min(ox1, sx1) - max(ox, sx))
        o_iy = max(0, min(oy1, sy1) - max(oy, sy))
        if (o_ix * o_iy) / float(max(1, min(ow * oh, sw * sh))) >= 0.25:
            continue
        # Check if expanded box collides with sibling (including gap)
        if px1 <= sx - gap or px0 >= sx1 + gap or py1 <= sy - gap or py0 >= sy1 + gap:
            continue
        # Determine dominant separation axis between orig_rect and sibling
        sep_left = sx - ox1       # sibling is to the right of orig
        sep_right = ox - sx1      # sibling is to the left of orig
        sep_top = sy - oy1        # sibling is below orig
        sep_bottom = oy - sy1     # sibling is above orig
        best_h = max(sep_left, sep_right)
        best_v = max(sep_top, sep_bottom)
        if best_h >= best_v:
            if sep_left >= sep_right:
                # Sibling is on the right: stop expansion before sibling's left edge
                limit_r = min(sx - gap, (ox1 + sx) // 2) if sep_left > 0 else (sx - gap)
                px1 = min(px1, max(ox1, limit_r))
            else:
                # Sibling is on the left: stop expansion after sibling's right edge
                limit_l = max(sx1 + gap, (sx1 + ox) // 2) if sep_right > 0 else (sx1 + gap)
                px0 = max(px0, min(ox, limit_l))
        else:
            if sep_top >= sep_bottom:
                # Sibling is below: stop expansion above sibling's top edge
                limit_b = min(sy - gap, (oy1 + sy) // 2) if sep_top > 0 else (sy - gap)
                py1 = min(py1, max(oy1, limit_b))
            else:
                # Sibling is above: stop expansion below sibling's bottom edge
                limit_t = max(sy1 + gap, (sy1 + oy) // 2) if sep_bottom > 0 else (sy1 + gap)
                py0 = max(py0, min(oy, limit_t))
    return (px0 - x0, py0 - y0, px1 - x0, py1 - y0)


def fit_region_to_bubble_shape(image, rect, bubble=None, *, snap_rect: bool = True, sibling_rects=()):
    """Snap a text rect inside its enclosing bubble wall and compute adaptive 0-95% roundness."""
    x, y, w, h = [int(v) for v in rect]
    orig_rect = (x, y, w, h)
    min_dim = min(w, h)
    if min_dim < 12:
        return orig_rect, 'rect', 0
    if bubble is not None:
        mask = bubble.segmentation if getattr(bubble, 'segmentation', None) is not None else bubble.interior
        shape, rad = bubble_shape_radius(mask, orig_rect)
        return orig_rect, shape, rad
    if image is None:
        return orig_rect, 'rect', 0
    H, W = image.shape[:2]
    pad = min(140, max(24, int(max(w, h) * 0.65)))
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
    roi = image[y0:y1, x0:x1]
    if roi.size == 0:
        return orig_rect, 'rect', 0
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
    rh, rw = gray.shape
    rx0, ry0 = x - x0, y - y0
    rx1, ry1 = rx0 + w, ry0 + h

    inner = gray[ry0:ry1, rx0:rx1]
    if inner.size == 0 or float(np.mean(inner >= 210)) < 0.45:
        return orig_rect, 'rect', 0

    ink = (gray < 175).astype(np.uint8) * 255
    n, labels, stats, _ = cv2.connectedComponentsWithStats(ink)
    if n > 1:
        s = stats[1:]
        cx, cy, cw, ch, area = s[:, 0], s[:, 1], s[:, 2], s[:, 3], s[:, 4]
        touches_outer = (cx == 0) | (cy == 0) | (cx + cw >= rw) | (cy + ch >= rh)
        outside = np.maximum.reduce([
            rx0 - cx,
            (cx + cw) - rx1,
            ry0 - cy,
            (cy + ch) - ry1,
            np.zeros_like(cx),
        ])
        is_long = (cw >= 0.72 * w) | (ch >= 0.72 * h)
        is_struct = touches_outer | (outside >= 8) | (is_long & (outside >= 3)) | (area > 0.35 * rw * rh)
        struct_lut = np.zeros(n, dtype=np.uint8)
        struct_lut[np.nonzero(is_struct)[0] + 1] = 255
        struct = struct_lut[labels]
    else:
        struct = np.zeros((rh, rw), dtype=np.uint8)

    cy_c, cx_c = min(rh - 1, ry0 + h // 2), min(rw - 1, rx0 + w // 2)
    matched_comp = None
    matched_wall = None
    matched_edge_touches = 4
    for ksize in (3, 5):
        wall = cv2.dilate(struct, np.ones((ksize, ksize), np.uint8))
        open_space = cv2.bitwise_not(wall)
        _, clabels, cstats, _ = cv2.connectedComponentsWithStats(open_space)
        center_lbl = int(clabels[cy_c, cx_c])
        if center_lbl == 0:
            sub = clabels[ry0:ry1, rx0:rx1]
            vals = sub[sub > 0]
            if vals.size == 0:
                continue
            center_lbl = int(np.bincount(vals).argmax())
        comp = ((clabels == center_lbl).astype(np.uint8)) * 255
        comp_area = int(cstats[center_lbl][cv2.CC_STAT_AREA])
        edge_touches = (
            int(bool(np.any(comp[0, :])))
            + int(bool(np.any(comp[-1, :])))
            + int(bool(np.any(comp[:, 0])))
            + int(bool(np.any(comp[:, -1])))
        )
        if edge_touches <= 2 and comp_area <= max(7.5 * w * h, 65000):
            matched_comp = comp
            matched_wall = wall
            matched_edge_touches = edge_touches
            break

    if matched_comp is None:
        return orig_rect, 'rect', 0

    # Reclaim wall-touching glyphs inside the bubble cavity so neither rect snapping
    # nor rounded corner_radius calculation can treat fused letters (like 'T') as wall.
    safe_int = enclosed_bubble_interior(gray, rx0, ry0, rx1, ry1, 175)
    if safe_int is not None:
        box_mask_pad = np.zeros((rh, rw), dtype=bool)
        box_mask_pad[max(0, ry0 - 2):min(rh, ry1 + 2), max(0, rx0 - 2):min(rw, rx1 + 2)] = True
        notch_fill = (safe_int > 0) & (matched_comp == 0) & box_mask_pad
        if np.any(notch_fill):
            matched_comp = matched_comp.copy()
            matched_wall = matched_wall.copy()
            matched_comp[notch_fill] = 255
            matched_wall[notch_fill] = 0

    contours, _ = cv2.findContours(matched_comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return orig_rect, 'rect', 0
    cnt = max(contours, key=cv2.contourArea)
    cnt_area = float(cv2.contourArea(cnt))
    bx_c, by_c, bw_c, bh_c = cv2.boundingRect(cnt)
    rectangularity = cnt_area / max(1.0, float(bw_c * bh_c))
    perim = float(cv2.arcLength(cnt, True))
    approx = cv2.approxPolyDP(cnt, max(2.0, 0.02 * perim), True)
    is_sharp_rect = (rectangularity >= 0.89 and len(approx) <= 5)

    # Optional Chisa-style interior box fitting: clamp leaks outside walls and hug clean bubble interior
    fx0, fy0, fx1, fy1 = rx0, ry0, rx1, ry1
    if snap_rect and matched_edge_touches == 0 and bw_c >= 12 and bh_c >= 12:
        box_area = float(max(1, w * h))
        glyph_ink = (ink > 0) & (matched_wall == 0)
        orig_ink_px = int(np.count_nonzero(glyph_ink[ry0:ry1, rx0:rx1]))
        comp_ink_px = int(np.count_nonzero(glyph_ink[ry0:ry1, rx0:rx1] & (matched_comp[ry0:ry1, rx0:rx1] > 0)))
        ink_enclosed = (orig_ink_px == 0) or (comp_ink_px >= 0.85 * orig_ink_px)

        if ink_enclosed:
            # Strip thin protruding speech tails via morphological opening before fitting oval bounds
            body_x, body_y, body_w, body_h = bx_c, by_c, bw_c, bh_c
            if not is_sharp_rect:
                tk = max(5, min(15, (min(bw_c, bh_c) // 4) | 1))
                core = cv2.morphologyEx(matched_comp, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (tk, tk)))
                core_cnts, _ = cv2.findContours(core, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                if core_cnts:
                    cc = max(core_cnts, key=cv2.contourArea)
                    cx2, cy2, cw2, ch2 = cv2.boundingRect(cc)
                    core_ink = int(np.count_nonzero(glyph_ink[cy2:cy2 + ch2, cx2:cx2 + cw2] & (core[cy2:cy2 + ch2, cx2:cx2 + cw2] > 0)))
                    if cv2.contourArea(cc) >= 0.55 * cnt_area and (orig_ink_px == 0 or core_ink >= 0.90 * comp_ink_px):
                        body_x, body_y, body_w, body_h = cx2, cy2, cw2, ch2

            inset = 2 if is_sharp_rect else 1
            lim_x0 = min(rw - 8, body_x + inset)
            lim_y0 = min(rh - 8, body_y + inset)
            lim_x1 = max(lim_x0 + 8, body_x + body_w - inset)
            lim_y1 = max(lim_y0 + 8, body_y + body_h - inset)

            # Always clamp sides that leaked past the black bubble/narration outline
            clamped_x0 = max(rx0, lim_x0)
            clamped_y0 = max(ry0, lim_y0)
            clamped_x1 = min(rx1, lim_x1)
            clamped_y1 = min(ry1, lim_y1)
            if clamped_x1 - clamped_x0 >= 8 and clamped_y1 - clamped_y0 >= 8:
                c_ink = int(np.count_nonzero(glyph_ink[clamped_y0:clamped_y1, clamped_x0:clamped_x1]))
                if orig_ink_px == 0 or c_ink >= 0.92 * comp_ink_px:
                    fx0, fy0, fx1, fy1 = clamped_x0, clamped_y0, clamped_x1, clamped_y1

            # Gently expand to match clean compact bubble/narration walls (like Chisa Page 15)
            # while stopping cleanly before any adjacent text box in joined/double bubbles.
            exp_x0, exp_y0, exp_x1, exp_y1 = _clamp_expansion_against_siblings(
                orig_rect, (lim_x0, lim_y0, lim_x1, lim_y1), x0, y0, sibling_rects,
            )
            body_area = float(max(1, (exp_x1 - exp_x0) * (exp_y1 - exp_y0)))
            max_area_mult = 2.3 if is_sharp_rect else 4.5
            max_dim_mult = 1.65 if is_sharp_rect else 2.5
            if (exp_x1 - exp_x0 >= 8 and exp_y1 - exp_y0 >= 8
                    and body_area <= box_area * max_area_mult
                    and (exp_x1 - exp_x0) <= w * max_dim_mult
                    and (exp_y1 - exp_y0) <= h * max_dim_mult
                    and exp_x0 <= rx0 + 6 and exp_x1 >= rx1 - 6
                    and exp_y0 <= ry0 + 6 and exp_y1 >= ry1 - 6):
                # Verify expanded box doesn't collide heavily with any non-overlapping sibling
                sib_collision = False
                cand_page = (x0 + exp_x0, y0 + exp_y0, exp_x1 - exp_x0, exp_y1 - exp_y0)
                for sib in sibling_rects:
                    sx, sy, sw, sh = [int(v) for v in sib]
                    if sw <= 0 or sh <= 0:
                        continue
                    # Only guard siblings that were separated from orig_rect
                    if overlap(orig_rect, (sx, sy, sw, sh))[1] >= 0.25:
                        continue
                    if overlap(cand_page, (sx, sy, sw, sh))[1] >= 0.05:
                        sib_collision = True
                        break
                # Ensure no unrelated extra dark ink sits in the expanded margin
                exp_ink = int(np.count_nonzero(glyph_ink[exp_y0:exp_y1, exp_x0:exp_x1]))
                if not sib_collision and exp_ink <= max(orig_ink_px + 24, int(orig_ink_px * 1.18)):
                    fx0, fy0, fx1, fy1 = exp_x0, exp_y0, exp_x1, exp_y1

    fitted_rect = (x0 + fx0, y0 + fy0, max(8, fx1 - fx0), max(8, fy1 - fy0))
    if is_sharp_rect:
        return fitted_rect, 'rect', 0

    bw_local, bh_local = fx1 - fx0, fy1 - fy0
    min_local = min(bw_local, bh_local)
    comp_local = matched_comp[fy0:fy1, fx0:fx1] > 0
    wall_local = matched_wall[fy0:fy1, fx0:fx1] > 0
    glyph_local = (ink[fy0:fy1, fx0:fx1] > 0) & (~wall_local)
    total_glyph = int(np.count_nonzero(glyph_local))

    # Candidate Chisa-style smoothness tiers from subtle corner rounding up to full oval/circle
    r_tiers = sorted({
        max(3, int(round(min_local * frac)))
        for frac in (0.08, 0.12, 0.16, 0.22, 0.275, 0.32, 0.375, 0.425, 0.475)
        if int(round(min_local * frac)) <= min_local // 2
    })
    if not r_tiers:
        return fitted_rect, 'rounded', max(3, int(round(min_local * 0.16)))

    def _fallback_safe_radius(max_r: int) -> tuple[str, int]:
        if total_glyph == 0:
            return 'rounded', max(3, max_r)
        for r_try in range(max_r - 1, 2, -1):
            rmask = _rounded_rect_mask(bh_local, bw_local, r_try) > 0
            if int(np.count_nonzero(glyph_local & (~rmask))) <= 2:
                return 'rounded', int(r_try)
        return 'rect', 0

    local_area = float(max(1, bw_local * bh_local))
    comp_fill = float(np.count_nonzero(comp_local)) / local_area

    # If the box sits entirely inside open bubble interior (no walls clipped inside box),
    # choose the highest glyph-safe radius matching the enclosing bubble contour's ovalness.
    if comp_fill >= 0.96 and not np.any(wall_local):
        target_frac = 0.475 if rectangularity <= 0.81 else (0.375 if rectangularity <= 0.85 else 0.275)
        target_r = int(round(min_local * target_frac))
        best_r = None
        for r_try in r_tiers:
            if r_try > target_r:
                break
            rmask = _rounded_rect_mask(bh_local, bw_local, r_try) > 0
            if total_glyph > 0 and int(np.count_nonzero(glyph_local & (~rmask))) > 2:
                continue
            best_r = r_try
        if best_r is None:
            fb_shape, fb_r = _fallback_safe_radius(min(r_tiers[0], target_r))
            return fitted_rect, fb_shape, fb_r
        return fitted_rect, 'rounded', int(best_r)

    best_r = None
    best_score = -1e9
    for r_try in r_tiers:
        rmask = _rounded_rect_mask(bh_local, bw_local, r_try) > 0
        # Never clip actual text glyphs inside corners (preserves narrow vertical/tight bubbles)
        if total_glyph > 0 and int(np.count_nonzero(glyph_local & (~rmask))) > 2:
            continue
        inter = int(np.count_nonzero(rmask & comp_local))
        union = int(np.count_nonzero(rmask | comp_local))
        iou = float(inter) / float(max(1, union))
        wall_ov = int(np.count_nonzero(rmask & wall_local)) / local_area
        score = iou - 2.2 * wall_ov
        if score > best_score:
            best_score = score
            best_r = r_try

    if best_r is None:
        fb_shape, fb_r = _fallback_safe_radius(r_tiers[0])
        return fitted_rect, fb_shape, fb_r

    return fitted_rect, 'rounded', int(best_r)


def compute_region_corner_radius(image, rect, bubble=None):
    """Return ('rect', 0) for sharp narration/free-text or ('rounded', radius) matching ChisaText v2.0 bubbles."""
    _, shape, radius = fit_region_to_bubble_shape(image, rect, bubble=bubble, snap_rect=False)
    return shape, int(radius)


def merge_text_candidates(graph, candidates, dialogues, image=None, bubbles=()):
    """Replace unused bubble placeholders and retain edited or linked regions."""
    linked_ids = {layer.source_region_id for layer in dialogues}
    owners = {bubble_id for _, bubble_id, _ in candidates if bubble_id is not None}
    for region in tuple(graph.text_regions):
        provenance = region.provenance
        origin = provenance.get('origin')
        legacy = origin == TEXT_DETECTION_ORIGIN and provenance.get('detector') != DETECTOR
        placeholder = origin == 'automatic_bubble_text_region' and region.bubble_id in owners
        moved = provenance.get('detected_rect', list(region.rect)) != list(region.rect)
        if ((legacy or placeholder) and region.id not in linked_ids and not moved
                and not region.source_text and not provenance.get('source_manually_corrected')
                and not provenance.get('ocr')):
            graph.remove(region.id)
    detected = {
        (tuple(region.provenance.get('detected_rect', region.rect)), region.bubble_id)
        for region in graph.text_regions if region.provenance.get('origin') == TEXT_DETECTION_ORIGIN
    }
    retained = tuple(graph.text_regions)
    bubble_map = {b.id: b for b in (bubbles or ())}
    cand_list = list(candidates)
    raw_cand_rects = [tuple(r) for r, _, _ in cand_list]
    placed_rects = [tuple(r.rect) for r in retained]
    for idx, (rect, bubble_id, score) in enumerate(cand_list):
        if len(graph.text_regions) >= MAX_REGIONS:
            break
        if (rect, bubble_id) in detected:
            continue
        if any(overlap(rect, region.rect)[0] >= .5 for region in retained):
            continue
        shape, corner_radius = ('rect', 0)
        fitted_rect = rect
        if image is not None:
            siblings = [
                *placed_rects,
                *(r for j, r in enumerate(raw_cand_rects) if j > idx),
            ]
            fitted_rect, shape, corner_radius = fit_region_to_bubble_shape(
                image, rect, bubble_map.get(bubble_id), snap_rect=(bubble_id is None),
                sibling_rects=siblings,
            )
            if (fitted_rect, bubble_id) in detected:
                continue
        graph.add(TextRegion(rect=fitted_rect, bubble_id=bubble_id, provenance={
            'origin': TEXT_DETECTION_ORIGIN, 'detected_rect': list(fitted_rect), 'layout_rect': list(fitted_rect),
            'detector': DETECTOR, 'confidence': score, 'shape': shape, 'corner_radius': int(corner_radius),
        }))
        placed_rects.append(tuple(fitted_rect))
        detected.add((fitted_rect, bubble_id))
        detected.add((rect, bubble_id))
    return len(detected)
