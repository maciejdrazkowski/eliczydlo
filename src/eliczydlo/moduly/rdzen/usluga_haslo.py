"""Usługa zapisu haseł: hasło idzie do portfela systemowego albo zamienia się na wpis DPAPI do `secrets.toml`.

Źródło bierze się tylko z `[sekrety] zrodlo` w configu komputera. Jawnego hasła nie zapisuje się w bazie ani w dzienniku.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from eliczydlo.moduly.rdzen.baza_wysylki import nip_podmiotu
from eliczydlo.moduly.rdzen.dane_haslo import NAZWY_W_MAGAZYNIE, WynikHasla, ZapiszHaslo
from eliczydlo.sekrety import SECRET_SERVICE, SYSTEMD_CREDENTIALS, ZRODLA, dpapi, secret_service
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

# Podmiot ma jeden wiersz o numerze 1, więc dziennik wskazuje na niego.
TABELA_PODMIOTU = "podmiot"
WIERSZ_PODMIOTU = 1


def zapisz_haslo(k: Kontekst, p: ZapiszHaslo) -> WynikHasla:
    zrodlo = _zrodlo(k.config)
    if zrodlo == SYSTEMD_CREDENTIALS:
        # Poświadczeń systemd nie zapisuje program, więc odmowa przychodzi przed sprawdzeniem pola hasła.
        raise Odmowa(
            kod="rdzen.haslo_serwer",
            komunikat="Na serwerze hasła zapisuje administrator.",
            co_dalej="Użyj `systemd-creds encrypt` według instrukcji instalacji.",
        )
    if not p.haslo:
        raise Odmowa(
            kod="rdzen.haslo_puste",
            komunikat="Hasło jest puste.",
            co_dalej="Wpisz hasło.",
            pole="haslo",
        )
    nip = nip_podmiotu(k.conn)
    nazwa = NAZWY_W_MAGAZYNIE[p.rodzaj]
    with transakcja(k.conn):
        # Portfel zapisuje się przed dziennikiem, więc błąd portfela nie zostawia wpisu, że hasło jest zapisane.
        if zrodlo == SECRET_SERVICE:
            secret_service.zapisz(nip, nazwa, p.haslo)
            wynik = WynikHasla(
                zapisano=True,
                wpis="",
                co_dalej="Program odczyta je z portfela, gdy będzie potrzebne.",
            )
        else:
            wpis = f'{nazwa}_dpapi = "{dpapi.zaszyfruj(p.haslo)}"'
            wynik = WynikHasla(
                zapisano=False,
                wpis=wpis,
                co_dalej="Wklej wpis do secrets.toml. Program tego pliku sam nie zapisuje.",
            )
        dziennik.zapisz(k, "rdzen.haslo_zapisz", TABELA_PODMIOTU, WIERSZ_PODMIOTU, None, p.rodzaj.name)
    return wynik


def _zrodlo(config: Path) -> str:
    with config.open("rb") as plik:
        dane: dict[str, object] = tomllib.load(plik)
    sekcja = dane.get("sekrety")
    zrodlo = sekcja.get("zrodlo") if isinstance(sekcja, dict) else None
    if not isinstance(zrodlo, str) or zrodlo not in ZRODLA:
        raise Odmowa(
            kod="sekrety.zrodlo_nieznane",
            komunikat=f"W config.toml brakuje poprawnego [sekrety] zrodlo. Dozwolone: {', '.join(ZRODLA)}.",
            co_dalej="Ustaw [sekrety] zrodlo w config.toml na jedno z dozwolonych źródeł.",
        )
    return zrodlo
