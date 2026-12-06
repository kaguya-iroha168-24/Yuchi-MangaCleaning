"""Regression tests for P0-P1 fixes across backend, PCD, translation, I/O, OCR, and chapter lifecycle."""
from io import BytesIO
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import zipfile

import cv2
import numpy as np
from fastapi.testclient import TestClient

from backend import main
from backend.system_telemetry import reveal_path_in_explorer
from backend.translation import OpenAICompatible
from mangaclean.core.bubble_detector import Bubble
from mangaclean.core.dialogue import Dialogue
from mangaclean.core.manga_inpaint import _run_lama_patch
from mangaclean.core.region_graph import RegionGraph, TextRegion
from mangaclean.core.text_cleaning import AUTO, _background_samples, restore_text
from mangaclean.services.archive_io import MAX_ENTRY_BYTES, _decode_pdf_image_object, extract_zip_cbz_images
from mangaclean.services.chapter import Chapter, chapter_manifest
from mangaclean.services.ocr import AutoOCRProvider, OCRUnavailable, PPOCRv4EnglishProvider, WindowsOCRProvider
from mangaclean.services.ogkalu_text import _is_plausible_text_box
from mangaclean.services.project_io import load_project, save_project


def _make_simple_page(h=160, w=200):
    img = np.full((h, w, 3), 255, np.uint8)
    cv2.rectangle(img, (20, 20), (160, 120), (0, 0, 0), 2)
    cv2.putText(img, 'HELLO', (38, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
    ok, png = cv2.imencode('.png', img)
    assert ok
    return img, png.tobytes()


class P0BackendAndChapterTests(unittest.TestCase):
    def setUp(self):
        cfg_file = main.CACHE / 'test_p0_p1_translation_config.json'
        cfg_file.unlink(missing_ok=True)
        cfg_patch = patch('backend.translation._config_file_path', return_value=cfg_file)
        cfg_patch.start()
        self.addCleanup(cfg_patch.stop)
        self.addCleanup(lambda: cfg_file.unlink(missing_ok=True))
        self.client = TestClient(main.app)
        self.headers = {'Authorization': 'Bearer ' + main.TOKEN}
        with main.store.lock:
            main.store.job = None
            old = getattr(main.store, 'chapter', None)
            main.store.chapter = None
            if old is not None and hasattr(old, 'close'):
                old.close()
            main.store.document = None
            main.store.undo.clear()
            main.store.redo.clear()
            main.store.preview = None

    def test_open_path_opens_mangaclean_chapter_and_rejects_corrupt_422(self):
        img, png = _make_simple_page()
        res = self.client.post(
            '/v1/pages/import?discard=true',
            headers=self.headers,
            files=[
                ('files', ('p1.png', BytesIO(png), 'image/png')),
                ('files', ('p2.png', BytesIO(png), 'image/png')),
            ],
        )
        self.assertEqual(res.status_code, 200, res.text)
        # Clean page 1 working pixels so we can also verify reopened working image isn't reverted to source
        with main.store.lock:
            main.store.document.working[40:90, 35:140] = 255
            main.store.document.revision += 1
            main.store.document.dirty = True
        with TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'chapter_test.mangaclean'
            with main.store.lock:
                main.store.chapter.save(main.store, pkg)
                self.assertTrue(all(not d.dirty for d in main.store.chapter._doc_cache.values()))
            # Open via /v1/open-path (previously raised NameError: chapter_manifest)
            opened = self.client.post('/v1/open-path', headers=self.headers, json={'path': str(pkg), 'discard': True})
            self.assertEqual(opened.status_code, 200, opened.text)
            page_id = opened.json()['document']['pageId']
            # Verify working image reflects cleaned pixels even when reopened at revision=0
            img_res = self.client.get(f'/v1/pages/{page_id}/image/working', headers=self.headers)
            self.assertEqual(img_res.status_code, 200)
            decoded = cv2.imdecode(np.frombuffer(img_res.content, np.uint8), cv2.IMREAD_COLOR)
            self.assertGreater(float(decoded[55:85, 45:130].mean()), 250.0)

            # Corrupt file returns 422 instead of 500
            bad = Path(tmp) / 'broken.mangaclean'
            bad.write_bytes(b'not a zip file')
            bad_res = self.client.post('/v1/open-path', headers=self.headers, json={'path': str(bad), 'discard': True})
            self.assertEqual(bad_res.status_code, 422)
            self.assertIsNone(chapter_manifest(bad))

    def test_page_resize_updates_fingerprint_clamps_regions_and_undo_restores_source_and_healed_mask(self):
        img, png = _make_simple_page(160, 200)
        res = self.client.post(
            '/v1/pages/import?discard=true',
            headers=self.headers,
            files=[
                ('files', ('p1.png', BytesIO(png), 'image/png')),
                ('files', ('p2.png', BytesIO(png), 'image/png')),
            ],
        )
        self.assertEqual(res.status_code, 200, res.text)
        with main.store.lock:
            doc = main.store.document
            doc.healed_mask = np.zeros(doc.source.shape[:2], np.uint8)
            doc.healed_mask[10:20, 10:20] = 255
            interior = np.full((100, 140), 255, np.uint8)
            bubble = Bubble((20, 20, 140, 100), interior, np.zeros_like(interior), text_regions=((22, 22, 136, 96),))
            doc.bubbles = [bubble]
            doc.region_graph.add(TextRegion((30, 30, 80, 40), bubble_id=bubble.id))

        # Resize inside a chapter flushes immediately — previously crashed HTTP 500 on source_sha256 mismatch
        resized = self.client.post('/v1/page/resize', headers=self.headers, json={'width': 100, 'height': 80, 'scope': 'page'})
        self.assertEqual(resized.status_code, 200, resized.text)
        self.assertEqual((resized.json()['document']['width'], resized.json()['document']['height']), (100, 80))

        # Project save after resize succeeds
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / 'resized.mangaclean'
            with main.store.lock:
                save_project(out, main.store.document.snapshot(), overwrite=True)
            loaded = load_project(out)
            self.assertEqual(loaded['source'].shape[:2], (80, 100))
            self.assertIsNotNone(loaded['healed_mask'])
            self.assertEqual(loaded['healed_mask'].shape, (80, 100))

        # Undo restores both source/working dimensions AND healed_mask dimensions and flags sourceChanged
        undone = self.client.post('/v1/undo', headers=self.headers)
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertTrue(undone.json()['sourceChanged'])
        self.assertEqual((undone.json()['document']['width'], undone.json()['document']['height']), (200, 160))
        with main.store.lock:
            self.assertEqual(main.store.document.healed_mask.shape, (160, 200))

    def test_delete_text_region_respects_lock_and_unlinks_dialogues_for_save(self):
        _, png = _make_simple_page()
        self.client.post('/v1/open?discard=true', headers=self.headers, files={'file': ('p.png', BytesIO(png), 'image/png')})
        created = self.client.post('/v1/text-regions', headers=self.headers, json={'rect': [30, 30, 110, 70], 'text': 'HELLO'})
        self.assertEqual(created.status_code, 200)
        rid = created.json()['document']['textRegions'][0]['id']
        d_res = self.client.post('/v1/dialogues', headers=self.headers, json={
            'text': 'HALO', 'source_region_id': rid, 'x': 30, 'y': 30, 'width': 100, 'height': 60,
        })
        self.assertEqual(d_res.status_code, 200, d_res.text)
        did = d_res.json()['document']['dialogues'][0]['id']

        # Lock dialogue -> deleting text region must be blocked (409)
        with main.store.lock:
            main.store.document.dialogues[0].locked = True
        blocked = self.client.post(f'/v1/text-regions/{rid}/delete', headers=self.headers)
        self.assertEqual(blocked.status_code, 409)

        # Unlock -> delete succeeds, unlinks source_region_id, and save_project succeeds
        with main.store.lock:
            main.store.document.dialogues[0].locked = False
        deleted = self.client.post(f'/v1/text-regions/{rid}/delete', headers=self.headers)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertIsNone(deleted.json()['document']['dialogues'][0]['source_region_id'])
        with TemporaryDirectory() as tmp:
            with main.store.lock:
                save_project(Path(tmp) / 'after_delete.mangaclean', main.store.document.snapshot())

    def test_cross_provider_api_key_is_never_leaked_or_reused(self):
        # Save a Gemini key
        cfg = self.client.post('/v1/translation/settings', headers=self.headers, json={
            'providerName': 'gemini',
            'model': 'gemini-2.5-flash',
            'key': 'AIzaSyFakeSecretGeminiKey1234567890',
            'skipVerify': True,
        })
        self.assertEqual(cfg.status_code, 200, cfg.text)

        # Trying to test / discover / configure OpenAI without providing an OpenAI key must fail BEFORE network
        try:
            with patch('backend.translation.http.client.HTTPSConnection') as conn:
                t_res = self.client.post('/v1/translation/test', headers=self.headers, json={'providerName': 'openai', 'model': 'gpt-4o-mini'})
                m_res = self.client.post('/v1/translation/models', headers=self.headers, json={'providerName': 'openai'})
                s_res = self.client.post('/v1/translation/settings', headers=self.headers, json={
                    'providerName': 'openai', 'model': 'gpt-4o-mini',
                })
                s_skip = self.client.post('/v1/translation/settings', headers=self.headers, json={
                    'providerName': 'openai', 'model': 'gpt-4o-mini', 'skipVerify': True,
                })
                self.assertEqual(t_res.status_code, 409)
                self.assertEqual(m_res.status_code, 409)
                self.assertEqual(s_res.status_code, 422)
                self.assertEqual(s_skip.status_code, 200)
                self.assertFalse(s_skip.json()['configured'])
                # Switching with skipVerify cleared the old key rather than copying it to OpenAI
                t_after = self.client.post('/v1/translation/test', headers=self.headers, json={'providerName': 'openai', 'model': 'gpt-4o-mini'})
                self.assertEqual(t_after.status_code, 409)
                conn.assert_not_called()
        finally:
            self.client.post('/v1/translation/settings', headers=self.headers, json={
                'providerName': 'gemini', 'model': 'gemini-2.5-flash', 'key': '', 'skipVerify': True,
            })
            self.client.post('/v1/translation/settings', headers=self.headers, json={'clear': True})

    def test_openai_retry_429_reasoning_payload_and_empty_translation_handling(self):
        adapter = OpenAICompatible(model='o3-mini', key='sk-test-openai-key', provider_kind='openai', target_lang='Indonesian')
        rate_limited = Mock(status=429)
        rate_limited.getheader.return_value = '0.2'
        rate_limited.read.return_value = b'{"error":{"message":"rate limited"}}'
        ok_resp = Mock(status=200)
        ok_resp.read.return_value = json.dumps({
            'choices': [{'message': {'content': '[{"id":0,"text":"Halo"},{"id":1,"text":""}]'}}]
        }).encode()
        with patch('backend.translation.http.client.HTTPSConnection') as conn, patch('backend.translation.time.sleep') as sleeper:
            conn.return_value.getresponse.side_effect = [rate_limited, ok_resp]
            res = adapter.translate(['Hi', '...'])
            self.assertEqual(res, ['Halo', ''])
            sleeper.assert_called_once()
            sent = json.loads(conn.return_value.request.call_args.args[2])
            self.assertIn('max_completion_tokens', sent)
            self.assertNotIn('max_tokens', sent)
            self.assertNotIn('temperature', sent)


class P1PcdInpaintingOcrAndSecurityTests(unittest.TestCase):
    def test_background_samples_never_returns_white_uniform_on_dark_or_halftone(self):
        # 1. Pure black bubble with white text
        black_img = np.full((120, 120, 3), 15, np.uint8)
        mask = np.zeros((120, 120), np.uint8)
        mask[50:70, 40:80] = 255
        samples, uniform = _background_samples(black_img, mask, None)
        self.assertFalse(uniform)
        self.assertEqual(len(samples), 0)
        res = restore_text(black_img, mask, AUTO)
        self.assertNotEqual(res.method, 'White Bubble Clean')

        # 2. 50% B&W halftone screentone
        tone = np.zeros((120, 120, 3), np.uint8)
        tone[::2, ::2] = 255
        tone[1::2, 1::2] = 255
        _, tone_uniform = _background_samples(tone, mask, None)
        self.assertFalse(tone_uniform)

    def test_lama_patch_preserves_color_padding_and_dark_panel_scale(self):
        class Fake255Session:
            def __init__(self):
                self.seen_inputs = []
            def run(self, _, feeds):
                img_t = feeds['image']
                self.seen_inputs.append(img_t.copy())
                return [img_t * 255.0]

        import mangaclean.core.manga_inpaint as mi
        mi._LAMA_OUTPUT_IS_UNIT = None
        sess = Fake255Session()
        # First pass with bright colored blue/red patch calibrates [0,255] scale and tests colored padding
        color_patch = np.full((64, 64, 3), (200, 40, 10), np.uint8)  # vivid blue BGR
        mask = np.zeros((64, 64), np.uint8)
        mask[20:40, 20:40] = 255
        out_color = _run_lama_patch(sess, 'image', 'mask', color_patch, mask, target=128)
        self.assertFalse(mi._LAMA_OUTPUT_IS_UNIT)
        # Padded corner in input tensor must match RGB=(10,40,200)/255, NOT monochrome scalar
        padded_corner = sess.seen_inputs[0][0, :, 0, 0] * 255.0
        self.assertAlmostEqual(float(padded_corner[2]), 200.0, delta=2.0)
        self.assertAlmostEqual(float(padded_corner[0]), 10.0, delta=2.0)

        # Second pass on near-black panel (max=1) must NOT blow up to 255
        dark_patch = np.full((64, 64, 3), 1, np.uint8)
        out_dark = _run_lama_patch(sess, 'image', 'mask', dark_patch, mask, target=128)
        self.assertLessEqual(int(out_dark.max()), 5)
        mi._LAMA_OUTPUT_IS_UNIT = None

    def test_windows_ocr_command_has_bypass_and_auto_ocr_keeps_short_english(self):
        cmd = WindowsOCRProvider().command({'device': 'cpu'})
        self.assertIn('-ExecutionPolicy', cmd)
        self.assertIn('Bypass', cmd)

        crop = np.full((40, 80, 3), 255, np.uint8)
        crop[10:30, 20:60] = 0
        import threading
        with patch.object(PPOCRv4EnglishProvider, 'recognize', side_effect=OCRUnavailable('test fallback')), \
             patch.object(WindowsOCRProvider, 'recognize', return_value={'text': 'NO!', 'provider': 'windows_ocr'}), \
             patch('mangaclean.services.ocr.MangaOCRProvider.recognize') as ja_ocr:
            res = AutoOCRProvider().recognize(crop, {'timeout_seconds': 30, 'device': 'cpu'}, threading.Event())
            self.assertEqual(res['text'], 'NO!')
            ja_ocr.assert_not_called()

    def test_archive_io_ascii85_and_oversized_pixel_bomb_rejection(self):
        # ASCII85Decode previously failed 100% because adobe=True required ~> after stripping ~>
        raw_img = np.full((16, 16, 3), 120, np.uint8)
        header = b'<</Subtype /Image /Width 16 /Height 16 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /ASCII85Decode>>'
        # Standard PDF stream (no '<~', trailing '~>')
        pdf_a85 = base64.a85encode(raw_img.tobytes(), adobe=False) + b'~>'
        self.assertEqual(_decode_pdf_image_object(header, pdf_a85, {}).shape, (16, 16, 3))
        # Adobe-framed '<~...~>' stream
        adobe_a85 = base64.a85encode(raw_img.tobytes(), adobe=True)
        self.assertEqual(_decode_pdf_image_object(header, adobe_a85, {}).shape, (16, 16, 3))

        # Oversized PDF header dimensions rejected before allocation
        bomb_header = b'<</Subtype /Image /Width 10000 /Height 10000 /ColorSpace /DeviceRGB /BitsPerComponent 8>>'
        with self.assertRaises(ValueError):
            _decode_pdf_image_object(bomb_header, b'', {})

    def test_reveal_path_never_uses_shell_true(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / 'Spice & Wolf.png'
            p.write_bytes(b'x')
            with patch('backend.system_telemetry.subprocess.Popen') as popen:
                ok = reveal_path_in_explorer(str(p))
                self.assertTrue(ok)
                popen.assert_called_once()
                args, kwargs = popen.call_args
                self.assertIsInstance(args[0], list)
                self.assertFalse(kwargs.get('shell', False))

    def test_image_io_exif_orientation_and_webp_roundtrip(self):
        from PIL import Image
        from mangaclean.services.image_io import read_image, write_image
        with TemporaryDirectory() as tmp:
            # 60x30 JPEG with EXIF Orientation=6 (90 CW) should decode as 30x60 (height=60, width=30)
            jpg_path = Path(tmp) / 'rotated.jpg'
            im = Image.new('RGB', (60, 30), (20, 40, 200))
            exif = im.getexif()
            exif[274] = 6
            im.save(jpg_path, format='JPEG', exif=exif.tobytes())
            decoded = read_image(jpg_path)
            self.assertEqual(decoded.shape[:2], (60, 30))

            webp_path = Path(tmp) / 'out.webp'
            write_image(webp_path, decoded, overwrite=True)
            self.assertTrue(webp_path.is_file())
            self.assertEqual(read_image(webp_path).shape[:2], (60, 30))

    def test_export_studio_flat_deduplicates_colliding_stems(self):
        from backend.export_studio import FlatImageOptions, StudioExportRequest, execute_studio_export
        _, png = _make_simple_page()
        client = TestClient(main.app)
        headers = {'Authorization': 'Bearer ' + main.TOKEN}
        res = client.post(
            '/v1/pages/import?discard=true',
            headers=headers,
            files=[
                ('files', ('01.png', BytesIO(png), 'image/png')),
                ('files', ('01.jpg', BytesIO(png), 'image/png')),
            ],
        )
        self.assertEqual(res.status_code, 200, res.text)
        with TemporaryDirectory() as tmp:
            req = StudioExportRequest(
                format='flat',
                scope='all',
                destinationDir=tmp,
                flat=FlatImageOptions(target='cleaned', imageFormat='png', namingPattern='original'),
            )
            with main.store.lock:
                receipt = execute_studio_export(main.store, Path(tmp), req)
            self.assertEqual(receipt['count'], 2)
            paths = [Path(f['path']) for f in receipt['files']]
            self.assertEqual(len({p.name.lower() for p in paths}), 2)
            self.assertTrue(all(p.is_file() for p in paths))

    def test_jpeg_preview_and_defer_flush_page_switch_preserve_edits_and_undo(self):
        _, png = _make_simple_page()
        client = TestClient(main.app)
        headers = {'Authorization': 'Bearer ' + main.TOKEN}
        res = client.post(
            '/v1/pages/import?discard=true',
            headers=headers,
            files=[
                ('files', ('p1.png', BytesIO(png), 'image/png')),
                ('files', ('p2.png', BytesIO(png), 'image/png')),
            ],
        )
        self.assertEqual(res.status_code, 200, res.text)
        p1, p2 = res.json()['chapter']['pages'][0]['id'], res.json()['chapter']['pages'][1]['id']

        # Edit page 1, switch to page 2 with defer_flush=1, switch back -> edit & undo preserved
        add = client.post('/v1/text-regions', headers=headers, json={'rect': [20, 20, 60, 40], 'text': 'Halo'})
        self.assertEqual(add.status_code, 200, add.text)
        sw2 = client.post(f'/v1/pages/{p2}/activate?defer_flush=1', headers=headers)
        self.assertEqual(sw2.status_code, 200, sw2.text)
        self.assertEqual(sw2.json()['document']['pageId'], p2)

        # JPEG preview endpoints return valid image/jpeg while default stays image/png
        jpg_cur = client.get('/v1/image/working?fmt=jpeg', headers=headers)
        jpg_page = client.get(f'/v1/pages/{p1}/image/original?fmt=jpeg', headers=headers)
        png_cur = client.get('/v1/image/working', headers=headers)
        self.assertEqual(jpg_cur.headers['content-type'], 'image/jpeg')
        self.assertEqual(jpg_page.headers['content-type'], 'image/jpeg')
        self.assertEqual(png_cur.headers['content-type'], 'image/png')
        self.assertIsNotNone(cv2.imdecode(np.frombuffer(jpg_cur.content, np.uint8), cv2.IMREAD_COLOR))

        sw1 = client.post(f'/v1/pages/{p1}/activate?defer_flush=1', headers=headers)
        self.assertEqual(sw1.status_code, 200, sw1.text)
        self.assertEqual(len(sw1.json()['document']['textRegions']), 1)
        self.assertTrue(sw1.json()['document']['canUndo'])

        # Chapter save flushes any deferred dirty pages cleanly
        with TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'deferred.mangaclean'
            with main.store.lock:
                main.store.chapter.save(main.store, pkg)
            self.assertTrue(pkg.is_file())

    def test_chisa_adaptive_bubble_shape_snaps_narration_and_fits_full_oval(self):
        from mangaclean.services.text_regions import fit_region_to_bubble_shape
        # 1. Sharp narration box where raw box slightly leaks outside the black frame
        narr = np.full((240, 240, 3), 140, np.uint8)
        cv2.rectangle(narr, (50, 40), (190, 200), (255, 255, 255), -1)
        cv2.rectangle(narr, (50, 40), (190, 200), (0, 0, 0), 3)
        cv2.putText(narr, 'NARR', (80, 125), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
        fitted_n, shape_n, rad_n = fit_region_to_bubble_shape(narr, (46, 75, 148, 90), snap_rect=True)
        self.assertEqual((shape_n, rad_n), ('rect', 0))
        self.assertGreaterEqual(fitted_n[0], 50)
        self.assertLessEqual(fitted_n[0] + fitted_n[2], 190)

        # 2. Full oval speech bubble reaches Chisa-style high oval roundness (> 0.35 * min_dim)
        oval = np.full((260, 260, 3), 150, np.uint8)
        cv2.ellipse(oval, (130, 130), (80, 70), 0, 0, 360, (255, 255, 255), -1)
        cv2.ellipse(oval, (130, 130), (80, 70), 0, 0, 360, (0, 0, 0), 3)
        cv2.putText(oval, 'YO!', (102, 138), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
        fitted_o, shape_o, rad_o = fit_region_to_bubble_shape(oval, (85, 100, 90, 60), snap_rect=True)
        self.assertEqual(shape_o, 'rounded')
        self.assertGreaterEqual(rad_o, int(round(min(fitted_o[2], fitted_o[3]) * 0.35)))

    def test_lama_dynamic_hw_selects_256_for_small_crop_and_512_for_fixed_model(self):
        from mangaclean.core.manga_inpaint import _choose_lama_target, _lama_supports_dynamic_hw

        class DynIO:
            def __init__(self, shape): self.shape = shape
        class DynSess:
            def get_inputs(self): return [DynIO(['batch', 3, 'height', 'width']), DynIO(['batch', 1, 'height', 'width'])]
        class FixSess:
            def get_inputs(self): return [DynIO([1, 3, 512, 512]), DynIO([1, 1, 512, 512])]

        self.assertTrue(_lama_supports_dynamic_hw(DynSess()))
        self.assertFalse(_lama_supports_dynamic_hw(FixSess()))
        self.assertEqual(_choose_lama_target(180, 220, True), 256)
        self.assertEqual(_choose_lama_target(300, 320, True), 384)
        self.assertEqual(_choose_lama_target(420, 420, True), 512)
        self.assertEqual(_choose_lama_target(180, 220, False), 512)

    def test_deep_undo_clears_twenty_consecutive_manual_boxes_and_restores_on_redo(self):
        client = TestClient(main.app)
        headers = {'Authorization': 'Bearer ' + main.TOKEN}
        img = np.full((300, 300, 3), 255, np.uint8)
        graph = RegionGraph.for_legacy(img, 'undo20.png')
        main.store.chapter = main.store.job = None
        main.store.document = main.Document(img, img.copy(), 'undo20.png', np.zeros((300, 300), np.uint8), region_graph=graph)
        main.store.undo.clear()
        main.store.redo.clear()
        page_id = graph.page_id
        try:
            for i in range(10):
                r = client.post('/v1/bubbles/manual', headers=headers, json={'pageId': page_id, 'rect': [10 + i * 20, 10, 18, 18]})
                self.assertEqual(r.status_code, 200, r.text)
            for i in range(10):
                r = client.post('/v1/text-regions', headers=headers, json={'rect': [10 + i * 20, 60, 18, 18], 'text': f'box-{i}', 'bubbleId': None})
                self.assertEqual(r.status_code, 200, r.text)

            state = r.json()['document']
            self.assertEqual(len(state['bubbles']), 10)
            self.assertEqual(len(state['textRegions']), 10)
            self.assertEqual(state['undoCount'], 20)
            self.assertEqual(state['historyLimit'], main.HISTORY_LIMIT)

            # Undo all 20 box creations cleanly back to zero boxes
            for step in range(20):
                u = client.post('/v1/undo', headers=headers)
                self.assertEqual(u.status_code, 200, f'Undo step {step + 1} failed: {u.text}')
            final_doc = u.json()['document']
            self.assertEqual(len(final_doc['bubbles']), 0)
            self.assertEqual(len(final_doc['textRegions']), 0)
            self.assertFalse(final_doc['canUndo'])
            self.assertTrue(final_doc['canRedo'])
            self.assertEqual(final_doc['redoCount'], 20)

            # Redo all 20 box creations back
            for step in range(20):
                rd = client.post('/v1/redo', headers=headers)
                self.assertEqual(rd.status_code, 200, f'Redo step {step + 1} failed: {rd.text}')
            redone = rd.json()['document']
            self.assertEqual(len(redone['bubbles']), 10)
            self.assertEqual(len(redone['textRegions']), 10)
            self.assertFalse(redone['canRedo'])
            self.assertEqual(redone['undoCount'], 20)
        finally:
            main.store.chapter = main.store.job = main.store.document = None
            main.store.undo.clear()
            main.store.redo.clear()

    def test_bubble_safe_touchup_erases_stray_ink_while_protecting_bubble_wall(self):
        client = TestClient(main.app)
        headers = {'Authorization': 'Bearer ' + main.TOKEN}
        # White oval bubble with crisp black wall and a leftover 'T' right inside the left wall
        img = np.full((240, 240, 3), 230, np.uint8)
        cv2.ellipse(img, (120, 120), (50, 80), 0, 0, 360, (250, 248, 244), -1)
        cv2.ellipse(img, (120, 120), (50, 80), 0, 0, 360, (12, 12, 12), 4)
        # Leftover dark glyph pixel block right next to the left wall (x=76..86, y=112..128)
        img[112:128, 76:86] = (15, 15, 15)
        seg = np.zeros((170, 110), np.uint8)
        cv2.ellipse(seg, (55, 85), (47, 77), 0, 0, 360, 255, -1)
        # Simulate notch dent in segmentation around the glyph touching the wall
        seg[77:93, 6:19] = 0
        from mangaclean.core.bubble_detector import Bubble
        bubble = Bubble(
            rect=(65, 35, 110, 170),
            interior=seg.copy(),
            text=np.zeros((170, 110), np.uint8),
            id='b-touchup',
            segmentation=seg,
            confidence=0.95,
        )
        graph = RegionGraph.for_legacy(img, 'touchup.png')
        main.store.chapter = main.store.job = None
        main.store.document = main.Document(
            img, img.copy(), 'touchup.png', np.zeros((240, 240), np.uint8),
            bubbles=[bubble], region_graph=graph,
        )
        main.store.undo.clear()
        main.store.redo.clear()
        try:
            # Swipe right across the stray ink AND overlapping the black left bubble wall at x=70
            r = client.post('/v1/healing/direct', headers=headers, json={
                'pageId': graph.page_id,
                'mode': 'touchup',
                'radius': 14,
                'points': [[82, 120], [72, 120]],
                'protectBorder': True,
                'autoSample': True,
            })
            self.assertEqual(r.status_code, 200, r.text)
            work = main.store.document.working
            # Stray ink inside bubble (x=80, y=120) must be cleanly erased to the bubble paper shade (~248)
            self.assertGreater(int(work[120, 80, 1]), 220)
            # Outer black bubble wall (x=70, y=120) must remain dark and protected!
            self.assertLess(int(work[120, 70, 1]), 60)
            # Undo restores the stray ink cleanly
            u = client.post('/v1/undo', headers=headers)
            self.assertEqual(u.status_code, 200, u.text)
            self.assertLess(int(main.store.document.working[120, 80, 1]), 40)
        finally:
            main.store.chapter = main.store.job = main.store.document = None
            main.store.undo.clear()
            main.store.redo.clear()


if __name__ == '__main__':
    unittest.main()
