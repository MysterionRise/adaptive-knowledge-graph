"""
Tests for read-only natural-language graph queries (backend/app/kg/cypher_qa.py).

Covers the Cypher validator, READ-transaction execution and the real GraphCypherQAChain
wiring, using a fake LLM and a mocked Neo4j driver: no services are needed.
"""

from unittest.mock import MagicMock, PropertyMock, patch

import httpx
import neo4j
import ollama
import openai
import pytest
from langchain_neo4j import GraphCypherQAChain, Neo4jGraph
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI

from backend.app.core.exceptions import (
    LLMConnectionError,
    LLMGenerationError,
    LLMNotConfiguredError,
    LLMProviderRejectedError,
    Neo4jConnectionError,
)
from backend.app.kg.cypher_qa import (
    MAX_CYPHER_CHARS,
    CypherQAService,
    CypherValidationError,
    GeneratedCypherError,
    ReadOnlyNeo4jGraph,
    normalize_generated_cypher,
    validate_cypher_read_only,
)

pytestmark = pytest.mark.unit

READ_QUERIES = [
    "MATCH (c:Concept) WHERE toLower(c.name) CONTAINS 'revolution' RETURN c.name LIMIT 10",
    "MATCH (c:Concept {name: 'Photosynthesis'})<-[:PREREQ]-(p:Concept) RETURN p.name AS prerequisite",
    "MATCH path = (s:Concept {name: $concept})<-[:PREREQ*1..3]-(p:Concept) "
    "RETURN [n IN nodes(path) | n.name] AS learning_path",
    "MATCH (m:Module)-[:COVERS]->(c:Concept) RETURN m.title AS module, collect(c.name) AS concepts",
    "OPTIONAL MATCH (c:Concept) RETURN c",
    "WITH 1 AS x RETURN x",
    "UNWIND [1, 2] AS x RETURN x",
    "RETURN 1",
    "EXPLAIN MATCH (n) RETURN n",
    "profile MATCH (n) RETURN count(n)",
    "MATCH (n) RETURN n;",
    "  // a leading comment\nMATCH (n) RETURN n LIMIT 1",
    "/* block */ MATCH (n) RETURN n LIMIT 1",
    "CALL db.labels() YIELD label RETURN label",
    "CALL apoc.meta.data() YIELD label, property RETURN label, property",
    'CALL db.index.fulltext.queryNodes("concept_fulltext", "photo") YIELD node, score '
    "RETURN node.name, score",
    "RETURN apoc.meta.cypher.type(1) AS type",
]

