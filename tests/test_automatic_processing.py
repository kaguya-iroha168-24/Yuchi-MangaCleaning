"""Automation uses existing native cleaning gates and one reversible commit."""
import importlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from backend import main
from backend.workflow import ScanRequest, _resolve_inpaint_method
from mangaclean.core.bubble_detector import Bubble
from mangaclean.core.region_graph import RegionGraph
from mangaclean.core.text_cleaning import NS, TELEA, restore_text
from mangaclean.services.project_io import load_project, save_project


class AutomaticProcessingTests(unittest.TestCase):
    def setUp(self):
        self.store_patch = patch.object(main, 'store', main.Store())
        self.store_patch.start()
        self.addCleanup(self.store_patch.stop)
        source = np.full((140, 390, 3), 245, np.uint8)
        bubbles = []
        for index, x in enumerate((15, 140, 265)):
            shape = np.zeros((100, 110), np.uint8)
            cv2.ellipse(shape, (55, 50), (48, 43), 0, 0, 360, 255, -1)
            source[20:120, x:x+110][shape > 0] = 255
            cv2.putText(source, 'HI', (x+40, 77), cv2.FONT_HERSHEY_SIMPLEX, .55, (10, 10, 10), 1)
            interior = cv2.erode(shape, np.ones((7, 7), np.uint8))
            bubbles.append(Bubble((x, 20, 110, 100), interior, np.zeros_like(shape),
                                  id=f'bubble-{index}', segmentation=shape))
        main.store.document = main.Document(source, source.copy(), 'synthetic.png',
            np.zeros(source.shape[:2], np.uint8), bubbles=bubbles,
            region_graph=RegionGraph.for_legacy(source, 'synthetic.png'))
        self.doc = main.store.document

    def run_clean(self, check_cancel=lambda: None):
        self.assertIsNotNone(importlib.util.find_spec('backend.automatic_processing'),
                             'Automatic page cleaning helper is missing')
        module = importlib.import_module('backend.automatic_processing')
        with main.store.lock:
            return module.clean_page(SimpleNamespace(**vars(main)), check_cancel)

    def test_safe_needs_review_candidates_clean_in_one_undo_without_acceptance(self):
        before = self.doc.source.copy()
        original_ids = [bubble.id for bubble in self.doc.bubbles]
        summary = self.run_clean()
        self.assertEqual(summary['cleanedIds'], original_ids)
        self.assertEqual(summary['skipped'], [])
        self.assertEqual(summary['alreadyProcessedIds'], [])
        self.assertEqual(len(main.store.undo), 1)
        self.assertEqual(summary['result']['outsideChangedPixels'], 0)
        union = np.zeros(before.shape[:2], np.uint8)
        for bubble in self.doc.bubbles:
            self.assertEqual(bubble.review_decision, 'Needs Review')
            self.assertFalse(bubble.reviewed)
            self.assertFalse(bubble.provenance['automatic_processing']['semantic_verification'])
            x, y, w, h = bubble.rect
            self.assertIsNotNone(bubble.last_applied_mask)
            union[y:y+h, x:x+w] |= bubble.last_applied_mask
        self.assertTrue(np.any(self.doc.working != before))
        np.testing.assert_array_equal(self.doc.working[union == 0], before[union == 0])
        np.testing.assert_array_equal(self.doc.source, before)
        self.assertEqual([bubble.id for bubble in self.doc.bubbles], original_ids)
        self.assertIsNone(main.store.preview)

    def test_mixed_candidates_skip_unsafe_and_excluded_without_touching_their_pixels(self):
        self.doc.bubbles[1].provenance['manual_corrected'] = True
        self.doc.bubbles[2].provenance['excluded'] = True
        before = self.doc.working.copy()
        summary = self.run_clean()
        self.assertEqual(summary['cleanedIds'], ['bubble-0'])
        self.assertEqual([item['id'] for item in summary['skipped']], ['bubble-1', 'bubble-2'])
        self.assertTrue(all(item['reasons'] for item in summary['skipped']))
        np.testing.assert_array_equal(self.doc.working[:, 140:], before[:, 140:])
        self.assertEqual(len(main.store.undo), 1)

    def test_unsafe_only_pass_preserves_pixels_masks_and_review(self):
        for bubble in self.doc.bubbles:
            bubble.candidate_kind = 'Uncertain'
        before = self.doc.working.copy()
        pending = self.doc.mask.copy()
        summary = self.run_clean()
        self.assertEqual(summary['cleanedIds'], [])
        self.assertEqual(len(summary['skipped']), 3)
        np.testing.assert_array_equal(self.doc.working, before)
        np.testing.assert_array_equal(self.doc.mask, pending)
        self.assertTrue(all(b.review_decision == 'Needs Review' for b in self.doc.bubbles))
        revision = self.doc.revision
        undo_count = len(main.store.undo)
        self.run_clean()
        self.assertEqual(self.doc.revision, revision)
        self.assertEqual(len(main.store.undo), undo_count)

    def test_empty_ink_candidate_is_skipped_and_does_not_block_safe_neighbor(self):
        bubble = self.doc.bubbles[1]
        x, y, w, h = bubble.rect
        self.doc.source[y:y+h, x:x+w][bubble.segmentation > 0] = 255
        self.doc.working = self.doc.source.copy()
        summary = self.run_clean()
        self.assertEqual(summary['cleanedIds'], ['bubble-0', 'bubble-2'])
        self.assertEqual([item['id'] for item in summary['skipped']], ['bubble-1'])
        self.assertEqual(summary['alreadyProcessedIds'], [])
        self.assertIsNone(bubble.last_applied_mask)
        np.testing.assert_array_equal(self.doc.working[y:y+h, x:x+w], self.doc.source[y:y+h, x:x+w])

    def test_global_manual_mask_is_preserved_and_withholds_automatic_cleaning(self):
        self.doc.manual_mask = np.zeros_like(self.doc.mask)
        self.doc.manual_mask[60:62, 57:59] = 255
        before = self.doc.working.copy()
        manual = self.doc.manual_mask.copy()
        summary = self.run_clean()
        self.assertEqual(summary['cleanedIds'], [])
        self.assertEqual(len(summary['skipped']), 3)
        np.testing.assert_array_equal(self.doc.working, before)
        np.testing.assert_array_equal(self.doc.manual_mask, manual)

    def test_recovered_container_requiring_confirmation_is_skipped_without_widening_scope(self):
        bubble = self.doc.bubbles[0]
        cv2.ellipse(self.doc.source, (70, 70), (48, 43), 0, 0, 360, (0, 0, 0), 2)
        self.doc.working = self.doc.source.copy()
        bubble.interior.fill(0)
        original_rect = bubble.rect
        proposal = main.prepare_bubble(self.doc.working, bubble, self.doc.mask)
        self.assertNotEqual(proposal.bubble.rect, original_rect)
        self.assertTrue(proposal.bubble.provenance['mask_recovery']['requires_confirmation'])
        self.assertTrue(main.automatic_clean_safety(self.doc.working, proposal)['safe'])
        summary = self.run_clean()
        self.assertEqual(summary['cleanedIds'], ['bubble-1', 'bubble-2'])
        self.assertEqual([item['id'] for item in summary['skipped']], ['bubble-0'])
        self.assertEqual(bubble.rect, original_rect)
        self.assertIsNone(bubble.last_applied_mask)
        np.testing.assert_array_equal(self.doc.working[:, :125], self.doc.source[:, :125])

    def test_cancellation_after_preview_leaves_the_transaction_uncommitted(self):
        before = main.store.frame()
        class Cancelled(Exception):
            pass
        def cancel_before_commit():
            if main.store.preview is not None:
                raise Cancelled('Cancelled before commit')
        with self.assertRaises(Cancelled):
            self.run_clean(cancel_before_commit)
        np.testing.assert_array_equal(self.doc.working, before['working'])
        np.testing.assert_array_equal(self.doc.mask, before['mask'])
        self.assertEqual([b.provenance for b in self.doc.bubbles], [b.provenance for b in before['bubbles']])
        self.assertEqual(self.doc.revision, 0)
        self.assertFalse(main.store.undo)
        self.assertIsNone(main.store.preview)

    def test_cancellation_during_restoration_discards_the_uncommitted_image(self):
        before = main.store.frame()
        restorer = main.restore_text
        def restore_then_cancel(*args, **kwargs):
            result = restorer(*args, **kwargs)
            main.store.cancel.set()
            return result
        def check_cancel():
            if main.store.cancel.is_set():
                raise main.DetectionCancelled('Cancelled during restoration')
        with patch.object(main, 'restore_text', side_effect=restore_then_cancel):
            with self.assertRaises(main.DetectionCancelled):
                self.run_clean(check_cancel)
        np.testing.assert_array_equal(self.doc.working, self.doc.source)
        np.testing.assert_array_equal(self.doc.mask, before['mask'])
        self.assertEqual([b.provenance for b in self.doc.bubbles], [b.provenance for b in before['bubbles']])
        self.assertEqual(self.doc.revision, 0)
        self.assertFalse(main.store.undo)
        self.assertIsNone(main.store.preview)

    def test_repeat_clean_reports_already_processed_without_another_transaction(self):
        self.run_clean()
        revision = self.doc.revision
        image = self.doc.working.copy()
        undo_count = len(main.store.undo)
        summary = self.run_clean()
        self.assertEqual(summary['cleanedIds'], [])
        self.assertEqual(summary['alreadyProcessedIds'], ['bubble-0', 'bubble-1', 'bubble-2'])
        self.assertEqual(summary['skipped'], [])
        self.assertEqual(self.doc.revision, revision)
        self.assertEqual(len(main.store.undo), undo_count)
        np.testing.assert_array_equal(self.doc.working, image)

    def test_batch_execute_rejection_discards_every_proposal_and_reports_failure(self):
        before = main.store.frame()
        with patch.object(main, 'restore_text', side_effect=ValueError('Synthetic restoration rejection')):
            summary = self.run_clean()
        self.assertEqual(summary['cleanedIds'], [])
        self.assertEqual(len(summary['skipped']), 3)
        self.assertIn('Synthetic restoration rejection', summary['failure'])
        np.testing.assert_array_equal(self.doc.working, before['working'])
        self.assertEqual([b.provenance for b in self.doc.bubbles], [b.provenance for b in before['bubbles']])
        self.assertEqual(self.doc.revision, 0)
        self.assertFalse(main.store.undo)
        self.assertIsNone(main.store.preview)

    def test_one_undo_redo_restores_all_page_cleaning_and_processing_provenance(self):
        source = self.doc.source.copy()
        self.run_clean()
        cleaned = self.doc.working.copy()
        request = SimpleNamespace(headers={'authorization': 'Bearer ' + main.TOKEN})
        main.undo(request)
        np.testing.assert_array_equal(self.doc.working, source)
        self.assertTrue(all('automatic_processing' not in b.provenance for b in self.doc.bubbles))
        self.assertFalse(main.store.undo)
        main.redo(request)
        np.testing.assert_array_equal(self.doc.working, cleaned)
        self.assertTrue(all(b.provenance['automatic_processing']['status'] == 'cleaned' for b in self.doc.bubbles))

    def test_existing_project_format_roundtrip_preserves_processing_records_and_masks(self):
        self.doc.bubbles[1].provenance['manual_corrected'] = True
        self.run_clean()
        with TemporaryDirectory(dir=main.CACHE) as folder:
            path = Path(folder) / 'automatic.mangaclean'
            save_project(path, self.doc.snapshot())
            loaded = load_project(path)
        np.testing.assert_array_equal(loaded['source'], self.doc.source)
        np.testing.assert_array_equal(loaded['clean'], self.doc.working)
        for actual, expected in zip(loaded['bubbles'], self.doc.bubbles):
            self.assertEqual(actual.id, expected.id)
            self.assertEqual(actual.provenance, expected.provenance)
            self.assertEqual(actual.review_decision, 'Needs Review')
            if expected.last_applied_mask is not None:
                np.testing.assert_array_equal(actual.last_applied_mask, expected.last_applied_mask)


