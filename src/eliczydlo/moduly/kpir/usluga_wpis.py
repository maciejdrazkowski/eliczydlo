"""Usługa wpisów KPiR: dopisanie, storno, uzupełnienie numeru i dopięcie faktury do opisu dostawy.

Funkcje zapisu wymagają otwartej transakcji, którą otwiera operacja albo wołający. Ten plik nie importuje
`usluga_obowiazek` ani `vat`: VAT woła `kpir`, więc import w drugą stronę zamknąłby pętlę.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir import baza
from eliczydlo.moduly.kpir.dane_wpis import (
    KolumnaKpir,
    KwotaWpisu,
    OznaczenieWpisu,
    PodgladStorna,
    RodzajDowodu,
    RodzajZapisu,
    StornujWpis,
    UzupelnijNumer,
    WpisZrodla,
    WynikWpisu,
    ZapiszWpis,
    ZrodloWpisu,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import wymagaj_aktywnej

# `kpir.brak_ksiegi` jest w `usluga_obowiazek.KODY_ODMOW`, więc tu się go nie powtarza.
KODY_ODMOW: tuple[str, ...] = (
    "kpir.brak_kwoty",
    "kpir.kolumna_powtorzona",
    "kpir.ulamek_grosza",
    "kpir.pusty_opis",
    "kpir.identyfikator_bez_kraju",
    "kpir.dane_kontrahenta_zbedne",
    "kpir.dowod_bez_kontrahenta",
    "kpir.brak_numeru_dowodu",
    "kpir.natura_ponad_kwote",
    "kpir.brak_opisu_br",
    "kpir.zrodlo_zaksiegowane",
    "kpir.numer_juz_jest",
    "kpir.storno_u_zrodla",
    "kpir.brak_wpisu",
    "kpir.wpis_bez_oznaczenia",
)

OPERACJA_DOPISZ = "kpir.wpis_dopisz"
OPERACJA_STORNO = "kpir.wpis_storno"
OPERACJA_NUMER = "kpir.numer_uzupelnij"
OPERACJA_OPIS_DOSTAWY = "kpir.opis_dostawy_dopnij"

# Przychód od pracodawcy bez potwierdzenia: kod, komunikat i co dalej. Wołają to przychód ręczny i sprzedaż.
ODMOWA_PRACODAWCA: tuple[str, str, str] = (
    "kpir.pracodawca_bez_potwierdzenia",
    "Usługa dla byłego lub obecnego pracodawcy może odebrać prawo do podatku liniowego.",
    "Sprawdź, czy w tym roku wykonujesz albo wykonywałeś te same czynności na etacie, i potwierdź.",
)

# Wpis z tych źródeł cofa się tylko tu, gdzie powstał, a reszta cofa się przez dokument źródłowy.
_ZRODLA_DO_STORNA = frozenset(
    {
        ZrodloWpisu.RECZNY,
        ZrodloWpisu.VAT_OD_BRUTTO,
        ZrodloWpisu.ZMNIEJSZENIE_22P,
        ZrodloWpisu.UTRATA_ZWOLNIENIA_VAT,
        ZrodloWpisu.KOREKTA_VAT,
    }
)
# Źródła bez dowodu obcego nie mają numeru dowodu, więc jego brak ich nie dotyczy.
_ZRODLA_BEZ_NUMERU = frozenset(
    {
        ZrodloWpisu.ODPIS,
        ZrodloWpisu.SPIS,
        ZrodloWpisu.ROZNICA_KURSOWA,
        ZrodloWpisu.VAT_OD_BRUTTO,
        ZrodloWpisu.UTRATA_ZWOLNIENIA_VAT,
        ZrodloWpisu.KOREKTA_VAT,
        ZrodloWpisu.KILOMETROWKA_PRACOWNIKA,
    }
)
_KOLUMNY_PRZYCHODU = frozenset({KolumnaKpir.SPRZEDAZ, KolumnaKpir.POZOSTALE_PRZYCHODY})
_ETYKIETY: dict[KolumnaKpir, str] = {
    KolumnaKpir.SPRZEDAZ: "Sprzedaż",
    KolumnaKpir.POZOSTALE_PRZYCHODY: "Pozostałe przychody",
    KolumnaKpir.ZAKUP_TOWAROW: "Zakup towarów",
    KolumnaKpir.KOSZTY_UBOCZNE: "Koszty uboczne",
    KolumnaKpir.WYNAGRODZENIA: "Wynagrodzenia",
    KolumnaKpir.POZOSTALE_WYDATKI: "Pozostałe wydatki",
    KolumnaKpir.INNE: "Inne",
    KolumnaKpir.BADANIA_ROZWOJ: "Badania i rozwój",
}


def dopisz_wpis(k: Kontekst, p: ZapiszWpis) -> int:
    """Dopisuje wpis jako pierwotny z kolejnym numerem roku. Nie dzieli kwot i nie szuka dat."""
    wymagaj_aktywnej(k.conn, "kpir.dopisz_wpis")
    _sprawdz_ksiege(k, p.data_ujecia)
    opis = _opis(p.opis)
    kwoty = _kwoty_gr(p.kwoty)
    kolumny = frozenset(kolumna for kolumna, _ in kwoty)
    identyfikator = _tekst(p.kontrahent_identyfikator)
    nazwa = _tekst(p.kontrahent_nazwa)
    adres = _tekst(p.kontrahent_adres)
    numer_ksef = _tekst(p.numer_ksef)
    numer_dowodu = _tekst(p.numer_dowodu)
    opis_br = _tekst(p.opis_br)
    _sprawdz_kontrahenta(identyfikator, nazwa, adres, p.rodzaj_dowodu, kolumny)
    _sprawdz_numer(numer_ksef, numer_dowodu, p.rodzaj_dowodu, p.zrodlo)
    natura = _sprawdz_natury(p.w_tym_natura, kwoty)
    if KolumnaKpir.BADANIA_ROZWOJ in kolumny and opis_br is None:
        raise Odmowa(
            "kpir.brak_opisu_br",
            "Koszt badawczo-rozwojowy wymaga opisu.",
            "Wpisz, czego dotyczy koszt.",
            pole="opis_br",
        )
    _sprawdz_zrodla(p.zrodlo, p.zrodlo_id, p.czesc, p.faktura_zakupu_id, p.faktura_sprzedazy_id)
    _sprawdz_zrodlo_zaksiegowane(k.conn, p.zrodlo, p.zrodlo_id, p.faktura_zakupu_id, p.czesc)
    rok = p.data_ujecia.year
    naglowek: dict[str, SqlWartosc] = {
        "rok": rok,
        "lp": baza.nastepny_lp(k.conn, rok),
        "data_ujecia": p.data_ujecia.isoformat(),
        "opis": opis,
        "rodzaj_zapisu": RodzajZapisu.PIERWOTNY.value,
        "numer_ksef": numer_ksef,
        "numer_dowodu": numer_dowodu,
        "kontrahent_identyfikator": identyfikator,
        "kontrahent_nazwa": nazwa,
        "kontrahent_adres": adres,
        "w_tym_natura_gr": natura,
        "opis_br": opis_br,
        "uwagi": _tekst(p.uwagi),
        "oznaczenie": p.oznaczenie.value,
        "kasowa": int(p.kasowa),
        "rodzaj_dowodu": p.rodzaj_dowodu.value,
        "zrodlo": p.zrodlo.value,
        "zrodlo_id": p.zrodlo_id,
        "czesc": p.czesc,
        "faktura_zakupu_id": p.faktura_zakupu_id,
        "faktura_sprzedazy_id": p.faktura_sprzedazy_id,
    }
    kwoty_wpisu: list[dict[str, SqlWartosc]] = [
        {"kolumna": kolumna.value, "kwota_gr": gr} for kolumna, gr in kwoty
    ]
    wpis_id = baza.dodaj(k.conn, naglowek, kwoty_wpisu, k.zegar.teraz())
    dziennik.zapisz(k, OPERACJA_DOPISZ, baza.TABELA, wpis_id, None, naglowek)
    return wpis_id


def dopisz_storno(k: Kontekst, p: StornujWpis) -> int:
    """Storno czynnego wpisu: kopia z odwróconymi kwotami i nowym numerem roku storna."""
    wymagaj_aktywnej(k.conn, "kpir.dopisz_storno")
    wiersz = _czynny(k.conn, p.wpis_id)
    oznaczenie = _sprawdz_storno(k, wiersz, p.powod, p.data_ujecia)
    rok = p.data_ujecia.year
    # Storno nie przenosi wartości dopinanych, więc oryginału podajemy je w nagłówku.
    naglowek: dict[str, SqlWartosc] = {
        "rok": rok,
        "lp": baza.nastepny_lp(k.conn, rok),
        "data_ujecia": p.data_ujecia.isoformat(),
        "oznaczenie": oznaczenie.value,
        "numer_ksef": wiersz.numer_ksef,
        "numer_dowodu": wiersz.numer_dowodu,
        "faktura_zakupu_id": wiersz.faktura_zakupu_id,
    }
    storno_id = baza.stornuj(k.conn, wiersz.id, naglowek, p.powod.strip(), k.zegar.teraz())
    dziennik.zapisz(k, OPERACJA_STORNO, baza.TABELA, storno_id, None, naglowek)
    return storno_id


def uzupelnij_numer(k: Kontekst, p: UzupelnijNumer) -> None:
    """Dopina numer KSeF albo numer dowodu, który był pusty. Kwoty się nie zmieniają, także w zamkniętym miesiącu."""
    wymagaj_aktywnej(k.conn, "kpir.uzupelnij_numer")
    wiersz = _czynny(k.conn, p.wpis_id)
    wartosci = _numery(wiersz, p.numer_ksef, p.numer_dowodu)
    if not wartosci:
        return
    baza.dopnij(k.conn, wiersz.id, wartosci)
    przed, po = _przed_po(wiersz, wartosci)
    dziennik.zapisz(k, OPERACJA_NUMER, baza.TABELA, wiersz.id, przed, po)


def dopnij_fakture_do_opisu(
    k: Kontekst,
    wpis_id: int,
    faktura_zakupu_id: int,
    numer_ksef: str | None,
    numer_dowodu: str | None,
) -> None:
    """Dopina fakturę zakupu do czynnego opisu dostawy, który jeszcze jej nie ma. Wymaga otwartej transakcji."""
    wymagaj_aktywnej(k.conn, "kpir.dopnij_fakture_do_opisu")
    wiersz = _czynny(k.conn, wpis_id)
    if wiersz.rodzaj_dowodu is not RodzajDowodu.OPIS_DOSTAWY or wiersz.faktura_zakupu_id is not None:
        raise ValueError("Fakturę dopina się tylko do czynnego opisu dostawy bez faktury. To błąd wołającego.")
    wartosci = _numery(wiersz, numer_ksef, numer_dowodu)
    wartosci["faktura_zakupu_id"] = faktura_zakupu_id
    baza.dopnij(k.conn, wpis_id, wartosci)
    przed, po = _przed_po(wiersz, wartosci)
    dziennik.zapisz(k, OPERACJA_OPIS_DOSTAWY, baza.TABELA, wpis_id, przed, po)


def wpis_zrodla(k: Kontekst, zrodlo: ZrodloWpisu, zrodlo_id: int) -> WpisZrodla | None:
    """Czynny wpis pierwszej części tego źródła. Brak wpisu albo wpis wystornowany daje None."""
    wiersz = baza.wpis_zrodla(k.conn, zrodlo.value, zrodlo_id)
    if wiersz is None:
        return None
    wpis_id, data_ujecia, kwota_gr = wiersz
    return WpisZrodla(id=wpis_id, data_ujecia=date.fromisoformat(data_ujecia), kwota=z_groszy(kwota_gr))


def podglad_storna(k: Kontekst, p: StornujWpis) -> PodgladStorna:
    """Potwierdzenie storna: opis, dzień i kwoty wpisu, który się odwraca. Sprawdza te same odmowy co zapis."""
    wiersz = sprawdz_zrodlo_do_storna(k, p.wpis_id)
    _sprawdz_storno(k, wiersz, p.powod, p.data_ujecia)
    kwoty = "; ".join(
        f"{_ETYKIETY[KolumnaKpir(kolumna)]} {kwota_tekst(z_groszy(kwota_gr))} zł"
        for kolumna, kwota_gr in baza.kwoty(k.conn, wiersz.id)
    )
    return PodgladStorna(opis=wiersz.opis, dzien=f"{p.data_ujecia:%d.%m.%Y}", kwoty=kwoty)


def wynik_wpisu(conn: sqlite3.Connection, wpis_id: int) -> WynikWpisu:
    """Numer roku i pozycji zapisanego wpisu, do wyniku operacji."""
    wiersz = baza.wczytaj(conn, wpis_id)
    if wiersz is None or wiersz.lp is None:
        raise ValueError(f"Wpis {wpis_id} nie istnieje albo nie ma numeru. To błąd programu.")
    return WynikWpisu(wpis_id=wpis_id, rok=wiersz.rok, lp=wiersz.lp)


def _sprawdz_ksiege(k: Kontekst, dzien: date) -> None:
    if k.firma.na_dzien(dzien).ksiega is not Ksiega.KPIR:
        raise Odmowa(
            "kpir.brak_ksiegi",
            "W tym czasie firma nie prowadziła KPiR.",
            "Sprawdź datę albo formę opodatkowania w ustawieniach firmy.",
            pole="data_ujecia",
        )


def _tekst(tekst: str | None) -> str | None:
    # Pusty napis nie jest wartością, bo brak wartości to NULL.
    if tekst is None:
        return None
    return tekst.strip() or None


def _opis(opis: str) -> str:
    tekst = opis.strip()
    if not tekst:
        raise Odmowa(
            "kpir.pusty_opis",
            "Wpis musi mieć opis zdarzenia.",
            "Wpisz krótko, czego dotyczy, na przykład „zakup blachy”.",
            pole="opis",
        )
    return tekst


def _grosze(kwota: Decimal, pole: str) -> int:
    grosze = kwota.scaleb(2)
    if grosze != grosze.to_integral_value():
        raise Odmowa(
            "kpir.ulamek_grosza",
            "Kwota ma więcej niż dwa miejsca po przecinku.",
            "Podaj kwotę w pełnych groszach.",
            pole=pole,
        )
    return int(grosze)


def _kwoty_gr(kwoty: tuple[KwotaWpisu, ...]) -> tuple[tuple[KolumnaKpir, int], ...]:
    if not kwoty:
        raise Odmowa(
            "kpir.brak_kwoty",
            "Wpis musi mieć co najmniej jedną kwotę.",
            "Wpisz kwotę i kolumnę.",
            pole="kwoty",
        )
    kolumny = [kwota.kolumna for kwota in kwoty]
    if len(set(kolumny)) != len(kolumny):
        raise Odmowa(
            "kpir.kolumna_powtorzona",
            "Ta sama kolumna występuje dwa razy.",
            "Podaj jedną kwotę na kolumnę.",
            pole="kwoty",
        )
    return tuple((kwota.kolumna, _grosze(kwota.kwota, "kwoty")) for kwota in kwoty)


def _sprawdz_kontrahenta(
    identyfikator: str | None,
    nazwa: str | None,
    adres: str | None,
    rodzaj_dowodu: RodzajDowodu,
    kolumny: frozenset[KolumnaKpir],
) -> None:
    if identyfikator is None:
        return
    if re.match(r"[A-Z]{2}", identyfikator) is None:
        raise Odmowa(
            "kpir.identyfikator_bez_kraju",
            "Identyfikator musi zaczynać się od kodu kraju.",
            "Wpisz na przykład PL i numer NIP.",
            pole="kontrahent_identyfikator",
        )
    if nazwa is not None or adres is not None:
        raise Odmowa(
            "kpir.dane_kontrahenta_zbedne",
            "Przy identyfikatorze nie podaje się nazwy ani adresu.",
            "Usuń nazwę i adres.",
            pole="kontrahent_nazwa",
        )
    if rodzaj_dowodu in (RodzajDowodu.RAPORT_FISKALNY, RodzajDowodu.DOWOD_WEWNETRZNY) and kolumny & _KOLUMNY_PRZYCHODU:
        raise Odmowa(
            "kpir.dowod_bez_kontrahenta",
            "Raport fiskalny i dowód wewnętrzny sprzedaży nie mają danych kontrahenta.",
            "Usuń dane kontrahenta.",
            pole="kontrahent_identyfikator",
        )


def _sprawdz_numer(
    numer_ksef: str | None,
    numer_dowodu: str | None,
    rodzaj_dowodu: RodzajDowodu,
    zrodlo: ZrodloWpisu,
) -> None:
    if numer_ksef is not None or numer_dowodu is not None:
        return
    if rodzaj_dowodu in (RodzajDowodu.RAPORT_FISKALNY, RodzajDowodu.OPIS_DOSTAWY) or zrodlo in _ZRODLA_BEZ_NUMERU:
        return
    raise Odmowa(
        "kpir.brak_numeru_dowodu",
        "Brakuje numeru dowodu.",
        "Wpisz numer KSeF albo inny numer dowodu.",
        pole="numer_dowodu",
    )


def _sprawdz_natury(w_tym_natura: Decimal | None, kwoty: tuple[tuple[KolumnaKpir, int], ...]) -> int | None:
    if w_tym_natura is None:
        return None
    natura = _grosze(w_tym_natura, "w_tym_natura")
    wynagrodzenia = sum(gr for kolumna, gr in kwoty if kolumna is KolumnaKpir.WYNAGRODZENIA)
    if natura > wynagrodzenia:
        raise Odmowa(
            "kpir.natura_ponad_kwote",
            "Część w naturze jest większa niż kwota wynagrodzeń.",
            "Popraw kwotę.",
            pole="w_tym_natura",
        )
    return natura


def _sprawdz_zrodla(
    zrodlo: ZrodloWpisu,
    zrodlo_id: int | None,
    czesc: int,
    faktura_zakupu_id: int | None,
    faktura_sprzedazy_id: int | None,
) -> None:
    # Te błędy nie zależą od danych użytkownika, bo wołający składa wpis, więc to błąd programu.
    if (zrodlo is ZrodloWpisu.RECZNY) != (zrodlo_id is None):
        raise ValueError("Źródło ręczne nie ma numeru źródła, a każde inne go ma. To błąd wołającego.")
    if czesc < 1:
        raise ValueError("Część wpisu zaczyna się od 1. To błąd wołającego.")
    if faktura_zakupu_id is not None and faktura_sprzedazy_id is not None:
        raise ValueError("Wpis dotyczy najwyżej jednej faktury. To błąd wołającego.")


def _sprawdz_zrodlo_zaksiegowane(
    conn: sqlite3.Connection,
    zrodlo: ZrodloWpisu,
    zrodlo_id: int | None,
    faktura_zakupu_id: int | None,
    czesc: int,
) -> None:
    # Źródło ręczne nie ma numeru, więc nie ma z czym go porównać.
    if zrodlo_id is None:
        return
    lp = baza.czynny_lp_zrodla(conn, zrodlo.value, zrodlo_id, faktura_zakupu_id, czesc)
    if lp is not None:
        raise Odmowa(
            "kpir.zrodlo_zaksiegowane",
            f"To zdarzenie jest już w księdze (pozycja {lp}).",
            "Najpierw stornuj tę pozycję.",
        )


def _czynny(conn: sqlite3.Connection, wpis_id: int) -> baza.WierszWpisu:
    wiersz = baza.czynny(conn, wpis_id)
    if wiersz is None:
        raise Odmowa("kpir.brak_wpisu", "Nie ma takiego wpisu.", "Wybierz wpis z księgi.", pole="wpis_id")
    return wiersz


def sprawdz_zrodlo_do_storna(k: Kontekst, wpis_id: int) -> baza.WierszWpisu:
    """Odmowa, gdy wpis powstał z dokumentu albo zdarzenia, którego storno idzie tam, gdzie powstał.

    Operacja `kpir.stornuj_wpis` woła to przed storno i przed podglądem. Usługa `dopisz_storno` tego nie sprawdza,
    bo faktura cofa własne wpisy tą samą usługą.
    """
    wiersz = _czynny(k.conn, wpis_id)
    if wiersz.zrodlo not in _ZRODLA_DO_STORNA or (
        wiersz.rodzaj_dowodu is RodzajDowodu.OPIS_DOSTAWY and wiersz.faktura_zakupu_id is not None
    ):
        raise Odmowa(
            "kpir.storno_u_zrodla",
            "Ten wpis powstał z innego dokumentu.",
            "Cofnij go tam, gdzie powstał.",
            pole="wpis_id",
        )
    return wiersz


def _sprawdz_storno(k: Kontekst, wiersz: baza.WierszWpisu, powod: str, dzien: date) -> OznaczenieWpisu:
    if wiersz.oznaczenie is None:
        raise Odmowa(
            "kpir.wpis_bez_oznaczenia",
            f"Pozycja {wiersz.lp} z {wiersz.rok} nie ma oznaczenia.",
            "Zaznacz, czy to zwykły wpis, zbycie składnika, składki społeczne czy składka zdrowotna właściciela.",
            pole="wpis_id",
        )
    _sprawdz_ksiege(k, dzien)
    return wiersz.oznaczenie


def _numer_juz_jest(pole: str) -> Odmowa:
    return Odmowa(
        "kpir.numer_juz_jest",
        "Ten numer jest już wpisany.",
        "Błędny wpis stornuj i zapisz od nowa.",
        pole=pole,
    )


def _numery(
    wiersz: baza.WierszWpisu,
    numer_ksef: str | None,
    numer_dowodu: str | None,
) -> dict[str, SqlWartosc]:
    # Numer wpisany raz się nie zmienia, więc drugi numer do tego samego wpisu to odmowa, a nie nadpisanie.
    wartosci: dict[str, SqlWartosc] = {}
    ksef = _tekst(numer_ksef)
    if ksef is not None:
        if wiersz.numer_ksef is not None:
            raise _numer_juz_jest("numer_ksef")
        wartosci["numer_ksef"] = ksef
    dowod = _tekst(numer_dowodu)
    if dowod is not None:
        if wiersz.numer_dowodu is not None:
            raise _numer_juz_jest("numer_dowodu")
        wartosci["numer_dowodu"] = dowod
    return wartosci


def _przed_po(
    wiersz: baza.WierszWpisu,
    wartosci: dict[str, SqlWartosc],
) -> tuple[dict[str, SqlWartosc], dict[str, SqlWartosc]]:
    przed: dict[str, SqlWartosc] = {
        "numer_ksef": wiersz.numer_ksef,
        "numer_dowodu": wiersz.numer_dowodu,
        "faktura_zakupu_id": wiersz.faktura_zakupu_id,
    }
    return przed, {**przed, **wartosci}
