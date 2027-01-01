"""Kopia nowych ksiąg: start wywołuje `rdzen kopia-zrob --raz-dziennie`, kopia przed migracją czyta katalog z configu.

Kopia przed migracją działa na prawdziwych plikach w katalogu tymczasowym. Gdy kopia się nie uda, migracja nie rusza.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo import wejscie_cli
from eliczydlo.moduly.rdzen import usluga
from eliczydlo.moduly.rdzen.dane import AktualizujBaze
from eliczydlo.przeniesienie.przelaczenie import _pierwsza_kopia
from eliczydlo.silnik.baza import oczekujace_migracje, otworz
from eliczydlo.silnik.baza.kopia import KATALOG_KOPII, kopie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import WARSZAWA, Zegar

PORANEK = datetime(2027, 1, 1, 9, 0, tzinfo=WARSZAWA)


def _nowa(katalog: Path) -> Path:
    # Pusty plik bez migracji: wszystkie migracje są oczekujące.
    plik = katalog / "eliczydlo.ksiegi.sqlite"
    otworz(plik).close()
    return plik


def _konfiguracja(katalog: Path, wiersz_kopii: str = "") -> Path:
    config = katalog / "config.toml"
    config.write_text(
        f'[sciezki]\nbaza_danych = "eliczydlo.db"\n\n[backup]\n{wiersz_kopii}',
        encoding="utf-8",
    )
    return config


def test_start_wola_kopie_zrob_raz_dziennie_z_configu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Dzienna kopia idzie operacją `rdzen kopia-zrob`, więc dostaje wpis i liczy się jako dzisiejsza.
    wywolania: list[list[str]] = []
    monkeypatch.setattr(wejscie_cli, "_nowy", lambda argv: wywolania.append(argv) or 0)
    config = _konfiguracja(tmp_path)

    wejscie_cli._kopia_dzienna_przy_starcie(config)

    assert wywolania == [["rdzen", "kopia-zrob", "--config", str(config), "--raz-dziennie", "TAK"]]


def test_start_nieudana_kopia_tylko_ostrzega(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def nieudana(_argv: list[str]) -> int:
        print("Kopia nie powstała: brak miejsca.")
        return 1

    monkeypatch.setattr(wejscie_cli, "_nowy", nieudana)

    # Start nie przerywa: firma ma dalej działać, a wynik operacji nie idzie na stdout.
    wejscie_cli._kopia_dzienna_przy_starcie(_konfiguracja(tmp_path))

    wyjscie = capsys.readouterr()
    assert wyjscie.out == ""
    assert wyjscie.err == "Kopia nowych ksiąg się nie udała. Kopia powstanie przy następnym starcie.\n"
    # Tekst odmowy operacji zawiera szczegóły bazy, więc nie trafia na ekran.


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


def test_aktualizacja_kopiuje_do_katalogu_wskazanego_w_configu(tmp_path: Path) -> None:
    config = _konfiguracja(tmp_path, 'zrzuty_katalog_lokalny = "archiwum"\n')
    _nowa(tmp_path)
    k = SimpleNamespace(config=config, zegar=Zegar(staly=PORANEK))

    usluga.baza_aktualizuj(k, AktualizujBaze())

    assert len(kopie(tmp_path / "archiwum")) == 1
    assert kopie(tmp_path / KATALOG_KOPII) == ()


def test_pierwsza_kopia_po_przelaczeniu_idzie_do_katalogu_z_configu(tmp_path: Path) -> None:
    # Przeniesiona firma ma w configu katalog zrzutów starego programu. Pierwsza kopia idzie tam, gdzie kolejne,
    # a stary zrzut w tym katalogu zostaje nietknięty.
    zrzuty = tmp_path / "zrzuty"
    zrzuty.mkdir()
    stary = zrzuty / "eliczydlo-1122004005-20261230T100000Z.db"
    stary.write_bytes(b"zrzut starego programu")
    config = tmp_path / "config.toml"
    config.write_text(
        '[sciezki]\nbaza_danych = "eliczydlo.db"\n\n[backup]\nzrzuty_katalog_lokalny = "zrzuty"\n',
        encoding="utf-8",
    )
    nowa = _nowa(tmp_path)

    ostrzezenia = _pierwsza_kopia(nowa, config, Zegar(staly=PORANEK))

    assert ostrzezenia == ()
    (kopia,) = kopie(zrzuty)
    assert kopia.nazwa.startswith("ksiegi-kopia-")
    assert stary.read_bytes() == b"zrzut starego programu"
    assert kopie(tmp_path / KATALOG_KOPII) == ()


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
