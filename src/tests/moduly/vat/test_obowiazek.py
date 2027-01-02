"""Moment obowiązku przy najmie, mediach i obsłudze stałej (art. 19a ust. 5, 5a i 7 ustawy o VAT).

Oczekiwane wartości są zapisane w teście ręcznie z tekstu przepisów, a nie liczone funkcją testowaną.
Gdy przypadek nie podaje dnia wykonania, a procedura szczególna nie zachodzi, dzień wykonania nie wpływa na
wynik. Wtedy przyjęto 28.02.2027.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from eliczydlo.moduly.vat.dane import DaneMomentu, RodzajSprzedazy
from eliczydlo.moduly.vat.dane_obowiazek import DaneMediaNajem, RodzajMediaNajem
from eliczydlo.moduly.vat.reguly_moment import WYBOR_MOMENT
from eliczydlo.moduly.vat.reguly_obowiazek import WYBOR_MEDIA_NAJEM
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)

BAZA = DaneMediaNajem(
    rodzaj=RodzajMediaNajem.NAJEM_LEASING,
    wykonanie=date(2027, 2, 28),
    faktura=None,
    termin_platnosci=date(2027, 3, 10),
    import_uslug=False,
    procedura_szczegolna=False,
)


def _media(**zmiany: object) -> Obliczenie:
    dane = replace(BAZA, **zmiany)
    return policz(WYBOR_MEDIA_NAJEM, dane, cechy=CZYNNY, na_dzien=dane.wykonanie, przepisy=PRZEPISY)


@pytest.mark.parametrize(
    ("zmiany", "dzien"),
    [
        # Faktura wystawiona w terminie płatności wyznacza dzień obowiązku.
        ({"faktura": date(2027, 3, 9)}, date(2027, 3, 9)),
        # Faktura wystawiona w dniu terminu płatności też wyznacza dzień obowiązku.
        ({"faktura": date(2027, 3, 10)}, date(2027, 3, 10)),
        # Faktura spóźniona nie wyznacza dnia, więc obowiązek powstaje z upływem terminu płatności.
        ({"faktura": date(2027, 3, 11)}, date(2027, 3, 10)),
        # Bez faktury obowiązek powstaje z upływem terminu płatności.
        ({"faktura": None}, date(2027, 3, 10)),
        # Wykonanie przed 1.01.2027 nie objęte zmianą: liczy się zwykła zasada z faktury.
        (
            {"wykonanie": date(2026, 12, 31), "faktura": date(2027, 1, 5), "termin_platnosci": date(2027, 1, 10),
             "procedura_szczegolna": True},
            date(2027, 1, 5),
        ),
        # Procedura szczególna od 1.01.2027 wyłącza zasadę z faktury, więc liczy się dzień wykonania.
        (
            {"wykonanie": date(2027, 1, 1), "faktura": date(2027, 1, 5), "termin_platnosci": date(2027, 1, 10),
             "procedura_szczegolna": True},
            date(2027, 1, 1),
        ),
        # Faktura wystawiona przed 1.01.2027 zostaje przy starej regule, bo obowiązek z niej powstał przed zmianą.
        (
            {"wykonanie": date(2027, 1, 1), "faktura": date(2026, 12, 30), "termin_platnosci": date(2027, 1, 10),
             "procedura_szczegolna": True},
            date(2026, 12, 30),
        ),
    ],
)
def test_dzien_obowiazku_najmu_i_mediow(zmiany: dict[str, object], dzien: date) -> None:
    assert _media(**zmiany).ustalenie("dzien_obowiazku").wartosc == dzien


def test_usluga_budowlana_liczy_regula_momentu_obowiazku() -> None:
    # Usługa budowlana nie ma własnej reguły najmu, liczy ją moment obowiązku dla podatnika.
    dane = DaneMomentu(RodzajSprzedazy.BUDOWLANA_DLA_PODATNIKA, date(2027, 3, 1), date(2027, 3, 10), None, None)
    o = policz(WYBOR_MOMENT, dane, cechy=CZYNNY, na_dzien=date(2027, 3, 1), przepisy=PRZEPISY)
    assert o.ustalenie("dzien_obowiazku").wartosc == date(2027, 3, 10)


def test_brak_terminu_platnosci_odmawia() -> None:
    # Bez terminu płatności nie ma dnia obowiązku, więc program odmawia.
    with pytest.raises(Odmowa) as blad:
        _media(termin_platnosci=None)
    assert blad.value.kod == "vat.moment_brak_terminu"
    assert blad.value.pole == "termin_platnosci"


def test_usluga_z_importu_odmawia() -> None:
    # Import usług ma inny dzień obowiązku, więc program go nie liczy.
    with pytest.raises(Odmowa) as blad:
        _media(import_uslug=True)
    assert blad.value.kod == "vat.moment_import_uslug"
    assert blad.value.pole == "import_uslug"
