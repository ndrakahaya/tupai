import csv

from export import save, to_csv

customers = [
    {"id": 1, "name": "Winata, Indra", "note": 'says "hi"'},
    {"id": 2, "name": "Dewi", "note": "two\nlines"},
    {"id": 3, "name": "Budi"},
]
save(customers, "out.csv")
with open("out.csv", encoding="utf-8", newline="") as file:
    rows = list(csv.reader(file))
assert rows == [
    ["id", "name", "note"],
    ["1", "Winata, Indra", 'says "hi"'],
    ["2", "Dewi", "two\nlines"],
    ["3", "Budi", ""],
]
assert to_csv([{"id": 3, "name": "Budi"}]).splitlines() == ["id,name,note", "3,Budi,"]
