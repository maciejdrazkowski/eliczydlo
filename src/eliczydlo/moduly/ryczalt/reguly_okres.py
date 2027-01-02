"""Reguły okresu ryczałtu: prawo do kwartalnych wpłat, ryczałt za okres i termin wpłaty (art. 21 ustawy o ryczałcie).

Kwoty podstaw i podatku zaokrągla się do pełnych złotych według art. 63 § 1 Ordynacji. Iloczyny stawek zostają
dokładne, bo zaokrągla się dopiero sumę. Terminy liczy silnik z danych `ryczalt.termin_*`, a przesunięcie na dzień
roboczy z art. 12 § 5 Ordynacji jest w tych danych.
"""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_okres import DaneKwartalu, DaneTerminu, DaneZaOkres
from eliczydlo.moduly.ryczalt.dane_ustalenia import SposobWplat
from eliczydlo.moduly.ryczalt.podstawy import (
    BRAK_KURSU,
    OP_63_1,
    RYCZ_21_1,
    RYCZ_21_1A,
    RYCZ_21_1B,
    RYCZ_21_1G,
    RYCZ_21_1H,
    RYCZ_21_1I,
    U_4_2,
    U_7_1,
)
from eliczydlo.moduly.ryczalt.reguly_wspolne import OD, formy_ryczaltu_i_najmu
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie, wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okno, Okres, dzien_po
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

KODY_ODMOW: tuple[str, ...] = ("ryczalt.poprzedni_rok_niepelny",)

NIEPELNY_POPRZEDNI_ROK = OpisOdmowy(
    kod="ryczalt.poprzedni_rok_niepelny",
    komunikat="Nie potwierdzono całego przychodu z poprzedniego roku.",
    co_dalej="Podaj przychód spoza ewidencji i potwierdź, że to wszystko.",
    pole=None,
    przepisy=(),
)

_POWOD_BRAK_PRZYCHODU = "Brak przychodu w okresie, więc ryczałt wynosi zero."
_ODROCZONY = "Termin odroczony przez zawieszenie"


def _odmowa(opis: OpisOdmowy, pole: str, przepisy: tuple[Podstawa, ...]) -> Odmowa:
    # Wspólny opis nie niesie pola formularza ani podstaw tej reguły, więc dochodzą przy wyjściu.
    return Odmowa(opis.kod, opis.komunikat, opis.co_dalej, pole=pole, przepisy=przepisy)


def prawo_do_kwartalu(r: Rachunek, d: DaneKwartalu) -> Obliczenie:
    if d.rozpoczecie_w_roku:
        r.ustal(
            "prawo",
            "Prawo do kwartalnych wpłat",
            True,
            "Działalność rozpoczęta w roku, więc limit przychodu nie obowiązuje.",
            (RYCZ_21_1B, U_7_1),
        )
        return r.wynik()
    # Bez potwierdzenia kompletności nie da się ocenić limitu, bo program nie zna wszystkich przychodów.
    if d.kompletne is not True:
        raise _odmowa(NIEPELNY_POPRZEDNI_ROK, "kompletne", (RYCZ_21_1B,))
    if d.kurs is None:
        raise _odmowa(BRAK_KURSU, "kurs", (U_4_2,))
    kurs = r.dana("kurs", "Kurs euro", d.kurs, Jednostka.ZL_ZA_EUR)
    limit = r.przepis("ryczalt.limit_kwartalny_eur", d.rok.od, jako="limit")
    # Każdy przychód porównuje się osobno, bo art. 21 ust. 1b mówi o działalności samodzielnej „albo” o spółce.
    mieszczi: list[bool] = []
    for indeks, przychod in enumerate(d.przychody):
        kwota = r.dana(f"przychod.{indeks}", f"Przychód z {przychod.nazwa}", przychod.kwota, Jednostka.ZL)
        w_euro = r.na_euro(f"przychod_eur.{indeks}", f"Przychód z {przychod.nazwa} w euro", kwota, kurs, (U_4_2,))
        mieszczi.append(
            r.porownaj(
                f"miesci_sie.{indeks}",
                f"Przychód z {przychod.nazwa} mieści się w limicie",
                w_euro,
                Relacja.NIE_WIEKSZE,
                limit,
                (RYCZ_21_1B,),
            )
        )
    prawo = all(mieszczi)
    opis = (
        "Każdy przychód z poprzedniego roku mieści się w limicie."
        if prawo
        else "Przychód z poprzedniego roku przekracza limit."
    )
    r.ustal("prawo", "Prawo do kwartalnych wpłat", prawo, opis, (RYCZ_21_1B,))
    return r.wynik()


