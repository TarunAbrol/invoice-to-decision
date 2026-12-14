"""Decode tables from Microsoft's Wide World Importers .bacpac into CSV files.

    python tools/wwi_bacpac.py WideWorldImporters-Standard.bacpac data/wwi/source Purchasing.Suppliers ...

A .bacpac is a zip: model.xml describes every table's columns, and Data/<table>/*.BCP holds the rows in SQL
Server's native bulk-copy layout. No SQL Server is needed to read it. The layout rules, worked out from the
file itself (tests/test_wwi_bacpac.py pins each one):

- a non-null fixed-size value (int, date, datetime2) is stored raw;
- a nullable fixed-size value has a 1-byte length first (0xFF means NULL); bit and decimal always have it;
- nvarchar(n) has a 2-byte length first (0xFFFF means NULL) and UTF-16 text;
- (max) types and CLR types such as geography have an 8-byte length first (all 0xFF means NULL);
- computed columns are not stored.

The source download: https://github.com/Microsoft/sql-server-samples/releases/tag/wide-world-importers-v1.0
(MIT licence, see data/wwi/NOTICE.md).
"""
from __future__ import annotations

import csv
import struct
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

EPOCH = date(1, 1, 1)  # SQL Server counts dates in days from 1 January of year 1
FIXED_SIZES = {"[int]": 4, "[bigint]": 8, "[smallint]": 2, "[tinyint]": 1, "[bit]": 1, "[date]": 3,
               "[datetime2]": 8, "[decimal]": 19}
ALWAYS_PREFIXED = ("[bit]", "[decimal]")  # these carry a length byte even when the column can't be NULL
TEXT_TYPES = ("[nvarchar]", "[nchar]", "[varchar]", "[char]", "[varbinary]", "[sys].[geography]")


class Reader:
    """Walks through one BCP file's bytes."""

    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    def take(self, n: int) -> bytes:
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def done(self) -> bool:
        return self.pos >= len(self.data)


def _fixed(type_: str, raw: bytes, scale: int):
    """One fixed-size value from its raw bytes."""
    if type_ in ("[int]", "[bigint]", "[smallint]"):
        return int.from_bytes(raw, "little", signed=True)
    if type_ in ("[tinyint]", "[bit]"):
        return raw[0]
    if type_ == "[date]":
        return (EPOCH + timedelta(days=int.from_bytes(raw, "little"))).isoformat()
    if type_ == "[datetime2]":
        # time of day (ticks of 10^-scale seconds) first, then the date's 3 bytes
        ticks = int.from_bytes(raw[:-3], "little")
        day = EPOCH + timedelta(days=int.from_bytes(raw[-3:], "little"))
        if day.year == 9999:  # temporal tables mark current rows as valid until the end of time
            return "9999-12-31"
        moment = datetime(day.year, day.month, day.day) + timedelta(microseconds=ticks / 10 ** (scale - 6))
        return moment.isoformat(sep=" ")
    if type_ == "[decimal]":
        # precision, scale, sign (1 = positive), then a 16-byte little-endian magnitude
        value_scale, positive, magnitude = raw[1], raw[2] == 1, int.from_bytes(raw[3:19], "little")
        value = Decimal(magnitude).scaleb(-value_scale)
        return str(value if positive else -value)
    raise ValueError(f"Unsupported column type {type_}")


def decode_value(reader: Reader, column: dict):
    """Read the next value of one column; None for NULL."""
    type_ = column["type"]
    if type_ in TEXT_TYPES or column["max"]:
        if column["max"] or type_ == "[sys].[geography]":
            length = struct.unpack("<Q", reader.take(8))[0]
            if length == 0xFFFFFFFFFFFFFFFF:
                return None
        else:
            length = struct.unpack("<H", reader.take(2))[0]
            if length == 0xFFFF:
                return None
        raw = reader.take(length)
        if type_ in ("[nvarchar]", "[nchar]"):
            return raw.decode("utf-16-le")
        if type_ in ("[varchar]", "[char]"):
            return raw.decode("latin-1")
        return None  # binary data (photos, map points): not needed for the demo company
    if type_ not in FIXED_SIZES:
        raise ValueError(f"Unsupported column type {type_}")
    if column["nullable"] or type_ in ALWAYS_PREFIXED:
        length = reader.take(1)[0]
        if length == 0xFF:
            return None
        return _fixed(type_, reader.take(length), column["scale"])
    return _fixed(type_, reader.take(FIXED_SIZES[type_]), column["scale"])


def _model(bacpac: zipfile.ZipFile) -> tuple[ET.Element, str]:
    root = ET.fromstring(bacpac.read("model.xml"))
    return root, root.tag.split("}")[0].strip("{")


def table_columns(bacpac: zipfile.ZipFile, table: str) -> list[dict]:
    """The stored columns of one table ('Schema.Table'), in row order, from model.xml."""
    root, ns = _model(bacpac)
    for element in root.iter(f"{{{ns}}}Element"):
        if element.get("Type") != "SqlTable" or element.get("Name").replace("[", "").replace("]", "") != table:
            continue
        columns = []
        for entry in element.find(f"{{{ns}}}Relationship[@Name='Columns']").findall(f"{{{ns}}}Entry"):
            column = entry.find(f"{{{ns}}}Element")
            if column.get("Type") != "SqlSimpleColumn":  # computed columns are not stored
                continue
            props = {p.get("Name"): p.get("Value") for p in column.findall(f"{{{ns}}}Property")}
            spec = column.find(f".//{{{ns}}}Element[@Type='SqlTypeSpecifier']")
            spec_props = {p.get("Name"): p.get("Value") for p in spec.findall(f"{{{ns}}}Property")} if spec is not None else {}
            type_ref = (spec if spec is not None else column).find(f".//{{{ns}}}References").get("Name")
            columns.append({"name": column.get("Name").split(".")[-1].strip("[]"), "type": type_ref,
                            "nullable": props.get("IsNullable", "True") == "True",
                            "max": spec_props.get("IsMax") == "True", "scale": int(spec_props.get("Scale") or 0)})
        return columns
    raise KeyError(f"No table {table} in this bacpac")


def read_table(bacpac_path: Path, table: str) -> list[dict]:
    """Every row of one table as a dict of column name -> value."""
    with zipfile.ZipFile(bacpac_path) as bacpac:
        columns = table_columns(bacpac, table)
        rows = []
        for name in sorted(n for n in bacpac.namelist() if n.startswith(f"Data/{table}/")):
            reader = Reader(bacpac.read(name))
            while not reader.done():
                rows.append({c["name"]: decode_value(reader, c) for c in columns})
    return rows


def write_csv(rows: list[dict], path: Path, drop: tuple[str, ...] = ()) -> None:
    fields = [k for k in rows[0] if k not in drop]
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


# Long free-text and binary columns the demo company doesn't use; dropping them keeps the committed files small.
DROP = ("Photo", "MarketingComments", "InternalComments", "CustomFields", "Comments", "DeliveryLocation")

if __name__ == "__main__":
    source, out_dir, *tables = sys.argv[1:]
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    for table in tables:
        rows = read_table(Path(source), table)
        write_csv(rows, Path(out_dir) / f"{table}.csv", drop=DROP)
        print(f"{table}: {len(rows)} rows")
