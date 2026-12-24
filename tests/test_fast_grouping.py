"""Değere göre böl with the fast split: fewer pages read, the same documents. Most tests here
are of the step-by-step search (`bisect` off); the bisect ones say so."""

import threading
import time

import pytest
from fakes import job_from_kinds
from PIL import Image

from evrakci.pipeline.fastsplit import SplitOptions
from evrakci.pipeline.ocr.engine import Reading
from evrakci.pipeline.plan import apply_plan, build_plan
from evrakci.pipeline.runs import propose_groups, read_pages, read_runs
from evrakci.pipeline.templates.model import Section, Template

# the step-by-step search; one reader, so that no page is read ahead in vain
STEPWISE = SplitOptions(fast=True, bisect=False, workers=1)


def template():
    t = Template("t1", "Deneme")
    t.add_variable("VKN")
    t.set_group_key("VKN", True)
    t.add_section("VKN", Section(1, (0, 0, 50, 20)))
    return t


class KeyEngine:
    """Reads page i's key: the page image's top-left pixel holds i."""

    name = "fake"

    def __init__(self, keys):
        self.keys = keys
        self.reads = 0

    def available(self):
        return None

    def read_region(self, image):
        self.reads += 1
        key = self.keys[image.getpixel((0, 0))]
        return Reading(key or "", 0.95 if key else 0.0)


def batch(keys, kinds=None):
    job = job_from_kinds({"a": kinds or "p" * len(keys)})
    ids = job.ordered_page_ids()
    index = {pid: i for i, pid in enumerate(ids)}

    def page_image(pid):
        img = Image.new("L", (800, 1100), 255)
        img.putpixel((0, 0), index[pid])
        return img

    return job, ids, page_image


def groups(job, t, ids, skipped=frozenset()):
    return [(len(g.page_ids), g.start) for g in propose_groups(job, t, ids, skipped)]


def runs_of(*runs):
    return [key for key, n in runs for _ in range(n)]


def full_and_fast(keys, **options):
    t = template()
    job, ids, page_image = batch(keys)
    full = KeyEngine(keys)
    read_pages(job, t, ids, page_image, full)
    expected = groups(job, t, ids)
    job2, ids2, page_image2 = batch(keys)
    fast = KeyEngine(keys)
    settings = SplitOptions(fast=True, **{"bisect": False, "workers": 1, **options})
    result = read_runs(job2, t, ids2, page_image2, fast, settings)
    return expected, groups(job2, t, ids2, result.skipped), full.reads, fast.reads, result


def test_long_runs_give_the_full_reads_documents_with_far_fewer_reads():
    keys = runs_of(("1111111111", 40), ("2222222222", 60), ("3333333333", 30))
    expected, got, full, fast, result = full_and_fast(keys, max_span=20)
    assert got == expected == [(40, "start"), (60, "degisti"), (30, "degisti")]
    assert full == 130 and fast < 45 and len(result.skipped) == 130 - fast


def test_one_page_documents_read_every_page():
    keys = [str(i) * 10 for i in range(10)]
    expected, got, full, fast, result = full_and_fast(keys)
    assert got == expected and fast == full == 10 and not result.skipped


def test_tekrar_beyond_the_span_is_still_found():
    keys = runs_of(("1111111111", 8), ("2222222222", 5), ("1111111111", 8))
    expected, got, *_ = full_and_fast(keys, max_span=4)
    assert got == expected and [s for _, s in got] == ["start", "degisti", "tekrar"]


def test_key_less_pages_inside_a_run():
    keys = runs_of(("1111111111", 6), (None, 1), ("1111111111", 6), ("2222222222", 5))
    expected, got, full, fast, _ = full_and_fast(keys, max_span=8)
    assert [n for n, _ in got] == [n for n, _ in expected] == [13, 5]
    assert fast < full


def test_off_is_the_full_read():
    keys = runs_of(("1111111111", 10), ("2222222222", 10))
    t = template()
    job, ids, page_image = batch(keys)
    engine = KeyEngine(keys)
    result = read_runs(job, t, ids, page_image, engine, SplitOptions(fast=False))
    assert engine.reads == 20 and result.read == 20 and not result.skipped


