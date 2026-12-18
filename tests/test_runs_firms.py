"""Firm linking along the creation order (spec 2026-12-17 section 13.1). Page values are given
directly; nothing is read."""

import pytest
from fakes import job_from_kinds

from evrakci.pipeline.firms import BRIDGE, TWO_KEYS, PageKeys, RoleValue, link_firms, place
from evrakci.pipeline.job import UNCERTAIN_REASONS, GroupMark
from evrakci.pipeline.runs import propose_groups, vote
from evrakci.pipeline.templates.model import (
    Template,
    TemplateError,
    template_from_dict,
    template_revision,
    template_to_dict,
)
from evrakci.pipeline.templates.values import SectionReading, VariableValue

SICIL, VKN, YENI, ESKI, ADRES = "Sicil", "VKN", "Yeni ünvan", "Eski ünvan", "Adres"


def make_template(shapes=("####",)):
    template = Template("t1", "Deneme")
    for name in (SICIL, VKN, YENI, ESKI, ADRES):
        template.add_variable(name)
    template.set_group_key(SICIL, True)
    template.set_group_key(VKN, True)
    template.set_firm_name(YENI, True)
    template.set_firm_name(ESKI, True)
    for mask in shapes:
        template.add_shape(SICIL, mask)
    return template


def val(text, confidence=0.9, flagged=False):
    if flagged:
        return VariableValue("", 0.0, None, True, text, (SectionReading(0, text, confidence),))
    return VariableValue(text, confidence, 0, False, "", (SectionReading(0, text, confidence),))


def job_with(template, pages, batches=None):
    """pages: one dict per page {variable name: text | VariableValue}; None: nothing read."""
    if batches is None:
        job = job_from_kinds({"a": "p" * len(pages)})
    else:  # one-page files in the given order
        job = job_from_kinds({batch: "p" for batch in batches})
    for pid, values in zip(job.ordered_page_ids(), pages, strict=True):
        if values is None:
            continue
        job.page_values[pid] = {
            template.variable(name).key: text if isinstance(text, VariableValue) else val(text)
            for name, text in values.items()}
    return job


def groups_of(job, template):
    return propose_groups(job, template, job.ordered_page_ids())


def shape(groups):
    return [[int(p.split("/")[1]) for p in g.page_ids] for g in groups]


A = {SICIL: "1111", YENI: "ALFA LTD"}
B = {SICIL: "2222", YENI: "BETA AŞ"}


# -- roles in the template ------------------------------------------------------------------------

def test_a_variable_cannot_be_both_key_and_firm_name():
    template = make_template()
    with pytest.raises(TemplateError, match="hem gruplama anahtarı hem firma adı"):
        template.set_firm_name(SICIL, True)
    with pytest.raises(TemplateError, match="hem gruplama anahtarı hem firma adı"):
        template.set_group_key(YENI, True)


def test_firm_name_is_saved_only_when_on_and_not_in_the_revision():
    template = make_template(shapes=())
    before = template_revision(template)
    data = template_to_dict(template)
    by_name = {v["name"]: v for v in data["variables"]}
    assert by_name[YENI]["firm_name"] is True and "firm_name" not in by_name[ADRES]
    loaded = template_from_dict(data)
    assert [v.name for v in loaded.firm_names()] == [YENI, ESKI]
    template.set_firm_name(YENI, False)
    assert template_revision(template) == before
    by_name[SICIL]["firm_name"] = True
    with pytest.raises(TemplateError):
        template_from_dict(data)
    by_name[SICIL]["firm_name"] = "evet"
    with pytest.raises(TemplateError):
        template_from_dict(data)


def test_tekrar_is_an_uncertain_reason():
    assert "tekrar" in UNCERTAIN_REASONS


# -- linking ---------------------------------------------------------------------------------------

def test_key_and_name_on_one_page_link_pages_that_show_only_one_of_them():
    template = make_template()
    job = job_with(template, [B, B, {SICIL: "1111", YENI: "ALFA LTD"}, {YENI: "ALFA LTD"},
                              {SICIL: "1111"}])
    groups = groups_of(job, template)
    assert shape(groups) == [[0, 1], [2, 3, 4]]
    assert [g.firm for g in groups] == [1, 2]
    assert groups[1].marks == {"a/2": GroupMark("degisti", "Sicil: 2222 / 1111; Yeni ünvan: "
                                                "BETA AŞ / ALFA LTD", True)}


