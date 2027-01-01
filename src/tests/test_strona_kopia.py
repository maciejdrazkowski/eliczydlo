"""Kopia do odczytu bez sieci: pobranie, ostatnia kopia i ochrona przed zapisem.

Transport (`operacje.zdalny_klient.wywolaj`) jest zastąpiony atrapą, która oddaje
prawdziwe typy `OdpowiedzZdalna` i `Plik`. Dane są fikcyjne.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

import eliczydlo.silnik.baza as silnik_baza
from eliczydlo.operacje.zdalny_klient import BladZdalny, OdpowiedzZdalna, ZadanieZdalne
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.pliki import Plik
from eliczydlo.strona import kopia
from eliczydlo.strona.kopia import UstawieniaKopii, ostatnia_kopia, ostatnia_kopia_firmy, pobierz_kopie

NIP = "1234563218"
SSH = "/usr/bin/ssh"
HOST = "eliczydlo-okno"
POLECENIE = "eliczydlo zdalnie"
NAZWA_PLIKU_SERWERA = f"eliczydlo-kopia-{NIP}.sqlite"
# Jedna migracja zakłada tabelę wersji schematu, tak jak pierwsza migracja programu.
MIGRACJA_0001 = (
    "CREATE TABLE schemat_migracja (numer INTEGER PRIMARY KEY, nazwa TEXT NOT NULL, "
    "sha256 TEXT NOT NULL, zastosowano TEXT NOT NULL) STRICT;\n"
    "CREATE TABLE zapis (id INTEGER PRIMARY KEY, kwota_gr INTEGER NOT NULL) STRICT;\n"
)
CZAS_MIGRACJI = datetime(2026, 12, 31, 22, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def migracje(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    katalog = tmp_path / "migracje"
    katalog.mkdir()
    (katalog / "0001_start.sql").write_text(MIGRACJA_0001, encoding="utf-8")
    monkeypatch.setattr(silnik_baza, "MIGRACJE_DIR", katalog)
    return katalog


def _config(tmp_path: Path, tresc: str | None = None) -> Path:
    sciezka = tmp_path / "config.toml"
    sciezka.write_text(tresc if tresc is not None else f'[firma]\nnip = "{NIP}"\n', encoding="utf-8")
    return sciezka


def _ustawienia(tmp_path: Path) -> UstawieniaKopii:
    return UstawieniaKopii(
        ssh=SSH,
        host=HOST,
        polecenie=POLECENIE,
        katalog=tmp_path / "kopie",
        config=_config(tmp_path),
    )


def _dobra_kopia(tmp_path: Path) -> bytes:
    sciezka = tmp_path / "zrodlo.sqlite"
    conn = otworz(sciezka)
    try:
        migruj(conn, teraz=CZAS_MIGRACJI)
        conn.execute("INSERT INTO zapis (kwota_gr) VALUES (123000)")
    finally:
        conn.close()
    return sciezka.read_bytes()


def _stara_kopia(tmp_path: Path) -> bytes:
    # Baza sprzed tabeli wersji schematu: zapis jest, schematu nie ma.
    sciezka = tmp_path / "stara.sqlite"
    with closing(sqlite3.connect(sciezka)) as conn:
        conn.execute("CREATE TABLE zapis (id INTEGER PRIMARY KEY, kwota_gr INTEGER NOT NULL) STRICT")
        conn.execute("INSERT INTO zapis (kwota_gr) VALUES (50000)")
        conn.commit()
    return sciezka.read_bytes()


def _nowsza_kopia(tmp_path: Path) -> bytes:
    # Migracja 0002 pochodzi z nowszego programu, więc ten program jej nie zna.
    sciezka = tmp_path / "nowsza.sqlite"
    conn = otworz(sciezka)
    try:
        migruj(conn, teraz=CZAS_MIGRACJI)
        conn.execute(
            "INSERT INTO schemat_migracja (numer, nazwa, sha256, zastosowano) "
            "VALUES (2, '0002_nowa.sql', 'skrot', '2026-12-31T22:00:00.000Z')"
        )
    finally:
        conn.close()
    return sciezka.read_bytes()


def _odpowiedz(bajty: bytes, nazwa: str = NAZWA_PLIKU_SERWERA) -> OdpowiedzZdalna:
    # Klient sprawdza sha256 i długość przed zwrotem, więc atrapa oddaje już zweryfikowany plik.
    plik = Plik(nazwa=nazwa, typ_mime="application/vnd.sqlite3", tresc=bajty)
    return OdpowiedzZdalna(
        stan="wykonane",
        id_polecenia="0" * 32,
        wynik=None,
        odmowa=(),
        podglad=None,
        skrot=None,
        uwagi=(),
        plik=plik,
    )


def _podmien_transport(
    monkeypatch: pytest.MonkeyPatch, serwer: Callable[[], OdpowiedzZdalna]
) -> list[tuple[tuple[str, ...], ZadanieZdalne]]:
    wywolania: list[tuple[tuple[str, ...], ZadanieZdalne]] = []

    def atrapa(polecenie_ssh: tuple[str, ...], zadanie: ZadanieZdalne) -> OdpowiedzZdalna:
        wywolania.append((polecenie_ssh, zadanie))
        return serwer()

    monkeypatch.setattr(kopia, "wywolaj", atrapa)
    return wywolania


def _serwer_pada() -> OdpowiedzZdalna:
    raise BladZdalny("Brak odpowiedzi. Wyjście błędów: zerwane połączenie")


def _pobierz_dobra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[bytes, Path]:
    bajty = _dobra_kopia(tmp_path)
    _podmien_transport(monkeypatch, lambda: _odpowiedz(bajty))
    stan = pobierz_kopie(_ustawienia(tmp_path))
    return bajty, stan.plik


def test_pobranie_wola_ssh_z_hostem_i_poleceniem_zdalnym(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bajty = _dobra_kopia(tmp_path)
    wywolania = _podmien_transport(monkeypatch, lambda: _odpowiedz(bajty))

    pobierz_kopie(_ustawienia(tmp_path))

    assert len(wywolania) == 1
    polecenie_ssh, zadanie = wywolania[0]
    assert polecenie_ssh == (SSH, HOST, "eliczydlo", "zdalnie")
    assert zadanie.operacja == "rdzen.kopia"
    assert zadanie.dane == "{}"
    assert zadanie.pliki == ()
    assert zadanie.potwierdzam is None
    assert zadanie.przepisz is None
    assert re.fullmatch(r"[0-9a-f]{32}", zadanie.id_polecenia)


def test_kazde_pobranie_ma_nowy_identyfikator_polecenia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bajty = _dobra_kopia(tmp_path)
    wywolania = _podmien_transport(monkeypatch, lambda: _odpowiedz(bajty))
    u = _ustawienia(tmp_path)

    pobierz_kopie(u)
    pobierz_kopie(u)

    assert wywolania[0][1].id_polecenia != wywolania[1][1].id_polecenia


def test_pobrana_kopia_jest_zapisana_i_oddawana_przez_ostatnia_kopia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bajty = _dobra_kopia(tmp_path)
    _podmien_transport(monkeypatch, lambda: _odpowiedz(bajty))
    u = _ustawienia(tmp_path)

    stan = pobierz_kopie(u)
    ostatnia = ostatnia_kopia(u.katalog, NIP)

    assert stan.plik.read_bytes() == bajty
    assert stan.sha256 == hashlib.sha256(bajty).hexdigest()
    assert stan.rozmiar == len(bajty)
    assert ostatnia is not None
    assert (ostatnia.plik, ostatnia.sha256, ostatnia.rozmiar) == (stan.plik, stan.sha256, stan.rozmiar)


def test_nip_firmy_bierze_sie_z_configu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Serwer nazywa kopię NIP-em swojej firmy. Kopia z innym NIP-em nie może trafić na dysk.
    bajty = _dobra_kopia(tmp_path)
    _podmien_transport(monkeypatch, lambda: _odpowiedz(bajty, nazwa="eliczydlo-kopia-9999999999.sqlite"))
    u = _ustawienia(tmp_path)

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "strona.kopia_nieudana"
    assert ostatnia_kopia(u.katalog, NIP) is None


def test_config_bez_nip_daje_odmowe_bez_wywolania_serwera(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bajty = _dobra_kopia(tmp_path)
    wywolania = _podmien_transport(monkeypatch, lambda: _odpowiedz(bajty))
    u = UstawieniaKopii(
        ssh=SSH,
        host=HOST,
        polecenie=POLECENIE,
        katalog=tmp_path / "kopie",
        config=_config(tmp_path, tresc='[firma]\nnazwa = "Firma"\n'),
    )

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "strona.config_bez_firmy"
    assert wywolania == []


def test_odmowa_serwera_przechodzi_do_uzytkownika(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opis = OpisOdmowy(
        kod="rdzen.kopia_nieudana",
        komunikat="Serwer nie może zrobić kopii.",
        co_dalej="Sprawdź miejsce na dysku serwera.",
        pole=None,
        przepisy=(),
    )
    odpowiedz = OdpowiedzZdalna(
        stan="odmowa",
        id_polecenia="0" * 32,
        wynik=None,
        odmowa=(opis,),
        podglad=None,
        skrot=None,
        uwagi=(),
        plik=None,
    )
    _podmien_transport(monkeypatch, lambda: odpowiedz)

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(_ustawienia(tmp_path))

    assert blad.value.kod == "rdzen.kopia_nieudana"
    assert blad.value.komunikat == "Serwer nie może zrobić kopii."


def test_zapis_na_kopii_jest_zablokowany(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)

    with closing(otworz(plik, tylko_odczyt=True)) as conn:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO zapis (kwota_gr) VALUES (1)")


def test_suma_pliku_kopii_nie_zmienia_sie_przy_odczycie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    przed = hashlib.sha256(bajty).hexdigest()

    ostatnia = ostatnia_kopia(plik.parent, NIP)
    assert ostatnia is not None
    with closing(otworz(ostatnia.plik, tylko_odczyt=True)) as conn:
        conn.execute("SELECT kwota_gr FROM zapis").fetchall()

    assert hashlib.sha256(plik.read_bytes()).hexdigest() == przed


def test_przerwane_pobranie_zostawia_poprzednia_kopie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    u = _ustawienia(tmp_path)
    metadane_przed = (u.katalog / "kopia.json").read_bytes()
    _podmien_transport(monkeypatch, _serwer_pada)

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "strona.kopia_nieudana"
    assert plik.read_bytes() == bajty
    assert (u.katalog / "kopia.json").read_bytes() == metadane_przed
    assert not (u.katalog / "kopia.sqlite.robocza").exists()


def test_obciety_plik_z_transportu_nie_zastepuje_poprzedniej(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    u = _ustawienia(tmp_path)

    def przerwane() -> OdpowiedzZdalna:
        # Klient odrzuca połowę pliku, zanim cokolwiek trafi do katalogu kopii.
        raise BladZdalny("Odpowiedź przerwana w połowie pliku „kopia.sqlite”.")

    _podmien_transport(monkeypatch, przerwane)

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "strona.kopia_nieudana"
    assert plik.read_bytes() == bajty


def test_kopia_firmy_b_nie_kasuje_kopii_firmy_a(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    u_a = _ustawienia(tmp_path)
    config_b = tmp_path / "firma-b" / "config.toml"
    config_b.parent.mkdir()
    config_b.write_text('[firma]\nnip = "1122004005"\n', encoding="utf-8")
    u_b = UstawieniaKopii(ssh=SSH, host=HOST, polecenie=POLECENIE, katalog=u_a.katalog, config=config_b)
    _podmien_transport(monkeypatch, _serwer_pada)

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u_b)

    assert blad.value.kod == "strona.kopia_nieudana"
    assert plik.read_bytes() == bajty
    assert ostatnia_kopia(u_a.katalog, NIP) is not None
    assert ostatnia_kopia_firmy(u_b) is None


def test_kopia_bez_nip_w_metadanych_nie_jest_oddawana(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    metadane = plik.parent / "kopia.json"
    dane = json.loads(metadane.read_text(encoding="utf-8"))
    del dane["nip"]
    metadane.write_text(json.dumps(dane), encoding="utf-8")

    assert ostatnia_kopia(plik.parent, NIP) is None


def test_kopia_cudzego_nip_nie_jest_oddawana(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)

    assert ostatnia_kopia(plik.parent, "1122004005") is None


def test_brak_kopii_daje_brak_a_nie_pusta_kopie(tmp_path: Path) -> None:
    assert ostatnia_kopia(tmp_path / "kopie", NIP) is None


def test_brak_kopii_i_brak_serwera_daje_odmowe_z_komunikatem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    u = _ustawienia(tmp_path)
    _podmien_transport(monkeypatch, _serwer_pada)

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "strona.kopia_nieudana"
    assert blad.value.komunikat
    assert blad.value.co_dalej
    assert ostatnia_kopia(u.katalog, NIP) is None


def test_kopia_starego_ukladu_daje_odmowe_i_nie_zastepuje_dobrej(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    u = _ustawienia(tmp_path)
    stara = _stara_kopia(tmp_path)
    _podmien_transport(monkeypatch, lambda: _odpowiedz(stara))

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "strona.kopia_innego_schematu"
    assert "aktualizac" in blad.value.co_dalej
    assert plik.read_bytes() == bajty
    assert not (u.katalog / "kopia.sqlite.robocza").exists()


def test_kopia_z_innej_wersji_programu_daje_odmowe_i_nie_zastepuje_dobrej(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    u = _ustawienia(tmp_path)
    nowsza = _nowsza_kopia(tmp_path)
    _podmien_transport(monkeypatch, lambda: _odpowiedz(nowsza))

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "strona.kopia_innego_schematu"
    assert "Zainstaluj" in blad.value.co_dalej
    assert plik.read_bytes() == bajty


def test_uszkodzona_kopia_nie_zastepuje_dobrej(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    u = _ustawienia(tmp_path)
    smieci = b"to nie jest baza SQLite" * 100
    _podmien_transport(monkeypatch, lambda: _odpowiedz(smieci))

    with pytest.raises(Odmowa) as blad:
        pobierz_kopie(u)

    assert blad.value.kod == "baza.kopia_uszkodzona"
    assert plik.read_bytes() == bajty
    assert not (u.katalog / "kopia.sqlite.robocza").exists()


def test_kopia_zmieniona_na_dysku_nie_jest_oddawana(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _bajty, plik = _pobierz_dobra(tmp_path, monkeypatch)
    plik.write_bytes(b"ktos podmienil plik")

    assert ostatnia_kopia(plik.parent, NIP) is None
