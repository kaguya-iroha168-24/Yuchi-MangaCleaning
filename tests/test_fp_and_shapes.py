"""Regression tests for FP suppression, automatic bubble-shape fitting, edge cleaning, and Delete Box halo removal."""
import unittest

import cv2
import numpy as np
from fastapi.testclient import TestClient

from backend import main
from YuchiClean.core.region_graph import RegionGraph, TextRegion
from YuchiClean.core.text_cleaning import WHITE, restore_text
from YuchiClean.services.cleaning_pipeline import prepare_text_selection
from YuchiClean.services.ogkalu_text import _is_plausible_text_box
from YuchiClean.services.text_regions import compute_region_corner_radius, fit_region_to_bubble_shape, merge_text_candidates


class FpAndShapeTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.headers = {'Authorization': 'Bearer ' + main.TOKEN}
        main.store.chapter = main.store.job = main.store.document = None
        main.store.undo.clear()
        main.store.redo.clear()

    def test_fp_filter_rejects_hatching_and_hollow_emotes_but_keeps_short_text(self):
        # 1. Parallel vertical hatching strip (||||||)
        vhatch = np.full((80, 200, 3), 255, np.uint8)
        for x in range(28, 172, 9):
            cv2.line(vhatch, (x, 26), (x + (x % 2), 46), (0, 0, 0), 2)
        self.assertFalse(_is_plausible_text_box(vhatch, (20, 20, 160, 34), label=2, score=0.45))

        # 2. Diagonal hatching strip (//////)
        dhatch = np.full((80, 140, 3), 255, np.uint8)
        for x in range(28, 108, 11):
            cv2.line(dhatch, (x, 46), (x + 8, 28), (0, 0, 0), 2)
        self.assertFalse(_is_plausible_text_box(dhatch, (20, 22, 94, 34), label=2, score=0.35))

        # 3. Single hollow crown-like polygon outline
        crown = np.full((120, 120, 3), 225, np.uint8)
        pts = np.array([[30, 75], [22, 42], [44, 56], [56, 30], [68, 56], [88, 40], [82, 75]], np.int32)
        cv2.polylines(crown, [pts], isClosed=True, color=(15, 15, 15), thickness=2)
        self.assertFalse(_is_plausible_text_box(crown, (18, 24, 78, 60), label=2, score=0.42))

        # 4. Hollow 4-arc anger vein (💢)
        anger = np.full((100, 100, 3), 255, np.uint8)
        cv2.polylines(anger, [np.array([[28, 42], [42, 42], [42, 28]], np.int32)], False, (0, 0, 0), 2)
        cv2.polylines(anger, [np.array([[72, 42], [58, 42], [58, 28]], np.int32)], False, (0, 0, 0), 2)
        cv2.polylines(anger, [np.array([[28, 58], [42, 58], [42, 72]], np.int32)], False, (0, 0, 0), 2)
        cv2.polylines(anger, [np.array([[72, 58], [58, 58], [58, 72]], np.int32)], False, (0, 0, 0), 2)
        self.assertFalse(_is_plausible_text_box(anger, (22, 22, 56, 56), label=2, score=0.43))

        # 5. Legitimate short dialogues MUST be preserved even at moderate label-2 confidence
        for txt, (w, h), rect in [
            ('SURE.', (120, 70), (20, 18, 82, 34)),
            ('EH?', (100, 70), (20, 18, 62, 34)),
            ('...', (90, 60), (20, 18, 46, 26)),
            ('?', (90, 70), (24, 16, 42, 38)),
        ]:
            canvas = np.full((h, w, 3), 255, np.uint8)
            cv2.putText(canvas, txt, (24, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 0, 0), 2)
            self.assertTrue(_is_plausible_text_box(canvas, rect, label=2, score=0.35), f'Unexpectedly rejected {txt!r}')

    def test_adaptive_blunt_vs_sharp_corner_radius_matches_chisatext_v2(self):
        # 1. Narrow oval speech bubble with wide text 'AWW' near walls must still detect as 'rounded'
        narrow_oval = np.full((260, 200, 3), 160, np.uint8)
        cv2.ellipse(narrow_oval, (100, 130), (42, 100), 0, 0, 360, (255, 255, 255), -1)
        cv2.ellipse(narrow_oval, (100, 130), (42, 100), 0, 0, 360, (0, 0, 0), 3)
        cv2.putText(narrow_oval, 'AWW', (61, 100), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 0, 0), 2)
        cv2.putText(narrow_oval, '...', (86, 150), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 0, 0), 2)
        n_shape, n_rad = compute_region_corner_radius(narrow_oval, (64, 75, 72, 110))
        self.assertEqual(n_shape, 'rounded')
        self.assertGreater(n_rad, 0)
        self.assertLessEqual(n_rad, int(round(72 * 0.32)))

        # 2. Regular oval speech bubble -> blunt rounded corners
        oval_img = np.full((260, 260, 3), 150, np.uint8)
        cv2.ellipse(oval_img, (130, 130), (75, 95), 0, 0, 360, (255, 255, 255), -1)
        cv2.ellipse(oval_img, (130, 130), (75, 95), 0, 0, 360, (0, 0, 0), 3)
        cv2.putText(oval_img, 'HI', (110, 138), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
        shape, rad = compute_region_corner_radius(oval_img, (90, 95, 80, 70))
        self.assertEqual(shape, 'rounded')
        self.assertGreaterEqual(rad, 12)

        # 3. Rectangular narration box -> sharp rect (0px corner radius)
        rect_img = np.full((240, 240, 3), 140, np.uint8)
        cv2.rectangle(rect_img, (50, 40), (190, 200), (255, 255, 255), -1)
        cv2.rectangle(rect_img, (50, 40), (190, 200), (0, 0, 0), 3)
        cv2.putText(rect_img, 'BOX', (85, 125), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
        self.assertEqual(compute_region_corner_radius(rect_img, (75, 75, 90, 80)), ('rect', 0))

        # 4. Unenclosed free text on white & gray screentone -> sharp rect (0px corner radius)
        free_img = np.full((260, 260, 3), 255, np.uint8)
        cv2.putText(free_img, 'SFX', (95, 135), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
        self.assertEqual(compute_region_corner_radius(free_img, (85, 100, 80, 50)), ('rect', 0))
        tone_img = np.full((220, 220, 3), 145, np.uint8)
        cv2.putText(tone_img, 'TONE', (65, 115), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 0, 0), 2)
        self.assertEqual(compute_region_corner_radius(tone_img, (55, 80, 100, 50)), ('rect', 0))

        # 5. prepare_text_selection respects explicit corner_radius=0 vs blunt corner_radius
        corner_img = np.full((120, 120, 3), 255, np.uint8)
        cv2.rectangle(corner_img, (21, 21), (25, 25), (0, 0, 0), -1)  # dot inside outer wedge of (20,20,80,80)
        cv2.putText(corner_img, 'OK', (42, 70), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
        sharp_mask, _ = prepare_text_selection(corner_img, (20, 20, 80, 80), corner_radius=0)
        blunt_mask, _ = prepare_text_selection(corner_img, (20, 20, 80, 80), corner_radius=24)
        self.assertGreater(int(np.count_nonzero(sharp_mask[21:26, 21:26])), 0)
        self.assertEqual(int(np.count_nonzero(blunt_mask[21:26, 21:26])), 0)

    def test_delete_text_region_clears_halo_and_screentone_not_bleached_white(self):
        # Light-gray screentone background (pixel value 224) with dark text inside region
        source = np.full((120, 120, 3), 224, np.uint8)
        cv2.putText(source, 'A', (48, 66), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (10, 10, 10), 2)
        mask, interior = prepare_text_selection(source, (35, 35, 50, 45))
        res = restore_text(source, mask, method=WHITE, interior=interior)
        # Light gray tone (~224) must not be painted bright 255 white
        self.assertLess(int(res.image[mask > 0].max()), 240)

        # Simulate slightly leaked cleaning around box boundary (as happened on deleted crown FP)
        working = res.image.copy()
        working[33:35, 35:85] = 255  # 2px top halo
        working[80:82, 35:85] = 255  # 2px bottom halo
        working[35:80, 33:35] = 255  # 2px left halo
        working[35:80, 85:87] = 255  # 2px right halo
        graph = RegionGraph.for_legacy(source, 'gray.png')
        reg = TextRegion(rect=(35, 35, 50, 45))
        graph.add(reg)
        main.store.document = main.Document(source=source, working=working, source_name='gray.png',
                                            mask=np.zeros((120, 120), np.uint8), region_graph=graph)
        resp = self.client.post(f'/v1/text-regions/{reg.id}/delete', headers=self.headers, json={})
        self.assertEqual(resp.status_code, 200, resp.text)
        # No white halo lines should remain around deleted region
        np.testing.assert_array_equal(main.store.document.working, source)

    def test_edge_text_selection_cleans_letters_straddling_right_edge(self):
        # White panel with right panel border and letters right up to the box edge
        img = np.full((160, 160, 3), 255, np.uint8)
        cv2.line(img, (154, 5), (154, 155), (0, 0, 0), 3)  # Right panel wall
        cv2.putText(img, 'ING', (108, 85), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 0), 2)
        # Tight box whose right edge splits 'G' slightly (common when panel cuts off text)
        mask, _ = prepare_text_selection(img, (84, 58, 56, 36))
        # Both 'I' and edge-straddling 'N'/'G' must be captured in mask while panel wall stays clean
        self.assertGreater(int(np.count_nonzero(mask[62:88, 125:142])), 0)
        self.assertEqual(int(np.count_nonzero(mask[:, 153:156])), 0)

    def test_fp_filter_rejects_artwork_objects_fragments_page_numbers_and_keeps_wide_english_text(self):
        # 1. Whole connected object with small shading dots (like eyeglasses/bean/pencil case)
        obj = np.full((140, 180, 3), 255, np.uint8)
        cv2.rectangle(obj, (30, 40), (140, 100), (0, 0, 0), 2)
        cv2.line(obj, (30, 55), (140, 55), (0, 0, 0), 2)
        cv2.circle(obj, (50, 80), 2, (0, 0, 0), -1)  # small accent dot so n_comps > 1
        cv2.circle(obj, (110, 80), 2, (0, 0, 0), -1)
        self.assertFalse(_is_plausible_text_box(obj, (24, 34, 124, 74), label=2, score=0.28))

        # 1b. Detailed hollow illustration with loose inner marks/garnish (e.g. plate of food / detailed prop)
        plate = np.full((140, 240, 3), 255, np.uint8)
        cv2.ellipse(plate, (120, 70), (84, 34), 0, 0, 360, (0, 0, 0), 2)
        cv2.ellipse(plate, (120, 68), (68, 22), 0, 0, 360, (0, 0, 0), 1)
        for dx in (-42, -24, -6, 12, 30, 44):
            cv2.circle(plate, (120 + dx, 68 + (dx % 7) - 3), 4, (0, 0, 0), -1)
        self.assertFalse(_is_plausible_text_box(plate, (20, 24, 200, 92), label=2, score=0.27))

        # 2. Connected artwork fragment leaking outside box (like guitar/hands)
        frag = np.full((160, 200, 3), 255, np.uint8)
        cv2.line(frag, (5, 80), (195, 80), (0, 0, 0), 6)
        cv2.line(frag, (5, 95), (195, 95), (0, 0, 0), 6)
        cv2.circle(frag, (80, 62), 2, (0, 0, 0), -1)
        cv2.circle(frag, (100, 62), 2, (0, 0, 0), -1)
        cv2.circle(frag, (120, 62), 2, (0, 0, 0), -1)
        self.assertFalse(_is_plausible_text_box(frag, (50, 50, 100, 60), label=2, score=0.37))

        # 3. Bottom outer-margin page number (like '227')
        page = np.full((1600, 1114, 3), 255, np.uint8)
        cv2.putText(page, '227', (104, 1528), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 0, 0), 2)
        self.assertFalse(_is_plausible_text_box(page, (98, 1502, 53, 34), label=2, score=0.20))

        # 4. Wide 1-line & 2-line English sentences MUST be preserved (previously killed by rule_wide_thin1!)
        sent = np.full((160, 300, 3), 255, np.uint8)
        cv2.putText(sent, 'WAKING UP IN', (26, 62), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 0), 2)
        cv2.putText(sent, 'THE MORNING', (28, 92), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 0), 2)
        self.assertTrue(_is_plausible_text_box(sent, (20, 40, 194, 64), label=2, score=0.86))
        self.assertTrue(_is_plausible_text_box(sent, (20, 40, 194, 64), label=2, score=0.53))

    def test_double_bubble_interior_snap_never_swallows_adjacent_lobe(self):
        # Two oval speech bubbles joined by an open white neck (figure-8 / peanut bubble)
        img = np.full((320, 420, 3), 150, np.uint8)
        cv2.ellipse(img, (125, 160), (75, 95), 0, 0, 360, (0, 0, 0), 3)
        cv2.ellipse(img, (265, 160), (75, 95), 0, 0, 360, (0, 0, 0), 3)
        cv2.ellipse(img, (125, 160), (72, 92), 0, 0, 360, (255, 255, 255), -1)
        cv2.ellipse(img, (265, 160), (72, 92), 0, 0, 360, (255, 255, 255), -1)
        cv2.putText(img, 'LEFT', (85, 168), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 0, 0), 2)
        cv2.putText(img, 'RIGHT', (225, 168), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 0, 0), 2)

        graph = RegionGraph.for_legacy(img, 'double.png')
        cands = [((80, 115, 90, 90), None, 0.94), ((220, 115, 95, 90), None, 0.93)]
        merge_text_candidates(graph, cands, (), image=img, bubbles=())
        self.assertEqual(len(graph.text_regions), 2)
        r1, r2 = graph.text_regions[0].rect, graph.text_regions[1].rect
        inter_w = max(0, min(r1[0] + r1[2], r2[0] + r2[2]) - max(r1[0], r2[0]))
        inter_h = max(0, min(r1[1] + r1[3], r2[1] + r2[3]) - max(r1[1], r2[1]))
        ov = (inter_w * inter_h) / float(min(r1[2] * r1[3], r2[2] * r2[3]))
        self.assertLess(ov, 0.05, f'Double-bubble snap spilled across neck: {r1} vs {r2} (ov={ov:.2f})')

    def test_wall_touching_letter_cleaned_without_damaging_bubble_border_or_clipping_corners(self):
        # Tall narrow oval speech bubble over vertical-hatching panel (reproduces Box #02 "THERE'S THREE NOW.")
        img = np.full((280, 180, 3), 220, np.uint8)
        for x in range(0, 180, 6):
            cv2.line(img, (x, 0), (x, 280), (165, 165, 165), 1)
        cv2.ellipse(img, (90, 140), (34, 115), 0, 0, 360, (255, 255, 255), -1)
        wall_only = np.zeros((280, 180), np.uint8)
        cv2.ellipse(wall_only, (90, 140), (34, 115), 0, 0, 360, 255, 2)
        img[wall_only > 0] = (0, 0, 0)

        # Draw 'T' whose top crossbar physically fuses to the left black bubble outline
        txt_only = np.zeros((280, 180), np.uint8)
        # Crossbar fused directly to left inner wall (x=57..64, y=126..127) + stem (x=60..61, y=128..135)
        cv2.rectangle(txt_only, (57, 126), (64, 127), 255, -1)
        cv2.rectangle(txt_only, (60, 128), (61, 135), 255, -1)
        cv2.putText(txt_only, "HERE'S", (67, 135), cv2.FONT_HERSHEY_SIMPLEX, 0.36, 255, 1)
        cv2.putText(txt_only, 'THREE', (64, 152), cv2.FONT_HERSHEY_SIMPLEX, 0.42, 255, 2)
        cv2.putText(txt_only, 'NOW.', (68, 170), cv2.FONT_HERSHEY_SIMPLEX, 0.42, 255, 2)
        img[txt_only > 0] = (0, 0, 0)

        # Confirm 'T' is genuinely fused to the black wall component in raw ink
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        _, raw_lbls = cv2.connectedComponents((gray < 150).astype(np.uint8))
        wall_lbls = np.unique(raw_lbls[wall_only > 0])
        t_nonwall = (txt_only > 0) & (wall_only == 0)
        t_nonwall[:, 65:] = False
        self.assertTrue(bool(np.any(np.isin(raw_lbls[t_nonwall], wall_lbls[wall_lbls > 0]))))

        # 1. Shape fitting must NOT shrink past 'T' or clip 'T' with an over-round corner_radius
        fitted_rect, shape, rad = fit_region_to_bubble_shape(img, (55, 118, 66, 58), snap_rect=True)
        self.assertLessEqual(fitted_rect[0], 57)

        # 2. prepare_text_selection + restore_text(..., WHITE) must erase >= 95% of 'T'
        #    even if an aggressive corner_radius is passed, while touching 0 wall pixels!
        mask, interior = prepare_text_selection(img, fitted_rect, corner_radius=max(rad, 24))
        res = restore_text(img, mask, method=WHITE, interior=interior)
        after_gray = cv2.cvtColor(res.image, cv2.COLOR_BGR2GRAY)
        t_remaining = int(np.count_nonzero((after_gray < 180) & t_nonwall))
        t_total = int(np.count_nonzero(t_nonwall))
        wall_damaged = int(np.count_nonzero((after_gray > 50) & (wall_only > 0)))
        self.assertEqual(t_remaining, 0, f'Wall-fused T left {t_remaining}/{t_total} dark pixels behind!')
        self.assertEqual(wall_damaged, 0, f'Bubble wall damaged: {wall_damaged} pixels!')

        # 3. Concave figure-8 waist and thick overlapping hair must stay strictly protected
        fig8 = np.full((240, 320, 3), 240, np.uint8)
        w3 = np.zeros((240, 320), np.uint8)
        cv2.ellipse(fig8, (100, 120), (65, 80), 0, 0, 360, (255, 255, 255), -1)
        cv2.ellipse(fig8, (215, 120), (65, 80), 0, 0, 360, (255, 255, 255), -1)
        cv2.ellipse(w3, (100, 120), (65, 80), 0, 0, 360, 255, 2)
        cv2.ellipse(w3, (215, 120), (65, 80), 0, 0, 360, 255, 2)
        in3 = np.zeros((240, 320), np.uint8)
        cv2.ellipse(in3, (100, 120), (63, 78), 0, 0, 360, 255, -1)
        cv2.ellipse(in3, (215, 120), (63, 78), 0, 0, 360, 255, -1)
        w3[in3 > 0] = 0
        fig8[w3 > 0] = (0, 0, 0)
        cv2.putText(fig8, 'HI', (80, 125), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2)
        m3, i3 = prepare_text_selection(fig8, (50, 45, 130, 150))
        self.assertEqual(int(np.count_nonzero((m3 > 0) & (w3 > 0))), 0)

        hair_img = np.full((240, 220, 3), 240, np.uint8)
        cv2.ellipse(hair_img, (110, 120), (70, 85), 0, 0, 360, (255, 255, 255), -1)
        cv2.ellipse(hair_img, (110, 120), (70, 85), 0, 0, 360, (0, 0, 0), 2)
        hair = np.zeros((240, 220), np.uint8)
        cv2.circle(hair, (155, 185), 25, 255, -1)
        hair_img[hair > 0] = (0, 0, 0)
        cv2.putText(hair_img, 'TEXT', (75, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
        m4, _ = prepare_text_selection(hair_img, (60, 70, 100, 115))
        self.assertEqual(int(np.count_nonzero((m4 > 0) & (hair > 0))), 0)

    def test_bubble_detection_rejects_unenclosed_outer_margin_text_but_keeps_real_bubbles(self):
        from YuchiClean.services.detection import _is_unenclosed_margin_text, _outer_margin_white_mask

        # Synthetic manga page (600x440) with white outer margins, top panel, middle panel,
        # unenclosed vertical margin text on the far-left (like Box 04), an enclosed oval bubble,
        # a panel-edge clipped bubble, and a full-bleed page-edge clipped bubble.
        page = np.full((600, 440, 3), 255, np.uint8)
        # Top panel border
        cv2.rectangle(page, (10, 20), (420, 200), (0, 0, 0), 3)
        # Middle-right panel (leaves a left outer margin x=0..65)
        cv2.rectangle(page, (68, 215), (420, 460), (0, 0, 0), 3)
        # 1. Unenclosed vertical margin text in far-left outer margin (top touches top panel, right touches middle panel)
        for idx, ch in enumerate('EXAMS'):
            cv2.putText(page, ch, (18, 250 + idx * 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
        # 2. Enclosed oval speech bubble inside middle panel
        cv2.ellipse(page, (170, 330), (55, 70), 0, 0, 360, (255, 255, 255), -1)
        cv2.ellipse(page, (170, 330), (55, 70), 0, 0, 360, (0, 0, 0), 2)
        cv2.putText(page, 'HI', (152, 338), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 0, 0), 2)
        # 3. Panel-edge clipped bubble (top & right touch panel borders, left & bottom have curved bubble wall)
        cv2.ellipse(page, (400, 260), (60, 75), 0, 90, 270, (0, 0, 0), 2)
        cv2.putText(page, 'OK', (355, 268), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
        # 4. Standalone outer-margin footer text (open on 3-4 sides)
        cv2.putText(page, 'SIDE NOTE', (120, 540), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 2)
        # 5. Full-bleed page-edge clipped bubble (only left side x=0 is open; top, right, bottom have drawn bubble walls)
        cv2.ellipse(page, (0, 520), (55, 40), 0, -90, 90, (0, 0, 0), 2)
        cv2.putText(page, 'YO', (8, 526), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 0), 2)

        gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY)
        outer = _outer_margin_white_mask(gray)

        # Unenclosed outer-margin vertical text (Box 04 geometry) -> MUST reject
        self.assertTrue(_is_unenclosed_margin_text(gray, outer, 0, 204, 65, 420))
        # Standalone outer-margin text -> MUST reject
        self.assertTrue(_is_unenclosed_margin_text(gray, outer, 110, 515, 260, 555))
        # Enclosed oval bubble -> MUST keep
        self.assertFalse(_is_unenclosed_margin_text(gray, outer, 110, 255, 230, 405))
        # Panel-edge clipped bubble -> MUST keep
        self.assertFalse(_is_unenclosed_margin_text(gray, outer, 335, 215, 420, 340))
        # Full-bleed page-edge clipped bubble (3 drawn walls, only 1 side open) -> MUST keep
        self.assertFalse(_is_unenclosed_margin_text(gray, outer, 0, 478, 58, 562))


if __name__ == '__main__':
    unittest.main()
