"""Binary similarity computation service.

Provides batch pairwise similarity computation across multiple binaries
in memory.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, cast

from loguru import logger

from app.services.code_reuse_detector import FunctionDict, mean_similarity
from app.utils.common import binary_function_to_dict


def _best_match_with_count(
    tokens_a: list[str],
    candidates: list[dict[str, Any]],
    compute_similarity: Callable[[list[str], list[str]], float],
    comparisons: int,
) -> tuple[float, int]:
    """Find the best-matching candidate for a source token list.

    Args:
        tokens_a: Filtered tokens from the source function.
        candidates: Candidate target function dicts.
        compute_similarity: Similarity scoring function.
        comparisons: Running count of comparisons (pairs with non-empty token lists).

    Returns:
        Tuple of (best_score, updated comparison count).

    """
    best_score = 0.0
    for func_b in candidates:
        tokens_b = func_b.get("tokenList", [])
        if not tokens_b:
            continue
        comparisons += 1
        score = compute_similarity(tokens_a, tokens_b)
        if score > best_score:
            best_score = score
    return best_score, comparisons


@dataclass
class SimilarityMatrixEntry:
    """Single entry in a similarity matrix.

    Attributes:
        binary_a_id: First binary in the pair.
        binary_b_id: Second binary in the pair.
        overall_similarity: Average similarity score across matched functions.
        matched_function_count: Number of function pairs above threshold.
        total_function_comparisons: Total function pairs compared.

    """

    binary_a_id: int
    binary_b_id: int
    overall_similarity: float
    matched_function_count: int
    total_function_comparisons: int


@dataclass
class BinaryFunctionEmbeddings:
    """Pre-computed filtered function data for a single binary.

    Attributes:
        binary_id: Database id of the binary.
        binary_name: Human-readable name of the binary.
        filtered_functions: List of filtered function dicts with token lists.

    """

    binary_id: int
    binary_name: str
    filtered_functions: list[dict[str, Any]] = field(default_factory=lambda: list[dict[str, Any]]())


class BinarySimilarityService:
    """Service for computing and managing binary similarity data.

    Uses the existing compute_similarity() method from code_reuse_detector
    with in-memory tokenization and filtering via the pipeline framework.
    """

    @staticmethod
    async def _prepare_binary_functions(
        binary_id: int,
    ) -> BinaryFunctionEmbeddings | None:
        """Load, tokenize, and filter functions for a single binary.

        Args:
            binary_id: Database id of the binary.

        Returns:
            BinaryFunctionEmbeddings with filtered functions, or None if the
            binary has no functions or tokenization/filtering fails.

        """
        from app.database.binary_repository import BinaryRepository
        from app.processing.pipeline import PipelineContext
        from app.services.code_reuse_detector import tokenize_and_filter

        raw_functions = await BinaryRepository.get_functions(binary_id=binary_id)
        if not raw_functions:
            logger.warning("No functions found for binary {}", binary_id)
            return None

        binary_name = await BinaryRepository.get_name(binary_id=binary_id)

        # Build function dicts from raw BinaryFunction records
        function_dicts: list[FunctionDict] = [cast(FunctionDict, binary_function_to_dict(bf)) for bf in raw_functions]

        # Run tokenize and filter pipeline steps in-memory
        context = PipelineContext(
            uuid=f"similarity_prep_{binary_id}",
            binary_path="",
            pipeline_type="similarity",
            metadata={"binary_id": binary_id},
        )
        context.set("functions", function_dicts)

        filtered_functions = await tokenize_and_filter(
            context,
            "Tokenization failed for binary {}: {}",
            "Filtering failed for binary {}: {}",
            binary_id,
        )
        if filtered_functions is None:
            return None
        return BinaryFunctionEmbeddings(
            binary_id=binary_id,
            binary_name=binary_name or f"binary_{binary_id}",
            filtered_functions=filtered_functions,
        )

    @staticmethod
    async def compute_similarity_matrix(
        binary_ids: list[int],
        match_threshold: float = 0.7,
    ) -> list[SimilarityMatrixEntry]:
        """Compute pairwise similarity for a set of binaries.

        Prepares all binaries upfront (tokenize + filter), then computes
        the full pairwise similarity matrix using the existing
        compute_similarity() from code_reuse_detector.

        Args:
            binary_ids: List of binary IDs to compare.
            match_threshold: Minimum similarity score to count a match.

        Returns:
            List of SimilarityMatrixEntry for all unique pairs.

        """
        from app.services.code_reuse_detector import compute_similarity

        if len(binary_ids) < 2:
            logger.warning("At least 2 binary IDs required for similarity computation")
            return []

        # Prepare all binaries upfront
        embeddings_map: dict[int, BinaryFunctionEmbeddings] = {}
        for bid in binary_ids:
            result = await BinarySimilarityService._prepare_binary_functions(bid)
            if result is not None:
                embeddings_map[bid] = result

        if len(embeddings_map) < 2:
            logger.warning("Fewer than 2 valid binaries available for comparison")
            return []

        # Compute pairwise similarity
        entries: list[SimilarityMatrixEntry] = []
        valid_ids = list(embeddings_map.keys())

        for id_a, id_b in combinations(valid_ids, 2):
            emb_a = embeddings_map[id_a]
            emb_b = embeddings_map[id_b]

            matched_count = 0
            total_comparisons = 0
            similarity_scores: list[float] = []

            for func_a in emb_a.filtered_functions:
                tokens_a = func_a.get("tokenList", [])
                if not tokens_a:
                    continue

                best_score, total_comparisons = _best_match_with_count(
                    tokens_a, emb_b.filtered_functions, compute_similarity, total_comparisons
                )

                if best_score >= match_threshold:
                    matched_count += 1
                    similarity_scores.append(best_score)

            overall = mean_similarity(similarity_scores)

            entries.append(
                SimilarityMatrixEntry(
                    binary_a_id=id_a,
                    binary_b_id=id_b,
                    overall_similarity=overall,
                    matched_function_count=matched_count,
                    total_function_comparisons=total_comparisons,
                ),
            )

        logger.info(
            "Similarity matrix computed: {} pairs from {} binaries",
            len(entries),
            len(valid_ids),
        )
        return entries
