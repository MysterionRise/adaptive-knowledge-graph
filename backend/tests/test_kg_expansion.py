"""
Tests for the KG expansion module.

Tests cover:
- Simple substring concept extraction
- Enhanced extraction with fallback to simple
- KG-based concept expansion with mock Neo4j
- Full expand_query pipeline
- Edge cases: no concepts, no Neo4j, extraction failure
- Per-subject known-concept cache, and concurrent requests for different subjects
- A reproducible expansion order across processes
- A hung Neo4j: lookups give up at their deadline and the request reports "failed" (#352)
"""

import json
import os
import subprocess
import sys
import threading
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import backend.app.nlp.concept_extractor as concept_extractor_module
import backend.app.rag.kg_expansion as kg_expansion_module
from backend.app.core.settings import settings
from backend.app.kg.neo4j_adapter import Neo4jAdapter
from backend.app.nlp.concept_extractor import ConceptExtractor, ConceptMatch
from backend.app.nlp.lexicon import ConceptLexicon
from backend.app.rag.kg_expansion import KGExpander, KGLookupTimeout, _call_with_deadline


@pytest.mark.unit
class TestExtractSimple:
    """Tests for simple substring concept extraction."""

    def test_finds_exact_match(self):
        expander = KGExpander(extraction_strategy="simple")
        concepts = {"photosynthesis", "mitosis", "cell division"}
        result = expander.extract_concepts_from_query("Explain photosynthesis", concepts)
        assert "photosynthesis" in result

    def test_case_insensitive(self):
        expander = KGExpander(extraction_strategy="simple")
        concepts = {"Photosynthesis"}
        result = expander.extract_concepts_from_query("tell me about photosynthesis", concepts)
        assert "Photosynthesis" in result

    def test_multiple_concepts(self):
        expander = KGExpander(extraction_strategy="simple")
        concepts = {"photosynthesis", "chloroplast", "mitosis"}
        result = expander.extract_concepts_from_query(
            "How do chloroplast and photosynthesis relate?", concepts
        )
        assert "photosynthesis" in result
        assert "chloroplast" in result

    def test_no_match(self):
        expander = KGExpander(extraction_strategy="simple")
        concepts = {"photosynthesis", "chloroplast"}
        result = expander.extract_concepts_from_query("What is quantum physics?", concepts)
        assert result == []

    def test_prefers_longer_matches(self):
        expander = KGExpander(extraction_strategy="simple")
        concepts = {"cell", "cell division"}
        result = expander.extract_concepts_from_query("Explain cell division", concepts)
        # Longer match should come first
        assert result[0] == "cell division"

    def test_max_five_concepts(self):
        expander = KGExpander(extraction_strategy="simple")
        # All of these are substrings of the query
        concepts = {f"concept{i}" for i in range(10)}
        query = " ".join(f"concept{i}" for i in range(10))
        result = expander.extract_concepts_from_query(query, concepts)
        assert len(result) <= 5

    def test_empty_query(self):
        expander = KGExpander(extraction_strategy="simple")
        concepts = {"photosynthesis"}
        result = expander.extract_concepts_from_query("", concepts)
        assert result == []

    def test_empty_concepts(self):
        expander = KGExpander(extraction_strategy="simple")
        result = expander.extract_concepts_from_query("What is photosynthesis?", set())
        assert result == []

    def test_whole_words_only(self):
        expander = KGExpander(extraction_strategy="simple")
        result = expander.extract_concepts_from_query("Explain warfare and facts", {"War", "Act"})
        assert result == []

    def test_aliases_and_plurals_with_a_lexicon(self):
        expander = KGExpander(extraction_strategy="simple")
        lexicon = ConceptLexicon({"Gross Domestic Product": ["GDP"], "Recession": []})
        concepts, terms = expander.resolve_query("Does GDP fall in recessions?", lexicon)
        assert concepts == ["Recession", "Gross Domestic Product"]
        assert terms == [
            {
                "surface": "recession",
                "canonical": "Recession",
                "via": "name",
                "strategy": "simple",
                "status": "resolved",
            },
            {
                "surface": "gdp",
                "canonical": "Gross Domestic Product",
                "via": "alias",
                "strategy": "simple",
                "status": "resolved",
            },
        ]


