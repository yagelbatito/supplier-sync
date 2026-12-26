"""
Owner locks: decisions made in the WhatsApp bot that supplier syncs must keep.

    price lock  — the owner set the price; syncs don't change it
    hidden lock — the owner marked the product sold out or deleted it; syncs
                  don't restock, republish or restore it

Stored as product meta, so every sync sees them wherever it runs.
"""
META_PRICE_LOCK = "smadar_price_lock"
META_HIDDEN_LOCK = "smadar_hidden_lock"


def lock_meta(key: str, locked: bool) -> dict:
    return {"key": key, "value": "yes" if locked else "no"}


def meta_value(product: dict, key: str):
    for m in product.get("meta_data") or []:
        if m.get("key") == key:
            return m.get("value")
    return None


def is_locked(product: dict, key: str) -> bool:
    return meta_value(product, key) == "yes"
