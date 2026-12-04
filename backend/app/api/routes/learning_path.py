"""
Learning path and prerequisite chain endpoints.
"""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query
from loguru import logger
from pydantic import BaseModel

from backend.app.api.validators import ConceptStr, SubjectParam, error_responses
from backend.app.core.exceptions import Neo4jConnectionError

router = APIRouter(tags=["Learning Paths"])

MAX_TRAVERSAL_DEPTH = 10

ConceptPath = Annotated[ConceptStr, Path(description="Concept name")]
DepthQuery = Annotated[
    int,
    Query(
        ge=1,
        le=MAX_TRAVERSAL_DEPTH,
        description=f"Maximum depth to traverse (1-{MAX_TRAVERSAL_DEPTH})",
    ),
]


class ConceptNode(BaseModel):
    """A concept in the learning path."""

    id: str
    name: str
    importance: float
    chapter: str | None = None
    depth: int  # Longest PREREQ distance to the target, within max_depth


class LearningPathResponse(BaseModel):
    """Response for learning path query."""

    target_concept: str
    prerequisites: list[ConceptNode]
    total_concepts: int


class PrerequisiteResponse(BaseModel):
    """Response for prerequisite query."""

    concept: str
    prerequisites: list[dict]
    depth: int


def _deepest_per_concept(rows: list[Any], depth_key: str) -> list[Any]:
    """Keep one row per concept name: the one at its longest distance.

    The queries already group per concept. This keeps the response right if a row
    repeats. The rows keep the query's order.
    """
    deepest: dict[str, int] = {}
    for index, row in enumerate(rows):
        kept = deepest.get(row["name"])
        if kept is None or row[depth_key] > rows[kept][depth_key]:
            deepest[row["name"]] = index
    return [rows[index] for index in sorted(deepest.values())]


@router.get(
    "/learning-path/{concept_name}",
    response_model=LearningPathResponse,
    responses=error_responses(404, 503),
)
async def get_learning_path(
    concept_name: ConceptPath,
    subject: SubjectParam,
    max_depth: DepthQuery = 3,
):
    """
    Get the prerequisite chain for a concept.

    Returns each prerequisite once, furthest from the target first (its longest
    distance within max_depth). The target is not listed.

    Args:
        concept_name: Name of the target concept
        max_depth: Maximum depth to traverse (1-10, default 3)
        subject: Subject ID (e.g., 'us_history', 'biology'). Defaults to the default subject.
    """
    try:
        from backend.app.kg.neo4j_adapter import get_neo4j_adapter

        adapter = get_neo4j_adapter(subject)
        concept_label = adapter._get_label("Concept")

        with adapter._get_session() as session:
            # Variable-length paths bounded by the validated depth (Cypher cannot
            # parameterize the bound, so the integer is interpolated).
            # One row per concept, at its longest distance within the depth limit (#351)
            result = session.run(
                f"""
                MATCH path = (prereq:{concept_label})-[:PREREQ*1..{max_depth:d}]->(target:{concept_label} {{name: $name}})
                WITH prereq, max(length(path)) as depth
                RETURN
                    elementId(prereq) as id,
                    prereq.name as name,
                    coalesce(prereq.importance_score, 0.5) as importance,
                    prereq.chapter as chapter,
                    depth
                ORDER BY depth DESC, importance DESC
                """,
                name=concept_name,
            )

            prerequisites = [
                ConceptNode(
                    id=record["id"],
                    name=record["name"],
                    importance=float(record["importance"]),
                    chapter=record["chapter"],
                    depth=record["depth"],
                )
                for record in _deepest_per_concept(list(result), "depth")
            ]

        return LearningPathResponse(
            target_concept=concept_name,
            prerequisites=prerequisites,
            total_concepts=len(prerequisites) + 1,  # +1 for target
        )

    except Neo4jConnectionError as e:
        logger.exception("Neo4j connection failed: {}", e)
        raise HTTPException(status_code=503, detail="Database connection failed") from e
    except Exception as e:
        logger.exception("Error getting learning path: {}", e)
        raise HTTPException(status_code=500, detail="An internal error occurred") from e


