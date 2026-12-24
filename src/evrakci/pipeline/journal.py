"""The read journal of a job: every page reading of "Değere göre böl", kept as it is made.

The job file gets the readings when the read ends (writing a big job after every page would be
slow). Until then each one is added as a line to `okuma.jsonl` in the job's folder, so a
program that is killed after thousands of pages goes on from there. The page's text key is kept
too: a firm name learnt on a later page is looked for in the text of the earlier ones at the
end, so a read that was cut off gives the same documents as one that was not.

A line counts only for the same page as it is now: the same file, the same turn, and the
template as it was. The file is deleted when the readings are safe in the job file.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Collection, Mapping
from pathlib import Path

from evrakci.pipeline.job import Job, parse_page_id, value_from_dict, value_to_dict
from evrakci.pipeline.templates.values import VariableValue

FILE_NAME = "okuma.jsonl"


class ReadJournal:
    """Lines are written with the file opened for each one, so nothing holds the job's folder
    (Windows would refuse to delete it) and a kill loses at most the line being written."""

    def __init__(self, path: Path, files: Mapping[str, Path],
                 rotations: Mapping[str, int]) -> None:
        self.path = Path(path)
        self._rotations = dict(rotations)
        self._lock = threading.Lock()
        self._broken = False  # it could not be written: the read goes on without it
        self._stamps = {batch_id: self._stamp(file) for batch_id, file in files.items()}

    @staticmethod
    def _stamp(file: Path) -> list[int] | None:
        try:
            stat = Path(file).stat()
        except OSError:
            return None
        return [stat.st_size, stat.st_mtime_ns]

    def _page(self, pid: str) -> list:
        """What the page was when it was read; JSON gives it back equal."""
        return [pid, self._stamps.get(parse_page_id(pid)[0]), self._rotations.get(pid, 0)]

    def add(self, pid: str, source: tuple[str, str], values: Mapping[str, VariableValue],
            text: str | None) -> None:
        """Keep one page's reading. Called from the reading threads."""
        line = json.dumps({"page": self._page(pid), "source": list(source), "text": text,
                           "values": {key: value_to_dict(v) for key, v in values.items()}},
                          ensure_ascii=False)
        with self._lock:
            if self._broken:
                return
            try:
                with open(self.path, "a", encoding="utf-8") as stream:
                    # begins with a new line: a line cut off by a kill never spoils this one
                    stream.write("\n" + line)
            except OSError:
                self._broken = True

    def restore(self, job: Job, source: tuple[str, str],
                page_ids: Collection[str]) -> dict[str, str]:
        """Put the readings of an earlier, unfinished read of these pages into `job` (pages it
        already has stay). Returns the text keys of the pages, for the names they mention."""
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            return {}
        wanted, texts = set(page_ids), {}
        for line in lines:
            try:
                data = json.loads(line)
                pid = data["page"][0]
                if (pid not in wanted or data["page"] != self._page(pid)
                        or tuple(data["source"]) != source):
                    continue
                values = {key: value_from_dict(v) for key, v in data["values"].items()}
                text = data["text"]
            except (ValueError, KeyError, TypeError, IndexError):
                continue  # empty, cut off or not ours: the page is read again
            if job.page_value_sources.get(pid) != source:
                job.page_values[pid] = values
                job.page_value_sources[pid] = source
            if text is not None:
                texts[pid] = text
        return texts

    def clear(self) -> None:
        """The readings are in the job file. (A file that is held stays: its lines are only
        used for pages the job has no reading of.)"""
        with self._lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
