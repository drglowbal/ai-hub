#!/usr/bin/env python3
"""The usage history (state/events.jsonl), read a little at a time.

One line is appended for every AI request, so the file grows by thousands of lines a
day. Reading all of it again every few seconds kept a whole CPU core busy; this keeps
its place in the file, reads only what is new, and holds a small summary in memory:

  others   every event that is not AI work (wake, sleep, stop, PC history, ...): few
  bursts   AI requests less than 10 minutes apart, merged into one record each
  days     per day and program: how long the GPU worked for it, and how many requests
  spans    (only when asked for) who used the GPU from when to when, for the last weeks
"""
import json
import os
import time

GAP = 600  # requests closer together than this belong to the same burst of work
UNNAMED = "Before names were kept"  # until the priority controller existed, all proxy traffic was logged as "Open WebUI"


class EventLog:
    def __init__(self, path, named_since=0, keep_spans_days=0):
        self.path = path
        self.named_since = named_since
        self.keep_spans = keep_spans_days * 86400
        self._reset()

    def _reset(self):
        self._offset, self._inode = 0, None
        self.others, self.bursts, self.cur = [], [], None
        self.days, self._end = {}, {}
        self.pc_seen = set()  # (type, rounded time) of the PC's own power events already on file
        self.spans, self.span_ends = [], []  # (start, end, program), in the order they finished
        self.last_ts = 0

    def refresh(self):
        """Read what was appended since the last call. True when something new was read."""
        try:
            st = os.stat(self.path)
        except OSError:
            return False
        if st.st_ino != self._inode or st.st_size < self._offset:  # replaced or cut short: start again
            self._reset()
            self._inode = st.st_ino
        if st.st_size == self._offset:
            return False
        with open(self.path, "rb") as f:
            f.seek(self._offset)
            data = f.read()
        end = data.rfind(b"\n") + 1  # a half-written last line waits for next time
        for line in data[:end].splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and "ts" in e and "kind" in e:
                self._feed(e)
        self._offset += end
        return end > 0

    def _count(self, name, ts, secs, requests=1):
        """Add GPU time for a program on the day it finished; overlapping requests are counted once."""
        u = self.days.setdefault(time.strftime("%Y-%m-%d", time.localtime(ts)), {}).setdefault(
            name, {"secs": 0, "requests": 0})
        start = max(ts - secs, self._end.get(name, 0))
        if ts > start:
            u["secs"] += ts - start
        self._end[name] = max(self._end.get(name, 0), ts)
        u["requests"] += requests
        if self.keep_spans and ts >= time.time() - self.keep_spans and secs > 0:
            self.spans.append((ts - secs, ts, name))
            self.span_ends.append(ts)
            if len(self.spans) > 400000:  # a long-running service: let go of the oldest
                del self.spans[:100000], self.span_ends[:100000]

    def _feed(self, e):
        ts, kind = e["ts"], e["kind"]
        self.last_ts = max(self.last_ts, ts)
        if kind not in ("ai", "embed"):
            self.others.append(e)
            if kind == "pc":
                self.pc_seen.add((e.get("type"), round(ts)))
            elif kind == "direct":
                name = str(e.get("source", "?"))
                self._count(name if e.get("ai") else "At the PC: " + name, ts, e.get("secs", 0) or 0)
            return
        secs = e.get("secs", 0) or 0
        b = self.cur
        if b is None or ts - b["last"] > GAP:
            if b:
                self.bursts.append(b)
            b = self.cur = {"ts": ts, "last": ts, "n": 0, "work": 0, "end": 0, "sources": set(), "models": set(),
                            "embed_only": True}
        b["n"] += 1
        b["work"] += max(0, ts - max(ts - secs, b["end"]))
        b["end"] = b["last"] = ts
        b["sources"].add(e.get("source", "?"))
        if e.get("model"):
            b["models"].add(e["model"])
        if kind == "ai":
            b["embed_only"] = False
            name = e.get("source", "?")
            self._count(UNNAMED if name == "Open WebUI" and ts < self.named_since else name, ts, secs)

    def all_bursts(self):
        return self.bursts + ([self.cur] if self.cur else [])

    def recent(self, kinds, since):
        """Non-AI events of the given kinds at or after `since`, oldest first."""
        out = []
        for e in reversed(self.others):
            if e["kind"] in kinds and e["ts"] >= since:
                out.append(e)
        return sorted(out, key=lambda e: e["ts"])