@pytest.mark.unit
class TestExtractEnhanced:
    """Tests for enhanced concept extraction with fallback."""

    def test_falls_back_to_simple_on_extractor_failure(self):
        expander = KGExpander(extraction_strategy="ensemble")
        # Force extractor to raise
        mock_extractor = MagicMock()
        mock_extractor.extract_concepts.side_effect = RuntimeError("NLP model not loaded")
        expander._concept_extractor = mock_extractor

        concepts = {"photosynthesis"}
        result = expander.extract_concepts_from_query("Explain photosynthesis", concepts)
        # Should fall back to simple extraction
        assert "photosynthesis" in result

    def test_falls_back_when_extractor_returns_empty(self):
        expander = KGExpander(extraction_strategy="ensemble")
        mock_extractor = MagicMock()
        mock_extractor.extract_concepts.return_value = []
        expander._concept_extractor = mock_extractor

        concepts = {"photosynthesis"}
        result = expander.extract_concepts_from_query("Explain photosynthesis", concepts)
        assert "photosynthesis" in result

    def test_uses_enhanced_when_available(self):
        expander = KGExpander(extraction_strategy="ensemble")
        mock_match = ConceptMatch(name="photosynthesis", score=0.9, strategy="ensemble")
        mock_extractor = MagicMock()
        mock_extractor.extract_concepts.return_value = [mock_match]
        expander._concept_extractor = mock_extractor

        concepts = {"photosynthesis", "chloroplast"}
        result = expander.extract_concepts_from_query("Explain photosynthesis", concepts)
        assert result == ["photosynthesis"]
        # The shared extractor gets the concepts per call and is never mutated
        mock_extractor.set_known_concepts.assert_not_called()
        assert mock_extractor.extract_concepts.call_args.kwargs["known_concepts"] is concepts


@pytest.mark.unit
class TestResolvedTerms:
    """How each span of the question resolved, reported next to the concepts (#212)."""

    def test_ambiguous_spans_are_reported_but_not_expanded(self):
        expander = KGExpander(extraction_strategy="ensemble")
        mock_extractor = MagicMock()
        mock_extractor.extract_concepts.return_value = [
            ConceptMatch("Stamp Act", 0.9, "ensemble", original_text="the Stamp Act"),
            ConceptMatch(
                "capital stock",
                0.5,
                "ner",
                original_text="capital stock",
                via="alias",
                status="ambiguous",
                candidates=("Capital", "Physical Capital"),
            ),
        ]
        expander._concept_extractor = mock_extractor
        expander.neo4j_adapter = MagicMock()
        expander.neo4j_adapter.query_concept_neighbors.return_value = []

        result = expander.expand_query("Why the Stamp Act and capital stock?", {"Stamp Act"})

        assert result["extracted_concepts"] == ["Stamp Act"]
        assert result["resolved_terms"] == [
            {
                "surface": "the Stamp Act",
                "canonical": "Stamp Act",
                "via": "name",
                "strategy": "ensemble",
                "status": "resolved",
            },
            {
                "surface": "capital stock",
                "canonical": None,
                "via": "alias",
                "strategy": "ner",
                "status": "ambiguous",
                "candidates": ["Capital", "Physical Capital"],
            },
        ]


@pytest.mark.unit
class TestExpandWithKG:
    """Tests for KG-based concept expansion."""

    def test_expands_with_neighbors(self):
        expander = KGExpander(extraction_strategy="simple")
        mock_adapter = MagicMock()
        mock_adapter.query_concept_neighbors.return_value = [
            {"name": "chloroplast"},
            {"name": "ATP"},
        ]
        expander.neo4j_adapter = mock_adapter

        result = expander.expand_with_kg(["photosynthesis"])
        assert "photosynthesis" in result
        assert "chloroplast" in result
        assert "ATP" in result

    def test_returns_original_without_neo4j(self):
        expander = KGExpander(extraction_strategy="simple")
        expander.neo4j_adapter = None

        result = expander.expand_with_kg(["photosynthesis"])
        assert result == ["photosynthesis"]

    def test_handles_neo4j_error_gracefully(self):
        expander = KGExpander(extraction_strategy="simple")
        mock_adapter = MagicMock()
        mock_adapter.query_concept_neighbors.side_effect = RuntimeError("Connection lost")
        expander.neo4j_adapter = mock_adapter

        result = expander.expand_with_kg(["photosynthesis"])
        # Should still return original concepts even on error
        assert "photosynthesis" in result

    def test_deduplicates_expanded_concepts(self):
        expander = KGExpander(extraction_strategy="simple")
        mock_adapter = MagicMock()
        # Both concepts return "ATP" as neighbor
        mock_adapter.query_concept_neighbors.side_effect = [
            [{"name": "ATP"}],
            [{"name": "ATP"}],
        ]
        expander.neo4j_adapter = mock_adapter

        result = expander.expand_with_kg(["photosynthesis", "chloroplast"])
        assert result.count("ATP") == 1  # No duplicates


