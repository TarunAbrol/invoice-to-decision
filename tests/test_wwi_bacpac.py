"""The Wide World Importers decoder reads SQL Server's native BCP layout correctly.

Every byte string below was copied from Microsoft's WideWorldImporters-Standard.bacpac, so these tests pin the
layout rules the decoder relies on.
"""
from __future__ import annotations

import pytest

from tools.wwi_bacpac import Reader, decode_value


def col(type_, nullable=False, max_=False, scale=0):
    return {"name": "c", "type": type_, "nullable": nullable, "max": max_, "scale": scale}


def decode(hex_bytes: str, column: dict):
    reader = Reader(bytes.fromhex(hex_bytes))
    value = decode_value(reader, column)
    assert reader.done(), "the decoder must consume exactly one value"
    return value


def test_a_non_null_int_is_four_raw_bytes():
    assert decode("01 00 00 00", col("[int]")) == 1


def test_a_nullable_int_carries_a_one_byte_length():
    assert decode("04 07 00 00 00", col("[int]", nullable=True)) == 7
    assert decode("ff", col("[int]", nullable=True)) is None


def test_nvarchar_carries_a_two_byte_length_and_utf16_text():
    assert decode("0e 00 41 00 41 00 32 00 30 00 33 00 38 00 34 00", col("[nvarchar]", nullable=True)) == "AA20384"
    assert decode("ff ff", col("[nvarchar]", nullable=True)) is None


def test_max_types_carry_an_eight_byte_length():
    assert decode("ff ff ff ff ff ff ff ff", col("[nvarchar]", nullable=True, max_=True)) is None


def test_bit_and_decimal_always_carry_a_length_even_when_not_nullable():
    assert decode("01 01", col("[bit]")) == 1
    magnitude = "76 7a" + " 00" * 14
    assert decode(f"13 12 02 01 {magnitude}", col("[decimal]", scale=2)) == "313.50"


def test_a_negative_decimal_keeps_its_sign():
    magnitude = "76 7a" + " 00" * 14
    assert decode(f"13 12 02 00 {magnitude}", col("[decimal]", scale=2)) == "-313.50"


def test_date_is_three_bytes_of_days_since_year_one():
    assert decode("94 36 0b", col("[date]")) == "2013-01-01"
    assert decode("03 a2 36 0b", col("[date]", nullable=True)) == "2013-01-15"


def test_datetime2_is_time_then_date_and_the_end_of_time_stays_readable():
    assert decode("00 d8 5e ac 3a 95 36 0b", col("[datetime2]", scale=7)) == "2013-01-02 07:00:00"
    assert decode("ff bf 69 2a c9 da b9 37", col("[datetime2]", scale=7)) == "9999-12-31"


def test_an_unknown_type_is_refused_rather_than_misread():
    with pytest.raises(ValueError):
        decode("00", col("[money]"))
