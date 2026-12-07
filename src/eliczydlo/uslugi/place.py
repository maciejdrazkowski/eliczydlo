"""Usługa kartoteki płacowej: osoby zgłaszane przez płatnika, ich umowy i
stopa wypadkowa płatnika.

Jedyna droga zapisu dla CLI, okna i strony. Każda odmowa jest sprawdzana
PRZED pierwszym INSERT-em, a zapis osoby, umowy i zakresu składek idzie w
jednej transakcji, więc odmowa nigdy nie zostawia połowy wiersza.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.place import kartoteka
from eliczydlo.place.kartoteka import StopaWypadkowa as StopaWypadkowa
from eliczydlo.place.kartoteka import UmowaPlacowa as UmowaPlacowa
from eliczydlo.podatki import kody_tytulu
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi.wejscie import operacja


def _data(tekst: str, pole: str) -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"{pole}: „{tekst}” nie jest datą w postaci RRRR-MM-DD.", kod="place.data"
        ) from blad


def _data_do(tekst: str | None, pole: str) -> date | None:
    if tekst is None or not tekst.strip():
        return None
    return _data(tekst, pole)


def zapisz_umowe_placowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    imie: str,
    nazwisko: str,
    pesel: str,
    rodzaj: str,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    wynagradzany: bool,
    kod_tytulu: str | None,
    kup: str,
    pit2: bool,
    ppk: str,
    dobrowolne_chorobowe: bool,
) -> int:
    """Wpisuje umowę osoby zgłaszanej przez płatnika i zwraca jej `id`.

    Osoba o tym PESEL-u jest dopisywana do kartoteki z rolą `pracownik`, gdy
    jeszcze jej nie ma; istniejąca osoba z inną rolą to odmowa, bo jej tytuł
    żyje w okresach ubezpieczenia. PESEL nie trafia do dziennika ani do
    komunikatów odmowy.
    """
    if rodzaj not in kartoteka.RODZAJE_UMOWY:
        raise NieprawidloweDaneError(
            f"Rodzaj „{rodzaj}” nie jest znany. Dopuszczalne: "
            + ", ".join(kartoteka.RODZAJE_UMOWY)
            + ".",
            kod="place.rodzaj",
        )
    pesel_czysty = kartoteka.sprawdz_pesel(pesel)
    od = _data(obowiazuje_od_tekst, "Obowiązuje od")
    do = _data_do(obowiazuje_do_tekst, "Obowiązuje do")
    if do is not None and do < od:
        raise NieprawidloweDaneError(
            "Data końca umowy jest wcześniejsza niż jej początek.", kod="place.okres"
        )

    if rodzaj != "powolanie" and not wynagradzany:
        raise NieprawidloweDaneError(
            "Umowa o pracę i umowa zlecenia są odpłatne: wynagradzany musi być tak.",
            kod="place.wynagrodzenie",
        )

    dozwolone_kup = kartoteka.kup_dozwolone(rodzaj, wynagradzany=wynagradzany)
    if kup not in dozwolone_kup:
        raise NieprawidloweDaneError(
            f"KUP „{kup}” nie pasuje do tego rodzaju umowy. Dopuszczalne: "
            + ", ".join(dozwolone_kup)
            + ".",
            kod="place.kup",
        )

    if ppk not in kartoteka.PPK_OBSLUGIWANE:
        raise NieprawidloweDaneError(
            f"PPK „{ppk}” nie jest obsługiwane: program przyjmuje tylko „nie_uczestniczy”.",
            kod="place.ppk",
        )

    if dobrowolne_chorobowe and rodzaj != "umowa_zlecenia":
        raise NieprawidloweDaneError(
            "Dobrowolne chorobowe dotyczy wyłącznie umowy zlecenia.", kod="place.zakres"
        )

    oczekiwany_kod = kartoteka.kod_tytulu_dla(rodzaj, wynagradzany=wynagradzany)
    kod_zapisany: str | None
    if oczekiwany_kod is None:
        if kod_tytulu is not None and kod_tytulu.strip():
            raise NieprawidloweDaneError(
                "Nieodpłatne powołanie nie ma kodu tytułu: taka osoba nie podlega "
                "składkom u tego płatnika. Zostaw kod pusty.",
                kod="place.kod",
            )
        kod_zapisany = None
    else:
        if kod_tytulu is None or not kod_tytulu.strip():
            raise NieprawidloweDaneError(
                f"Podaj kod tytułu {oczekiwany_kod} ({kody_tytulu.opis(oczekiwany_kod)}).",
                kod="place.kod",
            )
        try:
            kod_zapisany = kody_tytulu.znormalizuj(kod_tytulu)
        except ValueError as blad:
            raise NieprawidloweDaneError(str(blad), kod="place.kod") from blad
        if kod_zapisany != oczekiwany_kod:
            raise NieprawidloweDaneError(
                f"Kod {kod_zapisany} nie pasuje do rodzaju „{rodzaj}”. "
                f"Dla tego rodzaju jest {oczekiwany_kod}.",
                kod="place.kod",
            )

    if rodzaj == "powolanie" and cfg.forma_prawna == "jdg":
        raise NieprawidloweDaneError(
            "Powołanie (członek zarządu) dotyczy spółki. Jednoosobowa działalność "
            "nie ma organu, który kogoś powołuje.",
            kod="place.powolanie",
        )

    zakres = kartoteka.zakres_skladek_dla(
        rodzaj, wynagradzany=wynagradzany, dobrowolne_chorobowe=dobrowolne_chorobowe
    )

    osoba = kartoteka.znajdz_osobe(conn, pesel_czysty)
    if osoba is not None:
        if osoba[3] != "pracownik":
            raise NieprawidloweDaneError(
                f"Ten PESEL jest już w kartotece z rolą „{osoba[3]}”. Umowę płacową "
                "można wpisać tylko dla osoby z rolą „pracownik”.",
                kod="place.osoba",
            )
        nakladajace = kartoteka.umowy_osoby_nakladajace(conn, osoba[0], od, do)
        if nakladajace:
            rodzaje_nakladajace = {r for _, r in nakladajace}
            if {rodzaj, *rodzaje_nakladajace} == {"umowa_o_prace", "umowa_zlecenia"}:
                raise NieprawidloweDaneError(
                    "Ta osoba ma u tego płatnika umowę o pracę nachodzącą na ten "
                    "okres. Zlecenie zawarte z własnym pracownikiem nie jest w tym "
                    "programie obsługiwane (art. 8 ust. 2a u.s.u.s.).",
                    kod="place.nakladanie",
                )
            raise NieprawidloweDaneError(
                f"Ta osoba ma już umowę nachodzącą na ten okres (nr {nakladajace[0][0]}). "
                "Program nie obsługuje równoległych umów jednej osoby u tego płatnika.",
                kod="place.nakladanie",
            )

    with operacja(conn, kontekst), transakcja(conn):
        try:
            if osoba is None:
                ubezpieczony_id = podatki_ubezpieczenie.zapisz_ubezpieczonego(
                    conn, imie=imie, nazwisko=nazwisko, pesel=pesel_czysty, rola="pracownik"
                )
            else:
                ubezpieczony_id = osoba[0]
            id_nowy = kartoteka.wstaw_umowe(
                conn,
                ubezpieczony_id=ubezpieczony_id,
                rodzaj=rodzaj,
                od=od,
                do=do,
                wynagradzany=wynagradzany,
                kod_tytulu=kod_zapisany,
                kup=kup,
                pit2=pit2,
                ppk=ppk,
                zakres=zakres,
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła umowę: {blad}", kod="place.baza") from blad
        dziennik.zapisz(
            conn,
            operacja="umowa_placowa_zapisana",
            encja="umowa_placowa",
            encja_id=id_nowy,
            dane_po={
                "ubezpieczony_id": ubezpieczony_id,
                "rodzaj": rodzaj,
                "obowiazuje_od": od.isoformat(),
                "obowiazuje_do": None if do is None else do.isoformat(),
                "wynagradzany": wynagradzany,
                "kod_tytulu": kod_zapisany,
                "kup": kup,
                "pit2": pit2,
                "ppk": ppk,
                "zakres": list(zakres),
            },
        )
        return id_nowy


def zakoncz_umowe_placowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    umowa_id: int,
    obowiazuje_do_tekst: str,
) -> None:
    """Zamyka otwartą umowę datą końca. Skracanie nie tworzy nakładania, więc
    nie wymaga osobnego sprawdzenia."""
    umowa = kartoteka.pobierz_umowe(conn, umowa_id)
    if umowa is None:
        raise NieprawidloweDaneError(f"Nie ma umowy nr {umowa_id}.", kod="place.umowa")
    if umowa.obowiazuje_do is not None:
        raise NieprawidloweDaneError(
            f"Umowa nr {umowa_id} jest już zakończona ({umowa.obowiazuje_do.isoformat()}).",
            kod="place.umowa",
        )
    do = _data(obowiazuje_do_tekst, "Obowiązuje do")
    if do < umowa.obowiazuje_od:
        raise NieprawidloweDaneError(
            "Data końca umowy jest wcześniejsza niż jej początek.", kod="place.okres"
        )
    with operacja(conn, kontekst), transakcja(conn):
        kartoteka.zakoncz_umowe(conn, umowa_id, do)
        dziennik.zapisz(
            conn,
            operacja="umowa_placowa_zakonczona",
            encja="umowa_placowa",
            encja_id=umowa_id,
            dane_przed={"obowiazuje_do": None},
            dane_po={"obowiazuje_do": do.isoformat()},
        )


def zapisz_stope_wypadkowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    obowiazuje_do_tekst: str | None,
    stopa_tekst: str,
    podstawa: str,
) -> int:
    """Wpisuje stopę wypadkową płatnika z okresem i źródłem. Nakładanie okresów
    odrzuca wyzwalacz bazy, a czytelny komunikat dostaje wołający."""
    stopa = kartoteka.normalizuj_stope(stopa_tekst)
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj źródło stopy (informacja ZUS albo przepis). Stopa bez źródła "
            "nie trafia do programu.",
            kod="place.stopa",
        )
    od = _data(obowiazuje_od_tekst, "Obowiązuje od")
    do = _data_do(obowiazuje_do_tekst, "Obowiązuje do")
    if do is not None and do < od:
        raise NieprawidloweDaneError(
            "Data końca stopy jest wcześniejsza niż jej początek.", kod="place.okres"
        )
    with operacja(conn, kontekst), transakcja(conn):
        try:
            id_nowy = kartoteka.wstaw_stope(conn, od=od, do=do, stopa=stopa, podstawa=podstawa)
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(f"Baza odrzuciła stopę: {blad}", kod="place.stopa") from blad
        dziennik.zapisz(
            conn,
            operacja="stopa_wypadkowa_zapisana",
            encja="stopa_wypadkowa_platnika",
            encja_id=id_nowy,
            dane_po={
                "obowiazuje_od": od.isoformat(),
                "obowiazuje_do": None if do is None else do.isoformat(),
                "stopa": stopa,
                "podstawa": podstawa.strip(),
            },
        )
        return id_nowy


def lista_umow_placowych(conn: sqlite3.Connection) -> list[UmowaPlacowa]:
    return kartoteka.lista_umow(conn)


def lista_stop_wypadkowych(conn: sqlite3.Connection) -> list[StopaWypadkowa]:
    return kartoteka.lista_stop(conn)
