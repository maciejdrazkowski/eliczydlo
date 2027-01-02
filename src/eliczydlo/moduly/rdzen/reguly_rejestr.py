"""Reguły danych uzupełniających do urzędu i REGON: termin NIP-8, termin danych do REGON i zmiana wpisu w REGON."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.rdzen.dane_rejestr import DaneUzupelniajace, DaneZmianyRegon, PierwszaSprzedaz, ZmianaRegon
from eliczydlo.moduly.rdzen.podstawy import (
    BRAK_ZOO,
    NIP_5_2C,
    NIP_6_1,
    REGON_42_6,
    REGON_42_6A,
    REGON_42_7_1,
    REGON_42_11,
)
from eliczydlo.moduly.rdzen.podstawy_firma import NIP_5_2B_2
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, dzien_przed
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("rdzen.regon_zmiana_krs", "rdzen.regon_bez_krs", "rdzen.regon_przez_ceidg")

# Dane uzupełniające do REGON od 27.02.2023 (art. 42 ust. 6a ustawy o statystyce publicznej, DU/1995/439).
OD_REGON = date(2023, 2, 27)
# Od 1.11.2028 zmiany spółki cywilnej przekazuje CEIDG (art. 42 ust. 7 pkt 1), a wniosek obowiązuje do 31.10.2028.
OD_CEIDG_SPOLKI = date(2028, 11, 1)
KONIEC_WNIOSKU_SPOLKI_CYWILNEJ = date(2028, 10, 31)

_OKNO_OD_REGON = Okno(OD_REGON, None)
_OKNO_WNIOSKU_SPOLKI_CYWILNEJ = Okno(OD_REGON, KONIEC_WNIOSKU_SPOLKI_CYWILNEJ)
_OKNO_OD_CEIDG_SPOLKI = Okno(OD_CEIDG_SPOLKI, None)
_KLUCZ_TERMINU_REGON = "rdzen.termin_aktualizacji_regon"


# Kod, komunikat i co dalej dla zasady tylko spółki z o.o. są wspólne z resztą modułu.
_KOD_ZOO, _KOMUNIKAT_ZOO, _CO_DALEJ_ZOO = BRAK_ZOO
# Zmianę REGON przekazuje CEIDG: tak samo dla JDG i dla spółki cywilnej po 1.11.2028.
_KOD_CEIDG = "rdzen.regon_przez_ceidg"
_KOMUNIKAT_CEIDG = "Zmiany w REGON przekazuje CEIDG."
_CO_DALEJ_CEIDG = "Zmień wpis w CEIDG."


def _czesci(d: DaneUzupelniajace) -> tuple[tuple[str, bool], ...]:
    # Kolejność jak w art. 5 ust. 2b pkt 2 ustawy o NIP (DU/1995/702), bo tak wypisuje się braki.
    return (
        ("skrócona nazwa", d.skrocona_nazwa),
        ("rachunki bankowe", d.rachunki),
        ("adresy miejsc prowadzenia działalności", d.miejsca_dzialalnosci),
        ("dane prowadzącego dokumentację", d.prowadzacy_ksiegi),
        ("miejsce dokumentacji", d.miejsce_dokumentacji),
        ("dane kontaktowe", d.kontakt),
    )


def dane_uzupelniajace(r: Rachunek, d: DaneUzupelniajace) -> Obliczenie:
    termin_nip = r.termin("rdzen.termin_danych_nip", d.wpis_krs, jako="termin_nip")
    termin_regon = r.termin("rdzen.termin_danych_regon", d.wpis_krs, jako="termin_regon")
    # Termin z ustawy to 21 dni od wpisu, ale podatnik VAT musi zgłosić NIP przed pierwszą sprzedażą (art. 6 ust. 1).
    # Dlatego najbezpieczniejszy dzień to wcześniejszy z obu, a spóźnienie ocenia się według 21 dni.
    sprzedaz = d.pierwsza_czynnosc if d.sprzedaz is PierwszaSprzedaz.DZIEN else None
    if sprzedaz is not None and r.porownaj_dni(
        "sprzedaz_po_wpisie",
        "Pierwsza sprzedaż była po wpisie do KRS",
        sprzedaz,
        Relacja.WIEKSZE,
        d.wpis_krs,
        przepisy=(NIP_6_1,),
    ):
        nip_do = min(termin_nip.dzien, dzien_przed(sprzedaz))
        r.ustal(
            "nip_do",
            "Najbezpieczniej złóż NIP-8 do",
            nip_do,
            "Wcześniejszy z terminu 21 dni i dnia przed pierwszą sprzedażą.",
            (NIP_5_2C, NIP_6_1),
        )
    else:
        nip_do = termin_nip.dzien
        r.ustal("nip_do", "Najbezpieczniej złóż NIP-8 do", nip_do, "Termin 21 dni od wpisu do KRS.", (NIP_5_2C,))
        if d.sprzedaz is not PierwszaSprzedaz.NIE_WPISANO:
            r.ustal(
                "zloz_od_razu",
                "Złóż od razu",
                True,
                "Pierwsza sprzedaż była przed wpisem albo w dniu wpisu.",
                (NIP_6_1,),
            )
    braki = tuple(nazwa for nazwa, jest in _czesci(d) if not jest)
    r.ustal(
        "braki_danych",
        "Brakujące części danych uzupełniających",
        ", ".join(braki) if braki else "brak",
        "Części z art. 5 ust. 2b pkt 2 ustawy o NIP, które nie są przygotowane.",
        (NIP_5_2B_2,),
    )
    if d.zlozono_nip is not None:
        r.porownaj_dni(
            "nip_w_terminie",
            "NIP-8 złożono w terminie 21 dni",
            d.zlozono_nip,
            Relacja.NIE_WIEKSZE,
            termin_nip.dzien,
            przepisy=(NIP_5_2C,),
        )
    if d.zlozono_regon is not None:
        r.porownaj_dni(
            "regon_w_terminie",
            "Dane do REGON złożono w terminie 21 dni",
            d.zlozono_regon,
            Relacja.NIE_WIEKSZE,
            termin_regon.dzien,
            przepisy=(REGON_42_6A,),
        )
    return r.wynik()


def aktualizacja_regon_krs(r: Rachunek, d: DaneZmianyRegon) -> Obliczenie:
    # Spółka z KRS zgłasza do REGON tylko dane uzupełniające. Zmiany z KRS i skreślenie idą z KRS automatycznie.
    match d.zmiana:
        case ZmianaRegon.DANE_UZUPELNIAJACE:
            r.termin(_KLUCZ_TERMINU_REGON, d.dzien, jako="termin_aktualizacji")
        case ZmianaRegon.DANE_Z_KRS | ZmianaRegon.SKRESLENIE:
            r.ustal(
                "automatycznie",
                "Zmiana przechodzi z KRS do REGON automatycznie",
                True,
                "Bez zgłoszenia, bezpośrednio po zamieszczeniu danych z KRS.",
                (REGON_42_11,),
            )
        case ZmianaRegon.INNE_DANE:
            raise Odmowa(
                kod="rdzen.regon_zmiana_krs",
                komunikat="Spółka z KRS zgłasza do REGON tylko dane uzupełniające.",
                co_dalej="Wybierz dane uzupełniające albo zmień wpis w KRS.",
                pole="zmiana",
            )
        case _ as nieznana:
            assert_never(nieznana)
    return r.wynik()


def aktualizacja_regon_wniosek(r: Rachunek, d: DaneZmianyRegon) -> Obliczenie:
    # Spółka cywilna nie ma wpisu w KRS, więc każdą zmianę zgłasza wnioskiem w ciągu 7 dni.
    if d.zmiana is ZmianaRegon.DANE_Z_KRS:
        raise Odmowa(
            kod="rdzen.regon_bez_krs",
            komunikat="Spółka cywilna nie ma wpisu w KRS.",
            co_dalej="Wybierz inny rodzaj zmiany.",
            pole="zmiana",
        )
    r.ustal("wniosek", "Zmianę zgłasza się wnioskiem", True, "Wniosek do urzędu statystycznego.", (REGON_42_6,))
    r.termin(_KLUCZ_TERMINU_REGON, d.dzien, jako="termin_aktualizacji")
    return r.wynik()


W_DANE: Wybor[DaneUzupelniajace] = Wybor(
    klucz="rdzen.dane_uzupelniajace",
    od=OD_REGON,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.SPOLKA_ZOO,)), dane_uzupelniajace, _OKNO_OD_REGON),
        Brak(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
            stan=Stan.NIE_DOTYCZY,
            kod=_KOD_ZOO,
            komunikat=_KOMUNIKAT_ZOO,
            co_dalej=_CO_DALEJ_ZOO,
            okno=_OKNO_OD_REGON,
        ),
    ),
)

W_ZMIANY_REGON: Wybor[DaneZmianyRegon] = Wybor(
    klucz="rdzen.aktualizacja_regon",
    od=OD_REGON,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.SPOLKA_ZOO,)), aktualizacja_regon_krs, _OKNO_OD_REGON),
        Wiersz(Gdy(forma=(Forma.SPOLKA_CYWILNA,)), aktualizacja_regon_wniosek, _OKNO_WNIOSKU_SPOLKI_CYWILNEJ),
        Brak(
            gdy=Gdy(forma=(Forma.SPOLKA_CYWILNA,)),
            stan=Stan.NIE_DOTYCZY,
            kod=_KOD_CEIDG,
            komunikat=_KOMUNIKAT_CEIDG,
            co_dalej=_CO_DALEJ_CEIDG,
            okno=_OKNO_OD_CEIDG_SPOLKI,
            przepisy=(REGON_42_7_1,),
        ),
        Brak(
            gdy=Gdy(forma=(Forma.JDG,)),
            stan=Stan.NIE_DOTYCZY,
            kod=_KOD_CEIDG,
            komunikat=_KOMUNIKAT_CEIDG,
            co_dalej=_CO_DALEJ_CEIDG,
            okno=_OKNO_OD_REGON,
            przepisy=(REGON_42_7_1,),
        ),
    ),
)