BLOCKED_QUERIES = [
    # Write clauses
    pytest.param("CREATE (n:Concept {name: 'x'})", id="create"),
    pytest.param("MERGE (n:Concept {name: 'x'})", id="merge"),
    pytest.param("MATCH (n) DELETE n", id="delete"),
    pytest.param("MATCH (n) DETACH DELETE n", id="detach-delete"),
    pytest.param("MATCH (n) SET n.name = 'x'", id="set"),
    pytest.param("MATCH (n) REMOVE n.name", id="remove"),
    pytest.param("DROP INDEX concept_fulltext", id="drop"),
    pytest.param("INSERT (n:Concept)", id="gql-insert"),
    pytest.param("MATCH (n) FOREACH (x IN [1] | CREATE (:Concept))", id="foreach"),
    pytest.param("MATCH (n) WITH n MATCH (m) MERGE (n)-[:RELATED]->(m)", id="merge-later"),
    # APOC procedures other than apoc.meta.*
    pytest.param(
        'CALL apoc.periodic.iterate("MATCH (n) RETURN n", "DETACH DELETE n", {})',
        id="apoc-periodic-iterate",
    ),
    pytest.param("CALL apoc.periodic.iterate('MATCH (n) RETURN n', 'n', {})", id="apoc-periodic"),
    pytest.param("CALL apoc.schema.assert({}, {}, true)", id="apoc-schema-assert"),
    pytest.param(
        "MATCH (a:Concept), (b:Concept) CALL apoc.refactor.mergeNodes([a, b]) YIELD node "
        "RETURN node",
        id="apoc-refactor-merge-nodes",
    ),
    pytest.param(
        "CALL apoc.load.json('http://169.254.169.254/') YIELD value RETURN value", id="apoc-load"
    ),
    pytest.param("CALL apoc.util.sleep(100000)", id="apoc-sleep"),
    pytest.param(
        "RETURN apoc.cypher.runFirstColumnSingle('MATCH (n) RETURN count(n)', {})",
        id="apoc-cypher-function",
    ),
    pytest.param(
        "CALL apoc.meta.data() YIELD label CALL apoc.create.node(['X'], {}) YIELD node RETURN node",
        id="second-call-checked",
    ),
    pytest.param(
        "MATCH (n) CALL apoc.meta.data() YIELD value WITH 1 AS x "
        "CALL apoc.load.json('file:///etc/passwd') YIELD value RETURN value",
        id="allowed-call-then-apoc-load",
    ),
    # Comment, whitespace, case and quoting tricks
    pytest.param("CALL/**/apoc.schema.assert({}, {}, true)", id="block-comment-separator"),
    pytest.param("CALL apoc . schema . assert({}, {}, true)", id="spaced-namespace"),
    pytest.param("CALL `apoc`.`schema`.`assert`({}, {}, true)", id="backtick-namespace"),
    pytest.param("CALL `apoc.schema.assert`({}, {}, true)", id="backtick-whole-name"),
    pytest.param("call apoc.schema.assert({}, {}, true)", id="lowercase"),
    pytest.param("CALL\tapoc.refactor.mergeNodes([])", id="tab-separator"),
    pytest.param("MATCH (n) // looks harmless\nDETACH DELETE n", id="line-comment"),
    pytest.param("MATCH (n) /* x */ DETACH /* y */ DELETE n", id="block-comments"),
    pytest.param("MATCH (n)\nDETACH\tDELETE n", id="newline-tab"),
    pytest.param(
        "MATCH (n) WHERE n.url = 'http://x' DETACH DELETE n", id="double-slash-in-literal"
    ),
    pytest.param(
        "MATCH (n) WITH n, '\\'' AS q DETACH DELETE n RETURN '\\'' AS r",
        id="escaped-quote-literal-trick",
    ),
    pytest.param("CALL\u200bapoc.schema.assert({}, {}, true)", id="zero-width-separator"),
    # Other procedures, subqueries and transactions
    pytest.param("CALL dbms.killQuery('query-1')", id="dbms-procedure"),
    pytest.param("CALL db.createLabel('Secret')", id="db-write-procedure"),
    pytest.param("CALL { MATCH (n) RETURN n } RETURN n", id="call-subquery"),
    pytest.param("MATCH (n) CALL (n) { RETURN n AS m } RETURN m", id="scoped-subquery"),
    pytest.param(
        "MATCH (n) CALL { WITH n RETURN n AS m } IN TRANSACTIONS RETURN m", id="in-transactions"
    ),
    # Data loading, administration, database switching, multiple statements
    pytest.param("LOAD CSV FROM 'file:///etc/passwd' AS row RETURN row", id="load-csv"),
    pytest.param("MATCH (n) WITH n LOAD CSV FROM 'http://x/a.csv' AS r RETURN r", id="load-later"),
    pytest.param("SHOW USERS", id="show"),
    pytest.param("PROFILE SHOW SETTINGS", id="profile-show"),
    pytest.param("USE system SHOW USERS", id="use"),
    pytest.param("MATCH (n) RETURN n UNION USE other MATCH (m) RETURN m", id="union-use"),
    pytest.param("TERMINATE TRANSACTIONS 'neo4j-transaction-1'", id="terminate"),
    pytest.param("GRANT ROLE admin TO bob", id="grant"),
    pytest.param("ALTER USER neo4j SET PASSWORD 'x'", id="alter"),
    pytest.param("CYPHER 5 MATCH (n) RETURN n", id="cypher-prefix"),
    pytest.param("MATCH (n) RETURN n; MATCH (m) RETURN m", id="two-statements"),
    pytest.param("", id="empty"),
    pytest.param("   ", id="blank"),
]


