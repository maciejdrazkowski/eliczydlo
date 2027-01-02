"""Przykłady operacji wpisów KPiR dla wspólnego testu wejść (N03-1-2).

Każda operacja ma wynik i każdy kod odmowy z jej wejścia ma przykład. Przygotowanie zapisuje wpisy w tej samej
transakcji, w której działa usługa, bo zapis wymaga `transakcja(conn)`. Dane fikcyjne.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir import baza, usluga_wpis
from eliczydlo.moduly.kpir.dane_wpis import (
    KolumnaKpir,
    KwotaWpisu,
    OznaczenieWpisu,
    RodzajDowodu,
    WynikWpisu,
    ZapiszWpis,
    ZrodloWpisu,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.transakcja import transakcja
from tests.moduly.faktury import fabryka_faktur as fab
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odmowa o brak wpisu przychodzi przed zapisem, więc przykład nie przygotowuje księgi."""


def _wpis_reczny(k: Kontekst) -> None:
    """Jeden wpis ręczny z 100,00 zł jako wpis 1, którego storno przykład odwraca."""
    with transakcja(k.conn):
        usluga_wpis.dopisz_wpis(
            k,
            ZapiszWpis(
                data_ujecia=date(2027, 1, 15),
                opis="Zakup blachy",
                kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("100.00")),),
                numer_ksef=None,
                numer_dowodu="FV 1/2027",
                kontrahent_identyfikator="PL1234567890",
                kontrahent_nazwa=None,
                kontrahent_adres=None,
                w_tym_natura=None,
                opis_br=None,
                uwagi=None,
                oznaczenie=OznaczenieWpisu.ZWYKLY,
                rodzaj_dowodu=RodzajDowodu.FAKTURA,
                zrodlo=ZrodloWpisu.RECZNY,
                zrodlo_id=None,
            ),
        )


def _wpis_z_faktury(k: Kontekst) -> None:
    """Wpis z faktury zakupu jako wpis 1: jego storno cofa się w fakturze, więc usługa odmawia."""
    faktura_id = fab.zakup(k.conn, numer="FZ 1/2027", data_wystawienia=date(2027, 1, 10), zatwierdzony=False)
    with transakcja(k.conn):
        usluga_wpis.dopisz_wpis(
            k,
            ZapiszWpis(
                data_ujecia=date(2027, 1, 15),
                opis="Zakup usługi",
                kwoty=(KwotaWpisu(KolumnaKpir.POZOSTALE_WYDATKI, Decimal("50.00")),),
                numer_ksef=None,
                numer_dowodu="FZ 1/2027",
                kontrahent_identyfikator="PL1234567890",
                kontrahent_nazwa=None,
                kontrahent_adres=None,
                w_tym_natura=None,
                opis_br=None,
                uwagi=None,
                oznaczenie=OznaczenieWpisu.ZWYKLY,
                rodzaj_dowodu=RodzajDowodu.FAKTURA,
                zrodlo=ZrodloWpisu.FAKTURA_ZAKUPU,
                zrodlo_id=faktura_id,
                faktura_zakupu_id=faktura_id,
            ),
        )


def _wpis_bez_oznaczenia(k: Kontekst) -> None:
    """Wpis przeniesiony ze starego programu, bez oznaczenia, jako wpis 1."""
    with transakcja(k.conn):
        baza.dodaj(
            k.conn,
            {
                "rok": 2027,
                "lp": 1,
                "data_ujecia": "2027-01-15",
                "opis": "Zakup przeniesiony",
                "rodzaj_zapisu": "pierwotny",
                "numer_dowodu": "FV 9/2026",
                "oznaczenie": None,
                "kasowa": 0,
                "rodzaj_dowodu": "faktura",
                "zrodlo": "reczny",
                "zrodlo_id": None,
                "czesc": 1,
            },
            [{"kolumna": "zakup_towarow", "kwota_gr": 10000}],
            k.zegar.teraz(),
        )


def _opis_dostawy_z_numerem_ksef(k: Kontekst) -> None:
    """Opis dostawy z numerem KSeF jako wpis 1, którego numer nie da się już dopisać."""
    with transakcja(k.conn):
        usluga_wpis.dopisz_wpis(
            k,
            ZapiszWpis(
                data_ujecia=date(2027, 1, 15),
                opis="Dostawa blachy",
                kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("200.00")),),
                numer_ksef="KSEF-2027-0001",
                numer_dowodu=None,
                kontrahent_identyfikator=None,
                kontrahent_nazwa=None,
                kontrahent_adres=None,
                w_tym_natura=None,
                opis_br=None,
                uwagi=None,
                oznaczenie=OznaczenieWpisu.ZWYKLY,
                rodzaj_dowodu=RodzajDowodu.OPIS_DOSTAWY,
                zrodlo=ZrodloWpisu.RECZNY,
                zrodlo_id=None,
            ),
        )


