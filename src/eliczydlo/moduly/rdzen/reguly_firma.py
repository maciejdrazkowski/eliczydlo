"""Reguła zgłoszenia zmiany danych firmy: gdzie zgłosić, w jakim terminie i czy przepis go podaje."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.rdzen.dane_firma import DaneZmiany, ZmianaDanych
from eliczydlo.moduly.rdzen.podstawy_firma import (
    CEIDG_15_1_1A,
    CEIDG_15_1_1B,
    CEIDG_15_1_3,
    KRS_22_1,
    NIP_5_2B_2,
    NIP_5_3,
    NIP_5_4,
    NIP_9_1,
)
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Zgłoszenie zmiany ma regułę od 12.06.2024, gdy zaczął obowiązywać termin wniosku do KRS.
OD = date(2024, 6, 12)

KODY_ODMOW: tuple[str, ...] = ("rdzen.zmiana_nie_dotyczy_spolki",)

_OPIS_GDZIE = "Miejsce zgłoszenia wynika z formy firmy i z rodzaju zmiany."
_OPIS_BEZ_TERMINU = "Litera b art. 15 ust. 1 pkt 1 CEIDG nie podaje terminu, więc program go nie liczy."


def zmiana_jdg(r: Rachunek, d: DaneZmiany) -> Obliczenie:
    match d.zmiana:
        case (
            ZmianaDanych.NAZWISKO
            | ZmianaDanych.NAZWA_FIRMY
            | ZmianaDanych.OBYWATELSTWO
            | ZmianaDanych.ADRES
            | ZmianaDanych.KONTAKT
            | ZmianaDanych.PKD
        ):
            r.ustal("gdzie", "Gdzie zgłosić zmianę", "CEIDG", _OPIS_GDZIE, (CEIDG_15_1_1A,))
            r.termin("rdzen.termin_zmiany_ceidg", r.dzien)
        case ZmianaDanych.DATA_DZIALALNOSCI:
            r.ustal("gdzie", "Gdzie zgłosić zmianę", "CEIDG", _OPIS_GDZIE, (CEIDG_15_1_1B,))
            r.ustal("bez_terminu", "Przepis nie podaje terminu", True, _OPIS_BEZ_TERMINU, (CEIDG_15_1_1B,))
        case ZmianaDanych.RACHUNEK_FIRMOWY | ZmianaDanych.KSIEGOWY | ZmianaDanych.MIEJSCE_KSIAG:
            r.ustal(
                "gdzie",
                "Gdzie zgłosić zmianę",
                "CEIDG, część dla urzędu skarbowego",
                _OPIS_GDZIE,
                (NIP_9_1,),
            )
            r.termin("rdzen.termin_aktualizacji_nip", r.dzien)
        case _ as nieznana:
            assert_never(nieznana)
    return r.wynik()


def zmiana_spolki_cywilnej(r: Rachunek, d: DaneZmiany) -> Obliczenie:
    match d.zmiana:
        case ZmianaDanych.NAZWISKO:
            # Nazwisko wspólnika jest też w NIP-2 spółki, bo NIP obejmuje dane wspólników (art. 5 ust. 3 pkt 2),
            # więc zgłasza się je w CEIDG wspólnika i w NIP-2 spółki, każde w 7 dni.
            r.ustal(
                "gdzie",
                "Gdzie zgłosić zmianę",
                "CEIDG wspólnika i urząd skarbowy, NIP-2",
                _OPIS_GDZIE,
                (CEIDG_15_1_1A, CEIDG_15_1_3, NIP_5_3, NIP_9_1),
            )
            r.termin("rdzen.termin_zmiany_ceidg", r.dzien)
            r.termin("rdzen.termin_aktualizacji_nip", r.dzien)
        case ZmianaDanych.OBYWATELSTWO:
            # Te dane dotyczą osoby wspólnika, więc zgłasza się je w CEIDG tej osoby.
            r.ustal("gdzie", "Gdzie zgłosić zmianę", "CEIDG wspólnika", _OPIS_GDZIE, (CEIDG_15_1_1A, CEIDG_15_1_3))
            r.termin("rdzen.termin_zmiany_ceidg", r.dzien)
        case (
            ZmianaDanych.NAZWA_FIRMY
            | ZmianaDanych.ADRES
            | ZmianaDanych.KONTAKT
            | ZmianaDanych.PKD
            | ZmianaDanych.DATA_DZIALALNOSCI
            | ZmianaDanych.RACHUNEK_FIRMOWY
            | ZmianaDanych.KSIEGOWY
            | ZmianaDanych.MIEJSCE_KSIAG
        ):
            r.ustal(
                "gdzie",
                "Gdzie zgłosić zmianę",
                "urząd skarbowy, NIP-2",
                _OPIS_GDZIE,
                (NIP_9_1, NIP_5_3, NIP_5_4),
            )
            r.termin("rdzen.termin_aktualizacji_nip", r.dzien)
        case _ as nieznana:
            assert_never(nieznana)
    return r.wynik()


def zmiana_spolki_zoo(r: Rachunek, d: DaneZmiany) -> Obliczenie:
    match d.zmiana:
        case ZmianaDanych.RACHUNEK_FIRMOWY | ZmianaDanych.KONTAKT | ZmianaDanych.KSIEGOWY | ZmianaDanych.MIEJSCE_KSIAG:
            r.ustal("gdzie", "Gdzie zgłosić zmianę", "urząd skarbowy, NIP-8", _OPIS_GDZIE, (NIP_9_1, NIP_5_2B_2))
            r.termin("rdzen.termin_aktualizacji_nip", r.dzien)
        case ZmianaDanych.NAZWA_FIRMY | ZmianaDanych.ADRES | ZmianaDanych.PKD:
            r.ustal("gdzie", "Gdzie zgłosić zmianę", "KRS", _OPIS_GDZIE, (KRS_22_1,))
            r.termin("ksiegi.termin_wniosku_krs", r.dzien)
        case ZmianaDanych.NAZWISKO | ZmianaDanych.OBYWATELSTWO | ZmianaDanych.DATA_DZIALALNOSCI:
            raise Odmowa(
                "rdzen.zmiana_nie_dotyczy_spolki",
                "Ta zmiana dotyczy osoby, a nie spółki z o.o.",
                "Zmianę danych członka zarządu zgłoś w KRS.",
                pole="zmiana",
            )
        case _ as nieznana:
            assert_never(nieznana)
    return r.wynik()


ZGLOSZENIE_ZMIANY = Wybor(
    klucz="rdzen.zgloszenie_zmiany",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.JDG,)), regula=zmiana_jdg, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)), regula=zmiana_spolki_cywilnej, okno=Okno(OD, None)),
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=zmiana_spolki_zoo, okno=Okno(OD, None)),
    ),
)

WYBORY: tuple[Wybor[DaneZmiany], ...] = (ZGLOSZENIE_ZMIANY,)
