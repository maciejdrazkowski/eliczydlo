"""Reguła `pit.data_kosztu`: rok potrącenia kosztu i części kosztu przypadające na lata (art. 22 ust. 5–6b PIT)."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.pit.dane_koszt import DaneKosztu, RodzajKosztu
from eliczydlo.moduly.pit.podstawy import (
    PIT_22_1,
    PIT_22_4,
    PIT_22_5,
    PIT_22_5A,
    PIT_22_5B,
    PIT_22_5C,
    PIT_22_5E,
    PIT_22_6,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_kosztow_ryczalt, brak_nie_osoba
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny, od którego działa ta reguła. Wcześniejsze lata zostają bez reguły, jak w reszcie modułu PIT.
OD = date(2026, 1, 1)

KOD_BRAK_DANYCH = "pit.koszt_brak_danych"
KOD_NIE_KPIR = "pit.rozliczenie_nie_kpir"

# `pit.kwota_ujemna` jest już w regule wydatków, więc tu się go nie powtarza.
KODY_ODMOW: tuple[str, ...] = (KOD_BRAK_DANYCH, KOD_NIE_KPIR)


def data_kosztu_kpir(r: Rachunek, d: DaneKosztu) -> Obliczenie:
    # Przy KPiR rok kosztu zależy od tego, czy firma stale rozdziela koszty na lata, więc brak odpowiedzi to odmowa.
    return _licz(r, d, d.rozliczenie_memorialowe)


def data_kosztu_ksiegi(r: Rachunek, d: DaneKosztu) -> Obliczenie:
    # Księgi rachunkowe rozdzielają koszty na lata z urzędu (art. 22 ust. 5), więc odpowiedzi nie potrzebują.
    return _licz(r, d, True)


def _licz(r: Rachunek, d: DaneKosztu, memorialowe: bool | None) -> Obliczenie:
    if d.kwota < 0:
        # Zwrot kosztu zapisuje się osobno, bo ujemna kwota zmieniłaby rok kosztu po cichu.
        raise Odmowa(
            "pit.kwota_ujemna",
            "Kwota nie może być ujemna.",
            "Wpisz kwotę bez minusa.",
            pole="kwota",
        )
    if not d.w_celu_przychodu:
        return _nie_koszt(r, "Wydatek nie jest w celu przychodu, więc nie jest kosztem uzyskania przychodów.", PIT_22_1)
    match d.rodzaj:
        case RodzajKosztu.ZANIECHANA_INWESTYCJA:
            return _zaniechana(r, d)
        case RodzajKosztu.BEZPOSREDNI | RodzajKosztu.POSREDNI:
            if memorialowe is None:
                raise _brak_danych("rozliczenie_memorialowe", PIT_22_6)
            if not memorialowe:
                # Bez rozdzielania na lata koszt potrąca się w roku poniesienia, w całości.
                return _potracenie(
                    r,
                    d,
                    r.dana("kwota", "Kwota kosztu", d.kwota, Jednostka.ZL),
                    r.dzien.year,
                    "Bez rozdzielania kosztów na lata koszt potrąca się w roku poniesienia.",
                    PIT_22_4,
                )
            if d.rodzaj is RodzajKosztu.BEZPOSREDNI:
                return _bezposredni(r, d)
            return _posredni(r, d)
        case _:
            assert_never(d.rodzaj)


def _zaniechana(r: Rachunek, d: DaneKosztu) -> Obliczenie:
    if d.data_zbycia_inwestycji is None:
        # Koszt zaniechanej inwestycji jest kosztem od razu, ale potrąca się dopiero w dacie zbycia albo likwidacji.
        # Bez tej daty roku potrącenia nie ma, więc w pytanym roku koszt wynosi zero.
        r.ustal(
            "jest_kosztem",
            "Wydatek jest kosztem",
            True,
            "Koszt zaniechanej inwestycji jest kosztem; potrąca się w dacie zbycia albo likwidacji.",
            (PIT_22_5E,),
        )
        r.ustal("data_poniesienia", "Dzień poniesienia kosztu", r.dzien, "Dzień poniesienia z danych.", (PIT_22_5E,))
        koszt = r.zero(
            "koszt_roku", "Koszt pytanego roku", "Zbycie albo likwidacja inwestycji jeszcze nie nastąpiły.", (PIT_22_5E,)
        )
        return r.wynik(koszt)
    return _potracenie(
        r,
        d,
        r.dana("kwota", "Kwota kosztu", d.kwota, Jednostka.ZL),
        d.data_zbycia_inwestycji.year,
        "Koszt zaniechanej inwestycji potrąca się w dacie zbycia albo likwidacji.",
        PIT_22_5E,
    )


def _bezposredni(r: Rachunek, d: DaneKosztu) -> Obliczenie:
    if d.rok_przychodu is None:
        raise _brak_danych("rok_przychodu", PIT_22_5)
    rok_przychodu = d.rok_przychodu
    koniec_roku = date(rok_przychodu, 12, 31)
    kwota = r.dana("kwota", "Kwota kosztu", d.kwota, Jednostka.ZL)
    if r.porownaj_dni(
        "poniesiony_w_roku_przychodu",
        "Koszt poniesiony do końca roku przychodu",
        r.dzien,
        Relacja.NIE_WIEKSZE,
        koniec_roku,
        (PIT_22_5,),
    ):
        return _potracenie(
            r, d, kwota, rok_przychodu, "Koszt poniesiony w roku przychodu potrąca się w roku przychodu.", PIT_22_5
        )
    granica = _granica(r, d, koniec_roku)
    if r.porownaj_dni(
        "poniesiony_do_granicy",
        "Koszt poniesiony przed zamknięciem roku",
        r.dzien,
        Relacja.NIE_WIEKSZE,
        granica,
        (PIT_22_5A, PIT_22_5B),
    ):
        return _potracenie(
            r,
            d,
            kwota,
            rok_przychodu,
            "Koszt poniesiony po roku przychodu, a przed zamknięciem roku, potrąca się w roku przychodu.",
            PIT_22_5A,
        )
    return _potracenie(
        r,
        d,
        kwota,
        rok_przychodu + 1,
        "Koszt poniesiony po zamknięciu roku przychodu potrąca się w roku następnym.",
        PIT_22_5B,
    )


def _granica(r: Rachunek, d: DaneKosztu, koniec_roku: date) -> date:
    termin = r.termin("pit.koszt_po_roku", koniec_roku)
    # Wcześniejszy z dnia zamknięcia i terminu zeznania: po pierwszym z nich koszt nie wchodzi już w rok przychodu.
    granica = termin.dzien if d.data_zamkniecia is None else min(d.data_zamkniecia, termin.dzien)
    r.ustal(
        "granica",
        "Ostatni dzień na zaliczenie do roku przychodu",
        granica,
        "Wcześniejszy z dnia zamknięcia roku i terminu zeznania.",
        (PIT_22_5A,),
    )
    return granica


def _posredni(r: Rachunek, d: DaneKosztu) -> Obliczenie:
    okres = d.okres
    if okres is None or okres.od.year == okres.do.year:
        return _potracenie(
            r,
            d,
            r.dana("kwota", "Kwota kosztu", d.kwota, Jednostka.ZL),
            r.dzien.year,
            "Koszt okresu mieszczącego się w jednym roku potrąca się w roku poniesienia, w całości.",
            PIT_22_5C,
        )
    kwota = r.dana("kwota", "Kwota kosztu", d.kwota, Jednostka.ZL)
    pierwszy_rok = max(okres.od.year, r.dzien.year)
    if pierwszy_rok >= okres.do.year:
        # Koszt poniesiony w roku, w którym okres się kończy, przypada w całości na ten rok.
        return _potracenie(
            r,
            d,
            kwota,
            pierwszy_rok,
            "Koszt poniesiony w roku, w którym okres się kończy, potrąca się w tym roku, w całości.",
            PIT_22_5C,
        )
    return _podzial(r, d, kwota, okres, pierwszy_rok)


def _podzial(r: Rachunek, d: DaneKosztu, kwota: Kwota, okres: Okres, pierwszy_rok: int) -> Obliczenie:
    ostatni_rok = okres.do.year
    dni_okresu = r.dni("dni_okresu", "Dni całego okresu", okres, (PIT_22_5C,))
    czesci: list[Kwota] = []
    for rok in range(pierwszy_rok, ostatni_rok):
        # Pierwszy rok części bierze też dni z lat wcześniejszych, bo tamte koszty przypadły na poniesienie w tym roku.
        zakres = Okres(okres.od, date(rok, 12, 31)) if rok == pierwszy_rok else Okres.rok(rok)
        dni_roku = r.dni(f"dni_roku.{rok}", f"Dni przypadające na rok {rok}", zakres, (PIT_22_5C,))
        iloczyn = r.iloczyn(f"iloczyn.{rok}", f"Kwota razy dni roku {rok}", kwota, dni_roku, przepisy=(PIT_22_5C,))
        surowa = r.iloraz(
            f"czesc_surowa.{rok}", f"Część roku {rok} przed zaokrągleniem", iloczyn, dni_okresu, przepisy=(PIT_22_5C,)
        )
        czesci.append(
            r.zaokraglij(f"czesc.{rok}", f"Część roku {rok}", surowa, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_22_5C,))
        )
    # Ostatni rok dostaje resztę, żeby części zsumowały się co do grosza.
    czesci.append(r.roznica(f"czesc.{ostatni_rok}", f"Część roku {ostatni_rok}", kwota, *czesci, przepisy=(PIT_22_5C,)))
    r.ustal(
        "jest_kosztem",
        "Wydatek jest kosztem",
        True,
        "Koszt okresu dzieli się na lata proporcjonalnie do dni okresu.",
        (PIT_22_5C,),
    )
    r.ustal("data_poniesienia", "Dzień poniesienia kosztu", r.dzien, "Dzień poniesienia z danych.", (PIT_22_5C,))
    r.ustal("rok_potracenia", "Rok odliczenia", str(pierwszy_rok), "Pierwszy rok części kosztu.", (PIT_22_5C,))
    indeks = d.rok - pierwszy_rok
    if 0 <= indeks < len(czesci):
        koszt = r.suma("koszt_roku", "Koszt pytanego roku", czesci[indeks], przepisy=(PIT_22_5C,))
    else:
        koszt = r.zero("koszt_roku", "Koszt pytanego roku", f"Okres nie obejmuje roku {d.rok}.", (PIT_22_5C,))
    return r.wynik(koszt)


def _potracenie(r: Rachunek, d: DaneKosztu, kwota: Kwota, rok: int, opis: str, podstawa: Podstawa) -> Obliczenie:
    r.ustal("jest_kosztem", "Wydatek jest kosztem", True, opis, (podstawa,))
    r.ustal("data_poniesienia", "Dzień poniesienia kosztu", r.dzien, "Dzień poniesienia z danych.", (podstawa,))
    r.ustal("rok_potracenia", "Rok odliczenia", str(rok), f"Koszt potrąca się w roku {rok}.", (podstawa,))
    if d.rok == rok:
        koszt = r.suma("koszt_roku", "Koszt pytanego roku", kwota, przepisy=(podstawa,))
    else:
        koszt = r.zero(
            "koszt_roku", "Koszt pytanego roku", f"Koszt potrąca się w roku {rok}, nie w {d.rok}.", (podstawa,)
        )
    return r.wynik(koszt)


def _nie_koszt(r: Rachunek, powod: str, podstawa: Podstawa) -> Obliczenie:
    r.ustal("jest_kosztem", "Wydatek jest kosztem", False, powod, (podstawa,))
    r.ustal("data_poniesienia", "Dzień poniesienia kosztu", r.dzien, "Dzień poniesienia z danych.", (podstawa,))
    koszt = r.zero("koszt_roku", "Koszt pytanego roku", powod, (podstawa,))
    return r.wynik(koszt)


def _brak_danych(pole: str, podstawa: Podstawa) -> Odmowa:
    # Brak odpowiedzi nie może stać się zerem ani „nie”, bo od niego zależy rok odliczenia.
    return Odmowa(
        KOD_BRAK_DANYCH,
        "Brakuje danych do ustalenia roku kosztu.",
        "Uzupełnij wskazane pole.",
        pole=pole,
        przepisy=(podstawa,),
    )


# Spółka z o.o. płaci CIT, a ryczałt nie liczy kosztów, więc tylko JDG i spółka cywilna mają koszty na PIT.
DATA_KOSZTU = Wybor[DaneKosztu](
    klucz="pit.data_kosztu",
    od=OD,
    wiersze=(
        Wiersz(
            Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KPIR,)),
            data_kosztu_kpir,
            Okno(OD, None),
        ),
        Wiersz(
            Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
            data_kosztu_ksiegi,
            Okno(OD, None),
        ),
        brak_kosztow_ryczalt(OD),
        brak_nie_osoba(OD),
    ),
)

WYBORY: tuple[Wybor[DaneKosztu], ...] = (DATA_KOSZTU,)
