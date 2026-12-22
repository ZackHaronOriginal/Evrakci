"""`evrakci sablon ...` commands: make and edit templates from the command line."""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

import pypdfium2 as pdfium

from evrakci.cli.errors import UserError
from evrakci.pipeline import select
from evrakci.pipeline.ocr.tesseract import default_engine
from evrakci.pipeline.render import DPI, PageRenderer
from evrakci.pipeline.templates.label_lists import used_by
from evrakci.pipeline.templates.locate import LABEL_WIDTH_MM, LINE_HEIGHT_MM, quick_range
from evrakci.pipeline.templates.model import (
    DEFAULT_GAP_MM,
    PAPER_CHECK_NOTE,
    Anchor,
    Section,
    Template,
    TemplateError,
    needs_paper_check,
    template_to_dict,
)
from evrakci.pipeline.templates.read import LabelFinding, read_document
from evrakci.pipeline.templates.store import DifferingLists, TemplateStore, default_template_root


def template_store(args: argparse.Namespace) -> TemplateStore:
    return TemplateStore(args.sablon_kok or default_template_root())


def load_template(store: TemplateStore, template_id: str) -> Template:
    try:
        return store.load(template_id)
    except KeyError:
        raise UserError(f"Şablon bulunamadı: {template_id}") from None
    except TemplateError as error:
        raise UserError(str(error)) from None


def page_text(page: int) -> str:
    return "son" if page == -1 else f"sondan {-page}." if page < 0 else str(page)


def parse_page(text: str) -> int:
    if text.strip().casefold() == "son":
        return -1
    try:
        page = int(text)
    except ValueError:
        raise UserError(f"Geçersiz sayfa: {text} (1, 2, ... veya son)") from None
    if page == 0:
        raise UserError("Sayfa 0 olamaz: 1 ilk sayfa, son veya -1 son sayfadır.")
    return page


def parse_box(text: str) -> tuple[float, float, float, float]:
    try:
        values = tuple(float(v.replace(" ", "")) for v in text.split(","))
    except ValueError:
        raise UserError(f"Geçersiz kutu: {text} (x0,y0,x1,y1 milimetre)") from None
    if len(values) != 4:
        raise UserError(f"Geçersiz kutu: {text} (4 sayı gerekli: x0,y0,x1,y1)")
    return values  # type: ignore[return-value]


def _edit(args: argparse.Namespace, change) -> int:
    store = template_store(args)
    template = load_template(store, args.id)
    try:
        message = change(template)
    except TemplateError as error:
        raise UserError(str(error)) from None
    store.save(template)
    print(message)
    return 0


def create(args, _jobs) -> int:
    try:
        template = template_store(args).create(args.ad)
    except TemplateError as error:
        raise UserError(str(error)) from None
    print(f"Şablon oluşturuldu: {template.name}")
    print(template.id)
    return 0


def list_templates(args, _jobs) -> int:
    def unreadable(template_id: str) -> None:
        import sys

        print(f"Okunamayan şablon: {template_id}", file=sys.stderr)

    for template in template_store(args).list(on_error=unreadable):
        print(f"{template.id}  {template.name}  {len(template.variables)} değişken")
    return 0


