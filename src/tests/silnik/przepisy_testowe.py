"""Przepisy testowe dla testów silnika: fakty `test.*` z wieloma oknami, tabele i terminy.

Dane są fikcyjne. Odmowy idą według kontraktu odczytu: dzień przed pierwszym oknem albo po ostatnim
to `przepisy.nie_obowiazuje`, a dziura między oknami to `przepisy.brak_wartosci`.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres, dzien_po
from eliczydlo.silnik.podstawa import Brzmienie, Podstawa, Stosowanie, Tabela, Termin, Wartosc, WierszTabeli

_PODSTAWA = Podstawa(eli="DU/2099/1", jednostka="art. 1", cytat="Przepis testowy.")
_OKNO_2026 = Okno(date(2026, 1, 1), None)


def _wartosc(
    klucz: str, wartosc: str, jednostka: Jednostka, okno: Okno, nazwa: str = "Wartość testowa"
) -> Wartosc:
    return Wartosc(klucz, nazwa, Decimal(wartosc), jednostka, okno, (_PODSTAWA,))


def _wiersz_progu(
    kod: str,
    ponad: str | None,
    do: str | None,
    do_wlacznie: bool,
    kwota: str,
) -> WierszTabeli:
    klucz = f"test.skala/{kod}/kwota"
    return WierszTabeli(
        kod=kod,
        nazwa=f"Próg {kod}",
        ponad=None if ponad is None else Decimal(ponad),
        do=None if do is None else Decimal(do),
        do_wlacznie=do_wlacznie,
        wartosci=(_wartosc(klucz, kwota, Jednostka.ZL, _OKNO_2026, "Kwota z progu"),),
    )


def _wiersz_kodu(kod: str, symbol: str, stawka: str) -> WierszTabeli:
    klucz = f"test.kody/{kod}/stawka"
    return WierszTabeli(
        kod=kod,
        nazwa=f"Kod {kod}",
        ponad=None,
        do=None,
        do_wlacznie=True,
        wartosci=(_wartosc(klucz, stawka, Jednostka.ULAMEK, _OKNO_2026, "Stawka z kodu"),),
        symbol=symbol,
    )


_WARTOSCI: dict[str, tuple[Wartosc, ...]] = {
    "test.stawka": (
        _wartosc("test.stawka", "0.10", Jednostka.ULAMEK, Okno(date(2026, 1, 1), date(2026, 6, 30)), "Stawka testowa"),
        _wartosc("test.stawka", "0.12", Jednostka.ULAMEK, Okno(date(2026, 8, 1), date(2026, 12, 31)), "Stawka testowa"),
        _wartosc("test.stawka", "0.15", Jednostka.ULAMEK, Okno(date(2027, 1, 1), None), "Stawka testowa"),
    ),
    "test.limit": (
        _wartosc("test.limit", "5000", Jednostka.ZL, Okno(date(2026, 1, 1), date(2026, 12, 31)), "Limit testowy"),
        _wartosc("test.limit", "6000", Jednostka.ZL, Okno(date(2027, 1, 1), date(2027, 12, 31)), "Limit testowy"),
    ),
}

_TABELE: dict[str, Tabela] = {
    "test.skala": Tabela(
        klucz="test.skala",
        nazwa="Skala testowa",
        jednostka_progu=Jednostka.ZL,
        wiersze=(
            _wiersz_progu("1", None, "5000", True, "40"),
            _wiersz_progu("2", "5000", "50000", False, "70"),
            _wiersz_progu("3", "50000", None, True, "100"),
        ),
        okno=_OKNO_2026,
        podstawy=(_PODSTAWA,),
    ),
    "test.kody": Tabela(
        klucz="test.kody",
        nazwa="Kody testowe",
        jednostka_progu=None,
        wiersze=(
            _wiersz_kodu("A", "745", "0.14"),
            _wiersz_kodu("B", "745", "0.18"),
            _wiersz_kodu("C", "746", "0.05"),
        ),
        okno=_OKNO_2026,
        podstawy=(_PODSTAWA,),
    ),
}

# Termin: dzień w miesiącu następnym po zdarzeniu. Wersję wybiera dzień zdarzenia (albo `wersja_na`).
_TERMINY: dict[str, tuple[str, tuple[tuple[Okno, int], ...]]] = {
    "test.termin_zaplaty": (
        "Termin zapłaty testowy",
        (
            (Okno(date(2026, 1, 1), date(2026, 12, 31)), 20),
            (Okno(date(2027, 1, 1), None), 15),
        ),
    ),
}

_STOSOWANIA: dict[str, tuple[str, tuple[Okno, ...]]] = {
    "test.ulga": (
        "Ulga testowa",
        (
            Okno(date(2026, 1, 1), date(2026, 6, 30)),
            Okno(date(2026, 8, 1), date(2026, 12, 31)),
        ),
    ),
}

_BRZMIENIA: tuple[Brzmienie, ...] = (
    Brzmienie(
        podstawa=_PODSTAWA,
        jednostka="art. 1",
        tresc="Treść przepisu testowego.",
        eli_tekstu="DU/2099/1",
        stan_prawny=date(2026, 1, 1),
        sha256="0" * 64,
    ),
)


def _indeks(okna: tuple[Okno, ...], dzien: date) -> int | None:
    for indeks, okno in enumerate(okna):
        if okno.zawiera(dzien):
            return indeks
    return None


def _poza_zakresem(okna: tuple[Okno, ...], dzien: date) -> bool:
    return bool(okna) and (dzien < okna[0].od or (okna[-1].do is not None and dzien > okna[-1].do))


def _brak(klucz: str, okna: tuple[Okno, ...], dzien: date) -> Odmowa:
    if _poza_zakresem(okna, dzien):
        return Odmowa(
            kod="przepisy.nie_obowiazuje",
            komunikat=f"Przepis {klucz} nie obowiązywał {dzien.isoformat()}.",
            co_dalej="Sprawdź datę, dla której liczysz.",
        )
    return Odmowa(
        kod="przepisy.brak_wartosci",
        komunikat=f"Nie znamy wartości {klucz} na dzień {dzien.isoformat()}.",
        co_dalej="Uzupełnij zbiór przepisów o ten okres.",
    )


def _nastepny_miesiac(zdarzenie: date) -> tuple[int, int]:
    if zdarzenie.month == 12:
        return zdarzenie.year + 1, 1
    return zdarzenie.year, zdarzenie.month + 1


class PrzepisyTestowe:
    """Protokół `Przepisy` na stałym, małym zbiorze. Stan prawny to dzień 31.12.2026."""

    stan_prawny: date

    def __init__(self) -> None:
        self.stan_prawny = date(2026, 12, 31)

    def wartosc(self, klucz: str, dzien: date) -> Wartosc:
        wersje = _WARTOSCI[klucz]
        okna = tuple(wersja.okno for wersja in wersje)
        indeks = _indeks(okna, dzien)
        if indeks is None:
            raise _brak(klucz, okna, dzien)
        return wersje[indeks]

    def wartosci(self, klucz: str, okres: Okres) -> tuple[Wartosc, ...]:
        wersje = _WARTOSCI[klucz]
        okna = tuple(wersja.okno for wersja in wersje)
        kolejne: list[Wartosc] = []
        dzien = okres.od
        for wersja in wersje:
            okno = wersja.okno
            if okno.do is not None and okno.do < dzien:
                continue
            if okno.od > okres.do:
                break
            if okno.od > dzien:
                raise _brak(klucz, okna, dzien)
            kolejne.append(wersja)
            if okno.do is None or okno.do >= okres.do:
                return tuple(kolejne)
            dzien = dzien_po(okno.do)
        raise _brak(klucz, okna, dzien)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        tabela = _TABELE[klucz]
        if not tabela.okno.zawiera(dzien):
            raise _brak(klucz, (tabela.okno,), dzien)
        return tabela

    def termin(self, klucz: str, zdarzenie: date, wersja_na: date | None = None) -> Termin:
        nazwa, wersje = _TERMINY[klucz]
        okna = tuple(okno for okno, _ in wersje)
        dzien_wersji = zdarzenie if wersja_na is None else wersja_na
        indeks = _indeks(okna, dzien_wersji)
        if indeks is None:
            raise _brak(klucz, okna, dzien_wersji)
        rok, miesiac = _nastepny_miesiac(zdarzenie)
        ustawowy = date(rok, miesiac, wersje[indeks][1])
        dzien = ustawowy
        # Przesunięcie na następny dzień roboczy obejmuje tylko weekend, bez świąt.
        while dzien.weekday() >= 5:
            dzien += timedelta(days=1)
        return Termin(
            klucz=klucz,
            nazwa=nazwa,
            najwczesniej=None,
            dzien_ustawowy=ustawowy,
            dzien=dzien,
            podstawy=(_PODSTAWA,),
        )

    def obowiazuje(self, klucz: str, dzien: date) -> Stosowanie:
        nazwa, okna = _STOSOWANIA[klucz]
        indeks = _indeks(okna, dzien)
        if indeks is None:
            if _poza_zakresem(okna, dzien):
                return Stosowanie(klucz=klucz, nazwa=nazwa, obowiazuje=False, okno=None, podstawy=(_PODSTAWA,))
            raise _brak(klucz, okna, dzien)
        return Stosowanie(klucz=klucz, nazwa=nazwa, obowiazuje=True, okno=okna[indeks], podstawy=(_PODSTAWA,))

    def brzmienie(self, podstawa: Podstawa, dzien: date) -> Brzmienie:
        kandydaci = [b for b in _BRZMIENIA if b.podstawa == podstawa and b.stan_prawny <= dzien]
        if not kandydaci:
            raise Odmowa(
                kod="przepisy.brak_brzmienia",
                komunikat=f"Nie mamy treści {podstawa.eli} {podstawa.jednostka} na dzień {dzien.isoformat()}.",
                co_dalej="Dodaj treść jednostki do zbioru przepisów.",
            )
        return max(kandydaci, key=lambda b: b.stan_prawny)
