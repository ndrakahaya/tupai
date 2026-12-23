"""CSV export for the customer list."""

import csv
import io

FIELDS = ["id", "name", "note"]


def to_csv(customers):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(FIELDS)
    for customer in customers:
        writer.writerow([customer.get(field, "") for field in FIELDS])
    return out.getvalue()


def save(customers, path):
    with open(path, "w", encoding="utf-8", newline="") as file:
        file.write(to_csv(customers))
