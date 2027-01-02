"""Składki społeczne wypłaty: przykłady S-01 do S-15 z planu N06-place-1-3, wartości przepisane z opisu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.place.dane import Objecie
from eliczydlo.moduly.place.dane_skladki import DaneSkladek, SkladkiMiesiaca
from eliczydlo.moduly.place.reguly_skladki import SKLADKI_SPOLECZNE
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc
from eliczydlo.silnik.slad import Obliczenie

_PODSTAWA = Podstawa("DU/1998/887", "art. 22 ust. 1")

# Wartości z tekstów aktów: MP/2025/1206 (limit 282 600, prognoza 9420), MP/2026/1098 (300 990, 10 033),
# SUS art. 16 ust. 1 i 1b, art. 22 ust. 1, art. 20 ust. 3 (250 %), FEP art. 36 ust. 1.
_WARTOSCI: dict[str, tuple[tuple[date, date | None, str, Jednostka], ...]] = {
    "rdzen.roczny_limit_podstawy": (
        (date(2026, 1, 1), date(2026, 12, 31), "282600", Jednostka.ZL),
        (date(2027, 1, 1), None, "300990", Jednostka.ZL),
    ),
    "rdzen.prognozowane_wynagrodzenie": (
        (date(2026, 1, 1), date(2026, 12, 31), "9420", Jednostka.ZL),
        (date(2027, 1, 1), None, "10033", Jednostka.ZL),
    ),
    "rdzen.krotnosc_limitu_chorobowej": ((date(2026, 1, 1), None, "2.5", Jednostka.ULAMEK),),
    "rdzen.stawka_emerytalna": ((date(2026, 1, 1), None, "0.1952", Jednostka.ULAMEK),),
    "rdzen.stawka_chorobowa": ((date(2026, 1, 1), None, "0.0245", Jednostka.ULAMEK),),
    "place.emerytalna_udzial_ubezpieczonego": ((date(2024, 4, 3), None, "0.5", Jednostka.ULAMEK),),
    "place.rentowa_ubezpieczony": ((date(2024, 4, 3), None, "0.015", Jednostka.ULAMEK),),
    "place.rentowa_platnik": ((date(2024, 4, 3), None, "0.065", Jednostka.ULAMEK),),
    "place.fep_stopa": ((date(2024, 10, 30), None, "0.015", Jednostka.ULAMEK),),
}


class PrzepisySkladek:
    """Protokół `Przepisy` tylko dla kluczy składek. Reguła czyta wyłącznie wartości."""

    stan_prawny = date(2027, 1, 2)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        for od, do, wartosc, jednostka in _WARTOSCI[klucz]:
            okno = Okno(od, do)
            if okno.zawiera(dzien):
                return Wartosc(klucz, "Wartość testowa", Decimal(wartosc), jednostka, okno, (_PODSTAWA,))
        raise KeyError(f"{klucz} nie ma wartości na {dzien}")

    def wartosci(self, klucz: str, okres: object) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Odcinki nie są używane przez reguły składek w tym teście.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        raise NotImplementedError("Tabele nie są używane przez reguły składek w tym teście.")

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Terminy nie są używane przez reguły składek w tym teście.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Stosowanie nie jest używane przez reguły składek w tym teście.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Brzmienie nie jest używane przez reguły składek w tym teście.")


CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = PrzepisySkladek()


def _zera() -> SkladkiMiesiaca:
    zero = Decimal("0")
    return SkladkiMiesiaca(zero, zero, zero, zero, zero, zero, zero, zero, zero, zero)


def _dane(
    podstawa: str,
    *,
    w_roku: str = "0",
    inni: str | None = None,
    emerytalne_rentowe: Objecie = Objecie.OBOWIAZKOWE,
    chorobowe: Objecie = Objecie.OBOWIAZKOWE,
    wypadkowe: bool = True,
    fep: bool = False,
    stopa: str | None = "0.0167",
    wczesniej: SkladkiMiesiaca | None = None,
) -> DaneSkladek:
    return DaneSkladek(
        podstawa=Decimal(podstawa),
        podstawa_er_w_roku=Decimal(w_roku),
        podstawa_er_inni_platnicy=None if inni is None else Decimal(inni),
        emerytalne_rentowe=emerytalne_rentowe,
        chorobowe=chorobowe,
        wypadkowe=wypadkowe,
        fep=fep,
        stopa_wypadkowa=None if stopa is None else Decimal(stopa),
        wczesniej=_zera() if wczesniej is None else wczesniej,
    )


def _policz(dzien: date, dane: DaneSkladek) -> Obliczenie:
    return policz(SKLADKI_SPOLECZNE, dane, cechy=CECHY, na_dzien=dzien, przepisy=PRZEPISY)


def _sprawdz(ob: Obliczenie, oczekiwane: dict[str, str]) -> None:
    for klucz, wartosc in oczekiwane.items():
        assert ob.kwota(klucz).wartosc == Decimal(wartosc), klucz


def test_s01_podstawa_5000_wszystkie_skladki() -> None:
    ob = _policz(date(2026, 3, 31), _dane("5000"))
    _sprawdz(ob, {
        "emerytalna_ubezpieczony": "488.00", "emerytalna_platnik": "488.00",
        "rentowa_ubezpieczony": "75.00", "rentowa_platnik": "325.00",
        "chorobowa": "122.50", "wypadkowa": "83.50",
        "skladki_ubezpieczonego": "685.50", "skladki_platnika": "896.50",
    })


def test_s02_limit_rowny_pozostalo_2600() -> None:
    ob = _policz(date(2026, 11, 30), _dane("2600", w_roku="280000"))
    _sprawdz(ob, {
        "podstawa_er": "2600",
        "emerytalna_ubezpieczony": "253.76", "emerytalna_platnik": "253.76",
        "rentowa_ubezpieczony": "39.00", "rentowa_platnik": "169.00",
        "chorobowa": "63.70", "wypadkowa": "43.42",
    })


def test_s03_przekroczony_limit_podstawa_er_2600_chorobowa_od_2601() -> None:
    ob = _policz(date(2026, 11, 30), _dane("2601", w_roku="280000"))
    _sprawdz(ob, {
        "podstawa_er": "2600",
        "emerytalna_ubezpieczony": "253.76", "emerytalna_platnik": "253.76",
        "rentowa_ubezpieczony": "39.00", "rentowa_platnik": "169.00",
        "chorobowa": "63.72", "wypadkowa": "43.44",
    })


def test_s04_pod_limitem_zaokraglenie_od_polowy_grosza() -> None:
    ob = _policz(date(2026, 11, 30), _dane("2599", w_roku="280000"))
    _sprawdz(ob, {
        "emerytalna_ubezpieczony": "253.66", "emerytalna_platnik": "253.66",
        "rentowa_ubezpieczony": "38.99", "rentowa_platnik": "168.94",
        "chorobowa": "63.68", "wypadkowa": "43.40",
    })


def test_s05_koniec_roku_2026_limit_wyczerpany_chorobowa_bez_limitu() -> None:
    ob = _policz(date(2026, 12, 31), _dane("3000", inni="280000"))
    _sprawdz(ob, {
        "podstawa_er": "2600",
        "emerytalna_ubezpieczony": "253.76", "emerytalna_platnik": "253.76",
        "rentowa_ubezpieczony": "39.00", "rentowa_platnik": "169.00",
        "chorobowa": "73.50", "wypadkowa": "50.10",
    })


def test_s06_pierwszy_dzien_2027_nowy_limit_300990() -> None:
    ob = _policz(date(2027, 1, 1), _dane("3000", inni="280000"))
    _sprawdz(ob, {
        "podstawa_er": "3000",
        "emerytalna_ubezpieczony": "292.80", "emerytalna_platnik": "292.80",
        "rentowa_ubezpieczony": "45.00", "rentowa_platnik": "195.00",
        "chorobowa": "73.50", "wypadkowa": "50.10",
    })


def test_s07_dobrowolne_chorobowe_rowne_limitowi_23550() -> None:
    ob = _policz(date(2026, 6, 30), _dane("23550", chorobowe=Objecie.DOBROWOLNE))
    _sprawdz(ob, {
        "podstawa_chorobowa": "23550",
        "emerytalna_ubezpieczony": "2298.48", "rentowa_ubezpieczony": "353.25",
        "rentowa_platnik": "1530.75", "chorobowa": "576.98", "wypadkowa": "393.29",
    })


def test_s08_dobrowolne_chorobowe_ponad_limit_podstawa_obcieta_do_23550() -> None:
    ob = _policz(date(2026, 6, 30), _dane("23551", chorobowe=Objecie.DOBROWOLNE))
    _sprawdz(ob, {
        "podstawa_chorobowa": "23550",
        "emerytalna_ubezpieczony": "2298.58", "rentowa_ubezpieczony": "353.27",
        "rentowa_platnik": "1530.82", "chorobowa": "576.98", "wypadkowa": "393.30",
    })


def test_s09_dobrowolne_chorobowe_ponizej_limitu() -> None:
    ob = _policz(date(2026, 6, 30), _dane("23549", chorobowe=Objecie.DOBROWOLNE))
    _sprawdz(ob, {
        "emerytalna_ubezpieczony": "2298.38", "rentowa_ubezpieczony": "353.24",
        "rentowa_platnik": "1530.69", "chorobowa": "576.95", "wypadkowa": "393.27",
    })


def test_s10_dobrowolne_chorobowe_koniec_2026_limit_23550() -> None:
    ob = _policz(date(2026, 12, 31), _dane("25000", chorobowe=Objecie.DOBROWOLNE))
    _sprawdz(ob, {
        "chorobowa": "576.98", "emerytalna_ubezpieczony": "2440.00",
        "rentowa_ubezpieczony": "375.00", "rentowa_platnik": "1625.00", "wypadkowa": "417.50",
    })


def test_s11_dobrowolne_chorobowe_2027_limit_25082_50() -> None:
    ob = _policz(date(2027, 1, 1), _dane("25000", chorobowe=Objecie.DOBROWOLNE))
    _sprawdz(ob, {
        "chorobowa": "612.50", "emerytalna_ubezpieczony": "2440.00",
        "rentowa_ubezpieczony": "375.00", "rentowa_platnik": "1625.00", "wypadkowa": "417.50",
    })


def test_s12_druga_wyplata_w_miesiacu_odejmuje_wczesniejsze_skladki() -> None:
    wczesniej = SkladkiMiesiaca(
        podstawa_er=Decimal("1000.10"),
        podstawa_chorobowa=Decimal("1000.10"),
        podstawa_wypadkowa=Decimal("1000.10"),
        emerytalna_ubezpieczony=Decimal("97.61"),
        emerytalna_platnik=Decimal("97.61"),
        rentowa_ubezpieczony=Decimal("15.00"),
        rentowa_platnik=Decimal("65.01"),
        chorobowa=Decimal("24.50"),
        wypadkowa=Decimal("16.70"),
        fep=Decimal("0"),
    )
    ob = _policz(date(2026, 7, 31), _dane("1000.10", w_roku="1000.10", wczesniej=wczesniej))
    _sprawdz(ob, {
        "emerytalna_ubezpieczony": "97.61", "emerytalna_platnik": "97.61",
        "rentowa_ubezpieczony": "15.00", "rentowa_platnik": "65.00",
        "chorobowa": "24.50", "wypadkowa": "16.70",
    })


def test_s13_fep_75_platnik_971_50() -> None:
    ob = _policz(date(2026, 3, 31), _dane("5000", fep=True))
    _sprawdz(ob, {"fep": "75.00", "skladki_platnika": "971.50"})


def test_s14_brak_skladek_same_zera() -> None:
    ob = _policz(
        date(2026, 3, 31),
        _dane("5000", emerytalne_rentowe=Objecie.BRAK, chorobowe=Objecie.BRAK, wypadkowe=False, stopa=None),
    )
    _sprawdz(ob, {
        "emerytalna_ubezpieczony": "0", "emerytalna_platnik": "0",
        "rentowa_ubezpieczony": "0", "rentowa_platnik": "0",
        "chorobowa": "0", "wypadkowa": "0", "fep": "0",
        "skladki_ubezpieczonego": "0", "skladki_platnika": "0",
    })


def test_s15_wypadkowe_bez_stopy_to_blad_programu() -> None:
    with pytest.raises(ValueError):
        _dane("5000", wypadkowe=True, stopa=None)
