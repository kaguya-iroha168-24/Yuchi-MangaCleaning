import unittest
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

from backend import main
from mangaclean.core.bubble_detector import Bubble
from mangaclean.core.region_graph import RegionGraph, TextRegion


class TextDetectionMode(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.headers = {'Authorization': 'Bearer ' + main.TOKEN}
        main.store.chapter = main.store.job = None
        main.store.undo.clear()
        main.store.redo.clear()
        source = np.full((160, 230, 3), 255, np.uint8)
        interior = np.full((120, 190), 255, np.uint8)
        ink = np.zeros_like(interior)
        for x in (15, 32, 49, 118, 135, 152):
            for y in (20, 45, 70):
                ink[y:y+12, x:x+9] = 255
        source[20:140, 20:210][ink > 0] = 0
        self.bubble = Bubble((20, 20, 190, 120), interior, ink)
        graph = RegionGraph.for_legacy(source, 'text-mode.png')
        self.doc = main.Document(source, np.full_like(source, 255), 'text-mode.png',
                                 np.zeros(source.shape[:2], np.uint8), bubbles=[self.bubble], region_graph=graph)
        main.store.document = self.doc
        self.boxes = [((35, 40, 44, 62), .91), ((138, 40, 44, 62), .87)]
        detector = patch('mangaclean.services.text_regions.detect_text_bubbles', return_value=self.boxes)
        self.detect = detector.start()
        self.addCleanup(detector.stop)

    def post(self, route, payload=None):
        result = self.client.post(route, headers=self.headers, json=payload or {})
        self.assertEqual(result.status_code, 200, result.text)
        return result

    def wait(self, status='done'):
        deadline = monotonic() + 5
        while main.store.job['status'] == 'running' and monotonic() < deadline:
            sleep(.01)
        self.assertEqual(main.store.job['status'], status, main.store.job)

    def test_tight_boxes_use_original_ink_and_do_not_change_cleaning(self):
        with patch.object(main, 'detect_with_fallback', side_effect=AssertionError('No bubble detector')):
            self.post('/v1/detect-text')
            self.wait()
            left, right = self.doc.region_graph.text_regions
            self.assertIs(self.detect.call_args.args[0], self.doc.source)
            self.assertEqual([left.rect, right.rect], [box for box, _ in self.boxes])
            self.assertEqual(left.provenance['detector'], 'ogkalu_v4_s_int8')
            self.assertEqual(left.provenance['confidence'], .91)
            self.assertLessEqual(left.rect[0] + left.rect[2], right.rect[0])
            self.assertLess(left.rect[2], self.bubble.rect[2] / 2)
            self.assertLess(right.rect[3], self.bubble.rect[3])
            self.assertEqual([left.bubble_id, right.bubble_id], [self.bubble.id] * 2)
            self.assertIs(self.doc.bubbles[0], self.bubble)
            self.assertTrue(np.all(self.doc.working == 255))
            self.assertFalse(self.doc.mask.any())
            self.post('/v1/detect-text')
            self.wait()
            self.assertEqual([r.id for r in self.doc.region_graph.text_regions], [left.id, right.id])
            self.post('/v1/undo')
            self.assertFalse(self.doc.region_graph.text_regions)

    def test_replaces_legacy_automatic_boxes_and_retains_edited_text(self):
        graph = self.doc.region_graph
        graph.add(TextRegion(rect=(3, 3, 9, 9), provenance={'origin': 'automatic_text_detection'}))
        edited = TextRegion(rect=(34, 39, 46, 64), bubble_id=self.bubble.id, source_text='Edited',
                            provenance={'origin': 'automatic_text_detection'})
        graph.add(edited)
        self.post('/v1/detect-text')
        self.wait()
        kept, new = self.doc.region_graph.text_regions
        self.assertEqual((kept.id, kept.source_text), (edited.id, 'Edited'))
        self.assertEqual(new.rect, self.boxes[1][0])

    def test_cancellation_during_model_run_keeps_existing_regions(self):
        graph = self.doc.region_graph
        graph.add(TextRegion(rect=(3, 3, 9, 9), provenance={'origin': 'automatic_text_detection'}))
        entered, release = Event(), Event()

        def detect(_, **_kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError('Test did not release the detector')
            return self.boxes

        self.detect.side_effect = detect
        job = self.post('/v1/detect-text').json()
        try:
            self.assertTrue(entered.wait(2))
            self.post(f'/v1/jobs/{job["id"]}/cancel')
        finally:
            release.set()
        self.wait('cancelled')
        self.assertIs(self.doc.region_graph, graph)

    def test_translate_selected_text_sends_one_crop(self):
        self.post('/v1/detect-text')
        self.wait()
        _, selected = self.doc.region_graph.text_regions
        with patch('backend.translation.Gemini.translate', return_value=['Halo.']):
            self.post('/v1/translation/settings', {'model': 'gemini-3.5-flash', 'key': 'fake-test-key-1234567'})
        try:
            with patch('backend.translation.Gemini.read_and_translate', return_value=[('RIGHT', 'Kanan')]) as vision:
                self.post('/v1/translation/start', {'pageId': self.doc.region_graph.page_id,
                          'scope': 'text', 'regionId': selected.id})
                self.wait()
                crop, = vision.call_args.args[0]
            x, y, w, h = selected.rect
            np.testing.assert_array_equal(crop, self.doc.source[y:y+h, x:x+w])
            layer, = self.doc.dialogues
            self.assertEqual((layer.source_region_id, layer.text), (selected.id, 'Kanan'))
        finally:
            self.post('/v1/translation/settings', {'clear': True})

    def test_detect_text_forwards_include_free_text_option(self):
        self.detect.stop()
        with patch('mangaclean.services.text_regions.detect_text_bubbles', return_value=self.boxes) as mock_detect:
            self.post('/v1/detect-text', {'include_free_text': True})
            self.wait()
            mock_detect.assert_called_once_with(self.doc.source, include_free_text=True)

    def test_real_ogkalu_scan_and_save_reload_roundtrip(self):
        from io import BytesIO
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from mangaclean.services.project_io import load_project, save_project

        self.detect.stop()
        source = np.full((320, 320, 3), 255, np.uint8)
        cv2.ellipse(source, (160, 160), (110, 80), 0, 0, 360, (0, 0, 0), 3)
        cv2.putText(source, 'HELLO', (95, 145), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 3)
        cv2.putText(source, 'WORLD', (95, 190), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 3)
        _, png = cv2.imencode('.png', source)
        opened = self.client.post('/v1/open?discard=true', headers=self.headers,
                                  files={'file': ('real-ogkalu.png', BytesIO(png.tobytes()), 'image/png')})
        self.assertEqual(opened.status_code, 200, opened.text)
        self.post('/v1/detect-text')
        self.wait()
        doc = main.store.document
        self.assertGreaterEqual(len(doc.region_graph.text_regions), 1)
        region = doc.region_graph.text_regions[0]
        self.assertEqual(region.provenance['origin'], 'automatic_text_detection')
        self.assertEqual(region.provenance['detector'], 'ogkalu_v4_s_int8')
        self.assertEqual(region.provenance['detected_rect'], list(region.rect))
        self.assertEqual(region.provenance['layout_rect'], list(region.rect))
        self.assertGreaterEqual(region.provenance['confidence'], .30)
        with TemporaryDirectory(dir=main.CACHE) as folder:
            target = Path(folder) / 'ogkalu-roundtrip.mangaclean'
            save_project(target, doc.snapshot())
            loaded = load_project(target)
            self.assertEqual(loaded['region_graph'].to_dict(), doc.region_graph.to_dict())
            reopened = self.client.post('/v1/open?discard=true', headers=self.headers,
                                        files={'file': ('ogkalu-roundtrip.mangaclean', BytesIO(target.read_bytes()), 'application/octet-stream')})
            self.assertEqual(reopened.status_code, 200, reopened.text)
            self.assertEqual(main.store.document.region_graph.to_dict(), doc.region_graph.to_dict())

    def test_page_resize_scales_image_bubbles_regions_dialogues_and_supports_undo(self):
        from mangaclean.core.dialogue import Dialogue
        graph = self.doc.region_graph
        region = TextRegion((40, 40, 60, 40), bubble_id=self.bubble.id, source_text='Hello')
        graph.add(region)
        dlg = Dialogue(text='Halo', bubble_id=self.bubble.id, source_region_id=region.id, x=40, y=40, width=60, height=40, size=24, minimum_size=10)
        self.doc.dialogues.append(dlg)

        res = self.post('/v1/page/resize', {'width': 460, 'height': 320, 'scope': 'page'}).json()
        self.assertEqual((res['document']['width'], res['document']['height']), (460, 320))
        self.assertEqual(self.doc.source.shape[:2], (320, 460))
        self.assertEqual(self.doc.bubbles[0].rect, (40, 40, 380, 240))
        self.assertEqual(self.doc.region_graph.text_regions[0].rect, (80, 80, 120, 80))
        self.assertEqual((self.doc.dialogues[0].width, self.doc.dialogues[0].size), (120.0, 48))

        undo_res = self.post('/v1/undo').json()
        self.assertEqual((undo_res['document']['width'], undo_res['document']['height']), (230, 160))
        self.assertEqual(self.doc.source.shape[:2], (160, 230))
        self.assertEqual(self.doc.bubbles[0].rect, (20, 20, 190, 120))
        self.assertEqual((self.doc.dialogues[0].width, self.doc.dialogues[0].size), (60.0, 24))

    def test_editing_allowed_during_text_scan_inpaint_preserves_concurrent_dialogue(self):
        in_inpaint, release = Event(), Event()
        original_restore = __import__('backend.workflow', fromlist=['restore_text']).restore_text

        def slow_restore(*args, **kwargs):
            in_inpaint.set()
            if not release.wait(5):
                raise TimeoutError('Inpaint pause did not release')
            return original_restore(*args, **kwargs)

        # Put clear ink inside box[0] so restore_text is invoked during inpaint loop
        self.doc.working = self.doc.source.copy()
        with patch('backend.workflow.restore_text', side_effect=slow_restore):
            job = self.post('/v1/detect-text').json()
            try:
                self.assertTrue(in_inpaint.wait(3))
                self.assertTrue(main.store.job['editingAllowed'])
                region_id = self.doc.region_graph.text_regions[0].id
                added = self.post('/v1/dialogues', {'x': 35, 'y': 40, 'width': 44, 'height': 62, 'text': 'Edit saat scan!', 'source_region_id': region_id}).json()
                self.assertEqual(len(added['document']['dialogues']), 1)
            finally:
                release.set()
            self.wait('done')
            self.assertEqual(len(self.doc.dialogues), 1)
            self.assertEqual(self.doc.dialogues[0].text, 'Edit saat scan!')

    def test_tall_vertical_strip_selection_preserves_top_and_bottom_text(self):
        from mangaclean.services.cleaning_pipeline import prepare_text_selection

        page = np.full((920, 120, 3), 255, np.uint8)
        # Tall narrow strip (48x900) with glyph-sized ink near top (y=16..30) and bottom (y=878..892) corners
        page[16:30, 38:52] = 0
        page[878:892, 38:52] = 0
        mask, _ = prepare_text_selection(page, (30, 10, 48, 900))
        self.assertGreater(int(np.count_nonzero(mask[16:30, 38:52])), 100)
        self.assertGreater(int(np.count_nonzero(mask[878:892, 38:52])), 100)
