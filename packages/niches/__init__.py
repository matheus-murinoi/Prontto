"""Prontto Multi-Niche Engine — ready-to-sell niche packs + tenant configuration."""

from .registry import (
    NICHE_REGISTRY,
    NicheProfile,
    TenantConfig,
    TenantRegistryStore,
    get_niche_profile,
    list_niche_summaries,
)

__all__ = [
    "NICHE_REGISTRY",
    "NicheProfile",
    "TenantConfig",
    "TenantRegistryStore",
    "get_niche_profile",
    "list_niche_summaries",
]