class InpaintMethodForwardingTests(unittest.TestCase):
    def setUp(self):
        main.store.job = None
        main.store.chapter = None
        main.store.undo.clear()
        main.store.redo.clear()
        source = np.full((140, 200, 3), 245, np.uint8)
        shape = np.zeros((100, 110), np.uint8)
        cv2.ellipse(shape, (55, 50), (48, 43), 0, 0, 360, 255, -1)
        source[20:120, 40:150][shape > 0] = 255
        cv2.putText(source, 'HI', (75, 77), cv2.FONT_HERSHEY_SIMPLEX, .55, (10, 10, 10), 1)
        interior = cv2.erode(shape, np.ones((7, 7), np.uint8))
        self.bubble = Bubble((40, 20, 110, 100), interior, np.zeros_like(shape), id='b0', segmentation=shape)
        self.source = source
        main.store.document = main.Document(
            source, source.copy(), 'inpaint.png', np.zeros(source.shape[:2], np.uint8),
            bubbles=[self.bubble], region_graph=RegionGraph.for_legacy(source, 'inpaint.png'),
        )

    def tearDown(self):
        main.store.job = None
        main.store.document = None

    def test_scan_request_forwards_telea_and_ns_restore_preserves_outside_pixels(self):
        from time import monotonic, sleep
        from fastapi.testclient import TestClient

        req = ScanRequest(inpaint_method='telea')
        self.assertEqual(_resolve_inpaint_method(req.inpaint_method), TELEA)

        client = TestClient(main.app)
        headers = {'Authorization': 'Bearer ' + main.TOKEN}
        with patch('backend.workflow.clean_page', wraps=importlib.import_module('backend.automatic_processing').clean_page) as clean_spy:
            res = client.post('/v1/process', headers=headers, json={
                'inpaint_method': 'telea',
                'output_mode': 'clean',
                'skip_ocr': True,
            })
            self.assertEqual(res.status_code, 200, res.text)
            deadline = monotonic() + 5
            while main.store.job and main.store.job['status'] == 'running' and monotonic() < deadline:
                sleep(0.01)
            self.assertEqual(main.store.job['status'], 'done', main.store.job)
            clean_spy.assert_called_once()
            self.assertEqual(clean_spy.call_args.kwargs.get('method'), TELEA)

        mask = np.zeros(self.source.shape[:2], np.uint8)
        mask[60:82, 70:110] = 255
        ns_res = restore_text(self.source, mask, method=NS, radius=2.0)
        self.assertEqual(ns_res.method, NS)
        self.assertGreater(ns_res.changed_pixels, 0)
        self.assertEqual(ns_res.outside_changed_pixels, 0)

    def test_narrow_vertical_bubble_cleans_wide_word_without_touching_outline(self):
        from mangaclean.core.bubble_detector import Bubble
        from mangaclean.core.text_cleaning import WHITE
        from mangaclean.services.cleaning_pipeline import automatic_clean_safety, execute, prepare_bubble

        page = np.full((240, 120, 3), 255, np.uint8)
        shape_full = np.zeros((210, 70), np.uint8)
        cv2.ellipse(shape_full, (35, 105), (24, 92), 0, 0, 360, 255, -1)
        outline_mask = np.zeros((240, 120), np.uint8)
        cv2.ellipse(outline_mask, (25 + 35, 15 + 105), (26, 94), 0, 0, 360, 255, 2)
        page[outline_mask > 0] = (15, 15, 15)
        # Render tight uppercase text so glyph anti-aliasing connects across letters near the 3px inner edge
        cv2.putText(page, 'THANKS', (37, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (10, 10, 10), 1, cv2.LINE_AA)
        cv2.putText(page, 'FOR', (46, 145), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (10, 10, 10), 1, cv2.LINE_AA)

        eroded_7 = cv2.erode(shape_full, np.ones((7, 7), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
        bubble = Bubble((25, 15, 70, 210), eroded_7, np.zeros_like(eroded_7), segmentation=shape_full)
        proposal = prepare_bubble(page, bubble, np.zeros(page.shape[:2], np.uint8))
        safety = automatic_clean_safety(page, proposal)
        self.assertTrue(safety['safe'], safety)
        result, checks = execute(page, proposal.mask, WHITE, 2.0, proposal.safe, [proposal], restore_text)
        chk = checks[bubble.id]
        self.assertEqual(chk['border_risk_pixels'], 0)
        self.assertEqual(result.outside_changed_pixels, 0)
        # Word 'THANKS' band inside interior must be cleaned cleanly
        thanks_band = cv2.cvtColor(result.image[105:125, 36:84], cv2.COLOR_BGR2GRAY)
        safe_band = proposal.safe[105:125, 36:84] > 0
        self.assertTrue(np.all(thanks_band[safe_band] >= 240), f'Min gray left in THANKS band: {thanks_band[safe_band].min()}')

    def test_rect_box_cleans_tight_text_with_aa_halo_near_border_without_border_damage(self):
        from mangaclean.core.bubble_detector import Bubble
        from mangaclean.core.text_cleaning import WHITE
        from mangaclean.services.cleaning_pipeline import automatic_clean_safety, execute, prepare_bubble

        page = np.full((190, 110, 3), 255, np.uint8)
        # 2px black rectangular frame: interior white sits at x=12..92, y=12..171
        page[10:12, 10:96] = 0
        page[172:174, 10:96] = 0
        page[10:174, 10:12] = 0
        page[10:174, 94:96] = 0
        # Anti-aliased inner wall edge outside segmentation contour
        page[12:172, 93] = 176

        # Place 'KED' ending at x=91 (2px inside frame) with a gray=197 AA pixel at x=92 bridging to x=93
        cv2.putText(page, 'I', (48, 52), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (10, 10, 10), 2)
        cv2.putText(page, 'LOOKED', (20, 92), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (10, 10, 10), 2)
        # Draw explicit right vertical stroke of 'D' at x=91 and bridge it with gray=197 at x=92
        page[80:93, 91] = (10, 10, 10)
        page[83:85, 92] = (197, 197, 197)

        # Also draw a genuine dark stroke crossing from outside artwork into the 3x3 safe edge at left wall
        page[30:32, 6:14] = (20, 20, 20)

        bx, by, bw, bh = 6, 6, 94, 172
        shape_full = np.zeros((bh, bw), np.uint8)
        shape_full[6:166, 6:87] = 255  # global x=12..92, y=12..171
        eroded_7 = cv2.erode(shape_full, np.ones((7, 7), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
        bubble = Bubble((bx, by, bw, bh), eroded_7, np.zeros_like(eroded_7), segmentation=shape_full)

        proposal = prepare_bubble(page, bubble, np.zeros(page.shape[:2], np.uint8))
        self.assertGreater(proposal.analysis['protected_ink_pixels'], 0)
        safety = automatic_clean_safety(page, proposal)
        self.assertTrue(safety['safe'], safety)

        result, checks = execute(page, proposal.mask, WHITE, 2.0, proposal.safe, [proposal], restore_text)
        chk = checks[bubble.id]
        self.assertEqual(chk['border_risk_pixels'], 0)
        self.assertEqual(chk['potential_remnant_pixels'], 0)
        self.assertEqual(result.outside_changed_pixels, 0)

        # Rightmost 'D' stroke at x=91 and 'LOOKED' text inside safe interior must be wiped clean
        after_gray = cv2.cvtColor(result.image[78:95, 18:92], cv2.COLOR_BGR2GRAY)
        safe_band = proposal.safe[78:95, 18:92] > 0
        self.assertTrue(np.all(after_gray[safe_band] >= 240), f'Min gray left in LOOKED: {after_gray[safe_band].min()}')
        # Border and dark stroke crossing border must remain untouched
        np.testing.assert_array_equal(result.image[10:174, 94:96], page[10:174, 94:96])
        np.testing.assert_array_equal(result.image[30:32, 6:14], page[30:32, 6:14])

    def test_dense_multiline_narration_box_cleans_automatically_above_45_percent_mask_coverage(self):
        from mangaclean.core.bubble_detector import Bubble
        from mangaclean.core.text_cleaning import WHITE
        from mangaclean.services.cleaning_pipeline import automatic_clean_safety, execute, prepare_bubble

        page = np.full((220, 126, 3), 255, np.uint8)
        page[10:12, 10:116] = 0
        page[208:210, 10:116] = 0
        page[10:210, 10:12] = 0
        page[10:210, 114:116] = 0

        lines = [
            "I CAN'T",
            'REMEMBER',
            'WHAT I...',
            'NO, WHAT',
            'MY SISTER',
            'MIGHT BE',
            'THINKING',
            'BACK THEN',
            'IN THOSE',
            'DAYS NOW.',
        ]
        for idx, line in enumerate(lines):
            y_pos = 26 + idx * 19
            cv2.putText(page, line, (15, y_pos), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (12, 12, 12), 2)

        bx, by, bw, bh = 6, 6, 114, 208
        shape_full = np.zeros((bh, bw), np.uint8)
        shape_full[6:202, 6:108] = 255
        eroded_7 = cv2.erode(shape_full, np.ones((7, 7), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
        bubble = Bubble((bx, by, bw, bh), eroded_7, np.zeros_like(eroded_7), segmentation=shape_full)

        proposal = prepare_bubble(page, bubble, np.zeros(page.shape[:2], np.uint8))
        frac = proposal.analysis['masked_fraction']
        self.assertGreater(frac, 0.45)
        self.assertLess(frac, 0.62)

        safety = automatic_clean_safety(page, proposal)
        self.assertTrue(safety['safe'], safety)
        self.assertEqual(proposal.analysis['warnings'], [])

        result, checks = execute(page, proposal.mask, WHITE, 2.0, proposal.safe, [proposal], restore_text)
        chk = checks[bubble.id]
        self.assertEqual(chk['status'], 'Cleaned')
        self.assertEqual(chk['border_risk_pixels'], 0)
        self.assertEqual(chk['potential_remnant_pixels'], 0)
        self.assertEqual(result.outside_changed_pixels, 0)


if __name__ == '__main__':
    unittest.main()