def show(args, _jobs) -> int:
    template = load_template(template_store(args), args.id)
    if args.json:
        print(json.dumps(template_to_dict(template), ensure_ascii=False, indent=1))
        return 0
    print(f"{template.name} ({template.id})")
    print(f"Dosya adı kalıbı: {template.filename_pattern or '(yok)'}")
    print(f"Güven eşiği: {template.min_confidence}")
    if needs_paper_check(template):
        print("Uyarı: " + PAPER_CHECK_NOTE)
    if template.strip_suffixes:
        print("Kaldırılacak ekler: " + ", ".join(template.strip_suffixes))
    for variable in template.variables:
        mark = " (zorunlu)" if variable.required else ""
        print(f"- {variable.name}{mark}")
        roles = [text for on, text in ((variable.group_key, "gruplama anahtarı"),
                                       (variable.firm_name, "firma adı"),
                                       (variable.strip_suffixes, "ekler kaldırılır"),
                                       (variable.compare_chars,
                                        f"ilk {variable.compare_chars} karakter karşılaştırılır"))
                 if on]
        if roles:
            print("    " + ", ".join(roles))
        if variable.shapes:
            print("    biçimler: " + ", ".join(variable.shapes))
        if not variable.sections:
            print("    bölüm yok")
        for number, section in enumerate(variable.sections, start=1):
            box = ", ".join(f"{v:g}" for v in section.box_mm)
            example = f", örnek: {section.example}" if section.example else ""
            area = "arama alanı" if section.anchor is not None else "kutu"
            print(f"    {number}. sayfa {page_text(section.page)}, {area} {box} mm{example}")
            if section.anchor is not None:
                print("       " + describe_anchor(section))
    return 0


def describe_anchor(section: Section) -> str:
    anchor = section.anchor
    labels = ", ".join(f'"{label}"' for label in anchor.labels) or "(yalnız ortak liste)"
    parts = [f"etiket: {labels}"]
    if anchor.shared is not None:
        parts.append(f"ortak liste: {anchor.shared}")
    parts.append("aralık " + " ".join(f"{v:g}" for v in anchor.range_mm) + " mm")
    if anchor.strip:
        parts.append(f"şerit (boşluk {anchor.gap_mm:g} mm)")
    elif anchor.gap_mm != DEFAULT_GAP_MM:
        parts.append(f"boşluk {anchor.gap_mm:g} mm")
    if section.sensitive:
        parts.append("hassas alan")
    return "; ".join(parts)


def delete(args, _jobs) -> int:
    try:
        template_store(args).delete(args.id)
    except KeyError:
        raise UserError(f"Şablon bulunamadı: {args.id}") from None
    print(f"Şablon silindi: {args.id}")
    return 0


def add_variable(args, _jobs) -> int:
    def change(t: Template) -> str:
        variable = t.add_variable(args.ad, required=args.zorunlu)
        return f"Değişken eklendi: {variable.name}"

    return _edit(args, change)


