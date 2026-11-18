from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from backend import main
from mangaclean.core.bubble_detector import Bubble
from mangaclean.core.region_graph import RegionGraph
from mangaclean.services.project_io import load_project, save_project


class ManualBubble(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.headers = {'Authorization': 'Bearer ' + main.TOKEN}
        self.source = np.full((80, 80, 3), 255, np.uint8)
        self.source[30:34, 30:38] = 0
        self.graph = RegionGraph.for_legacy(self.source, 'manual.png')
        main.store.document = main.Document(self.source, self.source.copy(), 'manual.png',
                                            np.zeros((80, 80), np.uint8), region_graph=self.graph)
        main.store.job = main.store.preview = main.store.chapter = None
        main.store.undo.clear()
        main.store.redo.clear()

    def post(self, path, **body):
        return self.client.post(path, headers=self.headers, json={'pageId': self.graph.page_id, **body})

    def test_create_resize_save_and_delete_without_touching_source_or_text(self):
        result = self.post('/v1/bubbles/manual', rect=[12, 12, 40, 40])
        self.assertEqual(result.status_code, 200, result.text)
        doc = main.store.document
        identifier = result.json()['document']['bubbles'][0]['id']
        self.assertTrue(result.json()['document']['bubbles'][0]['manualRegion'])
        self.assertEqual(doc.bubbles[0].id, identifier)
        self.assertEqual(self.post(f'/v1/bubbles/{identifier}/geometry', rect=[13, 13, 38, 38]).status_code, 200)
        self.assertEqual(self.post('/v1/undo').status_code, 200)
        self.assertEqual(doc.bubbles[0].rect, (12, 12, 40, 40))
        self.assertEqual(self.post('/v1/redo').status_code, 200)
        self.assertEqual(doc.bubbles[0].rect, (13, 13, 38, 38))
        region = main.TextRegion((20, 20, 20, 20), bubble_id=identifier, source_text='Source text')
        doc.region_graph.add(region)
        dialogue = main.Dialogue(text='Dialog', bubble_id=identifier, source_region_id=region.id,
                                 x=20, y=20, width=30, height=25)
        doc.dialogues.append(dialogue)
        with TemporaryDirectory(dir=main.CACHE) as temporary:
            path = Path(temporary) / 'manual.mangaclean'
            save_project(path, doc.snapshot())
            loaded = load_project(path)
        self.assertTrue(loaded['bubbles'][0].provenance['manual_region'])
        self.assertEqual(loaded['bubbles'][0].id, identifier)
        self.assertEqual(self.post(f'/v1/bubbles/{identifier}/delete-manual').status_code, 200)
        self.assertFalse(doc.bubbles)
        self.assertEqual(doc.region_graph.region(region.id).source_text, 'Source text')
        self.assertIsNone(doc.region_graph.region(region.id).bubble_id)
        self.assertEqual(doc.dialogues[0].text, 'Dialog')
        self.assertEqual(doc.dialogues[0].source_region_id, region.id)
        self.assertIsNone(doc.dialogues[0].bubble_id)
        self.assertEqual(self.post('/v1/undo').status_code, 200)
        self.assertEqual(doc.dialogues[0].bubble_id, identifier)
        self.assertEqual(self.post('/v1/redo').status_code, 200)
        self.assertFalse(doc.bubbles)
        np.testing.assert_array_equal(doc.source, self.source)
        np.testing.assert_array_equal(doc.working, self.source)
        self.assertFalse(np.any(doc.mask))

    def test_reject_stale_page_invalid_rect_and_detected_deletion(self):
        self.assertEqual(self.post('/v1/bubbles/manual', pageId='other', rect=[0, 0, 32, 32]).status_code, 409)
        self.assertEqual(self.post('/v1/bubbles/manual', rect=[0, 0, 81, 80]).status_code, 422)
        doc = main.store.document
        mask = np.ones((8, 8), np.uint8) * 255
        detected = Bubble((0, 0, 8, 8), mask, mask)
        doc.bubbles = [detected]
        self.assertEqual(self.post(f'/v1/bubbles/{detected.id}/delete-manual').status_code, 422)
        self.assertEqual(self.client.post('/v1/bubbles/manual', json={'pageId': self.graph.page_id, 'rect': [0, 0, 8, 8]}).status_code, 401)
        self.assertEqual(doc.revision, 0)
        self.assertFalse(main.store.undo)

    def test_first_scan_detects_and_preserves_existing_manual_region(self):
        created = self.post('/v1/bubbles/manual', rect=[12, 12, 40, 40]).json()['document']['bubbles'][0]
        mask = np.ones((12, 12), np.uint8) * 255
        detected = Bubble((60, 60, 12, 12), mask, mask)
        with patch.object(main, 'detect_with_fallback', return_value=SimpleNamespace(bubbles=[detected], metadata={})) as detect, \
                patch.object(main, 'recognize', return_value=dict(text='TEST', provider='fixture', model_id='fixture')):
            self.assertEqual(self.post('/v1/scan-detect', provider='opencv', device='cpu').status_code, 200)
            deadline = monotonic() + 5
            while main.store.job['status'] in ('queued', 'running') and monotonic() < deadline:
                sleep(.01)
            self.assertEqual(main.store.job['status'], 'done', main.store.job)
            detect.assert_called_once()
        self.assertEqual([b.id for b in main.store.document.bubbles], [created['id'], detected.id])

    def test_box_healing_outside_bubbles_clips_strokes_and_saves_through_v3(self):
        stale = self.post('/v1/healing/preview', pageId='other', rect=[25, 25, 20, 20])
        self.assertEqual(stale.status_code, 409)
        prepared = self.post('/v1/healing/preview', rect=[25, 25, 20, 20])
        self.assertEqual(prepared.status_code, 200, prepared.text)
        token = prepared.json()['id']
        self.assertEqual(prepared.json()['maskPixels'], 0)
        clean = lambda: self.post('/v1/clean/confirm', previewId=token, method='Telea Inpainting')
        self.assertEqual(clean().status_code, 422)
        self.assertFalse(main.store.undo)
        points = [[5, 5], [34, 31]]
        stroke = self.post('/v1/preview/edit', previewId=token, mode='add', points=points, radius=5)
        self.assertEqual(stroke.status_code, 200, stroke.text)
        self.assertGreater(stroke.json()['analysis']['clipped_brush_pixels'], 0)
        mask = main.store.preview['mask'].copy()
        self.assertEqual(np.count_nonzero(mask), np.count_nonzero(mask[25:45, 25:45]))
        applied = clean()
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()['result']['outsideChangedPixels'], 0)
        doc = main.store.document
        self.assertIsNone(doc.manual_mask)
        np.testing.assert_array_equal(doc.working[mask == 0], self.source[mask == 0])
        np.testing.assert_array_equal(doc.source, self.source)
        healed = doc.working.copy()
        self.assertEqual(self.post('/v1/undo').status_code, 200)
        np.testing.assert_array_equal(doc.working, self.source)
        self.assertEqual(self.post('/v1/redo').status_code, 200)
        np.testing.assert_array_equal(doc.working, healed)
        with TemporaryDirectory(dir=main.CACHE) as temporary:
            path = Path(temporary) / 'healed.mangaclean'
            save_project(path, doc.snapshot())
            loaded = load_project(path)
        np.testing.assert_array_equal(loaded['source'], self.source)
        np.testing.assert_array_equal(loaded['clean'], healed)

    def test_multi_stroke_manga_roi_inpainting_bridges_lines_and_respects_eraser(self):
        import cv2
        from mangaclean.core.manga_inpaint import restore_manga_roi

        art = np.full((120, 120, 3), 255, np.uint8)
        art[38:41, :] = 0  # horizontal panel divider
        for lx in range(12, 108, 8):
            art[43:115, lx:lx + 2] = 0  # crisp vertical speed-lines
        # Paint fake SFX smudge across divider & speed-lines, leaving outer anchor art untouched
        sfx_img = art.copy()
        cv2.circle(sfx_img, (60, 52), 9, (180, 180, 180), -1)

        graph = RegionGraph.for_legacy(sfx_img, 'sfx.png')
        main.store.document = main.Document(sfx_img, sfx_img.copy(), 'sfx.png', np.zeros((120, 120), np.uint8), region_graph=graph)
        res = self.client.post('/v1/healing/roi', headers=self.headers, json={
            'pageId': graph.page_id,
            'strokes': [
                {'points': [[58, 52], [62, 52]], 'radius': 8, 'mode': 'add'},
                {'points': [[15, 15]], 'radius': 6, 'mode': 'add'},
                {'points': [[15, 15]], 'radius': 8, 'mode': 'erase'},
            ],
            'dilation': 1,
            'contextPadding': 40,
            'engine': 'local',
        })
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()['result']
        self.assertEqual(body['method'], 'Local LaMa ONNX')
        self.assertGreater(body['changedPixels'], 20)
        healed = main.store.document.working
        # Erased region around (15, 15) must remain completely untouched
        np.testing.assert_array_equal(healed[:25, :25], sfx_img[:25, :25])
        # Vertical speed-line column x=60 (56..64 has speed-line x=60) should recover dark ink inside healed area
        self.assertLess(int(np.min(healed[48:58, 58:63])), 100)

        # AI mode must composite only within mask and safely fall back to local when offline
        roi_mask = np.zeros((120, 120), np.uint8)
        roi_mask[44:60, 52:68] = 255
        with patch('mangaclean.core.manga_inpaint._try_gemini_ai_inpaint', return_value=(None, 'offline')):
            fallback = restore_manga_roi(sfx_img, roi_mask, engine='ai')
            self.assertEqual(fallback.method, 'Local LaMa ONNX')
            self.assertEqual(fallback.outside_changed_pixels, 0)

    def test_healed_mask_skips_detect_text_and_survives_delete_box(self):
        from copy import deepcopy
        from time import monotonic, sleep
        from backend.workflow import _resolve_inpaint_method
        from mangaclean.core.region_graph import TextRegion
        from mangaclean.core.text_cleaning import AUTO

        self.assertEqual(_resolve_inpaint_method('auto'), AUTO)

        art = np.full((160, 160, 3), 255, np.uint8)
        for gx in (38, 56, 74):
            art[26:38, gx:gx + 10] = 0  # glyph-sized upper text letters
        art[114:130, 36:104] = 0        # bottom SFX ("CUNE") to be Spot-Brush removed
        graph = RegionGraph.for_legacy(art, 'sfx-guard.png')
        main.store.document = doc = main.Document(art, art.copy(), 'sfx-guard.png', np.zeros((160, 160), np.uint8), region_graph=graph)

        # 1) Remove lower SFX with Spot Brush
        res = self.client.post('/v1/healing/roi', headers=self.headers, json={
            'pageId': graph.page_id,
            'strokes': [{'points': [[38, 122], [102, 122]], 'radius': 10, 'mode': 'add'}],
            'dilation': 0,
            'contextPadding': 40,
            'engine': 'local',
        })
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIsNotNone(doc.healed_mask)
        self.assertTrue(np.any(doc.healed_mask[114:130, 36:104] > 0))
        healed_patch = doc.working[110:134, 30:110].copy()

        # 2) Scan & Clean (detect-text) skips already-healed SFX but keeps and cleans normal text box
        boxes = [((30, 20, 80, 24), 0.90), ((30, 110, 80, 24), 0.92)]
        with patch('mangaclean.services.text_regions.detect_text_bubbles', return_value=boxes):
            start = self.client.post('/v1/detect-text', headers=self.headers, json={})
            self.assertEqual(start.status_code, 200, start.text)
            deadline = monotonic() + 5
            while main.store.job and main.store.job['status'] == 'running' and monotonic() < deadline:
                sleep(0.01)
            self.assertEqual(main.store.job['status'], 'done', main.store.job)

        self.assertEqual(len(doc.region_graph.text_regions), 1)
        self.assertEqual(doc.region_graph.text_regions[0].rect, (30, 20, 80, 24))
        self.assertGreater(int(np.min(doc.working[26:38, 38:84])), 200)
        np.testing.assert_array_equal(doc.working[110:134, 30:110], healed_patch)

        # 3) Deleting an overlapping box restores unhealed source pixels while preserving healed SFX pixels
        overlap = TextRegion((20, 100, 100, 44), source_text='SFX')
        next_graph = deepcopy(doc.region_graph)
        next_graph.add(overlap)
        doc.region_graph = next_graph
        doc.working[102:106, 22:28] = 128
        del_res = self.client.post(f'/v1/text-regions/{overlap.id}/delete', headers=self.headers)
        self.assertEqual(del_res.status_code, 200, del_res.text)
        # Unhealed corner restores to source white; healed SFX strip retains healed_patch
        np.testing.assert_array_equal(doc.working[102:106, 22:28], art[102:106, 22:28])
        np.testing.assert_array_equal(doc.working[114:130, 36:104], healed_patch[4:20, 6:74])

        # 4) Resize scales healed_mask cleanly
        rz = self.client.post('/v1/page/resize', headers=self.headers, json={'width': 320, 'height': 320, 'scope': 'page'})
        self.assertEqual(rz.status_code, 200, rz.text)
        self.assertEqual(doc.healed_mask.shape[:2], (320, 320))


if __name__ == '__main__':
    unittest.main()