class TestValidateCypherReadOnly:
    """validate_cypher_read_only: allowlist of read clauses and procedures."""

    @pytest.mark.parametrize("cypher", READ_QUERIES)
    def test_allows_read_queries(self, cypher):
        validate_cypher_read_only(cypher)

    @pytest.mark.parametrize("cypher", BLOCKED_QUERIES)
    def test_rejects_non_read_queries(self, cypher):
        with pytest.raises(CypherValidationError):
            validate_cypher_read_only(cypher)

    @pytest.mark.parametrize(
        ("cypher", "offender"),
        [
            (
                "MATCH (n) CALL apoc.meta.data() YIELD label WITH 1 AS x "
                "CALL dbms.listConfig() YIELD name RETURN name",
                "dbms.listConfig",
            ),
            (
                "CALL db.labels() YIELD label CALL db.propertyKeys() YIELD propertyKey "
                "CALL db.createLabel('X') RETURN label",
                "db.createLabel",
            ),
        ],
    )
    def test_checks_every_call_not_just_the_first(self, cypher, offender):
        """Allowed procedures earlier in a statement do not vouch for later CALLs.

        Only the CALL allowlist can reject these statements (no forbidden clause or
        non-meta APOC namespace appears), so the error names the offending procedure.
        """
        with pytest.raises(CypherValidationError, match=f"CALL {offender} is not permitted"):
            validate_cypher_read_only(cypher)

    def test_scans_string_literals(self):
        """Regression: literals used to be stripped first, so this query passed."""
        with pytest.raises(CypherValidationError, match="DETACH"):
            validate_cypher_read_only(
                'CALL apoc.periodic.iterate("MATCH (n) RETURN n", "DETACH DELETE n", {})'
            )

    def test_rejects_overlong_statement(self):
        cypher = "MATCH (n) RETURN n" + " " * MAX_CYPHER_CHARS
        with pytest.raises(CypherValidationError, match="too long"):
            validate_cypher_read_only(cypher)

    def test_validation_error_is_a_value_error(self):
        """The /graph/query route maps ValueError to HTTP 400."""
        assert issubclass(CypherValidationError, ValueError)


QUERY = "MATCH (c:Concept) RETURN c.name LIMIT 5"


class TestNormalizeGeneratedCypher:
    """LLMs wrap Cypher in Markdown; langchain's extract_cypher keeps the language tag."""

    @pytest.mark.parametrize(
        "raw",
        [
            f"```cypher\n{QUERY}\n```",
            f"```Cypher\n{QUERY}\n```",
            f"```CYPHER \r\n{QUERY}\r\n```",
            f"```\n{QUERY}\n```",
            f"cypher\n{QUERY}\n",  # what extract_cypher returns for a tagged block
            f"Cypher\n{QUERY}",
            f"\n{QUERY}\n",  # what extract_cypher returns for an untagged block
            QUERY,
            f"  {QUERY}  ",
        ],
    )
    def test_strips_fences_and_a_bare_language_tag(self, raw):
        assert normalize_generated_cypher(raw) == QUERY
        validate_cypher_read_only(normalize_generated_cypher(raw))

    @pytest.mark.parametrize(
        "raw",
        [
            f"CYPHER runtime=parallel {QUERY}",
            f"cypher 5\n{QUERY}",
            f"```cypher\nCYPHER runtime=slotted {QUERY}\n```",
            f"cypher\ncypher\n{QUERY}",
        ],
    )
    def test_pre_parser_options_are_not_stripped_and_are_rejected(self, raw):
        """Only a bare tag line is removed; CYPHER <options> still reaches the validator."""
        with pytest.raises(CypherValidationError, match="read clause"):
            validate_cypher_read_only(normalize_generated_cypher(raw))

    def test_other_fence_languages_are_not_stripped(self):
        with pytest.raises(CypherValidationError):
            validate_cypher_read_only(normalize_generated_cypher(f"```sql\n{QUERY}\n```"))


@pytest.fixture
def graph_and_driver(make_neo4j_driver):
    """A ReadOnlyNeo4jGraph on a mocked driver returning one record."""
    driver = make_neo4j_driver([{"name": "Photosynthesis"}])
    with patch("neo4j.GraphDatabase.driver", return_value=driver):
        graph = ReadOnlyNeo4jGraph(
            url="bolt://neo4j.test:7687",
            username="neo4j",
            password="test-password",
            timeout=12.5,
            refresh_schema=False,
        )
    return graph, driver


