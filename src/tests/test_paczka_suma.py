"""Suma zaznaczonych pozycji paczki: czysta funkcja bez bazy, z odmową dla kluczy spoza paczki.

Paczka składana ręcznie w teście, bez faktur w bazie. Kwoty liczone ręcznie:
zakup:1 koszt 100,00, VAT 23,00; zakup:2 koszt 4 200,00, VAT 966,00; bank:1 zapłata 123,00.
Suma trzech kluczy: koszt 4 300,00, VAT 989,00, zapłata 123,00."""

from __future__ import annotations

from decimal import Decimal

import pytest
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.uslugi import paczka as uslugi_paczka
from eliczydlo.uslugi.propozycje import model as propozycje_model


def _pozycja(
    klucz: str,
    *,
    rodzaj: str,
    grupa: str,
    skutek: propozycje_model.Skutek | None,
) -> propozycje_model.PozycjaPaczki:
    return propozycje_model.PozycjaPaczki(
        klucz=klucz,
        rodzaj=rodzaj,
        grupa=grupa,  # type: ignore[arg-type]
        tytul=klucz,
        podstawa="test",
        operacja=None,
        argumenty=(),
        odcisk_danych="",
        zalezy_od=(),
        skutek=skutek,
        pytanie=None,
        warianty=(),
        powody=(),
        uwaga="",
        regula_id=None,
        kod=f"kod-{klucz}",
    )


def _paczka() -> uslugi_paczka.PaczkaMiesiaca:
    pozycje = (
        _pozycja(
            "zakup:1",
            rodzaj="zakup",
            grupa="z_reguly",
            skutek=propozycje_model.Skutek(
                koszt=Decimal("100.00"),
                vat_odliczony=Decimal("23.00"),
                zaplata=None,
                zdania=("Kolumna 15, 2026-11",),
            ),
        ),
        _pozycja(
            "zakup:2",
            rodzaj="zakup",
            grupa="do_sprawdzenia",
            skutek=propozycje_model.Skutek(
                koszt=Decimal("4200.00"),
                vat_odliczony=Decimal("966.00"),
                zaplata=None,
                zdania=("Kolumna 15, 2026-11",),
            ),
        ),
        _pozycja(
            "bank:1",
            rodzaj="bank",
            grupa="z_reguly",
            skutek=propozycje_model.Skutek(
                koszt=None,
                vat_odliczony=None,
                zaplata=Decimal("123.00"),
                zdania=("Przelew ZUS",),
            ),
        ),
        _pozycja("zakup:3", rodzaj="zakup", grupa="zablokowana", skutek=None),
    )
    return uslugi_paczka.PaczkaMiesiaca(okres="2026-11", pozycje=pozycje, kod="kod-paczki", zamkniety=False)


def test_suma_trzech_kluczy_sumuje_koszt_vat_i_zaplate_z_ich_zdaniami():
    """Koszt 100,00 + 4 200,00 = 4 300,00; VAT 23,00 + 966,00 = 989,00; zapłata 123,00 z przelewu. Zdania: trzy
    pozycje i jeden przelew. Bez `suma_pozycji` test pada na braku atrybutu."""
    wynik = uslugi_paczka.suma_pozycji(_paczka(), ("zakup:1", "zakup:2", "bank:1"))

    assert wynik.koszt == Decimal("4300.00")
    assert wynik.vat_odliczony == Decimal("989.00")
    assert wynik.zaplata == Decimal("123.00")
    assert wynik.zdania == ("Pozycje: 3", "Przelewy: 1")


def test_klucz_spoza_paczki_jest_odmowa_nieaktualna():
    """Klucz, którego nie ma w paczce, daje odmowę z kodem `paczka.nieaktualna`, a nie cichą zerową sumę."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_paczka.suma_pozycji(_paczka(), ("zakup:1", "zakup:9"))

    assert blad.value.kod == "paczka.nieaktualna"
    assert str(blad.value) == "Tej pozycji nie można przyjąć. Odśwież paczkę."


def test_klucz_z_zablokowanej_grupy_jest_odmowa_nieaktualna():
    """Pozycja zablokowana nie wchodzi do sumy zaznaczenia, bo nie ma skutku do przyjęcia."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_paczka.suma_pozycji(_paczka(), ("zakup:3",))

    assert blad.value.kod == "paczka.nieaktualna"
