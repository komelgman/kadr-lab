"""Supported adapters are code. Network permissions belong to the launcher."""
from typing import Literal, get_args

CatalogId = Literal["gestdown", "opensubtitles"]
SUPPORTED = get_args(CatalogId)


def catalog_ids(value):
    if (not isinstance(value, (list, tuple)) or any(item not in SUPPORTED for item in value)
            or len(set(value)) != len(value)):
        raise ValueError("Проверьте allowed_subtitle_catalogs. Нужен список известных каталогов без повторов.")
    return [name for name in SUPPORTED if name in value]