class TestReadOnlyNeo4jGraph:
    """Every statement runs in a managed READ transaction."""

    def test_query_runs_in_read_transaction(self, graph_and_driver):
        graph, driver = graph_and_driver
        cypher = "MATCH (c:Concept) RETURN c.name AS name"

        rows = graph.query(cypher, {"limit": 5})

        assert rows == [{"name": "Photosynthesis"}]
        driver.session.assert_called_once_with(
            database="neo4j", default_access_mode=neo4j.READ_ACCESS
        )
        driver.mock_session.execute_read.assert_called_once()
        driver.mock_session.execute_write.assert_not_called()
        driver.mock_session.run.assert_not_called()
        driver.execute_query.assert_not_called()
        driver.mock_tx.run.assert_called_once_with(cypher, {"limit": 5})

    def test_transaction_has_timeout_and_row_cap(self, graph_and_driver):
        graph, driver = graph_and_driver

        graph.query("MATCH (c:Concept) RETURN c")

        work = driver.mock_session.execute_read.call_args.args[0]
        assert work.timeout == 12.5
        driver.mock_tx.run.return_value.fetch.assert_called_once_with(graph.max_rows)

    def test_rejected_query_never_reaches_neo4j(self, graph_and_driver):
        graph, driver = graph_and_driver

        with pytest.raises(CypherValidationError):
            graph.query("MATCH (n) DETACH DELETE n")

        driver.session.assert_not_called()

    def test_session_params_cannot_switch_to_write(self, graph_and_driver):
        """Neo4jGraph.query() takes session_params since langchain-neo4j 0.4; they are ignored."""
        graph, driver = graph_and_driver

        graph.query(
            "MATCH (c:Concept) RETURN c",
            session_params={"default_access_mode": neo4j.WRITE_ACCESS, "database": "system"},
        )

        driver.session.assert_called_once_with(
            database="neo4j", default_access_mode=neo4j.READ_ACCESS
        )
        driver.mock_session.execute_read.assert_called_once()
        driver.mock_session.run.assert_not_called()
        driver.execute_query.assert_not_called()

    def test_upstream_schema_refresh_bypasses_query(self, make_neo4j_driver):
        """Why refresh_schema is overridden: upstream calls driver.execute_query directly.

        langchain-neo4j >= 0.4 hands the raw driver to neo4j-graphrag's
        get_structured_schema, which uses execute_query (WRITE routing by default) and
        never goes through query(). If this starts failing, upstream changed and the
        override in ReadOnlyNeo4jGraph should be re-checked.
        """
        driver = make_neo4j_driver([])
        driver.execute_query.return_value.records = []
        with patch("neo4j.GraphDatabase.driver", return_value=driver):
            graph = ReadOnlyNeo4jGraph(
                url="bolt://neo4j.test:7687",
                username="neo4j",
                password="test-password",
                refresh_schema=False,
            )

        with patch.object(ReadOnlyNeo4jGraph, "query") as query:
            Neo4jGraph.refresh_schema(graph)

        query.assert_not_called()
        assert driver.execute_query.call_count >= 3
        for call in driver.execute_query.call_args_list:
            assert call.kwargs.get("routing_", neo4j.RoutingControl.WRITE) is not (
                neo4j.RoutingControl.READ
            )

    def test_schema_refresh_is_not_validated_but_still_read_only(self, make_neo4j_driver):
        driver = make_neo4j_driver([])
        node_props = MagicMock(name="node_props_result")
        node_props.__iter__.side_effect = lambda: iter(
            [
                MagicMock(
                    data=MagicMock(return_value={"output": {"label": "Concept", "properties": []}})
                )
            ]
        )
        empty = MagicMock(name="empty_result")
        empty.__iter__.side_effect = lambda: iter([])

        def run(cypher, params):
            is_node_props = (
                "elementType = 'node'" in cypher and "NOT type = 'RELATIONSHIP'" in cypher
            )
            return node_props if is_node_props else empty

        driver.mock_tx.run.side_effect = run
        with patch("neo4j.GraphDatabase.driver", return_value=driver):
            graph = ReadOnlyNeo4jGraph(
                url="bolt://neo4j.test:7687",
                username="neo4j",
                password="test-password",
                timeout=7.0,
                refresh_schema=False,
            )

        graph.refresh_schema()

        executed = [call.args[0] for call in driver.mock_tx.run.call_args_list]
        # neo4j-graphrag's introspection ran, including statements the validator rejects
        assert "SHOW CONSTRAINTS" in executed
        assert any("apoc.meta.data(" in cypher for cypher in executed)
        driver.execute_query.assert_not_called()
        driver.mock_session.run.assert_not_called()
        driver.mock_session.execute_write.assert_not_called()
        assert driver.mock_session.execute_read.call_count == len(executed)
        for call in driver.session.call_args_list:
            assert call.kwargs == {"database": "neo4j", "default_access_mode": neo4j.READ_ACCESS}
        for call in driver.mock_session.execute_read.call_args_list:
            assert call.args[0].timeout == 7.0
        assert "Concept" in graph.structured_schema["node_props"]
        assert "Concept" in graph.schema
        # introspection statements are still rejected when sent through query()
        with pytest.raises(CypherValidationError):
            graph.query("SHOW CONSTRAINTS")


