"""Pure-Python archive (.cbz, .zip) and document (.pdf) page image importer."""
from __future__ import annotations

import base64
import io
import re
import zlib
from pathlib import Path
import zipfile

import cv2
import numpy as np
from PIL import Image, ImageOps

from .chapter import natural_key

ARCHIVE_IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp'}
ARCHIVE_CONTAINER_EXTS = {'.cbz', '.zip', '.pdf'}
MAX_ARCHIVE_PAGES = 200
MAX_ENTRY_BYTES = 50_000_000
MAX_ARCHIVE_UNCOMPRESSED = 600_000_000
MAX_PIXELS = 24_000_000
MAX_PDF_FILE_BYTES = 300_000_000


def _decode_image_bytes(raw: bytes) -> np.ndarray:
    """Decode encoded image bytes into a contiguous 3-channel BGR uint8 array with pixel bomb protection."""
    if not raw:
        raise ValueError('Image stream is empty.')
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            w, h = probe.size
            if min(w, h) < 1 or w * h > MAX_PIXELS:
                raise ValueError(f'Gambar melebihi batas aman {MAX_PIXELS:,} piksel ({w}x{h}).')
    except ValueError:
        raise
    except Image.DecompressionBombError as exc:
        raise ValueError(f'Gambar melebihi batas aman piksel: {exc}') from exc
    except Exception:
        pass

    arr = np.frombuffer(raw, np.uint8)
    decoded = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if decoded is not None and decoded.size > 0:
        if decoded.shape[0] * decoded.shape[1] > MAX_PIXELS:
            raise ValueError(f'Gambar melebihi batas aman {MAX_PIXELS:,} piksel.')
        if decoded.ndim == 2:
            return cv2.cvtColor(decoded, cv2.COLOR_GRAY2BGR)
        return np.ascontiguousarray(decoded)
    try:
        with Image.open(io.BytesIO(raw)) as img:
            w, h = img.size
            if min(w, h) < 1 or w * h > MAX_PIXELS:
                raise ValueError(f'Gambar melebihi batas aman {MAX_PIXELS:,} piksel ({w}x{h}).')
            rgb = ImageOps.exif_transpose(img).convert('RGB')
            bgr = cv2.cvtColor(np.asarray(rgb, dtype=np.uint8), cv2.COLOR_RGB2BGR)
            if bgr.size == 0:
                raise ValueError('Decoded image is empty.')
            return np.ascontiguousarray(bgr)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f'Could not decode image data: {exc}') from exc


def extract_zip_cbz_images(path: Path, *, max_pages: int = MAX_ARCHIVE_PAGES) -> list[tuple[str, np.ndarray]]:
    """Read PNG/JPG/WebP/BMP pages from a .cbz or .zip archive in natural order without disk extraction."""
    try:
        archive_ctx = zipfile.ZipFile(path, 'r')
    except zipfile.BadZipFile as exc:
        raise ValueError('Arsip CBZ/ZIP rusak atau tidak valid.') from exc

    with archive_ctx as archive:
        entries: list[zipfile.ZipInfo] = []
        for info in archive.infolist():
            if info.is_dir():
                continue
            norm = info.filename.replace('\\', '/').lstrip('/')
            if not norm or norm.startswith('__MACOSX/') or '/__MACOSX/' in norm:
                continue
            base = Path(norm).name
            if not base or base.startswith('.'):
                continue
            if Path(base).suffix.lower() not in ARCHIVE_IMAGE_EXTS:
                continue
            entries.append(info)

        if not entries:
            raise ValueError('Tidak ada gambar PNG/JPG/WebP ditemukan di dalam arsip.')

        entries.sort(key=lambda info: natural_key(info.filename.replace('\\', '/')))
        if len(entries) > max_pages:
            raise ValueError(f'Arsip melebihi batas {max_pages} halaman.')

        total_bytes = 0
        used_names: set[str] = set()
        pages: list[tuple[str, np.ndarray]] = []
        for idx, info in enumerate(entries, start=1):
            if info.file_size > MAX_ENTRY_BYTES:
                raise ValueError(f'Halaman "{info.filename}" melebihi batas ukuran 50 MB.')

            try:
                with archive.open(info, 'r') as stream:
                    raw = stream.read(MAX_ENTRY_BYTES + 1)
            except (RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error) as exc:
                raise ValueError(f'Gagal membaca "{info.filename}" dari arsip (terenkripsi atau rusak): {exc}') from exc
            if len(raw) > MAX_ENTRY_BYTES:
                raise ValueError(f'Halaman "{info.filename}" melebihi batas ukuran 50 MB.')
            total_bytes += len(raw)
            if total_bytes > MAX_ARCHIVE_UNCOMPRESSED:
                raise ValueError('Ukuran total isi arsip melebihi batas aman.')

            bgr = _decode_image_bytes(raw)
            base_name = Path(info.filename.replace('\\', '/')).name
            if base_name in used_names:
                stem = Path(base_name).stem
                ext = Path(base_name).suffix
                candidate = f'{idx:03d}_{stem}{ext}'
                while candidate in used_names:
                    idx += 1
                    candidate = f'{idx:03d}_{stem}{ext}'
                base_name = candidate
            used_names.add(base_name)
            pages.append((base_name, bgr))

        return pages


