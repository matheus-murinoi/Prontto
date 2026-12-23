"""Production persistence adapters (Supabase PostgreSQL 16 + pgvector)."""

from .postgres_repo import PostgresClinicRepository, create_postgres_pool_kwargs

__all__ = ["PostgresClinicRepository", "create_postgres_pool_kwargs"]
