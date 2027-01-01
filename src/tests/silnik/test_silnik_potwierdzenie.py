import hashlib
import sqlite3
from dataclasses import dataclass
from decimal import Decimal

import pytest

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.potwierdzenie import sprawdz, skrot
from tests.atrapy.kontekst import kontekst_testowy


@dataclass(frozen=True, slots=True)
class _Podglad:
    kwota: Decimal
    opis: str


# Skrót wpisany z ręki z kanonicznego JSON-a podglądu, żeby test nie liczył wartości tą samą funkcją.
SKROT_ZATWIERDZONEGO = hashlib.sha256('{"kwota": "100.00", "opis": "Zakup"}'.encode("utf-8")).hexdigest()[:16]


def test_podglad_zgodny_z_potwierdzonym_przechodzi() -> None:
    k = kontekst_testowy(sqlite3.connect(":memory:"), potwierdzony_podglad=SKROT_ZATWIERDZONEGO)
    sprawdz(k, _Podglad(Decimal("100.00"), "Zakup"))


def test_zmiana_jednego_pola_podgladu_daje_nieaktualne() -> None:
    k = kontekst_testowy(sqlite3.connect(":memory:"), potwierdzony_podglad=SKROT_ZATWIERDZONEGO)
    with pytest.raises(Odmowa) as blad:
        sprawdz(k, _Podglad(Decimal("100.01"), "Zakup"))
    assert blad.value.kod == "potwierdzenie.nieaktualne"


def test_brak_potwierdzenia_daje_brak() -> None:
    k = kontekst_testowy(sqlite3.connect(":memory:"), potwierdzony_podglad=None)
    with pytest.raises(Odmowa) as blad:
        sprawdz(k, _Podglad(Decimal("100.00"), "Zakup"))
    assert blad.value.kod == "potwierdzenie.brak"


def test_skrot_to_16_znakow_sha256_kanonicznego_json_podgladu() -> None:
    assert skrot(_Podglad(Decimal("100.00"), "Zakup")) == SKROT_ZATWIERDZONEGO
    assert len(SKROT_ZATWIERDZONEGO) == 16
