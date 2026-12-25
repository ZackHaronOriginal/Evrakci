"""Tesseract, run as an external program."""

from __future__ import annotations

import csv
import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from evrakci.pipeline.ocr.engine import EngineUnavailable, Reading, Word, nfc, reading_from_words
from evrakci.pipeline.ocr.loaded import LoadedReaders, reader_beside
from evrakci.pipeline.ocr.models import app_dir, data_dir
from evrakci.pipeline.ocr.preprocess import OCR_BORDER, fit_for_ocr
from evrakci.pipeline.render import OVERSAMPLED


@dataclass(frozen=True)
class TessDataVariant:
    url: str
    sha256: str


_RAW = "https://raw.githubusercontent.com/tesseract-ocr"
# The three official Turkish data files from the Tesseract project (unchanged upstream for years).
# Linux packages and many installers ship "fast" as plain "tur".
TESSDATA_VARIANTS = {
    "fast": TessDataVariant(
        f"{_RAW}/tessdata_fast/main/tur.traineddata",
        "7393381111e1152420fc4092cb44eef4237580d21b92bf30d7d221aad192c6b7",
    ),
    "standard": TessDataVariant(
        f"{_RAW}/tessdata/main/tur.traineddata",
        "489b9504e80d7184ed1ac9a1976647884ee71149da231ff3c2c1dc15370f2f3d",
    ),
    "best": TessDataVariant(
        f"{_RAW}/tessdata_best/main/tur.traineddata",
        "e0c3338dc17503dc7d335a507c9ae01b2b46cfd07561171e1e1ac55d85e8e438",
    ),
}
TUR_BEST_SHA256 = TESSDATA_VARIANTS["best"].sha256
TUR_BEST_URL = TESSDATA_VARIANTS["best"].url

_LIST_TIMEOUT = 60  # seconds for "tesseract --list-langs"
_READ_TIMEOUT = 300  # seconds for reading one page or box


TSV_HEADINGS = (b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth"
                b"\theight\tconf\ttext\n")


def no_window(windows: bool | None = None) -> dict:
    """subprocess options that keep a console window from flashing up (Windows window app)."""
    windows = os.name == "nt" if windows is None else windows
    return {"creationflags": 0x08000000} if windows else {}  # CREATE_NO_WINDOW


_WINDOWS_PATHS = [
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
]


_HASHES: dict[tuple[str, int, int, int, int], str] = {}


def _file_hash(path: Path) -> str | None:
    """SHA-256 of a file, remembered until the file changes (data files are several MB)."""
    try:
        stat = path.stat()
    except OSError:
        return None
    # The file id (inode) changes when a download replaces the file, even when a coarse clock
    # gives the new file the same size and time.
    key = (str(path), stat.st_size, stat.st_mtime_ns, stat.st_ino, stat.st_ctime_ns)
    if key not in _HASHES:
        _HASHES[key] = hashlib.sha256(path.read_bytes()).hexdigest()
    return _HASHES[key]


def _file_matches(path: Path, sha256: str) -> bool:
    return path.is_file() and _file_hash(path) == sha256


def tessdata_dir(variant: str) -> Path:
    """Where a variant's data lives.

    Order: EVRAKCI_TESSDATA_<VARIANT>, then the copy bundled with the installed app (only if it
    verifies; bundled files are never deleted), then the app data folder.
    """
    configured = os.environ.get(f"EVRAKCI_TESSDATA_{variant.upper()}")
    if configured:
        return Path(configured)
    bundle = app_dir()
    if bundle is not None:
        bundled = bundle / f"tessdata_{variant}"
        if _file_matches(bundled / "tur.traineddata", TESSDATA_VARIANTS[variant].sha256):
            return bundled
    return data_dir() / f"tessdata_{variant}"


