"""Skala podatkowa: granica 120 000 zł z wiersza tabeli, przykłady 1-05 i 1-06 planu N01-1 oraz dochód 240 002 zł."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane import DanePodatku
from eliczydlo.moduly.pit.podstawy import PIT_27_1
from eliczydlo.moduly.pit.reguly import PODATEK_ROCZNY
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres, Okno
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc, WierszTabeli

CECHY = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)

_OKNO = Okno(date(2022, 1, 1), None)


def _wartosc(wiersz: str, kolumna: str, wartosc: str, jednostka: Jednostka) -> Wartosc:
    return Wartosc(f"pit.skala/{wiersz}/{kolumna}", "Skala podatkowa", Decimal(wartosc), jednostka, _OKNO, (PIT_27_1,))


# Wartości z wiersza 1 i 2 skali w N01-1-1. Granice `do` i `ponad` są w `wartosci`, tak jak zapisuje je odczyt przepisów.
_SKALA = Tabela(
    klucz="pit.skala",
    nazwa="Skala podatkowa",
    jednostka_progu=Jednostka.ZL,
    wiersze=(
        WierszTabeli(
            kod="1",
            nazwa="do 120 000 zł",
            ponad=None,
            do=Decimal("120000"),
            do_wlacznie=True,
            wartosci=(
                _wartosc("1", "stala", "0", Jednostka.ZL),
                _wartosc("1", "stawka", "0.12", Jednostka.ULAMEK),
                _wartosc("1", "zmniejszenie", "3600", Jednostka.ZL),
                _wartosc("1", "do", "120000", Jednostka.ZL),
            ),
        ),
        WierszTabeli(
            kod="2",
            nazwa="ponad 120 000 zł",
            ponad=Decimal("120000"),
            do=None,
            do_wlacznie=True,
            wartosci=(
                _wartosc("2", "stala", "10800", Jednostka.ZL),
                _wartosc("2", "stawka", "0.32", Jednostka.ULAMEK),
                _wartosc("2", "zmniejszenie", "0", Jednostka.ZL),
                _wartosc("2", "ponad", "120000", Jednostka.ZL),
            ),
        ),
    ),
    okno=_OKNO,
    podstawy=(PIT_27_1,),
)


class _PrzepisySkali:
    """Protokół `Przepisy` z jedną tabelą. Reguła skali nie czyta innych kluczy, więc inne wywołania są błędem testu."""

    stan_prawny = date(2027, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        raise NotImplementedError("Skala nie czyta pojedynczych wartości.")

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        raise NotImplementedError("Skala nie czyta stosowania przepisów.")

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        raise NotImplementedError("Skala nie czyta kolejnych okien wartości.")

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        if klucz != "pit.skala":
            raise KeyError(klucz)
        return _SKALA

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        raise NotImplementedError("Skala nie liczy terminów.")

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        raise NotImplementedError("Skala nie czyta brzmienia przepisów.")


@pytest.mark.parametrize(
    ("dochod", "oczekiwany_podatek"),
    [
        # Granica wchodzi do pierwszego wiersza: 120 000 × 12 % − 3600 = 10 800.
        pytest.param("120000", "10800", id="granica-120000-w-pierwszym-wierszu"),
        # Ponad granicę liczy drugi wiersz: 10 800 + 0,32 zł od nadwyżki 1 zł, zaokrąglone do złotych.
        pytest.param("120001", "10800", id="ponad-granice-120001-w-drugim-wierszu"),
        # Nadwyżka 120 002 zł × 32 % + 10 800 = 49 200,64 zł, zaokrąglone do 49 201 zł.
        pytest.param("240002", "49201", id="240002-drugi-wiersz"),
    ],
)
def test_skala_granica_ponad_z_wiersza(dochod: str, oczekiwany_podatek: str) -> None:
    dane = DanePodatku(dochod=Decimal(dochod), inne_dochody=Decimal("0"), odliczenia=Decimal("0"))
    obliczenie = policz(
        PODATEK_ROCZNY, dane, cechy=CECHY, na_dzien=date(2026, 12, 31), przepisy=_PrzepisySkali()
    )
    assert obliczenie.kwota("podatek").wartosc == Decimal(oczekiwany_podatek)
