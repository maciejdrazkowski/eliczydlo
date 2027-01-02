"""Spis z natury KPiR: zapis, poprawka, przejęcie i wycofanie spisu, lista spisów i zobowiązanie wyceny.

Wycenę liczą reguły N03-1-9, a wpis do księgi dopisuje `usluga_wpis`. Wskaźnik bierze sumy z `usluga_ksiega`,
więc `usluga_ksiega` importuje tę usługę dopiero w czasie pracy (jak w `strona.ekrany.kpir_wpis`), żeby nie było cyklu.
Zapisy wymagają otwartej transakcji, którą otwiera operacja.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.kpir import baza, usluga_ksiega, usluga_wpis
from eliczydlo.moduly.kpir.dane_spis import (
    PodgladSpisu,
    PokazSpisy,
    PozycjaSpisu,
    PrzejmijSpis,
    RodzajSpisu,
    Spis,
    WycofajSpis,
    WynikSpisow,
    WynikSpisu,
    ZapiszSpis,
)
from eliczydlo.moduly.kpir.dane_wpis import (
    KolumnaKpir,
    KwotaWpisu,
    OznaczenieWpisu,
    RodzajDowodu,
    StornujWpis,
    ZapiszWpis,
    ZrodloWpisu,
)
from eliczydlo.moduly.kpir.dane_wycena import DaneWartosciSpisu, DaneWskaznika, DaneWycenyPozycji, RodzajSkladnika
from eliczydlo.moduly.kpir.reguly_wycena import WYBOR_WARTOSCI_SPISU, WYBOR_WSKAZNIKA_UBOCZNYCH, WYBOR_WYCENY_POZYCJI
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.baza.zapis import dodaj_zapis
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Kody, które raz w tym module odmawiają. `kpir.brak_ksiegi` i `kpir.pusty_opis` należą do innych modułów KPiR.
KODY_ODMOW: tuple[str, ...] = (
    "kpir.spis_bez_pozycji",
    "kpir.spis_pusty_z_pozycjami",
    "kpir.zly_dzien_spisu",
    "kpir.spis_juz_jest",
    "kpir.spis_z_przyszlosci",
    "kpir.brak_spisu_koncowego",
    "kpir.spis_nie_do_wycofania",
    "kpir.brak_spisu",
    "kpir.brak_danych_zwierzat",
    "kpir.stawka_vat_zbedna",
)

KLUCZ_TERMINU = "kpir.wycena_spisu_dni"
KLUCZ_ZOBOWIAZANIA = "kpir.wycena_spisu"
# Rodzaje, od których zaczyna się rok w KPiR. Bez jednego z nich zamknięcie pierwszego miesiąca odmawia.
OTWIERAJACE = (RodzajSpisu.POCZATEK_ROKU, RodzajSpisu.ROZPOCZECIE, RodzajSpisu.UTRATA_RYCZALTU)
# Czynny spis to niewycofany i nieskorygowany. Poprawka i wycofanie są nowymi wierszami z `koryguje_id`.
_CZYNNY = "r.wycofany = 0 AND NOT EXISTS (SELECT 1 FROM remanent AS c WHERE c.koryguje_id = r.id)"
_KOLUMNY = "r.id, r.dzien, r.rodzaj, r.wartosc_gr, r.zakonczono, r.zatwierdzono"


@dataclass(frozen=True, slots=True)
class _Rekord:
    id: int
    dzien: date
    rodzaj: RodzajSpisu
    wartosc_gr: int
    zakonczono: date | None
    zatwierdzono: str


@dataclass(frozen=True, slots=True)
class _Wycena:
    obliczenie: Obliczenie
    wartosc: Decimal
    wskaznik: Decimal | None
    wartosci: tuple[Decimal, ...]
    uwagi: tuple[str, ...]
    stary: _Rekord | None


def _rekord(wiersz: tuple[int, str, str, int, str | None, str]) -> _Rekord:
    id_, dzien, rodzaj, wartosc_gr, zakonczono, zatwierdzono = wiersz
    return _Rekord(
        id=id_,
        dzien=date.fromisoformat(dzien),
        rodzaj=RodzajSpisu(rodzaj),
        wartosc_gr=wartosc_gr,
        zakonczono=None if zakonczono is None else date.fromisoformat(zakonczono),
        zatwierdzono=zatwierdzono,
    )


def czynny(conn: sqlite3.Connection, spis_id: int) -> _Rekord | None:
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM remanent AS r WHERE r.id = ? AND {_CZYNNY}", (spis_id,)
    ).fetchone()
    return None if wiersz is None else _rekord(wiersz)


def _czynny_rodzaj(conn: sqlite3.Connection, rodzaj: RodzajSpisu, dzien: date) -> _Rekord | None:
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM remanent AS r WHERE r.rodzaj = ? AND r.dzien = ? AND {_CZYNNY}",
        (rodzaj.value, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _rekord(wiersz)


def _przejety(conn: sqlite3.Connection, koniec_id: int) -> _Rekord | None:
    # Spis przejęty na 1 stycznia wskazuje spis końca roku w `przejety_z_id`.
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM remanent AS r WHERE r.przejety_z_id = ? AND {_CZYNNY}", (koniec_id,)
    ).fetchone()
    return None if wiersz is None else _rekord(wiersz)


def zrodlo_pozycji(conn: sqlite3.Connection, spis_id: int) -> int | None:
    """Spis, z którego biorą się pozycje tego spisu: on sam, a przejęty z 1 stycznia bierze je z 31 grudnia.

    None, gdy spis nie jest czynny. Odczyt pozycji i dochód z nich korzystają z tego samego rozstrzygnięcia.
    """
    wiersz = conn.execute(f"SELECT r.przejety_z_id FROM remanent AS r WHERE r.id = ? AND {_CZYNNY}", (spis_id,)).fetchone()
    if wiersz is None:
        return None
    return spis_id if wiersz[0] is None else int(wiersz[0])


def spisy_roku(k: Kontekst, rok: int) -> tuple[Spis, ...]:
    """Czynne spisy roku po dniu, a dwa tego samego dnia po numerze."""
    wiersze = k.conn.execute(
        f"SELECT {_KOLUMNY} FROM remanent AS r WHERE substr(r.dzien, 1, 4) = ? AND {_CZYNNY} "
        "ORDER BY r.dzien, r.id",
        (f"{rok:04d}",),
    ).fetchall()
    return tuple(
        Spis(id=rek.id, dzien=rek.dzien, rodzaj=rek.rodzaj, wartosc=z_groszy(rek.wartosc_gr))
        for rek in (_rekord(w) for w in wiersze)
    )


def pokaz_spisy(k: Kontekst, p: PokazSpisy) -> WynikSpisow:
    return WynikSpisow(wiersze=spisy_roku(k, p.rok))


def brak_spisu_otwierajacego(k: Kontekst, rok: int) -> bool:
    return not any(spis.rodzaj in OTWIERAJACE for spis in spisy_roku(k, rok))


def _sprawdz_ksiege(k: Kontekst, dzien: date) -> None:
    if k.firma.na_dzien(dzien).ksiega is not Ksiega.KPIR:
        raise Odmowa(
            "kpir.brak_ksiegi",
            "W tym czasie firma nie prowadziła KPiR.",
            "Sprawdź datę albo formę opodatkowania w ustawieniach firmy.",
            pole="dzien",
        )


def _okno_kpir(k: Kontekst, dzien: date) -> Okno:
    # Wołane po `_sprawdz_ksiege`, więc dzień leży w oknie z księgą KPiR.
    for okres in k.firma.okresy:
        if okres.cechy.ksiega is Ksiega.KPIR and okres.okno.zawiera(dzien):
            return okres.okno
    raise ValueError(f"Dzień {dzien} spoza okna KPiR po sprawdzeniu księgi. To błąd programu.")


def _oczekiwany_dzien(k: Kontekst, p: ZapiszSpis) -> date | None:
    match p.rodzaj:
        case RodzajSpisu.KONIEC_ROKU:
            return date(p.dzien.year, 12, 31)
        case RodzajSpisu.POCZATEK_ROKU:
            return date(p.dzien.year, 1, 1)
        case RodzajSpisu.MIESIECZNY:
            return Okres.miesiac(p.dzien.year, p.dzien.month).do
        case RodzajSpisu.ROZPOCZECIE | RodzajSpisu.UTRATA_RYCZALTU:
            return _okno_kpir(k, p.dzien).od
        case RodzajSpisu.LIKWIDACJA:
            # Okno bez końca nie ma dnia likwidacji, więc nie ma czego porównać.
            return _okno_kpir(k, p.dzien).do
        case RodzajSpisu.ZMIANA_WSPOLNIKA | RodzajSpisu.ZMIANA_UDZIALOW | RodzajSpisu.ZARZADZONY:
            return None
        case _:
            assert_never(p.rodzaj)


def _sprawdz_dzien(k: Kontekst, p: ZapiszSpis) -> None:
    if p.dzien > k.zegar.dzis():
        raise Odmowa(
            "kpir.spis_z_przyszlosci",
            "Spis dotyczy dnia, który jeszcze nie nadszedł.",
            "Zapisz spis po tym dniu.",
            pole="dzien",
        )
    if p.rodzaj is RodzajSpisu.MIESIECZNY and p.dzien.month == 12:
        raise Odmowa(
            "kpir.zly_dzien_spisu",
            "Ten rodzaj spisu sporządza się na inny dzień.",
            "Na koniec grudnia zapisz spis końca roku.",
            pole="dzien",
        )
    oczekiwany = _oczekiwany_dzien(k, p)
    if oczekiwany is not None and oczekiwany != p.dzien:
        raise Odmowa(
            "kpir.zly_dzien_spisu",
            "Ten rodzaj spisu sporządza się na inny dzień.",
            f"Wpisz {oczekiwany:%d.%m.%Y}.",
            pole="dzien",
        )


def _sprawdz_pozycje(p: ZapiszSpis) -> None:
    if not p.pozycje and not p.spis_pusty:
        raise Odmowa(
            "kpir.spis_bez_pozycji",
            "Spis nie ma pozycji.",
            "Dodaj pozycje albo zaznacz, że spis jest pusty.",
            pole="pozycje",
        )
    if p.pozycje and p.spis_pusty:
        raise Odmowa(
            "kpir.spis_pusty_z_pozycjami",
            "Spis oznaczony jako pusty ma pozycje.",
            "Usuń pozycje albo odznacz pusty spis.",
            pole="spis_pusty",
        )


def _sprawdz_pozycje_szczegoly(p: ZapiszSpis) -> None:
    for numer, poz in enumerate(p.pozycje, start=1):
        if not poz.nazwa.strip():
            raise Odmowa(
                "kpir.pusty_opis",
                "Pozycja spisu nie ma nazwy.",
                "Wpisz nazwę składnika.",
                pole=f"pozycje.{numer}.nazwa",
            )
        if poz.stawka_vat is not None and p.rodzaj is not RodzajSpisu.LIKWIDACJA:
            raise Odmowa(
                "kpir.stawka_vat_zbedna",
                "Stawkę VAT podaje się tylko w spisie z likwidacji.",
                "Usuń stawkę.",
                pole=f"pozycje.{numer}.stawka_vat",
            )
        if poz.rodzaj is RodzajSkladnika.ZWIERZE and (poz.gatunek is None or poz.grupa is None or poz.waga is None):
            raise Odmowa(
                "kpir.brak_danych_zwierzat",
                "Pozycja ze zwierzętami wymaga gatunku, grupy i wagi.",
                "Uzupełnij te pola.",
                pole=f"pozycje.{numer}.gatunek",
            )


def _sprawdz_poprawke(k: Kontekst, p: ZapiszSpis) -> _Rekord | None:
    if p.koryguje_id is None:
        if _czynny_rodzaj(k.conn, p.rodzaj, p.dzien) is not None:
            raise Odmowa(
                "kpir.spis_juz_jest",
                "Spis tego rodzaju na ten dzień już jest.",
                "Popraw istniejący spis.",
                pole="dzien",
            )
        return None
    if not (p.powod or "").strip():
        raise Odmowa(
            "kpir.pusty_opis",
            "Poprawka spisu wymaga powodu.",
            "Wpisz, co było błędne.",
            pole="powod",
        )
    stary = czynny(k.conn, p.koryguje_id)
    if stary is None:
        raise Odmowa("kpir.brak_spisu", "Nie ma takiego spisu.", "Wybierz spis z listy.", pole="koryguje_id")
    return stary


def _wskaznik(k: Kontekst, dzien: date) -> Decimal:
    # Kolumny 12 i 13 od 1 stycznia do dnia spisu. Storno i wpis, który odwraca, sumują się do zera.
    suma = usluga_ksiega.sumy_kolumn(k, Okres(date(dzien.year, 1, 1), dzien))
    o = policz(
        WYBOR_WSKAZNIKA_UBOCZNYCH,
        DaneWskaznika(zakup_towarow=suma.zakup_towarow, koszty_uboczne=suma.koszty_uboczne),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    return o.kwota("wskaznik").wartosc


def _wycen_pozycje(k: Kontekst, p: ZapiszSpis, poz: PozycjaSpisu, wskaznik: Decimal | None) -> Decimal:
    # Zwierzę wycenia się po wadze, a pozostałe po liczbie jednostek z pozycji.
    ilosc = poz.waga if poz.rodzaj is RodzajSkladnika.ZWIERZE and poz.waga is not None else poz.ilosc
    dane = DaneWycenyPozycji(
        rodzaj=poz.rodzaj,
        ilosc=ilosc,
        cena_pierwotna=poz.cena_pierwotna,
        cena_biezaca=poz.cena_biezaca,
        wskaznik_ubocznych=wskaznik,
        materialy_bezposrednie=poz.materialy_bezposrednie,
        kurs_sredni=poz.kurs_sredni,
        koniec_roku=p.rodzaj is RodzajSpisu.KONIEC_ROKU,
        wlasciciel=poz.wlasciciel,
    )
    o = policz(WYBOR_WYCENY_POZYCJI, dane, cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    return o.kwota("wartosc").wartosc


def _termin_wyceny(k: Kontekst, zakonczono: date) -> Termin | None:
    try:
        return k.przepisy.termin(KLUCZ_TERMINU, zakonczono)
    except Odmowa as odmowa:
        # Przed 2026 r. w programie nie ma tekstu z tym terminem, więc nie zgadujemy dnia.
        if odmowa.kod == "przepisy.brak_wartosci":
            return None
        raise


def _przygotuj(k: Kontekst, p: ZapiszSpis) -> _Wycena:
    _sprawdz_ksiege(k, p.dzien)
    _sprawdz_pozycje(p)
    _sprawdz_dzien(k, p)
    stary = _sprawdz_poprawke(k, p)
    _sprawdz_pozycje_szczegoly(p)
    wskaznik = _wskaznik(k, p.dzien) if p.po_cenach_nabycia else None
    wartosci = tuple(_wycen_pozycje(k, p, poz, wskaznik) for poz in p.pozycje)
    dane = DaneWartosciSpisu(
        wartosci=wartosci,
        pomniejszenie_22p=p.pomniejszenie_22p,
        pomniejszenie_niezaplacone=p.pomniejszenie_niezaplacone,
    )
    obliczenie = policz(WYBOR_WARTOSCI_SPISU, dane, cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    # Termin liczy się od dnia wyceny. Po nim zapis przechodzi, a w wyniku jest uwaga.
    termin = _termin_wyceny(k, p.zakonczono)
    uwagi = ()
    if termin is not None and k.zegar.dzis() > termin.dzien:
        uwagi = (f"Wycenę należało zrobić do {termin.dzien:%d.%m.%Y}.",)
    return _Wycena(
        obliczenie=obliczenie,
        wartosc=obliczenie.kwota("wartosc_spisu").wartosc,
        wskaznik=wskaznik,
        wartosci=wartosci,
        uwagi=uwagi,
        stary=stary,
    )


def _tekst(wartosc: Decimal | None) -> str | None:
    return None if wartosc is None else str(wartosc)


def _wiersz_pozycji(numer: int, poz: PozycjaSpisu, wartosc: Decimal) -> dict[str, SqlWartosc]:
    return {
        "numer": numer,
        "rodzaj": poz.rodzaj.name.lower(),
        "nazwa": poz.nazwa,
        "jednostka_miary": poz.jednostka_miary,
        "ilosc": str(poz.ilosc),
        "cena_pierwotna": _tekst(poz.cena_pierwotna),
        "cena_biezaca": _tekst(poz.cena_biezaca),
        "materialy_bezposrednie": _tekst(poz.materialy_bezposrednie),
        "kurs_sredni": _tekst(poz.kurs_sredni),
        "gatunek": poz.gatunek,
        "grupa": poz.grupa,
        "waga": _tekst(poz.waga),
        "wlasciciel": poz.wlasciciel,
        "stawka_vat": _tekst(poz.stawka_vat),
        "wartosc_gr": na_grosze(wartosc),
    }


def _wstaw_spis(k: Kontekst, p: ZapiszSpis, w: _Wycena, obliczenie_id: int) -> int:
    korekta = p.koryguje_id is not None
    naglowek: dict[str, SqlWartosc] = {
        "dzien": p.dzien.isoformat(),
        "rodzaj": p.rodzaj.value,
        "zakonczono": p.zakonczono.isoformat(),
        "wskaznik_ubocznych": _tekst(w.wskaznik),
        "pomniejszenie_22p_gr": na_grosze(p.pomniejszenie_22p),
        "pomniejszenie_niezaplacone_gr": na_grosze(p.pomniejszenie_niezaplacone),
        "wartosc_gr": na_grosze(w.wartosc),
        "przejety_z_id": None,
        "wycofany": 0,
        "obliczenie_id": obliczenie_id,
        "koryguje_id": p.koryguje_id,
        "powod_korekty": (p.powod or "").strip() if korekta else None,
    }
    pozycje = [_wiersz_pozycji(numer, poz, w.wartosci[numer - 1]) for numer, poz in enumerate(p.pozycje, start=1)]
    return dodaj_zapis(k.conn, "remanent", naglowek, {"remanent_pozycja": pozycje}, teraz=k.zegar.teraz())


def _wstaw_przejety(k: Kontekst, stary: _Rekord, koniec_id: int, wartosc: Decimal, powod: str) -> int:
    # Poprawka spisu z 31 grudnia poprawia też spis przejęty na 1 stycznia, bo on wynika z tamtego.
    naglowek: dict[str, SqlWartosc] = {
        "dzien": stary.dzien.isoformat(),
        "rodzaj": RodzajSpisu.POCZATEK_ROKU.value,
        "zakonczono": None,
        "wskaznik_ubocznych": None,
        "pomniejszenie_22p_gr": 0,
        "pomniejszenie_niezaplacone_gr": 0,
        "wartosc_gr": na_grosze(wartosc),
        "przejety_z_id": koniec_id,
        "wycofany": 0,
        "obliczenie_id": None,
        "koryguje_id": stary.id,
        "powod_korekty": powod,
    }
    return dodaj_zapis(k.conn, "remanent", naglowek, {}, teraz=k.zegar.teraz())


def _storno_spisu(k: Kontekst, spis_id: int, powod: str) -> None:
    # Wpis KPiR z tego spisu odwraca się dzisiaj, bo dzień spisu może być w zamkniętym miesiącu.
    wpis = usluga_wpis.wpis_zrodla(k, ZrodloWpisu.SPIS, spis_id)
    if wpis is not None:
        usluga_wpis.dopisz_storno(k, StornujWpis(wpis_id=wpis.id, data_ujecia=k.zegar.dzis(), powod=powod))


def _dopisz_do_ksiegi(k: Kontekst, spis_id: int, dzien: date, wartosc: Decimal) -> None:
    # Spis idzie w kolumnę „inne”. Zero też dostaje wpis, bo § 22 ust. 6 każe wpisać wartość spisu.
    usluga_wpis.dopisz_wpis(
        k,
        ZapiszWpis(
            data_ujecia=dzien,
            opis=f"Spis z natury na {dzien:%d.%m.%Y}",
            kwoty=(KwotaWpisu(KolumnaKpir.INNE, wartosc),),
            numer_ksef=None,
            numer_dowodu=None,
            kontrahent_identyfikator=None,
            kontrahent_nazwa=None,
            kontrahent_adres=None,
            w_tym_natura=None,
            opis_br=None,
            uwagi=None,
            oznaczenie=OznaczenieWpisu.ZWYKLY,
            rodzaj_dowodu=RodzajDowodu.INNY,
            zrodlo=ZrodloWpisu.SPIS,
            zrodlo_id=spis_id,
        ),
    )


def zapisz_spis(k: Kontekst, p: ZapiszSpis) -> WynikSpisu:
    """Zapisuje spis z wyceną, wpis KPiR i obliczenie. Poprawka odwraca stary wpis i stawia nowy."""
    wymagaj_aktywnej(k.conn, "kpir.zapisz_spis")
    w = _przygotuj(k, p)
    przejety_stary = None
    if w.stary is not None and w.stary.rodzaj is RodzajSpisu.KONIEC_ROKU:
        przejety_stary = _przejety(k.conn, w.stary.id)
    obliczenie_id = zapisz_obliczenie(
        k.conn, w.obliczenie, rodzaj="kpir_spis", okres=Okres(p.dzien, p.dzien), teraz=k.zegar.teraz()
    )
    spis_id = _wstaw_spis(k, p, w, obliczenie_id)
    powod = (p.powod or "").strip()
    if w.stary is not None:
        _storno_spisu(k, w.stary.id, powod)
    _dopisz_do_ksiegi(k, spis_id, p.dzien, w.wartosc)
    if przejety_stary is not None:
        przejety_id = _wstaw_przejety(k, przejety_stary, spis_id, w.wartosc, powod)
        _storno_spisu(k, przejety_stary.id, powod)
        _dopisz_do_ksiegi(k, przejety_id, przejety_stary.dzien, w.wartosc)
    return WynikSpisu(
        spis=Spis(id=spis_id, dzien=p.dzien, rodzaj=p.rodzaj, wartosc=w.wartosc),
        uwagi=w.uwagi,
    )


def przejmij_spis(k: Kontekst, p: PrzejmijSpis) -> WynikSpisu:
    """Wpisuje spis z 31 grudnia roku poprzedniego na 1 stycznia tego roku, bez nowej wyceny (§ 20 ust. 2)."""
    wymagaj_aktywnej(k.conn, "kpir.przejmij_spis")
    koniec = _czynny_rodzaj(k.conn, RodzajSpisu.KONIEC_ROKU, date(p.rok - 1, 12, 31))
    if koniec is None:
        raise Odmowa(
            "kpir.brak_spisu_koncowego",
            f"Nie ma spisu na 31 grudnia {p.rok - 1}.",
            "Zapisz spis końcowy albo spis na 1 stycznia.",
            pole="rok",
        )
    dzien = date(p.rok, 1, 1)
    if _czynny_rodzaj(k.conn, RodzajSpisu.POCZATEK_ROKU, dzien) is not None:
        raise Odmowa(
            "kpir.spis_juz_jest",
            "Spis tego rodzaju na ten dzień już jest.",
            "Popraw istniejący spis.",
            pole="rok",
        )
    naglowek: dict[str, SqlWartosc] = {
        "dzien": dzien.isoformat(),
        "rodzaj": RodzajSpisu.POCZATEK_ROKU.value,
        "zakonczono": None,
        "wskaznik_ubocznych": None,
        "pomniejszenie_22p_gr": 0,
        "pomniejszenie_niezaplacone_gr": 0,
        "wartosc_gr": koniec.wartosc_gr,
        "przejety_z_id": koniec.id,
        "wycofany": 0,
        "obliczenie_id": None,
        "koryguje_id": None,
        "powod_korekty": None,
    }
    spis_id = dodaj_zapis(k.conn, "remanent", naglowek, {}, teraz=k.zegar.teraz())
    wartosc = z_groszy(koniec.wartosc_gr)
    _dopisz_do_ksiegi(k, spis_id, dzien, wartosc)
    return WynikSpisu(spis=Spis(id=spis_id, dzien=dzien, rodzaj=RodzajSpisu.POCZATEK_ROKU, wartosc=wartosc), uwagi=())


def wycofaj_spis(k: Kontekst, p: WycofajSpis) -> None:
    """Wycofuje spis miesięczny: dokument z `wycofany=1` i zerową wartością oraz storno wpisu KPiR."""
    wymagaj_aktywnej(k.conn, "kpir.wycofaj_spis")
    spis = czynny(k.conn, p.spis_id)
    if spis is None:
        raise Odmowa("kpir.brak_spisu", "Nie ma takiego spisu.", "Wybierz spis z listy.", pole="spis_id")
    if spis.rodzaj is not RodzajSpisu.MIESIECZNY:
        raise Odmowa(
            "kpir.spis_nie_do_wycofania",
            "Wycofać można tylko spis miesięczny.",
            "Ten spis popraw korektą.",
            pole="spis_id",
        )
    powod = p.powod.strip()
    if not powod:
        raise Odmowa(
            "kpir.pusty_opis",
            "Wycofanie spisu wymaga powodu.",
            "Wpisz, dlaczego spis się wycofuje.",
            pole="powod",
        )
    naglowek: dict[str, SqlWartosc] = {
        "dzien": spis.dzien.isoformat(),
        "rodzaj": spis.rodzaj.value,
        "zakonczono": None if spis.zakonczono is None else spis.zakonczono.isoformat(),
        "wskaznik_ubocznych": None,
        "pomniejszenie_22p_gr": 0,
        "pomniejszenie_niezaplacone_gr": 0,
        "wartosc_gr": 0,
        "przejety_z_id": None,
        "wycofany": 1,
        "obliczenie_id": None,
        "koryguje_id": spis.id,
        "powod_korekty": powod,
    }
    dodaj_zapis(k.conn, "remanent", naglowek, {}, teraz=k.zegar.teraz())
    _storno_spisu(k, spis.id, powod)


def podglad_spisu(k: Kontekst, p: ZapiszSpis) -> PodgladSpisu:
    """Co zapis pokaże przed potwierdzeniem: dzień, liczba pozycji, wartość i uwagi. Sprawdza te same odmowy co zapis."""
    w = _przygotuj(k, p)
    skutki = [f"Wpis w KPiR na {p.dzien:%d.%m.%Y} w kolumnie Inne."]
    if p.rodzaj is RodzajSpisu.LIKWIDACJA:
        skutki.append("Moduł KPiR nie liczy VAT od tego spisu.")
    return PodgladSpisu(
        dzien=p.dzien,
        rodzaj=p.rodzaj,
        liczba_pozycji=len(p.pozycje),
        wartosc=w.wartosc,
        uwagi=w.uwagi,
        skutki=tuple(skutki),
    )


def _zatwierdzenie_dnia(zatwierdzono: str) -> date:
    return datetime.fromisoformat(zatwierdzono).astimezone(WARSZAWA).date()


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Wycena spisu z natury po 31 grudnia roku KPiR. Po zapisaniu spisu końca roku ma dzień zatwierdzenia."""
    wynik: list[Zobowiazanie] = []
    for rok in range(okres.od.year, okres.do.year + 1):
        koniec = date(rok, 12, 31)
        if k.zegar.dzis() <= koniec or not okres.od <= koniec <= okres.do:
            continue
        if not any(czesc.cechy.ksiega is Ksiega.KPIR for czesc in k.firma.podziel(Okres.rok(rok))):
            continue
        termin = _termin_wyceny(k, koniec)
        if termin is None:
            continue
        koncowy = _czynny_rodzaj(k.conn, RodzajSpisu.KONIEC_ROKU, koniec)
        wynik.append(
            Zobowiazanie(
                klucz=KLUCZ_ZOBOWIAZANIA,
                nazwa="Wycena spisu z natury",
                kwota=None,
                termin=termin,
                encja="kpir_rok",
                encja_id=str(rok),
                zalatwiono=None if koncowy is None else _zatwierdzenie_dnia(koncowy.zatwierdzono),
            )
        )
    return tuple(wynik)
