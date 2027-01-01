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

    assert wywolania == [["rdzen", "kopia-zrob", "--config", str(config), "--raz-dziennie", "TAK", "--json"]]


def test_start_nieudana_kopia_tylko_ostrzega(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def nieudana(_argv: list[str]) -> int:
        print(
            '{"stan": "odmowa", "odmowa": [{"kod": "rdzen.kopia_nieudana", '
            '"komunikat": "Kopia nie powstała: brak miejsca.", "co_dalej": "Sprawdź wolne miejsce."}]}'
        )
        return 1

    monkeypatch.setattr(wejscie_cli, "_nowy", nieudana)
    config = _konfiguracja(tmp_path)

    # Start nie przerywa: firma ma dalej działać, a wynik operacji nie idzie na stdout.
    wejscie_cli._kopia_dzienna_przy_starcie(config)

    wyjscie = capsys.readouterr()
    assert wyjscie.out == ""
    # Komunikat niesie przyczynę z odmowy i katalog kopii z configu.
    assert wyjscie.err == (
        "Kopia nowych ksiąg się nie udała: Kopia nie powstała: brak miejsca. "
        f"Katalog kopii: {tmp_path / 'kopie-ksiag'}. "
        "Polecenie wykonuje się dalej, a kopia powstanie przy następnym starcie.\n"
    )


def test_start_nieudana_kopia_z_zla_wartoscia_configu_pokazuje_odmowe_o_katalogu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Zła nazwa katalogu w configu nie może zgubić komunikatu: zamiast katalogu wypisujemy odmowę o configu.
    monkeypatch.setattr(wejscie_cli, "_nowy", lambda _argv: 1)
    config = _konfiguracja(tmp_path, 'zrzuty_katalog_lokalny = ""\n')

    wejscie_cli._kopia_dzienna_przy_starcie(config)

    wyjscie = capsys.readouterr()
    assert wyjscie.out == ""
    assert "Kopia nowych ksiąg się nie udała: operacja nie zwróciła wyniku." in wyjscie.err
    assert f"Katalog kopii: W {config.name} [backup] zrzuty_katalog_lokalny nie jest nazwą katalogu" in wyjscie.err


def test_aktualizacja_kopiuje_do_kopii_ksiag_przed_migracja(tmp_path: Path) -> None:
    config = _konfiguracja(tmp_path)
    _nowa(tmp_path)
    # Bez polecenia nie ma śladu do zapisania, a baza_aktualizuj czyta tylko config, zegar i id_polecenia.
    k = SimpleNamespace(config=config, zegar=Zegar(staly=PORANEK), id_polecenia=None)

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
    k = SimpleNamespace(config=config, zegar=Zegar(staly=PORANEK), id_polecenia=None)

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
    # Kopia bierze prawa ze starej bazy, więc jej plik musi istnieć, tak jak przy przełączeniu.
    stara = tmp_path / "eliczydlo.db"
    stara.touch()

    ostrzezenia = _pierwsza_kopia(nowa, stara, config, Zegar(staly=PORANEK))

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
    k = SimpleNamespace(config=config, zegar=Zegar(staly=PORANEK), id_polecenia=None)

    with pytest.raises(Odmowa) as blad:
        usluga.baza_aktualizuj(k, AktualizujBaze())

    assert blad.value.kod == "rdzen.kopia_nieudana"
    conn = otworz(nowa, tylko_odczyt=True)
    try:
        assert oczekujace_migracje(conn) != ()
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("blad", "fragment"),
    [
        (PermissionError(13, "Odmowa dostępu", "/x/kopie"), "brak praw do zapisu w katalogu kopii"),
        (FileExistsError(17, "File exists", "/x/kopie"), "w miejscu katalogu kopii jest plik"),
        (NotADirectoryError(20, "Not a directory", "/x/kopie"), "w miejscu katalogu kopii jest plik"),
        (OSError(28, "No space left on device"), "na dysku zabrakło miejsca"),
    ],
)
def test_powod_kopii_mowi_co_poprawic_bez_surowego_errno(blad: OSError, fragment: str) -> None:
    # Użytkownik dostaje przyczynę po polsku; surowy tekst błędu systemu (errno, ścieżka) nie trafia do komunikatu
    powod = usluga._powod_kopii(blad)
    assert fragment in powod
    assert "Errno" not in powod
    assert "/x/kopie" not in powod


def test_powod_kopii_dla_innego_bledu_nie_pokazuje_surowego_tekstu() -> None:
    powod = usluga._powod_kopii(OSError(5, "Input/output error", "/x/kopie"))
    assert powod == "nie udało się zapisać kopii, szczegóły są w logu programu"
    assert "Input/output" not in powod


def test_powod_kopii_bierze_komunikat_odmowy() -> None:
    assert usluga._powod_kopii(Odmowa(kod="rdzen.x", komunikat="Zły wybór.", co_dalej="Popraw.")) == "Zły wybór"
