"""
src/datalake/__init__.py — Parvouch Institutional Data Lake package.
"""
from src.datalake.catalog_store import DataLakeCatalog, institutional_catalog
from src.datalake.hydrator import EntityHydrator, entity_hydrator
from src.datalake.schemas import EntityType, HydrationResult, ModelArchetype, UniverseEntity

__all__ = [
    "DataLakeCatalog",
    "EntityHydrator",
    "EntityType",
    "HydrationResult",
    "ModelArchetype",
    "UniverseEntity",
    "entity_hydrator",
    "institutional_catalog",
]
