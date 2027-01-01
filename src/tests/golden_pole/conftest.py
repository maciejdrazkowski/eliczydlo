"""Fikstury golden z pola: świeża baza i config firmy kowalski.example.

Dane są przykładowe: NIP, nazwa i data rozpoczęcia działalności pochodzą ze śledzonego
`config.toml`; dane podatnika i urzędu wpisuje ten plik sam, bo przykładowy config zostawia je puste. Sekcje środowiskowe (ścieżki, sekrety, KSeF) wskazują
katalog tymczasowy testu, więc żaden golden nie czyta i nie pisze poza
nim.

Każdy test buduje własną bazę i własny config: wynik nie zależy od
kolejności plików ani od tego, co zostawił inny test.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE as XSD_DIR
from tests.stare_fikstury import oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.golden_pole.przypadki_pola import (
    DATA_ROZPOCZECIA,
    NAZWA_FIRMY,
    NIP_FIRMY,
)


def _tresc_configu(tmp: Path) -> str:
    """Config firmy kowalski.example z sekcjami środowiskowymi pod katalog
    tymczasowy. Kod urzędu 0202: trafia do `Naglowek/KodUrzedu` deklaracji JPK."""
    return f"""
[baza]
migracja_przy_starcie = true

[harmonogram]
system = "schtasks"

[firma]
nazwa = "{NAZWA_FIRMY}"
nip = "{NIP_FIRMY}"
forma_prawna = "jdg"

[podatnik]
imie = "Jan"
nazwisko = "Kowalski"
data_urodzenia = "1990-01-01"
email = "jan@kowalski.example"

[dzialalnosc]
data_rozpoczecia = {DATA_ROZPOCZECIA}

[podatki]
nip_pracodawcow = []

[sciezki]
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"
xsd = "{XSD_DIR.as_posix()}"

[sekrety]
zrodlo = "dpapi"
katalog = "{(tmp / "sekrety").as_posix()}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[jpk]
kod_urzedu_skarbowego = "0202"
"""


@pytest.fixture
def cfg_pole(tmp_path: Path) -> core_config.Konfiguracja:
    """Config firmy kowalski.example, zapisany w katalogu tymczasowym testu."""
    plik = tmp_path / "config.toml"
    plik.write_text(_tresc_configu(tmp_path), encoding="utf-8", newline="\n")
    return core_config.wczytaj(sciezka_config=plik)


@pytest.fixture
def baza(tmp_path: Path) -> Generator[sqlite3.Connection, None, None]:
    """Świeżo zmigrowana baza z zapisanym podmiotem, profilem podatkowym
    (liniowy, jak firma na produkcji) i okresem ubezpieczenia właściciela z
    kodem 05 10: warstwa usług odmawia pracy na bazie bez podmiotu, zaliczka
    i składka odmawiają bez profilu i bez potwierdzonego zbiegu tytułów. Księga
    jest pusta: stan firmy przed pierwszym zapisem, który każdy test buduje
    sam."""
    conn = db.polacz(tmp_path / "eliczydlo.db")
    db.migruj(conn)
    oznacz_podmiot(conn, nip=NIP_FIRMY, nazwa=NAZWA_FIRMY)
    # Firma jest niezarejestrowana do 31.08.2026 i czynnym podatnikiem VAT od 1.09.2026 (scenariusze
    # września i października). Bez wiersza czynnego JPK_V7M za wrzesień odmawia w bramce `uslugi.jpk`.
    oznacz_profil_vat(
        conn,
        status_vat="niezarejestrowany",
        obowiazuje_do=date(2026, 8, 31),
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
    )
    oznacz_profil_vat(
        conn,
        status_vat="czynny",
        obowiazuje_od=date(2026, 9, 1),
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
    )
    zasiej_zbieg_tytulow(conn)
    yield conn
    conn.close()
