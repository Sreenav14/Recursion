"""First-party inventory-export fixture. Calls model a costly catalog boundary."""

from dataclasses import dataclass, field


@dataclass
class Catalog:
    values: dict[str, str]
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def lookup(self, sku: str):
        self.calls.append((sku,))
        return self.values.get(sku)

    def lookup_many(self, skus: tuple[str, ...]):
        self.calls.append(skus)
        return {sku: self.values[sku] for sku in skus if sku in self.values}


def source_path(skus, catalog):
    rows = []
    for sku in skus:
        rows.append({"sku": sku, "label": catalog.lookup(sku)})
    return {"rows": rows, "count": len(rows)}


def extracted_path(skus, catalog):
    return [{"sku": sku, "label": catalog.lookup(sku)} for sku in skus]


def collapsed_candidate(skus, catalog):
    distinct = tuple(dict.fromkeys(skus))
    labels = catalog.lookup_many(distinct) if distinct else {}
    return [{"sku": sku, "label": labels.get(sku)} for sku in distinct]


def batched_candidate(skus, catalog):
    rows = tuple(skus)
    distinct = tuple(dict.fromkeys(rows))
    labels = catalog.lookup_many(distinct) if distinct else {}
    return [{"sku": sku, "label": labels.get(sku)} for sku in rows]


def source_path_candidate(skus, catalog):
    rows = batched_candidate(skus, catalog)
    return {"rows": rows, "count": len(rows)}
