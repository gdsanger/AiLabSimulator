"""Optionale Bedeutungssuche in den Zetteln über ein Embedding-Modell in Ollama."""

import logging

from django.conf import settings

logger = logging.getLogger(__name__)


def embed(text):
    if not settings.OLLAMA_EMBED_MODEL:
        return None
    from .providers import ProviderError, ollama_request

    try:
        reply = ollama_request("/api/embed", {"model": settings.OLLAMA_EMBED_MODEL, "input": text}, timeout=60)
        return reply["embeddings"][0]
    except (ProviderError, KeyError, IndexError) as error:
        logger.warning("Embedding nicht möglich, es wird nach Wörtern gesucht: %s", error)
        return None