def test_existing_document_starts_stay_hard_boundaries():
    # a QR separator at page 10: two stretches, searched each on its own
    keys = runs_of(("1111111111", 10), (None, 1), ("1111111111", 9))
    t = template()
    job, ids, page_image = batch(keys, kinds="p" * 10 + "q" + "p" * 9)
    result = read_runs(job, t, ids, page_image, KeyEngine(keys), STEPWISE)
    got = propose_groups(job, t, ids, result.skipped)
    assert len(got) == 2 and got[1].start != "tekrar"


def test_a_stopped_fast_read_keeps_what_it_read():
    keys = runs_of(("1111111111", 30))
    t = template()
    job, ids, page_image = batch(keys)
    calls = []

    def stop():
        calls.append(1)
        return len(calls) > 3

    result = read_runs(job, t, ids, page_image, KeyEngine(keys), STEPWISE,
                       should_stop=stop)
    assert result.read == 3 and not result.skipped


def test_skipped_pages_have_no_marks_and_no_votes_and_the_plan_applies():
    keys = runs_of(("1111111111", 20), ("2222222222", 20))
    t = template()
    job, ids, page_image = batch(keys)
    for pid in ids:  # values from an earlier read of a different revision: must not vote
        job.page_values[pid] = {t.variables[0].key: __import__(
            "evrakci.pipeline.templates.values", fromlist=["VariableValue"]).VariableValue(
            "9999999999", 0.99, 0, False)}
    result = read_runs(job, t, ids, page_image, KeyEngine(keys), STEPWISE)
    assert result.skipped
    plan = build_plan(job, t, ids, {"a": "a.pdf"}, skipped=result.skipped)
    assert [len(g["pages"]) for g in plan["groups"]] == [20, 20]
    assert all(not g["marks"] for g in plan["groups"][:1])
    skipped_pages = [p for p in plan["pages"] if p.get("skipped")]
    assert len(skipped_pages) == len(result.skipped) and all(not p["values"]
                                                            for p in skipped_pages)
    values = [g["values"][t.variables[0].key]["value"] for g in plan["groups"]]
    assert values == ["1111111111", "2222222222"]
    applied = apply_plan(job, t, plan)
    assert applied.documents == 2


@pytest.mark.parametrize("seed", range(8))
def test_random_batches_match_the_full_read(seed):
    import random

    rng = random.Random(seed)
    keys = []
    for firm in range(rng.randint(2, 12)):
        keys += [str(firm % 10) * 9 + chr(65 + firm)] * rng.choice((1, 2, 3, 7, 15))
        if rng.random() < 0.2:
            keys.append(None)
    expected, got, full, fast, _ = full_and_fast(keys, max_span=6)
    assert got == expected and fast <= full


def test_a_near_key_is_read_around_and_grouped_as_the_full_read_does():
    # tolerance links "1111111112" to the run's key; the fast split never closes a gap on it
    keys = runs_of(("1111111111", 7), ("1111111112", 1), ("1111111111", 13))
    expected, got, full, fast, result = full_and_fast(keys, max_span=6)
    assert got == expected  # tolerance makes it one firm in both
    assert not {"a/6", "a/7", "a/8"} & result.skipped  # probed at 7, read around it


def test_applying_a_fast_plan_drops_the_stale_values_of_skipped_pages():
    from evrakci.pipeline.templates.values import VariableValue

    keys = runs_of(("1111111111", 20))
    t = template()
    job, ids, page_image = batch(keys)
    stale = VariableValue("9999999999", 0.99, 0, False)
    for pid in ids:
        job.page_values[pid] = {t.variables[0].key: stale}
    result = read_runs(job, t, ids, page_image, KeyEngine(keys), STEPWISE)
    plan = build_plan(job, t, ids, {"a": "a.pdf"}, skipped=result.skipped)
    apply_plan(job, t, plan)
    assert result.skipped and not any(pid in job.page_values for pid in result.skipped)
    assert all(v[t.variables[0].key].value == "1111111111" for v in job.page_values.values())