@pytest.mark.unit
class TestExpandQuery:
    """Tests for full expand_query pipeline."""

    def test_full_pipeline(self):
        expander = KGExpander(extraction_strategy="simple")
        mock_adapter = MagicMock()
        mock_adapter.query_concept_neighbors.return_value = [
            {"name": "chloroplast"},
        ]
        expander.neo4j_adapter = mock_adapter

        concepts = {"photosynthesis", "mitosis"}
        result = expander.expand_query("Explain photosynthesis", concepts)

        # By default only the recognised concepts reach the keyword query; their graph
        # neighbours are reported as related (#282)
        assert result["original_query"] == "Explain photosynthesis"
        assert result["extracted_concepts"] == ["photosynthesis"]
        assert result["expanded_concepts"] == ["photosynthesis"]
        assert result["related_concepts"] == ["chloroplast"]
        assert result["expanded_query"] == "Explain photosynthesis photosynthesis"

    def test_neighbour_budget_adds_neighbours_to_the_keyword_query(self):
        expander = KGExpander(extraction_strategy="simple", max_neighbours=1)
        mock_adapter = MagicMock()
        mock_adapter.query_concept_neighbors.return_value = [
            {"name": "chloroplast"},
            {"name": "ATP"},
        ]
        expander.neo4j_adapter = mock_adapter

        result = expander.expand_query("Explain photosynthesis", {"photosynthesis"})

        assert result["expanded_concepts"] == ["photosynthesis", "chloroplast"]
        assert result["related_concepts"] == ["chloroplast", "ATP"]
        assert result["expanded_query"] == "Explain photosynthesis photosynthesis chloroplast"

    def test_no_expansion_when_no_concepts(self):
        expander = KGExpander(extraction_strategy="simple")
        expander.neo4j_adapter = MagicMock()

        result = expander.expand_query("What is quantum physics?", {"photosynthesis"})
        assert result["extracted_concepts"] == []
        assert result["expanded_query"] == "What is quantum physics?"
        assert result["expansion_count"] == 0

    def test_expansion_count(self):
        expander = KGExpander(extraction_strategy="simple")
        mock_adapter = MagicMock()
        mock_adapter.query_concept_neighbors.return_value = [
            {"name": "chloroplast"},
            {"name": "ATP"},
        ]
        expander.neo4j_adapter = mock_adapter

        concepts = {"photosynthesis"}
        result = expander.expand_query("Explain photosynthesis", concepts)

        # Neighbours are off by default: none of the 2 joins the query
        assert result["expansion_count"] == 0
        assert len(result["related_concepts"]) == 2

        expander.max_neighbours = 5
        result = expander.expand_query("Explain photosynthesis", concepts)
        assert result["expansion_count"] == 2


# Expands a question in a fresh interpreter and prints the result as JSON. Every set the
# expander sees is iterated in an order that depends on PYTHONHASHSEED.
_EXPANSION_SCRIPT = """
import json
from unittest.mock import MagicMock

from backend.app.rag.kg_expansion import KGExpander

neighbours = {
    "Boston Tea Party": [f"Boston neighbour {i}" for i in range(8)],
    "Tea Act": [f"Tea neighbour {i}" for i in range(8)] + ["Boston neighbour 3"],
    "protest": ["Sons of Liberty"],
}
adapter = MagicMock()
adapter.query_concept_neighbors.side_effect = lambda concept, max_hops: [
    {"name": name} for name in neighbours.get(concept, [])
]
expander = KGExpander(extraction_strategy="simple")
expander.neo4j_adapter = adapter
known = frozenset({"Boston Tea Party", "Tea Act", "protest", *(f"other {i}" for i in range(40))})
print(json.dumps(expander.expand_query("Why did the Boston Tea Party protest the Tea Act?", known)))
"""


@pytest.mark.unit
class TestDeterministicOrder:
    """The expanded query is embedded for retrieval, so its order must be reproducible."""

    def test_length_ties_are_broken_by_name(self):
        expander = KGExpander(extraction_strategy="simple")
        found = expander._extract_simple("War and Act and Treaty", {"War", "Treaty", "Act"})
        assert found == ["Treaty", "Act", "War"]

    def test_query_concepts_come_first_then_neighbours_in_graph_order(self):
        expander = KGExpander(extraction_strategy="simple")
        adapter = MagicMock()
        adapter.query_concept_neighbors.side_effect = [
            [{"name": "ATP"}, {"name": "chloroplast"}],
            [{"name": "chloroplast"}, {"name": "glucose"}, {"name": "photosynthesis"}],
        ]
        expander.neo4j_adapter = adapter

        expanded, failures = expander._expand_with_kg(["photosynthesis", "light"])
        assert expanded == ["photosynthesis", "light", "ATP", "chloroplast", "glucose"]
        assert failures == 0

    def test_same_expansion_in_every_process(self):
        # The order used to follow per-process set iteration (hash randomisation)
        runs = {}
        for seed in ("1", "2", "3", "4"):
            completed = subprocess.run(
                [sys.executable, "-c", _EXPANSION_SCRIPT],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
                env={**os.environ, "PYTHONHASHSEED": seed},
            )
            assert completed.returncode == 0, completed.stderr[-2000:]
            runs[seed] = json.loads(completed.stdout.strip().splitlines()[-1])

        first = runs["1"]
        assert first["extracted_concepts"] == ["Boston Tea Party", "Tea Act", "protest"]
        assert all(run == first for run in runs.values())


