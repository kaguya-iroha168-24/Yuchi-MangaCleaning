import unittest
import numpy as np
import cv2

from YuchiClean.core.text_cleaning import restore_text, AUTO, TELEA, WHITE
from YuchiClean.services.cleaning_pipeline import prepare_text_selection


class TestFreeTextInpainting(unittest.TestCase):
    def test_white_bubble_preserves_white_clean(self):
        # White background with dark text
        img = np.full((100, 100, 3), 255, dtype=np.uint8)
        cv2.putText(img, "HELLO", (15, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
        mask, interior = prepare_text_selection(img, (10, 20, 80, 60), bubble=None)
        self.assertGreater(cv2.countNonZero(mask), 0)
        res = restore_text(img, mask, method=AUTO, interior=interior)
        self.assertEqual(res.method, WHITE)
        self.assertGreater(res.changed_pixels, 0)

    def test_free_text_on_screentone_routes_to_telea(self):
        # 40% gray / screentone background with dark text
        img = np.full((100, 100, 3), 160, dtype=np.uint8)
        cv2.putText(img, "SFX", (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (20, 20, 20), 2)
        mask, interior = prepare_text_selection(img, (10, 20, 80, 60), bubble=None)
        self.assertGreater(cv2.countNonZero(mask), 0)
        res = restore_text(img, mask, method=AUTO, interior=interior)
        self.assertEqual(res.method, TELEA)
        self.assertGreater(res.changed_pixels, 0)
        # Verify text was cleaned and restored close to background 160
        cleaned_crop = res.image[20:80, 10:90]
        self.assertAlmostEqual(float(np.mean(cleaned_crop)), 160.0, delta=10.0)

    def test_detect_text_lama_routes_uniform_to_white_and_textured_to_manga_roi(self):
        from time import monotonic, sleep
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from backend import main
        from YuchiClean.core.region_graph import RegionGraph

        client = TestClient(main.app)
        headers = {'Authorization': 'Bearer ' + main.TOKEN}
        main.store.chapter = main.store.job = main.store.document = None
        try:
            page = np.full((320, 320, 3), 255, dtype=np.uint8)
            # Region 1 (white uniform background): left top
            cv2.putText(page, 'OK', (36, 62), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 0), 2)
            # Region 2 (non-uniform striped screentone background): bottom half
            for y in range(180, 290, 4):
                page[y, 20:300] = (145, 145, 145)
            cv2.putText(page, 'BAM', (85, 245), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (10, 10, 10), 2)

            graph = RegionGraph.for_legacy(page, 'lama-route.png')
            main.store.document = doc = main.Document(
                page, page.copy(), 'lama-route.png', np.zeros((320, 320), np.uint8), region_graph=graph,
            )

            white_box = (24, 30, 80, 50)
            tone_box = (72, 205, 110, 56)
            lama_calls = []

            def spy_lama(crop, mask, *, engine='auto', method=AUTO, radius=2.5):
                lama_calls.append((crop.shape[:2], engine))
                from YuchiClean.core.manga_inpaint import restore_manga_roi
                return restore_manga_roi(crop, mask, engine=engine, method=method, radius=radius)

            with patch('YuchiClean.services.text_regions.detect_text_bubbles', return_value=[(white_box, 0.92), (tone_box, 0.90)]), \
                 patch('YuchiClean.services.text_regions.compute_region_corner_radius', return_value=('rect', 0)), \
                 patch('backend.workflow.restore_manga_roi', side_effect=spy_lama):
                res = client.post('/v1/detect-text', headers=headers, json={'inpaint_method': 'lama'})
                self.assertEqual(res.status_code, 200, res.text)
                deadline = monotonic() + 45
                while main.store.job['status'] in ('queued', 'running') and monotonic() < deadline:
                    sleep(0.01)
                self.assertEqual(main.store.job['status'], 'done', main.store.job)

            # Only the non-uniform textured box should hit restore_manga_roi(..., engine='local')
            self.assertEqual(len(lama_calls), 1, f'Expected 1 LaMa call for textured box, got {lama_calls}')
            self.assertEqual(lama_calls[0][1], 'local')
            # White region cleaned without hitting LaMa and untagged margin untouched
            self.assertEqual(int(doc.working[0, 0, 0]), 255)
            self.assertTrue(np.any(doc.working[30:80, 24:104] != page[30:80, 24:104]))
            self.assertTrue(np.any(doc.working[205:261, 72:182] != page[205:261, 72:182]))
        finally:
            main.store.chapter = main.store.job = main.store.document = None

    def test_detect_text_lama_clusters_nearby_textured_boxes_into_single_pass(self):
        from time import monotonic, sleep
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from backend import main
        from YuchiClean.core.region_graph import RegionGraph

        client = TestClient(main.app)
        headers = {'Authorization': 'Bearer ' + main.TOKEN}
        main.store.chapter = main.store.job = main.store.document = None
        try:
            page = np.full((400, 400, 3), 255, dtype=np.uint8)
            for y in range(40, 340, 4):
                page[y, 20:380] = (145, 145, 145)
            cv2.putText(page, 'POW', (55, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (10, 10, 10), 2)
            cv2.putText(page, 'ZAP', (195, 190), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (10, 10, 10), 2)

            graph = RegionGraph.for_legacy(page, 'lama-cluster.png')
            main.store.document = doc = main.Document(
                page, page.copy(), 'lama-cluster.png', np.zeros((400, 400), np.uint8), region_graph=graph,
            )
            box_a = (45, 85, 95, 50)
            box_b = (185, 155, 95, 50)
            lama_calls = []

            def fake_lama(crop, mask, *, engine='auto', method=AUTO, radius=2.5):
                lama_calls.append((crop.shape[:2], int(cv2.countNonZero(mask)), engine))
                out = crop.copy()
                out[mask > 0] = (200, 200, 200)
                from YuchiClean.core.text_cleaning import CleanResult
                return CleanResult(out, 'Local LaMa ONNX', int(cv2.countNonZero(mask)), 'mock')

            with patch('YuchiClean.services.text_regions.detect_text_bubbles', return_value=[(box_a, 0.90), (box_b, 0.88)]), \
                 patch('YuchiClean.services.text_regions.compute_region_corner_radius', return_value=('rect', 0)), \
                 patch('backend.workflow.restore_manga_roi', side_effect=fake_lama):
                res = client.post('/v1/detect-text', headers=headers, json={'inpaint_method': 'lama'})
                self.assertEqual(res.status_code, 200, res.text)
                deadline = monotonic() + 15
                while main.store.job['status'] in ('queued', 'running') and monotonic() < deadline:
                    sleep(0.01)
                self.assertEqual(main.store.job['status'], 'done', main.store.job)

            # Both nearby textured regions (span <= 384x384) must be merged into 1 single LaMa call
            self.assertEqual(len(lama_calls), 1, f'Expected 1 clustered LaMa call, got {lama_calls}')
            self.assertTrue(np.any(doc.working[85:135, 45:140] != page[85:135, 45:140]))
            self.assertTrue(np.any(doc.working[155:205, 185:280] != page[155:205, 185:280]))
        finally:
            main.store.chapter = main.store.job = main.store.document = None

    def test_ogkalu_tall_vertical_strip_uses_overlapping_tiles_and_dedupes(self):
        from unittest.mock import patch
        from YuchiClean.services import ogkalu_text

        tall = np.full((2000, 600, 3), 255, dtype=np.uint8)
        tile_offsets = []

        def fake_tile(session, tile_bgr, allowed_labels, y_offset=0):
            tile_offsets.append((y_offset, tile_bgr.shape[0]))
            # Return identical global-coordinate box from overlapping tiles to verify NMS dedup
            return [((120, 720, 140, 80), 1, 0.88)]

        with patch.object(ogkalu_text, '_session', return_value=object()), \
             patch.object(ogkalu_text, '_run_tile', side_effect=fake_tile), \
             patch.object(ogkalu_text, '_is_plausible_text_box', return_value=True):
            results = ogkalu_text.detect_text_bubbles(tall, include_free_text=True)

        self.assertGreaterEqual(len(tile_offsets), 2)
        self.assertEqual(tile_offsets[0][0], 0)
        self.assertEqual(tile_offsets[-1][0] + tile_offsets[-1][1], 2000)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], (120, 720, 140, 80))

    def test_prepare_text_selection_masks_only_ink_not_white_background(self):
        img = np.full((120, 120, 3), 255, dtype=np.uint8)
        cv2.putText(img, 'HI', (42, 72), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (10, 10, 10), 2)
        mask, interior = prepare_text_selection(img, (20, 20, 80, 80), corner_radius=0)
        box_area = 80 * 80
        masked = cv2.countNonZero(mask[20:100, 20:100])
        self.assertGreater(masked, 0)
        self.assertLess(masked, int(box_area * 0.45))
        res = restore_text(img, mask, method=WHITE, interior=interior)
        self.assertGreaterEqual(int(np.min(res.image[25:95, 25:95])), 245)

    def test_lama_tall_strip_tiles_at_native_resolution_and_masks_connected_lineart_and_white_halo(self):
        from unittest.mock import patch
        from YuchiClean.core import manga_inpaint
        from YuchiClean.services.cleaning_pipeline import prepare_lama_text_mask

        page = np.full((1000, 600, 3), 255, dtype=np.uint8)
        # Vertical background panel/tree line crossing all the way from y=0..1000 inside x=520
        page[:, 518:522] = (30, 30, 30)
        # Bold dark text crossing the vertical line at BOTH top and bottom corners of the tall strip
        cv2.putText(page, 'THE', (496, 68), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 0, 0), 3)
        cv2.putText(page, 'END', (496, 868), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 0, 0), 3)

        strip_rect = (490, 25, 64, 880)
        mask = prepare_lama_text_mask(page, strip_rect, corner_radius=0)
        self.assertGreater(cv2.countNonZero(mask[35:90, 490:554]), 80)
        self.assertGreater(cv2.countNonZero(mask[830:890, 490:554]), 80)

        # Also test white stroke outline capture on screentone gray background
        tone_page = np.full((240, 360, 3), 185, dtype=np.uint8)
        txt_canvas = np.zeros((240, 360), dtype=np.uint8)
        cv2.putText(txt_canvas, 'CUNE', (70, 128), cv2.FONT_HERSHEY_SIMPLEX, 1.4, 255, 3)
        halo = cv2.dilate(txt_canvas, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))
        tone_page[halo > 0] = (255, 255, 255)
        tone_page[txt_canvas > 0] = (10, 10, 10)
        sfx_mask = prepare_lama_text_mask(tone_page, (55, 78, 220, 75), corner_radius=0)
        # White halo ring just outside black letter 'C' must be masked
        white_pixels_in_box = (tone_page[78:153, 55:275, 0] >= 245)
        self.assertTrue(np.any(white_pixels_in_box))
        self.assertEqual(int(np.count_nonzero(white_pixels_in_box & (sfx_mask[78:153, 55:275] == 0))), 0)

        tile_shapes = []

        class _DummyIO:
            def __init__(self, name):
                self.name = name

        class _DummyLamaSession:
            def get_inputs(self):
                return [_DummyIO('image'), _DummyIO('mask')]

            def run(self, _outputs, inputs):
                tile_shapes.append(tuple(inputs['image'].shape))
                # Return clean light gray fill matching normalized [0..1] scale
                out = np.full((1, 3, 512, 512), 235.0 / 255.0, dtype=np.float32)
                return [out]

        with patch.object(manga_inpaint, '_get_lama_session', return_value=_DummyLamaSession()):
            restored = manga_inpaint._try_local_lama_onnx(page, mask)

        self.assertIsNotNone(restored)
        self.assertGreaterEqual(len(tile_shapes), 2, f'Expected multi-tile 1:1 LaMa pass, got {tile_shapes}')
        self.assertTrue(all(s == (1, 3, 512, 512) for s in tile_shapes))
        # Unmasked background outside strip must remain bit-for-bit untouched
        np.testing.assert_array_equal(restored[mask == 0], page[mask == 0])

    def test_ogkalu_accepts_low_confidence_small_free_text_above_019(self):
        from unittest.mock import patch
        from YuchiClean.services import ogkalu_text

        canvas = np.full((160, 160, 3), 255, dtype=np.uint8)
        cv2.putText(canvas, 'nnh', (34, 46), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (10, 10, 10), 1)
        for dy in (58, 66, 74):
            cv2.circle(canvas, (48, dy), 2, (10, 10, 10), -1)

        class _FakeOgkalu:
            def run(self, _outputs, _inputs):
                return (
                    np.array([[2]], dtype=np.int64),
                    np.array([[[30.0, 20.0, 70.0, 92.0]]], dtype=np.float32),
                    np.array([[0.209]], dtype=np.float32),
                )

        with patch.object(ogkalu_text, '_session', return_value=_FakeOgkalu()):
            hits = ogkalu_text.detect_text_bubbles(canvas, include_free_text=True)

        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][0], (30, 20, 40, 72))


if __name__ == '__main__':
    unittest.main()