def test_values_within_the_tolerance_are_one_node_the_first_seen_one():
    pages = [PageKeys(f"p{i}", (RoleValue("s", False, text, 0.9, False),))
             for i, text in enumerate(["ABCD", "ABCE", "ABCD", "ABCF"])]
    links = link_firms(pages, 1, [], 0.7)
    assert {links.firm_of(p.page_id) for p in pages} == {1}
    assert links.labels == {1: "ABCD"}


def test_untrusted_values_only_look_a_group_up():
    low = (RoleValue("s", False, "1111", 0.4, False),)
    misfit = (RoleValue("s", False, "1111", 0.9, False, fits=False),)
    alone = link_firms([PageKeys("p0", low), PageKeys("p1", misfit)], 1, [], 0.7)
    assert alone.firm_of("p0") is None and alone.firm_of("p1") is None
    known = link_firms([PageKeys("p0", (RoleValue("s", False, "1111", 0.9, False),)),
                        PageKeys("p1", low), PageKeys("p2", misfit)], 1, [], 0.7)
    assert [known.firm_of(p) for p in ("p0", "p1", "p2")] == [1, 1, 1]
    assert known.strong == {"p0"} and known.loose_keys == {"p1", "p2"}


def test_a_broken_value_links_only_one_character_off():
    solid = PageKeys("p0", (RoleValue("s", False, "11112222", 0.9, False),))

    def firm(text, fits, confidence=0.9):
        page = PageKeys("p1", (RoleValue("s", False, text, confidence, False, fits=fits),))
        return link_firms([solid, page], 2, [], 0.7).firm_of("p1")

    assert firm("11112229", fits=False) == 1  # one off: a near miss
    assert firm("11112299", fits=False) is None  # two off: no value at all
    assert firm("11112299", fits=True, confidence=0.4) == 1  # fits: the tolerance (2)


def test_an_unsure_value_links_through_a_page_that_agrees():
    mersis = "0123456789012345"

    def page(pid, *values):
        return PageKeys(pid, tuple(RoleValue(var, var == "n", text, conf, False, fits=fits)
                                   for var, text, conf, fits in values))

    pages = [page("p0", ("s", "4711", 0.9, True), ("n", "ÖRNEK", 0.9, True)),
             page("p1", ("n", "ÖRNEK", 0.9, True), ("m", mersis, 0.4, True)),  # unsure
             page("p2", ("m", mersis, 0.5, True)),  # agrees with p1's unsure Mersis
             page("p3", ("m", mersis[:-1], 0.9, False)),  # broken, one off
             page("p4", ("m", "9999999999999999", 0.5, True)),
             page("p5", ("m", "9999999999999999", 0.5, True))]  # agree only with each other
    links = link_firms(pages, 1, [], 0.7)
    assert [links.firm_of(p.page_id) for p in pages] == [1, 1, 1, 1, None, None]
    assert links.strong == {"p0"}  # unsure values never make a firm of their own


def test_only_the_first_characters_are_compared_when_the_variable_says_so():
    head, branch = "0123456789000017", "0123456789000026"  # one firm: last digits differ
    other = "0987654321000017"

    def firms(chars):
        pages = [PageKeys(f"p{i}", (RoleValue("m", False, text, 0.9, False, chars=chars),))
                 for i, text in enumerate([head, branch, other])]
        links = link_firms(pages, 1, [], 0.7)
        return [links.firm_of(p.page_id) for p in pages]

    assert firms(0) == [1, 2, 3]
    assert firms(11) == [1, 1, 2]


def test_group_by_the_first_characters_of_a_key():
    template = make_template(shapes=())
    template.set_compare_chars(SICIL, 3)
    groups = groups_of(job_with(template, [{SICIL: "1110"}, {SICIL: "1119"},
                                           {SICIL: "2220"}]), template)
    assert shape(groups) == [[0, 1], [2]]


def test_a_group_never_holds_two_values_of_one_key():
    template = make_template()
    job = job_with(template, [{SICIL: "1111", VKN: "555"}, {SICIL: "1111", VKN: "555"},
                              {SICIL: "2222", VKN: "555"}, {SICIL: "2222"}])
    groups = groups_of(job, template)
    assert shape(groups) == [[0, 1], [2, 3]]
    mark = groups[1].marks["a/2"]
    assert mark.reason == "karisik" and mark.cut and mark.detail.startswith(TWO_KEYS)
    assert groups[0].firm != groups[1].firm