@pytest.mark.unit
class TestKGExpanderInit:
    """Tests for KGExpander initialization."""

    def test_defaults(self):
        expander = KGExpander()
        assert expander.extraction_strategy == "ensemble"
        assert expander.neo4j_adapter is None
        assert expander.subject_id is None

    def test_custom_params(self):
        expander = KGExpander(max_hops=3, extraction_strategy="ner", subject_id="biology")
        assert expander.max_hops == 3
        assert expander.extraction_strategy == "ner"
        assert expander.subject_id == "biology"

    def test_connect_with_subject(self):
        mock_adapter = MagicMock()
        with patch(
            "backend.app.rag.kg_expansion.get_neo4j_adapter", return_value=mock_adapter
        ) as factory:
            expander = KGExpander(subject_id="us_history")
            expander.connect()
            assert expander.neo4j_adapter is mock_adapter
        factory.assert_called_once_with("us_history")

    def test_connect_without_subject_uses_default_subject_adapter(self):
        """No subject -> the registry adapter for default_subject (prefixed labels)."""
        mock_adapter = MagicMock()
        with (
            patch(
                "backend.app.rag.kg_expansion.get_neo4j_adapter", return_value=mock_adapter
            ) as factory,
            patch("backend.app.kg.neo4j_adapter.Neo4jAdapter") as raw_adapter,
        ):
            expander = KGExpander()
            expander.connect()
            assert expander.neo4j_adapter is mock_adapter
        factory.assert_called_once_with(None)
        raw_adapter.assert_not_called()

    def test_close_releases_shared_adapter_without_closing_it(self):
        expander = KGExpander()
        mock_adapter = MagicMock()
        expander.neo4j_adapter = mock_adapter
        expander.close()
        mock_adapter.close.assert_not_called()
        assert expander.neo4j_adapter is None


