"""Usługa listy kopii: pliki z katalogu łączone z wpisami, cele wysyłki i powody blokady."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo.moduly.rdzen.baza import ostatnia_kopia, wpis_kopii
from eliczydlo.moduly.rdzen.baza_kopie import (
    ostatnie_pliki_przerwane,
    wysylki_celow,
    zamiary_bez_wyniku,
    zrzuty_udane,
)
from eliczydlo.moduly.rdzen.dane import RodzajKopii, WpisKopii, WynikWysylkiKopii, WyslijKopie
from eliczydlo.moduly.rdzen.dane_kopie import PokazKopie, StanKopii, WierszKopii
from eliczydlo.moduly.rdzen.dane_wysylka_plikow import PodgladWysylki, WynikWysylkiPlikow, WyslijKopiePotwierdzona
from eliczydlo.moduly.rdzen.usluga import _sprawdz_cele, _wybierz_kopie, cele_kopii, nazwa_pliku_kopii
from eliczydlo.moduly.rdzen.usluga_wysylka_plikow import (
    OPERACJA_WYNIKU_PLIKOW,
    OPERACJA_ZAMIARU_PLIKOW,
    katalogi_do_wyslania,
    nazwy_celow,
    odczytaj_wynik_plikow,
    odmowa_plikow_bez_wyniku,
    wyslij_kopie_i_pliki,
)
from eliczydlo.silnik import dziennik, potwierdzenie
from eliczydlo.silnik.baza import kopia as pliki_kopii
from eliczydlo.silnik.kodek import z_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy

_BRAK_CELU = "W config.toml nie ma celu wysyłki."
_BRAK_NA_DYSKU = "Tej kopii nie ma już na dysku."
_BRAK_WPISU = "Ta kopia nie ma wpisu w księgach."
_WYSLANA = "Ta kopia jest już wysłana."
_PRZERWANA = "Poprzednia wysyłka tej kopii została przerwana, więc nie wiadomo, czy doszła do celów. Wyślij nową kopię."
# Nazwy zapisów usługi wysyłki w dzienniku. Odczyt wyniku po numerze polecenia czyta je właśnie stąd.
_OPERACJA_WYNIKU_BAZY = "rdzen.kopia_wyslij_wynik"
_OPERACJA_SKASOWANIA = "rdzen.kopia_skasuj_wynik"
# Wysyłka plików nie ma wiersza kopii, więc jej przerwanie idzie uwagą listy, a nie powodem wiersza.
_PLIKI_PRZERWANE = (
    "Ostatnia wysyłka plików została przerwana, więc nie wiadomo, które katalogi doszły do celów. Wyślij pliki ponownie."
)


@dataclass(frozen=True, slots=True)
class _WynikBazy:
    # Ten sam kształt co zapis wyniku w `usluga.py`, bo z niego czytamy po dzienniku.
    udane: bool
    cele: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _WynikSkasowania:
    skasowane: tuple[str, ...]
    uwagi: tuple[str, ...]


def kopie(k: Kontekst, p: PokazKopie) -> StanKopii:
    """Kopie z katalogu firmy połączone z wpisami. Nie czyta treści plików i nie używa portu.

    Plik bez wpisu dostaje ujemny numer i uwagę. Udany zrzut bez pliku zostaje na liście z `na_dysku` równym `False`.
    """
    powod_wysylki, cele = _cele_do_wysylki(k.config)
    wyslano = _wyslano_do(k)
    przerwane = zamiary_bez_wyniku(k.conn)
    wpisy = {wpis.nazwa_pliku: wpis for wpis in zrzuty_udane(k.conn) if wpis.nazwa_pliku is not None}
    wiersze: list[WierszKopii] = []
    uwagi: list[str] = []
    if cele:
        uwagi.append(_zdanie_obejmuje(k.config, cele))
    if ostatnie_pliki_przerwane(k.conn, OPERACJA_ZAMIARU_PLIKOW, OPERACJA_WYNIKU_PLIKOW):
        uwagi.append(_PLIKI_PRZERWANE)
    bez_wpisu = 0
    for plik in pliki_kopii.kopie(pliki_kopii.katalog_kopii_firmy(k.config)):
        wpis = wpisy.pop(plik.nazwa, None)
        if wpis is None:
            bez_wpisu += 1
            uwagi.append(f"Kopia {plik.nazwa} nie ma wpisu w księgach.")
            wiersze.append(
                _wiersz(
                    id_=-bez_wpisu,
                    nazwa=plik.nazwa,
                    wykonano=plik.utworzono,
                    rozmiar=plik.plik.stat().st_size,
                    na_dysku=True,
                    ma_wpis=False,
                    wyslano=wyslano.get(plik.nazwa, ()),
                    powod_wysylki=powod_wysylki,
                    cele=cele,
                    przerwana=False,
                )
            )
        else:
            wiersze.append(
                _wiersz(
                    id_=wpis.id,
                    nazwa=plik.nazwa,
                    wykonano=wpis.wykonano,
                    rozmiar=wpis.rozmiar,
                    na_dysku=True,
                    ma_wpis=True,
                    wyslano=wyslano.get(plik.nazwa, ()),
                    powod_wysylki=powod_wysylki,
                    cele=cele,
                    przerwana=wpis.id in przerwane,
                )
            )
    for wpis in wpisy.values():
        wiersze.append(_wpis_bez_pliku(wpis, wyslano, powod_wysylki, cele, przerwane))
    odtworzenie = ostatnia_kopia(k, RodzajKopii.ODTWORZENIE)
    return StanKopii(
        wiersze=tuple(sorted(wiersze, key=lambda wiersz: wiersz.nazwa)),
        uwagi=tuple(uwagi),
        ostatnie_odtworzenie=None if odtworzenie is None else odtworzenie.wykonano,
        powod_blokady_wysylki=powod_wysylki,
    )


def podglad_wyslij_kopie(k: Kontekst, p: WyslijKopiePotwierdzona) -> PodgladWysylki:
    """Podgląd nowej albo wskazanej kopii bez portu. Odmowy celu i wskazanej kopii przychodzą przed wysyłką."""
    cele = cele_kopii(k.config)
    _sprawdz_cele(cele)
    wybrana = _wybierz_kopie(k, WyslijKopie(kopia_id=p.kopia_id), pliki_kopii.katalog_kopii_firmy(k.config))
    skutki: list[str] = []
    if wybrana is None:
        skutki.append("Zostanie zrobiona nowa kopia bazy.")
    skutki.append(f"Baza zostanie wysłana do: {nazwy_celow(cele)}.")
    katalogi = ""
    if p.kopia_id is None:
        # Błąd katalogów przy nowej kopii nie zatrzymuje podglądu. Użytkownik dowiaduje się o nim tutaj.
        try:
            katalogi = ", ".join(nazwa for nazwa, _ in katalogi_do_wyslania(k.config))
        except Odmowa as blad:
            skutki.append(f"Plików nie da się wysłać: {blad.komunikat}")
        else:
            skutki.append(f"Pliki z katalogów {katalogi} pójdą do: {nazwy_celow(cele)}.")
    skutki.append("Kopie lokalne spoza okna zachowania zostaną skasowane.")
    return PodgladWysylki(
        skutki=tuple(skutki),
        kopia="nowa kopia" if wybrana is None else nazwa_pliku_kopii(wybrana),
        sha256="" if wybrana is None else (wybrana.sha256 or ""),
        cele=nazwy_celow(cele),
        katalogi=katalogi,
    )


def wyslij_kopie_potwierdzona(k: Kontekst, p: WyslijKopiePotwierdzona) -> WynikWysylkiKopii:
    """Wysyłka z potwierdzeniem. Zamiar sprawdza, czy użytkownik widział ten sam podgląd, zanim powstanie kopia."""
    return wyslij_kopie_i_pliki(
        k,
        WyslijKopie(kopia_id=p.kopia_id),
        przy_zamiarze=lambda: potwierdzenie.sprawdz(k, podglad_wyslij_kopie(k, p)),
    )


def odczytaj_wynik_kopii(k: Kontekst, id_polecenia: str) -> WynikWysylkiKopii | None:
    """Wynik wysyłki kopii po numerze polecenia: baza z dziennika, kasowanie i pliki z ich własnych wpisów.

    `None`, gdy usługa nie zapisała wyniku bazy. Nieudana baza to odmowa, tak jak przy pierwszym przebiegu.
    """
    wpisy = dziennik.wpisy_polecenia(k.conn, id_polecenia)
    bazy = [wpis for wpis in wpisy if wpis.operacja == _OPERACJA_WYNIKU_BAZY]
    if not bazy:
        return None
    wpis_bazy = bazy[-1]
    if wpis_bazy.po_json is None:
        raise ValueError("Wynik wysyłki bazy bez zapisu to błąd programu.")
    wynik_bazy = z_json(_WynikBazy, wpis_bazy.po_json)
    nazwa = nazwa_pliku_kopii(wpis_kopii(k.conn, wpis_bazy.wiersz_id))
    if not wynik_bazy.udane:
        raise Odmowa(
            kod="rdzen.wysylka_nieudana",
            komunikat=f"Kopia {nazwa} nie dotarła do wszystkich celów: {wpis_bazy.powod or 'nieznany błąd'}.",
            co_dalej="Kopia lokalna zostaje. Sprawdź połączenie z celem i ponów wysyłkę.",
        )
    skasowane: list[str] = []
    uwagi: list[str] = []
    for wpis in wpisy:
        if wpis.operacja == _OPERACJA_SKASOWANIA and wpis.po_json is not None:
            zapis = z_json(_WynikSkasowania, wpis.po_json)
            skasowane.extend(zapis.skasowane)
            uwagi.extend(zapis.uwagi)
    pliki: WynikWysylkiPlikow | None = None
    pliki_odmowa: OpisOdmowy | None = None
    try:
        pliki = odczytaj_wynik_plikow(k, id_polecenia)
    except Odmowa as blad:
        pliki_odmowa = blad.opis()
    if pliki is None and pliki_odmowa is None:
        # Baza wysłana, a pliki bez wyniku, więc wysyłka kopii nie może wyjść jako wykonana
        pliki_odmowa = odmowa_plikow_bez_wyniku(k, id_polecenia)
    return WynikWysylkiKopii(
        nazwa=nazwa,
        cele=wynik_bazy.cele,
        skasowane=tuple(skasowane),
        uwagi=tuple(uwagi),
        pliki=pliki,
        pliki_odmowa=pliki_odmowa,
    )


def _zdanie_obejmuje(config: Path, cele: tuple[str, ...]) -> str:
    """Uwaga listy o tym, co wysyłka obejmie. Błąd katalogów zostaje tu tekstem, lista kopii się nie chowa."""
    try:
        katalogi = ", ".join(nazwa for nazwa, _ in katalogi_do_wyslania(config))
    except Odmowa as blad:
        return blad.komunikat
    return f"Wysyłka obejmie bazę i katalogi: {katalogi}. Cel: {', '.join(cele)}."


def wysylka_kopii_wymagana(k: Kontekst) -> bool:
    """Czy w configu jest co najmniej jeden aktywny cel wysyłki."""
    return bool(cele_kopii(k.config))


def _cele_do_wysylki(config: Path) -> tuple[str, tuple[str, ...]]:
    """Powód blokady wysyłki i nazwy aktywnych celów. Brak celu albo odmowa daje niepusty powód."""
    try:
        cele = cele_kopii(config)
    except Odmowa as blad:
        return blad.komunikat, ()
    if not cele:
        return _BRAK_CELU, ()
    return "", tuple(cel.nazwa for cel in cele)


def _wyslano_do(k: Kontekst) -> dict[str, tuple[str, ...]]:
    """Cele, do których doszła każda kopia, w kolejności pierwszej wysyłki. Liczy się także nieudana próba."""
    wynik: dict[str, list[str]] = {}
    for nazwa, po_json in wysylki_celow(k.conn):
        if nazwa is None or po_json is None:
            raise ValueError("Próba wysyłki bez nazwy pliku albo wyniku to błąd programu.")
        cele = wynik.setdefault(nazwa, [])
        for cel in _cele_z_wyniku(po_json):
            if cel not in cele:
                cele.append(cel)
    return {nazwa: tuple(cele) for nazwa, cele in wynik.items()}


def _cele_z_wyniku(po_json: str) -> tuple[str, ...]:
    dane: object = json.loads(po_json)
    cele: object = dane.get("cele") if isinstance(dane, dict) else None
    if not isinstance(cele, list):
        raise ValueError("Wynik wysyłki bez listy celów to błąd programu.")
    nazwy: list[str] = []
    for cel in cele:
        if not isinstance(cel, str):
            raise ValueError("Cel w wyniku wysyłki nie jest tekstem.")
        nazwy.append(cel)
    return tuple(nazwy)


def _wpis_bez_pliku(
    wpis: WpisKopii,
    wyslano: dict[str, tuple[str, ...]],
    powod_wysylki: str,
    cele: tuple[str, ...],
    przerwane: frozenset[int],
) -> WierszKopii:
    nazwa = wpis.nazwa_pliku
    if nazwa is None:
        raise ValueError("Udany zrzut bez nazwy pliku to błąd programu.")
    return _wiersz(
        id_=wpis.id,
        nazwa=nazwa,
        wykonano=wpis.wykonano,
        rozmiar=wpis.rozmiar,
        na_dysku=False,
        ma_wpis=True,
        wyslano=wyslano.get(nazwa, ()),
        powod_wysylki=powod_wysylki,
        cele=cele,
        przerwana=wpis.id in przerwane,
    )


def _wiersz(
    *,
    id_: int,
    nazwa: str,
    wykonano: datetime,
    rozmiar: int | None,
    na_dysku: bool,
    ma_wpis: bool,
    wyslano: tuple[str, ...],
    powod_wysylki: str,
    cele: tuple[str, ...],
    przerwana: bool,
) -> WierszKopii:
    return WierszKopii(
        id=id_,
        nazwa=nazwa,
        wykonano=wykonano,
        rozmiar=rozmiar,
        na_dysku=na_dysku,
        wyslano=", ".join(wyslano),
        powod_blokady=_powod_blokady(
            powod_wysylki, na_dysku=na_dysku, ma_wpis=ma_wpis, wyslano=wyslano, cele=cele, przerwana=przerwana
        ),
    )


def _powod_blokady(
    powod_wysylki: str,
    *,
    na_dysku: bool,
    ma_wpis: bool,
    wyslano: tuple[str, ...],
    cele: tuple[str, ...],
    przerwana: bool,
) -> str:
    # Kolejność jak w opisie listy: najpierw config, potem plik, potem wpis, na końcu wysłanie do wszystkich celów.
    if powod_wysylki:
        return powod_wysylki
    if not na_dysku:
        return _BRAK_NA_DYSKU
    if not ma_wpis:
        return _BRAK_WPISU
    if all(cel in wyslano for cel in cele):
        return _WYSLANA
    # Przerwana próba zostawia zamiar bez wyniku. Nie wiadomo, czy któryś cel ją dostał, więc nie wolno udawać kopii do wysłania.
    if przerwana:
        return _PRZERWANA
    return ""