def ryczalt_za_okres(r: Rachunek, d: DaneZaOkres) -> Obliczenie:
    if not d.czesci:
        zero_ryczalt = r.zero("ryczalt", "Ryczałt za okres", _POWOD_BRAK_PRZYCHODU, (OP_63_1,))
        zero_najem = r.zero("ryczalt_najmu", "W tym od najmu prywatnego", _POWOD_BRAK_PRZYCHODU, (OP_63_1,))
        return r.wynik(zero_ryczalt, zero_najem)
    iloczyny: list[Kwota] = []
    z_najmu: list[Kwota] = []
    for czesc in d.czesci:
        stawka_tekst = wartosc_tekst(czesc.stawka, Jednostka.ULAMEK)
        przychod = r.dana(f"przychod.{czesc.kod}", f"Przychód ze stawką {stawka_tekst}", czesc.przychod, Jednostka.ZL)
        stawka = r.dana(f"stawka.{czesc.kod}", f"Stawka {stawka_tekst}", czesc.stawka, Jednostka.ULAMEK)
        # Zaokrągla się podstawę każdej części, a iloczyn zostaje dokładny, bo zaokrągla się dopiero sumę podatku.
        podstawa = r.zaokraglij(
            f"podstawa.{czesc.kod}",
            f"Podstawa ze stawką {stawka_tekst}",
            przychod,
            Zaokraglenie.ZLOTY_OD_50_GR,
            (OP_63_1,),
        )
        ryczalt_czesci = r.iloczyn(f"ryczalt.{czesc.kod}", f"Ryczałt ze stawką {stawka_tekst}", podstawa, stawka)
        iloczyny.append(ryczalt_czesci)
        if czesc.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY:
            z_najmu.append(ryczalt_czesci)
    przed_zaokragleniem = r.suma("ryczalt_przed", "Ryczałt przed zaokrągleniem", *iloczyny)
    ryczalt = r.zaokraglij(
        "ryczalt", "Ryczałt za okres", przed_zaokragleniem, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,)
    )
    najem_przed = r.suma("ryczalt_najmu_przed", "Ryczałt od najmu przed zaokrągleniem", *z_najmu)
    ryczalt_najmu = r.zaokraglij(
        "ryczalt_najmu", "W tym od najmu prywatnego", najem_przed, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,)
    )
    return r.wynik(ryczalt, ryczalt_najmu)


def termin_wplaty(r: Rachunek, d: DaneTerminu) -> Obliczenie:
    klucz, podstawa = _zwykly_termin(d.sposob)
    zawieszenie = d.zawieszenie
    if zawieszenie is None or not _obejmuje(zawieszenie, d.okres):
        # Zwolnienie z art. 21 ust. 1d dotyczy tylko okresu objętego zawieszeniem, więc częściowy miesiąc ma zwykły termin.
        r.termin(klucz, d.okres.do, jako="termin")
        r.ustal(
            "odroczony", _ODROCZONY, False, "Okres nie jest objęty zawieszeniem w całości.", (podstawa,)
        )
        return r.wynik()
    if zawieszenie.do is not None:
        wznowienie = dzien_po(zawieszenie.do)
        if wznowienie.year == d.okres.do.year:
            # Wznowienie w tym samym roku: termin liczy się od końca miesiąca albo kwartału wznowienia.
            r.termin(klucz, _koniec_okresu(d.sposob, wznowienie), jako="termin")
            r.ustal(
                "odroczony",
                _ODROCZONY,
                True,
                "Okres objęty zawieszeniem, wznowienie w tym samym roku.",
                (RYCZ_21_1G, RYCZ_21_1H),
            )
            return r.wynik()
    # Bez wznowienia albo z wznowieniem w kolejnym roku termin to 20 stycznia po roku (art. 21 ust. 1i pkt 1).
    r.termin("ryczalt.termin_po_zawieszeniu", date(d.okres.do.year, 12, 31), jako="termin")
    r.ustal(
        "odroczony",
        _ODROCZONY,
        True,
        "Okres objęty zawieszeniem, wznowienie w kolejnym roku albo brak wznowienia.",
        (RYCZ_21_1I,),
    )
    return r.wynik()


def _obejmuje(zawieszenie: Okno, okres: Okres) -> bool:
    # Zawieszenie obejmuje okres, gdy zaczyna się nie później niż okres i trwa co najmniej do jego końca.
    return zawieszenie.od <= okres.od and (zawieszenie.do is None or zawieszenie.do >= okres.do)


def _zwykly_termin(sposob: SposobWplat) -> tuple[str, Podstawa]:
    match sposob:
        case SposobWplat.MIESIECZNE:
            return "ryczalt.termin_wplaty", RYCZ_21_1
        case SposobWplat.KWARTALNE:
            return "ryczalt.termin_wplaty_kwartalnej", RYCZ_21_1A
        case _:
            assert_never(sposob)


def _koniec_okresu(sposob: SposobWplat, dzien: date) -> date:
    # Termin po wznowieniu liczy się od końca miesiąca albo kwartału, w którym dzień wznowienia wypada.
    match sposob:
        case SposobWplat.MIESIECZNE:
            return Okres.miesiac(dzien.year, dzien.month).do
        case SposobWplat.KWARTALNE:
            return Okres.kwartal(dzien.year, (dzien.month - 1) // 3 + 1).do
        case _:
            assert_never(sposob)


PRAWO_DO_KWARTALU = Wybor(
    klucz="ryczalt.prawo_do_kwartalu",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=formy_ryczaltu_i_najmu(prawo_do_kwartalu),
)

ZA_OKRES = Wybor(
    klucz="ryczalt.za_okres",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=formy_ryczaltu_i_najmu(ryczalt_za_okres),
)

TERMIN_WPLATY = Wybor(
    klucz="ryczalt.termin_wplaty",
    od=OD,
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
    wiersze=formy_ryczaltu_i_najmu(termin_wplaty),
)
