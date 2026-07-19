"""Answer pool matching engine.

Loads all answers from the answer_pool DB table and matches incoming
form questions against them using a three-tier strategy:
  1. Exact normalized match
  2. Alias match (from the JSON aliases array)
  3. Fuzzy string match via rapidfuzz (score_cutoff=80)

If none of the tiers produce a match, returns None — the filler flags
that field as unmapped for human review.
"""
import json
import logging
import sqlite3
from dataclasses import dataclass

from rapidfuzz import fuzz, process

logger = logging.getLogger(__name__)


@dataclass
class MatchResult:
    """The result of matching a form question to an answer pool entry."""
    answer_text: str | None
    answer_type: str
    file_path: str | None
    category: str
    matched_pattern: str
    match_tier: str   # 'exact' | 'alias' | 'fuzzy'
    confidence: float  # 0.0–100.0


class AnswerPool:
    """Loads answers from the DB and matches form questions to stored answers."""

    FUZZY_CUTOFF = 80  # minimum rapidfuzz score to accept a fuzzy match

    def __init__(self, db_conn: sqlite3.Connection):
        self._entries: list[dict] = []
        self._exact_map: dict[str, dict] = {}     # normalized question → entry
        self._alias_map: dict[str, dict] = {}      # normalized alias → entry
        self._all_keys: list[str] = []              # for fuzzy matching
        self._key_to_entry: dict[str, dict] = {}    # fuzzy key → entry
        self._load(db_conn)

    def _load(self, conn: sqlite3.Connection) -> None:
        """Load all answer_pool rows and build lookup indices."""
        rows = conn.execute(
            "SELECT * FROM answer_pool ORDER BY category, id"
        ).fetchall()

        for row in rows:
            entry = dict(row)
            entry["_aliases_list"] = json.loads(entry.get("aliases") or "[]")

            self._entries.append(entry)

            # Exact match index
            key = self._normalize(entry["question_pattern"])
            self._exact_map[key] = entry
            self._all_keys.append(key)
            self._key_to_entry[key] = entry

            # Alias match index
            for alias in entry["_aliases_list"]:
                alias_key = self._normalize(alias)
                self._alias_map[alias_key] = entry
                if alias_key not in self._key_to_entry:
                    self._all_keys.append(alias_key)
                    self._key_to_entry[alias_key] = entry

        logger.info("Loaded %d answer pool entries (%d total keys)",
                     len(self._entries), len(self._all_keys))

    @staticmethod
    def _normalize(text: str) -> str:
        """Normalize a question/alias for matching: lowercase, strip
        punctuation, collapse whitespace."""
        import re
        text = text.strip().lower()
        text = re.sub(r'[*:?\-_/\\.,;!()]+', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text

    def match(self, question_text: str) -> MatchResult | None:
        """Match a form question to the best answer pool entry.

        Returns a MatchResult if a match is found, None otherwise (meaning
        the filler should flag this field as unmapped for human review).
        """
        normalized = self._normalize(question_text)

        if not normalized:
            return None

        # Tier 1: Exact match on canonical question pattern
        if normalized in self._exact_map:
            entry = self._exact_map[normalized]
            return self._to_result(entry, "exact", 100.0)

        # Tier 2: Exact match on any alias
        if normalized in self._alias_map:
            entry = self._alias_map[normalized]
            return self._to_result(entry, "alias", 100.0)

        # Tier 3: Fuzzy match against all keys
        if self._all_keys:
            result = process.extractOne(
                normalized,
                self._all_keys,
                scorer=fuzz.WRatio,
                score_cutoff=self.FUZZY_CUTOFF,
            )
            if result:
                matched_key, score, _ = result
                entry = self._key_to_entry[matched_key]
                logger.debug("Fuzzy matched '%s' → '%s' (score=%.1f)",
                            question_text, entry["question_pattern"], score)
                return self._to_result(entry, "fuzzy", score)

        # No match found
        logger.debug("No match for question: '%s'", question_text)
        return None

    def get_by_key(self, category: str, question_pattern: str) -> str | None:
        """Direct lookup for known standard fields.

        Usage:
            pool.get_by_key("personal", "First Name")  → "Hardik"
        """
        key = self._normalize(question_pattern)
        entry = self._exact_map.get(key)
        if entry and entry["category"] == category:
            return entry.get("answer_text")
        return None

    def get_resume_path(self) -> str | None:
        """Return the configured resume file path, or None."""
        for entry in self._entries:
            if entry["category"] == "resume" and entry.get("file_path"):
                return entry["file_path"]
        return None

    def get_cover_letter(self) -> str | None:
        """Return the default cover letter text, or None."""
        for entry in self._entries:
            if entry["category"] == "cover_letter" and entry.get("answer_text"):
                return entry["answer_text"]
        return None

    def _to_result(self, entry: dict, tier: str, confidence: float) -> MatchResult:
        return MatchResult(
            answer_text=entry.get("answer_text"),
            answer_type=entry.get("answer_type", "text"),
            file_path=entry.get("file_path"),
            category=entry["category"],
            matched_pattern=entry["question_pattern"],
            match_tier=tier,
            confidence=confidence,
        )

    def __len__(self) -> int:
        return len(self._entries)

    def __repr__(self) -> str:
        return f"AnswerPool({len(self._entries)} entries, {len(self._all_keys)} keys)"