def verify_tessdata(variant: str, folder: Path | None = None) -> bool:
    """True if the folder holds the correct tur.traineddata.

    A wrong file is deleted only in the app's own download folder; a folder an admin
    configured, or the bundled copy, is never touched.
    """
    folder = Path(folder or tessdata_dir(variant))
    path = folder / "tur.traineddata"
    if not path.is_file():
        return False
    if _file_hash(path) == TESSDATA_VARIANTS[variant].sha256:
        return True
    if folder.resolve() == (data_dir() / f"tessdata_{variant}").resolve():
        path.unlink()
    return False


def tessdata_best_dir() -> Path:
    return tessdata_dir("best")


def verify_tur_best(folder: Path) -> bool:
    return verify_tessdata("best", folder)


def _windows_short_path(path: Path) -> Path:
    """Windows' 8.3 short form of a path (ASCII when short names are enabled)."""
    import ctypes

    buffer = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer)):  # type: ignore[attr-defined]
        return Path(buffer.value)
    return path


_COPYING = threading.Lock()  # readers that start together share one copy


def _full_path(path: Path) -> Path:
    """The path with its short names and links written out."""
    return Path(os.path.realpath(path))


def _tree_digest(folder: Path) -> str | None:
    """One hash over every file in a folder (names and contents), or None if it is empty."""
    folder = Path(folder)
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    if not files:
        return None
    digest = hashlib.sha256()
    for path in files:
        content = _file_hash(path)
        if content is None:
            return None
        digest.update(f"{path.relative_to(folder).as_posix()}\0{content}\n".encode())
    return digest.hexdigest()


def _prune_copies(root: Path, keep: str) -> None:
    """Remove older data copies, and copies left half-made more than an hour ago."""
    now = time.time()
    for path in root.glob("tessdata-*"):
        try:
            stale = path.name.endswith(".tmp") and now - path.stat().st_mtime > 3600
            if path.name != keep and (stale or not path.name.endswith(".tmp")):
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def ascii_safe_dir(
    folder: Path,
    windows: bool | None = None,
    copy_root: Path | None = None,
) -> Path:
    """A path to the data folder `folder` that Windows Tesseract can open.

    Tesseract on Windows fails on data folders with non-ASCII letters (C:\\Users\\Şükrü\\...).
    A short 8.3 path does not help: since 5.5.6 Tesseract writes it out in full again. Such a
    folder is copied to one whose full path is ASCII. A copy is used only when every file in it
    matches the original.
    """
    folder = Path(folder)
    windows = os.name == "nt" if windows is None else windows
    if not windows:
        return folder
    full = _full_path(folder)
    if str(full).isascii():
        return folder if str(folder).isascii() else full
    with _COPYING:
        return _ascii_copy(folder, copy_root or ascii_copy_root(windows, _full_path))


def _ascii_copy(folder: Path, root: Path) -> Path:
    digest = _tree_digest(folder) or hashlib.sha256(str(folder).encode("utf-8")).hexdigest()
    name = f"tessdata-{digest[:12]}"  # named after the data itself
    target = root / name
    if target.is_dir() and _tree_digest(target) == digest:
        return target
    shutil.rmtree(target, ignore_errors=True)  # changed or planted: never reused
    root.mkdir(parents=True, exist_ok=True)
    _prune_copies(root, keep=name)
    # Copied into a fresh private folder first, so a half-made copy is never handed out.
    partial = Path(tempfile.mkdtemp(prefix=f"{name}-", suffix=".tmp", dir=root))
    try:
        shutil.copytree(folder, partial, dirs_exist_ok=True)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    try:
        os.rename(partial, target)
        return target
    except OSError:
        if target.is_dir() and _tree_digest(target) == digest:
            shutil.rmtree(partial, ignore_errors=True)
            return target  # another run made the same copy meanwhile
        return partial  # the name is taken by something we cannot trust: use our own copy


def _make_private_dir(path: Path) -> bool:
    """Create a folder only this user can open (owner-only on Windows with Python 3.12.4+)."""
    try:
        os.mkdir(path, 0o700)
        return True
    except FileExistsError:
        return False


