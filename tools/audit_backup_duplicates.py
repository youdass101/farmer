"""Read-only duplicate and relationship checks for Django JSON backups."""
import argparse
import collections
import json
from pathlib import Path


def groups(rows, key):
    buckets = collections.defaultdict(list)
    for row in rows:
        buckets[key(row)].append(row)
    return [values for values in buckets.values() if len(values) > 1]


def audit(path):
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    tables = collections.defaultdict(list)
    for row in rows:
        tables[row["model"]].append(row)
    harvests = tables["farmer.harvest"]
    trays = {r["pk"]: r for r in tables["farmer.tray"]}
    bulks = {r["pk"]: r for r in tables["farmer.bulkharvest"]}
    by_bulk = collections.defaultdict(list)
    for row in harvests:
        by_bulk[row["fields"].get("bulkh")].append(row)
    exact = {}
    # Deliberately omit user/session/permission contents from the output.
    for model in ("farmer.plant", "farmer.medium", "farmer.tray", "farmer.harvest", "farmer.bulkharvest"):
        exact[model] = [[r["pk"] for r in group] for group in groups(
            tables[model], lambda r: json.dumps(r["fields"], sort_keys=True))]
    bulk_matches = []
    for group in groups(list(bulks.values()), lambda r: json.dumps(r["fields"], sort_keys=True)):
        bulk_matches.append({
            "ids": [r["pk"] for r in group],
            "date": group[0]["fields"]["Harvestdate"],
            "product": group[0]["fields"]["Product"],
            "trays": {r["pk"]: sorted(h["fields"]["tray"] for h in by_bulk[r["pk"]]) for r in group},
        })
    mismatches = []
    for pk, bulk in bulks.items():
        linked = by_bulk[pk]
        f = bulk["fields"]
        if len(linked) != f["Trays"]:
            mismatches.append({"bulk": pk, "date": f["Harvestdate"], "declared": f["Trays"], "linked": len(linked)})
    invalid_links = []
    inconsistent_links = []
    date_mismatches = []
    product_mismatches = []
    for row in harvests:
        f = row["fields"]
        tray = trays.get(f["tray"])
        bulk = bulks.get(f.get("bulkh"))
        if tray is None or (f.get("bulkh") is not None and bulk is None):
            invalid_links.append(row["pk"])
        if tray and bulk:
            bf = bulk["fields"]
            if f["date"] != bf["Harvestdate"]:
                date_mismatches.append({"harvest": row["pk"], "bulk": bulk["pk"], "harvest_date": f["date"], "bulk_date": bf["Harvestdate"]})
            if tray["fields"]["name"] != bf["Product"]:
                product_mismatches.append({"harvest": row["pk"], "tray": tray["pk"], "bulk": bulk["pk"]})
            if f["date"] != bf["Harvestdate"] or tray["fields"]["name"] != bf["Product"]:
                inconsistent_links.append(row["pk"])
    return {
        "source": str(path), "counts": {k: len(v) for k, v in tables.items()},
        "duplicate_primary_keys": [[r["model"], r["pk"]] for g in groups(rows, lambda r: (r["model"], r["pk"])) for r in g],
        "exact_business_duplicates": exact,
        "duplicate_harvest_trays": [{"tray": g[0]["fields"]["tray"], "harvests": [{"id": r["pk"], **r["fields"]} for r in g]} for g in groups(harvests, lambda r: r["fields"]["tray"])],
        "duplicate_tray_numbers_per_product": [[r["pk"] for r in g] for g in groups(list(trays.values()), lambda r: (r["fields"]["name"], r["fields"]["number"]))],
        "matching_bulk_fields": bulk_matches,
        "bulk_tray_count_mismatches": mismatches,
        "missing_harvest_parents": invalid_links,
        "harvest_bulk_date_or_product_mismatches": inconsistent_links,
        "date_mismatches": date_mismatches,
        "product_mismatches": product_mismatches,
        "bulk_mismatch_summary": {"no_linked_harvests": sum(m["linked"] == 0 for m in mismatches), "partially_linked": sum(m["linked"] > 0 for m in mismatches)},
        "exact_tray_duplicate_summary": {
            "groups": len(exact["farmer.tray"]),
            "rows": sum(map(len, exact["farmer.tray"])),
        },
        "tray_duplicate_examples": [
            {"ids": g, "fields": trays[g[0]]["fields"]}
            for g in exact["farmer.tray"][:4]
        ],
        "harvests_without_bulk": sum(r["fields"].get("bulkh") is None for r in harvests),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backups", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = [audit(path) for path in args.backups]
    args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
    for result in results:
        print(result["source"])
        for key in ("counts", "exact_business_duplicates", "duplicate_tray_numbers_per_product", "matching_bulk_fields", "duplicate_harvest_trays", "bulk_tray_count_mismatches", "missing_harvest_parents", "harvest_bulk_date_or_product_mismatches", "harvests_without_bulk"):
            value = result[key]
            print(key, json.dumps(value if not isinstance(value, list) or len(value) <= 8 else {"count": len(value), "first_8": value[:8]}))
