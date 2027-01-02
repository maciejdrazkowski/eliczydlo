"""Usługa ewidencji VAT: dodanie, storno i wycofanie wpisu oraz odczyty okresu.

Zapisy idą w otwartej transakcji wołającego, bo jedna operacja może obejmować więcej zapisów.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.moduly.vat import baza_wpis as baza
from eliczydlo.moduly.vat.dane_pojazd import PREFIKS_DOWODU_ZMIANY
from eliczydlo.moduly.vat.dane_wpis import (
    EwidencjaOkresu,
    KorektaNaliczonego,
    KwotaPola,
    NowyWpis,
    PodgladWycofania,
    PrawoOdliczenia,
    RodzajWpisu,
    SprzedazWpisana,
    WycofajWpis,
    ZapisanyWpis,
)
from eliczydlo.silnik import dziennik, potwierdzenie
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import wymagaj_aktywnej

_TABELA = "vat_wpis"
# Wpis z przekazania cofa się operacją przekazania, bo samo storno zostawiłoby prezent z numerem wystornowanego wpisu.
_PREFIKS_PREZENTU = "PREZENT-"
_ZDANIE_PREZENT = "To opodatkowane przekazanie. Cofnij je operacją vat.przekazanie_cofnij."
# Korekta zmiany przeznaczenia pojazdu cofa się razem z decyzją, bo samo storno zostawiłoby decyzję bez korekty.
_PREFIKS_ZMIANY = f"{PREFIKS_DOWODU_ZMIANY}-"
_ZDANIE_ZMIANA = "To korekta zmiany przeznaczenia pojazdu. Cofnij zmianę operacją vat.pojazd_zmiana_wycofaj."
_ZDANIE_NIE_CZYNNY = "Ten wpis jest już wycofany."
_RODZAJE_SPRZEDAZY = (RodzajWpisu.SPRZEDAZ, RodzajWpisu.RAPORT_KASY, RodzajWpisu.WEWNETRZNY, RodzajWpisu.DOSTAWA_ART17)
# Pola podstawy sprzedaży w limicie (art. 113 ust. 1 i 2 ustawy o VAT): bez podatku (K_16, K_18, K_20, K_32) i bez
# K_11 i K_12, czyli sprzedaży poza terytorium kraju, która nie jest sprzedażą z art. 2 pkt 22. K_10 wchodzi, żeby
# odmowa rodzaju działała także wtedy, gdy nie ma oznaczenia.
_POLA_PODSTAWY_SPRZEDAZY = ("K_10", "K_13", "K_14", "K_15", "K_17", "K_19", "K_21", "K_22", "K_31")
# Zaliczka, reszta po zaliczce i wpisy zbiorcze nie powtarzają faktury, więc nie są sprawdzane.
_TYPY_BEZ_POWTORKI = ("ZAL", "ROZ")
_RODZAJE_BEZ_POWTORKI = (RodzajWpisu.ZLE_DLUGI, RodzajWpisu.KOREKTA_NALICZONEGO)
# Kody oznaczeń tabel sprzedaży i zakupu oraz GTU; wpis może mieć oznaczenie z każdej z nich.
_TABELE_OZNACZEN = ("vat.oznaczenie_sprzedaz", "vat.oznaczenie_zakup", "vat.gtu")


def _miesiac_tekst(okres: Okres) -> str:
    return f"{okres.od.month:02d}.{okres.od.year}"


def _odmowa(blad: sqlite3.IntegrityError) -> Odmowa:
    # Wyzwalacze zgłaszają odmowy jako IntegrityError z kodem; obcy błąd idzie dalej bez zmiany.
    odmowa = jako_odmowa(blad)
    if odmowa is None:
        raise blad
    return odmowa


def _naglowek(k: Kontekst, wpis_id: int) -> baza.NaglowekWpisu:
    naglowek = baza.naglowek_wpisu(k.conn, wpis_id)
    if naglowek is None:
        raise Odmowa(
            "vat.wpis_nie_istnieje",
            f"Nie ma wpisu VAT o numerze {wpis_id}.",
            "Odśwież listę.",
            pole="wpis_id",
        )
    return naglowek


def _sprawdz_pola(k: Kontekst, w: NowyWpis) -> None:
    if not w.kwoty:
        return
    kody = {wiersz.kod for wiersz in k.przepisy.tabela("vat.pola_ewidencji", w.okres.do).wiersze}
    for numer, kwota in enumerate(w.kwoty):
        if kwota.pole not in kody:
            raise Odmowa(
                "vat.pole_nieznane",
                f"Pole {kwota.pole} nie istnieje w ewidencji VAT za {_miesiac_tekst(w.okres)}.",
                "Wybierz pole z listy na ten okres.",
                pole=f"kwoty.{numer}.pole",
            )


def _sprawdz_oznaczenia(k: Kontekst, w: NowyWpis) -> None:
    if not w.oznaczenia:
        return
    kody: set[str] = set()
    for klucz in _TABELE_OZNACZEN:
        kody |= {wiersz.kod for wiersz in k.przepisy.tabela(klucz, w.okres.do).wiersze}
    for numer, kod in enumerate(w.oznaczenia):
        if kod not in kody:
            raise Odmowa(
                "vat.oznaczenie_nieznane",
                f"Oznaczenie {kod} nie obowiązuje w {_miesiac_tekst(w.okres)}.",
                "Usuń je albo wybierz inne.",
                pole=f"oznaczenia.{numer}",
            )


def _powtorzona(k: Kontekst, w: NowyWpis) -> bool:
    if w.kasowa or w.typ_dokumentu in _TYPY_BEZ_POWTORKI or w.rodzaj in _RODZAJE_BEZ_POWTORKI:
        return False
    # Bez faktury wpis nie ma z czego rozpoznać powtórki, bo zakup dowodu wewnętrznego ma tylko numer.
    if w.faktura_sprzedazy_id is None and w.faktura_zakupu_id is None:
        return False
    return baza.powtorzony_wpis(k.conn, w)


def _sprawdz_wpis(k: Kontekst, w: NowyWpis) -> None:
    _sprawdz_pola(k, w)
    _sprawdz_oznaczenia(k, w)
    if w.prawo_do_odliczenia is PrawoOdliczenia.CZESCIOWE and w.proporcja is None:
        raise Odmowa(
            "vat.wpis_bez_proporcji",
            "Częściowe odliczenie wymaga proporcji.",
            "Podaj proporcję.",
            pole="proporcja",
        )
    if w.waluta != "PLN" and w.kurs is None:
        raise Odmowa(
            "vat.wpis_bez_kursu",
            f"Brakuje kursu waluty {w.waluta}.",
            "Podaj kurs z tabeli NBP.",
            pole="kurs",
        )
    if _powtorzona(k, w):
        raise Odmowa(
            "vat.faktura_juz_wpisana",
            f"Faktura {w.dowod} jest już w ewidencji VAT.",
            "Wycofaj poprzedni wpis, jeżeli chcesz go zmienić.",
            pole="dowod",
        )


def dodaj_wpis(k: Kontekst, w: NowyWpis) -> ZapisanyWpis:
    wymagaj_aktywnej(k.conn, "vat.usluga.dodaj_wpis")
    _sprawdz_wpis(k, w)
    try:
        wpis_id = baza.zapisz(k.conn, w, k.zegar.teraz())
    except sqlite3.IntegrityError as blad:
        raise _odmowa(blad) from blad
    zapisany = baza.zapisany(k.conn, wpis_id)
    dziennik.zapisz(k, "vat.wpis", _TABELA, wpis_id, None, zapisany)
    return zapisany


def stornuj_wpis(k: Kontekst, wpis_id: int, powod: str) -> ZapisanyWpis:
    # Drugie storno tego samego wpisu nie przechodzi indeksem, więc tu go nie sprawdzamy.
    wymagaj_aktywnej(k.conn, "vat.usluga.stornuj_wpis")
    _naglowek(k, wpis_id)
    try:
        storno_id = baza.storno(k.conn, wpis_id, powod, k.zegar.teraz())
    except sqlite3.IntegrityError as blad:
        raise _odmowa(blad) from blad
    zapisany = baza.zapisany(k.conn, storno_id)
    dziennik.zapisz(k, "vat.wpis_storno", _TABELA, storno_id, None, zapisany, powod=powod)
    return zapisany


def powod_nie_wycofac(k: Kontekst, wpis_id: int) -> str | None:
    wpis = _naglowek(k, wpis_id)
    if wpis.dowod.startswith(_PREFIKS_PREZENTU):
        return _ZDANIE_PREZENT
    if wpis.dowod.startswith(_PREFIKS_ZMIANY):
        return _ZDANIE_ZMIANA
    if not wpis.czynny:
        return _ZDANIE_NIE_CZYNNY
    return None


def podglad_wycofaj_wpis(k: Kontekst, p: WycofajWpis) -> PodgladWycofania:
    wpis = _naglowek(k, p.wpis_id)
    return PodgladWycofania(
        skutki=(f"Wpis {wpis.dowod} z {wpis.okres} zostanie wystornowany.",),
        kontrahent=wpis.nazwa_kontrahenta or wpis.nr_kontrahenta or "",
        dowod=wpis.dowod,
        okres=wpis.okres,
        netto=None if wpis.wartosc_gr is None else z_groszy(wpis.wartosc_gr),
        vat=z_groszy(baza.suma_kwot_gr(k.conn, p.wpis_id)),
    )


def wycofaj_wpis(k: Kontekst, p: WycofajWpis) -> ZapisanyWpis:
    wymagaj_aktywnej(k.conn, "vat.usluga.wycofaj_wpis")
    wpis = _naglowek(k, p.wpis_id)
    if wpis.dowod.startswith(_PREFIKS_PREZENTU):
        # Samo storno zostawiłoby prezent z numerem wystornowanego wpisu.
        raise Odmowa(
            "vat.wpis_prezentu",
            "Ten wpis należy do opodatkowanego przekazania.",
            "Cofnij przekazanie operacją vat.przekazanie_cofnij.",
            pole="wpis_id",
        )
    if wpis.dowod.startswith(_PREFIKS_ZMIANY):
        raise Odmowa(
            "vat.wpis_zmiany_przeznaczenia",
            "Ten wpis należy do zmiany przeznaczenia pojazdu.",
            "Cofnij zmianę operacją vat.pojazd_zmiana_wycofaj.",
            pole="wpis_id",
        )
    if not wpis.czynny:
        raise Odmowa(
            "vat.wpis_nie_czynny",
            _ZDANIE_NIE_CZYNNY,
            "Odśwież listę.",
            pole="wpis_id",
        )
    # Podgląd liczy się ponownie w transakcji, żeby potwierdzenie dotyczyło tego, co zostanie wystornowane.
    potwierdzenie.sprawdz(k, podglad_wycofaj_wpis(k, p))
    return stornuj_wpis(k, p.wpis_id, p.powod)


def ewidencja_okresu(k: Kontekst, okres: Okres) -> EwidencjaOkresu:
    wiersze = baza.wiersze_okresu(k.conn, okres)
    sumy: dict[str, KwotaPola] = {}
    for wiersz in wiersze:
        for kwota in wiersz.kwoty:
            poprzednia = sumy.get(kwota.pole)
            suma = kwota.kwota if poprzednia is None else poprzednia.kwota + kwota.kwota
            sumy[kwota.pole] = KwotaPola(kwota.pole, suma)
    return EwidencjaOkresu(okres, wiersze, tuple(sumy[pole] for pole in sorted(sumy)))


def sprzedaz_wpisana(k: Kontekst, okres: Okres) -> tuple[SprzedazWpisana, ...]:
    wiersze = baza.sprzedaz_okresu(k.conn, okres, _RODZAJE_SPRZEDAZY, _POLA_PODSTAWY_SPRZEDAZY)
    return tuple(
        SprzedazWpisana(
            wpis_id=wpis_id,
            dzien=None if dzien is None else date.fromisoformat(dzien),
            rodzaj=RodzajWpisu[rodzaj.upper()],
            pole=pole,
            wartosc_netto=kwota,
            srodek_trwaly=srodek,
        )
        for wpis_id, dzien, rodzaj, pole, kwota, srodek in wiersze
    )


def korekty_naliczonego(k: Kontekst, okres: Okres) -> tuple[KorektaNaliczonego, ...]:
    return tuple(
        KorektaNaliczonego(
            vat_wpis_id=wpis_id,
            dzien=baza.ostatni_dzien(klucz),
            kwota=z_groszy(suma_gr),
            powod=opis or dowod,
        )
        for wpis_id, klucz, opis, dowod, suma_gr in baza.korekty_okresu(k.conn, okres)
    )
