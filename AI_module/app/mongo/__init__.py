"""MongoDB Atlas migration layer (Motor + Beanie) for the AI Engine module.

Scaffolding only — not wired into app/main.py's startup lifespan yet, and the
5 jointly-owned collections (conversations, messages, documents, knowledge_bases,
document_chunks) are deliberately not ported here. See CLAUDE.md's MySQL ->
MongoDB migration notes and UNIFIED_DATABASE_SCHEMA.md for the full context.
"""
