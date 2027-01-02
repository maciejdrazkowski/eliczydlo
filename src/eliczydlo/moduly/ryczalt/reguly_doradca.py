"""Reguły dla doradcy: podatek od podanych kwot i limit przychodu ryczałtu na następny rok.

Reguły nie czytają bazy ani zegara. Kwoty, cechy i kurs podaje usługa.
Podatek idzie przez te same reguły stawki i okresu co rozliczenie, więc wynik dla doradcy jest taki sam jak w rozliczeniu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_doradca import DaneLimitu, DaneOdDanych
from eliczydlo.moduly.ryczalt.dane_okres import DaneZaOkres
from eliczydlo.moduly.ryczalt.dane_rozliczenie import CzescRyczaltu, kod_czesci
from eliczydlo.moduly.ryczalt.podstawy import BRAK_KURSU, INNA_KSIEGA, U_4_2, U_6_4_1A
from eliczydlo.moduly.ryczalt.reguly_okres import ZA_OKRES
from eliczydlo.moduly.ryczalt.reguly_stawki import OD as OD_RYCZALTU
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.moduly.ryczalt.reguly_wspolne import formy_ryczaltu_i_najmu
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Podatek od podanych kwot liczy się od 2026 r., bo reguła okresu, którą woła, zaczyna się od tego dnia.
OD_DORADCY = date(2026, 1, 1)

# Limit na następny rok liczy się od początku ryczałtu, bo dotyczy też 2025 r.
_OD_LIMITU = OD_RYCZALTU

_KLUCZ_KURSU = "ryczalt.dzien_kursu_limitu"


def _kwota_ujemna(pole: str) -> Odmowa:
    return Odmowa("ryczalt.kwota_ujemna", "Ta kwota nie może być ujemna.", "Popraw kwotę.", pole=pole)


def od_danych(r: Rachunek, d: DaneOdDanych) -> Obliczenie:
    if d.odliczenia < 0:
        raise _kwota_ujemna("odliczenia")
    stawka = r.policz(STAWKA_PRZYCHODU, d.stawka)
    podstawowy = r.z_obliczenia("podstawowy", "Przychód do limitu", stawka, "przychod_podstawowy")
    nadwyzka = r.z_obliczenia("nadwyzka", "Przychód ponad limit", stawka, "przychod_nadwyzka")
    przychod = r.suma("przychod", "Przychód", podstawowy, nadwyzka)
    odliczenia = r.dana("odliczenia", "Odliczenia", d.odliczenia, Jednostka.ZL)
    odliczone = r.mniejsza("odliczone", "Odjęte od przychodu", odliczenia, przychod)
    if podstawowy.wartosc > 0 and nadwyzka.wartosc > 0:
        # Odliczenie rozkłada się proporcjonalnie do części przychodu (art. 11 ust. 3 ustawy o ryczałcie).
        udzial = r.iloraz("udzial", "Udział części do limitu", podstawowy, przychod)
        odliczone_podstawowe = r.iloczyn("odliczone_podstawowe", "Odjęte od części do limitu", odliczone, udzial)
        odliczone_nadwyzki = r.roznica("odliczone_nadwyzki", "Odjęte od nadwyżki", odliczone, odliczone_podstawowe)
    elif nadwyzka.wartosc == 0:
        odliczone_podstawowe = r.suma("odliczone_podstawowe", "Odjęte od części do limitu", odliczone)
        odliczone_nadwyzki = r.zero("odliczone_nadwyzki", "Odjęte od nadwyżki", "Nadwyżki ponad limit nie ma.", ())
    else:
        odliczone_podstawowe = r.zero(
            "odliczone_podstawowe", "Odjęte od części do limitu", "Części do limitu nie ma.", ()
        )
        odliczone_nadwyzki = r.suma("odliczone_nadwyzki", "Odjęte od nadwyżki", odliczone)
    czesci = _czesci(stawka, d.stawka.zrodlo, podstawowy, nadwyzka, odliczone_podstawowe, odliczone_nadwyzki)
    za_okres = r.policz(ZA_OKRES, DaneZaOkres(okres=Okres(r.dzien, r.dzien), czesci=czesci))
    ryczalt = r.z_obliczenia("ryczalt", "Ryczałt", za_okres, "ryczalt")
    return r.wynik(ryczalt)


def _czesci(
    stawka: Obliczenie,
    zrodlo: ZrodloPrzychodu,
    podstawowy: Kwota,
    nadwyzka: Kwota,
    odliczone_podstawowe: Kwota,
    odliczone_nadwyzki: Kwota,
) -> tuple[CzescRyczaltu, ...]:
    # Część, której nie ma przed odliczeniem, nie ma stawki w wyniku stawki, więc nie dostaje wiersza.
    czesci: list[CzescRyczaltu] = []
    if podstawowy.wartosc > 0:
        czesci.append(_czesc(stawka, "stawka", zrodlo, podstawowy.wartosc - odliczone_podstawowe.wartosc))
    if nadwyzka.wartosc > 0:
        czesci.append(_czesc(stawka, "stawka_nadwyzki", zrodlo, nadwyzka.wartosc - odliczone_nadwyzki.wartosc))
    return tuple(czesci)


def _czesc(stawka: Obliczenie, klucz: str, zrodlo: ZrodloPrzychodu, przychod: Decimal) -> CzescRyczaltu:
    kwota = stawka.kwota(klucz)
    return CzescRyczaltu(kod=kod_czesci(zrodlo, kwota.wartosc), zrodlo=zrodlo, stawka=kwota.wartosc, przychod=przychod)


def limit_na_nastepny_rok(r: Rachunek, d: DaneLimitu) -> Obliczenie:
    if d.przychod < 0:
        raise _kwota_ujemna("przychod")
    if d.kurs is None or d.dzien_kursu is None:
        raise Odmowa(BRAK_KURSU.kod, BRAK_KURSU.komunikat, BRAK_KURSU.co_dalej, pole="kurs", przepisy=(U_4_2,))
    przychod = r.dana("przychod", "Przychód", d.przychod, Jednostka.ZL)
    nastepny = r.termin(_KLUCZ_KURSU, date(r.dzien.year + 1, 1, 1), jako="dzien_kursu")
    # Kurs na następny rok jest znany od pierwszego dnia roboczego października, więc wcześniej limit jest wstępny.
    ostateczny = r.porownaj_dni(
        "kurs_ostateczny",
        "Kurs dla następnego roku jest już znany",
        r.dzien,
        Relacja.NIE_MNIEJSZE,
        nastepny.dzien,
        (U_4_2,),
    )
    if ostateczny:
        wzorzec = nastepny.dzien
    else:
        wzorzec = r.termin(_KLUCZ_KURSU, date(r.dzien.year, 1, 1), jako="dzien_kursu_roku").dzien
    if d.dzien_kursu != wzorzec:
        raise Odmowa(
            "ryczalt.kurs_z_innego_dnia",
            "Kurs pochodzi z innego dnia, niż wymaga przepis.",
            "Wpisz kurs z dnia wskazanego w przepisie.",
            pole="dzien_kursu",
            przepisy=(U_4_2,),
        )
    kurs = r.dana("kurs", "Kurs euro", d.kurs, Jednostka.ZL_ZA_EUR)
    limit_eur = r.przepis("ryczalt.limit_przychodu_eur", jako="limit_eur")
    limit = r.przelicz("limit", "Limit w złotych", limit_eur, kurs, (U_6_4_1A, U_4_2))
    zapas = r.roznica("zapas", "Zostało do limitu", limit, przychod)
    r.porownaj("miesci_sie", "Przychód mieści się w limicie", przychod, Relacja.NIE_WIEKSZE, limit, (U_6_4_1A,))
    opis = (
        "Cały rok jest w ewidencji ryczałtu."
        if d.tylko_ewidencja
        else "Część roku jest w innej księdze, więc przychód nie obejmuje całego roku."
    )
    r.ustal("tylko_ewidencja", "Cały rok jest w ewidencji ryczałtu", d.tylko_ewidencja, opis, ())
    return r.wynik(przychod, limit, zapas)


def _brak_innej_ksiegi() -> Brak:
    # Wzór C: limit ewidencji ryczałtu nie dotyczy firmy prowadzącej KPiR ani księgi rachunkowej.
    return Brak(
        gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.KSIEGI_RACHUNKOWE)),
        stan=Stan.NIE_DOTYCZY,
        kod=INNA_KSIEGA.kod,
        komunikat=INNA_KSIEGA.komunikat,
        co_dalej=INNA_KSIEGA.co_dalej,
        okno=Okno(_OD_LIMITU, None),
    )


OD_DANYCH = Wybor(
    klucz="ryczalt.od_danych",
    od=OD_DORADCY,
    wiersze=formy_ryczaltu_i_najmu(od_danych),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

LIMIT_NA_NASTEPNY_ROK = Wybor(
    klucz="ryczalt.limit_na_nastepny_rok",
    od=_OD_LIMITU,
    wiersze=(
        Wiersz(
            gdy=Gdy(ksiega=(Ksiega.EWIDENCJA_RYCZALTU,)),
            regula=limit_na_nastepny_rok,
            okno=Okno(_OD_LIMITU, None),
        ),
        _brak_innej_ksiegi(),
    ),
    dotyczy=(Podmiot.FIRMA,),
)