def test_a_page_joining_two_groups_that_each_rest_on_two_pages_is_held_back():
    template = make_template()
    pages = [{SICIL: "1111"}, {SICIL: "1111"}, {VKN: "999"}, {VKN: "999"},
             {SICIL: "1111", VKN: "999"}]
    groups = groups_of(job_with(template, pages), template)
    assert shape(groups) == [[0, 1], [2, 3, 4]]
    assert groups[1].marks["a/4"] == GroupMark("karisik", BRIDGE, False)
    assert groups[0].firm != groups[1].firm


def test_a_single_bridge_onto_a_one_page_group_joins():
    template = make_template()
    pages = [{SICIL: "1111"}, {SICIL: "1111"}, {VKN: "999"}, {SICIL: "1111", VKN: "999"}]
    groups = groups_of(job_with(template, pages), template)
    assert shape(groups) == [[0, 1, 2, 3]]
    assert groups[0].marks == {}


def test_names_alone_never_merge_two_keyed_groups():
    def page(pid, *values):
        return PageKeys(pid, tuple(RoleValue(var, var.startswith("n"), text, 0.9, False)
                                   for var, text in values))

    pages = [page("x0", ("s", "1111"), ("n1", "ALFA")), page("x1", ("s", "1111")),
             page("y0", ("s", "2222"), ("n2", "BETA")), page("y1", ("s", "2222")),
             page("z", ("n1", "ALFA"), ("n2", "BETA")), page("w", ("s", "2222"), ("n1", "ALFA"))]
    links = link_firms(pages, 1, [], 0.7)
    assert [links.firm_of(p.page_id) for p in pages] == [1, 1, 2, 2, None, 2]
    assert links.conflicts == {"w": BRIDGE}


def test_a_name_only_page_naming_both_neighbours_stays_flagged():
    template = make_template()
    x = {SICIL: "1111", YENI: "ALFA LTD"}
    y = {SICIL: "2222", ESKI: "BETA AŞ"}
    pages = [x, x, y, y, {YENI: "ALFA LTD", ESKI: "BETA AŞ"}, x, x]
    groups = groups_of(job_with(template, pages), template)
    assert shape(groups) == [[0, 1], [2, 3, 4], [5, 6]]
    assert groups[1].marks["a/4"] == GroupMark("okunamadi", "", False)
    assert [g.firm for g in groups] == [1, 2, 1]


# -- cutting along the creation order --------------------------------------------------------------

def test_cover_page_with_only_the_next_firms_name_joins_it():
    template = make_template()
    a = {SICIL: "1111", ESKI: "ALFA TİCARET"}
    b = {SICIL: "2222", ESKI: "BETA SANAYİ"}
    cover = {YENI: "BETA SANAYI"}  # another name variable, one character off
    groups = groups_of(job_with(template, [a, a, a, cover, b, b]), template)
    assert shape(groups) == [[0, 1, 2], [3, 4, 5]]
    assert groups[1].start == "degisti" and "a/3" in groups[1].marks
    assert "okunamadi" not in {m.reason for g in groups for m in g.marks.values()}


def test_cover_page_whose_name_is_linked_by_the_next_firm_joins_it():
    template = make_template()
    cover = {YENI: "BETA AŞ"}
    groups = groups_of(job_with(template, [A, A, cover, B, B]), template)
    assert shape(groups) == [[0, 1], [2, 3, 4]]
    assert [g.firm for g in groups] == [1, 2]


def test_a_name_close_to_neither_neighbour_stays_with_the_previous_document_flagged():
    template = make_template()
    a = {SICIL: "1111", ESKI: "ALFA TİCARET"}
    b = {SICIL: "2222", ESKI: "BETA SANAYİ"}
    groups = groups_of(job_with(template, [a, a, {YENI: "GAMA"}, b]), template)
    assert shape(groups) == [[0, 1, 2], [3]]
    assert groups[0].marks["a/2"] == GroupMark("okunamadi", "", False)


def test_sandwich_one_document_whatever_lies_between():
    template = make_template()
    misread = {SICIL: "11111"}  # fails ####, though stored unflagged
    pages = [A, None, {YENI: "ALFA LTD"}, misread, A]
    groups = groups_of(job_with(template, pages), template)
    assert shape(groups) == [[0, 1, 2, 3, 4]]
    assert groups[0].marks == {}  # between two pages of one firm: nothing is a guess


def test_sandwich_over_a_flagged_reading_of_another_firm():
    template = make_template()
    pages = [A, {SICIL: val("2222", 0.4, flagged=True)}, A]
    groups = groups_of(job_with(template, pages), template)
    assert shape(groups) == [[0, 1, 2]]
    assert groups[0].marks == {}


