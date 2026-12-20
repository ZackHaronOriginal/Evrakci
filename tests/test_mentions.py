"""Firm names found in the text of pages without a usable label (names are made up)."""

import pytest
from PIL import Image
from test_runs_firms import SICIL, VKN, YENI, B, groups_of, job_with, make_template, shape, val

from evrakci.pipeline.fastsplit import SplitOptions
from evrakci.pipeline.firms import ALIKE, OTHER_KEY
from evrakci.pipeline.job import GroupMark, job_from_dict, job_to_dict
from evrakci.pipeline.mentions import MENTIONS, find_names, mention_value, mentioned_names
from evrakci.pipeline.ocr.engine import Reading, Word
from evrakci.pipeline.runs import read_pages, read_runs, vote
from evrakci.pipeline.templates.keys import compare_key
from evrakci.pipeline.templates.model import Anchor, Section

ALFA = "ALFAKENT ÖRNEK GIDA TEKSTİL LİMİTED ŞİRKETİ"
ALFA_OLD = "ALFAKENT ÖRNEK TURİZM LİMİTED ŞİRKETİ"
BETA = "BETASU DENEME NAKLİYAT ANONİM ŞİRKETİ"


def key(text):
    return compare_key(text, ())


def test_a_known_name_is_found_anywhere_in_the_text_a_little_off():
    known = {key(ALFA): ALFA, key(BETA): BETA}
    texts = {
        "exact": key(f"Merkezi Örnekköy olan {ALFA} unvanlı şirketin"),
        "off": key("şirketimiz ALFAKENT ÖRNEK GIOA TEKSTIL LİMİTED ŞIRKETİ adına"),
        "both": key(f"{BETA} ile {ALFA} arasında"),
        "other": key("ALFAKENT ÖRNEK SPOR KULÜBÜ DERNEĞİ BAŞKANLIĞINA"),  # only the start
        "start_off": key("BLFAKENT ÖRNEK GIDA TEKSTİL LİMİTED ŞİRKETİ"),
        "blank": "",
    }
    assert find_names(texts, known) == {"exact": (ALFA,), "off": (ALFA,), "both": (ALFA, BETA)}


def test_short_names_are_not_looked_for():
    assert find_names({"p": key("ALFA LTD ŞTİ")}, {key("ALFA LTD"): "ALFA LTD"}) == {}


def test_a_shortened_name_is_its_first_words_and_the_legal_form():
    known = {key(ALFA): ALFA, key(BETA): BETA}
    texts = {
        "ltd": key("Konu ALFAKENT ÖRNEK LTD.ŞTİ. HK."),
        "as": key("Konu: BETASU DENEME A.Ş. hakkında"),
        "one_word": key("ALFAKENT LTD.ŞTİ."),
        "other_form": key("ALFAKENT ÖRNEK A.Ş."),
        "other_word": key("ALFAKENT ÖRNEK İNŞAAT LTD.ŞTİ."),
        "half_word": key("ALFAKENT ÖRN LTD.ŞTİ."),
    }
    assert find_names(texts, known) == {"ltd": (ALFA,), "as": (BETA,)}


def test_a_shortened_name_that_fits_two_names_says_nothing():
    texts = {"p": key("ALFAKENT ÖRNEK LTD.ŞTİ.")}
    assert find_names(texts, {key(ALFA): ALFA, key(ALFA_OLD): ALFA_OLD}) == {}
    spelled = ALFA.replace("GIDA", "GIOA")  # one name, read twice
    assert find_names(texts, {key(ALFA): ALFA, key(spelled): spelled}) == {"p": (ALFA, spelled)}


def names(*found):
    """A page with no readable label whose text has these names."""
    return found


def job_of(template, pages):
    """`job_with`, where a tuple of names is a page that only mentions them."""
    job = job_with(template, [None if isinstance(p, tuple) else p for p in pages])
    for pid, page in zip(job.ordered_page_ids(), pages, strict=True):
        if isinstance(page, tuple):
            job.page_values[pid] = {MENTIONS: mention_value(page)}
    return job


