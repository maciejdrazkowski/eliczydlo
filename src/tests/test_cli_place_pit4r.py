"""CLI PIT-4R płatnika: `place pit4r zapisz` i `place pit4r odnotuj`.

Test od strony właściciela: polecenie przez `main(argv)`, skutek w pliku w `biezace/<rok>/pit4r/`
(nazwa z SHA-256 treści, XML przechodzi XSD) albo w wierszu rejestru złożeń `zlozenie`. Listy płac
zasiewa `_rok_2026` z testów usługi, więc liczba 291 zł jest ta sama, która tam liczy się ręcznie.

Data systemowa jest podstawiona w module CLI, tak jak w teście strony. Rok 2026 kończy się 31 grudnia
2026, więc 9 grudnia CLI ma odmówić, a 15 stycznia 2027 zapisać plik.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

import eliczydlo.__main__ as cli_modul
from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import pit4r
from tests.conftest import kontekst_testowy
from tests.test_cli_place_pit8ar import _config_spolka
from tests.test_place_pit4r import _pola, _rok_2026


class _DzisiajPoKoncuRoku(date):
    @classmethod
    def today(cls) -> date:
        return date(2027, 1, 15)


class _DzisiajPrzedKoncemRoku(date):
    @classmethod
    def today(cls) -> date:
        return date(2026, 12, 9)


def _zasiej_2026(katalog: Path) -> None:
    conn = db.polacz(katalog / "dane" / "k.db")
    try:
        _rok_2026(katalog, conn, kontekst_testowy(reason="zasiew CLI PIT-4R"), z_zleceniem=False)
    finally:
        conn.close()


def _pliki_pit4r(katalog: Path) -> list[Path]:
    return sorted((katalog / "biezace" / "2026" / "pit4r").glob("*-PIT-4R_2026.xml"))


def _wpisy_zapisu_pit4r(katalog: Path) -> list[dict]:
    """Wpisy `pit4r_zapisany` z dziennika, każdy jako słownik z `dane_po`."""
    conn = db.polacz(katalog / "dane" / "k.db")
    try:
        wiersze = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'pit4r_zapisany' ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    return [json.loads(w[0]) for w in wiersze]


def test_cli_zapisz_pit4r_po_koncu_roku_zapisuje_plik_ktory_przechodzi_xsd(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    plik = _config_spolka(tmp_path)
    _zasiej_2026(tmp_path)
    monkeypatch.setattr(cli_modul, "date", _DzisiajPoKoncuRoku)

    kod = main(["--config", str(plik), "place", "pit4r", "zapisz", "--rok", "2026"])

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "PIT-4R za 2026 r." in wyjscie
    pliki = _pliki_pit4r(tmp_path)
    assert len(pliki) == 1
    xml = pliki[0].read_bytes()
    assert pliki[0].name == f"{hashlib.sha256(xml).hexdigest()[:12]}-PIT-4R_2026.xml"
    wynik = WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / pit4r.PLIK_XSD).waliduj(xml)
    assert wynik.ok, wynik.bledy
    # Pracownik 6000 zł z PIT-2: zaliczka 291 zł w grudniowej liście (wiersz 1 formularza, P_33).
    assert _pola(xml)["P_33"] == "291"
    # Dowód zapisu: wpis w dzienniku niesie rok, ścieżkę względną do katalogu głównego i SHA-256 bajtów.
    assert _wpisy_zapisu_pit4r(tmp_path) == [
        {
            "rok": 2026,
            "sciezka": f"biezace/2026/pit4r/{pliki[0].name}",
            "sha256": hashlib.sha256(xml).hexdigest(),
        }
    ]


def test_cli_zapisz_pit4r_przed_koncem_roku_odmawia_bez_pliku(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    plik = _config_spolka(tmp_path)
    _zasiej_2026(tmp_path)
    monkeypatch.setattr(cli_modul, "date", _DzisiajPrzedKoncemRoku)

    kod = main(["--config", str(plik), "place", "pit4r", "zapisz", "--rok", "2026"])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "ODMOWA" in wyjscie
    assert "się nie skończył" in wyjscie
    assert not (tmp_path / "biezace" / "2026").exists()
    assert _wpisy_zapisu_pit4r(tmp_path) == []


def test_cli_zapisz_pit4r_bez_wpisu_dziennika_nie_zostawia_pliku(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    # Plik powstaje przed wpisem; gdy wpis nie wejdzie, plik tego zapisu ma zniknąć, bo bajt bez śladu
    # w dzienniku jest sprzeczny z zasadą dowodu.
    plik = _config_spolka(tmp_path)
    _zasiej_2026(tmp_path)
    monkeypatch.setattr(cli_modul, "date", _DzisiajPoKoncuRoku)

    def wpis_pada(*args, **kwargs):
        raise RuntimeError("dziennik niedostępny")

    monkeypatch.setattr(core_dziennik, "zapisz", wpis_pada)
    with pytest.raises(RuntimeError, match="dziennik niedostępny"):
        main(["--config", str(plik), "place", "pit4r", "zapisz", "--rok", "2026"])

    assert _pliki_pit4r(tmp_path) == []


def test_cli_odnotuj_pit4r_zapisuje_wiersz_zlozenia_ze_skrotem_pliku(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    plik = _config_spolka(tmp_path)
    _zasiej_2026(tmp_path)
    monkeypatch.setattr(cli_modul, "date", _DzisiajPoKoncuRoku)
    assert main(["--config", str(plik), "place", "pit4r", "zapisz", "--rok", "2026"]) == 0
    zapisany = _pliki_pit4r(tmp_path)[0]
    capsys.readouterr()

    kod = main(
        [
            "--config", str(plik), "place", "pit4r", "odnotuj",
            "--rok", "2026", "--plik", str(zapisany), "--zlozono", "2027-01-20 10:15",
        ]
    )

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "Odnotowano złożenie PIT-4R za 2026 r." in wyjscie
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        wiersze = conn.execute("SELECT kanal, rodzaj, okres, zrodlo, sha256_pliku FROM zlozenie").fetchall()
    finally:
        conn.close()
    skrot = hashlib.sha256(zapisany.read_bytes()).hexdigest()
    assert [tuple(w) for w in wiersze] == [("inny", "PIT-4R", "2026", "recznie", skrot)]


def test_cli_zbuduj_pit4r_do_nieistniejacego_katalogu_podaje_sciezke(
    tmp_path: Path, capsys, monkeypatch
) -> None:
    """Zapis `--plik` do katalogu, którego nie ma, to zdanie „BŁĄD:” z nazwą pliku i kod 1.
    Przed poprawką `FileNotFoundError` przechodził przez `main()` i test padał na wyjątku."""
    plik = _config_spolka(tmp_path)
    _zasiej_2026(tmp_path)
    # `zbuduj` czyta dzisiejszą datę w `klienci.polecenia` (tam woła usługę), a nie w `__main__`,
    # więc zegar podstawiamy w tym module; inaczej odmowa „rok się nie skończył” zasłania zapis.
    monkeypatch.setattr("eliczydlo.klienci.polecenia.date", _DzisiajPoKoncuRoku)
    cel = tmp_path / "nieistniejacy" / "pit4r.xml"

    kod = main(["--config", str(plik), "place", "pit4r", "zbuduj", "--rok", "2026", "--plik", str(cel)])

    wyjscie = capsys.readouterr().out
    assert kod == 1, wyjscie
    assert "BŁĄD:" in wyjscie
    assert "pit4r.xml" in wyjscie