def test_trusted_key_of_another_firm_between_is_cut_around_both_karisik():
    template = make_template()
    groups = groups_of(job_with(template, [A, A, B, A, A]), template)
    assert shape(groups) == [[0, 1], [2], [3, 4]]
    detail = "1111 firmasının sayfaları arasında 2222 firmasının anahtarı var"
    assert groups[1].marks["a/2"] == GroupMark("karisik", detail, True)
    assert groups[2].marks["a/3"] == GroupMark("karisik", detail, True)
    assert [g.firm for g in groups] == [1, 2, 1]


def test_a_firm_again_after_another_firms_document_is_tekrar():
    template = make_template()
    groups = groups_of(job_with(template, [A, A, B, B, B, A, A]), template)
    assert shape(groups) == [[0, 1], [2, 3, 4], [5, 6]]
    assert [g.start for g in groups] == ["start", "degisti", "tekrar"]
    assert groups[2].marks["a/5"] == GroupMark("tekrar", "Bu firma daha önce de geçti: s. 1",
                                               True)
    assert [g.firm for g in groups] == [1, 2, 1]


def test_only_pages_whose_firm_is_a_guess_are_marked():
    template = make_template()
    groups = groups_of(job_with(template, [A, None, None, A, None, None, B, None]), template)
    assert shape(groups) == [[0, 1, 2, 3, 4, 5], [6, 7]]
    marked = sorted(pid for g in groups for pid, m in g.marks.items() if m.reason == "okunamadi")
    assert marked == ["a/4", "a/5", "a/7"]  # after A's last key, and after B's


def test_page_with_nothing_stays_with_the_previous_document():
    template = make_template()
    groups = groups_of(job_with(template, [A, A, None, B]), template)
    assert shape(groups) == [[0, 1, 2], [3]]
    assert groups[0].marks["a/2"] == GroupMark("okunamadi", "", False)


def test_a_keys_only_template_still_cuts_where_the_key_changes():
    template = Template("t1", "Deneme")
    template.add_variable(VKN)
    template.set_group_key(VKN, True)
    groups = groups_of(job_with(template, [{VKN: "111"}] * 2 + [{VKN: "222"}] * 2), template)
    assert shape(groups) == [[0, 1], [2, 3]]
    assert groups[1].marks["a/2"] == GroupMark("degisti", "VKN: 111 / 222", True)


def test_names_only_template_cuts_by_name():
    template = Template("t1", "Deneme")
    template.add_variable(YENI)
    template.set_firm_name(YENI, True)
    pages = [{YENI: "ALFA"}, {YENI: "ALFA"}, {YENI: "BETA"}, {YENI: "BETA"}]
    groups = groups_of(job_with(template, pages), template)
    assert shape(groups) == [[0, 1], [2, 3]]


# -- staff marks, determinism, order ---------------------------------------------------------------

def test_staff_marks_survive_recomputation_unchanged():
    template = make_template()
    job = job_with(template, [A, A, A, A, B, B])
    job.group_marks["a/2"] = GroupMark("elle", "", True)
    job.group_marks["a/4"] = GroupMark("kaldirildi", "personel", False)
    job.group_marks["a/1"] = GroupMark("degisti", "eski", True)  # a machine mark: replaced
    for _ in range(2):
        groups = groups_of(job, template)
        assert shape(groups) == [[0, 1], [2, 3, 4], [5]]
        assert groups[1].start == "elle"
        assert groups[1].marks["a/4"] == GroupMark("kaldirildi", "personel", False)
        assert "a/1" not in groups[0].marks
    assert job.group_marks["a/2"] == GroupMark("elle", "", True)


def test_confirmed_marks_survive_recomputation():
    template = make_template()
    job = job_with(template, [A, A, A, A, B, B])
    job.group_marks["a/4"] = GroupMark("onaylandi", "personel", True)  # a confirmed cut
    job.group_marks["a/2"] = GroupMark("onaylandi", "personel", False)  # a confirmed non-cut
    for _ in range(2):
        groups = groups_of(job, template)
        assert shape(groups) == [[0, 1, 2, 3], [4, 5]]
        assert groups[0].marks["a/2"] == GroupMark("onaylandi", "personel", False)
        assert groups[1].start == "elle"
        assert not any(m.reason in UNCERTAIN_REASONS for g in groups for m in g.marks.values())


def test_same_input_twice_gives_identical_groups():
    template = make_template()
    pages = [A, {YENI: "ALFA LTD"}, None, B, {SICIL: "1111", VKN: "9"}, B, A, {VKN: "9"}]
    job = job_with(template, pages)
    assert groups_of(job, template) == groups_of(job, template)


