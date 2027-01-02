"""Granice roku obrotowego: reguła sprawdza, który dzień kończy rok, i zapisuje ustalenia do śladu."""

from __future__ import annotations

import calendar
from datetime import date
from typing import assert_never

from eliczydlo.moduly.ksiegi.dane_okres import DaneRoku, PodstawaZamkniecia, RodzajOkresu
from eliczydlo.moduly.ksiegi.podstawy import (
    ROK,
    ROK_CIT,
    ROK_KALENDARZOWY,
    ROK_LACZONY_BEZ_CIT,
    ROK_LACZONY_CIT,
    ROK_LIKWIDACJI,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import dzien_przed
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie

type P = tuple[Podstawa, ...]

_KOMUNIKAT_POLA = "Dla tego rodzaju roku obrotowego brakuje daty albo podana jest zbędna."
_CO_DALEJ_POLA = "Uzupełnij początek przyjętego roku albo przyczynę zamknięcia ksiąg."
_CO_DALEJ_KONIEC = "Popraw ostatni dzień roku albo wybierz inny rodzaj okresu."


def dodaj_miesiace(dzien: date, miesiace: int) -> date:
    # Dzień ucina się do końca miesiąca, więc 31.01 plus miesiąc to koniec lutego, a nie początek marca.
    rok, miesiac = divmod(dzien.year * 12 + dzien.month - 1 + miesiace, 12)
    miesiac += 1
    return date(rok, miesiac, min(dzien.day, calendar.monthrange(rok, miesiac)[1]))


def koniec_miesiaca(dzien: date) -> date:
    return date(dzien.year, dzien.month, calendar.monthrange(dzien.year, dzien.month)[1])


def granice_roku(r: Rachunek, d: DaneRoku) -> Obliczenie:
    _sprawdz_pola(d)
    match d.rodzaj:
        case RodzajOkresu.ZWYKLY:
            _zwykly(r, d)
        case RodzajOkresu.PIERWSZY:
            _pierwszy(r, d)
        case RodzajOkresu.PIERWSZY_POLACZONY:
            _pierwszy_polaczony(r, d)
        case RodzajOkresu.PO_ZMIANIE:
            _po_zmianie(r, d)
        case RodzajOkresu.KONIEC_KSIAG:
            _koniec_ksiag(r, d)
        case _:
            assert_never(d.rodzaj)
    r.ustal("granice_zgodne", "Granice roku zgodne z przepisem", True, "Granice roku zgadzają się z przepisem.", (ROK,))
    return r.wynik()


def _sprawdz_pola(d: DaneRoku) -> None:
    # Przyjęty początek jest potrzebny tylko w pierwszym roku, a przyczyna tylko przy zakończeniu ksiąg.
    przyjety = d.rodzaj in (RodzajOkresu.PIERWSZY, RodzajOkresu.PIERWSZY_POLACZONY)
    if przyjety != (d.przyjety_od is not None):
        raise _odmowa_pola("przyjety_od")
    koniec = d.rodzaj is RodzajOkresu.KONIEC_KSIAG
    if koniec != (d.podstawa_zamkniecia is not None):
        raise _odmowa_pola("podstawa_zamkniecia")
    if d.koniec_przed_skroceniem is not None and not koniec:
        raise _odmowa_pola("koniec_przed_skroceniem")


def _odmowa_pola(pole: str) -> Odmowa:
    return Odmowa("ksiegi.okres_pola", _KOMUNIKAT_POLA, _CO_DALEJ_POLA, pole=pole, przepisy=(ROK,))


def _zwykly(r: Rachunek, d: DaneRoku) -> None:
    od = d.okres.od
    if od.day != 1:
        raise _zle_granice(
            "okres.od",
            f"Rok obrotowy ma zaczynać się pierwszego dnia miesiąca, a podano {od:%d.%m.%Y}.",
            "Popraw pierwszy dzień roku.",
            (ROK,),
        )
    _sprawdz_poczatek(r, od, "okres.od", po_zmianie=False)
    nastepny = r.przesun(
        "rok_nastepny", "Początek roku następnego", od, r.przepis("ksiegi.rok_obrotowy_miesiace"), (ROK,)
    )
    _koniec_roku(r, d.okres.do, dzien_przed(nastepny), (ROK,))


def _pierwszy(r: Rachunek, d: DaneRoku) -> None:
    przyjety = _przyjety(d)
    _sprawdz_poczatek(r, przyjety, "przyjety_od", po_zmianie=False)
    nastepny = r.przesun(
        "przyjety_rok_nastepny",
        "Początek roku następnego po przyjętym",
        przyjety,
        r.przepis("ksiegi.rok_obrotowy_miesiace"),
        (ROK,),
    )
    if not przyjety <= d.okres.od < nastepny:
        raise _zle_granice(
            "okres.od",
            f"Rok obrotowy ma mieścić się w przyjętym roku od {przyjety:%d.%m.%Y}, a zaczyna się {d.okres.od:%d.%m.%Y}.",
            "Popraw pierwszy dzień albo początek przyjętego roku.",
            (ROK,),
        )
    _koniec_roku(r, d.okres.do, dzien_przed(nastepny), (ROK,))


def _laczenie(r: Rachunek) -> P:
    # Art. 8 CIT dotyczy tylko podatnika CIT, a spółka cywilna i JDG łączą rok według ustawy o rachunkowości.
    if r.cechy.opodatkowanie in (Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI):
        return ROK_LACZONY_CIT
    return ROK_LACZONY_BEZ_CIT


def _pierwszy_polaczony(r: Rachunek, d: DaneRoku) -> None:
    przyjety = _przyjety(d)
    laczenie = _laczenie(r)
    if (przyjety.month, przyjety.day) != (1, 1):
        raise Odmowa(
            "ksiegi.laczenie_tylko_kalendarzowy",
            "Pierwszy rok wolno połączyć z następnym tylko przy roku kalendarzowym.",
            "Wybierz pierwszy rok bez łączenia.",
            pole="przyjety_od",
            przepisy=laczenie,
        )
    rok_miesiace = r.przepis("ksiegi.rok_obrotowy_miesiace")
    druga_polowa = r.przesun(
        "poczatek_drugiej_polowy",
        "Początek drugiej połowy przyjętego roku",
        przyjety,
        r.przepis("ksiegi.polowa_roku_miesiace"),
        laczenie,
    )
    koniec_przyjetego = r.przesun(
        "przyjety_rok_nastepny", "Początek roku następnego po przyjętym", przyjety, rok_miesiace, (ROK,)
    )
    # Rok łączony trwa dwa przyjęte lata, więc jego koniec liczy się od początku roku po przyjętym.
    nastepny = r.przesun(
        "rok_laczony_nastepny",
        "Początek roku następnego po roku łączonym",
        koniec_przyjetego,
        rok_miesiace,
        laczenie,
    )
    if not druga_polowa <= d.okres.od < koniec_przyjetego:
        raise Odmowa(
            "ksiegi.nie_druga_polowa",
            f"Łączyć z następnym rokiem wolno tylko okres rozpoczęty od {druga_polowa:%d.%m.%Y} "
            f"do {dzien_przed(koniec_przyjetego):%d.%m.%Y}.",
            "Wybierz pierwszy rok bez łączenia.",
            pole="okres.od",
            przepisy=laczenie,
        )
    _koniec_roku(r, d.okres.do, dzien_przed(nastepny), laczenie)


def _po_zmianie(r: Rachunek, d: DaneRoku) -> None:
    od, do = d.okres.od, d.okres.do
    _sprawdz_poczatek(r, od, "okres.od", po_zmianie=True)
    if od.day != 1:
        raise _zle_granice(
            "okres.od",
            f"Rok po zmianie ma zaczynać się pierwszego dnia miesiąca, a podano {od:%d.%m.%Y}.",
            "Popraw pierwszy dzień roku.",
            (ROK_CIT,),
        )
    if do != koniec_miesiaca(do):
        raise _zle_granice(
            "okres.do",
            f"Rok po zmianie ma kończyć się ostatniego dnia miesiąca, a podano {do:%d.%m.%Y}.",
            "Popraw ostatni dzień roku.",
            (ROK_CIT,),
        )
    rok_miesiace = r.przepis("ksiegi.rok_obrotowy_miesiace")
    najdluzej = r.przepis("ksiegi.rok_po_zmianie_najwyzej")
    najkrotszy_koniec = dzien_przed(
        r.przesun("po_zmianie_rok_krotki", "Koniec roku po zmianie trwającego 12 miesięcy", od, rok_miesiace, (ROK_CIT,))
    )
    najdluzszy_koniec = dzien_przed(
        r.przesun(
            "po_zmianie_rok_dlugi",
            "Koniec roku po zmianie trwającego najwyżej tyle miesięcy, ile podaje przepis",
            od,
            najdluzej,
            (ROK_CIT,),
        )
    )
    if not najkrotszy_koniec < do <= najdluzszy_koniec:
        raise _zle_granice(
            "okres.do",
            f"Rok po zmianie ma być dłuższy niż 12 miesięcy i nie dłuższy niż {najdluzej.wartosc} miesięcy, "
            f"a podano koniec {do:%d.%m.%Y}.",
            "Popraw ostatni dzień roku.",
            (ROK_CIT,),
        )
    _zapisz_koniec(r, do, (ROK_CIT,))


def _koniec_ksiag(r: Rachunek, d: DaneRoku) -> None:
    od, do = d.okres.od, d.okres.do
    podstawy: P = (
        (ROK_LIKWIDACJI,) if d.podstawa_zamkniecia is PodstawaZamkniecia.OTWARCIE_LIKWIDACJI else (ROK,)
    )
    if do < od:
        raise _zle_granice(
            "okres.do",
            f"Koniec roku nie może być wcześniej niż jego początek {od:%d.%m.%Y}.",
            _CO_DALEJ_KONIEC,
            podstawy,
        )
    if d.koniec_przed_skroceniem is not None:
        # Skrócony rok może mieć więcej niż 12 miesięcy, bo rok łączony i rok po zmianie bywają dłuższe.
        if do > d.koniec_przed_skroceniem:
            raise _zle_granice(
                "okres.do",
                f"Rok obrotowy ma skończyć się {d.koniec_przed_skroceniem:%d.%m.%Y}, a podano {do:%d.%m.%Y}.",
                _CO_DALEJ_KONIEC,
                podstawy,
            )
    else:
        najpozniej = dzien_przed(
            r.przesun("koniec_nowego_roku", "Koniec roku trwającego 12 miesięcy", od, r.przepis("ksiegi.rok_obrotowy_miesiace"), (ROK,))
        )
        if do > najpozniej:
            raise _zle_granice(
                "okres.do",
                f"Rok obrotowy ma skończyć się najpóźniej {najpozniej:%d.%m.%Y}, a podano {do:%d.%m.%Y}.",
                _CO_DALEJ_KONIEC,
                podstawy,
            )
    _zapisz_koniec(r, do, podstawy)


def _sprawdz_poczatek(r: Rachunek, dzien: date, pole: str, *, po_zmianie: bool) -> None:
    # JDG i spółka cywilna mają rok równy kalendarzowemu, więc rok po zmianie i inny początek się w nich nie mieszczą.
    if r.cechy.forma not in (Forma.JDG, Forma.SPOLKA_CYWILNA):
        return
    if po_zmianie or (dzien.month, dzien.day) != (1, 1):
        raise Odmowa(
            "ksiegi.rok_nie_kalendarzowy",
            "Ta forma firmy ma rok obrotowy równy kalendarzowemu.",
            "Podaj początek 1 stycznia.",
            pole=pole,
            przepisy=(ROK_KALENDARZOWY,),
        )


def _przyjety(d: DaneRoku) -> date:
    if d.przyjety_od is None:
        raise ValueError("Pierwszy rok bez przyjętego początku trafił do reguły, a sprawdzenie pól go przepuszcza.")
    return d.przyjety_od


def _koniec_roku(r: Rachunek, do: date, oczekiwany: date, podstawy: P) -> None:
    if do != oczekiwany:
        raise _zle_granice(
            "okres.do",
            f"Rok obrotowy ma skończyć się {oczekiwany:%d.%m.%Y}, a podano {do:%d.%m.%Y}.",
            _CO_DALEJ_KONIEC,
            podstawy,
        )
    _zapisz_koniec(r, do, podstawy)


def _zapisz_koniec(r: Rachunek, koniec: date, podstawy: P) -> None:
    r.ustal("ostatni_dzien", "Ostatni dzień roku obrotowego", koniec, "Rok kończy się tego dnia.", podstawy)


def _zle_granice(pole: str, komunikat: str, co_dalej: str, podstawy: P) -> Odmowa:
    return Odmowa("ksiegi.zle_granice_roku", komunikat, co_dalej, pole=pole, przepisy=podstawy)
