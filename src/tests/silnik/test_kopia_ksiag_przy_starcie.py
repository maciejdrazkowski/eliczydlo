"""Kopia nowych ksiąg: raz dziennie przy starcie i przed migracją istniejącego pliku.

Obie drogi działają na prawdziwych plikach w katalogu tymczasowym. Gdy kopia się nie uda, migracja nie rusza.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo import wejscie_cli
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import AktualizujBaze
from eliczydlo.silnik.baza import oczekujace_migracje, otworz
from eliczydlo.silnik.baza.kopia import KATALOG_KOPII, kopia_dzienna, kopie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar

PORANEK = datetime(2027, 1, 1, 9, 0, tzinfo=WARSZAWA)


def _nowa(katalog: Path) -> Path:
    # Pusty plik bez migracji: wszystkie migracje są oczekujące.
    plik = katalog / "eliczydlo.ksiegi.sqlite"
    otworz(plik).close()
    return plik


def _konfiguracja(katalog: Path) -> Path:
    config = katalog / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    return config


def test_kopia_dzienna_robi_jedna_kopie_na_dzien(tmp_path: Path) -> None:
    nowa = _nowa(tmp_path)
    katalog = tmp_path / KATALOG_KOPII

    pierwsza = kopia_dzienna(nowa, katalog, Zegar(staly=PORANEK))
    drugi_raz = kopia_dzienna(nowa, katalog, Zegar(staly=PORANEK + timedelta(hours=9)))

    assert pierwsza is not None and pierwsza.is_file()
    assert drugi_raz is None
    assert len(kopie(katalog)) == 1


def test_kopia_dzienna_nowego_dnia_robi_kolejna(tmp_path: Path) -> None:
    nowa = _nowa(tmp_path)
    katalog = tmp_path / KATALOG_KOPII
    kopia_dzienna(nowa, katalog, Zegar(staly=PORANEK))

    nastepna = kopia_dzienna(nowa, katalog, Zegar(staly=PORANEK + timedelta(days=1)))

    assert nastepna is not None
    assert len(kopie(katalog)) == 2


def test_start_przy_stanie_nowa_robi_kopie_dzienna(tmp_path: Path) -> None:
    # Start wybiera program wg stanu firmy. Przy `NOWA` kopia idzie do `kopie-ksiag` obok pliku firmy.
    stara = tmp_path / "eliczydlo.db"
    _nowa(tmp_path)

    wejscie_cli._kopia_dzienna_przy_starcie(stara)
    wejscie_cli._kopia_dzienna_przy_starcie(stara)

    assert len(kopie(tmp_path / KATALOG_KOPII)) == 1


def test_aktualizacja_kopiuje_do_kopii_ksiag_przed_migracja(tmp_path: Path) -> None:
    config = _konfiguracja(tmp_path)
    _nowa(tmp_path)
    k = SimpleNamespace(config=config, zegar=Zegar(staly=PORANEK))

    wynik = usluga.baza_aktualizuj(k, AktualizujBaze())

    assert wynik.migracje
    assert len(kopie(tmp_path / KATALOG_KOPII)) == 1
    conn = otworz(tmp_path / "eliczydlo.ksiegi.sqlite", tylko_odczyt=True)
    try:
        assert oczekujace_migracje(conn) == ()
    finally:
        conn.close()


def test_aktualizacja_bez_kopii_nie_rusza_migracji(tmp_path: Path) -> None:
    config = _konfiguracja(tmp_path)
    nowa = _nowa(tmp_path)
    # Kopii nie da się zapisać, bo pod jej nazwą leży plik, a nie katalog.
    (tmp_path / KATALOG_KOPII).write_text("to nie katalog", encoding="utf-8")
    k = SimpleNamespace(config=config, zegar=Zegar(staly=PORANEK))

    with pytest.raises(Odmowa) as blad:
        usluga.baza_aktualizuj(k, AktualizujBaze())

    assert blad.value.kod == "rdzen.kopia_nieudana"
    conn = otworz(nowa, tylko_odczyt=True)
    try:
        assert oczekujace_migracje(conn) != ()
    finally:
        conn.close()
