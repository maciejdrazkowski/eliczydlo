"""Kontekst do testów silnika: baza z migracjami, zegar stały, firma fikcyjna i przepisy testowe."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.porty import atrapy_portow
from tests.silnik.przepisy_testowe import PrzepisyTestowe

ZEGAR_TESTOWY = Zegar(datetime(2026, 12, 31, 22, 30, tzinfo=UTC))
ID_POLECENIA_TESTOWY = "0123456789abcdef0123456789abcdef"


def baza_testowa(sciezka: Path) -> sqlite3.Connection:
    """Nowa baza w katalogu testu, z migracjami programu."""
    conn = otworz(sciezka)
    migruj(conn, teraz=ZEGAR_TESTOWY.teraz())
    return conn


def firma_testowa() -> Firma:
    cechy = Cechy(
        forma=Forma.JDG,
        ksiega=Ksiega.KPIR,
        opodatkowanie=Opodatkowanie.SKALA,
        vat=StatusVat.ZWOLNIONY,
    )
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )


def kontekst_testowy(
    conn: sqlite3.Connection,
    *,
    id_polecenia: str | None = ID_POLECENIA_TESTOWY,
    osoba: str = "Osoba testowa",
    potwierdzony_podglad: str | None = None,
) -> Kontekst:
    return Kontekst(
        conn=conn,
        zegar=ZEGAR_TESTOWY,
        przepisy=PrzepisyTestowe(),
        firma=firma_testowa(),
        wykonawca=Wykonawca(osoba=osoba, wejscie=Wejscie.CLI),
        porty=atrapy_portow(),
        config=Path("firma-testowa.toml"),
        katalog_plikow=Path("pliki-firmy-testowej"),
        zrodla_zobowiazan=(),
        zrodla_terminow=(),
        zrodla_spraw=(),
        id_polecenia=id_polecenia,
        potwierdzony_podglad=potwierdzony_podglad,
    )