def remove_variable(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.remove_variable(args.ad)
        return f"Değişken silindi: {args.ad}"

    return _edit(args, change)


def rename_variable(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.rename_variable(args.eski, args.yeni)
        return f"Değişken yeniden adlandırıldı: {args.eski} → {args.yeni.strip()}"

    return _edit(args, change)


def set_required(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.set_required(args.ad, args.durum == "evet")
        return f"{args.ad}: {'zorunlu' if args.durum == 'evet' else 'isteğe bağlı'}"

    return _edit(args, change)


def add_section(args, _jobs) -> int:
    page, box = parse_page(args.sayfa), parse_box(args.kutu)

    def change(t: Template) -> str:
        example = Path(args.ornek).name if args.ornek else None
        t.add_section(args.ad, Section(page, box, example))
        count = len(t.variable(args.ad).sections)
        return f"{args.ad}: {count}. bölüm eklendi (sayfa {page_text(page)})"

    return _edit(args, change)


def remove_section(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.remove_section(args.ad, args.sira - 1)
        return f"{args.ad}: {args.sira}. bölüm silindi"

    return _edit(args, change)


def move_section(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.move_section(args.ad, args.sira - 1, args.yeni_sira - 1)
        return f"{args.ad}: {args.sira}. bölüm {args.yeni_sira}. sıraya taşındı"

    return _edit(args, change)


def set_pattern(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.set_pattern(args.kalip)
        return f"Dosya adı kalıbı: {args.kalip}"

    return _edit(args, change)


def set_threshold(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.set_min_confidence(args.deger)
        return f"Güven eşiği: {args.deger}"

    return _edit(args, change)


def parse_params(items: list[str] | None) -> dict:
    """`--ayar ANAHTAR=DEGER` (repeatable): the value is read as JSON (0.005, true, [1, 2]),
    else kept as text."""
    params: dict = {}
    for item in items or []:
        key, equals, value = item.partition("=")
        if not equals or not key.strip():
            raise UserError(f"Geçersiz ayar: {item} (ANAHTAR=DEGER)")
        try:
            params[key.strip()] = json.loads(value)
        except ValueError:
            params[key.strip()] = value
    return params


def add_saved_filter(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.add_saved_filter(args.filtre_adi, args.olcut, parse_params(args.ayar))
        return f"Kayıtlı filtre eklendi: {t.saved_filters[-1].name}"

    return _edit(args, change)


def remove_saved_filter(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.remove_saved_filter(args.filtre_adi)
        return "Kayıtlı filtre silindi"

    return _edit(args, change)


def list_saved_filters(args, _jobs) -> int:
    template = load_template(template_store(args), args.id)
    if not template.saved_filters:
        print("Kayıtlı filtreler: (yok)")
    for item in template.saved_filters:
        settings = json.dumps(item.params, ensure_ascii=False)
        print(f"{item.name}  {item.kind}  {settings}")
    return 0


def set_group_key(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.set_group_key(args.ad, args.durum == "acik")
        return f"{args.ad}: gruplama anahtarı {'açık' if args.durum == 'acik' else 'kapalı'}"

    return _edit(args, change)


def equivalents(args, _jobs) -> int:
    action, values = args.islem, args.degerler
    if action == "listele":
        template = load_template(template_store(args), args.id)
        if not template.equivalents:
            print("Eşdeğer ifadeler: (yok)")
        for number, (find, replace) in enumerate(template.equivalents, start=1):
            print(f"{number}. {find} → {replace or '(boş)'}")
        return 0
    if action == "ekle":
        if len(values) != 2:
            raise UserError('Kullanım: esdeger SABLON ekle BUL DEGISTIR (boş için "")')

        def change(t: Template) -> str:
            t.add_equivalent(values[0], values[1])
            find, replace = t.equivalents[-1]
            return f"Eşdeğer ifade eklendi: {find} → {replace or '(boş)'}"
    else:
        try:
            number = int(values[0]) if len(values) == 1 else None
        except ValueError:
            number = None
        if number is None:
            raise UserError("Kullanım: esdeger SABLON kaldir SIRA (1'den başlar)")

        def change(t: Template) -> str:
            t.remove_equivalent(number - 1)
            return f"Eşdeğer ifade silindi: {number}. sıra"

    return _edit(args, change)


def set_group_tolerance(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.set_group_tolerance(args.deger)
        return f"Benzerlik payı: {args.deger}"

    return _edit(args, change)



def set_label(args, _jobs) -> int:
    number = args.bolum
    if sum([bool(args.aralik), args.sag, args.alt]) > 1:
        raise UserError("Aralık için --aralik, --sag ve --alt'ten yalnızca biri verilebilir.")
    if args.ortak is not None and template_store(args).label_lists().get(args.ortak) is None:
        raise UserError(f"Ortak etiket listesi yok: {args.ortak}")

    def change(t: Template) -> str:
        sections = t._section_index(args.ad, number - 1)
        section = sections[number - 1]
        if args.kaldir:
            sections[number - 1] = dataclasses.replace(section, anchor=None, sensitive=False)
            return f"{args.ad}: {number}. bölüm düz kutu oldu"
        base = section.anchor
        labels = list(args.etiket) if args.etiket else (list(base.labels) if base else [])
        shared = args.ortak if args.ortak is not None else (base.shared if base else None)
        if not labels and shared is None:
            raise TemplateError("Etiket bölümü için en az bir --etiket ya da --ortak verin.")
        if args.aralik:
            value_range = tuple(args.aralik)
        elif args.alt:
            value_range = quick_range("below", section.box_mm, line_mm=args.satir_yuksekligi,
                                      label_mm=args.etiket_genisligi)
        elif args.sag or base is None:
            value_range = quick_range("right", section.box_mm, line_mm=args.satir_yuksekligi)
        else:
            value_range = base.range_mm
        gap = args.bosluk if args.bosluk is not None else (base.gap_mm if base else DEFAULT_GAP_MM)
        anchor = Anchor(labels, shared, value_range, args.serit or bool(base and base.strip), gap)
        sections[number - 1] = dataclasses.replace(
            section, anchor=anchor, sensitive=args.hassas or section.sensitive)
        return (f"{args.ad}: {number}. bölüm etiket bölümü oldu "
                f"({describe_anchor(sections[number - 1])})")

    return _edit(args, change)


def _list_action(args, items: list[str], title: str, empty: str, add, remove, noun: str) -> int:
    """Shared by `bicim` and `ek`: ekle DEGER, kaldir SIRA, listele."""
    action, value = args.islem, args.deger
    if action == "listele":
        if not items:
            print(f"{title}: {empty}")
        for number, item in enumerate(items, start=1):
            print(f"{number}. {item}")
        return 0
    if value is None:
        raise UserError(f"Kullanım: {action} için bir değer verin.")
    if action == "ekle":
        add(value)
        print(f"{noun} eklendi: {value.strip()}")
        return 0
    try:
        number = int(value)
    except ValueError:
        raise UserError(f"Kullanım: kaldir SIRA ({noun} sırası, 1'den başlar)") from None
    remove(number - 1)
    print(f"{noun} silindi: {number}. sıra")
    return 0


def _template_edit(args, apply) -> int:
    """Load, let `apply(template)` print and change, save only when it changed something."""
    store = template_store(args)
    template = load_template(store, args.id)
    try:
        changed = apply(template)
    except TemplateError as error:
        raise UserError(str(error)) from None
    if changed:
        store.save(template)
    return 0


def shape_command(args, _jobs) -> int:
    def apply(t: Template) -> bool:
        variable = t.variable(args.ad)
        _list_action(args, variable.shapes, "Biçimler", "(yok)",
                     lambda mask: t.add_shape(args.ad, mask),
                     lambda index: t.remove_shape(args.ad, index), "Biçim")
        return args.islem != "listele"

    return _template_edit(args, apply)


def suffix_command(args, _jobs) -> int:
    def apply(t: Template) -> bool:
        if args.islem in ("ekle", "kaldir", "listele"):
            _list_action(args, t.strip_suffixes, "Kaldırılacak ekler", "(yok)",
                         t.add_suffix, t.remove_suffix, "Ek")
            return args.islem != "listele"
        if args.deger not in ("acik", "kapali"):
            raise UserError("Kullanım: ek SABLON ekle|kaldir|listele ya da "
                            "ek SABLON DEGISKEN acik|kapali")
        t.set_strip_suffixes(args.islem, args.deger == "acik")
        print(f"{args.islem}: ekler {'kaldırılır' if args.deger == 'acik' else 'kaldırılmaz'}")
        return True

    return _template_edit(args, apply)


def set_firm_name(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.set_firm_name(args.ad, args.durum == "acik")
        return f"{args.ad}: firma adı {'açık' if args.durum == 'acik' else 'kapalı'}"

    return _edit(args, change)


def set_compare_chars(args, _jobs) -> int:
    def change(t: Template) -> str:
        t.set_compare_chars(args.ad, args.sayi)
        return (f"{args.ad}: gruplarken ilk {args.sayi} karakter karşılaştırılır" if args.sayi
                else f"{args.ad}: gruplarken değerin tümü karşılaştırılır")

    return _edit(args, change)


def _list_lines(item) -> list[str]:
    kind = f" ({item.kind})" if item.kind else ""
    return [f"{item.name}{kind}  {len(item.variants)} etiket",
            *(f"  {number}. {variant}" for number, variant in enumerate(item.variants, start=1))]


def create_list(args, _jobs) -> int:
    item = template_store(args).label_lists().create(args.ad, args.tur or "")
    print(f"Ortak etiket listesi oluşturuldu: {item.name}")
    return 0


def add_list_label(args, _jobs) -> int:
    template_store(args).label_lists().add(args.ad, args.etiket)
    print(f"Etiket eklendi: {args.etiket.strip()}")
    return 0


def remove_list_label(args, _jobs) -> int:
    lists = template_store(args).label_lists()
    item = lists.get(args.ad)
    if item is None:
        raise UserError(f"Ortak etiket listesi yok: {args.ad}")
    if not 1 <= args.sira <= len(item.variants):
        raise UserError(f"Etiket yok: {args.sira}. sıra")
    lists.remove(args.ad, item.variants[args.sira - 1])
    print(f"Etiket silindi: {args.sira}. sıra")
    return 0


def show_lists(args, _jobs) -> int:
    lists = template_store(args).label_lists()
    if args.ad:
        item = lists.get(args.ad)
        if item is None:
            raise UserError(f"Ortak etiket listesi yok: {args.ad}")
        found = [item]
    else:
        found = lists.all()
        if not found:
            print("Ortak etiket listeleri: (yok)")
    for item in found:
        for line in _list_lines(item):
            print(line)
    return 0


def delete_list(args, _jobs) -> int:
    store = template_store(args)
    item = store.label_lists().get(args.ad)
    if item is None:
        raise UserError(f"Ortak etiket listesi yok: {args.ad}")
    users = used_by(item.name, store)
    if users:
        raise UserError("Ortak liste şablonlarda kullanıldığı için önce şablonlardan ayırın: "
                        f"{', '.join(users)}.")
    store.label_lists().delete(item.name, store)
    print(f"Ortak etiket listesi silindi: {item.name}")
    return 0


def export(args, _jobs) -> int:
    store = template_store(args)
    load_template(store, args.id)
    store.export(args.id, args.dosya)
    print(f"Şablon dışa aktarıldı: {args.dosya}")
    return 0


def import_template(args, _jobs) -> int:
    merge = True if args.birlestir else False if args.atla else None
    try:
        template = template_store(args).import_file(args.dosya, merge=merge)
    except DifferingLists as error:
        raise UserError(f"Bu makinede farklı içerikli ortak liste var ({', '.join(error.names)}), "
                        "birleştirmek için --birlestir, buradakini korumak için --atla "
                        "ekleyin.") from None
    except TemplateError as error:
        raise UserError(str(error)) from None
    print(f"Şablon içe aktarıldı: {template.name}")
    print(template.id)
    return 0


def describe_values(values: dict, names: dict[str, str], indent: str = "") -> list[str]:
    """Human-readable lines for read values: the chosen reading, then every variant."""
    lines = []
    for key, value in values.items():
        name = names.get(key, key)
        if value.flagged:
            hint = f' (öneri: "{value.suggestion}")' if value.suggestion else ""
            reason = "" if value.readings else " (bölüm yok: kutu çizilmemiş)"
            lines.append(f"{indent}{name}: OKUNAMADI{hint}{reason}")
        else:
            lines.append(
                f'{indent}{name}: "{value.value}" (bölüm {value.section + 1}, '
                f"güven %{round(value.confidence * 100)})"
            )
        for reading in value.readings:
            problem = f" [{reading.problem}]" if reading.problem else ""
            lines.append(
                f'{indent}    {reading.section + 1}. bölüm: "{reading.text}" '
                f"(güven %{round(reading.confidence * 100)}){problem}"
            )
    return lines


def describe_labels(template: Template, values: dict, found: list[LabelFinding]) -> list[str]:
    """One line per label section: where its label was found and the region read, or why not."""
    where = {(f.key, f.section): f for f in found}
    lines = []
    for variable in template.variables:
        for number, section in enumerate(variable.sections):
            if section.anchor is None:
                continue
            head = f"Etiket: {variable.name}, {number + 1}. bölüm: "
            finding = where.get((variable.key, number))
            if finding is None:
                value = values.get(variable.key)
                reading = next((r for r in (value.readings if value else ())
                                if r.section == number), None)
                lines.append(head + (reading.problem if reading and reading.problem
                                     else "etiket aranamadı"))
                continue
            if finding.region is None:
                area = "okunacak alan sayfanın dışında"
            else:
                mm = ", ".join(f"{v / DPI * 25.4:.1f}" for v in finding.region)
                area = f"okunan alan {mm} mm"
            lines.append(f'{head}sayfa {finding.page}, "{finding.text}" bulundu; {area}')
    return lines


def test_template(args, _jobs) -> int:
    template = load_template(template_store(args), args.id)
    if not args.ornek.is_file():
        raise UserError(f"Dosya bulunamadı: {args.ornek}")
    engine = default_engine()
    reason = engine.available()
    if reason:
        raise UserError(reason)
    try:
        pdf = pdfium.PdfDocument(str(args.ornek))
        page_count = len(pdf)
        pdf.close()
    except pdfium.PdfiumError:
        raise UserError(f"PDF açılamadı: {args.ornek.name}") from None
    try:
        found: list[LabelFinding] = []
        with PageRenderer(args.ornek) as pages:  # the PDF is opened once for every page
            values = read_document(template, page_count, pages.render, engine,
                                   template_store(args).label_lists().snapshot(),
                                   on_label=found.append)
    except (pdfium.PdfiumError, OSError) as error:
        raise UserError(f"Örnek belge okunamadı: {args.ornek.name} ({error})") from None
    print(f"{template.name}: {args.ornek.name} ({page_count} sayfa)")
    for line in describe_labels(template, values, found):
        print(line)
    for line in describe_values(values, template.names_by_key()):
        print(line)
    return 0


def add_commands(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("sablon", help="şablon oluşturur ve düzenler")
    sub = parser.add_subparsers(dest="sablon_komutu", required=True, metavar="KOMUT")

    def command(name, handler, help_text, *arguments):
        p = sub.add_parser(name, help=help_text)
        for args, kwargs in arguments:
            p.add_argument(*args, **kwargs)
        p.set_defaults(handler=handler)
        return p

    tid = (("id",), {"help": "şablon numarası"})
    var = (("ad",), {"help": "değişken adı (boşluk varsa tırnak içinde)"})
    command("olustur", create, "yeni şablon oluşturur", (("ad",), {"help": "şablonun adı"}))
    command("listele", list_templates, "şablonları listeler")
    command("goster", show, "şablonu gösterir", tid, (("--json",), {"action": "store_true"}))
    command("sil", delete, "şablonu siler", tid)
    command(
        "degisken-ekle",
        add_variable,
        "değişken ekler",
        tid,
        var,
        (("--zorunlu",), {"action": "store_true", "help": "dosya adı için zorunlu"}),
    )
    command("degisken-sil", remove_variable, "değişkeni siler", tid, var)
    command(
        "degisken-adlandir",
        rename_variable,
        "değişkeni yeniden adlandırır",
        tid,
        (("eski",), {"help": "şimdiki ad"}),
        (("yeni",), {"help": "yeni ad"}),
    )
    command(
        "zorunlu",
        set_required,
        "değişkenin zorunlu olup olmadığını ayarlar",
        tid,
        var,
        (("durum",), {"choices": ["evet", "hayir"]}),
    )
    command(
        "bolum-ekle",
        add_section,
        "değişkene bölüm (kutu) ekler; sırayla denenir",
        tid,
        var,
        (("--sayfa",), {"required": True, "help": "1, 2, ... veya son"}),
        (("--kutu",), {"required": True, "help": "x0,y0,x1,y1 (mm, sol üst köşeden)"}),
        (("--ornek",), {"help": "kutunun çizildiği örnek belge"}),
    )
    command(
        "bolum-sil",
        remove_section,
        "bölümü siler",
        tid,
        var,
        (("sira",), {"type": int, "help": "bölüm sırası (1'den başlar)"}),
    )
    command(
        "bolum-tasi",
        move_section,
        "bölümün deneme sırasını değiştirir",
        tid,
        var,
        (("sira",), {"type": int}),
        (("yeni_sira",), {"type": int, "metavar": "YENI_SIRA"}),
    )
    command(
        "dosya-adi",
        set_pattern,
        "dosya adı kalıbını ayarlar, örn. {Kayıt No}_{Ünvan}",
        tid,
        (("kalip",), {"help": "kalıp"}),
    )
    command(
        "esik",
        set_threshold,
        "güven eşiğini ayarlar (0-1)",
        tid,
        (("deger",), {"type": float}),
    )
    command(
        "filtre-ekle",
        add_saved_filter,
        "Kayıtlı filtrelere ekle…",
        tid,
        (("filtre_adi",), {"metavar": "AD", "help": "Filtrenin adı"}),
        (("olcut",), {"choices": list(select.kinds()), "metavar": "OLCUT",
                      "help": "Ölçüte göre seç: " + ", ".join(select.kinds())}),
        (("--ayar",), {"action": "append", "metavar": "ANAHTAR=DEGER",
                       "help": "ölçüt ayarı, örn. ink=0.005 (birden çok kez verilebilir)"}),
    )
    command(
        "filtre-sil",
        remove_saved_filter,
        "kayıtlı filtreyi siler",
        tid,
        (("filtre_adi",), {"metavar": "AD", "help": "Filtrenin adı"}),
    )
    command("filtreler", list_saved_filters, "Kayıtlı filtreler", tid)
    command(
        "anahtar",
        set_group_key,
        "değişkeni gruplama anahtarı yapar (değeri değişen sayfa yeni belge başlatır)",
        tid,
        var,
        (("durum",), {"choices": ["acik", "kapali"]}),
    )
    command(
        "etiket",
        set_label,
        "bölümü etiket bölümü yapar: etiketi arar, değeri etiketten ölçülen aralıkta okur",
        tid,
        var,
        (("bolum",), {"type": int, "help": "bölüm sırası ('goster' çıktısındaki sıra)"}),
        (("--etiket",), {"action": "append", "metavar": "METIN",
                         "help": "aranacak etiket (birden çok kez verilebilir)"}),
        (("--ortak",), {"metavar": "AD", "help": "etiketlere eklenecek ortak etiket listesi"}),
        (("--aralik",), {"nargs": 4, "type": float, "metavar": ("X0", "Y0", "X1", "Y1"),
                         "help": "değer alanı, etiketten mm: x etiketin sağ kenarından, "
                                 "y etiket satırının üstünden"}),
        (("--sag",), {"action": "store_true", "help": "değer etiketin sağında (satırın devamı)"}),
        (("--alt",), {"action": "store_true", "help": "değer etiketin altındaki satırda"}),
        (("--satir-yuksekligi",), {"type": float, "default": LINE_HEIGHT_MM, "metavar": "MM",
                                   "help": "--sag/--alt için satır yüksekliği (varsayılan 4)"}),
        (("--etiket-genisligi",), {"type": float, "default": LABEL_WIDTH_MM, "metavar": "MM",
                                   "help": "--alt için etiketin genişliği (varsayılan 22)"}),
        (("--serit",), {"action": "store_true",
                        "help": "yalnızca etiketin satırı boyunca ince bir şerit okunur"}),
        (("--bosluk",), {"type": float, "metavar": "MM",
                         "help": "bu kadar boşluk değeri bitirir (varsayılan 8)"}),
        (("--hassas",), {"action": "store_true",
                         "help": "bu alan dışa aktarılan PDF'nin aranabilir metninde yer almaz"}),
        (("--kaldir",), {"action": "store_true", "help": "bölümü yeniden düz kutu yapar"}),
    )
    command(
        "bicim",
        shape_command,
        "değişkenin değer biçimlerini yönetir (# rakam, @ harf, * herhangi bir karakter; "
        "+ bir ya da daha çok, {3-4} 3 ile 4 arası): "
        "ekle MASKE, kaldir SIRA, listele",
        tid,
        var,
        (("islem",), {"choices": ["ekle", "kaldir", "listele"]}),
        (("deger",), {"nargs": "?", "metavar": "DEGER"}),
    )
    command(
        "ek",
        suffix_command,
        "kaldırılacak ekleri yönetir: 'ek SABLON ekle EK | kaldir SIRA | listele', "
        "'ek SABLON DEGISKEN acik|kapali' (ekler o değişkende uygulanır)",
        tid,
        (("islem",), {"metavar": "ISLEM|DEGISKEN",
                      "help": "ekle, kaldir, listele ya da bir değişken adı"}),
        (("deger",), {"nargs": "?", "metavar": "DEGER|acik|kapali"}),
    )
    command(
        "firma-adi",
        set_firm_name,
        "değişkeni firma adı yapar (adla sayfaları firmaya bağlar)",
        tid,
        var,
        (("durum",), {"choices": ["acik", "kapali"]}),
    )
    command(
        "karsilastir",
        set_compare_chars,
        "gruplarken değerin yalnızca ilk SAYI harf ve rakamını karşılaştırır (0: tümü); "
        "Mersis No için 11: şubeler aynı firma sayılır",
        tid,
        var,
        (("sayi",), {"type": int, "metavar": "SAYI"}),
    )
    command(
        "esdeger",
        equivalents,
        "eşdeğer ifadeleri yönetir: ekle BUL DEGISTIR, kaldir SIRA, listele",
        tid,
        (("islem",), {"choices": ["ekle", "kaldir", "listele"]}),
        (("degerler",), {"nargs": "*", "metavar": "DEGER"}),
    )
    command(
        "benzerlik",
        set_group_tolerance,
        "benzerlik payını ayarlar (0-5 karakter)",
        tid,
        (("deger",), {"type": int}),
    )
    command("disa-aktar", export, "şablonu dosyaya aktarır", tid, (("dosya",), {"type": Path}))
    p = command("ice-aktar", import_template, "şablonu dosyadan alır", (("dosya",), {"type": Path}))
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--birlestir", action="store_true",
                        help="aynı adlı ortak listeyle farklıysa etiketleri birleştirir")
    choice.add_argument("--atla", action="store_true",
                        help="aynı adlı ortak listeyi olduğu gibi korur")
    command(
        "test",
        test_template,
        "şablonu bir örnek belgede dener",
        tid,
        (("ornek",), {"type": Path, "metavar": "ORNEK.pdf"}),
    )


def add_list_commands(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser("etiket-listesi", help="ortak etiket listelerini yönetir")
    sub = parser.add_subparsers(dest="liste_komutu", required=True, metavar="KOMUT")

    def command(name, handler, help_text, *arguments):
        p = sub.add_parser(name, help=help_text)
        for args, kwargs in arguments:
            p.add_argument(*args, **kwargs)
        p.set_defaults(handler=handler)

    name = (("ad",), {"help": "listenin adı (boşluk varsa tırnak içinde)"})
    command("olustur", create_list, "yeni ortak etiket listesi oluşturur", name,
            (("--tur",), {"help": "alanın türü, örn. Ünvan"}))
    command("ekle", add_list_label, "listeye etiket ekler", name,
            (("etiket",), {"help": "eklenecek etiket"}))
    command("kaldir", remove_list_label, "listeden etiketi çıkarır", name,
            (("sira",), {"type": int, "help": "etiket sırası (1'den başlar)"}))
    command("listele", show_lists, "listeleri ve etiketlerini gösterir",
            (("ad",), {"nargs": "?", "help": "yalnız bu liste"}))
    command("sil", delete_list, "listeyi siler (şablonlarda kullanılıyorsa silmez)", name)
