"""Reguły należności ZUS: przedawnienie składek i decyzji osoby trzeciej oraz zwrot nienależnie opłaconych składek."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.zus.dane_naleznosci import DanePrzedawnienia, DaneZwrotu, RodzajNaleznosci
from eliczydlo.moduly.zus.podstawy import (
    SUS_24_4,
    SUS_24_5,
    SUS_24_5A,
    SUS_24_5B,
    SUS_24_5C,
    SUS_24_5D,
    SUS_24_5E,
    SUS_24_5F,
    SUS_24_5G,
    SUS_24_5H,
    SUS_24_6,
    SUS_24_6A,
    SUS_24_6E,
    SUS_24_6G,
    SUS_24_6H,
    USTAWA_2026_1713_ART_2_PKT_1,
    USTAWA_2026_1713_ART_11_PKT_1,
)
from eliczydlo.silnik.odmowa import Odmowa, Podstawa
from eliczydlo.silnik.okres import Okno, Okres, dzien_po
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Przedawnienie i zwrot czyta się z przepisów od tego samego stanu prawnego co pozostałe terminy modułu.
OD = date(2024, 4, 3)

KOD_ZAWIESZENIA_NAKLADAJA_SIE = "zus.zawieszenia_nakladaja_sie"
KOD_ZWROT_PRZEDAWNIONY = "zus.zwrot_przedawniony"

_PODSTAWY_ZAWIESZEN_BIEGU: tuple[Podstawa, ...] = (
    SUS_24_5A,
    SUS_24_5B,
    SUS_24_5E,
    SUS_24_5F,
    SUS_24_5G,
    SUS_24_5H,
    SUS_24_6,
)


def _sprawdz_nakladanie(zawieszenia: tuple[Okres, ...], podstawy: tuple[Podstawa, ...]) -> None:
    # Nakładające się okresy liczyłyby te same dni dwa razy, więc program odmawia i nie łączy ich po cichu.
    posortowane = sorted(zawieszenia, key=lambda okres: okres.od)
    for poprzedni, nastepny in zip(posortowane, posortowane[1:]):
        if nastepny.od <= poprzedni.do:
            raise Odmowa(
                KOD_ZAWIESZENIA_NAKLADAJA_SIE,
                "Okresy zawieszenia się nakładają.",
                "Połącz je w jeden okres.",
                pole="zawieszenia",
                przepisy=podstawy,
            )


def _koniec_biegu(
    r: Rachunek,
    start: date,
    lata: Kwota,
    zawieszenia: tuple[Okres, ...],
    podstawy_lat: tuple[Podstawa, ...],
    podstawy_zawieszen: tuple[Podstawa, ...],
) -> date:
    koniec = r.przesun("koniec_po_latach", "Koniec po latach od początku biegu", start, lata, podstawy_lat)
    for numer, okres in enumerate(sorted(zawieszenia, key=lambda o: o.od)):
        # Zawieszenie zakończone przed startem nie wydłuża biegu, bo bieg jeszcze nie trwał.
        # Ustalenie pokazuje w śladzie, że to zawieszenie nie miało skutku.
        if okres.do < start:
            r.ustal(
                f"zawieszenie_przed_poczatkiem_{numer}",
                "Zawieszenie przed początkiem biegu",
                True,
                "Zawieszenie zakończone przed początkiem biegu go nie wydłuża.",
                podstawy_zawieszen,
            )
            continue
        # Zawieszenie zaczęte po wyliczonym końcu nie wydłuża biegu, bo zawiesza tylko bieg, który trwa.
        if okres.od > koniec:
            r.ustal(
                f"zawieszenie_przed_koncem_{numer}",
                "Zawieszenie przed końcem biegu",
                False,
                "Zawieszenie zaczęte po końcu biegu go nie wydłuża.",
                podstawy_zawieszen,
            )
            continue
        # Do biegu liczy się tylko część zawieszenia od dnia startu, bo wcześniej bieg jeszcze nie trwał.
        dni = r.dni(
            f"zawieszenie_{numer}", "Dni zawieszenia biegu", Okres(max(okres.od, start), okres.do), podstawy_zawieszen
        )
        koniec = r.przesun(f"koniec_{numer}", "Koniec po zawieszeniu", koniec, dni, podstawy_zawieszen)
    return koniec


def _poczatek_przedawnienia(r: Rachunek, d: DanePrzedawnienia) -> date:
    if d.bieg_na_nowo is not None:
        poczatek = d.bieg_na_nowo
        r.ustal(
            "poczatek", "Początek biegu na nowo", poczatek, "Bieg rozpoczął się od nowa po przerwaniu.", (SUS_24_5C,)
        )
    else:
        match d.rodzaj:
            case RodzajNaleznosci.SKLADKI:
                poczatek = dzien_po(d.dzien_odniesienia)
                r.ustal("poczatek", "Początek biegu", poczatek, "Dzień po terminie płatności.", (SUS_24_4,))
            case RodzajNaleznosci.DECYZJA_OSOBY_TRZECIEJ:
                poczatek = r.koniec_roku("poczatek", "Początek biegu", d.dzien_odniesienia, (SUS_24_5D,))
            case _:
                assert_never(d.rodzaj)
    # Zawieszenie obejmujące początek przesuwa go na dzień po końcu, bo bieg w tym czasie nie zaczyna się.
    for numer, okres in enumerate(sorted(d.zawieszenia, key=lambda o: o.od)):
        if okres.od <= poczatek <= okres.do:
            poczatek = dzien_po(okres.do)
            r.ustal(
                f"poczatek_po_zawieszeniu_{numer}",
                "Początek po zawieszeniu",
                poczatek,
                "Bieg nie rozpoczyna się w czasie zawieszenia.",
                _PODSTAWY_ZAWIESZEN_BIEGU,
            )
    return poczatek


def _przedawnienie(r: Rachunek, d: DanePrzedawnienia) -> Obliczenie:
    _sprawdz_nakladanie(d.zawieszenia, _PODSTAWY_ZAWIESZEN_BIEGU)
    if d.zabezpieczona:
        # Zabezpieczenie hipoteką albo zastawem wyłącza przedawnienie. Po terminie egzekucja idzie tylko z przedmiotu.
        r.ustal(
            "nie_przedawnia_sie",
            "Nie przedawnia się",
            True,
            "Zabezpieczona hipoteką albo zastawem. Po upływie terminu egzekucja tylko z przedmiotu zabezpieczenia.",
            (SUS_24_5,),
        )
        return r.wynik()
    poczatek = _poczatek_przedawnienia(r, d)
    lata = r.przepis("zus.przedawnienie_lata", d.dzien_odniesienia, jako="przedawnienie_lat")
    koniec = _koniec_biegu(r, poczatek, lata, d.zawieszenia, (SUS_24_4,), _PODSTAWY_ZAWIESZEN_BIEGU)
    r.ustal(
        "koniec", "Ostatni dzień przed przedawnieniem", koniec, "Po tym dniu należność jest przedawniona.", (SUS_24_4,)
    )
    r.porownaj_dni("przedawnione", "Przedawnione", d.na_dzien, Relacja.WIEKSZE, koniec, (SUS_24_4,))
    return r.wynik()


def _zwrot(r: Rachunek, d: DaneZwrotu, kolejnosc: str, podstawy_kolejnosci: tuple[Podstawa, ...]) -> Obliczenie:
    _sprawdz_nakladanie(d.zawieszenia, (SUS_24_6H,))
    start = d.zawiadomiono if d.zawiadomiono is not None else d.oplacono
    r.ustal(
        "poczatek",
        "Początek przedawnienia zwrotu",
        start,
        "Od zawiadomienia, a bez niego od opłacenia składek.",
        (SUS_24_6G,),
    )
    lata = r.przepis("zus.zwrot_przedawnienie_lata", start, jako="zwrot_przedawnienie_lat")
    koniec = _koniec_biegu(r, start, lata, d.zawieszenia, (SUS_24_6G,), (SUS_24_6H,))
    r.ustal(
        "koniec", "Ostatni dzień przed przedawnieniem zwrotu", koniec, "Po tym dniu zwrot się przedawnia.", (SUS_24_6G,)
    )
    przedawnione = r.porownaj_dni("przedawnione", "Przedawnione", d.na_dzien, Relacja.WIEKSZE, koniec, (SUS_24_6G,))
    # Wniosek złożony do końca biegu zachowuje prawo do zwrotu, więc późniejszy dzień odczytu nie odmawia zwrotu.
    wniosek_w_biegu = d.wniosek is not None and d.wniosek <= koniec
    r.ustal(
        "wniosek_w_biegu",
        "Wniosek złożony przed końcem biegu",
        wniosek_w_biegu,
        "Wniosek o zwrot wpłynął do końca biegu, więc zwrot po tym dniu nie przepada.",
        (SUS_24_6G,),
    )
    if przedawnione and not wniosek_w_biegu:
        raise Odmowa(
            KOD_ZWROT_PRZEDAWNIONY,
            "Prawo do zwrotu się przedawniło.",
            "Sprawdź, czy ZUS wydał decyzję zawieszającą bieg.",
            pole="oplacono",
            przepisy=(SUS_24_6G,),
        )
    if d.wniosek is not None:
        termin = r.termin("zus.termin_zwrotu_skladek", d.wniosek)
        # Zwrot po terminie to zwrot późniejszy niż termin. Gdy zwrotu brak, liczy się dzień sprawdzenia.
        po_terminie = d.zwrocono > termin.dzien if d.zwrocono is not None else d.na_dzien > termin.dzien
        if po_terminie:
            r.ustal(
                "oprocentowanie_od",
                "Oprocentowanie od dnia wniosku",
                d.wniosek,
                "Zwrot po terminie od wniosku albo brak zwrotu po tym terminie.",
                (SUS_24_6E,),
            )
    # Wniosek o zwrot wyłącza zaliczenie z urzędu (art. 24 ust. 6a), więc kolejności wtedy nie ma.
    if d.wniosek is None:
        r.ustal(
            "kolejnosc_zaliczenia",
            "Kolejność zaliczenia",
            kolejnosc,
            "Kolejność, w jakiej nienależnie opłacone składki zalicza się na poczet składek.",
            podstawy_kolejnosci,
        )
    return r.wynik()


def zwrot_skladek_do_2027(r: Rachunek, d: DaneZwrotu) -> Obliczenie:
    return _zwrot(r, d, "zalegle_biezace, przyszle", (SUS_24_6A, USTAWA_2026_1713_ART_11_PKT_1))


def zwrot_skladek(r: Rachunek, d: DaneZwrotu) -> Obliczenie:
    # Od 17.12.2027 składki zdrowotne za rok idą przed przyszłymi składkami.
    return _zwrot(
        r,
        d,
        "zalegle_biezace, zdrowotna_roczna, przyszle",
        (SUS_24_6A, USTAWA_2026_1713_ART_2_PKT_1, USTAWA_2026_1713_ART_11_PKT_1),
    )


WYBOR_PRZEDAWNIENIA: Wybor[DanePrzedawnienia] = Wybor(
    klucz="zus.przedawnienie_skladek",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=_przedawnienie, okno=Okno(OD, None)),),
)

WYBOR_ZWROTU: Wybor[DaneZwrotu] = Wybor(
    klucz="zus.zwrot_skladek",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(), regula=zwrot_skladek_do_2027, okno=Okno(OD, date(2027, 12, 16))),
        Wiersz(gdy=Gdy(), regula=zwrot_skladek, okno=Okno(date(2027, 12, 17), None)),
    ),
)