# -- bisect (the default): the range rule trusted ------------------------------------------------

@pytest.mark.parametrize("keys", [
    runs_of(("1111111111", 150), ("2222222222", 136)),
    runs_of(("1111111111", 60), ("2222222222", 170), ("3333333333", 56)),
    runs_of((None, 1), ("1111111111", 40), (None, 1), ("2222222222", 40)),
])
def test_bisect_gives_the_documents_of_a_full_read_with_few_reads(keys):
    expected, got, full_reads, fast_reads, result = full_and_fast(keys, bisect=True)
    assert got == expected
    assert result.read <= 25 < full_reads
    assert fast_reads <= 2 * 25  # with the pages free workers read ahead in vain


@pytest.mark.parametrize("seed", range(12))
def test_reading_ahead_changes_neither_the_pages_read_nor_the_documents(seed):
    """Free workers read pages the search may want next; only what it asks for may count,
    however the pages' reading times fall."""
    import random
    import time

    rng = random.Random(seed)
    share = rng.choice((0.2, 0.9))  # of the pages that have a key
    keys = [str(firm) * 10 if rng.random() < share else None
            for firm in rng.sample(range(1, 10), rng.randint(1, 5))
            for _ in range(rng.choice((1, 2, 8, 40)))]

    class SlowEngine(KeyEngine):
        def read_region(self, image):
            time.sleep(random.random() / 300)
            return super().read_region(image)

    def read(workers):
        t = template()
        job, ids, page_image = batch(keys)
        result = read_runs(job, t, ids, page_image, SlowEngine(keys),
                           SplitOptions(workers=workers))
        values = {pid: [v.value for v in job.page_values[pid].values()]
                  for pid in sorted(job.page_values)}
        return result.read, result.skipped, values, groups(job, t, ids, result.skipped)

    alone = read(1)
    assert read(6) == alone and alone[0] == len(alone[2])


def test_a_stopped_bisect_ends_with_only_whole_pages():
    keys = runs_of(("1111111111", 30), (None, 60), ("2222222222", 30))
    t = template()
    job, ids, page_image = batch(keys)
    engine = KeyEngine(keys)
    result = read_runs(job, t, ids, page_image, engine, SplitOptions(workers=4),
                       should_stop=lambda: engine.reads >= 10)
    assert 0 < result.read == len(job.page_values) < 30 and not result.skipped


def test_bisect_reads_the_probes_of_a_round_in_parallel():
    keys = runs_of(("1111111111", 30), ("2222222222", 30), ("3333333333", 30))
    expected, got, _full, _fast, result = full_and_fast(keys, bisect=True, workers=3)
    assert got == expected and result.read < 30


class CountingEngine(KeyEngine):
    """Slow enough that readers meet; `most` is how many were ever inside at once."""

    def __init__(self, keys):
        super().__init__(keys)
        self.lock = threading.Lock()
        self.inside = self.most = 0

    def read_region(self, image):
        with self.lock:
            self.inside += 1
            self.most = max(self.most, self.inside)
        time.sleep(0.005)
        try:
            return super().read_region(image)
        finally:
            with self.lock:
                self.inside -= 1


@pytest.mark.parametrize(("options", "kinds"), [
    ({"fast": False}, None),  # every page
    ({"bisect": False}, None),  # step by step
    ({}, None),  # the bisect over one stretch
    ({}, "pq" * 60),  # ... and over many short ones
    ({"bisect": False}, "pq" * 60),
])
def test_every_way_of_reading_uses_the_readers_and_gives_what_one_reader_gives(options, kinds):
    keys = runs_of(("1111111111", 40), (None, 5), ("2222222222", 45), ("3333333333", 30))

    t = template()

    def read(workers):
        job, ids, page_image = batch(keys, kinds)
        engine = CountingEngine(keys)
        result = read_runs(job, t, ids, page_image, engine,
                           SplitOptions(**options, workers=workers))
        return (result, {pid: job.page_values[pid] for pid in ids if pid in job.page_values},
                groups(job, t, ids, result.skipped)), engine.most

    alone, one = read(1)
    together, most = read(6)
    assert together == alone and one == 1
    assert 4 <= most <= 6