def _split_pdf_stream(obj_body: bytes) -> tuple[bytes, bytes | None]:
    """Split a PDF object body into its dictionary bytes and raw stream payload if present."""
    match = re.search(rb'\bstream\r?\n', obj_body)
    if not match:
        return obj_body, None
    header = obj_body[:match.start()]
    start = match.end()

    length_match = re.search(rb'/Length\s+(\d+)(?!\s+\d+\s+R)\b', header)
    if length_match:
        declared = int(length_match.group(1))
        if start + declared <= len(obj_body):
            endstream_tail = obj_body[start + declared:start + declared + 32]
            if re.match(rb'\r?\n?endstream', endstream_tail):
                return header, obj_body[start:start + declared]

    end_idx = obj_body.rfind(b'endstream', start)
    if end_idx < 0:
        return header, obj_body[start:]
    payload = obj_body[start:end_idx]
    if payload.endswith(b'\r\n'):
        payload = payload[:-2]
    elif payload.endswith(b'\n') or payload.endswith(b'\r'):
        payload = payload[:-1]
    return header, payload


def _parse_pdf_filters(header: bytes) -> list[str]:
    arr_match = re.search(rb'/Filter\s*\[([^\]]+)\]', header, re.S)
    if arr_match:
        return [m.decode('ascii', errors='ignore') for m in re.findall(rb'/([A-Za-z0-9]+)', arr_match.group(1))]
    single_match = re.search(rb'/Filter\s*/([A-Za-z0-9]+)', header)
    if single_match:
        return [single_match.group(1).decode('ascii', errors='ignore')]
    return []


