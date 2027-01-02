"""Reguły podatków szczególnych CIT: podatek od przerzuconych dochodów i zaliczka spółki nieruchomościowej.

Progi i stawki są w `przepisy/dane/cit.toml`. Porównania idą na kwotach i ułamkach, a zaokrąglenie dopiero na końcu.
Wydatek poza celem nie ma reguły: kwota idzie bez zmian, a usługa liczy tylko termin.
"""

from __future__ import annotations

import calendar
from datetime import date
from typing import assert_never

from eliczydlo.moduly.cit.dane_podatki_szczegolne import DanePrzerzuconych, DaneZbyciaUdzialow, RodzajZbywcy
from eliczydlo.moduly.cit.podstawy import (
    BRAK_FORMA,
    CIT_24AA_1,
    CIT_24AA_2_1,
    CIT_24AA_2_2,
    CIT_24AA_2_3,
    CIT_24AA_2_4,
    CIT_24AA_10,
    CIT_24AA_15,
    CIT_26AA_1,
    CIT_26AA_1_2,
    CIT_28H_1,
    OD_ROKU_PODATKOWEGO,
    OP_63_1,
    PIT_41_4G,
    PIT_41_4H,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KLUCZ_WYBORU_PRZERZUCONE = "cit.podatek_przerzucony"
KLUCZ_WYBORU_ZALICZKI = "cit.zaliczka_nieruchomosciowa"
KLUCZ_TERMINU_ZALICZKI = "cit.nieruchomosciowa_termin_zaliczki"
# Od tej daty osoba fizyczna jest zbywcą objętym zaliczką. Wcześniej przepisu nie ma i reguła odmawia.
KLUCZ_ZBYWCY_FIZYCZNEGO = "cit.nieruchomosciowa_zbywca_fizyczny"
# Ustalenie, pod którym termin zaliczki trafia do wyniku. Usługa czyta termin po tej nazwie.
KLUCZ_USTALENIA_TERMINU = "termin_zaliczki"

KOD_PRZEROZUCONE_RYCZALT = "cit.przerzucone_na_ryczalcie"
KOD_BRAK_UDZIALU = "cit.przerzucone_brak_udzialu"
KOD_BRAK_KWOTY = "cit.nieruchomosciowa_brak_kwoty"
KOD_NIE_DOTYCZY = "cit.nieruchomosciowa_nie_dotyczy"
KOD_INNY_RODZAJ = "cit.nieruchomosciowa_inny_rodzaj"
KODY_ODMOW: tuple[str, ...] = (
    KOD_PRZEROZUCONE_RYCZALT,
    KOD_BRAK_UDZIALU,
    KOD_BRAK_KWOTY,
    KOD_NIE_DOTYCZY,
    KOD_INNY_RODZAJ,
)

_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)
_GDY_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,))
_GDY_CIT_I_RYCZALT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI))
_GDY_RYCZALT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT_ESTONSKI,))


def koniec_okna(pierwsza: date, miesiace: int) -> date:
    """Ostatni dzień okna zaliczki: koniec miesiąca pierwszej transakcji przesunięty o `miesiace` miesięcy."""
    # Usługa wybiera pierwszą transakcję okna tą datą, a reguła liczy tylko transakcje podane przez usługę.
    rok, miesiac_indeks = divmod(pierwsza.year * 12 + (pierwsza.month - 1) + miesiace, 12)
    miesiac = miesiac_indeks + 1
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


