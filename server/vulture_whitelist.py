"""Vulture dead-code whitelist for framework-invoked and test-exercised symbols.

Vulture parses this file statically so legitimate symbols are not reported as
unused at ``min_confidence = 60``. The module is also safe to import with zero
side effects.
"""


class _Whitelist:
    def __getattr__(self, _name: str) -> None:
        return None


_ref = _Whitelist()

_ = (
    # FastAPI route handlers (registered via @router.* / @app.* decorators)
    _ref.warm_ml,
    _ref.analyze_anchor_image,
    _ref.fetch_initial,
    _ref.search_keyword,  # also SearchQueryDTO.search_keyword
    _ref.rerank_pool,
    _ref.rerank_batch,
    _ref.fetch_more,
    _ref.trait_profile,
    _ref.undo_feedback,
    _ref.last_feedback,
    _ref.serve_frontend,
    _ref.serve_manifest,
    # Pydantic response schemas & fields serialized into OpenAPI / JSON responses
    _ref.FetchInitialResponse,
    _ref.archetype,
    _ref.classified_tags,
    _ref.colour_archetype,
    _ref.colour_classified_tags,
    _ref.category_archetype,
    _ref.analysis,
    _ref.count,
    _ref.anchor,
    # Dataclass DTO fields populated from DB rows
    _ref.created_at,
    _ref.last_seen_at,
    _ref.revoked_at,
    # Third-party library attributes configured via attribute assignment
    _ref.row_factory,  # sqlite3.Connection
    _ref.graph_optimization_level,  # onnxruntime.SessionOptions
    _ref.inter_op_num_threads,  # onnxruntime.SessionOptions
    _ref.intra_op_num_threads,  # onnxruntime.SessionOptions
    # Public / compatibility repository helpers covered by unit tests
    _ref.insert_rerank_feedback,
    _ref.get_feedback_for_upload,
    _ref.delete_last_feedback_for_upload,
    _ref.get_last_feedback_for_upload,
    _ref.revoke_session,
    _ref.get_results_by_upload_id,
)
