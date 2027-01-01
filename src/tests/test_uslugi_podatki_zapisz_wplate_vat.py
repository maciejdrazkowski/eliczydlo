""" — dowód end-to-end: `uslugi.podatki.zapisz_wplate` przyjmuje
`rodzaj="vat"` bez zmiany w tamtym module.

Przed migracją 0029 to samo wywołanie kończyło się `sqlite3.IntegrityError`
z `CHECK constraint failed: rodzaj IN ('skladka_zdrowotna', 'zaliczka_pit')`
— surowym błędem silnika bazy zamiast czytelnej odmowy domenowej, bo
`zapisz_wplate` przekazuje `rodzaj` prosto do `podatki.wplaty.zapisz` bez
żadnej własnej walidacji rodzaju (potwierdzone czytaniem `uslugi/
podatki.py:259-309`). Ten plik jest osobny od `test_uslugi_podatki_wplaty_
dziennik.py` (ten sam katalog, ten sam moduł testowany) świadomie — 
nie edytuje `uslugi/podatki.py` ani jego istniejących testów, żeby nie
mieć dwóch pisarzy w tym samym pliku tego dnia (ten sam powód, dla
którego `__main__.py` zostaje nietknięty w /)."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.stare_fikstury import NIP_TESTOWY, oznacz_podmiot


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_zapisz_wplate_vat_nie_rzuca_integrity_error(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    id_wplaty = uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst,
        rodzaj=wplaty.RODZAJ_VAT,
        data_tekst="2026-09-25",
        okres="2026-08",
        kwota_tekst="230,00",
        uwagi="",
    )

    wpisy = wplaty.lista(conn, rodzaj=wplaty.RODZAJ_VAT)
    assert len(wpisy) == 1
    assert wpisy[0].id == id_wplaty
    assert wpisy[0].kwota.__str__() == "230.00"
    assert wpisy[0].okres == "2026-08"