def podatek_przerzucony(r: Rachunek, d: DanePrzerzuconych) -> Obliczenie:
    """Podatek od przerzuconych dochodów, art. 24aa ust. 1 do 4, 10 i 15 ustawy o CIT."""
    ogolem = r.dana("koszty.ogolem", "Koszty podatkowe ogółem", d.koszty_podatkowe_ogolem, Jednostka.ZL)
    prog_kosztow = r.iloczyn(
        "koszty.prog", "Próg 3 % kosztów ogółem", ogolem, r.przepis("cit.przerzucone_koszty"),
        przepisy=(CIT_24AA_2_4,),
    )
    kwoty_kosztow = tuple(
        r.dana(f"odbiorca.{n}.koszty", f"Koszty na rzecz odbiorcy {n + 1}", o.koszty, Jednostka.ZL)
        for n, o in enumerate(d.odbiorcy)
    )
    # Warunek pkt 4 patrzy na sumę wszystkich podmiotów powiązanych, nie tylko tych, którzy wchodzą do podstawy.
    koszty_podmiotow = r.suma(
        "koszty.podmioty", "Koszty na rzecz wszystkich podmiotów powiązanych", *kwoty_kosztow,
        przepisy=(CIT_24AA_2_4,),
    )
    warunek_pkt4 = r.porownaj(
        "pkt4.warunek", "Koszty podmiotów co najmniej 3 % kosztów ogółem", koszty_podmiotow, Relacja.NIE_MNIEJSZE,
        prog_kosztow, przepisy=(CIT_24AA_2_4,),
    )

    warunek_przychodow = r.obowiazuje("cit.przerzucone_warunek_przychodow", d.rok_od)
    prog_stawki = r.przepis("cit.przerzucone_stawka_zagraniczna")
    prog_przekazania = r.przepis("cit.przerzucone_przekazanie")

    wchodzace: list[Kwota] = []
    for n, (o, koszty) in enumerate(zip(d.odbiorcy, kwoty_kosztow, strict=True)):
        pref = f"odbiorca.{n}"
        if o.dzialalnosc_w_ue:
            # Istotna działalność w UE albo EOG wyłącza odbiorcę z podstawy.
            r.ustal(
                f"{pref}.wchodzi", f"Odbiorca {n + 1} wchodzi do podstawy", False,
                "Działalność w UE albo EOG wyłącza odbiorcę.", (CIT_24AA_10,), (koszty,),
            )
            continue
        przekazany = r.dana(
            f"{pref}.przekazany", f"Udział przekazany przez odbiorcę {n + 1}", o.udzial_przekazany, Jednostka.ULAMEK,
        )
        przekazano = r.porownaj(
            f"{pref}.przekazanie", "Przekazanie co najmniej 10 %", przekazany, Relacja.NIE_MNIEJSZE,
            prog_przekazania, przepisy=(CIT_24AA_2_3,),
        )
        if o.raj_lub_bez_wymiany:
            # Raj podatkowy albo brak wymiany informacji wchodzi bez progu stawki, ust. 15.
            r.ustal(
                f"{pref}.raj", "Odbiorca w raju podatkowym albo bez wymiany informacji", True,
                "Ust. 15 wyłącza próg stawki dla takiego odbiorcy.", (CIT_24AA_15,),
            )
            kwalifikacja = True
        else:
            stawka = r.dana(
                f"{pref}.stawka", f"Stawka podatku odbiorcy {n + 1}", o.stawka_zagraniczna, Jednostka.ULAMEK,
            )
            niska = r.porownaj(
                f"{pref}.stawka_niska", "Stawka poniżej 14,25 %", stawka, Relacja.MNIEJSZE, prog_stawki,
                przepisy=(CIT_24AA_2_1,),
            )
            kwalifikacja = niska or o.zwolniony
            if warunek_przychodow:
                if o.udzial_przychodow_od_podatnika is None:
                    raise Odmowa(
                        kod=KOD_BRAK_UDZIALU,
                        komunikat="Dla roku rozpoczętego przed 2027 r. podaj udział przychodów odbiorcy od spółki.",
                        co_dalej="Wpisz ułamek od 0 do 1.",
                        pole=f"odbiorcy.{n}.udzial_przychodow_od_podatnika",
                    )
                udzial = r.dana(
                    f"{pref}.udzial_przychodow", f"Udział przychodów odbiorcy {n + 1} od spółki",
                    o.udzial_przychodow_od_podatnika, Jednostka.ULAMEK,
                )
                prog_przychodow = r.przepis("cit.przerzucone_przychody_od_podatnika", d.rok_od)
                udzial_ok = r.porownaj(
                    f"{pref}.udzial_ok", "Udział przychodów co najmniej 50 %", udzial, Relacja.NIE_MNIEJSZE,
                    prog_przychodow, przepisy=(CIT_24AA_2_2,),
                )
                kwalifikacja = kwalifikacja and udzial_ok
        wchodzi = kwalifikacja and przekazano
        r.ustal(
            f"{pref}.wchodzi", f"Odbiorca {n + 1} wchodzi do podstawy", wchodzi,
            "Kwalifikacja według stawki, zwolnienia albo raju oraz przekazanie co najmniej 10 %.",
            (CIT_24AA_2_1, CIT_24AA_2_3), (koszty,),
        )
        if wchodzi:
            wchodzace.append(koszty)

    suma_podstawy = r.suma("podstawa.suma", "Koszty odbiorców wchodzących do podstawy", *wchodzace, przepisy=(CIT_24AA_1,))
    if warunek_pkt4:
        podstawa = r.zaokraglij(
            "podstawa", "Podstawa opodatkowania", suma_podstawy, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,),
        )
    else:
        podstawa = r.zero(
            "podstawa", "Podstawa opodatkowania", "Koszty na rzecz podmiotów powiązanych są poniżej 3 % kosztów ogółem.",
            (OP_63_1,),
        )
    stawka_podatku = r.przepis("cit.przerzucone_stawka")
    podatek_surowy = r.iloczyn(
        "podatek_surowy", "Podatek 19 % od podstawy", podstawa, stawka_podatku, przepisy=(CIT_24AA_1,),
    )
    u_zrodla = r.dana("podatek_u_zrodla", "Podatek u źródła od tych kosztów", d.podatek_u_zrodla, Jednostka.ZL)
    # Podatek u źródła zalicza się najwyżej do wysokości podatku, bo nadwyżka nie zmniejsza niczego.
    zaliczony = r.mniejsza(
        "zaliczony", "Podatek u źródła zaliczony, najwyżej do podatku", u_zrodla, podatek_surowy,
        przepisy=(CIT_24AA_1,),
    )
    netto = r.roznica("podatek_netto", "Podatek po odliczeniu podatku u źródła", podatek_surowy, zaliczony, przepisy=(CIT_24AA_1,))
    podatek = r.zaokraglij("podatek", "Podatek od przerzuconych dochodów", netto, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
    return r.wynik(podstawa, podatek)


def zaliczka_nieruchomosciowa(r: Rachunek, d: DaneZbyciaUdzialow) -> Obliczenie:
    """Zaliczka spółki nieruchomościowej od zbycia udziałów przez podmiot zagraniczny, art. 26aa ust. 1 do 3 ustawy o CIT.

    Usługa podaje transakcje jednego zbywcy od pierwszej w oknie do ocenianej włącznie. Ostatnia jest oceniana.
    """
    if not d.transakcje:
        raise ValueError("Zaliczka bez transakcji to błąd programu.")
    if not d.zbywca_zagraniczny:
        raise Odmowa(
            kod=KOD_NIE_DOTYCZY,
            komunikat="Spółka nie pobiera zaliczki od tej transakcji.",
            co_dalej="Zachowaj dane zbywcy.",
            pole="transakcje.0.udzial",
        )
    ocenianej = d.transakcje[-1]
    # Podmiot i osoba fizyczna liczą tę samą zaliczkę, ale z innych przepisów: CIT art. 26aa albo PIT art. 41 ust. 4f do 4h.
    match d.rodzaj_zbywcy:
        case RodzajZbywcy.PODMIOT:
            przepisy_progu = (CIT_26AA_1_2,)
            przepisy_podstawy = (CIT_26AA_1,)
        case RodzajZbywcy.OSOBA_FIZYCZNA:
            # Przed 1.04.2026 przepisu nie ma i `obowiazuje` odmawia, bo znamy go dopiero od tej daty.
            if not r.obowiazuje(KLUCZ_ZBYWCY_FIZYCZNEGO, ocenianej.dzien):
                raise Odmowa(
                    kod=KOD_NIE_DOTYCZY,
                    komunikat="Spółka nie pobiera zaliczki od tej transakcji.",
                    co_dalej="Zachowaj dane zbywcy.",
                    pole="transakcje.0.udzial",
                )
            przepisy_progu = (PIT_41_4G,)
            przepisy_podstawy = (PIT_41_4H,)
        case _ as nieznany:
            assert_never(nieznany)
    udzialy = tuple(
        r.dana(f"transakcja.{n}.udzial", f"Udział w transakcji {n + 1}", t.udzial, Jednostka.ULAMEK)
        for n, t in enumerate(d.transakcje)
    )
    suma_przed = r.suma(
        "udzialy.przed", "Udziały w oknie przed oceniana transakcją", *udzialy[:-1],
        przepisy=przepisy_progu, jednostka=Jednostka.ULAMEK,
    )
    suma = r.suma("udzialy.suma", "Suma udziałów w oknie", *udzialy, przepisy=przepisy_progu, jednostka=Jednostka.ULAMEK)
    prog = r.przepis("cit.nieruchomosciowa_prog")
    przed = r.porownaj(
        "progi.przed", "Próg 5 % osiągnięty przed oceniana transakcją", suma_przed, Relacja.NIE_MNIEJSZE, prog,
        przepisy=przepisy_progu,
    )
    po = r.porownaj(
        "progi.po", "Próg 5 % osiągnięty z oceniana transakcją", suma, Relacja.NIE_MNIEJSZE, prog,
        przepisy=przepisy_progu,
    )
    if not po:
        raise Odmowa(
            kod=KOD_NIE_DOTYCZY,
            komunikat="Spółka nie pobiera zaliczki od tej transakcji.",
            co_dalej="Zachowaj dane zbywcy.",
            pole="transakcje.0.udzial",
        )
    # Gdy próg minął wcześniej, poprzednie transakcje mają już swoją zaliczkę, więc podstawa to tylko ocenianą.
    start = len(d.transakcje) - 1 if przed else 0
    podstawy: list[Kwota] = []
    for n in range(start, len(d.transakcje)):
        t = d.transakcje[n]
        if t.dochod is not None:
            podstawy.append(r.dana(f"transakcja.{n}.podstawa", f"Dochód z transakcji {n + 1}", t.dochod, Jednostka.ZL))
        elif t.wartosc_rynkowa is not None:
            podstawy.append(
                r.dana(
                    f"transakcja.{n}.podstawa", f"Wartość rynkowa udziałów z transakcji {n + 1}",
                    t.wartosc_rynkowa, Jednostka.ZL,
                ),
            )
        else:
            raise Odmowa(
                kod=KOD_BRAK_KWOTY,
                komunikat="Brakuje dochodu albo wartości rynkowej udziałów.",
                co_dalej="Wpisz jedną z tych kwot.",
                pole=f"transakcje.{n}.wartosc_rynkowa",
            )
    podstawa = r.suma("podstawa", "Podstawa zaliczki", *podstawy, przepisy=przepisy_podstawy)
    stawka = r.przepis("cit.nieruchomosciowa_stawka")
    zaliczka_surowa = r.iloczyn("zaliczka_surowa", "Zaliczka 19 % od podstawy", podstawa, stawka, przepisy=przepisy_podstawy)
    zaliczka = r.zaokraglij("podatek", "Zaliczka", zaliczka_surowa, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,))
    r.termin(KLUCZ_TERMINU_ZALICZKI, ocenianej.dzien, jako=KLUCZ_USTALENIA_TERMINU)
    return r.wynik(podstawa, zaliczka)


BRAK_PRZEROZUCONE_RYCZALT = Brak(
    gdy=_GDY_RYCZALT,
    stan=Stan.NIEOBSLUGIWANE,
    kod=KOD_PRZEROZUCONE_RYCZALT,
    komunikat="Program nie liczy podatku od przerzuconych dochodów przy ryczałcie.",
    co_dalej="Sprawdź ten podatek z doradcą.",
    okno=_OKNO_OD_ROKU,
    przepisy=(CIT_28H_1,),
)

WYBOR_PRZERZUCONE: Wybor[DanePrzerzuconych] = Wybor(
    klucz=KLUCZ_WYBORU_PRZERZUCONE,
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_CIT, regula=podatek_przerzucony, okno=_OKNO_OD_ROKU),
        BRAK_PRZEROZUCONE_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBOR_ZALICZKI: Wybor[DaneZbyciaUdzialow] = Wybor(
    klucz=KLUCZ_WYBORU_ZALICZKI,
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_CIT_I_RYCZALT, regula=zaliczka_nieruchomosciowa, okno=_OKNO_OD_ROKU),
        BRAK_FORMA,
    ),
)

WYBORY = (WYBOR_PRZERZUCONE, WYBOR_ZALICZKI)
