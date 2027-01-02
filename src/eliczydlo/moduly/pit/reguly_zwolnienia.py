"""Zwolnienie przychodów z pkt 152 do 154 art. 21 ust. 1 i koszty z pracy przy zwolnieniu, dla każdej formy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_zwolnienia import (
    DaneKosztowPracowniczych,
    DaneZwolnienia,
    Plec,
    Powrot,
    PrzychodDnia,
    Rodzina,
    Senior,
)
from eliczydlo.moduly.pit.podstawy import (
    PIT_21_1,
    PIT_21_1_152,
    PIT_21_1_153,
    PIT_21_1_154,
    PIT_21_43,
    PIT_21_44,
    PIT_22_3B,
    PIT_23_1_31,
    PIT_23_10,
)
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba, brak_spolka, f_osoba
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Zwolnienie z pkt 152 do 154 działa od 9 stycznia 2025 r. (DU/2025/163), koszty przy zwolnieniu od 1 kwietnia 2026 r.
OD = date(2025, 1, 9)
OD_KOSZTY = date(2026, 4, 1)

KODY_ODMOW: tuple[str, ...] = (
    "pit.zwolnienie_brak_odpowiedzi",
    "pit.zwolnienie_u_platnikow_ponad_limit",
)


def zwolnienie_przychodow(r: Rachunek, d: DaneZwolnienia) -> Obliczenie:
    # Limit roczny z art. 21 ust. 44 czyta się z ostatniego dnia roku, bo zwolnienie liczy się za cały rok.
    limit = r.przepis("rdzen.limit_przychodow_zwolnionych", date(r.dzien.year, 12, 31))
    # Kwota zwolniona u płatników zajmuje część wspólnego limitu, więc większa od limitu jest błędem zapisu.
    if d.zwolnione_u_platnikow > limit.wartosc:
        raise Odmowa(
            "pit.zwolnienie_u_platnikow_ponad_limit",
            "Kwota zwolniona u płatników przekracza roczny limit.",
            "Nadwyżkę wykaż w zeznaniu jako przychód opodatkowany i wpisz tu kwotę do limitu.",
            pole="zwolnione_u_platnikow",
            przepisy=(PIT_21_44,),
        )
    u_platnikow = r.dana(
        "zwolnione_u_platnikow", "Zwolnione u płatników w roku", d.zwolnione_u_platnikow, Jednostka.ZL
    )
    pozostalo = r.roznica(
        "pozostalo_przed_tytulami", "Limit pozostały po kwotach u płatników", limit, u_platnikow,
        przepisy=(PIT_21_44,),
    )
    przychod = _przychod(r, "przychod", "Przychód z działalności w roku", d.przychody)
    # Ujemny przychód roku, np. po stornie, nie daje żadnego zwolnienia.
    zero = r.zero("zero", "Zero", "Ujemny przychód roku daje zwolnienie 0.", (PIT_21_1,))
    niezwolniony = r.wieksza(
        "przychod_niezwolniony", "Przychód roku, nie mniej niż zero", przychod, zero, przepisy=(PIT_21_1,)
    )

    prawo_powrot = _prawo_powrotu(r, d.powrot)
    prawo_rodziny = _prawo_rodziny(r, d.rodzina)
    prawo_seniora, wiek = _prawo_seniora(r, d.senior)

    zw_powrot = _tytul(
        r, "zwolnione_powrot", "Zwolnienie po powrocie", prawo_powrot, (PIT_21_1_152,), niezwolniony, pozostalo
    )
    niezwolniony = r.roznica(
        "przychod_po_powrocie", "Przychód jeszcze niezwolniony po powrocie", niezwolniony, zw_powrot,
        przepisy=(PIT_21_44,),
    )
    pozostalo = r.roznica(
        "limit_po_powrocie", "Limit pozostały po powrocie", pozostalo, zw_powrot, przepisy=(PIT_21_44,)
    )

    zw_rodziny = _tytul(
        r, "zwolnione_rodzina", "Zwolnienie rodzinne", prawo_rodziny, (PIT_21_1_153,), niezwolniony, pozostalo
    )
    niezwolniony = r.roznica(
        "przychod_po_rodzinie", "Przychód jeszcze niezwolniony po rodzinie", niezwolniony, zw_rodziny,
        przepisy=(PIT_21_44,),
    )
    pozostalo = r.roznica(
        "limit_po_rodzinie", "Limit pozostały po rodzinie", pozostalo, zw_rodziny, przepisy=(PIT_21_44,)
    )

    # Senior dostaje tylko przychody z dnia po ukończeniu wieku, a nie z samego dnia urodzin.
    if prawo_seniora and wiek is not None:
        po_wieku = _przychod(
            r, "przychod_po_wieku", "Przychód z dnia po ukończeniu wieku",
            tuple(pozycja for pozycja in d.przychody if pozycja.dzien > wiek),
        )
    else:
        po_wieku = r.zero(
            "przychod_po_wieku", "Przychód po ukończeniu wieku", "Brak tytułu seniora.", (PIT_21_1_154,)
        )
    zw_seniora = _tytul(
        r, "zwolnione_senior", "Zwolnienie seniora", prawo_seniora, (PIT_21_1_154,), po_wieku, niezwolniony,
        pozostalo,
    )

    prawo = prawo_powrot or prawo_rodziny or prawo_seniora
    r.ustal(
        "prawo", "Prawo do zwolnienia", prawo, "Zwolnienie przysługuje, gdy choć jeden tytuł ma prawo.",
        (PIT_21_44,),
    )
    zwolnione_dzialalnosc = r.suma(
        "zwolnione_dzialalnosc", "Zwolnienie z działalności łącznie", zw_powrot, zw_rodziny, zw_seniora,
        przepisy=(PIT_21_44,),
    )
    limit_pozostaly = r.roznica(
        "limit_pozostaly", "Limit pozostały po zwolnieniu", pozostalo, zw_seniora, przepisy=(PIT_21_44,)
    )
    return r.wynik(zw_powrot, zw_rodziny, zw_seniora, zwolnione_dzialalnosc, limit_pozostaly)


def _przychod(r: Rachunek, klucz: str, nazwa: str, przychody: tuple[PrzychodDnia, ...]) -> Kwota:
    # Dni sumuje się w Decimal osobno dla każdego udziału. Dopiero suma dzieli się przez udział i zaokrągla do grosza.
    sumy: dict[tuple[int, int], Decimal] = {}
    for pozycja in przychody:
        udzial = (pozycja.udzial_licznik, pozycja.udzial_mianownik)
        sumy[udzial] = sumy.get(udzial, Decimal(0)) + pozycja.kwota
    czesci: list[Kwota] = []
    for (licznik, mianownik), suma in sumy.items():
        baza = f"{klucz}.{licznik}_{mianownik}"
        kwota = r.dana(f"{baza}.suma", f"Suma przychodów w udziale {licznik}/{mianownik}", suma, Jednostka.ZL)
        udzial_licznik = r.dana(f"{baza}.licznik", "Licznik udziału", Decimal(licznik), Jednostka.ULAMEK)
        udzial_mianownik = r.dana(f"{baza}.mianownik", "Mianownik udziału", Decimal(mianownik), Jednostka.ULAMEK)
        iloczyn = r.iloczyn(f"{baza}.iloczyn", "Suma razy licznik", kwota, udzial_licznik, przepisy=(PIT_21_1,))
        iloraz = r.iloraz(
            f"{baza}.iloraz", "Wynik podzielony przez mianownik", iloczyn, udzial_mianownik, przepisy=(PIT_21_1,)
        )
        czesci.append(
            r.zaokraglij(baza, "Udział w przychodzie do grosza", iloraz, Zaokraglenie.GROSZ_OD_POLOWY, (PIT_21_1,))
        )
    return r.suma(klucz, nazwa, *czesci, przepisy=(PIT_21_1,))


def _tytul(
    r: Rachunek, klucz: str, nazwa: str, prawo: bool, podstawy: tuple[Podstawa, ...],
    pierwsza: Kwota, *dalsze: Kwota,
) -> Kwota:
    # Tytuł bierze najwyżej tyle, ile zostało przychodu i limitu. Bez prawa nie bierze nic.
    if not prawo:
        return r.zero(klucz, nazwa, "Brak prawa do tego tytułu.", podstawy)
    return r.mniejsza(klucz, nazwa, pierwsza, *dalsze, przepisy=podstawy)


def _prawo_powrotu(r: Rachunek, powrot: Powrot | None) -> bool:
    podstawy = (PIT_21_1_152,)
    if powrot is None:
        return _ustal_prawo(r, "prawo_powrot", "Prawo po powrocie", False, "Nie podano powrotu.", podstawy)
    if powrot.warunki is None:
        raise _brak_odpowiedzi("powrot.warunki", (PIT_21_43,))
    if not powrot.warunki:
        return _ustal_prawo(
            r, "prawo_powrot", "Prawo po powrocie", False, "Warunki z ust. 43 nie są spełnione.",
            (PIT_21_1_152, PIT_21_43),
        )
    # Rok pierwszy to rok przeniesienia albo następny, a numer roku liczy się od niego.
    pierwszy = powrot.rok_przeniesienia + 1 if powrot.od_nastepnego_roku else powrot.rok_przeniesienia
    rok = r.dzien.year
    if rok < pierwszy:
        return _ustal_prawo(
            r, "prawo_powrot", "Prawo po powrocie", False,
            "Rok zeznania jest przed pierwszym rokiem zwolnienia.", podstawy,
        )
    numer = r.dana("powrot.numer_roku", "Numer roku od powrotu", Decimal(rok - pierwszy + 1), Jednostka.LATA)
    lata = r.przepis("rdzen.ulga_powrot_lata")
    return r.porownaj(
        "powrot_w_okresie", "Rok mieści się w okresie zwolnienia po powrocie", numer, Relacja.NIE_WIEKSZE, lata,
        przepisy=podstawy,
    )


def _prawo_rodziny(r: Rachunek, rodzina: Rodzina | None) -> bool:
    podstawy = (PIT_21_1_153,)
    if rodzina is None:
        return _ustal_prawo(r, "prawo_rodzina", "Prawo rodzinne", False, "Nie podano liczby dzieci.", podstawy)
    liczba = r.dana("rodzina.liczba_dzieci", "Liczba dzieci", Decimal(rodzina.liczba_dzieci), Jednostka.SZTUKI)
    minimum = r.przepis("pit.zwolnienie_rodzina_dzieci")
    return r.porownaj(
        "rodzina_dzieci", "Co najmniej czworo dzieci", liczba, Relacja.NIE_MNIEJSZE, minimum, przepisy=podstawy,
    )


def _prawo_seniora(r: Rachunek, senior: Senior | None) -> tuple[bool, date | None]:
    podstawy = (PIT_21_1_154,)
    if senior is None:
        return _ustal_prawo(r, "prawo_senior", "Prawo seniora", False, "Nie podano seniora.", podstawy), None
    lata = r.przepis(_klucz_wieku(senior.plec))
    # Dzień ukończenia wieku zapisuje się zawsze, także gdy senior nie ma prawa.
    wiek = r.przesun("wiek", "Dzień ukończenia wieku", senior.data_urodzenia, lata, podstawy)
    if senior.ubezpieczony is None:
        raise _brak_odpowiedzi("senior.ubezpieczony", podstawy)
    if senior.pobiera_swiadczenie is None:
        raise _brak_odpowiedzi("senior.pobiera_swiadczenie", podstawy)
    prawo = senior.ubezpieczony and not senior.pobiera_swiadczenie
    return (
        _ustal_prawo(
            r, "prawo_senior", "Prawo seniora", prawo,
            "Senior podlega ubezpieczeniom i nie pobiera emerytury ani renty.", podstawy,
        ),
        wiek,
    )


def _klucz_wieku(plec: Plec) -> str:
    match plec:
        case Plec.KOBIETA:
            return "rdzen.wiek_ulgi_seniora_kobiety"
        case Plec.MEZCZYZNA:
            return "rdzen.wiek_ulgi_seniora_mezczyzny"
        case _:
            assert_never(plec)


def _ustal_prawo(
    r: Rachunek, klucz: str, nazwa: str, prawo: bool, opis: str, podstawy: tuple[Podstawa, ...]
) -> bool:
    r.ustal(klucz, nazwa, prawo, opis, podstawy)
    return prawo


def _brak_odpowiedzi(pole: str, podstawy: tuple[Podstawa, ...]) -> Odmowa:
    return Odmowa(
        "pit.zwolnienie_brak_odpowiedzi",
        "Brakuje odpowiedzi, od której zależy zwolnienie.",
        "Uzupełnij wskazane pole.",
        pole=pole,
        przepisy=podstawy,
    )


def koszty_przy_zwolnieniu(r: Rachunek, d: DaneKosztowPracowniczych) -> Obliczenie:
    # Zwolnione większe od przychodu to błąd zapisu, a nie wynik: opodatkowana część nie może być ujemna.
    if d.zwolnione > d.przychod:
        raise Odmowa(
            "pit.kwota_ujemna",
            "Przychód zwolniony nie może być większy od przychodu z pracy lub zlecenia.",
            "Popraw kwotę zwolnioną albo przychód.",
            pole="zwolnione",
        )
    # Zwolnienie nie przekracza rocznego limitu z art. 21 ust. 44; nadwyżka zostaje w przychodzie opodatkowanym.
    limit = r.przepis("rdzen.limit_przychodow_zwolnionych", date(r.dzien.year, 12, 31))
    przychod = r.dana("przychod", "Przychód z pracy lub zlecenia", d.przychod, Jednostka.ZL)
    zwolnione = r.dana("zwolnione", "Przychód zwolniony od podatku", d.zwolnione, Jednostka.ZL)
    koszty = r.dana("koszty", "Koszty z pracy lub zlecenia", d.koszty, Jednostka.ZL)
    zwolnione_do_limitu = r.mniejsza(
        "zwolnione_do_limitu", "Przychód zwolniony, najwyżej do limitu rocznego", zwolnione, limit,
        przepisy=(PIT_21_44,),
    )
    opodatkowane = r.roznica(
        "opodatkowane", "Przychód opodatkowany", przychod, zwolnione_do_limitu, przepisy=(PIT_21_44,),
    )
    # Koszty nie są wyłączone z art. 23 ust. 1 pkt 31, bo ust. 10 wyłącza je z tego wyłączenia; art. 22 ust. 3b
    # ogranicza je do części opodatkowanej.
    koszty_uznane = r.mniejsza(
        "koszty_uznane", "Koszty uznane do wysokości przychodu opodatkowanego", koszty, opodatkowane,
        przepisy=(PIT_22_3B, PIT_23_1_31, PIT_23_10),
    )
    return r.wynik(opodatkowane, koszty_uznane)


def _koszty_tylko_skala(od: date, opodatkowanie: Opodatkowanie) -> Brak:
    # Koszty z pracy i zlecenia rozlicza się tylko na skali, więc przy liniowym i ryczałcie program ich nie liczy.
    return Brak(
        gdy=Gdy(opodatkowanie=(opodatkowanie,)),
        stan=Stan.NIE_DOTYCZY,
        kod="pit.koszty_pracownicze_tylko_skala",
        komunikat="Koszty z pracy i zlecenia rozlicza się na skali.",
        co_dalej="Nic nie trzeba robić.",
        okno=Okno(od, None),
    )


ZWOLNIENIE_PRZYCHODOW = Wybor[DaneZwolnienia](
    klucz="pit.zwolnienie_przychodow",
    od=OD,
    wiersze=f_osoba(OD, zwolnienie_przychodow, zwolnienie_przychodow, zwolnienie_przychodow),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

KOSZTY_PRZY_ZWOLNIENIU = Wybor[DaneKosztowPracowniczych](
    klucz="pit.koszty_przy_zwolnieniu",
    od=OD_KOSZTY,
    wiersze=(
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA,)), koszty_przy_zwolnieniu, Okno(OD_KOSZTY, None)),
        _koszty_tylko_skala(OD_KOSZTY, Opodatkowanie.LINIOWY),
        _koszty_tylko_skala(OD_KOSZTY, Opodatkowanie.RYCZALT),
        brak_spolka(OD_KOSZTY),
        brak_nie_osoba(OD_KOSZTY),
    ),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneZwolnienia] | Wybor[DaneKosztowPracowniczych], ...] = (
    ZWOLNIENIE_PRZYCHODOW,
    KOSZTY_PRZY_ZWOLNIENIU,
)
