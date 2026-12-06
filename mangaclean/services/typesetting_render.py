"""Authoritative horizontal typography; imported only in the isolated Pillow worker."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import base64
import math
import os
import re
import unicodedata
from time import perf_counter

from PIL import Image, ImageDraw, ImageFont, features
from fontTools.ttLib import TTFont
from mangaclean.core.composition import typography_style
from mangaclean.services.font_catalog import REQUESTED, requested_faces, face

FONT_ROOT = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
FACES = {'Segoe UI': {400: 'segoeui.ttf', 700: 'segoeuib.ttf'},
         'Arial': {400: 'arial.ttf', 700: 'arialbd.ttf'},
         'Times New Roman': {400: 'times.ttf', 700: 'timesbd.ttf'},
         'Yu Gothic': {400: 'YuGothR.ttc', 700: 'YuGothB.ttc'},
         'MS Gothic': {400: 'msgothic.ttc'},
         'Malgun Gothic': {400: 'malgun.ttf', 700: 'malgunbd.ttf'},
         'Microsoft YaHei': {400: 'msyh.ttc', 700: 'msyhbd.ttc'},
         'Segoe UI Symbol': {400: 'seguisym.ttf'}}
ITALIC_FACES = {'Segoe UI': {400: 'segoeuii.ttf', 700: 'segoeuiz.ttf'},
                'Arial': {400: 'ariali.ttf', 700: 'arialbi.ttf'},
                'Times New Roman': {400: 'timesi.ttf', 700: 'timesbi.ttf'}}

_VOWELS = frozenset('aeiouyAEIOUYàáâäèéêëìíîïòóôöùúûüÀÁÂÄÈÉÊËÌÍÎÏÒÓÔÖÙÚÛÜ')
_DIPHTHONGS = frozenset(('ai', 'au', 'ei', 'oi', 'ou', 'ea', 'ee', 'oo', 'ie', 'ui', 'ue'))
_ONSET_DIGRAPHS = frozenset((
    'ng', 'ny', 'kh', 'sy', 'ch', 'sh', 'th', 'ph', 'wh', 'ck',
    'tr', 'pr', 'kr', 'br', 'dr', 'gr', 'fr', 'st', 'sp', 'sk',
    'pl', 'kl', 'bl', 'fl', 'gl', 'sl',
))


def italic_font_faces():
    faces = {family: {weight: name for weight, name in weights.items() if (FONT_ROOT/name).is_file()}
             for family, weights in ITALIC_FACES.items()}
    return {**faces, **{family: weights for family, weights in requested_faces()[2].items() if weights}}


def fonts():
    result = [{'family': family, 'weights': [weight for weight, name in faces.items() if (FONT_ROOT/name).is_file()]}
              for family, faces in FACES.items() if any((FONT_ROOT/name).is_file() for name in faces.values())]
    for family, weights in requested_faces()[0].items():
        if weights: result.append({'family': family, 'weights': sorted(weights)})
    return result


@lru_cache(maxsize=1)
def browser_fonts():
    entries = {entry['family']: dict(entry) for entry in fonts()}
    for family in REQUESTED: entries.setdefault(family, dict(family=family, weights=[]))
    result = []
    for family, entry in entries.items():
        sample = REQUESTED[family][1] if family in REQUESTED else 'MangaClean Aa 123'
        entry['italicWeights'] = sorted(italic_font_faces().get(family, {}))
        entry.update(sample=sample, status='Missing', preview=None, license=REQUESTED[family][2] if family in REQUESTED else 'System font; no redistribution')
        if entry['weights']:
            try:
                weight = min(entry['weights'], key=lambda w:abs(w-400))
                name = font_faces()[family][weight]
                if not {ord(c) for c in sample if not c.isspace()}.issubset(coverage(name)):
                    entry.update(status='Fallback', warning='Sample glyphs unavailable; no substituted preview.')
                else:
                    font = font_at(name, 28)
                    box = font.getbbox(sample, anchor='lt')
                    image = Image.new('RGBA', (min(1200, box[2]-box[0]+12), max(40, box[3]-box[1]+12)))
                    ImageDraw.Draw(image).text((6-box[0],6), sample, font=font, fill='#eeeeee', anchor='lt')
                    output=BytesIO();image.save(output,'PNG')
                    entry.update(status='Available', preview=base64.b64encode(output.getvalue()).decode('ascii'))
            except (OSError, ValueError, KeyError) as error:
                entry.update(status='Missing', warning=str(error)[:200])
        result.append(entry)
    return result


def font_faces():
    return {**FACES, **{family:weights for family,weights in requested_faces()[0].items() if weights}}


@lru_cache(maxsize=16)
def coverage(name):
    item = face(name)
    with TTFont(item['path'], fontNumber=item['index'], lazy=True) as font:
        return frozenset((font.getBestCmap() or {}).keys())


@lru_cache(maxsize=48)
def font_at(name, size):
    item = face(name)
    font = ImageFont.truetype(str(item['path']), size, index=item['index'])
    if item['axes']: font.set_variation_by_axes(item['axes'])
    return font


def resolve_font(family, weight, text, italic=False):
    available = {entry['family']: entry['weights'] for entry in fonts()}
    if not available:
        raise ValueError('No supported system font is available. Install/select a licensed font outside this application.')
    warnings = []
    resolved = family if family in available else next(iter(available))
    if resolved != family:
        warnings.append(f'Missing font "{family}"; using {resolved}. The requested family remains saved.')
    actual_weight = min(available[resolved], key=lambda value: abs(value-weight))
    faces = font_faces()
    name = faces[resolved][actual_weight]
    required = {ord(c) for c in text if not c.isspace() and unicodedata.category(c) not in ('Cf', 'Mn', 'Me')}
    if italic:
        italic_faces = italic_font_faces().get(resolved, {})
        candidates = sorted(italic_faces, key=lambda value: abs(value-weight))
        italic_weight = next((candidate for candidate in candidates if required.issubset(coverage(italic_faces[candidate]))), None)
        if italic_weight is None:
            warnings.append(f'Italic face for this text is unavailable in {resolved}; using an upright face.')
        else:
            actual_weight, name = italic_weight, italic_faces[italic_weight]
    if not required.issubset(coverage(name)):
        fallback = next(((candidate, min(weights, key=lambda value: abs(value-weight))) for candidate, weights in available.items()
                         if required.issubset(coverage(faces[candidate][min(weights, key=lambda value: abs(value-weight))]))), None)
        if fallback:
            resolved, actual_weight = fallback
            name = faces[resolved][actual_weight]
            if italic:
                fb_italics = italic_font_faces().get(resolved, {})
                fb_cand = sorted(fb_italics, key=lambda value: abs(value-weight))
                fb_iw = next((c for c in fb_cand if required.issubset(coverage(fb_italics[c]))), None)
                if fb_iw is not None:
                    actual_weight, name = fb_iw, fb_italics[fb_iw]
            warnings.append(f'Glyph fallback: using {resolved} for this dialogue.')
        else:
            warnings.append('Some glyphs are missing from the available system fonts; inspect the result before exporting.')
    if actual_weight != weight:
        warnings.append(f'Requested weight {weight}; actual system face uses {actual_weight}.')
    if not features.check('raqm') and any(unicodedata.bidirectional(c) in ('R', 'AL') for c in text):
        warnings.append('Complex-script/RTL shaping is unavailable in this runtime; this renderer supports horizontal Latin/CJK.')
    return name, resolved, actual_weight, warnings


def largest_rectangle(mask):
    """Largest axis-aligned rectangle contained in the unchanged safe interior."""
    width, height = mask.size
    pixels = mask.tobytes()
    histogram = [0] * (width + 1)
    best = (0, 0, 0, 0)
    area = 0
    for row in range(height):
        for column in range(width):
            histogram[column] = histogram[column] + 1 if pixels[row*width+column] else 0
        stack = []
        for column in range(width + 1):
            start = column
            while stack and stack[-1][1] > histogram[column]:
                start, value = stack.pop()
                candidate = value * (column-start)
                if candidate > area:
                    best, area = (start, row-value+1, column-start, value), candidate
            if not stack or stack[-1][1] < histogram[column]:
                stack.append((start, histogram[column]))
    return best


def best_horizontal_rectangle(mask):
    """Width-weighted rectangle inside the safe interior so tall ovals prefer usable horizontal width."""
    width, height = mask.size
    pixels = mask.tobytes()
    histogram = [0] * (width + 1)
    best = (0, 0, 0, 0)
    best_score = 0.0
    for row in range(height):
        for column in range(width):
            histogram[column] = histogram[column] + 1 if pixels[row * width + column] else 0
        stack = []
        for column in range(width + 1):
            start = column
            while stack and stack[-1][1] > histogram[column]:
                start, value = stack.pop()
                rect_w = column - start
                if rect_w > 0 and value > 0:
                    score = (rect_w ** 1.35) * value
                    if score > best_score:
                        best, best_score = (start, row - value + 1, rect_w, value), score
            if not stack or stack[-1][1] < histogram[column]:
                stack.append((start, histogram[column]))
    return best


def _contour_spans(mask):
    """Per-row widest safe horizontal span (left, right) inside the bubble interior mask."""
    width, height = mask.size
    pixels = mask.tobytes()
    spans = [(0, 0)] * height
    max_w = 0
    for row in range(height):
        offset = row * width
        best_l = 0
        best_r = 0
        col = 0
        while col < width:
            if pixels[offset + col]:
                start = col
                col += 1
                while col < width and pixels[offset + col]:
                    col += 1
                if col - start > best_r - best_l:
                    best_l, best_r = start, col
            else:
                col += 1
        spans[row] = (best_l, best_r)
        if best_r - best_l > max_w:
            max_w = best_r - best_l
    if max_w < 6:
        return None
    # Anchor vertical center in the widest body of the bubble (ignoring thin tails)
    weight_sum = 0.0
    cy_sum = 0.0
    cx_sum = 0.0
    cx_w = 0.0
    valid_top = None
    valid_bot = None
    min_body_w = max(4, int(max_w * 0.22))
    for row, (l_x, r_x) in enumerate(spans):
        w = r_x - l_x
        if w >= min_body_w:
            if valid_top is None:
                valid_top = row
            valid_bot = row
            wt = float(w * w)
            weight_sum += wt
            cy_sum += row * wt
            if w >= max_w * 0.72:
                cx_sum += ((l_x + r_x) * 0.5) * wt
                cx_w += wt
    if valid_top is None or valid_bot is None or weight_sum <= 0:
        return None
    center_y = cy_sum / weight_sum
    center_x = (cx_sum / cx_w) if cx_w > 0 else (width * 0.5)
    return {
        'spans': spans,
        'width': width,
        'height': height,
        'max_w': max_w,
        'valid_top': valid_top,
        'valid_bot': valid_bot,
        'center_x': center_x,
        'center_y': center_y,
        'pixels': pixels,
    }


def _band_span(spans, y0, y1, padding):
    """Exact guaranteed-safe horizontal interval [L, R] across every row in [y0, y1]."""
    height = len(spans)
    if y0 < 0 or y1 >= height or y0 > y1:
        return None
    left = 0
    right = 10_000_000
    for row in range(y0, y1 + 1):
        l_x, r_x = spans[row]
        if r_x <= l_x:
            return None
        if l_x > left:
            left = l_x
        if r_x < right:
            right = r_x
    safe_l = left + padding
    safe_r = right - padding
    if safe_r <= safe_l:
        return None
    return safe_l, safe_r


def clusters(text):
    result = []
    for char in text:
        if result and (unicodedata.combining(char) or char in ('\ufe0f', '\ufe0e', '\u200d') or result[-1].endswith('\u200d')):
            result[-1] += char
        else:
            result.append(char)
    return result


def _spaced_advance(font, glyph, following, spacing):
    return max(1.0, font.getlength(glyph + following) - font.getlength(following) + spacing)


def _spaced_length(font, value, spacing):
    if not value:
        return 0.0
    if not spacing:
        return float(font.getlength(value))
    glyphs = clusters(value)
    if len(glyphs) <= 1:
        return float(font.getlength(value))
    total = 0.0
    for idx in range(len(glyphs) - 1):
        total += _spaced_advance(font, glyphs[idx], glyphs[idx + 1], spacing)
    return total + float(font.getlength(glyphs[-1]))


def _syllable_break_points(core):
    """Return clean Indonesian/English syllable break indices inside a Latin word core."""
    n = len(core)
    if n < 5:
        return []
    low = core.lower()
    # Find vowel indices
    vowel_pos = [i for i, ch in enumerate(core) if ch in _VOWELS]
    if len(vowel_pos) < 2:
        return []
    breaks = []
    for idx in range(len(vowel_pos) - 1):
        v1 = vowel_pos[idx]
        v2 = vowel_pos[idx + 1]
        gap = v2 - v1 - 1
        if gap == 0:
            pair = low[v1:v2 + 1]
            if pair not in _DIPHTHONGS:
                split = v2
            else:
                continue
        elif gap == 1:
            split = v1 + 1
        else:
            # 2+ consonants between vowels: keep Indonesian/English onset digraphs intact
            tail2 = low[v2 - 2:v2]
            if tail2 in _ONSET_DIGRAPHS:
                split = v2 - 2
            else:
                split = v1 + 2
                # Never split in the middle of an indivisible digraph like ng/ny/kh/sy
                if split - 1 >= 0 and split < n and low[split - 1:split + 1] in ('ng', 'ny', 'kh', 'sy', 'ch', 'sh', 'th', 'ph', 'ck'):
                    split += 1
        if 2 <= split <= n - 2 and (not breaks or split > breaks[-1]):
            breaks.append(split)
    return breaks


def _hyphenate_token_to_width(token, font, max_width, spacing, allow_syllable=True):
    """Split an overlong word at explicit '-' first, then clean syllable breaks with '-'."""
    trailing_ws = ''
    stripped = token.rstrip()
    if len(stripped) < len(token):
        trailing_ws = token[len(stripped):]
    if not stripped or _spaced_length(font, stripped, spacing) <= max_width:
        return [token]

    # 1. Explicit hyphen boundaries (e.g. ...SHI-MEJI-CHAN -> ...SHI-, MEJI-, CHAN)
    if '-' in stripped and not stripped.startswith('-') and not stripped.endswith('-'):
        parts = stripped.split('-')
        if len(parts) >= 2 and all(len(p) >= 2 for p in parts):
            explicit_pieces = [p + '-' for p in parts[:-1]] + [parts[-1]]
            result = []
            for idx, piece in enumerate(explicit_pieces):
                suffix = trailing_ws if idx == len(explicit_pieces) - 1 else ''
                if _spaced_length(font, piece, spacing) > max_width and allow_syllable:
                    sub = _hyphenate_token_to_width(piece + suffix, font, max_width, spacing, allow_syllable=True)
                    result.extend(sub)
                else:
                    result.append(piece + suffix)
            return result

    if not allow_syllable:
        return [token]

    # 2. Syllable-based hyphenation for Latin words (>= 5 letters)
    match = re.match(r'^([^A-Za-zÀ-ÖØ-öø-ÿ]*)([A-Za-zÀ-ÖØ-öø-ÿ]+)([^A-Za-zÀ-ÖØ-öø-ÿ]*)$', stripped)
    if not match:
        return [token]
    lead_p, core, trail_p = match.groups()
    if len(core) < 5:
        return [token]

    breaks = _syllable_break_points(core)
    if not breaks:
        return [token]

    pieces = []
    start = 0
    cur_lead = lead_p
    while start < len(core):
        rem = cur_lead + core[start:] + trail_p
        if _spaced_length(font, rem, spacing) <= max_width:
            pieces.append(rem + trailing_ws)
            break
        # Choose widest valid break point that fits inside max_width
        best_split = None
        for bp in breaks:
            if bp < start + 2 or len(core) - bp < 2:
                continue
            cand = cur_lead + core[start:bp] + '-'
            if _spaced_length(font, cand, spacing) <= max_width:
                best_split = bp
        if best_split is None:
            # No clean syllable split fits max_width; keep remaining piece intact (signals genuine overflow)
            pieces.append(rem + trailing_ws)
            break
        pieces.append(cur_lead + core[start:best_split] + '-')
        start = best_split
        cur_lead = ''
    return pieces if pieces else [token]


def _tokenize_paragraph(paragraph):
    units = []
    for token in re.findall(r'\s+|\S+', paragraph):
        if token.isspace():
            if units:
                units[-1] += token
            continue
        word = ''
        for char in clusters(token):
            if unicodedata.east_asian_width(char[0]) in ('W', 'F'):
                if word:
                    units.append(word)
                    word = ''
                if char in '、。！？）」』】ーっッゃゅょァィゥェォャュョ…・' and units:
                    units[-1] += char
                else:
                    units.append(char)
            else:
                word += char
        if word:
            units.append(word)
    return units


def _expand_units_for_width(units, font, max_width, spacing, allow_hyphenation):
    if not allow_hyphenation:
        return units
    expanded = []
    for unit in units:
        if _spaced_length(font, unit.rstrip(), spacing) > max_width:
            expanded.extend(_hyphenate_token_to_width(unit, font, max_width, spacing, allow_syllable=True))
        else:
            expanded.append(unit)
    return expanded


def lines_for(text, font, width, spacing=0, *, allow_hyphenation=False):
    """Bounded, word-preserving layout; explicit newlines remain paragraph breaks."""
    lines = []
    def length(value):
        return _spaced_length(font, value, spacing)
    for paragraph in text.replace('\t', '    ').split('\n'):
        units = _tokenize_paragraph(paragraph)
        if not units:
            lines.append(''); continue
        if allow_hyphenation:
            units = _expand_units_for_width(units, font, width, spacing, True)
        # Search balanced breaks for normal dialogue, greedy fallback for very
        # long input. Default path never splits an overlong Latin word to hide overflow.
        if len(units) > 128:
            line = ''
            for unit in units:
                if line and length((line+unit).rstrip()) > width:
                    lines.append(line.rstrip()); line = ''
                line += unit
            lines.append(line.rstrip()); continue
        costs = [(math.inf, math.inf)] * (len(units)+1)
        breaks = [0] * len(units)
        costs[-1] = (0, 0)
        for first in range(len(units)-1, -1, -1):
            candidate = ''
            for last in range(first, len(units)):
                candidate += units[last]
                measured = length(candidate.rstrip())
                if measured > width and last > first: break
                cost = (1+costs[last+1][0], (width-measured)**2+costs[last+1][1])
                if cost < costs[first]: costs[first], breaks[first] = cost, last+1
                if measured > width: break
        first = 0
        while first < len(units):
            last = breaks[first]
            lines.append(''.join(units[first:last]).rstrip()); first = last
    return lines


def _break_lines_variable_widths(text, font, line_widths, spacing=0, *, allow_hyphenation=False, len_cache=None):
    """Optimal balanced DP line-breaking across variable per-line contour widths."""
    num_lines = len(line_widths)
    if num_lines == 0:
        return None
    paragraphs = text.replace('\t', '    ').split('\n')
    max_w = max(line_widths)
    if max_w < 1:
        return None

    cache = len_cache if len_cache is not None else {}

    def measure_str(value):
        cached = cache.get(value)
        if cached is None:
            cached = _spaced_length(font, value, spacing)
            cache[value] = cached
        return cached

    def solve(target_hyph_w):
        tokens = []
        para_ends = set()
        for p_idx, para in enumerate(paragraphs):
            units = _tokenize_paragraph(para)
            if not units:
                tokens.append('')
            else:
                if allow_hyphenation:
                    units = _expand_units_for_width(units, font, max(1.0, target_hyph_w), spacing, True)
                tokens.extend(units)
            if p_idx < len(paragraphs) - 1:
                para_ends.add(len(tokens) - 1)

        m = len(tokens)
        if m == 0:
            return ['']
        if m > 96 or num_lines > 20 or len(paragraphs) > num_lines:
            return None

        # Precompute valid segment lengths once across all lines
        seg_widths = [[] for _ in range(m)]
        for first in range(m):
            if tokens[first] == '':
                continue
            cand = ''
            for last in range(first, m):
                if last > first and (last - 1) in para_ends:
                    break
                if tokens[last] == '':
                    break
                cand += tokens[last]
                trimmed = cand.rstrip()
                measured = measure_str(trimmed)
                if measured > max_w:
                    break
                seg_widths[first].append((last, measured, len(trimmed)))
                if last in para_ends:
                    break

        inf = float('inf')
        dp = [[(inf, -1)] * (m + 1) for _ in range(num_lines + 1)]
        dp[num_lines][m] = (0.0, m)

        for line_idx in range(num_lines - 1, -1, -1):
            avail = line_widths[line_idx]
            if avail < 1:
                continue
            dp_cur = dp[line_idx]
            dp_nxt = dp[line_idx + 1]
            for first in range(m):
                if tokens[first] == '':
                    if first in para_ends or first == m - 1:
                        nc = dp_nxt[first + 1][0]
                        if nc < dp_cur[first][0]:
                            dp_cur[first] = (nc, first + 1)
                    continue
                best_cost = dp_cur[first][0]
                best_end = dp_cur[first][1]
                for last, measured, trimmed_len in seg_widths[first]:
                    if measured > avail:
                        break
                    nc = dp_nxt[last + 1][0]
                    if nc < inf:
                        fill_gap = (avail - measured) / max(1.0, avail)
                        orphan_pen = 0.35 if (num_lines > 1 and trimmed_len <= 2 and last == m - 1) else 0.0
                        cost = fill_gap * fill_gap + orphan_pen + nc
                        if cost < best_cost:
                            best_cost = cost
                            best_end = last + 1
                dp_cur[first] = (best_cost, best_end)

        if dp[0][0][0] == inf:
            return None

        result = []
        cur = 0
        for line_idx in range(num_lines):
            nxt = dp[line_idx][cur][1]
            if nxt < 0:
                return None
            result.append(''.join(tokens[cur:nxt]).rstrip())
            cur = nxt
        return result if cur == m else None

    ans = solve(max_w)
    if ans is None and allow_hyphenation:
        # Retry with lower-quartile and narrowest contour widths so words that only fit the fattest row split cleanly for curved top/bottom rows
        sorted_w = sorted(line_widths)
        tried = {max_w}
        for target_w in (sorted_w[len(sorted_w) // 4], sorted_w[0]):
            if target_w < max_w - 1 and target_w not in tried:
                tried.add(target_w)
                ans = solve(target_w)
                if ans is not None:
                    break
    return ans


def _measure_lines(lines, font, spacing, stroke, line_height_mult):
    runs, boxes = [], []
    for line in lines:
        if not spacing or not line:
            runs.append([])
            boxes.append(font.getbbox(line, anchor='ls', stroke_width=stroke) if line else (0, 0, 0, 0))
            continue
        glyphs = clusters(line)
        cursor, run, bounds = 0.0, [], []
        for index, glyph in enumerate(glyphs):
            position = round(cursor)
            run.append((position, glyph))
            left, top, right, bottom = font.getbbox(glyph, anchor='ls', stroke_width=stroke)
            bounds.append((left+position, top, right+position, bottom))
            if index+1 < len(glyphs):
                following = glyphs[index+1]
                cursor += _spaced_advance(font, glyph, following, spacing)
        runs.append(run)
        boxes.append((min(box[0] for box in bounds), min(box[1] for box in bounds),
                      max(box[2] for box in bounds), max(box[3] for box in bounds)))
    ascent, descent = font.getmetrics()
    line_height = math.ceil((ascent + descent) * 1.08 * line_height_mult)
    first_top = min((index * line_height + box[1] for index, (line, box) in enumerate(zip(lines, boxes)) if line), default=0)
    max_bottom = max((index * line_height + box[3] for index, (line, box) in enumerate(zip(lines, boxes)) if line), default=0)
    height = int(math.ceil(max(0, max_bottom - first_top)))
    widest = int(math.ceil(max((box[2]-box[0] for box in boxes), default=0)))
    return boxes, line_height, widest, height, runs, first_top


def measure(text, name, size, width, style=None, *, allow_hyphenation=False):
    style = style or {}
    font = font_at(name, size)
    spacing, stroke = style.get('letter_spacing', 0), style.get('stroke_width', 0)
    lines = lines_for(text, font, max(1, width-2*stroke), spacing, allow_hyphenation=allow_hyphenation)
    boxes, line_height, widest, height, runs, first_top = _measure_lines(
        lines, font, spacing, stroke, style.get('line_height', 1)
    )
    if allow_hyphenation:
        longest_word = widest
    else:
        words = re.findall(r"[A-Za-z0-9À-ÖØ-öø-ÿ]+(?:['’\-][A-Za-z0-9À-ÖØ-öø-ÿ]+)*", text)
        longest_word = max((_spaced_length(font, word, spacing) + 2*stroke for word in words), default=0)
    return font, lines, boxes, line_height, widest, height, longest_word, runs, first_top


def fits(measured, width, height, rotation, offset):
    widest, total_height, longest = measured[4:7]
    if max(widest, longest) > width:
        return False
    radians = math.radians(rotation)
    c, s = abs(math.cos(radians)), abs(math.sin(radians))
    rotated_width = math.ceil(widest*c + total_height*s - 1e-9)
    rotated_height = math.ceil(widest*s + total_height*c - 1e-9)
    top = (height-rotated_height)//2 + offset
    return rotated_width <= width and 0 <= top and top+rotated_height <= height


def _fit_contour_at_size(text, name, size, contour, padding, style, alignment, offset, allow_hyphenation):
    """Attempt contour-aware diamond/oval layout at exact font size inside bubble mask."""
    font = font_at(name, size)
    spacing = style.get('letter_spacing', 0)
    stroke = style.get('stroke_width', 0)
    lh_mult = style.get('line_height', 1)
    ascent, descent = font.getmetrics()
    line_height = math.ceil((ascent + descent) * 1.08 * lh_mult)
    sample_box = font.getbbox('Ag!', anchor='ls', stroke_width=stroke)
    est_glyph_h = max(1, sample_box[3] - sample_box[1])

    spans = contour['spans']
    top_limit = contour['valid_top'] + padding
    bot_limit = contour['valid_bot'] - padding
    usable_h = bot_limit - top_limit + 1
    if usable_h < est_glyph_h:
        return None

    max_lines = min(18, max(1, (usable_h - est_glyph_h) // max(1, line_height) + 1))
    # Estimate minimum line count from text total width vs widest span
    total_single_w = _spaced_length(font, text.replace('\n', ' '), spacing) + 2 * stroke
    max_avail_w = max(1, contour['max_w'] - 2 * padding - 2 * stroke)
    min_lines = max(text.count('\n') + 1, int(math.ceil(total_single_w / max_avail_w)))
    if min_lines > max_lines:
        return None

    # Try small range of line counts starting from most compact up to extra lines for diamond shaping
    best_plan = None
    best_score = float('inf')
    hi_lines = min(max_lines, min_lines + (7 if allow_hyphenation else 5))
    len_cache = {}

    for num_lines in range(min_lines, hi_lines + 1):
        est_block_h = (num_lines - 1) * line_height + est_glyph_h
        if est_block_h > usable_h:
            break
        raw_top = round(contour['center_y'] - est_block_h * 0.5) + offset
        if offset == 0:
            block_top = max(top_limit, min(bot_limit - est_block_h + 1, raw_top))
        else:
            block_top = raw_top
            if block_top < top_limit or block_top + est_block_h - 1 > bot_limit:
                continue

        # Query guaranteed-safe horizontal spans for every line band
        line_spans = []
        avail_widths = []
        ok_bands = True
        for i in range(num_lines):
            ly0 = block_top + i * line_height
            ly1 = ly0 + est_glyph_h
            sp = _band_span(spans, ly0, ly1, padding)
            if sp is None or (sp[1] - sp[0] - 2 * stroke) < 4:
                ok_bands = False
                break
            line_spans.append(sp)
            avail_widths.append(sp[1] - sp[0] - 2 * stroke)
        if not ok_bands:
            continue

        lines = _break_lines_variable_widths(
            text, font, avail_widths, spacing, allow_hyphenation=allow_hyphenation, len_cache=len_cache
        )
        if not lines:
            continue

        # Measure exact inked glyph bounds and verify EVERY line strictly inside contour spans!
        boxes, exact_lh, widest, total_height, runs, first_top = _measure_lines(
            lines, font, spacing, stroke, lh_mult
        )
        if total_height <= 0:
            continue

        raw_exact_top = round(contour['center_y'] - total_height * 0.5) + offset
        if offset == 0:
            exact_top = max(top_limit, min(bot_limit - total_height + 1, raw_exact_top))
        else:
            exact_top = raw_exact_top
            if exact_top < top_limit or exact_top + total_height - 1 > bot_limit:
                continue

        # Re-verify every inked line's exact vertical rows and horizontal extent against clip spans
        exact_placements = []
        all_inside = True
        fill_ratios = []
        for idx, (line, box) in enumerate(zip(lines, boxes)):
            if not line:
                exact_placements.append((0, 0))
                continue
            baseline_y = round(exact_top + idx * exact_lh - first_top)
            ink_y0 = baseline_y + box[1] - 1
            ink_y1 = baseline_y + box[3] + 1
            sp = _band_span(spans, ink_y0, ink_y1, padding)
            if sp is None:
                all_inside = False
                break
            row_w = box[2] - box[0]
            span_l, span_r = sp
            span_w = span_r - span_l
            if row_w > span_w:
                all_inside = False
                break
            if alignment == 'left':
                x_ink = span_l
            elif alignment == 'right':
                x_ink = span_r - row_w
            else:
                # Prefer consistent center axis around bubble's main center_x, clamped cleanly inside [span_l, span_r]
                ideal = round(contour['center_x'] - row_w * 0.5)
                x_ink = max(span_l, min(span_r - row_w, ideal))
            exact_placements.append((x_ink - box[0], baseline_y))
            fill_ratios.append(row_w / max(1.0, span_w))

        if not all_inside:
            continue

        # Score favors fuller balanced lines and fewer wasted vertical breaks
        mean_fill = sum(fill_ratios) / max(1, len(fill_ratios))
        variance = sum((r - mean_fill) ** 2 for r in fill_ratios) / max(1, len(fill_ratios))
        score = num_lines * 0.08 + variance + (1.0 - mean_fill) * 0.35
        if score < best_score:
            best_score = score
            min_x = min((p[0] + b[0] for p, b, ln in zip(exact_placements, boxes, lines) if ln), default=0)
            max_x = max((p[0] + b[2] for p, b, ln in zip(exact_placements, boxes, lines) if ln), default=0)
            best_plan = {
                'font': font,
                'lines': lines,
                'boxes': boxes,
                'runs': runs,
                'placements': exact_placements,
                'widest': widest,
                'content_rect': [int(min_x), int(exact_top), max(0, int(max_x - min_x)), int(total_height)],
            }
    return best_plan


def _search_contour(text, name, low, high, contour, padding, style, alignment, offset, allow_hyphenation):
    best_size = None
    best_plan = None
    lo, hi = low, high
    while lo <= hi:
        mid = (lo + hi) // 2
        plan = _fit_contour_at_size(text, name, mid, contour, padding, style, alignment, offset, allow_hyphenation)
        if plan is not None:
            best_size = mid
            best_plan = plan
            lo = mid + 1
        else:
            hi = mid - 1
    if allow_hyphenation and best_size is not None:
        # Hyphenation thresholds can occasionally unlock +1..+2px cleanly when a word crosses a break boundary
        for probe in (best_size + 1, best_size + 2):
            if probe > high:
                break
            plan = _fit_contour_at_size(text, name, probe, contour, padding, style, alignment, offset, True)
            if plan is not None:
                best_size, best_plan = probe, plan
    return best_size, best_plan


def _ink_escapes_mask(canvas, mask_pixels):
    alpha = canvas.getchannel('A').tobytes()
    return any(a and not b for a, b in zip(alpha, mask_pixels))


def _draw_contour_plan(canvas, plan, color, stroke):
    draw = ImageDraw.Draw(canvas)
    font = plan['font']
    for line, run, (draw_x, baseline_y) in zip(plan['lines'], plan['runs'], plan['placements']):
        if not line:
            continue
        if run:
            for position, glyph in run:
                draw.text((round(draw_x + position), baseline_y), glyph, font=font, fill=color, anchor='ls', **stroke)
        else:
            draw.text((round(draw_x), baseline_y), line, font=font, fill=color, anchor='ls', **stroke)


def render(dialogue, clip=None):
    start = perf_counter()
    width, height = math.ceil(dialogue['width']), math.ceil(dialogue['height'])
    if width*height > 24_000_000:
        raise ValueError('Typography layer exceeds the native image pixel budget.')
    canvas = Image.new('RGBA', (width, height))
    style = typography_style(dialogue.get('style', {}))
    name, family, weight, warnings = resolve_font(dialogue['family'], dialogue['weight'], dialogue['text'], style.get('italic', False))
    if style.get('letter_spacing') and any(unicodedata.bidirectional(char) in ('R', 'AL') for char in dialogue['text']):
        style.pop('letter_spacing')
        warnings.append('Custom letter spacing is unavailable for RTL text; default shaping is retained.')
    italic = name == italic_font_faces().get(family, {}).get(weight)
    clip_mask = Image.open(BytesIO(base64.b64decode(clip))).convert('L') if clip else None
    padding = dialogue.get('padding', 8)
    size = dialogue['size']
    rotation, offset = style.get('rotation', 0), round(style.get('vertical_offset', 0))
    stroke = {'stroke_width': style.get('stroke_width', 0), 'stroke_fill': style.get('stroke_color', '#ffffff')}
    align = dialogue['alignment']

    # Fast path: Contour-Aware Diamond/Oval Layout when clipped to a real bubble interior (rotation == 0)
    if clip_mask is not None and rotation == 0 and dialogue['visible'] and dialogue['text']:
        contour = _contour_spans(clip_mask)
        if contour is not None:
            low = min(dialogue['minimum_size'], size) if dialogue['auto_fit'] else size
            high = size
            # Pass 1: Whole-word contour-aware fitting (always preferred!)
            chosen_size, chosen_plan = _search_contour(
                dialogue['text'], name, low, high, contour, padding, style, align, offset, allow_hyphenation=False
            )
            # Pass 2: Smart Hyphenation ONLY when auto_fit is ON and Pass 1 overflowed OR squeezed below readable comfort
            comfort_size = min(high, max(dialogue['minimum_size'] + 6, 15))
            if dialogue['auto_fit'] and (chosen_plan is None or chosen_size < comfort_size):
                hyph_size, hyph_plan = _search_contour(
                    dialogue['text'], name, low, high, contour, padding, style, align, offset, allow_hyphenation=True
                )
                if hyph_plan is not None and (chosen_plan is None or hyph_size >= (chosen_size or 0) + 2):
                    chosen_size, chosen_plan = hyph_size, hyph_plan

            # Verify zero ink escapes clip_mask (try 1px tighter padding/size if antialiased overhang occurs)
            while chosen_plan is not None:
                trial = Image.new('RGBA', (width, height))
                _draw_contour_plan(trial, chosen_plan, dialogue['color'], stroke)
                if not _ink_escapes_mask(trial, contour['pixels']):
                    canvas = trial
                    size = chosen_size
                    layout_width = max(1, int(math.ceil(chosen_plan['widest']))) if style.get('auto_width') else chosen_plan['content_rect'][2]
                    output = BytesIO(); canvas.save(output, format='PNG')
                    return {
                        'png': base64.b64encode(output.getvalue()).decode('ascii'),
                        'width': width,
                        'height': height,
                        'effectiveSize': size,
                        'resolvedFamily': family,
                        'resolvedWeight': weight,
                        'resolvedItalic': italic,
                        'layoutWidth': layout_width,
                        'overflow': False,
                        'warnings': warnings,
                        'contentRect': chosen_plan['content_rect'],
                        'durationMs': (perf_counter() - start) * 1000,
                    }
                # Rare 1px antialias overhang: step down 1px if auto_fit allows
                if dialogue['auto_fit'] and chosen_size > low:
                    chosen_size -= 1
                    chosen_plan = _fit_contour_at_size(
                        dialogue['text'], name, chosen_size, contour, padding + 1, style, align, offset, allow_hyphenation=True
                    )
                else:
                    chosen_plan = None

    # Fallback rectangle path (unclipped text boxes, rotated text, or ultra-long >96-word text)
    safe = best_horizontal_rectangle(clip_mask) if clip_mask is not None else (0, 0, width, height)
    x, y, w, h = safe
    x += padding; y += padding; w -= 2*padding; h -= 2*padding
    layout_width = max(0, w)
    overflow = False
    used_hyphenation = False
    if min(w, h) < 1:
        overflow = bool(dialogue['text'])
        warnings.append('No safe text area remains after padding; enlarge the box or reduce padding.')
    elif dialogue['visible'] and dialogue['text']:
        def _search_rect(allow_hyph):
            low, high = min(dialogue['minimum_size'], size), size
            selected = low
            if rotation:
                for candidate in range(high, low - 1, -1):
                    m_cand = measure(dialogue['text'], name, candidate, w, style, allow_hyphenation=allow_hyph)
                    if fits(m_cand, w, h, rotation, offset):
                        return candidate, m_cand, True
                m_low = measure(dialogue['text'], name, low, w, style, allow_hyphenation=allow_hyph)
                return low, m_low, fits(m_low, w, h, rotation, offset)
            best_m = None
            ok_any = False
            while low <= high:
                middle = (low + high) // 2
                m_cand = measure(dialogue['text'], name, middle, w, style, allow_hyphenation=allow_hyph)
                if fits(m_cand, w, h, rotation, offset):
                    selected, best_m, ok_any = middle, m_cand, True
                    low = middle + 1
                else:
                    high = middle - 1
            if best_m is None:
                best_m = measure(dialogue['text'], name, selected, w, style, allow_hyphenation=allow_hyph)
            return selected, best_m, ok_any

        if dialogue['auto_fit']:
            rect_size, measured, rect_ok = _search_rect(False)
            # Only try smart hyphenation on plain rect if whole-word failed to fit!
            if not rect_ok:
                hyph_size, hyph_m, hyph_ok = _search_rect(True)
                if hyph_ok:
                    rect_size, measured, rect_ok = hyph_size, hyph_m, True
                    used_hyphenation = True
            size = rect_size
        else:
            measured = measure(dialogue['text'], name, size, w, style, allow_hyphenation=False)

        font, lines, boxes, line_height, widest, total_height, longest_word, runs, first_top = measured
        overflow = not fits(measured, w, h, rotation, offset)
        if not used_hyphenation and longest_word > w:
            overflow = True
            warnings.append('An unbroken word exceeds the safe width. Words are not split; enlarge the box, reduce padding/font size, or add an intentional line break.')
        if not overflow:
            layout_width = max(1, int(math.ceil(widest))) if style.get('auto_width') else w
            block_width = max(1, int(math.ceil(widest))) if rotation else layout_width
            ink = Image.new('RGBA', (block_width, max(1, int(math.ceil(total_height)))))
            draw = ImageDraw.Draw(ink)
            for index, (line, box, run) in enumerate(zip(lines, boxes, runs)):
                if not line:
                    continue
                row_width = box[2]-box[0]
                left = {'left': 0, 'center': (block_width-row_width)//2, 'right': block_width-row_width}[align]-box[0]
                baseline_y = round(index * line_height - first_top)
                if run:
                    for position, glyph in run:
                        draw.text((round(left+position), baseline_y), glyph, font=font, fill=dialogue['color'], anchor='ls', **stroke)
                else:
                    draw.text((round(left), baseline_y), line, font=font, fill=dialogue['color'], anchor='ls', **stroke)
            if rotation:
                ink = ink.rotate(-rotation, resample=Image.Resampling.BICUBIC, expand=True)
                bounds = ink.getchannel('A').getbbox()
                if bounds: ink = ink.crop(bounds)
            top = (h-ink.height)//2 + offset
            overflow = ink.width > w or top < 0 or top+ink.height > h
            if not overflow:
                left = {'left': 0, 'center': (w-ink.width)//2, 'right': w-ink.width}[align]
                canvas.alpha_composite(ink, (x+left, y+top))
    if overflow:
        warnings.append('Text overflow: no safe layout fits at the current size/minimum. This layer is not rendered in preview/export; enlarge the box or reduce the size/padding. Full text remains editable.')
    output = BytesIO(); canvas.save(output, format='PNG')
    return {'png': base64.b64encode(output.getvalue()).decode('ascii'), 'width': width, 'height': height,
            'effectiveSize': size, 'resolvedFamily': family, 'resolvedWeight': weight, 'resolvedItalic': italic, 'layoutWidth': layout_width,
            'overflow': overflow, 'warnings': warnings, 'contentRect': [x, y, max(0, w), max(0, h)],
            'durationMs': (perf_counter()-start)*1000}
