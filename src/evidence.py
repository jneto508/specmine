"""Find auditable source passages for explicitly enabled approximate evidence.

Similarity measures textual overlap, not semantic correctness. Every non-exact
match requires review; the original model wording is retained separately.
"""
from __future__ import annotations

import difflib
import math
import re
import unicodedata


def words(text):
    matches = list(re.finditer(r"\w+", text, re.UNICODE))
    return [unicodedata.normalize("NFKC", m.group()).casefold() for m in matches], matches


class EvidenceMatcher:
    def __init__(self, source: str):
        self.source = source
        self.tokens, self.spans = words(source)

    def match(self, excerpt: str):
        if excerpt in self.source:
            return self.record(excerpt, excerpt, "exact", 1.0)
        query, _ = words(excerpt)
        # Short generic fragments are too weak to locate with approximate matching.
        if len(query) < 4 or sum(map(len, query)) < 24:
            return None
        n = len(query)
        for start, token in enumerate(self.tokens):
            if token == query[0] and self.tokens[start:start+n] == query:
                return self.passage(excerpt, start, start+n, "normalized", 1.0)
        matcher = difflib.SequenceMatcher(None, query, self.tokens, autojunk=False)
        blocks = sorted(matcher.get_matching_blocks(), key=lambda b: b.size, reverse=True)[:3]
        margin = max(2, math.ceil(n * 0.1))
        lengths = {n-2, n-1, n, n+1, n+2, n-margin, n+margin}
        candidates = set()
        for block in blocks:
            if block.size < max(2, n // 8):
                continue
            for shift in (-2, -1, 0, 1, 2):
                start = max(0, block.b-block.a+shift)
                for length in lengths:
                    end = start+length
                    if length >= 4 and end <= len(self.tokens):
                        candidates.add((start, end))
        best = None
        for start, end in sorted(candidates):
            candidate = difflib.SequenceMatcher(None, query, self.tokens[start:end], autojunk=False)
            if candidate.quick_ratio() < 0.90:
                continue
            similarity = candidate.ratio()
            if similarity >= 0.90 and (best is None or similarity > best[0]):
                best = similarity, start, end
        if best:
            similarity, start, end = best
            return self.passage(excerpt, start, end, "approximate", similarity)
        return None

    def passage(self, excerpt, start, end, match_type, similarity):
        source = self.source[self.spans[start].start():self.spans[end-1].end()]
        return self.record(excerpt, source, match_type, similarity)

    @staticmethod
    def record(excerpt, source, match_type, similarity):
        return {"model_excerpt": excerpt, "source_excerpt": source,
                "match_type": match_type, "text_similarity": round(similarity, 4),
                "requires_review": match_type != "exact"}
