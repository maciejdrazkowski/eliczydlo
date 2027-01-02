"""Przeniesienie kartoteki ZUS właściciela: okresy ubezpieczenia, ulgi, zakres składek, okresy wspólnika z tytułami
i chorobowym, podstawy etatu, kwoty MZP i zgłoszenia wspólnika.

Stary kod tytułu ma sześć cyfr, a nowy cztery. Piąta i szósta cyfra to status osoby, który stary program zapisywał
obok kodu. Gdy nie zgadza się z aktualnym statusem w starej bazie, przeniesienie pyta użytkownika, bo nie wie,
która wartość jest prawdziwa.

Wakacje składkowe są w starej `ulga_skladkowa`, a nowa ulga ich nie przyjmuje. Trafiają więc do oświadczeń
rozstrzygnięcia ZUS, po jednym na każdy miesiąc okna.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from eliczydlo.moduly.zus.usluga_zwolnienie import (
    KOD_WAKACJI,
    PRZYZNANE_BEZ_CHOROBOWEGO,
    PRZYZNANE_Z_CHOROBOWYM,
    RODZAJ_ROZSTRZYGNIECIA,
)
from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import KOD_ZLA_WARTOSC, ZlaWartosc, wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

TABELA_OSOB = "ubezpieczony"
TABELA_OKRESU = "okres_ubezpieczenia"
TABELA_ULGI = "ulga_skladkowa"
TABELA_ZAKRESU_STARA = "zakres_skladek_okresu"
TABELA_ZAKRESU = "zakres_skladek"
TABELA_OKRESU_WSPOLNIKA = "okres_wspolnika"
TABELA_CHOROBOWEJ = "okres_wspolnika_chorobowa"
TABELA_TYTULU_STARA = "wspolnik_tytul_skladek"
TABELA_TYTULU = "okres_wspolnika_tytul"
TABELA_ETATU = "podstawa_etatu"
TABELA_MZP_STARA = "podstawa_mzp_roku"
TABELA_KWOT = "kwota_wpisana"
TABELA_ZGLOSZEN_STARA = "wspolnik_zgloszenie"
TABELA_ZGLOSZEN = "okres_wspolnika_zgloszenie"
TABELA_PLIKU = "plik"
TABELA_OSWIADCZEN = "oswiadczenie"

# Rodzaj ulgi, pod którym stary program zapisywał wakacje składkowe. Nowa ulga go nie przyjmuje.
RODZAJ_WAKACJI_STARY = "wakacje_skladkowe"
# Stary program zapisywał okres wspólnika tylko jako jednoosobową spółkę z o.o. ze stałym kodem tytułu.
RODZAJ_OKRESU_WSPOLNIKA = "jednoosobowa_zoo"
KOD_TYTULU_WSPOLNIKA = "0543"
RODZAJ_KWOTY_MZP = "zus.podstawa_mzp"
KOD_KWOTY_MZP = "podstawa"
ZRODLO_KWOTY_MZP = "przeniesione"
RODZAJE_ZGLOSZEN = frozenset({"ZUA", "ZZA", "ZWUA"})
ROLA_WSPOLPRACUJACA = "osoba_wspolpracujaca"
# Właściciel i wspólnik to osoby, z którymi może pracować osoba współpracująca.
ROLE_Z_KTORYMI_PRACUJE = frozenset({"wlasciciel", "wspolnik"})

KOD_STATUSU = "zus.przeniesienie_kod_statusu"
KOD_ER_BEZ_ETATU = "zus.przeniesienie_er_bez_etatu"
KOD_WAKACJE = "zus.przeniesienie_wakacje_chorobowe"
KOD_OKNA_BEZ_KONCA = "zus.przeniesienie_wakacje_bez_konca"
KOD_WSPOLPRACUJACA = "zus.przeniesienie_wspolpracujaca"
KOD_ZGLOSZENIE_BEZ_PLIKU = "zus.przeniesienie_zgloszenie_bez_pliku"
WYBORY_SPRAWDZONO = ("sprawdzono",)
WYBORY_WAKACJE = (PRZYZNANE_Z_CHOROBOWYM, PRZYZNANE_BEZ_CHOROBOWEGO)
CO_DALEJ_ZAPIS = "Popraw ten wiersz w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian."

# Stare tabele z DEFAULT strftime zapisują czas w UTC z milisekundami i końcówką `Z`, tak jak place.py.
_CZAS_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")
_KOD_TYTULU = re.compile(r"[0-9]{6}")
_MIESIAC = re.compile(r"([0-9]{4})-([0-9]{2})")
_KONIEC_DNIA = date(9999, 12, 31)


@dataclass(frozen=True, slots=True)
class _Osoba:
    rola: str
    imie: str
    nazwisko: str
    prawo: str | None
    stopien: str | None


@dataclass(frozen=True, slots=True)
class _Etat:
    osoba_id: int
    od: date
    do: date


def kartoteka(z: Zrodlo, c: Cel) -> None:
    """Przenosi okresy, a potem wiersze, które na nie wskazują. Kolejność jest ważna, bo każdy wiersz szuka swojego
    nowego numeru w tabeli rodzica, a rodzic musi być już zapisany."""
    osoby = _osoby(z)
    etaty = _etaty(z)
    osoby_okresow: dict[str, int] = {}
    for w in z.wiersze(TABELA_OKRESU):
        _okres(c, w, osoby, etaty, osoby_okresow)
    for w in z.wiersze(TABELA_ULGI):
        _ulga(c, w, osoby_okresow)
    for w in z.wiersze(TABELA_ZAKRESU_STARA):
        _zakres(c, w)
    for w in z.wiersze(TABELA_OKRESU_WSPOLNIKA):
        _okres_wspolnika(c, w)
    for w in z.wiersze(TABELA_CHOROBOWEJ):
        _chorobowa(c, w)
    for w in z.wiersze(TABELA_TYTULU_STARA):
        _tytul(c, w)
    for w in z.wiersze(TABELA_ETATU):
        _podstawa_etatu(c, w)
    for w in z.wiersze(TABELA_MZP_STARA):
        _kwota_mzp(c, w)


def zgloszenia(z: Zrodlo, c: Cel) -> None:
    """Zgłoszenia wspólnika idą po kartotece, bo wskazują okresy wspólnika, a plik zapisuje się przy zgłoszeniu."""
    for w in z.wiersze(TABELA_ZGLOSZEN_STARA):
        _zgloszenie(c, w)


def _okres(
    c: Cel,
    w: Mapping[str, object],
    osoby: Mapping[int, _Osoba],
    etaty: tuple[_Etat, ...],
    osoby_okresow: dict[str, int],
) -> None:
    stare_id = str(w["id"])
    zrodla = (Pochodzenie(TABELA_OKRESU, stare_id),)
    with wiersz_starej(c, TABELA_OKRESU, stare_id):
        osoba = odczyt.calkowita("ubezpieczony_id", w["ubezpieczony_id"])
        kod = _kod_tytulu(w["kod_tytulu"])
        od = odczyt.data("obowiazuje_od", w["obowiazuje_od"])
        do = _data_lub_brak("obowiazuje_do", w["obowiazuje_do"])
        podstawa_er = odczyt.kwota_gr_lub_brak("podstawa_er_z_etatu", w["podstawa_er_z_etatu"])
        wiersz: dict[str, SqlWartosc] = {
            "osoba_id": osoba,
            "kod_tytulu": kod[:4],
            "od": od.isoformat(),
            "do": _iso(do),
            "zgloszono": None,
            "podstawa_zdrowotnej": odczyt.tekst(w["podstawa_zdrowotnej"]),
            "podstawa_deklarowana_gr": odczyt.kwota_gr_lub_brak("podstawa_deklarowana", w["podstawa_deklarowana"]),
            "wspolpracuje_z_osoba_id": _wspolpracuje(c, zrodla, osoby, osoba),
            "utworzono": _utworzono(w["utworzono_ts"]),
        }
        if _zapisz(c, TABELA_OKRESU, zrodla, wiersz) is None:
            return
        osoby_okresow[stare_id] = osoba
        _sprawa_statusu(c, zrodla, kod, osoby.get(osoba))
        if podstawa_er is not None and not _etat_pokrywa(etaty, osoba, od, do):
            c.sprawa(KOD_ER_BEZ_ETATU, zrodla, _opis_er(podstawa_er), WYBORY_SPRAWDZONO)


def _ulga(c: Cel, w: Mapping[str, object], osoby_okresow: Mapping[str, int]) -> None:
    stare_id = str(w["id"])
    zrodla = (Pochodzenie(TABELA_ULGI, stare_id),)
    with wiersz_starej(c, TABELA_ULGI, stare_id):
        stary_okres = str(odczyt.calkowita("okres_ubezpieczenia_id", w["okres_ubezpieczenia_id"]))
        rodzaj = odczyt.tekst(w["rodzaj"])
        od = odczyt.data("obowiazuje_od", w["obowiazuje_od"])
        do = _data_lub_brak("obowiazuje_do", w["obowiazuje_do"])
        if rodzaj == RODZAJ_WAKACJI_STARY:
            osoba = osoby_okresow.get(stary_okres)
            if osoba is not None:
                _wakacje(c, zrodla, stare_id, osoba, od, do)
            return
        nowy_okres = c.nowe_id(Pochodzenie(TABELA_OKRESU, stary_okres), TABELA_OKRESU)
        if nowy_okres is None:
            return
        wiersz: dict[str, SqlWartosc] = {
            "okres_ubezpieczenia_id": nowy_okres,
            "rodzaj": rodzaj,
            "od": od.isoformat(),
            "do": _iso(do),
            "podstawa_prawna": odczyt.tekst(w["podstawa_prawna"]),
            "liczona_od": _iso(_data_lub_brak("liczona_od", w["liczona_od"])),
            "pierwsza_dzialalnosc": None,
            "koniec_poprzedniej": None,
            "byly_pracodawca": odczyt.calkowita_lub_brak("byly_pracodawca", w["byly_pracodawca"]),
            "rolnik_art_5a": None,
            "utworzono": _utworzono(w["utworzono_ts"]),
        }
        _zapisz(c, TABELA_ULGI, zrodla, wiersz)


def _wakacje(c: Cel, zrodla: tuple[Pochodzenie, ...], stare_id: str, osoba: int, od: date, do: date | None) -> None:
    """Stary program nie zapisał, czy wakacje objęły chorobowe, więc wybiera użytkownik. Każdy miesiąc okna dostaje
    własne oświadczenie, a miesiąc liczy się, gdy okno obejmuje choćby jeden jego dzień."""
    if do is None:
        c.odmowa(
            KOD_OKNA_BEZ_KONCA,
            zrodla,
            "Okno wakacji składkowych nie ma końca, więc nie wiadomo, za które miesiące wpisać rozstrzygnięcie.",
            "Dopisz koniec okna wakacji w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
        )
        return
    wybor = c.sprawa(KOD_WAKACJE, zrodla, _opis_wakacji(od, do), WYBORY_WAKACJE)
    if wybor is None:
        return
    for miesiac in _miesiace(od, do):
        # Każdy miesiąc to osobny wiersz nowej bazy, więc jego pochodzenie musi być osobne.
        zrodla_miesiaca = (Pochodzenie(TABELA_ULGI, f"{stare_id}:{miesiac.isoformat()}"),)
        _zapisz(
            c,
            TABELA_OSWIADCZEN,
            zrodla_miesiaca,
            {
                "rodzaj": RODZAJ_ROZSTRZYGNIECIA,
                "kod": KOD_WAKACJI,
                "od": miesiac.isoformat(),
                "do": _koniec_miesiaca(miesiac).isoformat(),
                "osoba_id": osoba,
                "wartosc": wybor,
                "data_oswiadczenia": None,
                "kto": None,
            },
        )


def _zakres(c: Cel, w: Mapping[str, object]) -> None:
    # Zakres składek nie ma numeru wiersza, więc klucz to okres i rodzaj składki.
    stare_id = _stare_id(w["okres_ubezpieczenia_id"], w["skladka"])
    zrodla = (Pochodzenie(TABELA_ZAKRESU_STARA, stare_id),)
    with wiersz_starej(c, TABELA_ZAKRESU_STARA, stare_id):
        stary_okres = str(odczyt.calkowita("okres_ubezpieczenia_id", w["okres_ubezpieczenia_id"]))
        nowy_okres = c.nowe_id(Pochodzenie(TABELA_OKRESU, stary_okres), TABELA_OKRESU)
        if nowy_okres is None:
            return
        _zapisz(
            c,
            TABELA_ZAKRESU,
            zrodla,
            {"okres_ubezpieczenia_id": nowy_okres, "skladka": odczyt.tekst(w["skladka"])},
        )


def _okres_wspolnika(c: Cel, w: Mapping[str, object]) -> None:
    stare_id = str(w["id"])
    zrodla = (Pochodzenie(TABELA_OKRESU_WSPOLNIKA, stare_id),)
    with wiersz_starej(c, TABELA_OKRESU_WSPOLNIKA, stare_id):
        wiersz: dict[str, SqlWartosc] = {
            "osoba_id": odczyt.calkowita("ubezpieczony_id", w["ubezpieczony_id"]),
            "rodzaj": RODZAJ_OKRESU_WSPOLNIKA,
            "kod_tytulu": KOD_TYTULU_WSPOLNIKA,
            "od": odczyt.data("obowiazuje_od", w["obowiazuje_od"]).isoformat(),
            "do": _iso(_data_lub_brak("obowiazuje_do", w["obowiazuje_do"])),
            "zgloszono": None,
            "chorobowa": odczyt.calkowita_lub_brak("chorobowa", w["chorobowa"]),
            "wniosek_er": None,
            "podstawa_deklarowana_gr": None,
            "utworzono": _utworzono(w["utworzono_ts"]),
        }
        _zapisz(c, TABELA_OKRESU_WSPOLNIKA, zrodla, wiersz)


def _chorobowa(c: Cel, w: Mapping[str, object]) -> None:
    stare_id = str(w["id"])
    zrodla = (Pochodzenie(TABELA_CHOROBOWEJ, stare_id),)
    with wiersz_starej(c, TABELA_CHOROBOWEJ, stare_id):
        stary_okres = str(odczyt.calkowita("okres_wspolnika_id", w["okres_wspolnika_id"]))
        nowy_okres = c.nowe_id(Pochodzenie(TABELA_OKRESU_WSPOLNIKA, stary_okres), TABELA_OKRESU_WSPOLNIKA)
        if nowy_okres is None:
            return
        _zapisz(
            c,
            TABELA_CHOROBOWEJ,
            zrodla,
            {
                "okres_wspolnika_id": nowy_okres,
                "od": odczyt.data("od", w["od"]).isoformat(),
                "chorobowa": odczyt.calkowita("chorobowa", w["chorobowa"]),
            },
        )


def _tytul(c: Cel, w: Mapping[str, object]) -> None:
    stare_id = str(w["id"])
    zrodla = (Pochodzenie(TABELA_TYTULU_STARA, stare_id),)
    with wiersz_starej(c, TABELA_TYTULU_STARA, stare_id):
        stary_okres = str(odczyt.calkowita("okres_id", w["okres_id"]))
        nowy_okres = c.nowe_id(Pochodzenie(TABELA_OKRESU_WSPOLNIKA, stary_okres), TABELA_OKRESU_WSPOLNIKA)
        if nowy_okres is None:
            return
        _zapisz(
            c,
            TABELA_TYTULU,
            zrodla,
            {
                "okres_wspolnika_id": nowy_okres,
                "od": _miesiac("od_miesiaca", w["od_miesiaca"]).isoformat(),
                "tytul": odczyt.tekst(w["tytul_skladek"]),
            },
        )


def _podstawa_etatu(c: Cel, w: Mapping[str, object]) -> None:
    stare_id = str(w["id"])
    zrodla = (Pochodzenie(TABELA_ETATU, stare_id),)
    with wiersz_starej(c, TABELA_ETATU, stare_id):
        wiersz: dict[str, SqlWartosc] = {
            "osoba_id": odczyt.calkowita("ubezpieczony_id", w["ubezpieczony_id"]),
            "od": _miesiac("miesiac_od", w["miesiac_od"]).isoformat(),
            "do": _iso(_koniec_miesiaca_lub_brak("miesiac_do", w["miesiac_do"])),
            "kwota_gr": _kwota_wymagana("kwota", w["kwota"]),
            "utworzono": _utworzono(w["utworzono_ts"]),
        }
        _zapisz(c, TABELA_ETATU, zrodla, wiersz)


def _kwota_mzp(c: Cel, w: Mapping[str, object]) -> None:
    # Kwota MZP za rok zapisuje się jako cały rok kalendarzowy, bo nowa tabela nie ma kolumny roku.
    stare_id = str(w["id"])
    zrodla = (Pochodzenie(TABELA_MZP_STARA, stare_id),)
    with wiersz_starej(c, TABELA_MZP_STARA, stare_id):
        rok = _rok("rok", w["rok"])
        _zapisz(
            c,
            TABELA_KWOT,
            zrodla,
            {
                "rodzaj": RODZAJ_KWOTY_MZP,
                "kod": KOD_KWOTY_MZP,
                "od": date(rok, 1, 1).isoformat(),
                "do": date(rok, 12, 31).isoformat(),
                "osoba_id": odczyt.calkowita("ubezpieczony_id", w["ubezpieczony_id"]),
                "kwota_gr": _kwota_wymagana("kwota", w["kwota"]),
                "zrodlo": ZRODLO_KWOTY_MZP,
                "utworzono": _utworzono(w["utworzono_ts"]),
            },
        )


def _zgloszenie(c: Cel, w: Mapping[str, object]) -> None:
    stare_id = str(w["id"])
    zrodla = (Pochodzenie(TABELA_ZGLOSZEN_STARA, stare_id),)
    with wiersz_starej(c, TABELA_ZGLOSZEN_STARA, stare_id):
        stary_okres = str(odczyt.calkowita("okres_id", w["okres_id"]))
        nowy_okres = c.nowe_id(Pochodzenie(TABELA_OKRESU_WSPOLNIKA, stary_okres), TABELA_OKRESU_WSPOLNIKA)
        if nowy_okres is None:
            return
        rodzaj = odczyt.tekst(w["rodzaj"])
        if rodzaj not in RODZAJE_ZGLOSZEN:
            raise ZlaWartosc("rodzaj", w["rodzaj"], "ZUA, ZZA albo ZWUA")
        sciezka = odczyt.tekst(w["sciezka"])
        if not sciezka:
            # Nowa baza wymaga pliku albo dnia złożenia, a stara tabela dnia złożenia nie ma.
            c.sprawa(
                KOD_ZGLOSZENIE_BEZ_PLIKU,
                zrodla,
                "Zgłoszenie wspólnika nie ma pliku w starym programie, a nowa baza wymaga pliku albo dnia złożenia. "
                "Sprawdź zgłoszenie przed przeniesieniem.",
                WYBORY_SPRAWDZONO,
            )
            return
        plik = _zapisz(c, TABELA_PLIKU, zrodla, _plik_zgloszenia(stare_id, sciezka))
        if plik is None:
            return
        _zapisz(
            c,
            TABELA_ZGLOSZEN,
            zrodla,
            {
                "okres_wspolnika_id": nowy_okres,
                "rodzaj": rodzaj,
                "plik_id": plik,
                "zlozono": None,
                "zlozenie_id": None,
                "utworzono": _utworzono(w["utworzono_ts"]),
            },
        )


def _osoby(z: Zrodlo) -> dict[int, _Osoba]:
    wynik: dict[int, _Osoba] = {}
    for w in z.wiersze(TABELA_OSOB):
        # Osoba z błędnym wierszem nie wchodzi do wyniku, a jej okresy odmówią przy własnym przeniesieniu.
        try:
            nr = odczyt.calkowita("id", w["id"])
            wynik[nr] = _Osoba(
                rola=odczyt.tekst(w["rola"]) or "",
                imie=odczyt.tekst(w["imie"]) or "",
                nazwisko=odczyt.tekst(w["nazwisko"]) or "",
                prawo=odczyt.tekst(w["prawo_emerytury_renty"]),
                stopien=odczyt.tekst(w["stopien_niepelnosprawnosci"]),
            )
        except ZlaWartosc:
            continue
    return wynik


def _etaty(z: Zrodlo) -> tuple[_Etat, ...]:
    wynik: list[_Etat] = []
    for w in z.wiersze(TABELA_ETATU):
        try:
            wynik.append(
                _Etat(
                    osoba_id=odczyt.calkowita("ubezpieczony_id", w["ubezpieczony_id"]),
                    od=_miesiac("miesiac_od", w["miesiac_od"]),
                    do=_koniec_miesiaca_lub_brak("miesiac_do", w["miesiac_do"]) or _KONIEC_DNIA,
                )
            )
        except ZlaWartosc:
            # Zły wiersz etatu odmawia się przy jego przeniesieniu, a tutaj nie może zasłonić okresu.
            continue
    return tuple(wynik)


def _etat_pokrywa(etaty: tuple[_Etat, ...], osoba_id: int, od: date, do: date | None) -> bool:
    koniec = do or _KONIEC_DNIA
    return any(e.osoba_id == osoba_id and e.od <= koniec and e.do >= od for e in etaty)


def _sprawa_statusu(c: Cel, zrodla: tuple[Pochodzenie, ...], kod: str, osoba: _Osoba | None) -> None:
    # Piąta cyfra kodu to emerytura albo renta, szósta niepełnosprawność. Brak statusu to brak porównania.
    if osoba is None:
        return
    rozne = (osoba.prawo is not None and osoba.prawo != kod[4]) or (
        osoba.stopien is not None and osoba.stopien != kod[5]
    )
    if rozne:
        c.sprawa(KOD_STATUSU, zrodla, _opis_statusu(kod, osoba), WYBORY_SPRAWDZONO)


def _wspolpracuje(c: Cel, zrodla: tuple[Pochodzenie, ...], osoby: Mapping[int, _Osoba], osoba: int) -> int | None:
    """Z kim pracuje osoba współpracująca. Stary program tego nie zapisywał, więc jedyny właściciel albo wspólnik
    wskazuje się sam, a przy kilku pyta użytkownika. Bez odpowiedzi zostaje pusto, a `wspolpracujacy` odmawia."""
    ja = osoby.get(osoba)
    if ja is None or ja.rola != ROLA_WSPOLPRACUJACA:
        return None
    kandydaci = tuple(nr for nr, o in sorted(osoby.items()) if o.rola in ROLE_Z_KTORYMI_PRACUJE)
    if not kandydaci:
        return None
    if len(kandydaci) == 1:
        return kandydaci[0]
    wybor = c.sprawa(
        KOD_WSPOLPRACUJACA,
        zrodla,
        _opis_wspolpracy(ja, osoby, kandydaci),
        tuple(str(nr) for nr in kandydaci),
    )
    return None if wybor is None else int(wybor)


def _miesiace(od: date, do: date) -> tuple[date, ...]:
    wynik: list[date] = []
    biezacy = od.replace(day=1)
    while biezacy <= do:
        wynik.append(biezacy)
        biezacy = _koniec_miesiaca(biezacy) + timedelta(days=1)
    return tuple(wynik)


def _koniec_miesiaca(pierwszy: date) -> date:
    if pierwszy.month == 12:
        return date(pierwszy.year, 12, 31)
    return date(pierwszy.year, pierwszy.month + 1, 1) - timedelta(days=1)


def _koniec_miesiaca_lub_brak(pole: str, wartosc: object) -> date | None:
    return None if wartosc is None else _koniec_miesiaca(_miesiac(pole, wartosc))


def _kod_tytulu(wartosc: object) -> str:
    napis = odczyt.tekst(wartosc)
    if napis is None or not _KOD_TYTULU.fullmatch(napis):
        raise ZlaWartosc("kod_tytulu", wartosc, "sześć cyfr kodu tytułu")
    return napis


def _miesiac(pole: str, wartosc: object) -> date:
    """Pierwszy dzień miesiąca z zapisu RRRR-MM, którym stary program zapisywał miesiące. Inny kształt to zła wartość."""
    napis = odczyt.tekst(wartosc)
    dopasowanie = None if napis is None else _MIESIAC.fullmatch(napis)
    if dopasowanie is None:
        raise ZlaWartosc(pole, wartosc, "miesiąc RRRR-MM")
    try:
        return date(int(dopasowanie.group(1)), int(dopasowanie.group(2)), 1)
    except ValueError:
        raise ZlaWartosc(pole, wartosc, "miesiąc RRRR-MM") from None


def _rok(pole: str, wartosc: object) -> int:
    rok = odczyt.calkowita(pole, wartosc)
    if not 1 <= rok <= 9999:
        raise ZlaWartosc(pole, wartosc, "rok od 1 do 9999")
    return rok


def _kwota_wymagana(pole: str, wartosc: object) -> int:
    gr = odczyt.kwota_gr_lub_brak(pole, wartosc)
    if gr is None:
        raise ZlaWartosc(pole, wartosc, "kwota w złotych")
    return gr


def _utworzono(wartosc: object) -> str:
    """Czas zapisu już jest w UTC z milisekundami, więc przechodzi bez zmian. Inny kształt to zła wartość."""
    napis = odczyt.tekst(wartosc)
    if napis is None or not _CZAS_UTC.fullmatch(napis):
        raise ZlaWartosc("utworzono_ts", wartosc, "czas UTC RRRR-MM-DDTGG:MM:SS.SSSZ")
    return napis


def _data_lub_brak(pole: str, wartosc: object) -> date | None:
    return None if wartosc is None else odczyt.data(pole, wartosc)


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _stare_id(*czesci: object) -> str:
    # Klucz złożony dla tabel bez numeru wiersza. Ten sam zapis, co w `place.py`, żeby wskazania się zgadzały.
    return json.dumps([str(v) for v in czesci], ensure_ascii=False)


def _plik_zgloszenia(stare_id: str, sciezka: str) -> dict[str, SqlWartosc]:
    # Stary program nie zapisał skrótu zgłoszenia, więc plik ma tylko ścieżkę, a klucz pochodzi z numeru wiersza.
    nazwa = Path(sciezka).name
    return {
        "klucz": hashlib.sha256(f"zgloszenie_wspolnika:{stare_id}".encode("utf-8")).hexdigest()[:32],
        "nazwa": nazwa,
        "typ_mime": _typ_zgloszenia(nazwa),
        "sciezka": sciezka,
        "sha256": None,
        "rozmiar": None,
    }


def _typ_zgloszenia(nazwa: str) -> str:
    rozszerzenie = Path(nazwa).suffix.lower()
    if rozszerzenie == ".pdf":
        return "application/pdf"
    if rozszerzenie == ".xml":
        return "application/xml"
    return "application/octet-stream"


def _opis_statusu(kod: str, osoba: _Osoba) -> str:
    return (
        f"Kod tytułu w starym programie ({kod}) różni się od statusu osoby "
        f"(emerytura lub renta: {osoba.prawo or 'brak'}, niepełnosprawność: {osoba.stopien or 'brak'}). "
        "Sprawdź dane przed zgłoszeniem do ZUS."
    )


def _opis_er(podstawa_gr: int) -> str:
    kwota = Decimal(podstawa_gr) / Decimal(100)
    return (
        f"W starym programie jest podstawa z etatu {kwota:.2f} zł, a za te dni nie ma wpisu etatu. "
        "Sprawdź etat przed zgłoszeniem do ZUS."
    )


def _opis_wakacji(od: date, do: date) -> str:
    return (
        f"Stary program nie zapisał, czy wakacje składkowe od {od.isoformat()} do {do.isoformat()} objęły chorobowe. "
        "Wybierz rozstrzygnięcie ZUS."
    )


def _opis_wspolpracy(ja: _Osoba, osoby: Mapping[int, _Osoba], kandydaci: tuple[int, ...]) -> str:
    lista = "; ".join(f"{nr} {osoby[nr].imie} {osoby[nr].nazwisko}".strip() for nr in kandydaci)
    return (
        f"Stary program nie zapisał, z kim pracuje {ja.imie} {ja.nazwisko}. "
        f"Wybierz numer właściciela albo wspólnika: {lista}."
    )


def _zapisz(
    c: Cel,
    tabela: str,
    zrodla: tuple[Pochodzenie, ...],
    wiersz: Mapping[str, SqlWartosc],
) -> int | None:
    """Wstawia wiersz. Gdy nowa baza go nie przyjmie (CHECK, UNIQUE albo wyzwalacz), to odmowa, a nie wyjątek."""
    try:
        return c.wstaw(tabela, wiersz, zrodla=zrodla)
    except sqlite3.IntegrityError as blad:
        c.odmowa(
            KOD_ZLA_WARTOSC,
            zrodla,
            f"Wiersz nie przechodzi kontroli nowej bazy w tabeli {tabela}: {blad}.",
            CO_DALEJ_ZAPIS,
        )
        return None


LADOWANIE: tuple[Ladowanie, ...] = (
    Ladowanie(faza=Faza.KARTOTEKI, funkcja=kartoteka),
    Ladowanie(faza=Faza.DOKUMENTY, funkcja=zgloszenia),
)
