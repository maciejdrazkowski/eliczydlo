"""Odczyt JSON z polami operacji: powtórzony klucz to odmowa, a nie cichy wybór jednej wartości. Dane fikcyjne."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pytest

from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.wejscie_danych import teksty_z_json
from eliczydlo.silnik.odmowa import Odmowa

IBAN = "PL04000000000000000000000000"


@dataclass(frozen=True, slots=True)
class Przelew:
    kwota: Decimal
    iban: str


PRZELEW = Operacja(
    klucz="test.przelew_klucze",
    nazwa="Przelew testowy",
    opis="Dane wyłącznie testowe.",
    skutek=Skutek.ZAPIS,
    polecenie=Przelew,
    wykonaj=lambda k, d: None,
    pola=(PoleWejscia("kwota", "Kwota"), PoleWejscia("iban", "IBAN")),
    wynik=WynikKarta(lambda w: "Gotowe."),
    cofniecie="Testowy zapis zostaje w bazie.",
)


def test_dwie_kwoty_pod_jednym_kluczem_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        teksty_z_json(PRZELEW, '{"kwota": "100", "kwota": "1000", "iban": "%s"}' % IBAN)

    assert blad.value.kod == "operacje.zly_json"
    assert blad.value.pole == "kwota"


def test_powtorzony_klucz_z_ta_sama_wartoscia_tez_to_odmowa() -> None:
    # Tekst z dwóch źródeł może się zgadzać, ale program nie wie, który zapis jest właściwy
    with pytest.raises(Odmowa) as blad:
        teksty_z_json(PRZELEW, '{"kwota": "100", "kwota": "100", "iban": "%s"}' % IBAN)

    assert blad.value.pole == "kwota"


def test_powtorzony_klucz_na_koncu_obiektu_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        teksty_z_json(PRZELEW, '{"kwota": "100", "iban": "%s", "iban": "PL04000000000000000000000001"}' % IBAN)

    assert blad.value.kod == "operacje.zly_json"
    assert blad.value.pole == "iban"


def test_dane_bez_powtorzen_przechodza_bez_zmian() -> None:
    tekst = teksty_z_json(PRZELEW, '{"kwota": "100", "iban": "%s"}' % IBAN)

    assert tekst == {"kwota": "100", "iban": IBAN}