def test_pages_with_equal_timestamps_keep_their_given_order():
    template = make_template()
    batches = ["z", "a", "m", "b"]  # files of one second, in the order the input gave them
    job = job_with(template, [A, B, A, B], batches=batches)
    groups = groups_of(job, template)
    assert [p for g in groups for p in g.page_ids] == job.ordered_page_ids()
    assert [p.split("/")[0] for g in groups for p in g.page_ids] == batches


def test_place_never_reorders_and_keeps_none_without_names():
    pages = [PageKeys("p0", (RoleValue("s", False, "1", 0.9, False),)), PageKeys("p1"),
             PageKeys("p2", (RoleValue("s", False, "2", 0.9, False),))]
    links = link_firms(pages, 0, [], 0.7)
    placement = place(["p0", "p1", "p2"], links, 0)
    assert placement.firms == (1, None, 2) and not placement.unplaced


# -- vote with shapes ------------------------------------------------------------------------------

def test_vote_drops_readings_that_fit_no_shape_when_one_fits():
    template = make_template()
    key = template.variable(SICIL).key
    pages = [{key: val("11111")}, {key: val("11111")}, {key: val("1111")}]
    outcome = vote(template, pages)[key]
    assert outcome.value.value == "1111" and not outcome.value.flagged
    assert (outcome.support, outcome.of) == (1, 3)


def test_vote_with_no_fitting_reading_runs_as_before_but_stays_flagged():
    template = make_template()
    key = template.variable(SICIL).key
    outcome = vote(template, [{key: val("11111")}, {key: val("11111")}])[key]
    assert outcome.value.flagged and outcome.value.suggestion == "11111"
    assert outcome.support == 2


# -- fix round 1: an untrusted reading never starts a document by itself --------------------------

C = {SICIL: "3333", YENI: "GAMA AŞ"}


@pytest.mark.parametrize("misread", [{SICIL: "22222"}, {SICIL: val("2222", 0.3)}],
                         ids=["shape", "confidence"])
def test_an_untrusted_reading_of_a_firm_not_next_to_it_stays_in_the_current_run(misread):
    template = make_template()
    groups = groups_of(job_with(template, [B, B, A, A, misread, C, C]), template)
    assert shape(groups) == [[0, 1], [2, 3, 4], [5, 6]]
    assert groups[1].marks["a/4"] == GroupMark("okunamadi", "", False)
    assert groups[2].start == "degisti"


def test_an_untrusted_reading_on_the_last_page_stays_in_the_current_run():
    template = make_template()
    groups = groups_of(job_with(template, [B, B, A, A, {SICIL: "22222"}]), template)
    assert shape(groups) == [[0, 1], [2, 3, 4]]
    assert groups[1].marks["a/4"] == GroupMark("okunamadi", "", False)


def test_an_untrusted_reading_of_the_next_firm_may_move_the_cut_one_page_earlier():
    template = make_template()
    groups = groups_of(job_with(template, [A, A, {SICIL: "22222"}, B, B]), template)
    assert shape(groups) == [[0, 1], [2, 3, 4]]
    assert groups[1].marks["a/2"] == GroupMark("okunamadi", "", True)


def test_an_old_name_read_under_another_name_variable_is_the_same_firm():
    """A page with both Eski and Yeni ünvan ties the two names; elsewhere the old name may
    stand under the plain ünvan label (another variable) and is still that firm."""
    def v(variable, text, name=True):
        return RoleValue(variable, name, text, 0.9, False)
    both = PageKeys("p0", (v("sicil", "1111", name=False), v("yeni", "ALFA GIDA TEKSTİL AŞ"),
                           v("eski", "ALFA LTD")))
    old_only = PageKeys("p1", (v("yeni", "ALFA LTD"),))
    links = link_firms([both, old_only], 1, (), 0.7)
    assert links.firm_of("p1") == links.firm_of("p0") == 1


def test_a_value_whose_label_repeats_on_the_page_never_cuts():
    """A gazette page lists many firms: a key read beside a repeated label is another firm's
    as often as not, so it only looks a firm up."""
    from evrakci.pipeline.templates.read import REPEATED

    template = make_template()
    gazette = VariableValue("2222", 0.9, 0, False, "", (SectionReading(0, "2222", 0.9, REPEATED),))
    groups = groups_of(job_with(template, [A, A, {SICIL: gazette}, A, A]), template)
    assert shape(groups) == [[0, 1, 2, 3, 4]]
