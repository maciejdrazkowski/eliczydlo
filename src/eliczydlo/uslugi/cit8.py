"""Zeznanie CIT-8 spółki z o.o. za rok — warstwa usług.

Okno, strona i wiersz poleceń wołają te same funkcje (`klienci.polecenia`). Usługa
składa dane z trzech źródeł: ksiąg (`uslugi.cit`), odpowiedzi człowieka na pola bez
źródła w programie (`cit8_odpowiedz`, migracja 0171) i ewidencji strat (`cit_strata`,
migracja 0172). Każda liczba wchodzi do XML z jednego miejsca: `podatki.cit`.

Eksport odmawia, zanim cokolwiek zapisze: brak odpowiedzi, odpowiedź wymagającą pozycji,
których program nie liczy, brak adresu siedziby w configu (`firma_siedziba`), rok bez wzoru, odliczenie
straty ponad dochód. Plik XML powstaje po walidacji XSD, a zapis (plik, wpis straty
zamkniętego roku, dziennik) idzie w jednej transakcji."""

from __future__ import annotations

import contextlib
import hashlib
import os
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import cit8_odpowiedzi, cit8_xml, cit8o_xml, cit_straty
from eliczydlo.podatki.wzory_cit8 import wzor_dla_roku
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model

__all__ = [
    "Cit8Wynik",
    "eksport",
    "odlicz_strate",
    "odpowiedz",
    "odpowiedzi",
    "usun_odliczenie_straty",
    "usun_strate",
    "wydruk_kontrolny",
    "zapisz_strate",
]

_ZERO = Decimal(0)
_GROSZ = Decimal("0.01")
_ODPOWIEDZI_WYBOROW = ("1", "2")


@dataclass(frozen=True)
class WynikStraty:
    """Wynik zapisu straty: kwota zastąpiona (None, gdy wpisu za ten rok nie było) i nowa kwota."""

    stara: Decimal | None
    nowa: Decimal


@dataclass(frozen=True)
class Cit8Wynik:
    rok: int
    sciezka: Path
    sha256: str
    #: Kod celu złożenia: "1" pierwotne, "2" korekta (po odnotowaniu CIT-8 za okres).
    cel: str
    #: Czy zeznanie ma załącznik CIT-8/O (strata z lat ubiegłych odliczona w roku).
    zalacznik_cit8o: bool
    #: Termin złożenia z kalendarza skrzynki (koniec trzeciego miesiąca po dniu bilansowym).
    termin: date
    dochod: Decimal
    odliczenie_straty: Decimal
    podstawa: Decimal
    podatek: Decimal
    zaliczki: Decimal
    do_zaplaty: Decimal
    nadplata: Decimal
    #: Wiersze zestawienia z `podatki.cit.wiersze_ewidencji`, te same, które pokazuje CSV.
    wiersze: tuple[tuple[str, str, str], ...]


def _okres_roku(conn: sqlite3.Connection, rok: int) -> OkresObrotowy:
    okresy = [o for o in ksiegi_model.okresy(conn) if o.data_do.year == rok]
    if not okresy:
        raise PodatkiError(
            f"Brak okresu obrotowego kończącego się w {rok} roku. CIT-8 rozlicza okres obrotowy: "
            "dodaj go w księgach albo wybierz inny rok.",
            kod="podatki.cit8_brak_okresu",
        )
    if len(okresy) > 1:
        raise PodatkiError(
            f"W {rok} roku kończy się {len(okresy)} okresów obrotowych; CIT-8 rozlicza jeden.",
            kod="podatki.cit8_wiele_okresow",
        )
    return okresy[0]


def odpowiedzi(conn: sqlite3.Connection, *, rok: int) -> dict[str, str]:
    """Odpowiedzi człowieka za `rok` (odczyt)."""
    return cit8_odpowiedzi.odpowiedzi(conn, rok=rok)


