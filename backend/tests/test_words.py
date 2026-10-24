"""Search by words, and fusing two rankings."""

from apartments_api.words import fuse, normalise, query_words, score_by_words, stems


def test_final_letters_are_written_in_their_ordinary_form():
    assert normalise("שופץ") == "שופצ"
    assert normalise("מקום שקט") == "מקומ שקט"


def test_niqqud_is_removed():
    assert normalise("שָׁקֵט") == "שקט"


def test_a_common_ending_is_trimmed():
    assert stems("מוארת") == {"מואר"}
    assert stems("גינות") == {"גינ"}


def test_a_joined_prefix_is_also_tried():
    assert stems("לזוג") == {"לזוג", "זוג"}


def test_short_stems_are_not_used():
    assert stems("זה") == set()


def test_stopwords_say_nothing_about_a_flat():
    # "דירה" is dropped. "שקטה" also yields "קטה", a wrong guess that its first letter is a
    # prefix: an accepted cost of catching real prefixes, kept small by the rare-word weighting.
    assert query_words("דירה שקטה") == [{"שקט", "קטה"}]


def test_an_ad_matches_a_stem_anywhere_in_it():
    documents = {1: "דירה בשקט מוחלט", 2: "רועש מאוד", 3: "שופץ לאחרונה"}
    assert set(score_by_words("שקטה", documents)) == {1}
    assert set(score_by_words("שופצה", documents)) == {3}


def test_mem_is_not_treated_as_a_prefix():
    # A known limitation, chosen after measuring: see PREFIXES in words.py
    assert stems("מוארת") == {"מואר"}
    assert set(score_by_words("משופצת", {3: "שופץ לאחרונה"})) == set()


def test_rarer_words_count_for_more():
    documents = {
        1: "מוארת ושקטה",
        2: "מוארת",
        3: "מוארת",
        4: "מוארת",
        5: "שקטה",
    }
    scores = score_by_words("מוארת ושקטה", documents)
    assert max(scores, key=scores.get) == 1
    # "quiet" is rarer than "bright" here, so it weighs more
    assert scores[5] > scores[2]


def test_fusion_rewards_documents_ranked_well_by_both():
    by_meaning = [10, 20, 30]
    by_words = [20, 40]
    fused = fuse(by_meaning, by_words)
    assert max(fused, key=fused.get) == 20
    assert fused[10] == 1 / 61
    assert set(fused) == {10, 20, 30, 40}
