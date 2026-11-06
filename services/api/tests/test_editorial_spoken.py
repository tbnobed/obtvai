import unittest
from app.services.editorial_spoken import (
    fit_spoken_cut, intersects, promo_ranges, sentence_units, require_distinct,
)
from app.services.editorial_review import enrich_clips, verify_cut
from test_editorial_review import Database, Model


def cue(start, end, words):
    return dict(start_time=start, end_time=end, text=words, speaker="A")


def clip(start, ends, locked=False):
    return dict(media_id="source", filename="x", start_time=start, end_time=ends[-1],
                locked=locked, _sentence_units=[
                    dict(start_time=start if i == 0 else ends[i-1], end_time=end)
                    for i, end in enumerate(ends)])


class SpokenTests(unittest.IsolatedAsyncioTestCase):
    def test_promotional_block_includes_testimonial_between_phone_and_qr_scenes(self):
        cues = [cue(1601, 1608, "Your support helps advance the gospel."),
                cue(1631, 1638, "Call 888-847-8831 or visit josephprince.org."),
                cue(1638, 1644, "I found my people. I was so excited.")]
        scenes = [dict(start_time=1628, end_time=1634, description="Call Joseph Prince or Visit JosephPrince.org"),
                  dict(start_time=1650, end_time=1655, description="A group with a barcode."),
                  dict(start_time=1660, end_time=1670, description="A woman with a QR code.")]
        excluded = promo_ranges(cues, scenes)
        self.assertTrue(intersects(1638, 1644, excluded))
        self.assertFalse(intersects(428, 433, excluded))

    def test_promotions_do_not_bridge_a_whole_program(self):
        ranges = promo_ranges([cue(0, 10, "The following paid program."),
                               cue(1000, 1010, "Call 8001234567.")], [])
        self.assertFalse(intersects(100, 900, ranges))
        gift = promo_ranges([], [dict(start_time=234, end_time=285,
                                     description="Three books: For Your Gift of $75 or More")])
        self.assertTrue(intersects(240, 250, gift))

    def test_sentence_units_join_cues_and_never_start_on_an_interior_fragment(self):
        units = sentence_units([cue(0, 3, "God has"),
                                cue(3, 6, "given you grace."),
                                cue(6, 10, "You can rest."),
                                cue(10, 12, "And this"),
                                cue(12, 15, "is unfinished")])
        self.assertEqual([(u["start_time"], u["end_time"]) for u in units], [(0, 6), (6, 10)])

    def test_fit_uses_whole_sentence_ends_and_preserves_order(self):
        original = [clip(100, [110, 120, 130]), clip(200, [210, 220, 230]), clip(300, [310, 320])]
        fitted = fit_spoken_cut(original, 60)
        self.assertEqual(sum(c["end_time"]-c["start_time"] for c in fitted), 60)
        self.assertEqual([c["start_time"] for c in fitted], [100, 200, 300])
        for c in fitted:
            self.assertIn(c["end_time"], [u["end_time"] for u in c["_sentence_units"]])
        self.assertEqual(original[0]["end_time"], 130)

    def test_fit_never_pads_short_material_or_trims_locks(self):
        short = [clip(0, [5, 10])]
        self.assertEqual(fit_spoken_cut(short, 60), short)
        locked = clip(100, [115, 130], locked=True)
        result = fit_spoken_cut([clip(0, [10, 20]), locked, clip(200, [210, 220])], 60)
        self.assertEqual(next(c for c in result if c["locked"])["end_time"], 130)
        self.assertEqual(fit_spoken_cut([clip(0, [40], locked=True), clip(100, [140], locked=True)], 60), [])

    def test_repeated_dialogue_cannot_fill_runtime(self):
        with self.assertRaisesRegex(ValueError, "overlapping"):
            require_distinct([clip(0, [10]), clip(5, [15])])

    async def test_refresh_removes_stale_snippet_and_refuses_mid_sentence_start(self):
        db = Database([dict(c, id=str(i), emotion=None, sentiment=None)
                       for i, c in enumerate([cue(0, 3, "God has"),
                                              cue(3, 6, "given you grace."),
                                              cue(6, 10, "You can rest.")])])
        clips = [dict(media_id="source", filename="x", start_time=0, end_time=7,
                      snippet="stale words beyond the selected end"),
                 dict(media_id="source", filename="x", start_time=3, end_time=6)]
        await enrich_clips(db, clips, snap_spoken=True)
        self.assertEqual(clips[0]["end_time"], 6)
        self.assertEqual(clips[0]["snippet"], "God has given you grace.")
        self.assertTrue(clips[1]["_invalid_spoken_boundary"])

    async def test_model_approval_cannot_allow_promotional_testimonial(self):
        db = Database([dict(cue(1638, 1644, "I found my people."), id="x", emotion=None, sentiment=None)])
        db.scenes = [
            dict(start_time=1628, end_time=1634, description="Call Joseph Prince or Visit JosephPrince.org"),
            dict(start_time=1650, end_time=1655, description="A group with a barcode."),
        ]
        clips = [dict(media_id="source", filename="x", start_time=1638, end_time=1644)]
        await enrich_clips(db, clips, snap_spoken=True)
        self.assertTrue(clips[0]["_promo_overlap"])
        self.assertEqual(await verify_cut(clips, {}, Model()), [])
