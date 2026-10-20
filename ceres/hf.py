"""Hugging Face dataset revision resolution (works offline when the dataset is already cached)."""
from __future__ import annotations


def resolve_dataset_revision(repo_id: str, revision: str | None = None) -> str | None:
    if revision:
        return revision
    try:
        from huggingface_hub import dataset_info
        return dataset_info(repo_id).sha
    except Exception as e:
        name = type(e).__name__
        if name in ("OfflineModeIsEnabled", "LocalEntryNotFoundError") or "offline" in str(e).lower():
            return None
        raise