def odpowiedz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    pole: str,
    wartosc: str,
) -> None:
    """Zapisuje odpowiedź człowieka na pole CIT-8 bez źródła w programie.

    Wartość '1' = tak, '2' = nie. Korekta zastępuje wiersz; poprzednia wartość
    zostaje w dzienniku zdarzeń (`dane_przed`)."""
    uslugi_cit.wymagaj_cit(cfg)
    if pole not in cit8_odpowiedzi.POLA_WYMAGANE_DO_EKSPORTU:
        raise NieprawidloweDaneError(
            f"Nieznane pole CIT-8 {pole!r}. Dozwolone: {', '.join(cit8_odpowiedzi.POLA_WYMAGANE_DO_EKSPORTU)}.",
            kod="podatki.cit8_pole",
        )
    if wartosc not in _ODPOWIEDZI_WYBOROW:
        raise NieprawidloweDaneError(
            f"Odpowiedź na {pole} to '1' (tak) albo '2' (nie), nie {wartosc!r}.",
            kod="podatki.cit8_wartosc",
        )
    if not 2000 <= rok <= 2100:
        raise NieprawidloweDaneError(f"Rok {rok} poza zakresem 2000–2100.", kod="podatki.cit8_rok")
    przed = cit8_odpowiedzi.odpowiedz(conn, rok=rok, pole=pole)
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute(
            "INSERT INTO cit8_odpowiedz (rok, pole, wartosc) VALUES (?, ?, ?) "
            "ON CONFLICT (rok, pole) DO UPDATE SET wartosc = excluded.wartosc, "
            "wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
            (rok, pole, wartosc),
        )
        dziennik.zapisz(
            conn,
            operacja="cit8_odpowiedz_zapisana",
            encja="cit8_odpowiedz",
            dane_przed={"wartosc": przed} if przed is not None else None,
            dane_po={"rok": rok, "pole": pole, "wartosc": wartosc},
        )


def zapisz_strate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
    kwota_tekst: str,
) -> WynikStraty:
    """Wpisuje stratę spółki z lat ubiegłych (przepisaną z zeznania za `rok_powstania`).

    Strata z roku, za który program ma już zamknięte zeznanie, pochodzi z eksportu tego
    roku (`zamkniety_rok`) i tu nie jest zmieniana. Zmiana kwoty wpisanej ręcznie jest
    dozwolona tylko przed pierwszym odliczeniem tej straty.

    Zwraca `WynikStraty`: kwotę, którą wpis zastąpił (`None`, gdy wpisu za ten rok nie było), i nową kwotę.
    Poprzednia kwota idzie też do dziennika jako `dane_przed`."""
    uslugi_cit.wymagaj_cit(cfg)
    kwota = _kwota(kwota_tekst, "strata")
    if not 2000 <= rok_powstania <= 2100:
        raise NieprawidloweDaneError(f"Rok powstania {rok_powstania} poza zakresem 2000–2100.", kod="podatki.cit_strata_rok")
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, kwota_grosze, zrodlo FROM cit_strata WHERE rok_powstania = ?", (rok_powstania,)
        ).fetchone()
        stara = None if wiersz is None else (Decimal(wiersz[1]) / 100).quantize(Decimal("0.01"))
        if wiersz is not None:
            if wiersz[2] == "zamkniety_rok":
                raise PodatkiError(
                    f"Strata za {rok_powstania} pochodzi z zamkniętego zeznania i nie jest edytowana ręcznie.",
                    kod="podatki.cit_strata_zamknieta",
                )
            lata = _lata_odliczen(conn, int(wiersz[0]))
            if lata:
                raise PodatkiError(
                    f"Strata za {rok_powstania} ma już odliczenia za lata {_lista_lat(lata)}; zmiana kwoty wymaga ich "
                    f"wcześniejszego usunięcia: {_polecenie_usuniecia(rok_powstania, lata)}.",
                    kod="podatki.cit_strata_ma_odliczenia",
                )
        conn.execute(
            "INSERT INTO cit_strata (rok_powstania, kwota_grosze, zrodlo) VALUES (?, ?, 'wpis_czlowieka') "
            "ON CONFLICT (rok_powstania) DO UPDATE SET kwota_grosze = excluded.kwota_grosze, "
            "wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
            (rok_powstania, int(kwota * 100)),
        )
        dziennik.zapisz(
            conn,
            operacja="cit_strata_zapisana",
            encja="cit_strata",
            dane_przed=None if stara is None else {"kwota": f"{stara:.2f}"},
            dane_po={"rok_powstania": rok_powstania, "kwota": f"{kwota:.2f}"},
        )
    return WynikStraty(stara=stara, nowa=kwota)