# -- bisect with mixed identifiers: any key or firm name can link two pages ----------------------

# section heights (mm) tell the fields apart
FIELDS = {"Sicil": 20, "Mersis": 25, "Ünvan": 30, "Eski": 35}


def mixed_template():
    t = Template("t2", "Karışık")
    for name, height in FIELDS.items():
        t.add_variable(name)
        t.add_section(name, Section(1, (0, 0, 50, height)))
    t.set_group_key("Sicil", True)
    t.set_group_key("Mersis", True)
    t.set_firm_name("Ünvan", True)
    t.set_firm_name("Eski", True)
    return t


class FieldEngine:
    """Page i's values: `pages[i]` maps a field to its text; the region's height says which."""

    name = "fake"

    def __init__(self, pages):
        self.pages = pages
        self.reads = 0
        self.lock = threading.Lock()
        self.by_height = {round(h / 25.4 * 300): name for name, h in FIELDS.items()}

    def available(self):
        return None

    def read_region(self, image):
        with self.lock:
            self.reads += 1
        field = self.by_height[min(self.by_height, key=lambda h: abs(h - image.height))]
        text = (self.pages[image.getpixel((0, 0))] or {}).get(field, "")
        return Reading(text, 0.95 if text else 0.0)


def mixed_full_and_fast(pages):
    t = mixed_template()
    job, ids, page_image = batch(pages)
    read_pages(job, t, ids, page_image, FieldEngine(pages))
    expected = groups(job, t, ids)
    job2, ids2, page_image2 = batch(pages)
    fast = FieldEngine(pages)
    result = read_runs(job2, t, ids2, page_image2, fast, SplitOptions(fast=True))
    return expected, groups(job2, t, ids2, result.skipped), fast.reads, result


A_SICIL, A_MERSIS, B_SICIL, B_MERSIS = "1111111111", "0123456789012345", "2222222222", \
    "0999999999999999"


def test_bisect_first_page_only_mersis_last_page_only_sicil_is_one_firm():
    pages = ([{"Mersis": A_MERSIS}] + [{}] * 20 + [{"Sicil": A_SICIL, "Mersis": A_MERSIS}]
             + [{}] * 20 + [{"Sicil": A_SICIL}])
    expected, got, _reads, result = mixed_full_and_fast(pages)
    assert got == expected and len(got) == 1  # unknown at first, linked by the middle page
    assert len(result.skipped) > 0


def test_bisect_never_cuts_between_pages_nothing_links_yet():
    a = [{"Ünvan": "ALFA LTD"}] * 10 + [{"Sicil": A_SICIL, "Ünvan": "ALFA LTD"}] * 10
    b = [{"Mersis": B_MERSIS, "Ünvan": "BETA AŞ"}] * 10 + [{"Mersis": B_MERSIS}] * 10
    expected, got, _reads, _result = mixed_full_and_fast(a + b)
    assert got == expected and [n for n, _ in got] == [20, 20]


def test_bisect_old_and_new_unvan_do_not_split_a_firm():
    old, new = "ALFA LTD", "ALFA GIDA TEKSTİL SANAYİ VE TİCARET ANONİM ŞİRKETİ"
    a = ([{"Ünvan": old}] * 8 + [{"Sicil": A_SICIL, "Eski": old, "Ünvan": new}]
         + [{"Ünvan": new}] * 8 + [{"Sicil": A_SICIL}] * 8)
    b = [{"Sicil": B_SICIL, "Ünvan": "BETA AŞ"}] * 15
    expected, got, _reads, _result = mixed_full_and_fast(a + b)
    assert got == expected and [n for n, _ in got] == [25, 15]


def test_bisect_with_conflicting_keys_reads_few_pages():
    a = [{"Sicil": A_SICIL, "Mersis": A_MERSIS}] * 60
    b = [{"Sicil": B_SICIL, "Mersis": B_MERSIS}] * 60
    expected, got, reads, result = mixed_full_and_fast(a + b)
    assert got == expected and len(result.skipped) > 90
