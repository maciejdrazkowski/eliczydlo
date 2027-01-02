"""Usługa rozliczeń w czasie: rata z dekretu źródłowego i rezerwa kosztu, obie przez zapis dekretu.

Zapis idzie w transakcji przez `usluga_dekret`, a każdy skutek ma wpis w dzienniku w tej samej transakcji.
Odmowa przychodzi przed numerem dekretu, więc nie zostawia po sobie dekretu.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi import baza_dekret
from eliczydlo.moduly.ksiegi.dane_dekret import (
    PozycjaDekretu,
    RodzajDowodu,
    Strona,
    WynikDekretu,
    ZapiszDekret,
    ZrodloDekretu,
)
from eliczydlo.moduly.ksiegi.dane_rozliczenie import (
    DaneRaty,
    RodzajRozliczenia,
    ZapiszRate,
    ZapiszRezerweKosztu,
)
from eliczydlo.moduly.ksiegi.reguly_rozliczenie import WYBOR_RATA
from eliczydlo.moduly.ksiegi.usluga_dekret import zapisz_dekret_w_transakcji
from eliczydlo.moduly.ksiegi.usluga_okres import wymagaj_ksiag
from eliczydlo.moduly.ksiegi.usluga_polityka import polityka_na_dzien
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.ponizej_progu_rmk",
    "ksiegi.rata_juz_zapisana",
    "ksiegi.rata_poza_okresem",
    "ksiegi.brak_kwoty_rmk",
    "ksiegi.uzyj_rezerwy_kosztu",
)

# Konta rozliczeń międzyokresowych z planu wzorcowego. Koszt przyszły leży w 640, przychód przyszły w 840.
_KONTO_KOSZTOW_PRZYSZLYCH = "640"
_KONTO_PRZYCHODOW_PRZYSZLYCH = "840"
_KONTO_REZERWY_KOSZTU = "645"


def zapisz_rate(k: Kontekst, p: ZapiszRate) -> WynikDekretu:
    with transakcja(k.conn):
        return _zapisz_rate_w_transakcji(k, p)


def zapisz_rezerwe_kosztu(k: Kontekst, p: ZapiszRezerweKosztu) -> WynikDekretu:
    with transakcja(k.conn):
        dzien = p.miesiac.do
        polecenie = ZapiszDekret(
            data_operacji=dzien,
            data_ujecia=dzien,
            rodzaj_dowodu=RodzajDowodu.WEWNETRZNY,
            numer_dowodu=f"RMB/{p.numer}/{p.miesiac.od:%Y-%m}",
            data_dowodu=None,
            opis=f"Rezerwa kosztu {p.numer} za {p.miesiac.od:%m.%Y}",
            osoba_odpowiedzialna=p.osoba_odpowiedzialna,
            pozycje=(
                PozycjaDekretu(konto=p.konto_wynikowe, strona=Strona.WN, kwota=p.kwota),
                PozycjaDekretu(konto=_KONTO_REZERWY_KOSZTU, strona=Strona.MA, kwota=p.kwota),
            ),
        )
        wynik = zapisz_dekret_w_transakcji(k, polecenie, ZrodloDekretu.RECZNY)
        dziennik.zapisz(k, "ksiegi.rezerwa_kosztu_zapisz", "dekret", wynik.id, None, wynik)
        return wynik


def _zapisz_rate_w_transakcji(k: Kontekst, p: ZapiszRate) -> WynikDekretu:
    dzien = p.miesiac.do
    wymagaj_ksiag(k, dzien)
    if p.rodzaj is RodzajRozliczenia.KOSZT_NIEPONIESIONY:
        raise Odmowa(
            "ksiegi.uzyj_rezerwy_kosztu",
            "Koszt jeszcze nieponiesiony zapisuje się osobną operacją.",
            "Użyj operacji „Rezerwa kosztu”.",
            pole="rodzaj",
        )
    dekret = _dekret(k, p.dekret_id)
    kwota = _kwota_zrodla(k.conn, dekret.id, p.rodzaj)
    if kwota <= 0:
        raise Odmowa(
            "ksiegi.brak_kwoty_rmk",
            "Dekret nie ma dodatniej kwoty na koncie rozliczeń.",
            "Wskaż dekret z kontem 640 albo 840.",
            pole="dekret_id",
        )
    pierwszy = _indeks_miesiaca(p.okres_od.od)
    miesiecy = _indeks_miesiaca(p.okres_do.do) - pierwszy + 1
    numer_raty = _indeks_miesiaca(p.miesiac.od) - pierwszy + 1
    if not 1 <= numer_raty <= miesiecy:
        raise Odmowa(
            "ksiegi.rata_poza_okresem",
            "Miesiąc nie należy do okresu rozliczenia.",
            f"Wybierz miesiąc od {p.okres_od.od:%m.%Y} do {p.okres_do.do:%m.%Y}.",
            pole="miesiac",
        )
    # Próg bierze się z polityki z dnia dekretu źródłowego, więc zmiana progu nie przerywa rozpoczętego rozliczenia.
    prog = polityka_na_dzien(k, dekret.data_ujecia).prog_rmk
    obliczenie = policz(
        WYBOR_RATA,
        DaneRaty(kwota=kwota, miesiecy=miesiecy, numer_raty=numer_raty, prog=prog),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    if obliczenie.ustalenie("ponizej_progu").wartosc is True:
        raise Odmowa(
            "ksiegi.ponizej_progu_rmk",
            f"Kwota jest niższa niż próg {kwota_tekst(prog)} zł z polityki.",
            "Ujmij koszt jednorazowo.",
            pole="dekret_id",
        )
    numer_dowodu = f"RMK/{dekret.id}/{p.miesiac.od:%Y-%m}"
    if _czynny_o_numerze(k.conn, numer_dowodu):
        raise Odmowa(
            "ksiegi.rata_juz_zapisana",
            f"Rata za {p.miesiac.od:%m.%Y} jest już zapisana.",
            "Wystornuj ją, jeżeli jest błędna.",
            pole="miesiac",
        )
    rata = obliczenie.kwota("rata").wartosc
    polecenie = ZapiszDekret(
        data_operacji=dzien,
        data_ujecia=dzien,
        rodzaj_dowodu=RodzajDowodu.ROZLICZENIOWY,
        numer_dowodu=numer_dowodu,
        data_dowodu=None,
        opis=f"Rozliczenie w czasie, rata {numer_raty} z {miesiecy}",
        osoba_odpowiedzialna=p.osoba_odpowiedzialna,
        pozycje=_pozycje_raty(p.rodzaj, p.konto_wynikowe, rata),
    )
    wynik = zapisz_dekret_w_transakcji(k, polecenie, ZrodloDekretu.ROZLICZENIE_W_CZASIE)
    dziennik.zapisz(k, "ksiegi.rata_zapisz", "dekret", wynik.id, None, wynik)
    return wynik


def _dekret(k: Kontekst, dekret_id: int) -> baza_dekret.WierszDekretu:
    wiersz = baza_dekret.wczytaj(k.conn, dekret_id)
    if wiersz is None:
        raise Odmowa("ksiegi.brak_dekretu", "Nie ma takiego dekretu.", "Wybierz dekret z dziennika.", pole="dekret_id")
    return wiersz


def _kwota_zrodla(conn: sqlite3.Connection, dekret_id: int, rodzaj: RodzajRozliczenia) -> Decimal:
    # Koszt przyszły to suma Wn na 640, przychód przyszły to suma Ma na 840. Analityka liczy się do syntetyki.
    konto, strona = _konto_zrodla(rodzaj)
    grosze = sum(
        zapis.kwota_gr
        for zapis in baza_dekret.zapisy(conn, dekret_id)
        if zapis.strona is strona and _na_koncie(zapis.konto_numer, konto)
    )
    return z_groszy(grosze)


def _konto_zrodla(rodzaj: RodzajRozliczenia) -> tuple[str, Strona]:
    # Koszt nieponiesiony nie dociera tutaj, bo usługa odmawia wcześniej.
    if rodzaj is RodzajRozliczenia.PRZYCHOD_PRZYSZLY:
        return _KONTO_PRZYCHODOW_PRZYSZLYCH, Strona.MA
    return _KONTO_KOSZTOW_PRZYSZLYCH, Strona.WN


def _pozycje_raty(
    rodzaj: RodzajRozliczenia, konto_wynikowe: str, rata: Decimal
) -> tuple[PozycjaDekretu, PozycjaDekretu]:
    if rodzaj is RodzajRozliczenia.PRZYCHOD_PRZYSZLY:
        return (
            PozycjaDekretu(konto=_KONTO_PRZYCHODOW_PRZYSZLYCH, strona=Strona.WN, kwota=rata),
            PozycjaDekretu(konto=konto_wynikowe, strona=Strona.MA, kwota=rata),
        )
    return (
        PozycjaDekretu(konto=konto_wynikowe, strona=Strona.WN, kwota=rata),
        PozycjaDekretu(konto=_KONTO_KOSZTOW_PRZYSZLYCH, strona=Strona.MA, kwota=rata),
    )


def _na_koncie(numer: str, syntetyka: str) -> bool:
    return numer == syntetyka or numer.startswith(f"{syntetyka}.")


def _indeks_miesiaca(dzien: date) -> int:
    return dzien.year * 12 + dzien.month


def _czynny_o_numerze(conn: sqlite3.Connection, numer_dowodu: str) -> bool:
    # Czynny dekret to zatwierdzony, niebędący stornem i bez storna, więc po stornie rata wolno zapisać ponownie.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT d.id FROM dekret AS d WHERE d.numer_dowodu = ? AND d.zatwierdzono IS NOT NULL "
        "AND d.rodzaj_zapisu <> 'storno' "
        "AND NOT EXISTS (SELECT 1 FROM dekret AS s WHERE s.koryguje_id = d.id AND s.rodzaj_zapisu = 'storno')",
        (numer_dowodu,),
    ).fetchone()
    return wiersz is not None