def _opis_dostawy_bez_numeru(k: Kontekst) -> None:
    """Opis dostawy bez numeru jako wpis 1, który przykład uzupełnia numerem."""
    with transakcja(k.conn):
        usluga_wpis.dopisz_wpis(
            k,
            ZapiszWpis(
                data_ujecia=date(2027, 1, 15),
                opis="Dostawa blachy",
                kwoty=(KwotaWpisu(KolumnaKpir.ZAKUP_TOWAROW, Decimal("200.00")),),
                numer_ksef=None,
                numer_dowodu=None,
                kontrahent_identyfikator=None,
                kontrahent_nazwa=None,
                kontrahent_adres=None,
                w_tym_natura=None,
                opis_br=None,
                uwagi=None,
                oznaczenie=OznaczenieWpisu.ZWYKLY,
                rodzaj_dowodu=RodzajDowodu.OPIS_DOSTAWY,
                zrodlo=ZrodloWpisu.RECZNY,
                zrodlo_id=None,
            ),
        )


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="kpir.stornuj_wpis",
        opis="Storno wpisu 1 z 15.01.2027: zapis do zera, lp 2 i kwota -100,00 zł w zakupie towarów.",
        przygotuj=_wpis_reczny,
        teksty=(("wpis_id", "1"), ("data_ujecia", "2027-01-20"), ("powod", "Pomyłka w kwocie")),
        wynik=WynikWpisu(wpis_id=2, rok=2027, lp=2),
    ),
    PrzykladOperacji(
        klucz="kpir.stornuj_wpis",
        opis="Brak wpisu 999: odmowa, nic się nie stornuje.",
        przygotuj=_bez_stanu,
        teksty=(("wpis_id", "999"), ("data_ujecia", "2027-01-20"), ("powod", "Pomyłka w kwocie")),
        wynik=None,
        kod_odmowy="kpir.brak_wpisu",
    ),
    PrzykladOperacji(
        klucz="kpir.stornuj_wpis",
        opis="Wpis z faktury zakupu: storno cofa się w fakturze, więc odmowa tutaj.",
        przygotuj=_wpis_z_faktury,
        teksty=(("wpis_id", "1"), ("data_ujecia", "2027-01-20"), ("powod", "Pomyłka w kwocie")),
        wynik=None,
        kod_odmowy="kpir.storno_u_zrodla",
    ),
    PrzykladOperacji(
        klucz="kpir.stornuj_wpis",
        opis="Wpis przeniesiony bez oznaczenia: storno odmawia, dopóki użytkownik nie wskaże rodzaju.",
        przygotuj=_wpis_bez_oznaczenia,
        teksty=(("wpis_id", "1"), ("data_ujecia", "2027-01-20"), ("powod", "Pomyłka w kwocie")),
        wynik=None,
        kod_odmowy="kpir.wpis_bez_oznaczenia",
    ),
    PrzykladOperacji(
        klucz="kpir.uzupelnij_numer",
        opis="Opis dostawy bez numeru dostaje numer KSeF i numer dowodu, kwota 200,00 zł bez zmian.",
        przygotuj=_opis_dostawy_bez_numeru,
        teksty=(("wpis_id", "1"), ("numer_ksef", "KSEF-2027-0001"), ("numer_dowodu", "FV 1/2027")),
        wynik=WynikWpisu(wpis_id=1, rok=2027, lp=1),
    ),
    PrzykladOperacji(
        klucz="kpir.uzupelnij_numer",
        opis="Brak wpisu 999: odmowa, nic się nie zapisuje.",
        przygotuj=_bez_stanu,
        teksty=(("wpis_id", "999"), ("numer_ksef", "KSEF-2027-0001"), ("numer_dowodu", "FV 1/2027")),
        wynik=None,
        kod_odmowy="kpir.brak_wpisu",
    ),
    PrzykladOperacji(
        klucz="kpir.uzupelnij_numer",
        opis="Opis dostawy ma już numer KSeF: drugi numer odmawia, a pierwszy zostaje.",
        przygotuj=_opis_dostawy_z_numerem_ksef,
        teksty=(("wpis_id", "1"), ("numer_ksef", "KSEF-2027-0002"), ("numer_dowodu", "FV 1/2027")),
        wynik=None,
        kod_odmowy="kpir.numer_juz_jest",
    ),
)