class TestCypherQAService:
    """CypherQAService with the real GraphCypherQAChain."""

    def test_real_chain_builds_with_dangerous_requests_acknowledged(self, make_cypher_qa_service):
        """langchain-neo4j refuses to build the chain without allow_dangerous_requests."""
        service, _ = make_cypher_qa_service("MATCH (c:Concept) RETURN c.name AS name")

        chain = service.chain

        assert isinstance(chain, GraphCypherQAChain)
        assert chain.allow_dangerous_requests is True
        assert chain.graph is service.graph

    def test_query_executes_generated_cypher_read_only(self, make_cypher_qa_service):
        cypher = "MATCH (c:Concept) RETURN c.name AS name LIMIT 5"
        service, driver = make_cypher_qa_service(
            cypher, "Photosynthesis is a concept.", records=[{"name": "Photosynthesis"}]
        )

        result = service.query("Which concepts exist?")

        assert result == {
            "question": "Which concepts exist?",
            "cypher": cypher,
            "result": "Photosynthesis is a concept.",
            "answer": "Photosynthesis is a concept.",
        }
        driver.session.assert_called_once_with(
            database="neo4j", default_access_mode=neo4j.READ_ACCESS
        )
        driver.mock_tx.run.assert_called_once_with(cypher, {})

    @pytest.mark.parametrize(
        "generated",
        [f"```cypher\n{QUERY}\n```", f"```Cypher\n{QUERY}\n```", f"```\n{QUERY}\n```", QUERY],
        ids=["cypher-fence", "Cypher-fence", "untagged-fence", "raw"],
    )
    def test_fenced_llm_output_runs_normalized(self, make_cypher_qa_service, generated):
        """A fenced answer from the real chain executes (it used to be rejected with a 400)."""
        service, driver = make_cypher_qa_service(generated, "Five concepts.", records=[{"n": 1}])

        result = service.query("Which concepts exist?")

        driver.mock_tx.run.assert_called_once_with(QUERY, {})
        assert result["cypher"] == QUERY
        assert result["answer"] == "Five concepts."

    @pytest.mark.parametrize(
        "generated",
        [
            "MATCH (n) DETACH DELETE n",
            'CALL apoc.periodic.iterate("MATCH (n) RETURN n", "DETACH DELETE n", {})',
            "CALL apoc.schema.assert({}, {}, true)",
        ],
    )
    def test_generated_write_raises_validation_error(self, make_cypher_qa_service, generated):
        """Blocked Cypher propagates (it used to be swallowed into an HTTP 200)."""
        service, driver = make_cypher_qa_service(generated)

        with pytest.raises(CypherValidationError):
            service.query("Tidy up the graph for me")

        driver.session.assert_not_called()

    @pytest.mark.parametrize(
        "error",
        [
            neo4j.exceptions.ServiceUnavailable("down"),
            neo4j.exceptions.SessionExpired("gone"),
            neo4j.exceptions.AuthError("rotated"),
        ],
        ids=["service-unavailable", "session-expired", "auth-error"],
    )
    def test_neo4j_availability_errors_become_neo4j_connection_error(
        self, make_cypher_qa_service, error
    ):
        service, driver = make_cypher_qa_service("MATCH (c:Concept) RETURN c")
        driver.mock_session.execute_read.side_effect = error

        with pytest.raises(Neo4jConnectionError):
            service.query("Which concepts exist?")

    def test_invalid_generated_cypher_is_a_generated_cypher_error(
        self, make_cypher_qa_service, captured_logs
    ):
        """Neo4j rejecting the model's Cypher is invalid LLM output (502), not a 500."""
        service, driver = make_cypher_qa_service("MATCH (c:Concept RETURN c")
        syntax_error = neo4j.exceptions.CypherSyntaxError._hydrate_neo4j(
            code="Neo.ClientError.Statement.SyntaxError", message="Invalid input 'RETURN'"
        )
        driver.mock_session.execute_read.side_effect = syntax_error

        with pytest.raises(GeneratedCypherError) as excinfo:
            service.query("Which concepts exist?")

        assert isinstance(excinfo.value, LLMGenerationError)
        assert not isinstance(excinfo.value, ValueError)
        record = next(m.record for m in captured_logs if "invalid query" in m)
        assert record["level"].name == "WARNING"
        assert record["exception"] is None

    def test_write_refused_by_neo4j_is_a_validation_error(self, make_cypher_qa_service):
        """A write that reached Neo4j fails the READ transaction; that is still a 400."""
        service, driver = make_cypher_qa_service("MATCH (c:Concept) RETURN c")
        access_mode = neo4j.exceptions.ClientError._hydrate_neo4j(
            code="Neo.ClientError.Statement.AccessMode",
            message="Writing in read access mode not allowed.",
        )
        driver.mock_session.execute_read.side_effect = access_mode

        with pytest.raises(CypherValidationError):
            service.query("Which concepts exist?")

    def test_value_error_while_building_the_chain_is_not_a_validation_error(self):
        """E.g. remote LLM mode without OPENROUTER_API_KEY: a 5xx, never a 400."""
        service = CypherQAService()
        service._graph = MagicMock()
        with (
            patch.object(
                CypherQAService,
                "chain",
                new_callable=PropertyMock,
                side_effect=ValueError("no key"),
            ),
            pytest.raises(LLMGenerationError),
        ):
            service.query("Which concepts exist?")

    def test_other_value_errors_are_not_reported_as_validation_errors(self):
        """langchain reports LLM failures as ValueError; they must not become a 400."""
        service = CypherQAService()
        service._chain = MagicMock()
        service._chain.invoke.side_effect = ValueError("Ollama call failed with status code 500")

        with pytest.raises(LLMGenerationError) as excinfo:
            service.query("Which concepts exist?")

        assert not isinstance(excinfo.value, ValueError)

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (ConnectionError("Failed to connect to Ollama"), LLMConnectionError),
            (
                openai.APIConnectionError(request=httpx.Request("POST", "https://llm.test")),
                LLMConnectionError,
            ),
            (ollama.ResponseError("model 'llama3' not found", 404), LLMGenerationError),
            (
                openai.APIStatusError(
                    "unauthorized",
                    response=httpx.Response(401, request=httpx.Request("POST", "https://llm.test")),
                    body=None,
                ),
                LLMGenerationError,
            ),
        ],
        ids=["ollama-down", "openrouter-down", "ollama-http-error", "openrouter-http-error"],
    )
    def test_llm_client_errors_map_to_llm_errors(self, error, expected):
        """langchain-ollama/-openai raise their clients' errors, not ValueError (503, not 500)."""
        service = CypherQAService()
        service._chain = MagicMock()
        service._chain.invoke.side_effect = error

        with pytest.raises(expected):
            service.query("Which concepts exist?")

    @pytest.mark.parametrize(
        ("status", "setting"),
        [
            (401, "OPENROUTER_API_KEY"),
            (402, "OPENROUTER_API_KEY"),
            (403, "OPENROUTER_API_KEY"),
            (404, "OPENROUTER_MODEL"),
        ],
    )
    @pytest.mark.parametrize("preview", [False, True], ids=["query", "preview"])
    def test_provider_rejection_is_a_configuration_error(
        self, monkeypatch, captured_logs, status, setting, preview
    ):
        """#353: a hosted provider's 401/402/403/404 names the setting to fix."""
        from backend.app.core.settings import settings

        monkeypatch.setattr(settings, "openrouter_base_url", "https://llm.example.test/v1")
        error = openai.APIStatusError(
            "Incorrect API key provided: sk-provider-echo",
            response=httpx.Response(status, request=httpx.Request("POST", "https://llm.test")),
            body=None,
        )
        service = CypherQAService()
        service._graph = MagicMock(schema="")
        service._llm = MagicMock()
        service._llm.invoke.side_effect = error
        service._chain = MagicMock()
        service._chain.invoke.side_effect = error

        with pytest.raises(LLMProviderRejectedError) as excinfo:
            if preview:
                service.generate_cypher_only("Which concepts exist?")
            else:
                service.query("Which concepts exist?")

        assert (excinfo.value.status, excinfo.value.host) == (status, "llm.example.test")
        assert setting in str(excinfo.value)
        assert "sk-provider-echo" not in str(excinfo.value)
        record = next(m.record for m in captured_logs if "rejected the configured" in m)
        assert record["level"].name == "ERROR"
        assert "llm.example.test" in record["message"]

    @pytest.mark.parametrize(
        ("status", "body", "reason", "message"),
        [
            (
                400,
                {"message": "example/no-such-model is not a valid model ID", "code": 400},
                "model",
                "The LLM provider does not know the configured model (HTTP 400); check "
                "OPENROUTER_MODEL and OPENROUTER_BASE_URL",
            ),
            (
                403,
                {
                    "code": 403,
                    "message": "example/model requires moderation",
                    "metadata": {"reasons": ["violence"], "flagged_input": "sk-provider-echo"},
                },
                "request",
                "The LLM provider's moderation refused this request (HTTP 403)",
            ),
        ],
        ids=["openrouter-unknown-model", "moderation"],
    )
    @pytest.mark.parametrize("preview", [False, True], ids=["query", "preview"])
    def test_openrouter_reply_bodies_are_read(self, status, body, reason, message, preview):
        """Review of #353: OpenRouter answers an unknown model ID with 400 and a flagged
        question with 403. The openai client hands over the reply's ``error`` object as
        ``body``.
        """
        response = httpx.Response(status, request=httpx.Request("POST", "https://llm.test"))
        error_class = openai.BadRequestError if status == 400 else openai.PermissionDeniedError
        error = error_class(f"Error code: {status} - {body}", response=response, body=body)
        service = CypherQAService()
        service._graph = MagicMock(schema="")
        service._llm = MagicMock()
        service._llm.invoke.side_effect = error
        service._chain = MagicMock()
        service._chain.invoke.side_effect = error

        with pytest.raises(LLMProviderRejectedError) as excinfo:
            if preview:
                service.generate_cypher_only("Which concepts exist?")
            else:
                service.query("Which concepts exist?")

        assert (excinfo.value.status, excinfo.value.reason) == (status, reason)
        assert str(excinfo.value) == message

    @pytest.mark.parametrize("status", [400, 429, 500])
    def test_other_provider_statuses_are_not_rejections(self, status):
        error = openai.APIStatusError(
            "busy",
            response=httpx.Response(status, request=httpx.Request("POST", "https://llm.test")),
            body=None,
        )
        service = CypherQAService()
        service._chain = MagicMock()
        service._chain.invoke.side_effect = error

        with pytest.raises(LLMGenerationError) as excinfo:
            service.query("Which concepts exist?")

        assert not isinstance(excinfo.value, LLMProviderRejectedError)

    def test_graph_connection_failure_is_not_a_value_error(self):
        driver = MagicMock()
        driver.verify_connectivity.side_effect = neo4j.exceptions.ServiceUnavailable("down")
        service = CypherQAService(
            neo4j_uri="bolt://neo4j.test:7687", neo4j_user="neo4j", neo4j_password="pw"
        )

        with (
            patch("neo4j.GraphDatabase.driver", return_value=driver),
            pytest.raises(Neo4jConnectionError),
        ):
            _ = service.graph

        assert not issubclass(Neo4jConnectionError, ValueError)

    def test_execute_cypher_validates_before_running_anything(self, make_cypher_qa_service):
        service, driver = make_cypher_qa_service()

        with pytest.raises(CypherValidationError):
            service.execute_cypher("MATCH (n) DETACH DELETE n")

        driver.session.assert_not_called()

    def test_close_closes_the_driver(self, make_cypher_qa_service):
        service, driver = make_cypher_qa_service()

        service.close()

        driver.close.assert_called_once()
        assert service._graph is None