def ascii_copy_root(windows: bool | None = None, short_path=None) -> Path:
    """Where ASCII-path copies and temp folders go: EVRAKCI_ASCII_KOK, or a folder of this
    user's own.

    First the user's own local app folder, through its short 8.3 path (or what `short_path`
    makes of it). Only when that is not ASCII, a private folder under ProgramData (an ASCII
    path): its random name is kept in the user's own profile, so no other user can guess it or
    create it in advance. It has no folder of ours above it: the first user to run Evrakçı would
    own that one, and could put another folder in the place of this one.
    """
    configured = os.environ.get("EVRAKCI_ASCII_KOK")
    if configured:
        return Path(configured)
    windows = os.name == "nt" if windows is None else windows
    local_root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    local = Path(local_root) / "Evrakci" / "ascii"
    local.mkdir(parents=True, exist_ok=True)
    short = (short_path or _windows_short_path)(local) if windows else local
    if str(short).isascii():
        return short
    shared = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    record = local.parent / "ascii-klasoru.txt"
    try:
        name = record.read_text(encoding="utf-8").strip()
    except OSError:
        name = ""
    if re.fullmatch(r"Evrakci-[0-9a-f]{32}", name) and (shared / name).is_dir():
        return shared / name
    while True:
        name = f"Evrakci-{uuid.uuid4().hex}"
        if _make_private_dir(shared / name):
            record.write_text(name, encoding="utf-8")
            return shared / name


