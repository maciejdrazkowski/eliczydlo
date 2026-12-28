"""Tymczasowy pomiar do raportu D04 (uwaga 19). Plik do usunięcia przed scaleniem: celowo kończy się porażką z liczbami."""

from datetime import date

from tests.test_sytuacje_prawdziwe import DZIS, START_JDG, _zapytania_wykryj


def test_pomiar_zaleglosci_tymczasowy(tmp_path):
    silnik_krotko, zal_krotko = _zapytania_wykryj(tmp_path, "miesiac", START_JDG, DZIS)
    silnik_dlugo, zal_dlugo = _zapytania_wykryj(tmp_path, "piec-lat", date(2022, 1, 1), DZIS)
    assert False, f"POMIAR silnik 1m={silnik_krotko} 60m={silnik_dlugo} zaleglosci 1m={zal_krotko} 60m={zal_dlugo}"