A1 = {SICIL: "1111", YENI: ALFA}
B1 = {SICIL: "2222", YENI: BETA}


def test_mentions_carry_a_firm_to_its_last_page():
    template = make_template()
    groups = groups_of(job_of(template, [A1, None, names(ALFA), None, names(BETA), B1]), template)
    assert shape(groups) == [[0, 1, 2, 3], [4, 5]]
    # page 3 lies between the firms; page 4 starts the next one
    assert {pid for g in groups for pid in g.marks} == {"a/3", "a/4"}


def test_the_next_firm_starts_at_the_first_page_that_names_it():
    """A cover letter names the firm, its second page is nearly empty, then come the keys."""
    template = make_template()
    groups = groups_of(job_of(template, [A1, names(ALFA), None, names(BETA), None, B1]), template)
    assert shape(groups) == [[0, 1, 2], [3, 4, 5]]
    assert "a/4" not in groups[1].marks


def test_a_mention_of_a_firm_that_is_not_next_to_the_page_moves_nothing():
    template = make_template()
    c = {SICIL: "3333", YENI: "GAMATEPE SINAMA İNŞAAT LİMİTED ŞİRKETİ"}
    groups = groups_of(job_of(template, [A1, names(c[YENI]), names(ALFA), B1, c]), template)
    assert shape(groups) == [[0, 1, 2], [3], [4]]
    assert "a/1" not in groups[0].marks  # between two pages of Alfa


def test_a_mention_of_the_other_party_inside_a_firms_pages_moves_nothing():
    template = make_template()
    groups = groups_of(job_of(template, [A1, names(BETA), names(ALFA), B1]), template)
    assert shape(groups) == [[0, 1, 2], [3]]


def test_a_name_without_a_key_among_one_firms_pages_is_that_firm():
    """The old ünvan stands on pages before and after the firm's only keyed page."""
    template = make_template()
    old = {YENI: ALFA_OLD}
    pages = [old, A1, None, names(ALFA_OLD), None, old, B1]
    groups = groups_of(job_of(template, pages), template)
    assert shape(groups) == [[0, 1, 2, 3, 4, 5], [6]]
    assert groups[0].marks == {}


def test_a_name_among_the_pages_of_two_firms_is_neither():
    template = make_template()
    bank = {YENI: "ORTAK SINAMA BANKASI ANONİM ŞİRKETİ"}
    groups = groups_of(job_of(template, [bank, A1, A1, bank, B1, B1, bank]), template)
    assert shape(groups) == [[0, 1, 2, 3], [4, 5, 6]]
    assert groups[0].marks["a/3"].reason == "okunamadi"


def test_a_name_group_that_only_starts_alike_is_marked_once():
    template = make_template()
    near = {YENI: ALFA_OLD}
    groups = groups_of(job_of(template, [A1, near, None, names(ALFA_OLD), near, B1]), template)
    assert shape(groups) == [[0, 1, 2, 3, 4], [5]]
    assert groups[0].marks == {"a/1": GroupMark("benzer", ALIKE, False)}


DELTA = "DELTAOVA SINAMA MADENCİLİK LİMİTED ŞİRKETİ"


def test_a_firm_no_key_was_read_with_gets_its_own_document():
    """A long name beside its label on two pages or more is a firm; its first page is marked."""
    template = make_template()
    pages = [A1, {YENI: DELTA}, None, names(DELTA), {YENI: DELTA}, B1]
    groups = groups_of(job_of(template, pages), template)
    assert shape(groups) == [[0], [1, 2, 3, 4], [5]]
    assert "a/1" in groups[1].marks
    # also when the pages after it are the last
    groups = groups_of(job_of(template, pages[:-1]), template)
    assert shape(groups) == [[0], [1, 2, 3, 4]]