def system_tessdata() -> Path | None:
    """The language data folder of the installed Tesseract."""
    binary = find_tesseract()
    if binary is None:
        return None
    env = os.environ.copy()  # one snapshot: other threads may change os.environ meanwhile
    prefix = env.pop("TESSDATA_PREFIX", None)
    try:
        out = subprocess.run(
            [str(binary), "--list-langs"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", check=False, env=env, timeout=_LIST_TIMEOUT, **no_window(),
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return tessdata_from_list_langs(out, binary, prefix=prefix)


def tessdata_from_list_langs(output: str, binary: Path, prefix: str | None = None) -> Path | None:
    """The data folder from `tesseract --list-langs`.

    Tesseract 5 names it on the first line; Tesseract 4 (e.g. Ubuntu 22.04) does not, so then
    TESSDATA_PREFIX and the usual folders near the program are tried.
    """
    first = output.splitlines()[0] if output else ""
    if first.count('"') >= 2:
        return Path(first.split('"')[1])
    program = Path(binary).resolve().parent
    share = program.parent / "share"
    candidates = [Path(prefix), Path(prefix) / "tessdata"] if prefix else []
    candidates += [
        *sorted(share.glob("tesseract-ocr/*/tessdata"), reverse=True),
        share / "tessdata",
        share / "tesseract" / "tessdata",  # RHEL, Fedora
        program / "tessdata",  # Windows builds keep it beside the program
    ]
    return next((c for c in candidates if (c / "configs" / "hocr").is_file()), None)


_ENGLISH_TRIED: set[Path] = set()  # folders where adding eng.traineddata was tried


def prepare_tessdata(folder: Path) -> None:
    """Copy Tesseract's small output config folders into a separate data folder.

    Tesseract looks for its `hocr`, `txt` and `tsv` configs next to the language data.
    Tesseract 4 also lists no language at all unless eng.traineddata is there, so the system's
    copy is added too (best effort: a read-only bundle ships its own).
    """
    has_configs = (folder / "configs" / "hocr").is_file()
    if has_configs and ((folder / "eng.traineddata").is_file() or folder in _ENGLISH_TRIED):
        return
    _ENGLISH_TRIED.add(folder)
    source = system_tessdata()
    if source is not None:
        if not has_configs:
            for name in ("configs", "tessconfigs"):
                if (source / name).is_dir() and not (folder / name).is_dir():
                    shutil.copytree(source / name, folder / name)
        english = source / "eng.traineddata"
        if english.is_file() and not (folder / "eng.traineddata").exists():
            try:
                shutil.copy2(english, folder / "eng.traineddata")
            except OSError:
                pass
    if not (folder / "configs" / "hocr").is_file():
        raise EngineUnavailable(f"Tesseract ayar dosyaları bulunamadı (configs): {folder}")


@dataclass(frozen=True)
class TessData:
    language: str
    folder: Path | None  # None: the system folder


def default_tessdata() -> TessData:
    """tur_best when it is installed and verified, otherwise the system's tur."""
    if find_tesseract() is None:  # no program: the caller reports "Tesseract bulunamadı"
        return TessData("tur", None)
    best = tessdata_best_dir()
    # Config files are added by the text layer itself (add_text_layer), which needs them;
    # reading boxes does not, so a missing config never blocks it.
    return TessData("tur", best) if verify_tur_best(best) else TessData("tur", None)


def find_tesseract() -> Path | None:
    """EVRAKCI_TESSERACT, then the copy bundled with the app, then PATH, then usual folders."""
    configured = os.environ.get("EVRAKCI_TESSERACT")
    if configured:  # an admin's explicit choice: never silently replaced by another program
        return Path(configured) if Path(configured).is_file() else None
    bundle = app_dir()
    if bundle is not None:
        name = "tesseract.exe" if os.name == "nt" else "tesseract"
        if (bundle / "tesseract" / name).is_file():
            return bundle / "tesseract" / name
    found = shutil.which("tesseract")
    if found:
        return Path(found)
    return next((p for p in _WINDOWS_PATHS if p.is_file()), None)


class TesseractEngine:
    def __init__(
        self, lang: str = "tur", tessdata_dir: Path | None = None, name: str = "tesseract-tur"
    ) -> None:
        self.lang = lang
        self.tessdata_dir = Path(tessdata_dir) if tessdata_dir else None
        self.name = name
        self._checked = False
        self._reason: str | None = None
        self._loaded = LoadedReaders()

    def available(self) -> str | None:
        if not self._checked:
            self._reason = self._check()
            self._checked = True
        return self._reason

    def _check(self) -> str | None:
        configured = os.environ.get("EVRAKCI_TESSERACT")
        if configured and not Path(configured).is_file():
            return f"EVRAKCI_TESSERACT ayarındaki program bulunamadı: {configured}"
        binary = find_tesseract()
        if binary is None:
            return "Tesseract programı bulunamadı"
        if self.tessdata_dir is not None:
            if not (self.tessdata_dir / f"{self.lang}.traineddata").is_file():
                return f"'{self.lang}' dil verisi bulunamadı: {self.tessdata_dir}"
            return None
        try:
            result = subprocess.run(
                [str(binary), "--list-langs"], capture_output=True, text=True, encoding="utf-8",
                errors="replace", check=False, timeout=_LIST_TIMEOUT, **no_window(),
            )
        except subprocess.TimeoutExpired:
            return "Tesseract yanıt vermedi"
        except OSError as error:
            return f"Tesseract çalıştırılamadı: {error}"
        languages = result.stdout.split()
        if self.lang not in languages:
            return f"'{self.lang}' dil verisi kurulu değil"
        return None

    def _reader_command(self) -> list[str] | None:
        """The program that stays loaded, when this Tesseract came with one."""
        reason = self.available()
        if reason:
            raise EngineUnavailable(reason)
        program = reader_beside(find_tesseract())
        if program is None:
            return None
        command = [str(program), self.lang]
        if self.tessdata_dir is not None:
            command.append(str(ascii_safe_dir(self.tessdata_dir)))
        return command

    def _run(self, image: Image.Image, psm: int) -> list[Word]:
        command = self._reader_command()
        if command is not None:
            table = self._loaded.read(command, image, psm, _READ_TIMEOUT, no_window())
            if table is not None:
                return _words(TSV_HEADINGS + table).get(1, [])
        buffer = io.BytesIO()
        # uncompressed: packing and unpacking a page takes longer than handing it over
        image.save(buffer, format="PPM" if image.mode in ("L", "RGB") else "PNG")
        return self._read(buffer.getvalue(), psm).get(1, [])

    def _run_all(self, images: list[Image.Image], psm: int) -> list[list[Word]]:
        """`_run` for many small images in one Tesseract process: starting it and loading the
        language data takes longer than reading a line. They go in as the pages of one TIFF
        in memory (nothing is written to disk); each is read on its own, as `_run` reads it."""
        if len(images) > 1 and self._reader_command() is None:
            pages = [image.copy() for image in images]  # Pillow keeps settings of other saves
            buffer = io.BytesIO()
            pages[0].save(buffer, format="TIFF", save_all=True, append_images=pages[1:])
            try:
                found = self._read(buffer.getvalue(), psm)
            except EngineUnavailable:
                found = {}
            if len(found) == len(images):
                return [found[number] for number in range(1, len(images) + 1)]
        return [self._run(image, psm) for image in images]  # one by one: one may be at fault

    def _read(self, data: bytes, psm: int) -> dict[int, list[Word]]:
        """Run Tesseract on an image file's bytes: {page in the file, from 1: its words}."""
        reason = self.available()
        if reason:
            raise EngineUnavailable(reason)
        command = [str(find_tesseract()), "stdin", "stdout", "-l", self.lang, "--psm", str(psm)]
        if self.tessdata_dir is not None:
            command += ["--tessdata-dir", str(ascii_safe_dir(self.tessdata_dir))]
        # Pages are rendered at 300 dpi; one thread per call is much faster on small boxes.
        command += ["--dpi", "300", "-c", "tessedit_create_tsv=1"]  # no "tsv" config needed
        env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
        try:
            result = subprocess.run(
                command, input=data, capture_output=True, check=False, env=env,
                timeout=_READ_TIMEOUT, **no_window(),
            )
        except subprocess.TimeoutExpired:
            raise EngineUnavailable("Tesseract yanıt vermedi") from None
        except OSError as error:
            raise EngineUnavailable(f"Tesseract çalıştırılamadı: {error}") from None
        if result.returncode != 0:
            message = result.stderr.decode("utf-8", "replace").strip().splitlines()[-1:]
            raise EngineUnavailable(f"Tesseract hata verdi: {' '.join(message)}")
        return _words(result.stdout)

    def read_page(self, image: Image.Image) -> list[Word]:
        """The page's words. When the layout pass finds almost nothing (a faint printout of a
        screen, grey on grey, is taken for a picture), the page is read again as sparse text
        and the reading with more sure words is kept."""
        words = self._read_words(image, psm=3)
        if len(words) >= SPARSE_RETRY_WORDS:
            return words
        sparse = self._read_words(image, psm=11)
        return sparse if _sure(sparse) > _sure(words) else words

    def _read_words(self, image: Image.Image, psm: int) -> list[Word]:
        """Words read at the scan's own size, with boxes on `image`."""
        small = at_scan_size(image)
        return _boxes_on(image, small, self._run(small, psm))

    def read_region(self, image: Image.Image) -> Reading:
        # Only text comes back, so scaling the crop needs no box mapping.
        fitted = fit_for_ocr(at_scan_size(image))
        words = self._run(fitted, psm=6)
        return reading_from_words(drop_cut_fragments(words, fitted.size, OCR_BORDER))

    def read_block(self, image: Image.Image) -> list[Word]:
        """Words of a small image read as one block of text (as `read_region` reads it), with
        their boxes: used for a line the whole-page reading garbled."""
        return self._read_words(image, psm=6)

    def read_blocks(self, images: list[Image.Image]) -> list[list[Word]]:
        """`read_block` of every image, much faster than one by one."""
        small = [at_scan_size(image) for image in images]
        return [_boxes_on(image, scan, words) for image, scan, words
                in zip(images, small, self._run_all(small, psm=6), strict=True)]


def _words(table: bytes) -> dict[int, list[Word]]:
    """The words of Tesseract's TSV table: {page in the file, from 1: its words}."""
    rows = csv.DictReader(
        io.StringIO(table.decode("utf-8", "replace")), delimiter="\t",
        quoting=csv.QUOTE_NONE,
    )
    pages: dict[int, list[Word]] = {}
    for row in rows:
        words = pages.setdefault(int(row["page_num"]), [])
        text = (row.get("text") or "").strip()
        if row.get("level") != "5" or not text:
            continue
        left, top = int(row["left"]), int(row["top"])
        box = (left, top, left + int(row["width"]), top + int(row["height"]))
        words.append(Word(nfc(text), box, max(float(row["conf"]), 0.0) / 100))
    return pages


def _boxes_on(image: Image.Image, small: Image.Image, words: list[Word]) -> list[Word]:
    """Words read on `small`, a scaled copy of `image` (or itself), with boxes on `image`."""
    if small is image:
        return words
    sx, sy = image.width / small.width, image.height / small.height
    return [Word(w.text, (round(w.box[0] * sx), round(w.box[1] * sy),
                          round(w.box[2] * sx), round(w.box[3] * sy)), w.confidence)
            for w in words]


def at_scan_size(image: Image.Image) -> Image.Image:
    """An oversampled render (see render.OVERSAMPLED) brought back to the scan's own pixels:
    text three times too large reads worse and slower. Other images are returned as they are."""
    factor = image.info.get(OVERSAMPLED)
    if not factor or factor <= 1:
        return image
    size = (max(1, round(image.width / factor)), max(1, round(image.height / factor)))
    return image.resize(size, Image.Resampling.LANCZOS)


SPARSE_RETRY_WORDS = 60  # fewer words from the layout pass: read the page as sparse text too
SURE_WORD = 0.6


def _sure(words: list[Word]) -> int:
    return sum(1 for word in words if word.confidence >= SURE_WORD)


CUT_CONFIDENCE = 0.7  # the default template minimum: a sliver under it would hide the value
_EDGE_PX = 2


def drop_cut_fragments(words: list[Word], size: tuple[int, int], inset: int = 0) -> list[Word]:
    """Leave out the uncertain words that the top or bottom edge of the box cuts through.

    On a dense page a box clips the lines above and below its value; Tesseract reads those
    slivers as junk at low confidence, which pulls the value under the template's minimum
    and hides it. Words at the left and right edges stay: a tight box ends there on purpose.
    A sliver is judged by its line too: a clipped line reads as junk on the whole even when
    one of its pieces comes back sure ("Cu" at 0.88 among words at 0), so an edge word goes
    when it or its line is under CUT_CONFIDENCE. Slivers go only when a word clear of both
    edges is left. `inset` is where the box edge lies inside the image (the white border
    added before reading)."""
    near = inset + _EDGE_PX
    bottom = size[1] - near

    def at_edge(word: Word) -> bool:
        return word.box[1] <= near or word.box[3] >= bottom

    if all(at_edge(word) for word in words):
        return words
    weak_line = {id(word) for line in _lines(words)
                 if sum(w.confidence for w in line) / len(line) < CUT_CONFIDENCE for word in line}
    return [w for w in words
            if not (at_edge(w) and (w.confidence < CUT_CONFIDENCE or id(w) in weak_line))]


def _lines(words: list[Word]) -> list[list[Word]]:
    """The words grouped into text lines: a word joins the first line it overlaps vertically
    by at least half of the shorter height."""
    lines: list[tuple[list[Word], list[int]]] = []  # words, [top, bottom] of the line
    for word in sorted(words, key=lambda w: w.box[1]):
        top, low = word.box[1], word.box[3]
        for members, span in lines:
            overlap = min(low, span[1]) - max(top, span[0])
            if overlap * 2 >= min(low - top, span[1] - span[0]):
                members.append(word)
                span[0], span[1] = min(span[0], top), max(span[1], low)
                break
        else:
            lines.append(([word], [top, low]))
    return [members for members, _ in lines]


def default_engine() -> TesseractEngine:
    data = default_tessdata()
    name = "tesseract-tur_best" if data.folder else "tesseract-tur"
    return TesseractEngine(data.language, tessdata_dir=data.folder, name=name)
