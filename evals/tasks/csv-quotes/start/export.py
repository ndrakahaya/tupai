"""CSV export for the customer list."""

FIELDS = ["id", "name", "note"]


def to_csv(customers):
    lines = [",".join(FIELDS)]
    for customer in customers:
        lines.append(",".join(str(customer.get(field, "")) for field in FIELDS))
    return "\n".join(lines) + "\n"


def save(customers, path):
    with open(path, "w", encoding="utf-8", newline="") as file:
        file.write(to_csv(customers))