class TestLLMSelection:
    """LLM_MODE picks the chat model; building one makes no network call."""

    def test_local_mode_uses_chat_ollama(self, monkeypatch):
        from backend.app.core.settings import settings

        monkeypatch.setattr(settings, "llm_mode", "local")
        monkeypatch.setattr(settings, "llm_ollama_host", "http://ollama.test:11434")
        monkeypatch.setattr(settings, "llm_local_model", "llama3.1:8b")

        llm = CypherQAService().llm

        assert isinstance(llm, ChatOllama)
        assert llm.base_url == "http://ollama.test:11434"
        assert llm.model == "llama3.1:8b"
        assert llm.temperature == 0.0

    @pytest.mark.parametrize("mode", ["remote", "hybrid"])
    def test_other_modes_use_openrouter(self, monkeypatch, mode):
        from backend.app.core.settings import settings

        monkeypatch.setattr(settings, "llm_mode", mode)
        monkeypatch.setattr(settings, "openrouter_base_url", "https://openrouter.test/api/v1")
        monkeypatch.setattr(settings, "openrouter_api_key", "sk-or-test")
        monkeypatch.setattr(settings, "openrouter_model", "mistralai/mixtral-8x7b-instruct")

        llm = CypherQAService().llm

        assert isinstance(llm, ChatOpenAI)
        assert llm.openai_api_base == "https://openrouter.test/api/v1"
        assert llm.model_name == "mistralai/mixtral-8x7b-instruct"
        assert llm.openai_api_key is not None
        assert llm.openai_api_key.get_secret_value() == "sk-or-test"
        assert llm.temperature == 0.0

    @pytest.mark.parametrize("mode", ["remote", "hybrid"])
    @pytest.mark.parametrize(
        ("setting", "message"),
        [
            ("openrouter_api_key", "OPENROUTER_API_KEY is not set"),
            ("openrouter_model", "OPENROUTER_MODEL is not set"),
        ],
    )
    def test_a_missing_key_or_model_is_named_before_any_request(
        self, monkeypatch, mode, setting, message
    ):
        """Review of #353: ChatOpenAI sent an empty key; only the provider's 401 named it."""
        from backend.app.core.settings import settings

        monkeypatch.setattr(settings, "llm_mode", mode)
        monkeypatch.setattr(settings, "openrouter_api_key", "sk-or-test")
        monkeypatch.setattr(settings, setting, "")
        service = CypherQAService()
        service._graph = MagicMock(schema="")

        with pytest.raises(LLMNotConfiguredError, match=f"^{message}$"):
            _ = service.llm
        with pytest.raises(LLMNotConfiguredError, match=f"^{message}$"):
            service.generate_cypher_only("Which concepts exist?")  # not None
        assert service._llm is None

    def test_remote_temperature_can_be_left_out(self, monkeypatch):
        # OPENROUTER_SEND_TEMPERATURE=false: langchain-openai omits a None temperature
        from backend.app.core.settings import settings

        monkeypatch.setattr(settings, "llm_mode", "remote")
        monkeypatch.setattr(settings, "openrouter_api_key", "sk-ant-test")
        monkeypatch.setattr(settings, "openrouter_send_temperature", False)

        llm = CypherQAService().llm

        assert isinstance(llm, ChatOpenAI)
        assert llm.temperature is None
        assert "temperature" not in llm._default_params