def odlicz_strate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
    rok: int,
    kwota_tekst: str,
    jednorazowe: bool,
) -> None:
    """Wpisuje odliczenie straty z lat ubiegłych za `rok` (wybór kwoty: człowiek).

    Program pilnuje limitów z art. 7 ust. 5 (`podatki.cit_straty.sprawdz_odliczenie`)
    i pięciu lat; wybór, czy odliczać do 50% czy jednorazowo, należy do człowieka."""
    uslugi_cit.wymagaj_cit(cfg)
    kwota = _kwota(kwota_tekst, "odliczenie")
    with operacja(conn, kontekst), transakcja(conn):
        strata = next((s for s in cit_straty.wczytaj_straty(conn) if s.rok_powstania == rok_powstania), None)
        if strata is None:
            raise PodatkiError(
                f"Brak straty za {rok_powstania}. Wpisz ją najpierw poleceniem `cit cit8 strata`.",
                kod="podatki.cit_strata_brak",
            )
        istniejace = [o for o in cit_straty.odliczenia(conn) if o.strata_id == strata.id]
        cit_straty.sprawdz_odliczenie(strata, istniejace, rok=rok, kwota=kwota, jednorazowe=jednorazowe)
        conn.execute(
            "INSERT INTO cit_odliczenie_straty (strata_id, rok, kwota_grosze, jednorazowe) VALUES (?, ?, ?, ?)",
            (strata.id, rok, int(kwota * 100), 1 if jednorazowe else 0),
        )
        dziennik.zapisz(
            conn,
            operacja="cit_strata_odliczona",
            encja="cit_odliczenie_straty",
            dane_po={
                "rok_powstania": rok_powstania,
                "rok": rok,
                "kwota": f"{kwota:.2f}",
                "jednorazowe": jednorazowe,
            },
        )


