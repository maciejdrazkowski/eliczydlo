"""Usługa listy kopii: pliki z katalogu łączone z wpisami, cele wysyłki i powody blokady."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from eliczydlo.moduly.rdzen.baza import ostatnia_kopia
from eliczydlo.moduly.rdzen.baza_kopie import wysylki_celow, zrzuty_udane
from eliczydlo.moduly.rdzen.dane import RodzajKopii, WpisKopii
from eliczydlo.moduly.rdzen.dane_kopie import PokazKopie, StanKopii, WierszKopii
from eliczydlo.moduly.rdzen.usluga import cele_kopii
from eliczydlo.silnik.baza import kopia as pliki_kopii
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa

_BRAK_CELU = "W config.toml nie ma celu wysyłki."
_BRAK_NA_DYSKU = "Tej kopii nie ma już na dysku."
_BRAK_WPISU = "Ta kopia nie ma wpisu w księgach."
_WYSLANA = "Ta kopia jest już wysłana."


def kopie(k: Kontekst, p: PokazKopie) -> StanKopii:
    """Kopie z katalogu firmy połączone z wpisami. Nie czyta treści plików i nie używa portu.

    Plik bez wpisu dostaje ujemny numer i uwagę. Udany zrzut bez pliku zostaje na liście z `na_dysku` równym `False`.
    """
    powod_wysylki, cele = _cele_do_wysylki(k.config)
    wyslano = _wyslano_do(k)
    wpisy = {wpis.nazwa_pliku: wpis for wpis in zrzuty_udane(k.conn) if wpis.nazwa_pliku is not None}
    wiersze: list[WierszKopii] = []
    uwagi: list[str] = []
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
                )
            )
    for wpis in wpisy.values():
        wiersze.append(_wpis_bez_pliku(wpis, wyslano, powod_wysylki, cele))
    odtworzenie = ostatnia_kopia(k, RodzajKopii.ODTWORZENIE)
    return StanKopii(
        wiersze=tuple(sorted(wiersze, key=lambda wiersz: wiersz.nazwa)),
        uwagi=tuple(uwagi),
        ostatnie_odtworzenie=None if odtworzenie is None else odtworzenie.wykonano,
        powod_blokady_wysylki=powod_wysylki,
    )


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
    wpis: WpisKopii, wyslano: dict[str, tuple[str, ...]], powod_wysylki: str, cele: tuple[str, ...]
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
) -> WierszKopii:
    return WierszKopii(
        id=id_,
        nazwa=nazwa,
        wykonano=wykonano,
        rozmiar=rozmiar,
        na_dysku=na_dysku,
        wyslano=", ".join(wyslano),
        powod_blokady=_powod_blokady(
            powod_wysylki, na_dysku=na_dysku, ma_wpis=ma_wpis, wyslano=wyslano, cele=cele
        ),
    )


def _powod_blokady(
    powod_wysylki: str, *, na_dysku: bool, ma_wpis: bool, wyslano: tuple[str, ...], cele: tuple[str, ...]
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
    return ""