class TestLoggingUntrustedText:
    """Errors and Cypher often contain braces (JSON bodies, map literals).

    Logging them must neither raise (loguru formats the message when it gets extra
    arguments, so braces interpolated into the format string raised KeyError) nor drop
    the traceback.
    """

    ERROR_TEXT = 'Ollama call failed with status code 500. Details: {"code": "x"}'

    def test_chain_error_with_braces_is_logged_with_traceback(self, captured_logs):
        service = CypherQAService()
        service._chain = MagicMock()
        service._chain.invoke.side_effect = ValueError(self.ERROR_TEXT)

        with pytest.raises(LLMGenerationError):
            service.query("Which concepts exist?")

        record = next(m.record for m in captured_logs if "CypherQA chain failed" in m)
        assert '{"code": "x"}' in record["message"]
        assert record["exception"] is not None

    def test_preview_error_with_braces_is_logged_with_traceback(self, captured_logs):
        service = CypherQAService()
        service._graph = MagicMock(schema="")
        service._llm = MagicMock()
        service._llm.invoke.side_effect = RuntimeError(self.ERROR_TEXT)

        assert service.generate_cypher_only("Which concepts exist?") is None

        record = next(m.record for m in captured_logs if "Cypher generation error" in m)
        assert '{"code": "x"}' in record["message"]
        assert record["exception"] is not None

    def test_rejected_cypher_with_map_literal_is_logged(self, graph_and_driver, captured_logs):
        graph, _ = graph_and_driver

        with pytest.raises(CypherValidationError):
            graph.query('MATCH (c:Concept {name: "x"}) DETACH DELETE c')

        assert any('{name: "x"}' in message for message in captured_logs)

    def test_question_with_braces_is_logged(self, make_cypher_qa_service, captured_logs):
        service, _ = make_cypher_qa_service("MATCH (c:Concept) RETURN c.name AS name", "ok")

        service.query('Which concepts match {"code": "x"}?')

        assert any('{"code": "x"}' in message for message in captured_logs)