def usun_odliczenie_straty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
    rok: int,
) -> None:
    """Usuwa odliczenie straty CIT za `rok` (okno, strona, CLI).

    Strata z odliczeniem nie zmienia się i nie znika, dopóki odliczenie nie zostanie usunięte. Usunięcie
    niczego nie przelicza: limity z art. 7 ust. 5 po usunięciu tylko się luzują, więc pozostałe odliczenia
    zostają."""
    uslugi_cit.wymagaj_cit(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        strata = conn.execute("SELECT id FROM cit_strata WHERE rok_powstania = ?", (rok_powstania,)).fetchone()
        if strata is None:
            raise PodatkiError(f"Brak straty za {rok_powstania}.", kod="podatki.cit_strata_brak")
        odliczenie = conn.execute(
            "SELECT id, kwota_grosze, jednorazowe FROM cit_odliczenie_straty WHERE strata_id = ? AND rok = ?",
            (int(strata[0]), rok),
        ).fetchone()
        if odliczenie is None:
            raise PodatkiError(
                f"Za {rok} nie ma odliczenia straty za {rok_powstania}.", kod="podatki.cit_odliczenie_brak"
            )
        conn.execute("DELETE FROM cit_odliczenie_straty WHERE id = ?", (int(odliczenie[0]),))
        dziennik.zapisz(
            conn,
            operacja="cit_strata_odliczenie_usuniete",
            encja="cit_odliczenie_straty",
            dane_przed={
                "rok_powstania": rok_powstania,
                "rok": rok,
                "kwota": f"{Decimal(int(odliczenie[1])) / 100:.2f}",
                "jednorazowe": bool(odliczenie[2]),
            },
        )


def usun_strate(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok_powstania: int,
) -> None:
    """Usuwa wpis straty CIT z lat ubiegłych (okno, strona, CLI): ta sama funkcja, co `cit cit8 strata usun`.

    Strata z odliczeniami nie znika, dopóki odliczenia nie zostaną usunięte (jak przy zmianie kwoty w
    `zapisz_strate`). Strata z zamkniętego zeznania nie jest wpisem człowieka: zmienia ją poprawka ksiąg
    i ponowny eksport za ten rok, a nie usunięcie."""
    uslugi_cit.wymagaj_cit(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, kwota_grosze, zrodlo FROM cit_strata WHERE rok_powstania = ?", (rok_powstania,)
        ).fetchone()
        if wiersz is None:
            raise PodatkiError(f"Brak straty za {rok_powstania}.", kod="podatki.cit_strata_brak")
        if wiersz[2] == "zamkniety_rok":
            raise PodatkiError(
                f"Strata za {rok_powstania} pochodzi z zamkniętego zeznania i nie jest usuwana ręcznie. "
                "Poprawka ksiąg i ponowny eksport CIT-8 za ten rok zmieniają ją same.",
                kod="podatki.cit_strata_zamknieta",
            )
        lata = _lata_odliczen(conn, int(wiersz[0]))
        if lata:
            raise PodatkiError(
                f"Strata za {rok_powstania} ma odliczenia za lata {_lista_lat(lata)}; usunięcie straty wymaga ich "
                f"wcześniejszego usunięcia: {_polecenie_usuniecia(rok_powstania, lata)}.",
                kod="podatki.cit_strata_ma_odliczenia",
            )
        conn.execute("DELETE FROM cit_strata WHERE id = ?", (int(wiersz[0]),))
        dziennik.zapisz(
            conn,
            operacja="cit_strata_usunieta",
            encja="cit_strata",
            dane_przed={
                "rok_powstania": rok_powstania,
                "kwota": f"{Decimal(int(wiersz[1])) / 100:.2f}",
            },
        )


def _lata_odliczen(conn: sqlite3.Connection, strata_id: int) -> list[int]:
    return [
        int(wiersz[0])
        for wiersz in conn.execute(
            "SELECT rok FROM cit_odliczenie_straty WHERE strata_id = ? ORDER BY rok", (strata_id,)
        ).fetchall()
    ]


def _lista_lat(lata: list[int]) -> str:
    return ", ".join(str(rok) for rok in lata)


def _polecenie_usuniecia(rok_powstania: int, lata: list[int]) -> str:
    return "; ".join(
        f"`cit cit8 strata usun-odliczenie --rok-powstania {rok_powstania} --rok {rok}`" for rok in lata
    )


def _kwota(tekst: str, nazwa: str) -> Decimal:
    wartosc = parsuj_kwote(tekst)
    if wartosc <= _ZERO or wartosc != wartosc.quantize(_GROSZ):
        raise NieprawidloweDaneError(
            f"Kwota {nazwa} musi być dodatnia i podana w groszach, nie {tekst!r}.",
            kod="podatki.cit_kwota",
        )
    return wartosc


def sprawdz_odpowiedzi(dane: dict[str, str]) -> None:
    """Odpowiedzi, które program umie zapisać w zeznaniu, i odmowa dla tych, których nie umie."""
    if dane["zyski_kapitalowe"] == "1":
        raise PodatkiError(
            "Spółka ma przychody z zysków kapitałowych w roku (art. 7 ust. 1). Program liczy tylko "
            "dochód ze źródeł operacyjnych i nie wypełni części kapitałowej zeznania. Złóż CIT-8 ręcznie "
            "albo wpisz odpowiedź „nie”, jeśli pomyłką było „tak”.",
            kod="podatki.cit8_zyski_kapitalowe",
        )
    for pole, opis in (
        ("blok_wolne", "dochody wolne i odliczenia od dochodu (poz. 96–111)"),
        ("blok_doliczenia", "doliczenia i zwiększenia podstawy (poz. 121–130, 133–136)"),
        ("blok_1994", "dochody z 1994 r. (poz. 307–308)"),
    ):
        if dane[pole] == "2":
            raise PodatkiError(
                f"Spółka ma zdarzenia w bloku: {opis}. Program ich nie liczy; złóż CIT-8 ręcznie.",
                kod="podatki.cit8_blok",
            )
    for pole, opis in (
        ("P_20", "odsetki w kosztach wg art. 15c w brzmieniu sprzed 2018 r. (poz. 21)"),
        ("P_35", "hipotetyczne odsetki od dopłat (poz. 36)"),
        ("P_318", "odpisy na fundusz inwestycyjny (poz. 319)"),
    ):
        if dane[pole] == "1":
            raise PodatkiError(
                f"Odpowiedź „tak” na {pole} wymaga pozycji, której program nie liczy: {opis}. "
                "Złóż CIT-8 ręcznie.",
                kod="podatki.cit8_pozycja_nieobslugiwana",
            )
    if dane["P_33"] == "1":
        raise PodatkiError(
            "Przeniesienie składników majątku za granicę (P_33 = tak) wymaga wartości rynkowej (poz. 34), "
            "której program nie liczy. Złóż CIT-8 ręcznie.",
            kod="podatki.cit8_pozycja_nieobslugiwana",
        )
    if dane["P_26_korzysta"] == "1" and dane["P_26_utracil"] == "1":
        raise PodatkiError(
            "Odpowiedzi „korzysta” i „utracił” nie mogą być obie „tak”.", kod="podatki.cit8_sprzeczne"
        )
    if dane["P_26_utracil"] == "1":
        raise PodatkiError(
            "Utrata zwolnienia z zaliczek (art. 25 ust. 14) wymaga pozycji 149–150 (20% podatku z roku "
            "zwolnienia), których program nie liczy. Złóż CIT-8 ręcznie.",
            kod="podatki.cit8_pozycja_nieobslugiwana",
        )


def _p26(dane: dict[str, str]) -> str:
    if dane["P_26_korzysta"] == "1":
        return "1"
    return "3"


def eksport(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    nadpisz: bool = False,
    oczekiwany_sha256: str | None = None,
) -> Cit8Wynik:
    """Zeznanie CIT-8 za `rok` jako plik XML w `dane/eksport/`, zwalidowany XSD przed zapisem.

    Kwoty: dochód i zaliczki z `podatki.cit.ewidencja_roczna`, odliczenie straty z tabeli 0172.
    XML i zestawienie CSV liczą z tych samych liczb.

    Istniejący plik za `rok` nie jest zastępowany bez `nadpisz`: kopia zeznania, które poszło do urzędu,
    nie znika po cichu. `oczekiwany_sha256` to skrót z wydruku, który właściciel już widział: gdy nowa
    treść się z nim nie zgadza, nic nie jest zapisywane."""
    uslugi_cit.wymagaj_cit(cfg)
    wzor = wzor_dla_roku(rok)
    okres = _okres_roku(conn, rok)

    braki = cit8_odpowiedzi.brakujace(conn, rok=rok)
    if braki:
        raise PodatkiError(
            f"Brak odpowiedzi człowieka na pola CIT-8 za {rok}: {', '.join(braki)}. Każdą wpisz poleceniem "
            f"`cit cit8 odpowiedz --rok {rok} --pole POLE --wartosc 1|2`.",
            kod="podatki.cit8_brak_odpowiedzi",
        )
    dane = cit8_odpowiedzi.odpowiedzi(conn, rok=rok)
    sprawdz_odpowiedzi(dane)

    # Adres siedziby z `[firma] siedziba_*`: `firma_siedziba` sam odmawia, z listą brakujących kluczy.
    siedziba = cfg.firma_siedziba

    ewidencja = uslugi_cit.ewidencja_roczna(cfg, conn, okres_id=okres.id)
    dochod = ewidencja.dochod.dochod
    odliczenie = ewidencja.odliczenie_straty
    if odliczenie > _ZERO and dochod <= _ZERO:
        raise PodatkiError(
            f"Odliczenie straty {odliczenie} zł za {rok} przy dochodzie {dochod} zł: strata z lat ubiegłych "
            "obniża wyłącznie dochód dodatni.",
            kod="podatki.cit8_odliczenie_bez_dochodu",
        )
    if odliczenie > dochod > _ZERO:
        raise PodatkiError(
            f"Odliczenie straty {odliczenie} zł przekracza dochód {dochod} zł za {rok}.",
            kod="podatki.cit8_odliczenie_ponad_dochod",
        )
    if ewidencja.stawka not in (Decimal("0.19"), Decimal("0.09")):
        raise PodatkiError(
            f"Stawka {ewidencja.stawka} nie ma pozycji w CIT-8 (program zna 19% i 9%).",
            kod="podatki.cit8_stawka",
        )

    podstawa = podatki_cit.podstawa_opodatkowania(dochod - odliczenie)
    podatek = ewidencja.podatek_nalezny
    zaliczki = ewidencja.zaliczki_zaplacone
    rzedy = cit_straty.odliczenia_roku(conn, rok)

    # Pozycje 52–77 (przychody i koszty podatkowe) NIE są wpisywane: schemat ich nie wymaga,
    # a program nie rozbija przychodów na podatkowe i niepodatkowe, więc nie wpisze ich bez zgadywania.
    # Dochód i jego korekty są w zestawieniu CIT (wiersze_ewidencji), pozycje 79–120 niosą wynik.
    pozycje: dict[str, cit8_xml.Wartosc] = {
        "P_26": _p26(dane),
        "P_33": dane["P_33"],
        "P_315": dane["P_315"],
        "P_316": dane["P_316"],
        "P_317": dane["P_317"],
        "P_318": dane["P_318"],
        "P_320": dane["P_320"],
        "P_321": dane["P_321"],
        "P_78": _ZERO,
        "P_94": _ZERO,
        "P_112": _ZERO,
        "P_113": odliczenie,
        "P_114": max(dochod - odliczenie, _ZERO),
        "P_119": _ZERO,
        "P_120": max(dochod - odliczenie, _ZERO),
        "P_131": max(dochod - odliczenie, _ZERO),
        "P_137": _ZERO,
        "P_138": podstawa,
        "P_146": podatek,
        "P_148": podatek,
        "P_250": zaliczki,
    }
    if odliczenie > _ZERO:
        pozycje["P_109"] = odliczenie
        pozycje["P_40"] = "1"
    if dochod >= _ZERO:
        pozycje["P_79"] = dochod
        pozycje["P_85"] = dochod
        pozycje["P_95"] = dochod
    else:
        pozycje["P_81"] = -dochod
        pozycje["P_87"] = -dochod
        pozycje["P_115"] = -dochod
        pozycje["P_132"] = -dochod
    if podstawa > _ZERO:
        if ewidencja.stawka == Decimal("0.19"):
            pozycje["P_139"] = podstawa
            pozycje["P_142_1"] = "1"
            pozycje["P_143"] = podatek
        else:
            pozycje["P_140"] = podstawa
            pozycje["P_142_2"] = "1"
            pozycje["P_144"] = podatek
    if podatek >= zaliczki:
        pozycje["P_259"] = podatek - zaliczki
    else:
        pozycje["P_260"] = zaliczki - podatek

    cit8o_rzedy = tuple(
        cit8o_xml.RzadStraty(
            rok_poniesienia=strata.rok_powstania,
            poniesiona=strata.kwota,
            odliczona_wczesniej=wczesniej,
            do_odliczenia=kwota,
        )
        for strata, kwota, wczesniej in rzedy
    ) or None

    podmiot = cit8_xml.PodmiotCit8(
        nip=cfg.firma_nip,
        pelna_nazwa=cfg.firma_nazwa,
        siedziba=siedziba,
        kod_urzedu=cfg.kod_urzedu_skarbowego,
    )
    # Korekta, gdy za ten okres odnotowano już złożenie CIT-8: drugi plik nie może wyjść jako pierwotny.
    cel = "2" if okres.id in uslugi_skrzynka.okresy_zlozone(conn, zlozenia_model.WARUNEK_CIT8) else "1"
    dane_xml = cit8_xml.DaneCit8(
        wzor=wzor,
        podmiot=podmiot,
        okres_od=okres.data_od,
        okres_do=okres.data_do,
        cel_zlozenia=cel,
        pozycje=pozycje,
        cit8o=cit8o_rzedy,
    )
    xml = cit8_xml.buduj_xml(dane_xml, katalog_xsd=cfg.sciezka("xsd"))

    if oczekiwany_sha256 is not None and hashlib.sha256(xml).hexdigest() != oczekiwany_sha256:
        raise PodatkiError(
            "Dane zmieniły się od wydruku, który widział właściciel (inny SHA-256). Nic nie zapisano: "
            "sprawdź wydruk kontrolny i zapisz zeznanie ponownie.",
            kod="podatki.cit8_dane_zmienione",
        )
    sciezka = cfg.sciezka("eksport") / f"{rok}-cit8.xml"
    nadpisano = sciezka.exists()
    if nadpisano and not nadpisz:
        raise PodatkiError(
            f"Plik {sciezka.name} już istnieje. Nie nadpisuję go po cichu: podaj --nadpisz.",
            kod="podatki.cit8_plik_istnieje",
        )
    tymczasowy = sciezka.with_name(sciezka.name + ".tmp")
    with operacja(conn, kontekst), transakcja(conn):
        _uzgodnij_strate_zamknietego_roku(conn, okres=okres, rok=rok, dochod=dochod, na_dzien=date.today())
        sciezka.parent.mkdir(parents=True, exist_ok=True)
        try:
            tymczasowy.write_bytes(xml)
            os.replace(tymczasowy, sciezka)
        except BaseException:
            with contextlib.suppress(OSError):
                tymczasowy.unlink(missing_ok=True)
            raise
        sha = hashlib.sha256(xml).hexdigest()
        dziennik.zapisz(
            conn,
            operacja="cit8_eksport",
            encja="cit8",
            dane_po={
                "rok": rok,
                "sha256": sha,
                "plik": sciezka.name,
                "cel": cel,
                "podatek": f"{podatek:.2f}",
                "nadpisano": nadpisano,
            },
        )

    return Cit8Wynik(
        rok=rok,
        sciezka=sciezka,
        sha256=sha,
        cel=cel,
        zalacznik_cit8o=bool(rzedy),
        termin=uslugi_skrzynka.termin_cit8(okres.data_do),
        dochod=dochod,
        odliczenie_straty=odliczenie,
        podstawa=podstawa,
        podatek=podatek,
        zaliczki=zaliczki,
        do_zaplaty=ewidencja.do_zaplaty,
        nadplata=ewidencja.nadplata,
        wiersze=podatki_cit.wiersze_ewidencji(ewidencja),
    )


def _uzgodnij_strate_zamknietego_roku(
    conn: sqlite3.Connection, *, okres: OkresObrotowy, rok: int, dochod: Decimal, na_dzien: date
) -> None:
    """Strata roku z zamkniętego zeznania trafia do `cit_strata` jako `zamkniety_rok` i przy każdym
    eksporcie zgadza się z wynikiem ksiąg.

    Rok, który się jeszcze nie skończył, nie daje straty: wynik jest przejściowy, aż do końca okresu.
    Zmiana wyniku po odliczeniach jest odmową, bo odliczona część straty już poszła do zeznań.
    Strata wpisana ręcznie za ten sam rok musi mieć tę samą kwotę; inna oznacza, że któreś z
    dwóch źródeł jest błędne, a program nie wybiera między nimi."""
    if okres.data_do >= na_dzien:
        return
    kwota_nowa = None if dochod >= _ZERO else int(-dochod * 100)
    wiersz = conn.execute(
        "SELECT id, kwota_grosze, zrodlo FROM cit_strata WHERE rok_powstania = ?", (rok,)
    ).fetchone()
    if wiersz is None:
        if kwota_nowa is not None:
            conn.execute(
                "INSERT INTO cit_strata (rok_powstania, kwota_grosze, zrodlo) VALUES (?, ?, 'zamkniety_rok')",
                (rok, kwota_nowa),
            )
        return
    strata_id, kwota_stara, zrodlo = int(wiersz[0]), int(wiersz[1]), str(wiersz[2])
    if zrodlo == "zamkniety_rok" and kwota_nowa != kwota_stara:
        lata = _lata_odliczen(conn, strata_id)
        if lata:
            raise PodatkiError(
                f"Strata za {rok} ma już odliczenia za lata {_lista_lat(lata)}; zmiana wyniku z zamkniętego "
                f"zeznania wymaga ich wcześniejszego usunięcia: {_polecenie_usuniecia(rok, lata)}.",
                kod="podatki.cit_strata_ma_odliczenia",
            )
        if kwota_nowa is None:
            conn.execute("DELETE FROM cit_strata WHERE id = ?", (strata_id,))
            dziennik.zapisz(
                conn,
                operacja="cit_strata_usunieta",
                encja="cit_strata",
                dane_po={"rok_powstania": rok, "kwota": "0.00"},
            )
        else:
            conn.execute(
                "UPDATE cit_strata SET kwota_grosze = ?, wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "WHERE id = ?",
                (kwota_nowa, strata_id),
            )
            dziennik.zapisz(
                conn,
                operacja="cit_strata_zaktualizowana",
                encja="cit_strata",
                dane_po={"rok_powstania": rok, "kwota": f"{Decimal(kwota_nowa) / 100:.2f}"},
            )
        return
    if kwota_nowa is None or kwota_nowa == kwota_stara:
        return
    raise PodatkiError(
        f"Strata za {rok} w tabeli strat ({Decimal(kwota_stara) / 100} zł) różni się od wyniku ksiąg "
        f"({Decimal(kwota_nowa) / 100} zł). Popraw wpis straty albo księgi, zanim wyeksportujesz zeznanie.",
        kod="podatki.cit_strata_niezgodna",
    )


def wydruk_kontrolny(wynik: Cit8Wynik) -> str:
    """Tekst wydruku kontrolnego eksportu: plik, skrót, termin, zestawienie wiersz po wierszu.

    Ten sam tekst w CLI, oknie i na stronie. Niczego nie liczy, tylko składa wynik usługi."""
    linie = [
        f"Zeznanie CIT-8 za {wynik.rok}: {wynik.sciezka}",
        f"SHA-256: {wynik.sha256}",
        "Cel złożenia: korekta" if wynik.cel == "2" else "Cel złożenia: pierwotne. Po złożeniu odnotuj CIT-8 w Złożeniach, żeby następny plik był korektą.",
        f"Termin złożenia: {wynik.termin.isoformat()}",
        f"Załącznik CIT-8/O: {'tak' if wynik.zalacznik_cit8o else 'nie'}",
        "Program pliku do urzędu nie wysyła — plik wysyła właściciel sam (e-Urząd Skarbowy albo e-Deklaracje).",
        "Zestawienie (te same liczby, co w CSV):",
    ]
    linie.extend(f"  {pozycja:<18} {tytul}: {kwota}" for pozycja, tytul, kwota in wynik.wiersze)
    return "\n".join(linie)


#: Pytania do człowieka, po jednym na pole odpowiedzi (`POLA_WYMAGANE_DO_EKSPORTU`).
#: Napisy są tu, bo okno, strona i CLI pokazują to samo pytanie. W każdym jest jawne, co
#: znaczy „tak” i „nie”, bo od tego zależy, czy eksport odmówi.
ETYKIETY_ODPOWIEDZI: dict[str, str] = {
    "P_20": "Odsetki w kosztach wg art. 15c w brzmieniu sprzed 2018 r. — tak = są (program odmawia)",
    "P_26_korzysta": "Zwolnienie z zaliczek na starcie (art. 25 ust. 11–16) w tym roku — tak = korzysta",
    "P_26_utracil": "Utrata zwolnienia z zaliczek w tym roku — tak = utracona (program odmawia)",
    "P_33": "Tymczasowe przeniesienie składników majątku poza RP — tak = było (program odmawia)",
    "P_35": "Hipotetyczne odsetki od dopłat do spółki — tak = są (program odmawia)",
    "P_315": "Rok podatkowy inny niż kalendarzowy — tak = tak",
    "P_316": "Opodatkowanie ryczałtem od dochodów spółek w następnym roku — tak = będzie stosowane",
    "P_317": "Zakończenie ryczałtu od dochodów spółek w roku poprzedzającym — tak = tak",
    "P_318": "Odpisy na fundusz inwestycyjny (art. 15 ust. 1hb) — tak = były (program odmawia)",
    "P_320": "Informacja o planowanych inwestycjach (art. 15 ust. 1hb pkt 4 lit. a) złożona — tak = tak",
    "P_321": "Spółka nieruchomościowa (art. 4a pkt 35) — tak = tak",
    "zyski_kapitalowe": "Przychody z zysków kapitałowych w roku (art. 7 ust. 1) — tak = są (program odmawia)",
    "blok_wolne": "Potwierdzasz, że spółka nie ma dochodów wolnych i odliczeń od dochodu (poz. 96–111)? tak = nie ma, nie = są (program odmawia)",
    "blok_doliczenia": "Potwierdzasz, że spółka nie ma doliczeń i zwiększeń podstawy (poz. 121–136)? tak = nie ma, nie = są (program odmawia)",
    "blok_1994": "Potwierdzasz, że spółka nie ma dochodów z 1994 r. (poz. 307–308)? tak = nie ma, nie = są (program odmawia)",
}


def wiersze_strat(conn: sqlite3.Connection) -> tuple[tuple[str, str, str, str], ...]:
    """Straty CIT do wyświetlenia: (rok powstania, kwota, źródło, odliczenia).

    Napisy gotowe do ekranu (kwoty z dwoma miejscami po przecinku), żeby warstwa webowa i
    okno nie musiały importować `decimal`. Odliczenia to „rok: kwota” rozdzielone średnikiem."""
    odliczenia_wg_straty: dict[int, list[str]] = {}
    for odliczenie in cit_straty.odliczenia(conn):
        opis = f"{odliczenie.rok}: {odliczenie.kwota:.2f}" + (" (jednorazowo)" if odliczenie.jednorazowe else "")
        odliczenia_wg_straty.setdefault(odliczenie.strata_id, []).append(opis)
    zrodla = dict(
        conn.execute("SELECT rok_powstania, zrodlo FROM cit_strata").fetchall()
    )
    return tuple(
        (
            str(strata.rok_powstania),
            f"{strata.kwota:.2f}",
            "zamknięty rok" if zrodla.get(strata.rok_powstania) == "zamkniety_rok" else "wpis ręczny",
            "; ".join(odliczenia_wg_straty.get(strata.id, [])) or "brak",
        )
        for strata in cit_straty.wczytaj_straty(conn)
    )
