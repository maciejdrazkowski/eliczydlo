"""CLI PIT-8AR płatnika: `place pit8ar wpisz` i `place pit8ar zapisz`, oraz odmowa PIT-8C.

Test od strony właściciela: polecenie przez `main(argv)`, skutek w wierszu bazy, w komunikacie
na wyjściu albo w pliku. Kwoty liczone w `test_pit8ar_xml.py`; tu tylko wiring wiersza poleceń.
Data systemowa nie wchodzi do testu: zbudowanie za rok bieżący byłoby zależne od zegara, więc
odmowę przed końcem roku sprawdza sam CLI, a wpis idzie do bazy, nie do pliku.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import eliczydlo.__main__ as cli_modul
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_pit8ar_xml import _pola
from tests.test_place_lista import PESEL_ZLECENIUSZ, _lista, _stopa, _umowa


class _DzisiajPoKoncuRoku2025(date):
    @classmethod
    def today(cls) -> date:
        return date(2026, 1, 15)


_TERMINOWO = ",".join(f"{m:02d}:tak" for m in range(1, 13))


def _config_spolka(katalog: Path) -> Path:
    (katalog / "dane").mkdir(exist_ok=True)
    plik = katalog / "config.toml"
    plik.write_text(
        "[firma]\n"
        'nazwa = "Testowa Spółka"\n'
        f'nip = "{NIP_TESTOWY}"\n'
        'forma_prawna = "sp_zoo"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n',
        encoding="utf-8",
        newline="\n",
    )
    conn = db.polacz(katalog / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    return plik


def _wpisy_zapisu_pit8ar(katalog: Path) -> list[dict]:
    """Wpisy `pit8ar_zapisany` z dziennika, każdy jako słownik z `dane_po`."""
    conn = db.polacz(katalog / "dane" / "k.db")
    try:
        wiersze = conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'pit8ar_zapisany' ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    return [json.loads(w[0]) for w in wiersze]


def test_cli_wpisz_zapisuje_kwote_w_bazie(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(
        [
            "--config", str(plik), "place", "pit8ar", "wpisz",
            "--rok", "2025", "--wiersz", "17", "--miesiac", "3", "--kwota", "126,32",
        ]
    )

    assert kod == 0
    assert "Wpisano przychód PIT-8AR za 2025 r.: wiersz 17, miesiąc 3, 126,32 zł." in capsys.readouterr().out
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        assert uslugi_place.przychody_pit8ar(conn, 2025) == {(17, 3): Decimal("126.32")}
    finally:
        conn.close()


def test_cli_pokaz_wypisuje_wpisane_kwoty(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        uslugi_place.wpisz_przychod_pit8ar(
            conn,
            kontekst=kontekst_testowy(reason="zasiew CLI PIT-8AR"),
            rok=2025,
            wiersz=17,
            miesiac=3,
            kwota=Decimal("126.32"),
        )
    finally:
        conn.close()

    kod = main(["--config", str(plik), "place", "pit8ar", "pokaz", "--rok", "2025"])

    assert kod == 0
    assert "wiersz 17, miesiąc 3: 126,32 zł" in capsys.readouterr().out


def test_cli_usun_kasuje_reczny_wpis_i_odmawia_bez_wpisu(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)
    assert main(
        [
            "--config", str(plik), "place", "pit8ar", "wpisz",
            "--rok", "2025", "--wiersz", "17", "--miesiac", "3", "--kwota", "126,32",
        ]
    ) == 0
    capsys.readouterr()

    kod = main(["--config", str(plik), "place", "pit8ar", "usun", "--rok", "2025", "--wiersz", "17", "--miesiac", "3"])

    assert kod == 0
    assert "Usunięto ręczny wpis PIT-8AR za 2025 r.: wiersz 17, miesiąc 3." in capsys.readouterr().out
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        assert uslugi_place.przychody_pit8ar(conn, 2025) == {}
    finally:
        conn.close()

    kod = main(["--config", str(plik), "place", "pit8ar", "usun", "--rok", "2025", "--wiersz", "17", "--miesiac", "3"])

    assert kod == 1
    assert "ODMOWA: Nie ma ręcznego wpisu wiersza 17" in capsys.readouterr().out


def test_cli_wpisz_odmawia_wiersz_bez_stawki(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(
        [
            "--config", str(plik), "place", "pit8ar", "wpisz",
            "--rok", "2025", "--wiersz", "1", "--miesiac", "3", "--kwota", "100",
        ]
    )

    assert kod == 1
    assert "ODMOWA" in capsys.readouterr().out
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        assert uslugi_place.przychody_pit8ar(conn, 2025) == {}
    finally:
        conn.close()


def test_cli_zapisz_odmawia_przed_koncem_roku(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        uslugi_place.wpisz_przychod_pit8ar(
            conn,
            kontekst=kontekst_testowy(reason="zasiew CLI PIT-8AR"),
            rok=2100,
            wiersz=14,
            miesiac=3,
            kwota=Decimal("100"),
        )
    finally:
        conn.close()

    kod = main(["--config", str(plik), "place", "pit8ar", "zapisz", "--rok", "2100"])

    assert kod == 1
    assert "nie skończył" in capsys.readouterr().out
    assert not (tmp_path / "biezace" / "2100").exists()
    assert _wpisy_zapisu_pit8ar(tmp_path) == []


class _DzisiajZaRokPodatkowy(date):
    @classmethod
    def today(cls) -> date:
        return date(2027, 1, 15)


def _zatwierdzona_lista_zlecenia(plik: Path) -> None:
    """Zlecenie 200 zł wypłacone 20.11.2026 na zatwierdzonej liście z ryczałtem: źródło wiersza 6."""
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(plik.parent / "dane" / "k.db")
    try:
        kontekst = kontekst_testowy(reason="zasiew CLI PIT-8AR")
        _stopa(cfg, conn, kontekst)
        umowa_id = _umowa(
            cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", naleznosc_umowy_tekst="200,00",
        )
        lista_id = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-11-20", numer="11/2026")
        uslugi_place.dodaj_pozycje_listy_plac(
            cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
            brutto_tekst="200,00", godziny_tekst="4",
        )
        uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)
    finally:
        conn.close()


def test_cli_wpisz_wiersz_6_odmawia_przy_zatwierdzonej_liscie_z_ryczaltem(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)
    _zatwierdzona_lista_zlecenia(plik)

    kod = main(
        [
            "--config", str(plik), "place", "pit8ar", "wpisz",
            "--rok", "2026", "--wiersz", "6", "--miesiac", "11", "--kwota", "24",
        ]
    )

    assert kod == 1
    assert "zatwierdzona lista płac z ryczałtem" in capsys.readouterr().out
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        assert uslugi_place.przychody_pit8ar(conn, 2026) == {}
    finally:
        conn.close()


def test_cli_wpisz_wiersz_6_bez_listy_przechodzi(tmp_path: Path, capsys) -> None:
    plik = _config_spolka(tmp_path)

    kod = main(
        [
            "--config", str(plik), "place", "pit8ar", "wpisz",
            "--rok", "2025", "--wiersz", "6", "--miesiac", "3", "--kwota", "100",
        ]
    )

    assert kod == 0
    assert "wiersz 6, miesiąc 3, 100 zł." in capsys.readouterr().out


def test_cli_zbuduj_wydruk_pokazuje_wiersz_6_z_listy(tmp_path: Path, capsys, monkeypatch) -> None:
    plik = _config_spolka(tmp_path)
    _zatwierdzona_lista_zlecenia(plik)
    monkeypatch.setattr(polecenia, "date", _DzisiajZaRokPodatkowy)
    wynik = tmp_path / "pit8ar-2026.xml"

    kod = main(
        ["--config", str(plik), "place", "pit8ar", "zbuduj", "--rok", "2026", "--plik", str(wynik), "--terminowo", _TERMINOWO]
    )

    assert kod == 0
    wyjscie = capsys.readouterr().out
    assert "wiersz 6" in wyjscie
    assert "razem: podatek 24.00 zł" in wyjscie
    assert wynik.read_bytes().startswith(b"<?xml")


def test_cli_pit8_nie_przyjmuje_pit8ar(tmp_path: Path) -> None:
    # PIT-8AR ma własne polecenia `place pit8ar`; `place pit8` obsługuje już tylko PIT-8C.
    plik = _config_spolka(tmp_path)

    with pytest.raises(SystemExit) as blad:
        main(["--config", str(plik), "place", "pit8", "--rodzaj", "8AR", "--rok", "2025"])

    assert blad.value.code == 2


def test_cli_pit8ar_po_odnotowaniu_zlozenia_zmieniona_kwota_odmawia(tmp_path: Path, capsys, monkeypatch) -> None:
    # Złożenie PIT-8AR za 2025 odnotowane ze skrótem pierwszego pliku. Druga kwota w tym roku zmienia wydruk, więc
    # program nie zapisuje drugiego zeznania pierwotnego i nie rusza złożonego pliku.
    plik = _config_spolka(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        uslugi_place.wpisz_przychod_pit8ar(
            conn,
            kontekst=kontekst_testowy(reason="zasiew CLI PIT-8AR"),
            rok=2025,
            wiersz=17,
            miesiac=3,
            kwota=Decimal("126.32"),
        )
    finally:
        conn.close()
    monkeypatch.setattr(cli_modul, "date", _DzisiajPoKoncuRoku2025)
    argumenty = ["--config", str(plik), "place", "pit8ar", "zapisz", "--rok", "2025", "--terminowo", "03:tak"]
    assert main(argumenty) == 0
    capsys.readouterr()
    pierwszy = sorted((tmp_path / "biezace" / "2025" / "pit8ar").glob("*-PIT-8AR_2025.xml"))
    assert len(pierwszy) == 1
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        uslugi_zlozenia.odnotuj(
            conn,
            kontekst=kontekst_testowy(reason="odnotowanie złożenia PIT-8AR"),
            kanal="inny",
            rodzaj="PIT-8AR",
            zlozono="2026-01-15 10:00",
            zrodlo="recznie",
            okres="2025",
            plik_zlozony=pierwszy[0],
        )
        uslugi_place.wpisz_przychod_pit8ar(
            conn,
            kontekst=kontekst_testowy(reason="zmiana po złożeniu PIT-8AR"),
            rok=2025,
            wiersz=17,
            miesiac=4,
            kwota=Decimal("50"),
        )
    finally:
        conn.close()

    # Za kwiecień nie ma zapisanej wpłaty, więc drugi zapis podaje też jego terminowość.
    drugi = [*argumenty[:-1], "03:tak,04:tak"]
    assert main(drugi) == 1
    assert "ma odnotowane złożenie" in capsys.readouterr().out
    assert [p.name for p in sorted((tmp_path / "biezace" / "2025" / "pit8ar").glob("*-PIT-8AR_2025.xml"))] == [
        pierwszy[0].name
    ]


def test_cli_zapisz_po_koncu_roku_zapisuje_plik_z_wierszem_17(tmp_path: Path, capsys, monkeypatch) -> None:
    # Wiersz 17, marzec, 126,32 zł: 19 % to 24,0008 zł, po zaokrągleniu do złotego 24 zł (art. 63 § 1 OP).
    # Wynagrodzenie płatnika to 0,3 % z 24 zł, czyli 0,072 zł, a to zaokrągla się do 0 zł.
    # Do przekazania: 24 zł.
    plik = _config_spolka(tmp_path)
    conn = db.polacz(tmp_path / "dane" / "k.db")
    try:
        uslugi_place.wpisz_przychod_pit8ar(
            conn,
            kontekst=kontekst_testowy(reason="zasiew CLI PIT-8AR"),
            rok=2025,
            wiersz=17,
            miesiac=3,
            kwota=Decimal("126.32"),
        )
    finally:
        conn.close()
    monkeypatch.setattr(cli_modul, "date", _DzisiajPoKoncuRoku2025)

    kod = main(["--config", str(plik), "place", "pit8ar", "zapisz", "--rok", "2025", "--terminowo", "03:tak"])

    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie
    assert "razem: podatek 24.00 zł, wynagrodzenie płatnika 0 zł, do przekazania 24.00 zł" in wyjscie
    pliki = sorted((tmp_path / "biezace" / "2025" / "pit8ar").glob("*-PIT-8AR_2025.xml"))
    assert len(pliki) == 1
    xml = pliki[0].read_bytes()
    assert pliki[0].name == f"{hashlib.sha256(xml).hexdigest()[:12]}-PIT-8AR_2025.xml"
    wynik = WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / "PIT-8AR(14)_v1-0E_schemat.xsd").waliduj(xml)
    assert wynik.ok, wynik.bledy
    assert _pola(xml)[204] == "24"  # wiersz 17, marzec
    assert _pola(xml)[456] == "24.00"  # do przekazania, marzec
    # Dowód zapisu: wpis w dzienniku niesie rok, ścieżkę względną do katalogu głównego i SHA-256 bajtów.
    assert _wpisy_zapisu_pit8ar(tmp_path) == [
        {
            "rok": 2025,
            "sciezka": f"biezace/2025/pit8ar/{pliki[0].name}",
            "sha256": hashlib.sha256(xml).hexdigest(),
        }
    ]