def test_an_unknown_name_on_one_page_makes_no_document():
    """It may be the other party of a contract."""
    template = make_template()
    groups = groups_of(job_of(template, [A1, {YENI: DELTA}, B1]), template)
    assert shape(groups) == [[0, 1], [2]]
    assert "a/1" in groups[0].marks


def test_a_short_name_without_a_key_makes_no_document():
    template = make_template()
    short = {YENI: "DELTA AŞ"}
    groups = groups_of(job_of(template, [A1, short, short, B1]), template)
    assert shape(groups) == [[0, 1, 2], [3]]


def test_another_name_among_the_pages_of_a_firm_without_a_key_is_that_firm():
    template = make_template()
    delta, old = {YENI: DELTA}, {YENI: "EPSİLON SINAMA KERESTE LİMİTED ŞİRKETİ"}
    groups = groups_of(job_of(template, [A1, delta, old, delta, delta, B1]), template)
    assert shape(groups) == [[0], [1, 2, 3, 4], [5]]


def test_two_spellings_of_a_firm_without_a_key_are_one_document():
    template = make_template()
    first, odd = {YENI: DELTA}, {YENI: DELTA.replace("MADENCİLİK", "NAKLIYECLK")}
    groups = groups_of(job_of(template, [A1, first, first, odd, odd, B1]), template)
    assert shape(groups) == [[0], [1, 2, 3, 4], [5]]


def test_keys_of_two_kinds_with_one_long_name_are_one_firm():
    """The page that shows both the registry and the tax number is missing."""
    template = make_template()
    sicil, vkn = {SICIL: "1111"}, {VKN: "0000000018"}
    job = job_of(template, [sicil, {YENI: ALFA}, sicil, vkn, vkn, B1])
    for pid in ("a/0", "a/2", "a/3", "a/4"):
        job.page_values[pid][MENTIONS] = mention_value((ALFA,))
    assert shape(groups_of(job, template)) == [[0, 1, 2, 3, 4], [5]]


def test_an_invoice_that_names_its_buyer_is_not_the_buyers():
    """The seller's tax number stands on it, and the buyer's name only in the text."""
    template = make_template()
    job = job_of(template, [{VKN: "0000000018"}, A1, A1, B1])
    job.page_values["a/0"][MENTIONS] = mention_value((ALFA,))
    assert shape(groups_of(job, template)) == [[0], [1, 2], [3]]


def test_keys_of_two_kinds_that_share_only_the_bank_are_two_firms():
    template = make_template()
    bank = "ORTAK SINAMA BANKASI ANONİM ŞİRKETİ"
    tax = {VKN: "0000000018", YENI: BETA}
    job = job_of(template, [A1, A1, {YENI: bank}, tax, tax])
    for pid in ("a/1", "a/3"):
        job.page_values[pid][MENTIONS] = mention_value((bank,))
    groups = groups_of(job, template)
    assert [k for g in shape(groups) for k in g] == [0, 1, 2, 3, 4] and len(groups) == 2


def test_spellings_of_one_name_in_one_text_are_one_name():
    template = make_template()
    odd = ALFA_OLD.replace("TURİZM", "TUPIZN")
    pages = [{YENI: ALFA_OLD}, A1, {YENI: odd}, names(ALFA_OLD, odd), B1]
    groups = groups_of(job_of(template, pages), template)
    assert shape(groups) == [[0, 1, 2, 3], [4]]
    assert groups[0].marks == {}


def test_registry_numbers_one_digit_apart_are_two_firms():
    template = make_template()
    pages = [{SICIL: "5672"}, {SICIL: "5672"}, {SICIL: "5670"}, {SICIL: "5670"}]
    assert shape(groups_of(job_of(template, pages), template)) == [[0, 1], [2, 3]]
    # an unsure number near both is neither; near one, it is that one
    unsure = {SICIL: val("5671", 0.4)}
    groups = groups_of(job_of(template, [*pages[:2], unsure, *pages[2:]]), template)
    assert shape(groups) == [[0, 1, 2], [3, 4]]
    assert groups[0].marks["a/2"].reason == "okunamadi"