@router.get(
    "/concepts/{concept_name}/prerequisites",
    response_model=PrerequisiteResponse,
    responses=error_responses(404),
)
async def get_prerequisites(
    concept_name: ConceptPath,
    subject: SubjectParam,
    depth: DepthQuery = 2,
):
    """
    Get prerequisites for a concept up to N levels deep.

    Each prerequisite is listed once. Its level is the longest PREREQ distance to the
    concept within the depth limit, so level 1 means a direct prerequisite with no
    longer chain.

    Each prerequisite has a ``provenance_source``: the source recorded on its direct
    PREREQ edge to the concept. It is "glossary" or "cue_phrase" from the build,
    "curated" for an edge the domain overlay merged (#211), or null when the build
    recorded none. The source follows the direct edge whatever the level, so a direct
    prerequisite that a longer chain puts at level 2 or more keeps its edge's source.
    A prerequisite that reaches the concept only over longer chains has a null source:
    no single edge stands for it.

    Args:
        concept_name: Name of the concept
        depth: Maximum depth to traverse (1-10, default 2)
        subject: Subject ID (e.g., 'us_history', 'biology'). Defaults to the default subject.
    """
    try:
        from backend.app.kg.neo4j_adapter import get_neo4j_adapter

        adapter = get_neo4j_adapter(subject)
        concept_label = adapter._get_label("Concept")

        with adapter._get_session() as session:
            # Get direct and indirect prerequisites.
            # One row per concept, at its longest distance within the depth limit (#351).
            # The source is collected from the one-edge paths inside that grouping, so it
            # is the direct edge's at any level and adds no rows (#211)
            result = session.run(
                f"""
                MATCH (target:{concept_label} {{name: $name}})
                OPTIONAL MATCH path = (prereq:{concept_label})-[:PREREQ*1..{depth:d}]->(target)
                WITH prereq, max(length(path)) as level,
                     head(collect(CASE WHEN length(path) = 1
                                       THEN relationships(path)[0].provenance_source
                                  END)) as provenance_source
                WHERE prereq IS NOT NULL
                RETURN
                    prereq.name as name,
                    coalesce(prereq.importance_score, 0.5) as importance,
                    prereq.chapter as chapter,
                    level,
                    provenance_source
                ORDER BY level ASC, importance DESC
                """,
                name=concept_name,
            )

            prerequisites = [
                {
                    "name": record["name"],
                    "importance": float(record["importance"]),
                    "chapter": record["chapter"],
                    "level": record["level"],
                    "provenance_source": record.get("provenance_source"),
                }
                for record in _deepest_per_concept(list(result), "level")
            ]

        return PrerequisiteResponse(
            concept=concept_name,
            prerequisites=prerequisites,
            depth=depth,
        )

    except Exception as e:
        logger.exception("Error getting prerequisites: {}", e)
        raise HTTPException(status_code=500, detail="An internal error occurred") from e


@router.get("/concepts/{concept_name}/dependents", responses=error_responses(404))
async def get_dependents(
    concept_name: ConceptPath,
    subject: SubjectParam,
    depth: DepthQuery = 2,
):
    """
    Get concepts that depend on this concept (reverse prerequisites).

    Each dependent is listed once. Its level is the longest PREREQ distance from the
    concept within the depth limit, so level 1 means a direct dependent with no longer
    chain.

    Args:
        concept_name: Name of the concept
        depth: Maximum depth to traverse (1-10, default 2)
        subject: Subject ID (e.g., 'us_history', 'biology'). Defaults to the default subject.
    """
    try:
        from backend.app.kg.neo4j_adapter import get_neo4j_adapter

        adapter = get_neo4j_adapter(subject)
        concept_label = adapter._get_label("Concept")

        with adapter._get_session() as session:
            # Get concepts that have this as a prerequisite.
            # One row per concept, at its longest distance within the depth limit (#351)
            result = session.run(
                f"""
                MATCH (source:{concept_label} {{name: $name}})
                OPTIONAL MATCH path = (source)-[:PREREQ*1..{depth:d}]->(dependent:{concept_label})
                WITH dependent, max(length(path)) as level
                WHERE dependent IS NOT NULL
                RETURN
                    dependent.name as name,
                    coalesce(dependent.importance_score, 0.5) as importance,
                    dependent.chapter as chapter,
                    level
                ORDER BY level ASC, importance DESC
                """,
                name=concept_name,
            )

            dependents = [
                {
                    "name": record["name"],
                    "importance": float(record["importance"]),
                    "chapter": record["chapter"],
                    "level": record["level"],
                }
                for record in _deepest_per_concept(list(result), "level")
            ]

        return {
            "concept": concept_name,
            "dependents": dependents,
            "depth": depth,
        }

    except Exception as e:
        logger.exception("Error getting dependents: {}", e)
        raise HTTPException(status_code=500, detail="An internal error occurred") from e
