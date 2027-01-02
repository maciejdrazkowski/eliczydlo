"""Reguły Małego ZUS Plus: podstawa za rok z dochodu i limit miesięcy z art. 18c ustawy systemowej."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.zus.dane_mzp import DaneLimituMzp, DaneMzp, FormaPoprzedniegoRoku, MiesiacMzp
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.moduly.zus.podstawy import (
    SUS_18C_1,
    SUS_18C_11_PKT1,
    SUS_18C_11_PKT2,
    SUS_18C_11_PKT3,
    SUS_18C_11_PKT4,
    SUS_18C_11_PKT5,
    SUS_18C_11A,
    SUS_18C_11B,
    SUS_18C_12_PKT1,
    SUS_18C_12_PKT2,
    SUS_18C_13,
    SUS_18C_2,
    SUS_18C_3,
    SUS_18C_4,
    SUS_18C_4A,
    SUS_18C_7,
    SUS_18C_9,
    SUS_8_6_PKT1,
)
from eliczydlo.moduly.zus.reguly_tytul import brak_odpowiedzi
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Podmiot, Stan, Wiersz, Wybor

# Stan prawny od 1.01.2025, najstarszego odczytanego w przykładach MZP.
OD = date(2025, 1, 1)
_OD_2026 = date(2026, 1, 1)
_KONIEC_2025 = date(2025, 12, 31)

_KOD_BRAK_ZOO = "zus.ulga_tylko_dla_dzialalnosci"
_KOMUNIKAT_BRAK_ZOO = "Mały ZUS Plus przysługuje osobie fizycznej prowadzącej działalność gospodarczą, nie wspólnikowi spółki z o.o."
_CO_DALEJ_OD_PELNEJ = "Licz od pełnej podstawy."


def _dni_roku(rok: int) -> int:
    return 366 if calendar.isleap(rok) else 365


def _odmowa_przychodu() -> Odmowa:
    return Odmowa(
        "zus.mzp_przychod_ponad_limit",
        "Przychód z poprzedniego roku przekracza limit.",
        _CO_DALEJ_OD_PELNEJ,
        pole="czesci",
        przepisy=(SUS_18C_1,),
    )


def podstawa_mzp(r: Rachunek, d: DaneMzp) -> Obliczenie:
    # Art. 18c ust. 1 dotyczy osoby z art. 8 ust. 6 pkt 1. Pkt 4 wymienia wspólników spółki jawnej, komandytowej i partnerskiej, a spółki cywilnej nie.
    r.ustal(
        "osoba_pkt1", "Osoba prowadząca działalność gospodarczą z art. 8 ust. 6 pkt 1", d.rodzaj is RodzajTytulu.DZIALALNOSC,
        "Wspólnik spięć cywilnej prowadzi działalność gospodarczą, nie jest w pkt 4.", (SUS_8_6_PKT1,),
    )
    if d.rodzaj is not RodzajTytulu.DZIALALNOSC:
        raise Odmowa(
            "zus.ulga_nie_dla_tytulu",
            "Ta ulga dotyczy tylko osoby prowadzącej działalność.",
            _CO_DALEJ_OD_PELNEJ,
            pole="rodzaj",
            przepisy=(SUS_8_6_PKT1, SUS_18C_1),
        )
    if not d.czesci:
        raise brak_odpowiedzi("czesci")
    rok = d.od.od.year

    # Wyłączenia z ust. 11 idą w kolejności punktów, a dni (pkt 3) sprawdza się między pkt 2 a pkt 4.
    r.ustal(
        "karta_zwolniona_z_vat", "Karta ze zwolnieniem z VAT w poprzednim roku", d.karta_ze_zwolnieniem_vat,
        "Ust. 11 pkt 1: wyłączenie, gdy karta podatkowa była ze zwolnieniem z VAT.", (SUS_18C_11_PKT1,),
    )
    if d.karta_ze_zwolnieniem_vat:
        raise Odmowa(
            "zus.mzp_karta_zwolniona_z_vat",
            "Mały ZUS Plus nie przysługuje po roku na karcie podatkowej ze zwolnieniem z VAT.",
            _CO_DALEJ_OD_PELNEJ,
            pole="karta_ze_zwolnieniem_vat",
            przepisy=(SUS_18C_11_PKT1,),
        )
    r.ustal(
        "preferencje", "Składki preferencyjne przysługują na pierwszy dzień", d.preferencje_przysluguja,
        "Ust. 11 pkt 2: wyłączenie, gdy spełnione są warunki art. 18a.", (SUS_18C_11_PKT2,),
    )
    if d.preferencje_przysluguja:
        raise Odmowa(
            "zus.mzp_sa_preferencyjne",
            "Trwa jeszcze okres składek preferencyjnych.",
            "Użyj składek preferencyjnych, a Mały ZUS Plus wybierz od miesiąca po ich końcu.",
            pole="preferencje_przysluguja",
            przepisy=(SUS_18C_11_PKT2,),
        )
    dni = r.dana("dni_dzialalnosci", "Dni działalności w poprzednim roku", Decimal(d.dni_dzialalnosci), Jednostka.DNI)
    minimum = r.przepis("zus.mzp_minimum_dni", jako="minimum_dni")
    if not r.porownaj(
        "dosc_dni", "Dni działalności nie mniej niż minimum", dni, Relacja.NIE_MNIEJSZE, minimum, (SUS_18C_11_PKT3,)
    ):
        raise Odmowa(
            "zus.mzp_za_malo_dni",
            "W poprzednim roku działalność trwała krócej niż 60 dni.",
            _CO_DALEJ_OD_PELNEJ,
            pole="dni_dzialalnosci",
            przepisy=(SUS_18C_11_PKT3,),
        )
    inna = d.inna_dzialalnosc_w_poprzednim_roku
    if inna is None:
        raise brak_odpowiedzi("inna_dzialalnosc_w_poprzednim_roku")
    r.ustal(
        "inna_dzialalnosc", "Inna działalność z art. 8 ust. 6 pkt 2 do 5 w poprzednim roku", inna,
        "Ust. 11 pkt 4: wyłączenie, gdy była inna działalność.", (SUS_18C_11_PKT4,),
    )
    if inna:
        raise Odmowa(
            "zus.mzp_inna_dzialalnosc",
            "W poprzednim roku była też inna działalność z art. 8 ust. 6 pkt 2 do 5.",
            _CO_DALEJ_OD_PELNEJ,
            pole="inna_dzialalnosc_w_poprzednim_roku",
            przepisy=(SUS_18C_11_PKT4,),
        )
    byly = d.praca_dla_bylego_pracodawcy
    if byly is None:
        raise brak_odpowiedzi("praca_dla_bylego_pracodawcy")
    r.ustal(
        "byly_pracodawca", "Działalność dla byłego pracodawcy", byly,
        "Ust. 11 pkt 5: wyłączenie, gdy działalność jest dla byłego pracodawcy.", (SUS_18C_11_PKT5,),
    )
    if byly:
        raise Odmowa(
            "zus.mzp_byly_pracodawca",
            "Działalność jest wykonywana dla byłego pracodawcy.",
            _CO_DALEJ_OD_PELNEJ,
            pole="praca_dla_bylego_pracodawcy",
            przepisy=(SUS_18C_11_PKT5,),
        )

    # Przychód z części i suma. Limit z ust. 1 i 7, a przy krótszym roku działalności proporcjonalnie.
    przychody = tuple(
        r.dana(f"przychod_czesci.{i}", f"Przychód z części {i + 1} poprzedniego roku", czesc.przychod, Jednostka.ZL)
        for i, czesc in enumerate(d.czesci)
    )
    przychod = r.suma("przychod", "Przychód z poprzedniego roku", *przychody, przepisy=(SUS_18C_1,))
    dni_roku = r.dana(
        "dni_roku_poprzedniego", "Dni kalendarzowe poprzedniego roku", Decimal(_dni_roku(rok - 1)), Jednostka.DNI,
    )
    if r.porownaj(
        "dni_krocej_niz_rok", "Działalność trwała krócej niż cały poprzedni rok", dni, Relacja.MNIEJSZE, dni_roku,
        (SUS_18C_7,),
    ):
        roczny = r.przepis("zus.mzp_limit_przychodu", jako="limit_roczny")
        za_dni = r.iloczyn("limit_za_dni", "Limit roczny razy dni działalności", roczny, dni, przepisy=(SUS_18C_7,))
        na_dzien = r.iloraz("limit_na_dzien", "Limit za dni podzielony przez dni roku", za_dni, dni_roku, przepisy=(SUS_18C_7,))
        limit = r.zaokraglij(
            "limit_przychodu", "Limit przychodu po zaokrągleniu", na_dzien, Zaokraglenie.GROSZ_OD_POLOWY, (SUS_18C_7,),
        )
    else:
        limit = r.przepis("zus.mzp_limit_przychodu", jako="limit_przychodu")
    if not r.porownaj("przychod_w_limicie", "Przychód nie przekracza limitu", przychod, Relacja.NIE_WIEKSZE, limit, (SUS_18C_1,)):
        raise _odmowa_przychodu()

    # Dochód każdej części: skala i liniowy z dochodu i składek (ust. 4a), ryczałt i karta z przychodu (ust. 12 i 13).
    dochody: list[Kwota] = []
    for i, czesc in enumerate(d.czesci):
        r.ustal(
            f"forma_czesci.{i}", f"Forma opodatkowania części {i + 1}", czesc.forma.value,
            "Forma z poprzedniego roku, informacja z ust. 9.", (SUS_18C_9,),
        )
        match czesc.forma:
            case FormaPoprzedniegoRoku.SKALA | FormaPoprzedniegoRoku.LINIOWY:
                if czesc.dochod is None:
                    raise Odmowa(
                        "zus.mzp_brak_dochodu",
                        "Brakuje dochodu za poprzedni rok.",
                        "Wpisz dochód z zeznania albo ksiąg.",
                        pole=f"czesci.{i}.dochod",
                        przepisy=(SUS_18C_4,),
                    )
                if czesc.skladki_w_kosztach is None:
                    raise brak_odpowiedzi(f"czesci.{i}.skladki_w_kosztach")
                zeznania = r.dana(
                    f"dochod_zeznania.{i}", f"Dochód z zeznania, część {i + 1}", czesc.dochod, Jednostka.ZL,
                )
                skladki = r.dana(
                    f"skladki_czesci.{i}", f"Składki zaliczone do kosztów, część {i + 1}", czesc.skladki_w_kosztach,
                    Jednostka.ZL,
                )
                dochody.append(r.suma(
                    f"dochod_czesci.{i}", f"Dochód części {i + 1} ze składkami", zeznania, skladki,
                    przepisy=(SUS_18C_4A,),
                ))
            case FormaPoprzedniegoRoku.RYCZALT | FormaPoprzedniegoRoku.KARTA:
                podstawa = SUS_18C_12_PKT2 if czesc.forma is FormaPoprzedniegoRoku.RYCZALT else SUS_18C_12_PKT1
                wspolczynnik = r.przepis("zus.mzp_wspolczynnik_ryczaltu", jako=f"wspolczynnik_ryczaltu.{i}")
                przed = r.iloczyn(
                    f"dochod_przed_zaokragleniem.{i}", f"Przychód części {i + 1} razy współczynnik",
                    przychody[i], wspolczynnik, przepisy=(podstawa,),
                )
                dochody.append(r.zaokraglij(
                    f"dochod_czesci.{i}", f"Dochód części {i + 1} po zaokrągleniu", przed,
                    Zaokraglenie.GROSZ_OD_POLOWY, (SUS_18C_13,),
                ))
            case _:
                assert_never(czesc.forma)
    dochod = r.suma("dochod_przyjety", "Dochód z poprzedniego roku", *dochody, przepisy=(SUS_18C_4,))

    # Przeciętny miesięczny dochód: dochód razy 30 dni przez dni działalności, potem współczynnik 0,5.
    dni_wzoru = r.przepis("zus.mzp_dni_wzoru", jako="dni_wzoru")
    surowy = r.proporcja(
        "przecietny_surowy", "Dochód razy dni wzoru przez dni działalności", dochod, dni_wzoru, dni, przepisy=(SUS_18C_4,),
    )
    przecietny = r.zaokraglij(
        "przecietny_dochod", "Przeciętny miesięczny dochód", surowy, Zaokraglenie.GROSZ_OD_POLOWY, (SUS_18C_4,),
    )
    wspolczynnik = r.przepis("zus.mzp_wspolczynnik", jako="wspolczynnik")
    z_dochodu_surowa = r.iloczyn(
        "podstawa_z_dochodu_surowa", "Przeciętny dochód razy współczynnik", przecietny, wspolczynnik, przepisy=(SUS_18C_3,),
    )
    z_dochodu = r.zaokraglij(
        "podstawa_z_dochodu", "Podstawa z dochodu", z_dochodu_surowa, Zaokraglenie.GROSZ_OD_POLOWY, (SUS_18C_3,),
    )

    # Granice: górna z prognozy i dolna z płacy minimalnej, obie z 1 stycznia roku podstawy.
    prognoza = r.przepis("rdzen.prognozowane_wynagrodzenie", date(rok, 1, 1), jako="prognoza")
    gorna_udzial = r.przepis("zus.mzp_gorna_udzial", jako="gorna_udzial")
    gorna = r.iloczyn("gorna_granica", "Górna granica: prognoza razy udział", prognoza, gorna_udzial, przepisy=(SUS_18C_2,))
    minimalne = r.przepis("rdzen.minimalne_wynagrodzenie", date(rok, 1, 1), jako="minimalne_wynagrodzenie")
    dolna_udzial = r.przepis("zus.mzp_dolna_udzial", jako="dolna_udzial")
    dolna = r.iloczyn(
        "dolna_granica", "Dolna granica: płaca minimalna razy udział", minimalne, dolna_udzial, przepisy=(SUS_18C_2,),
    )
    do_gornej = r.mniejsza("podstawa_do_gornej", "Mniejsza z podstawy i górnej granicy", z_dochodu, gorna, przepisy=(SUS_18C_2,))
    podstawa = r.wieksza("podstawa_mzp", "Podstawa Małego ZUS Plus", do_gornej, dolna, przepisy=(SUS_18C_2,))
    return r.wynik(podstawa)


def _historia_przed(d: DaneLimituMzp) -> tuple[MiesiacMzp, ...]:
    # Liczy się tylko działalność sprzed badanego miesiąca: ust. 11c wlicza miesiąc z co najmniej jednym dniem.
    return tuple(m for m in d.miesiace if m.miesiac.od < d.badany.od and m.dni_dzialalnosci >= 1)


def _ostatnie(miesiace: tuple[MiesiacMzp, ...], ile: int) -> tuple[MiesiacMzp, ...]:
    return miesiace[max(0, len(miesiace) - ile):]


def _odmowa_limitu() -> Odmowa:
    return Odmowa(
        "zus.mzp_limit_miesiecy",
        "Wykorzystano wszystkie miesiące Małego ZUS Plus w tym okresie.",
        "Od następnego miesiąca zgłoś pełne składki.",
        przepisy=(SUS_18C_11A,),
    )


def _kwoty_miesiecy(r: Rachunek, miesiace: tuple[MiesiacMzp, ...]) -> tuple[Kwota, ...]:
    return tuple(
        r.dana(
            f"mzp.{m.miesiac.od:%Y-%m}", f"Miesiąc z MZP {m.miesiac.od:%m.%Y}", Decimal(m.mzp), Jednostka.MIESIACE,
        )
        for m in miesiace
    )


def limit_mzp_do_2025(r: Rachunek, d: DaneLimituMzp) -> Obliczenie:
    # Brzmienie do 31.12.2025: 36 miesięcy MZP w ostatnich 60 miesiącach działalności przed badanym.
    okres = r.przepis("zus.mzp_okres_miesiecy_do_2025", jako="okres")
    limit = r.przepis("zus.mzp_limit_miesiecy_do_2025", jako="limit")
    ostatnie = _ostatnie(_historia_przed(d), int(okres.wartosc))
    kwoty = _kwoty_miesiecy(r, ostatnie)
    wykorzystane = r.suma("wykorzystane", "Miesiące z MZP w oknie 60 miesięcy", *kwoty, jednostka=Jednostka.MIESIACE)
    if not r.porownaj("zostaly_miesiace", "Miesiące zostały w limicie", wykorzystane, Relacja.MNIEJSZE, limit, (SUS_18C_11A,)):
        raise _odmowa_limitu()
    return r.wynik(wykorzystane)


def _poczatek_okresu(miesiace: tuple[MiesiacMzp, ...], okres: int) -> int:
    # Pierwszy miesiąc z MZP otwiera okres, a każde następne 60 miesięcy działalności otwiera kolejny okres (ust. 11b).
    pierwszy = next((i for i, m in enumerate(miesiace) if m.mzp == 1), None)
    if pierwszy is None:
        return len(miesiace)
    return pierwszy + okres * ((len(miesiace) - pierwszy) // okres)


def limit_mzp_od_2026(r: Rachunek, d: DaneLimituMzp) -> Obliczenie:
    okres = r.przepis("zus.mzp_okres_miesiecy", jako="okres")
    limit = r.przepis("zus.mzp_limit_miesiecy", jako="limit")
    historia = tuple(m for m in _historia_przed(d) if m.miesiac.od >= _OD_2026)
    start = _poczatek_okresu(historia, int(okres.wartosc))
    poczatek = historia[start].miesiac.od if start < len(historia) else d.badany.od
    r.ustal(
        "poczatek_okresu", "Pierwszy miesiąc okresu MZP", poczatek,
        "Okres otwiera pierwszy miesiąc z MZP, a kolejny okres każde 60 miesięcy działalności.", (SUS_18C_11B,),
    )
    kwoty = _kwoty_miesiecy(r, historia[start:])
    wykorzystane = r.suma("wykorzystane", "Miesiące z MZP w bieżącym okresie", *kwoty, jednostka=Jednostka.MIESIACE)
    if not r.porownaj("zostaly_miesiace", "Miesiące zostały w limicie", wykorzystane, Relacja.MNIEJSZE, limit, (SUS_18C_11A,)):
        raise _odmowa_limitu()
    return r.wynik(wykorzystane)


_BRAK = Brak(
    gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)),
    stan=Stan.NIE_DOTYCZY,
    kod=_KOD_BRAK_ZOO,
    komunikat=_KOMUNIKAT_BRAK_ZOO,
    co_dalej=_CO_DALEJ_OD_PELNEJ,
    okno=Okno(OD, None),
    przepisy=(SUS_18C_1,),
)

WYBOR_PODSTAWA_MZP: Wybor[DaneMzp] = Wybor(
    klucz="zus.podstawa_mzp",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=podstawa_mzp, okno=Okno(OD, None)),
        _BRAK,
    ),
)

# Limit zależy od wersji przepisu: do 31.12.2025 ust. 11 pkt 6, od 1.01.2026 ust. 11a i 11b.
WYBOR_LIMIT_MZP: Wybor[DaneLimituMzp] = Wybor(
    klucz="zus.limit_mzp",
    od=OD,
    dotyczy=(Podmiot.FIRMA,),
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=limit_mzp_do_2025, okno=Okno(OD, _KONIEC_2025)),
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=limit_mzp_od_2026, okno=Okno(_OD_2026, None)),
        _BRAK,
    ),
)