def _unfilter_png_rows(raw: bytes, width: int, height: int, channels: int) -> bytes:
    """Undo PNG row-predictor filtering commonly used in PDF FlateDecode image streams."""
    bpp = channels
    stride = width * bpp
    row_size = stride + 1
    if len(raw) < height * row_size:
        raise ValueError('Predicted PDF stream is truncated.')
    out = bytearray(height * stride)
    prev = bytearray(stride)

    for row in range(height):
        src_off = row * row_size
        dst_off = row * stride
        ftype = raw[src_off]
        src_row = raw[src_off + 1:src_off + row_size]
        cur = bytearray(stride)
        if ftype == 0:
            cur[:] = src_row
        elif ftype == 1:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (src_row[i] + left) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                cur[i] = (src_row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                cur[i] = (src_row[i] + ((left + up) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (src_row[i] + pr) & 0xFF
        else:
            cur[:] = src_row
        out[dst_off:dst_off + stride] = cur
        prev = cur
    return bytes(out)


def _resolve_pdf_channels(header: bytes, objects: dict[int, bytes]) -> str:
    if re.search(rb'/DeviceCMYK\b', header):
        return 'CMYK'
    if re.search(rb'/DeviceGray\b', header):
        return 'L'
    if re.search(rb'/DeviceRGB\b', header):
        return 'RGB'
    icc_match = re.search(rb'/ColorSpace\s*\[\s*/ICCBased\s+(\d+)\s+\d+\s+R', header)
    if icc_match:
        icc_obj = objects.get(int(icc_match.group(1)), b'')
        n_match = re.search(rb'/N\s+(\d+)', icc_obj)
        if n_match:
            n_ch = int(n_match.group(1))
            if n_ch == 1:
                return 'L'
            if n_ch == 4:
                return 'CMYK'
    if re.search(rb'/ColorSpace\s*\[\s*/Indexed\b', header):
        return 'RGB'
    return 'RGB'


def _decode_pdf_image_object(header: bytes, stream: bytes, objects: dict[int, bytes]) -> np.ndarray:
    filters = _parse_pdf_filters(header)
    data = stream
    encoded_image_ready = False

    for flt in filters:
        if flt in ('ASCIIHexDecode', 'AHx'):
            hex_clean = re.sub(rb'[^0-9A-Fa-f]', b'', data.split(b'>', 1)[0])
            if len(hex_clean) % 2 == 1:
                hex_clean += b'0'
            data = bytes.fromhex(hex_clean.decode('ascii'))
        elif flt in ('ASCII85Decode', 'A85'):
            clean = data.lstrip()
            if clean.startswith(b'<~'):
                clean = clean[2:]
            clean = clean.split(b'~>', 1)[0]
            data = base64.a85decode(clean, adobe=False)
        elif flt in ('FlateDecode', 'Fl'):
            decompressor = zlib.decompressobj()
            data = decompressor.decompress(data, MAX_ENTRY_BYTES + 1)
            if len(data) > MAX_ENTRY_BYTES or decompressor.unconsumed_tail:
                raise ValueError('PDF FlateDecode stream exceeds safe size limit.')
        elif flt in ('DCTDecode', 'DCT', 'JPXDecode'):
            encoded_image_ready = True
            break
        else:
            raise ValueError(f'Unsupported PDF image filter: {flt}')

    if encoded_image_ready:
        return _decode_image_bytes(data)

    w_match = re.search(rb'/Width\s+(\d+)', header)
    h_match = re.search(rb'/Height\s+(\d+)', header)
    if not w_match or not h_match:
        return _decode_image_bytes(data)
    width = int(w_match.group(1))
    height = int(h_match.group(1))
    if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
        raise ValueError('Invalid or oversized PDF image dimensions.')

    mode = _resolve_pdf_channels(header, objects)
    channels = 1 if mode == 'L' else (4 if mode == 'CMYK' else 3)

    pred_match = re.search(rb'/Predictor\s+(\d+)', header)
    if pred_match and 10 <= int(pred_match.group(1)) <= 15:
        data = _unfilter_png_rows(data, width, height, channels)

    bpc_match = re.search(rb'/BitsPerComponent\s+(\d+)', header)
    bpc = int(bpc_match.group(1)) if bpc_match else 8
    if bpc != 8:
        raise ValueError(f'Unsupported BitsPerComponent={bpc} in PDF image.')

    expected_len = width * height * channels
    if len(data) < expected_len:
        raise ValueError('Decoded PDF raster data is smaller than expected.')
    raw_pixels = data[:expected_len]
    img = Image.frombytes(mode, (width, height), raw_pixels)
    if mode != 'RGB':
        img = img.convert('RGB')
    return np.ascontiguousarray(cv2.cvtColor(np.asarray(img, dtype=np.uint8), cv2.COLOR_RGB2BGR))


def _collect_ordered_pdf_image_ids(objects: dict[int, bytes]) -> list[int]:
    """Traverse PDF page tree to gather image XObject IDs in reading page order."""
    ordered: list[int] = []
    visited_nodes: set[int] = set()

    def _xobjects_from_dict(dict_bytes: bytes) -> list[int]:
        ids: list[int] = []
        inline_xobj = re.search(rb'/XObject\s*<<(.*?)>>', dict_bytes, re.S)
        if inline_xobj:
            for ref in re.findall(rb'(\d+)\s+\d+\s+R', inline_xobj.group(1)):
                ids.append(int(ref))
        ind_xobj = re.search(rb'/XObject\s+(\d+)\s+\d+\s+R', dict_bytes)
        if ind_xobj:
            xobj_body = objects.get(int(ind_xobj.group(1)), b'')
            for ref in re.findall(rb'(\d+)\s+\d+\s+R', xobj_body):
                ids.append(int(ref))
        return ids

    def _visit(obj_id: int) -> None:
        if obj_id in visited_nodes:
            return
        visited_nodes.add(obj_id)
        body = objects.get(obj_id)
        if not body:
            return
        if re.search(rb'/Type\s*/Pages\b', body):
            kids_match = re.search(rb'/Kids\s*\[([^\]]+)\]', body, re.S)
            if kids_match:
                for kid in re.findall(rb'(\d+)\s+\d+\s+R', kids_match.group(1)):
                    _visit(int(kid))
            return
        if re.search(rb'/Type\s*/Page\b', body):
            res_ind = re.search(rb'/Resources\s+(\d+)\s+\d+\s+R', body)
            if res_ind:
                res_body = objects.get(int(res_ind.group(1)), b'')
                ordered.extend(_xobjects_from_dict(res_body))
            else:
                ordered.extend(_xobjects_from_dict(body))

    root_pages = [
        oid for oid, body in objects.items()
        if re.search(rb'/Type\s*/Pages\b', body) and not re.search(rb'/Parent\s+\d+\s+\d+\s+R', body)
    ]
    if not root_pages:
        root_pages = [oid for oid, body in objects.items() if re.search(rb'/Type\s*/Pages\b', body)]
    for root_id in root_pages[:1]:
        _visit(root_id)

    image_ids: list[int] = []
    seen_imgs: set[int] = set()
    for oid in ordered:
        body = objects.get(oid, b'')
        if oid not in seen_imgs and re.search(rb'/Subtype\s*/Image\b', body):
            seen_imgs.add(oid)
            image_ids.append(oid)

    if not image_ids:
        for oid, body in objects.items():
            if oid not in seen_imgs and re.search(rb'/Subtype\s*/Image\b', body):
                seen_imgs.add(oid)
                image_ids.append(oid)
    return image_ids


def extract_pdf_images(path: Path, *, max_pages: int = MAX_ARCHIVE_PAGES) -> list[tuple[str, np.ndarray]]:
    """Extract PDF pages into BGR arrays using PyMuPDF/pypdfium2 when available or pure-Python XObject parsing."""
    stem = re.sub(r'[^A-Za-z0-9._-]+', '_', path.stem).strip('._-') or 'document'

    try:
        import fitz  # type: ignore
        pages: list[tuple[str, np.ndarray]] = []
        with fitz.open(str(path)) as doc:
            if len(doc) > max_pages:
                raise ValueError(f'PDF melebihi batas {max_pages} halaman.')
            for idx, page in enumerate(doc, start=1):
                pix = page.get_pixmap(dpi=150, alpha=False)
                if pix.width * pix.height > MAX_PIXELS:
                    raise ValueError(f'Halaman PDF {idx} melebihi batas aman {MAX_PIXELS:,} piksel.')
                arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR) if pix.n >= 3 else cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
                pages.append((f'{stem}_p{idx:03d}.png', np.ascontiguousarray(bgr)))
        if pages:
            return pages
    except ImportError:
        pass

    try:
        import pypdfium2 as pdfium  # type: ignore
        pdf = pdfium.PdfDocument(str(path))
        if len(pdf) > max_pages:
            raise ValueError(f'PDF melebihi batas {max_pages} halaman.')
        pages = []
        for idx in range(len(pdf)):
            page = pdf[idx]
            pil_img = page.render(scale=150 / 72).to_pil().convert('RGB')
            bgr = cv2.cvtColor(np.asarray(pil_img, dtype=np.uint8), cv2.COLOR_RGB2BGR)
            pages.append((f'{stem}_p{idx + 1:03d}.png', np.ascontiguousarray(bgr)))
        if pages:
            return pages
    except ImportError:
        pass

    if path.stat().st_size > MAX_PDF_FILE_BYTES:
        raise ValueError('Berkas PDF melebihi batas 300 MB.')
    raw_pdf = path.read_bytes()

    objects: dict[int, bytes] = {}
    for match in re.finditer(rb'(?:^|[\r\n])\s*(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b', raw_pdf, re.S):
        objects[int(match.group(1))] = match.group(2)

    image_ids = _collect_ordered_pdf_image_ids(objects)
    decoded_images: list[np.ndarray] = []
    for oid in image_ids:
        header, stream = _split_pdf_stream(objects[oid])
        if stream is None:
            continue
        if re.search(rb'/ImageMask\s+true\b', header):
            continue
        try:
            img = _decode_pdf_image_object(header, stream, objects)
            decoded_images.append(img)
            if sum(1 for item in decoded_images if min(item.shape[:2]) >= 64) > max_pages:
                raise ValueError(f'PDF melebihi batas {max_pages} halaman.')
        except ValueError as exc:
            if 'melebihi batas' in str(exc):
                raise
            continue
        except Exception:
            continue

    if not decoded_images:
        raise ValueError('Tidak ada halaman gambar yang dapat diekstrak dari PDF ini.')

    large_images = [img for img in decoded_images if min(img.shape[:2]) >= 64]
    selected = large_images or decoded_images
    if len(selected) > max_pages:
        raise ValueError(f'PDF melebihi batas {max_pages} halaman.')

    return [(f'{stem}_p{idx:03d}.png', img) for idx, img in enumerate(selected, start=1)]


def extract_archive_pages(path: Path, original_name: str = '', *, max_pages: int = MAX_ARCHIVE_PAGES) -> list[tuple[str, np.ndarray]]:
    """Dispatch archive or PDF containers (.cbz, .zip, .pdf) into ordered (filename, bgr_ndarray) pages."""
    ext = Path(original_name or path.name).suffix.lower()
    if ext in ('.cbz', '.zip'):
        return extract_zip_cbz_images(path, max_pages=max_pages)
    if ext == '.pdf':
        return extract_pdf_images(path, max_pages=max_pages)
    raise ValueError(f'Format kontainer tidak didukung: {ext or path.name}')