def test_a_branch_with_its_own_number_is_the_firm_of_the_same_long_name():
    template = make_template()
    branch = {SICIL: "5672", YENI: ALFA + " ÖRNEKKÖY ŞUBESİ"}
    groups = groups_of(job_of(template, [A1, A1, None, branch, B1]), template)
    assert shape(groups) == [[0, 1, 2, 3], [4]]
    mark = groups[0].marks["a/3"]  # staff see the other number
    assert mark.reason == "benzer" and "1111 / 5672" in mark.detail


def test_a_name_in_the_text_never_joins_two_firms_with_keys():
    template = make_template()
    job = job_of(template, [A1, A1, B1, B1])
    pids = job.ordered_page_ids()
    for pid in (pids[1], pids[2]):  # a contract between the two firms names both
        job.page_values[pid][MENTIONS] = mention_value((ALFA, BETA))
    assert shape(groups_of(job, template)) == [[0, 1], [2, 3]]


def test_a_key_of_another_kind_among_a_firms_pages_makes_no_firm():
    template = make_template()
    slip = {VKN: "0000000018"}  # the bank's tax number on a payment slip
    groups = groups_of(job_of(template, [A1, slip, None, A1, B1]), template)
    assert shape(groups) == [[0, 1, 2, 3], [4]]
    assert groups[0].marks == {"a/1": GroupMark("benzer", OTHER_KEY, False)}
    # with nothing of the firm behind it, it may be the next firm
    groups = groups_of(job_of(template, [A1, A1, slip, B1]), template)
    assert shape(groups) == [[0, 1], [2], [3]]


def test_a_page_with_a_key_gives_it_to_the_name_in_its_text():
    template = make_template()
    pages = [A1, {SICIL: "2222"}, {YENI: BETA}, names(BETA), {SICIL: "3333"}]
    job = job_of(template, pages)
    job.page_values["a/1"][MENTIONS] = mention_value((BETA,))
    groups = groups_of(job, template)
    assert shape(groups) == [[0], [1, 2, 3], [4]]
    assert "a/2" not in groups[1].marks and "a/3" not in groups[1].marks


def test_mentions_are_no_values_and_survive_saving():
    template = make_template()
    job = job_of(template, [A1, names(ALFA), B])
    back = job_from_dict(job_to_dict(job))
    assert mentioned_names(back.page_values["a/1"]) == (ALFA,)
    assert vote(template, [back.page_values["a/1"]]) == {}


class TextEngine:
    """Page n (told by its width) holds the given lines of words; a box reads the name."""

    name = "text"

    def __init__(self, pages):
        self.pages = pages

    def available(self):
        return None

    def read_page(self, image):
        out = []
        for row, text in enumerate(self.pages[image.width - 1000]):
            x = 20
            for word in text.split():
                out.append(Word(word, (x, 100 * row + 20, x + 12 * len(word), 100 * row + 60),
                                0.95))
                x += 12 * len(word) + 10
        return out

    def read_region(self, image):
        return Reading(ALFA, 0.95)


@pytest.mark.parametrize("fast", [False, True])
def test_reading_notes_the_names_each_page_mentions(fast):
    template = make_template(shapes=())
    template.add_section(YENI, Section(1, (0.0, 0.0, 400.0, 400.0),
                                       anchor=Anchor(["Unvan"], None, (1.0, -1.0, 60.0, 8.0))))
    job = job_with(template, [None, None, None])
    engine = TextEngine([["Unvan"], [f"Merkezi olan {ALFA} adına"], ["başka bir yazı"]])
    pids = job.ordered_page_ids()

    def image(pid):
        return Image.new("L", (1000 + pids.index(pid), 1400), 255)

    if fast:
        read_runs(job, template, pids, image, engine, SplitOptions(fast=True))
    else:
        read_pages(job, template, pids, image, engine)
    assert [mentioned_names(job.page_values[pid]) for pid in pids] == [(), (ALFA,), ()]
    assert val(ALFA).value == ALFA
