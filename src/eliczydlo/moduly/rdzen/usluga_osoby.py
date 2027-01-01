"""Usługa osób, danych ZUS osoby i składu wspólników spółki cywilnej.

Zapis otwiera transakcję, sprawdza dane przed nią i pisze dziennik w tej samej transakcji. Odczyty nic nie zapisują.
Wspólnik jest identyfikowany przez `osoba_id`, a `wspolnik.id` służy tylko do wyboru cech w regułach.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from fractions import Fraction

from eliczydlo.moduly.rdzen import baza_osoby
from eliczydlo.moduly.rdzen.dane_osoby import (
    Adres,
    AdresZagraniczny,
    AdresZus,
    DaneOsoby,
    DaneZusOsoby,
    Podatnik,
    PrzywrocOsobe,
    Rola,
    UdzialWspolnika,
    UstawWspolnikow,
    UzupelnijOsobe,
    WierszWspolnika,
    WycofajOsobe,
    ZapiszOsobe,
)
from eliczydlo.moduly.rdzen.numery import dane_z_pesel, sprawdz_nip
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import DOPUSZCZALNE_WSPOLNIKA, Forma, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.wybor import Dostepnosc, Stan

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.pesel_bledny",
    "rdzen.pesel_niezgodny",
    "rdzen.osoba_bez_pesel",
    "rdzen.zly_kraj",
    "rdzen.numer_zagraniczny_kraj",
    "rdzen.pesel_wymagany",
    "rdzen.nip_bledny",
    "rdzen.pesel_juz_jest",
    "rdzen.wlasciciel_tylko_jdg",
    "rdzen.wlasciciel_juz_jest",
    "rdzen.osoby_nie_ma",
    "rdzen.brak_danych_podatnika",
    "rdzen.wspolnicy_za_malo",
    "rdzen.wspolnik_dwa_razy",
    "rdzen.udzialy_suma",
    "rdzen.tylko_spolka_cywilna",
    "rdzen.wspolnika_nie_ma",
    "rdzen.okno_przed_poczatkiem",
)


def osoba(k: Kontekst, osoba_id: int) -> DaneOsoby:
    wiersz = baza_osoby.osoba_wiersz(k.conn, osoba_id)
    if wiersz is None:
        raise Odmowa(
            "rdzen.osoby_nie_ma",
            "Nie ma osoby o tym numerze.",
            "Wybierz osobę z listy.",
            pole="osoba_id",
        )
    return _osoba(wiersz)


def osoby(k: Kontekst, rola: Rola | None) -> tuple[DaneOsoby, ...]:
    return tuple(_osoba(w) for w in baza_osoby.osoby_wiersze(k.conn, None if rola is None else rola.value))


def zapisz_osobe(k: Kontekst, p: ZapiszOsobe) -> int:
    wartosci = _wartosci_osoby(k, p)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.osoba_zapisz")
        if p.id is None:
            osoba_id = baza_osoby.wstaw_osobe(k.conn, k.zegar.teraz(), wartosci)
            przed = None
        else:
            osoba_id = p.id
            przed = osoba(k, osoba_id)
            baza_osoby.zmien_osobe(k.conn, osoba_id, wartosci)
        dziennik.zapisz(k, "rdzen.osoba_zapisz", "osoba", osoba_id, przed, osoba(k, osoba_id))
    return osoba_id


def wycofaj_osobe(k: Kontekst, p: WycofajOsobe) -> None:
    przed = osoba(k, p.osoba_id)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.osoba_wycofaj")
        baza_osoby.ustaw_wycofanie(k.conn, p.osoba_id, chwila_utc(k.zegar.teraz()))
        dziennik.zapisz(k, "rdzen.osoba_wycofaj", "osoba", p.osoba_id, przed, osoba(k, p.osoba_id))


def przywroc_osobe(k: Kontekst, p: PrzywrocOsobe) -> None:
    przed = osoba(k, p.osoba_id)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.osoba_przywroc")
        baza_osoby.ustaw_wycofanie(k.conn, p.osoba_id, None)
        dziennik.zapisz(k, "rdzen.osoba_przywroc", "osoba", p.osoba_id, przed, osoba(k, p.osoba_id))


def uzupelnij_osobe(k: Kontekst, p: UzupelnijOsobe) -> None:
    """Działa w transakcji wołającego. Pola `None` zostają bez zmian."""
    przed = osoba(k, p.osoba_id)
    wartosci: dict[str, SqlWartosc] = {}
    if p.kod_zawodu is not None:
        wartosci["kod_zawodu"] = p.kod_zawodu
    if p.kod_oddzialu_nfz is not None:
        wartosci["kod_oddzialu_nfz"] = p.kod_oddzialu_nfz
    if p.obywatelstwo is not None:
        wartosci["obywatelstwo"] = p.obywatelstwo
    if p.nazwisko_rodowe is not None:
        wartosci["nazwisko_rodowe"] = p.nazwisko_rodowe
    if p.zameldowanie is not None:
        wartosci.update(_kolumny_zus("zameldowanie", p.zameldowanie))
    if p.korespondencja is not None:
        # Korespondencja nie ma kolumny gminy, więc `gmina` tego adresu się nie zapisuje.
        wartosci.update(_kolumny_zus("korespondencja", p.korespondencja))
    baza_osoby.zmien_osobe(k.conn, p.osoba_id, wartosci)
    dziennik.zapisz(k, "rdzen.uzupelnij_osobe", "osoba", p.osoba_id, przed, osoba(k, p.osoba_id))


def dane_zus_osoby(k: Kontekst, osoba_id: int) -> DaneZusOsoby:
    wiersz = baza_osoby.osoba_wiersz(k.conn, osoba_id)
    if wiersz is None:
        raise _brak_danych()
    return DaneZusOsoby(
        nazwisko_rodowe=wiersz["nazwisko_rodowe"],
        obywatelstwo=wiersz["obywatelstwo"],
        kod_zawodu=wiersz["kod_zawodu"],
        kod_oddzialu_nfz=wiersz["kod_oddzialu_nfz"],
        zameldowanie=_adres_zus(wiersz, "zameldowanie", gmina=True),
        korespondencja=_adres_zus(wiersz, "korespondencja", gmina=False),
    )


def podatnik(k: Kontekst, wspolnik_id: str | None) -> Podatnik:
    osoba_id = osoba_wspolnika(k, wspolnik_id)
    if osoba_id is None:
        wlasciciele = [o for o in osoby(k, Rola.WLASCICIEL) if not o.wycofana]
        if not wlasciciele:
            raise _brak_danych()
        osoba_id = wlasciciele[0].id
    dane = osoba(k, osoba_id)
    return Podatnik(
        imie=dane.imie,
        nazwisko=dane.nazwisko,
        data_urodzenia=dane.data_urodzenia,
        nip=dane.nip,
        pesel=dane.pesel,
    )


def osoba_wspolnika(k: Kontekst, wspolnik_id: str | None) -> int | None:
    if wspolnik_id is None:
        return None
    try:
        wiersz = baza_osoby.wspolnik_wiersz(k.conn, int(wspolnik_id))
    except ValueError:
        raise _brak_danych() from None
    if wiersz is None or wiersz["osoba_id"] is None:
        raise _brak_danych()
    return int(wiersz["osoba_id"])


def wspolnicy(k: Kontekst, dzien: date) -> tuple[WierszWspolnika, ...]:
    return tuple(_wiersz_wspolnika(w) for w in baza_osoby.wspolnicy_na_dzien(k.conn, dzien))


def okna_osoby(k: Kontekst, osoba_id: int, rok: int) -> tuple[WierszWspolnika, ...]:
    okres = Okres.rok(rok)
    return tuple(_wiersz_wspolnika(w) for w in baza_osoby.okna_osoby_zachodzace(k.conn, osoba_id, okres.od, okres.do))


def zamknij_okno_wspolnika(k: Kontekst, wspolnik_id: str, ostatni_dzien: date) -> None:
    """Ustawia tylko koniec okna. Woła ją krok z usługą zamknięcia wspólnika."""
    przed = _wspolnik_wiersz(k, wspolnik_id)
    if ostatni_dzien < date.fromisoformat(przed.od):
        raise _okno_przed_poczatkiem()
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.zamknij_okno_wspolnika")
        baza_osoby.zamknij_okno(k.conn, int(wspolnik_id), ostatni_dzien)
        dziennik.zapisz(
            k,
            "rdzen.zamknij_okno_wspolnika",
            "wspolnik",
            int(wspolnik_id),
            przed,
            _wspolnik_wiersz(k, wspolnik_id),
        )


def ustaw_wspolnikow(k: Kontekst, p: UstawWspolnikow) -> None:
    _sprawdz_sklad(k, p)
    wybrani = {udzial.osoba_id for udzial in p.wspolnicy}
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.wspolnik_zapisz")
        for wiersz in baza_osoby.wspolnicy_na_dzien(k.conn, p.od):
            if wiersz["osoba_id"] in wybrani:
                continue
            przed = _wiersz_wspolnika(wiersz)
            baza_osoby.zamknij_okno(k.conn, int(wiersz["id"]), _dzien_przed(p.od))
            dziennik.zapisz(
                k,
                "rdzen.wspolnik_zapisz",
                "wspolnik",
                int(wiersz["id"]),
                przed,
                _wspolnik_wiersz(k, str(wiersz["id"])),
            )
        for udzial in p.wspolnicy:
            _ustaw_udzial(k, p.od, udzial)


def dostepnosc_spolki_cywilnej(k: Kontekst, dzien: date) -> Dostepnosc:
    if k.firma.na_dzien(dzien).forma is Forma.SPOLKA_CYWILNA:
        return Dostepnosc(stan=Stan.LICZY, odmowa=None)
    return Dostepnosc(stan=Stan.NIE_DOTYCZY, odmowa=_tylko_spolka_cywilna().opis())


def _ustaw_udzial(k: Kontekst, od: date, udzial: UdzialWspolnika) -> None:
    dane = osoba(k, udzial.osoba_id)
    klucz: dict[str, SqlWartosc] = {"nazwa": f"{dane.imie} {dane.nazwisko}", "osoba_id": udzial.osoba_id}
    wartosci: dict[str, SqlWartosc] = {
        "udzial_licznik": udzial.licznik,
        "udzial_mianownik": udzial.mianownik,
        "forma": udzial.forma.name,
    }
    obecne = baza_osoby.okno_na_dzien(k.conn, klucz, od)
    if obecne is not None and _taki_sam(obecne, udzial, od):
        # Wspólnik bez zmian zostaje, bez nowego okna.
        return
    przed = None if obecne is None else _wiersz_wspolnika(obecne)
    wiersz_id = baza_osoby.zmien_okno(k.conn, klucz, od, wartosci, k.zegar.teraz())
    dziennik.zapisz(
        k,
        "rdzen.wspolnik_zapisz",
        "wspolnik",
        wiersz_id,
        przed,
        _wspolnik_wiersz(k, str(wiersz_id)),
    )


def _taki_sam(wiersz: sqlite3.Row, udzial: UdzialWspolnika, od: date) -> bool:
    return (
        wiersz["od"] == od.isoformat()
        and wiersz["udzial_licznik"] == udzial.licznik
        and wiersz["udzial_mianownik"] == udzial.mianownik
        and wiersz["forma"] == udzial.forma.name
    )


def _sprawdz_sklad(k: Kontekst, p: UstawWspolnikow) -> None:
    cechy = k.firma.na_dzien(p.od)
    if cechy.forma is not Forma.SPOLKA_CYWILNA:
        raise _tylko_spolka_cywilna()
    if len(p.wspolnicy) < 2:
        raise Odmowa(
            "rdzen.wspolnicy_za_malo",
            "Spółka cywilna ma co najmniej dwóch wspólników.",
            "Dodaj wspólnika albo zakończ spółkę.",
            pole="wspolnicy",
        )
    widziane: set[int] = set()
    for nr, udzial in enumerate(p.wspolnicy):
        if udzial.osoba_id in widziane:
            raise Odmowa(
                "rdzen.wspolnik_dwa_razy",
                "Ta osoba jest na liście dwa razy.",
                "Zostaw jeden wiersz.",
                pole=f"wspolnicy.{nr}.osoba_id",
            )
        widziane.add(udzial.osoba_id)
        osoba(k, udzial.osoba_id)
        if udzial.licznik <= 0 or udzial.mianownik <= 0:
            raise _udzialy_suma()
        if replace(cechy, opodatkowanie=udzial.forma) not in DOPUSZCZALNE_WSPOLNIKA:
            raise Odmowa(
                "firma.wspolnik_nieobslugiwany",
                "Program nie liczy wspólnika z takim opodatkowaniem.",
                "Zmień opodatkowanie wspólnika na jedną z obsługiwanych form.",
                pole=f"wspolnicy.{nr}.forma",
            )
    if sum((Fraction(u.licznik, u.mianownik) for u in p.wspolnicy), Fraction(0)) != 1:
        raise _udzialy_suma()
    wybrani = widziane
    for wiersz in baza_osoby.wspolnicy_na_dzien(k.conn, p.od):
        if wiersz["osoba_id"] in wybrani:
            continue
        if baza_osoby.okno_po_dniu(k.conn, int(wiersz["osoba_id"]), p.od):
            raise Odmowa(
                "baza.okno_pozniejsze",
                f"Istnieje okno zaczynające się po {p.od:%d.%m.%Y}, więc zmiany nie da się wstawić.",
                "Najpierw popraw późniejsze okno, a potem zmień wcześniejszy dzień.",
            )
        if wiersz["od"] == p.od.isoformat():
            raise _okno_przed_poczatkiem()


def _wartosci_osoby(k: Kontekst, p: ZapiszOsobe) -> dict[str, SqlWartosc]:
    imie = _tekst(p.imie)
    nazwisko = _tekst(p.nazwisko)
    if imie is None or nazwisko is None:
        raise Odmowa(
            "rdzen.pusta_wartosc",
            "Wpisz imię i nazwisko.",
            "Uzupełnij pole.",
            pole="imie" if imie is None else "nazwisko",
        )
    pesel = _tekst(p.pesel)
    nip = _tekst(p.nip)
    data_urodzenia = p.data_urodzenia
    kobieta = p.kobieta
    if p.rola is Rola.PRACOWNIK and pesel is None:
        raise Odmowa("rdzen.pesel_wymagany", "Pracownik musi mieć PESEL.", "Wpisz numer PESEL.", pole="pesel")
    if pesel is not None:
        dane = dane_z_pesel(pesel)
        if dane is None:
            raise Odmowa(
                "rdzen.pesel_bledny", "Ten PESEL jest nieprawidłowy.", "Sprawdź 11 cyfr numeru.", pole="pesel"
            )
        if data_urodzenia is not None and data_urodzenia != dane.data_urodzenia:
            raise _pesel_niezgodny("data_urodzenia")
        if kobieta is not None and kobieta != dane.kobieta:
            raise _pesel_niezgodny("kobieta")
        data_urodzenia, kobieta = dane.data_urodzenia, dane.kobieta
    else:
        if data_urodzenia is None:
            raise _osoba_bez_pesel("data_urodzenia")
        if kobieta is None:
            raise _osoba_bez_pesel("kobieta")
        if p.rola is Rola.WLASCICIEL and nip is None:
            raise _osoba_bez_pesel("nip")
    if nip is not None and not sprawdz_nip(nip):
        raise Odmowa("rdzen.nip_bledny", "Ten NIP jest nieprawidłowy.", "Sprawdź 10 cyfr numeru.", pole="nip")
    if p.rola is Rola.WLASCICIEL:
        if k.firma.na_dzien(k.zegar.dzis()).forma is not Forma.JDG:
            raise Odmowa(
                "rdzen.wlasciciel_tylko_jdg",
                "Właściciela ma tylko jednoosobowa działalność.",
                "Wybierz inną rolę.",
                pole="rola",
            )
        if baza_osoby.czynny_wlasciciel_inny(k.conn, p.id):
            raise Odmowa(
                "rdzen.wlasciciel_juz_jest",
                "Firma ma już właściciela.",
                "Popraw dane tej osoby.",
                pole="rola",
            )
    if pesel is not None and baza_osoby.pesel_zajety(k.conn, pesel, p.id):
        raise Odmowa(
            "rdzen.pesel_juz_jest",
            "Osoba z tym numerem PESEL już jest.",
            "Popraw jej dane na liście osób.",
            pole="pesel",
        )
    kraj = _kraj(p.kraj_zamieszkania, "kraj_zamieszkania")
    kraj_wydania = _kraj(p.kraj_wydania_numeru, "kraj_wydania_numeru")
    nr_zagraniczny = _tekst(p.nr_zagraniczny)
    if (nr_zagraniczny is None) != (kraj_wydania is None):
        raise Odmowa(
            "rdzen.numer_zagraniczny_kraj",
            "Numer zagraniczny i kraj wydania podaje się razem.",
            "Uzupełnij brakujące pole.",
            pole="kraj_wydania_numeru",
        )
    wartosci: dict[str, SqlWartosc] = {
        "imie": imie,
        "nazwisko": nazwisko,
        "pesel": pesel,
        "nip": nip,
        "rola": p.rola.value,
        "data_urodzenia": data_urodzenia.isoformat(),
        "kobieta": int(kobieta),
        "kod_urzedu_skarbowego": _tekst(p.kod_urzedu_skarbowego),
        "kraj_zamieszkania": kraj,
        "nr_zagraniczny": nr_zagraniczny,
        "kraj_wydania_numeru": kraj_wydania,
    }
    wartosci.update(_kolumny_adresu(p.adres))
    wartosci.update(_kolumny_zagraniczne(p.adres_zagraniczny))
    return wartosci


def _kolumny_adresu(adres: Adres) -> dict[str, SqlWartosc]:
    return {
        "adres_wojewodztwo": _tekst(adres.wojewodztwo),
        "adres_powiat": _tekst(adres.powiat),
        "adres_gmina": _tekst(adres.gmina),
        "adres_miejscowosc": _tekst(adres.miejscowosc),
        "adres_ulica": _tekst(adres.ulica),
        "adres_nr_domu": _tekst(adres.nr_domu),
        "adres_nr_lokalu": _tekst(adres.nr_lokalu),
        "adres_kod_pocztowy": _tekst(adres.kod_pocztowy),
    }


def _kolumny_zagraniczne(adres: AdresZagraniczny | None) -> dict[str, SqlWartosc]:
    if adres is None:
        return {
            "adres_zagraniczny_miejscowosc": None,
            "adres_zagraniczny_kod": None,
            "adres_zagraniczny_ulica": None,
            "adres_zagraniczny_numer": None,
        }
    return {
        "adres_zagraniczny_miejscowosc": _tekst(adres.miejscowosc),
        "adres_zagraniczny_kod": _tekst(adres.kod),
        "adres_zagraniczny_ulica": _tekst(adres.ulica),
        "adres_zagraniczny_numer": _tekst(adres.numer),
    }


def _kolumny_zus(prefiks: str, adres: AdresZus) -> dict[str, SqlWartosc]:
    kolumny: dict[str, SqlWartosc] = {
        f"{prefiks}_kod": _tekst(adres.kod),
        f"{prefiks}_miejscowosc": _tekst(adres.miejscowosc),
        f"{prefiks}_ulica": _tekst(adres.ulica),
        f"{prefiks}_dom": _tekst(adres.dom),
        f"{prefiks}_lokal": _tekst(adres.lokal),
        f"{prefiks}_telefon": _tekst(adres.telefon),
    }
    if prefiks == "zameldowanie":
        kolumny["zameldowanie_gmina"] = _tekst(adres.gmina)
    return kolumny


def _adres_zus(wiersz: sqlite3.Row, prefiks: str, *, gmina: bool) -> AdresZus | None:
    adres = AdresZus(
        kod=wiersz[f"{prefiks}_kod"],
        miejscowosc=wiersz[f"{prefiks}_miejscowosc"],
        gmina=wiersz[f"{prefiks}_gmina"] if gmina else None,
        ulica=wiersz[f"{prefiks}_ulica"],
        dom=wiersz[f"{prefiks}_dom"],
        lokal=wiersz[f"{prefiks}_lokal"],
        telefon=wiersz[f"{prefiks}_telefon"],
    )
    if all(pole is None for pole in (adres.kod, adres.miejscowosc, adres.gmina, adres.ulica, adres.dom, adres.lokal, adres.telefon)):
        return None
    return adres


def _osoba(wiersz: sqlite3.Row) -> DaneOsoby:
    if wiersz["data_urodzenia"] is None:
        raise _osoba_bez_pesel("data_urodzenia")
    if wiersz["kobieta"] is None:
        raise _osoba_bez_pesel("kobieta")
    zagraniczny = None
    if any(
        wiersz[kolumna] is not None
        for kolumna in (
            "adres_zagraniczny_miejscowosc",
            "adres_zagraniczny_kod",
            "adres_zagraniczny_ulica",
            "adres_zagraniczny_numer",
        )
    ):
        zagraniczny = AdresZagraniczny(
            miejscowosc=wiersz["adres_zagraniczny_miejscowosc"],
            kod=wiersz["adres_zagraniczny_kod"],
            ulica=wiersz["adres_zagraniczny_ulica"],
            numer=wiersz["adres_zagraniczny_numer"],
        )
    return DaneOsoby(
        id=int(wiersz["id"]),
        imie=wiersz["imie"],
        nazwisko=wiersz["nazwisko"],
        pesel=wiersz["pesel"],
        nip=wiersz["nip"],
        rola=Rola(wiersz["rola"]),
        data_urodzenia=date.fromisoformat(wiersz["data_urodzenia"]),
        kobieta=bool(wiersz["kobieta"]),
        adres=Adres(
            wojewodztwo=wiersz["adres_wojewodztwo"],
            powiat=wiersz["adres_powiat"],
            gmina=wiersz["adres_gmina"],
            miejscowosc=wiersz["adres_miejscowosc"],
            ulica=wiersz["adres_ulica"],
            nr_domu=wiersz["adres_nr_domu"],
            nr_lokalu=wiersz["adres_nr_lokalu"],
            kod_pocztowy=wiersz["adres_kod_pocztowy"],
        ),
        kod_urzedu_skarbowego=wiersz["kod_urzedu_skarbowego"],
        wycofana=wiersz["wycofano"] is not None,
        kraj_zamieszkania=wiersz["kraj_zamieszkania"],
        adres_zagraniczny=zagraniczny,
        nr_zagraniczny=wiersz["nr_zagraniczny"],
        kraj_wydania_numeru=wiersz["kraj_wydania_numeru"],
    )


def _wiersz_wspolnika(wiersz: sqlite3.Row) -> WierszWspolnika:
    return WierszWspolnika(
        id=str(wiersz["id"]),
        osoba_id=None if wiersz["osoba_id"] is None else int(wiersz["osoba_id"]),
        nazwa=wiersz["nazwa"],
        licznik=int(wiersz["udzial_licznik"]),
        mianownik=int(wiersz["udzial_mianownik"]),
        forma=Opodatkowanie[wiersz["forma"]],
        od=date.fromisoformat(wiersz["od"]),
        do=None if wiersz["do"] is None else date.fromisoformat(wiersz["do"]),
    )


def _wspolnik_wiersz(k: Kontekst, wspolnik_id: str) -> WierszWspolnika:
    try:
        wiersz = baza_osoby.wspolnik_wiersz(k.conn, int(wspolnik_id))
    except ValueError:
        raise _wspolnika_nie_ma() from None
    if wiersz is None:
        raise _wspolnika_nie_ma()
    return _wiersz_wspolnika(wiersz)


def _dzien_przed(dzien: date) -> date:
    return date.fromordinal(dzien.toordinal() - 1)


def _kraj(wartosc: str | None, pole: str) -> str | None:
    kraj = _tekst(wartosc)
    if kraj is None:
        return None
    if len(kraj) != 2 or not kraj.isascii() or not kraj.isalpha() or not kraj.isupper():
        raise Odmowa(
            "rdzen.zly_kraj",
            "Kraj to dwie litery, na przykład DE.",
            "Popraw kod kraju.",
            pole=pole,
        )
    return kraj


def _tekst(wartosc: str | None) -> str | None:
    # Puste pole to NULL, nigdy pusty napis, bo pusty napis wyglądałby jak wpisana wartość.
    if wartosc is None or not wartosc.strip():
        return None
    return wartosc.strip()


def _pesel_niezgodny(pole: str) -> Odmowa:
    return Odmowa(
        "rdzen.pesel_niezgodny",
        "Ta dana nie zgadza się z numerem PESEL.",
        "Popraw ją albo zostaw pustą.",
        pole=pole,
    )


def _osoba_bez_pesel(pole: str) -> Odmowa:
    return Odmowa(
        "rdzen.osoba_bez_pesel",
        "Bez numeru PESEL potrzebne są data urodzenia i płeć, a u właściciela także NIP.",
        "Uzupełnij wskazane pole.",
        pole=pole,
    )


def _brak_danych() -> Odmowa:
    return Odmowa(
        "rdzen.brak_danych_podatnika",
        "Brakuje danych osoby, która płaci podatek.",
        "Uzupełnij osobę i połącz ją ze wspólnikiem.",
    )


def _wspolnika_nie_ma() -> Odmowa:
    return Odmowa(
        "rdzen.wspolnika_nie_ma",
        "Nie ma wspólnika o tym numerze.",
        "Wybierz wspólnika z listy.",
        pole="wspolnik_id",
    )


def _okno_przed_poczatkiem() -> Odmowa:
    return Odmowa(
        "rdzen.okno_przed_poczatkiem",
        "Okno wspólnika nie może skończyć się przed swoim początkiem.",
        "Zmień dzień składu tak, żeby był późniejszy niż początek okna.",
        pole="od",
    )


def _udzialy_suma() -> Odmowa:
    return Odmowa(
        "rdzen.udzialy_suma",
        "Udziały nie sumują się do całości.",
        "Popraw udziały.",
        pole="wspolnicy",
    )


def _tylko_spolka_cywilna() -> Odmowa:
    return Odmowa(
        "rdzen.tylko_spolka_cywilna",
        "Ta operacja dotyczy tylko spółki cywilnej.",
        "Udziały w spółce z o.o. zmień w księdze udziałów.",
    )