@pytest.mark.unit
class TestFactories:
    """get_kg_expander / get_concept_lexicon_from_neo4j resolve the default subject."""

    @pytest.fixture(autouse=True)
    def _clear_registry(self):
        from backend.app.rag.kg_expansion import clear_kg_expanders

        clear_kg_expanders()
        yield
        clear_kg_expanders()

    def test_get_kg_expander_none_resolves_default_subject(self):
        from backend.app.core.subjects import get_default_subject_id
        from backend.app.rag.kg_expansion import get_kg_expander

        default_id = get_default_subject_id()
        with patch("backend.app.rag.kg_expansion.get_neo4j_adapter") as factory:
            expander = get_kg_expander()
            assert expander.subject_id == default_id
            assert get_kg_expander(default_id) is expander
        factory.assert_called_once_with(default_id)

    def test_get_kg_expander_caches_per_subject(self):
        from backend.app.rag.kg_expansion import get_kg_expander

        with patch("backend.app.rag.kg_expansion.get_neo4j_adapter"):
            economics = get_kg_expander("economics")
            history = get_kg_expander("us_history")
        assert economics is not history
        assert economics.subject_id == "economics"

    def test_concurrent_first_calls_create_one_expander(self):
        import threading
        import time

        from backend.app.rag.kg_expansion import get_kg_expander

        def slow_adapter(subject_id):
            time.sleep(0.05)  # widen the race window
            return MagicMock()

        results: list[KGExpander] = []
        with patch(
            "backend.app.rag.kg_expansion.get_neo4j_adapter", side_effect=slow_adapter
        ) as factory:
            threads = [
                threading.Thread(target=lambda: results.append(get_kg_expander("us_history")))
                for _ in range(8)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        factory.assert_called_once_with("us_history")
        assert len(results) == 8
        assert all(result is results[0] for result in results)

    def test_get_kg_expander_unknown_subject_raises(self):
        from backend.app.rag.kg_expansion import get_kg_expander

        with pytest.raises(KeyError):
            get_kg_expander("no_such_subject")

    def test_get_kg_expander_survives_connection_failure(self):
        from backend.app.rag.kg_expansion import get_kg_expander

        with patch(
            "backend.app.rag.kg_expansion.get_neo4j_adapter",
            side_effect=RuntimeError("Neo4j down"),
        ):
            expander = get_kg_expander("us_history")
        assert expander.neo4j_adapter is None

    def test_get_concept_lexicon_uses_subject_adapter(self):
        from backend.app.rag.kg_expansion import get_concept_lexicon_from_neo4j

        adapter = MagicMock()
        adapter.get_concept_aliases.return_value = {
            "Civil War": ["Civil Wars"],
            "Reconstruction": [],
        }
        with patch(
            "backend.app.rag.kg_expansion.get_neo4j_adapter", return_value=adapter
        ) as factory:
            assert get_concept_lexicon_from_neo4j() == {"Civil War", "Reconstruction"}
            lexicon = get_concept_lexicon_from_neo4j("economics")
        assert [c.args for c in factory.call_args_list] == [(None,), ("economics",)]
        assert lexicon.resolve("the civil wars").canonical == "Civil War"

    def test_get_concept_lexicon_is_empty_on_error(self):
        from backend.app.rag.kg_expansion import get_concept_lexicon_from_neo4j

        with patch(
            "backend.app.rag.kg_expansion.get_neo4j_adapter",
            side_effect=RuntimeError("Neo4j down"),
        ):
            assert len(get_concept_lexicon_from_neo4j("us_history")) == 0


def _adapter_with_concepts(names: set[str]) -> MagicMock:
    adapter = MagicMock()
    adapter.get_concept_aliases.return_value = dict.fromkeys(names, [])
    adapter.query_concept_neighbors.return_value = []
    return adapter


SUBJECT_CONCEPTS = {
    "us_history": {"Stamp Act", "Civil War"},
    "economics": {"Inflation", "Supply and Demand"},
}


@pytest.mark.unit
class TestKnownConceptsCache:
    """get_known_concepts caches each subject's concept names with a TTL."""

    @pytest.fixture
    def adapters(self):
        adapters = {sid: _adapter_with_concepts(names) for sid, names in SUBJECT_CONCEPTS.items()}
        with patch(
            "backend.app.rag.kg_expansion.get_neo4j_adapter",
            side_effect=lambda subject_id: adapters[subject_id],
        ):
            yield adapters

    def test_loads_once_per_subject_within_the_ttl(self, adapters):
        first = kg_expansion_module.get_known_concepts("us_history")
        second = kg_expansion_module.get_known_concepts("us_history")
        economics = kg_expansion_module.get_known_concepts("economics")

        assert first == frozenset(SUBJECT_CONCEPTS["us_history"])
        assert second is first  # the same lexicon, built once
        assert economics == frozenset(SUBJECT_CONCEPTS["economics"])
        adapters["us_history"].get_concept_aliases.assert_called_once()
        adapters["economics"].get_concept_aliases.assert_called_once()

    def test_none_resolves_the_default_subject(self, adapters):
        from backend.app.core.subjects import get_default_subject_id

        default_id = get_default_subject_id()
        assert kg_expansion_module.get_known_concepts() is (
            kg_expansion_module.get_known_concepts(default_id)
        )
        adapters[default_id].get_concept_aliases.assert_called_once()

    def test_reloads_after_the_ttl(self, adapters):
        kg_expansion_module.get_known_concepts("economics")
        loaded_at, concepts = kg_expansion_module._known_concepts_cache["economics"]
        kg_expansion_module._known_concepts_cache["economics"] = (
            loaded_at - kg_expansion_module.KNOWN_CONCEPTS_CACHE_TTL_SECONDS - 1,
            concepts,
        )
        adapters["economics"].get_concept_aliases.return_value = {"Inflation": [], "GDP": []}

        assert kg_expansion_module.get_known_concepts("economics") == {"Inflation", "GDP"}
        assert adapters["economics"].get_concept_aliases.call_count == 2

    def test_clear_forces_a_reload(self, adapters):
        kg_expansion_module.get_known_concepts("us_history")
        kg_expansion_module.clear_known_concepts_cache()
        kg_expansion_module.get_known_concepts("us_history")

        assert adapters["us_history"].get_concept_aliases.call_count == 2

    def test_empty_result_is_not_cached(self, adapters):
        adapters["us_history"].get_concept_aliases.side_effect = [
            RuntimeError("Neo4j down"),
            {"Stamp Act": []},
        ]

        assert kg_expansion_module.get_known_concepts("us_history") == frozenset()
        assert kg_expansion_module.get_known_concepts("us_history") == {"Stamp Act"}

    def test_unknown_subject_raises(self):
        with pytest.raises(KeyError):
            kg_expansion_module.get_known_concepts("no_such_subject")

    def test_concurrent_first_calls_load_once(self, adapters):
        barrier = threading.Barrier(8)
        results: list[ConceptLexicon] = []

        def request():
            barrier.wait(timeout=5)
            results.append(kg_expansion_module.get_known_concepts("us_history"))

        threads = [threading.Thread(target=request) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        assert len(results) == 8
        assert all(result is results[0] for result in results)
        adapters["us_history"].get_concept_aliases.assert_called_once()


@pytest.mark.unit
class TestConcurrentSubjects:
    """Concurrent questions for different subjects match only their own concepts (#157)."""

    def test_requests_held_at_a_barrier_do_not_leak_concepts(self, monkeypatch):
        from backend.app.api.routes.ask import _expand_query
        from backend.app.rag.kg_expansion import clear_kg_expanders

        # One shared extractor, as in production; YAKE is real, spaCy is skipped.
        extractor = ConceptExtractor()
        extractor._spacy_unavailable = True
        monkeypatch.setattr(concept_extractor_module, "_concept_extractor", extractor)

        # Hold both requests at the start of extraction and release them together.
        # Storing the concepts on the shared extractor before this point (the old
        # set_known_concepts call) would let the second request overwrite the first.
        barrier = threading.Barrier(2)
        original_extract = extractor.extract_concepts

        def held_extract(*args, **kwargs):
            barrier.wait(timeout=5)
            return original_extract(*args, **kwargs)

        monkeypatch.setattr(extractor, "extract_concepts", held_extract)

        adapters = {sid: _adapter_with_concepts(names) for sid, names in SUBJECT_CONCEPTS.items()}
        question = "How did the Stamp Act cause inflation?"
        results: dict[str, list[str]] = {}
        errors: list[BaseException] = []

        def ask(subject_id: str):
            try:
                results[subject_id] = _expand_query(subject_id, question).concepts
            except BaseException as e:  # surfaced below
                errors.append(e)

        clear_kg_expanders()
        try:
            with patch(
                "backend.app.rag.kg_expansion.get_neo4j_adapter",
                side_effect=lambda subject_id: adapters[subject_id],
            ):
                threads = [threading.Thread(target=ask, args=(sid,)) for sid in SUBJECT_CONCEPTS]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(timeout=10)
        finally:
            clear_kg_expanders()

        assert errors == []
        assert results == {"us_history": ["Stamp Act"], "economics": ["Inflation"]}
        assert not barrier.broken  # both requests really were in extraction together
        assert extractor.known_concepts == set()  # the shared extractor was not mutated


# ==========================================================================
# A hung Neo4j (#352)
# ==========================================================================

ASK = "backend.app.api.routes.ask"
# A simulated Neo4j hang ends after this long at the latest. The code under test must give up
# long before; each test releases its hang at the end, so a passing test never waits this long.
HANG_SECONDS = 2.0
TIMEOUT_SECONDS = 0.2  # RAG_KG_EXPANSION_TIMEOUT_SECONDS in these tests
QUESTION = "How did the Homestead Act encourage settlement of the West?"
CONCEPT_NAMES = ("Homestead Act", "Great Plains")


class _Hang:
    """Stands in for a paused Neo4j: a call blocks until released (at most HANG_SECONDS)."""

    def __init__(self) -> None:
        self._released = threading.Event()

    def __call__(self, *args, **kwargs) -> None:
        self._released.wait(timeout=HANG_SECONDS)

    def release(self) -> None:
        self._released.set()


@pytest.fixture
def hang():
    neo4j = _Hang()
    yield neo4j
    neo4j.release()
    for thread in threading.enumerate():
        if thread.name == "kg-lookup":
            thread.join(timeout=HANG_SECONDS)


@pytest.fixture
def short_timeout(monkeypatch):
    monkeypatch.setattr(settings, "rag_kg_expansion_timeout_seconds", TIMEOUT_SECONDS)


def _graph(hang=None, *, hang_lexicon=False, hang_neighbours=False):
    """``session.run`` for a us_history graph; its name load or neighbour lookups can hang."""

    def run(query, **params):
        if "RELATED|PREREQ" in query:  # query_concept_neighbors
            if hang_neighbours:
                hang()
            return [{"name": "Railroads", "weight": 0.4, "edges": ["RELATED"]}]
        if hang_lexicon:  # get_concept_aliases
            hang()
        return [{"name": name, "aliases": []} for name in CONCEPT_NAMES]

    return run


def _adapter_with_session(run) -> tuple[Neo4jAdapter, MagicMock]:
    """A real us_history adapter whose Neo4j session answers with ``run(query, **params)``."""
    adapter = Neo4jAdapter(uri="bolt://neo4j.test:7687", label_prefix="us_history")
    session = MagicMock()
    session.run.side_effect = run
    adapter.driver = MagicMock()
    adapter.driver.session.return_value.__enter__.return_value = session
    return adapter, session


def _neighbour_lookups(session: MagicMock) -> int:
    return sum("RELATED|PREREQ" in call.args[0] for call in session.run.call_args_list)


def _llm() -> AsyncMock:
    llm = AsyncMock()
    llm.model_name = "test-model"
    llm.answer_question.return_value = {"answer": "It offered free land.", "model": "test-model"}

    async def tokens(*args, **kwargs):
        yield "It offered free land."

    llm.answer_question_stream = tokens
    return llm


def _kg_status(response) -> str:
    if response.headers["content-type"].startswith("text/event-stream"):
        metadata = json.loads(response.text.split("\n\n")[0].removeprefix("data: "))
        assert metadata["type"] == "metadata"
        return metadata["kg_expansion_status"]
    return response.json()["kg_expansion_status"]


def _raise(error: Exception):
    def call():
        raise error

    return call


@pytest.mark.unit
class TestHungNeo4j:
    """KG expansion gives up on a Neo4j that does not answer, and the request continues."""

    def test_a_hanging_session_fails_the_lookups_at_the_deadline(self, hang, short_timeout):
        adapter, session = _adapter_with_session(_graph(hang, hang_neighbours=True))
        expander = KGExpander(extraction_strategy="simple", subject_id="us_history")
        expander.neo4j_adapter = adapter

        start = time.monotonic()
        result = expander.expand_query(
            "Did the Homestead Act settle the Great Plains?", set(CONCEPT_NAMES)
        )
        elapsed = time.monotonic() - start

        assert sorted(result["extracted_concepts"]) == sorted(CONCEPT_NAMES)
        # The lookup that hung, and the next one, which is not sent to a Neo4j that hangs
        assert result["failed_lookups"] == 2
        assert _neighbour_lookups(session) == 1
        assert result["related_concepts"] == []
        assert elapsed < HANG_SECONDS / 2

    def test_each_lookup_has_its_own_deadline(self, monkeypatch):
        """Slow lookups that each answer in time are used, even if together they take longer.

        The first lookups after a Neo4j restart are slow (query planning), so one question's
        lookups do not share a single deadline.
        """
        monkeypatch.setattr(settings, "rag_kg_expansion_timeout_seconds", 0.5)
        answer = _graph()

        def slow(query, **params):
            time.sleep(0.3)  # within the deadline; two of them are not
            return answer(query, **params)

        expander = KGExpander(extraction_strategy="simple", subject_id="us_history")
        expander.neo4j_adapter, _ = _adapter_with_session(slow)

        result = expander.expand_query(
            "Did the Homestead Act settle the Great Plains?", set(CONCEPT_NAMES)
        )

        assert result["failed_lookups"] == 0
        assert result["related_concepts"] == ["Railroads"]

    @pytest.mark.parametrize("hung", ["lexicon", "neighbours"])
    @pytest.mark.parametrize("endpoint", ["/api/v1/retrieve", "/api/v1/ask", "/api/v1/ask/stream"])
    def test_requests_continue_without_the_graph(
        self, client, mock_retriever, monkeypatch, hang, short_timeout, endpoint, hung
    ):
        adapter, session = _adapter_with_session(
            _graph(hang, hang_lexicon=hung == "lexicon", hang_neighbours=hung == "neighbours")
        )
        extractor = ConceptExtractor()
        extractor._spacy_unavailable = True  # YAKE only: no model load inside the timed request
        monkeypatch.setattr(concept_extractor_module, "_concept_extractor", extractor)
        kg_expansion_module.clear_kg_expanders()
        try:
            with (
                patch("backend.app.rag.kg_expansion.get_neo4j_adapter", return_value=adapter),
                patch(f"{ASK}.get_retriever", return_value=mock_retriever),
                patch(f"{ASK}.get_llm_client", return_value=_llm()),
            ):
                start = time.monotonic()
                response = client.post(
                    endpoint,
                    json={
                        "question": QUESTION,
                        "subject": "us_history",
                        "use_window_retrieval": False,
                    },
                )
                elapsed = time.monotonic() - start
        finally:
            kg_expansion_module.clear_kg_expanders()

        assert response.status_code == 200
        assert _kg_status(response) == "failed"
        assert elapsed < HANG_SECONDS / 2  # gave up at the deadline, not when Neo4j answered
        mock_retriever.retrieve.assert_called_once()  # and retrieved without the graph
        if hung == "lexicon":
            assert _neighbour_lookups(session) == 0  # no concept names, nothing to look up

    def test_a_hung_concept_load_is_empty_and_not_cached(self, hang, short_timeout):
        neo4j = {"paused": True}
        answer = _graph()

        def run(query, **params):
            if neo4j["paused"]:
                hang()
            return answer(query, **params)

        adapter, _ = _adapter_with_session(run)
        with patch("backend.app.rag.kg_expansion.get_neo4j_adapter", return_value=adapter):
            start = time.monotonic()
            assert len(kg_expansion_module.get_known_concepts("us_history")) == 0
            assert time.monotonic() - start < HANG_SECONDS / 2

            neo4j["paused"] = False  # the next request finds Neo4j answering again
            assert kg_expansion_module.get_known_concepts("us_history") == set(CONCEPT_NAMES)

    def test_a_hung_connect_fails_the_concept_load(self, hang, short_timeout):
        """The first request of a process connects; a Neo4j that does not answer fails it."""
        adapter = MagicMock()
        adapter.get_concept_aliases.return_value = {"Homestead Act": []}

        def connect(subject_id):
            hang()
            return adapter

        with patch("backend.app.rag.kg_expansion.get_neo4j_adapter", side_effect=connect):
            start = time.monotonic()
            lexicon = kg_expansion_module.get_concept_lexicon_from_neo4j("us_history")
            elapsed = time.monotonic() - start

        assert len(lexicon) == 0
        assert elapsed < HANG_SECONDS / 2
        adapter.get_concept_aliases.assert_not_called()

    def test_a_names_reload_waits_one_deadline_when_workers_are_busy(self, hang, monkeypatch):
        """A connected adapter is used directly, so the reload is one call with one deadline."""
        timeout = 0.5
        monkeypatch.setattr(settings, "rag_kg_expansion_timeout_seconds", timeout)
        monkeypatch.setattr(kg_expansion_module, "_lookup_workers", threading.BoundedSemaphore(1))
        adapter, _ = _adapter_with_session(_graph(hang, hang_lexicon=True))
        busy = threading.Event()

        def new_connection_to_a_paused_neo4j():
            busy.set()
            time.sleep(0.3)  # ends at the driver's connection timeout and frees the worker

        holder = threading.Thread(
            target=_call_with_deadline, args=(new_connection_to_a_paused_neo4j, 1.0, "busy")
        )
        holder.start()
        assert busy.wait(timeout=HANG_SECONDS)  # the only worker is taken
        with (
            patch("backend.app.rag.kg_expansion.connected_neo4j_adapter", return_value=adapter),
            patch("backend.app.rag.kg_expansion.get_neo4j_adapter") as factory,
        ):
            start = time.monotonic()
            lexicon = kg_expansion_module.get_concept_lexicon_from_neo4j("us_history")
            elapsed = time.monotonic() - start
        holder.join(timeout=HANG_SECONDS)

        assert len(lexicon) == 0
        # Not a wait for a worker to "connect" and then a whole deadline for the names
        assert elapsed < timeout + 0.15
        factory.assert_not_called()

    def test_requests_queued_behind_a_hung_load_fail_with_it(self, hang, monkeypatch):
        timeout = 0.5
        monkeypatch.setattr(settings, "rag_kg_expansion_timeout_seconds", timeout)
        loading = threading.Event()

        def run(query, **params):
            loading.set()
            hang()
            return []

        adapter, session = _adapter_with_session(run)
        with patch("backend.app.rag.kg_expansion.get_neo4j_adapter", return_value=adapter):
            first = threading.Thread(
                target=kg_expansion_module.get_known_concepts, args=("us_history",)
            )
            first.start()
            assert loading.wait(timeout=HANG_SECONDS)  # the first request is loading the names
            start = time.monotonic()
            second = kg_expansion_module.get_known_concepts("us_history")
            elapsed = time.monotonic() - start
            first.join(timeout=HANG_SECONDS * 2)

        assert len(second) == 0
        # It ended when the first load gave up, without a second wait for Neo4j
        assert elapsed < timeout + 0.25
        assert session.run.call_count == 1

    def test_hung_workers_are_capped(self, hang, monkeypatch):
        monkeypatch.setattr(kg_expansion_module, "MAX_LOOKUP_WORKERS", 2)
        monkeypatch.setattr(kg_expansion_module, "_lookup_workers", threading.BoundedSemaphore(2))

        def workers() -> set[threading.Thread]:
            return {t for t in threading.enumerate() if t.name == "kg-lookup" and t.is_alive()}

        before = workers()
        for _ in range(2):
            with pytest.raises(KGLookupTimeout, match="did not answer"):
                _call_with_deadline(hang, 0.1, "lookup")
        with pytest.raises(KGLookupTimeout, match="all 2 lookup workers"):
            _call_with_deadline(hang, 0.1, "lookup")
        assert len(workers() - before) == 2  # the third call started no thread

        hang.release()  # Neo4j answers: the workers finish and free their places
        for thread in workers() - before:
            thread.join(timeout=HANG_SECONDS)
        assert _call_with_deadline(lambda: "answer", 1.0, "lookup") == "answer"

    def test_call_results_and_errors_pass_through(self):
        assert _call_with_deadline(lambda: ["Tea Act"], 1.0, "lookup") == ["Tea Act"]
        with pytest.raises(RuntimeError, match="Neo4j down"):
            _call_with_deadline(_raise(RuntimeError("Neo4j down")), 1.0, "lookup")
        # The call's own timeout (a socket read timeout, say) is not reported as the deadline
        with pytest.raises(TimeoutError) as raised:
            _call_with_deadline(_raise(TimeoutError("timed out")), 1.0, "lookup")
        assert not isinstance(raised.value, KGLookupTimeout)
