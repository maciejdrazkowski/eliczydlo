"""`backup pliki`: kopia `20_BIEZACE` i
`dane/eksport` do celu crypt z weryfikacją `rclone cryptcheck`.

Testy bez sieci podstawiają `subprocess.run` fałszywym rclone i sprawdzają
KOLEJNOŚĆ wywołań oraz wiersz w `dziennik_zdarzen`. Prawdziwy rclone
dostaje jeden test z markerem `rclone_test` (poza domyślnym biegiem, patrz
`tests/POMINIETE.md`)."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import BackupError
from eliczydlo.core import backup as core_backup
from eliczydlo.core import db
from tests.conftest import NIP_TESTOWY, oznacz_podmiot


def _config(katalog: Path, *, szyfrowanie: str = "true", biezace: bool = True) -> None:
    (katalog / "config.toml").write_text(
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        + ('biezace = "20_BIEZACE"\n' if biezace else "")
        + '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n'
        "[backup]\n"
        'zrzuty_katalog_lokalny = "dane/backup"\n'
        'rclone_exe = "rclone-falszywy-na-testy"\n'
        'rclone_remote_crypt = "gdrive-crypt"\n'
        "[[backup.cele]]\n"
        'nazwa = "google-drive"\ntyp = "cloud"\nsciezka = "gdrive-crypt:"\n'
        f"szyfrowanie_wymagane = {szyfrowanie}\naktywny = true\n",
        encoding="utf-8",
        newline="\n",
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    # Baza najpierw: `db.zapewnij_baze_nie_zniknela` odmawia otwarcia,
    # gdy są ślady pracy (eksporty, dokumenty), a pliku bazy nie ma.
    (tmp_path / "dane").mkdir()
    conn = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    (tmp_path / "dane" / "eksport").mkdir(parents=True)
    (tmp_path / "dane" / "eksport" / "kpir-2026.csv").write_bytes(b"lp\n")
    (tmp_path / "20_BIEZACE" / "2026" / "koszty").mkdir(parents=True)
    (tmp_path / "20_BIEZACE" / "2026" / "koszty" / "a.xml").write_bytes(b"<a/>")
    (tmp_path / "20_BIEZACE" / "2026" / "skan.pdf").write_bytes(b"%PDF")
    _config(tmp_path)
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _dziennik(repo: Path, operacja: str) -> list[sqlite3.Row]:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id", (operacja,)
        ).fetchall()
    finally:
        conn.close()


def _falszywe_rclone(wywolania: list[list[str]], *, kod_check: int = 0):
    def uruchom(argumenty, **kwargs):
        assert argumenty[0] == "rclone-falszywy-na-testy", argumenty
        wywolania.append(list(argumenty))
        if argumenty[1] == "listremotes":
            return subprocess.CompletedProcess(argumenty, 0, stdout="gdrive-crypt: crypt\n", stderr="")
        if argumenty[1] == "copy":
            return subprocess.CompletedProcess(argumenty, 0, stdout="", stderr="")
        if argumenty[1] == "cryptcheck":
            return subprocess.CompletedProcess(
                argumenty, kod_check, stdout="", stderr="1 differences found" if kod_check else ""
            )
        raise AssertionError(f"nieoczekiwane wywołanie rclone: {argumenty}")

    return uruchom


def test_kopiuje_oba_katalogi_weryfikuje_i_zapisuje_dziennik(repo, monkeypatch):
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))

    assert _uruchom(repo, "backup", "pliki") == 0

    gniazdo = f"gdrive-crypt:/{NIP_TESTOWY}"
    assert [w[1:] for w in wywolania] == [
        ["listremotes", "--long"],
        ["copy", str(repo / "20_BIEZACE"), f"{gniazdo}/biezace"],
        ["cryptcheck", "--one-way", str(repo / "20_BIEZACE"), f"{gniazdo}/biezace"],
        ["copy", str(repo / "dane" / "eksport"), f"{gniazdo}/eksport"],
        ["cryptcheck", "--one-way", str(repo / "dane" / "eksport"), f"{gniazdo}/eksport"],
    ]
    wpisy = _dziennik(repo, "backup_pliki")
    assert len(wpisy) == 1
    assert f'"{gniazdo}/biezace"' in wpisy[0]["dane_po"]
    assert '"biezace": 2' in wpisy[0]["dane_po"]
    assert '"eksport": 1' in wpisy[0]["dane_po"]
    assert _dziennik(repo, "backup_pliki.nieudana") == []


def test_niezgodnosc_check_to_blad_i_wpis_nieudanej_proby(repo, monkeypatch):
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania, kod_check=1))

    assert _uruchom(repo, "backup", "pliki") == 1

    assert _dziennik(repo, "backup_pliki") == []
    nieudane = _dziennik(repo, "backup_pliki.nieudana")
    assert len(nieudane) == 1
    assert "niezgodność" in nieudane[0]["dane_po"]


def test_brak_katalogu_biezacego_odmawia_bez_rclone(repo, monkeypatch):
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))
    (repo / "20_BIEZACE" / "2026" / "koszty" / "a.xml").unlink()
    (repo / "20_BIEZACE" / "2026" / "skan.pdf").unlink()
    (repo / "20_BIEZACE" / "2026" / "koszty").rmdir()
    (repo / "20_BIEZACE" / "2026").rmdir()
    (repo / "20_BIEZACE").rmdir()

    assert _uruchom(repo, "backup", "pliki") == 1

    assert wywolania == []
    assert len(_dziennik(repo, "backup_pliki.nieudana")) == 1


def test_cel_bez_szyfrowania_odmawia_bez_rclone(repo, monkeypatch):
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))
    _config(repo, szyfrowanie="false")

    assert _uruchom(repo, "backup", "pliki") == 1

    assert wywolania == []
    assert "szyfrowania" in _dziennik(repo, "backup_pliki.nieudana")[0]["dane_po"]


def test_cel_spoza_remote_crypt_odmawia_bez_rclone(repo, monkeypatch):
    """Remote crypt 'gdrive-crypt' jest w configu, ale `sciezka` celu wskazuje inny
    remote: pliki z 20_BIEZACE nie mogą pójść tam niezaszyfrowane."""
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))
    _config(repo)
    konfig = repo / "config.toml"
    konfig.write_text(
        konfig.read_text(encoding="utf-8").replace('sciezka = "gdrive-crypt:"', 'sciezka = "dropbox:kopie"'),
        encoding="utf-8",
    )

    assert _uruchom(repo, "backup", "pliki") == 1

    assert wywolania == []
    assert "dropbox:kopie" in _dziennik(repo, "backup_pliki.nieudana")[0]["dane_po"]


def test_brak_klucza_biezace_to_odmowa(repo, monkeypatch, capsys):
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))
    _config(repo, biezace=False)

    assert _uruchom(repo, "backup", "pliki") == 1

    assert wywolania == []
    assert "[sciezki] biezace" in capsys.readouterr().out


def test_zrzut_z_wysylka_wysyla_tez_zalaczniki(repo, monkeypatch):
    """Plik przyjęty przez `uslugi.dokumenty.zarejestruj_kopie` (potwierdzenie
    przelewu, skan polisy) leży w `dane/zalaczniki/`; `backup zrzut --wyslij`
    wysyła ten katalog obok zrzutu i eksportów, z weryfikacją `rclone cryptcheck`."""
    zalaczniki = repo / "dane" / "zalaczniki"
    zalaczniki.mkdir()
    (zalaczniki / "0123456789abcdef-potwierdzenie.pdf").write_bytes(b"%PDF")
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))

    assert _uruchom(repo, "backup", "zrzut", "--wyslij") == 0

    gniazdo = f"gdrive-crypt:/{NIP_TESTOWY}"
    polecenia = [w[1:] for w in wywolania]
    assert ["copy", str(zalaczniki), f"{gniazdo}/zalaczniki"] in polecenia
    assert ["cryptcheck", "--one-way", str(zalaczniki), f"{gniazdo}/zalaczniki"] in polecenia


def test_zrzut_z_wysylka_bez_zalacznikow_nie_wola_rclone_dla_katalogu(repo, monkeypatch):
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))

    assert _uruchom(repo, "backup", "zrzut", "--wyslij") == 0

    assert not [w for w in wywolania if "zalaczniki" in " ".join(w)]


def test_backup_pliki_kopiuje_tez_zalaczniki_gdy_sa(repo, monkeypatch):
    zalaczniki = repo / "dane" / "zalaczniki"
    zalaczniki.mkdir()
    (zalaczniki / "0123456789abcdef-polisa.pdf").write_bytes(b"%PDF")
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))

    assert _uruchom(repo, "backup", "pliki") == 0

    gniazdo = f"gdrive-crypt:/{NIP_TESTOWY}"
    assert ["copy", str(zalaczniki), f"{gniazdo}/zalaczniki"] in [w[1:] for w in wywolania]
    wpisy = _dziennik(repo, "backup_pliki")
    assert '"zalaczniki": 1' in wpisy[0]["dane_po"]


def test_niepelna_kopia_plikow_zapisuje_co_juz_wyslano(repo, monkeypatch):
    """Pierwszy katalog (`biezace`) wysyła się i się weryfikuje, drugi (`eksport`) pada. W dzienniku ma być
    `backup_pliki.nieudana` z `wyslane_do` obejmującym już wysłany katalog, bo kopia jest w pół drogi. Przed poprawką
    wpis nie niesieł listy wysłanych katalogów. Wpis rozpoczęcia zapisuje podkatalogi przed pierwszą wysyłką."""
    wywolania: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _falszywe_rclone(wywolania))
    prawdziwe = core_backup._rclone_wyslij_i_zweryfikuj

    def wysylka_z_bledem_drugiego(cfg, sciezka, zdalna):
        if sciezka.name == "eksport":
            raise BackupError("atrapa: eksport nie wyslany", kod="backup.rclone")
        return prawdziwe(cfg, sciezka, zdalna)

    monkeypatch.setattr(core_backup, "_rclone_wyslij_i_zweryfikuj", wysylka_z_bledem_drugiego)

    assert _uruchom(repo, "backup", "pliki") == 1

    nieudane = _dziennik(repo, "backup_pliki.nieudana")
    assert len(nieudane) == 1
    wyslane_do = json.loads(nieudane[0]["dane_po"])["wyslane_do"]
    assert len(wyslane_do) == 1 and wyslane_do[0].endswith("/biezace")
    assert len(_dziennik(repo, "backup_pliki_rozpoczeta")) == 1


@pytest.mark.rclone_test
def test_prawdziwy_rclone_kopiuje_i_sprawdza(repo):
    """Prawdziwy round-trip do `<remote crypt>:_test` z configu repo, ze
    sprzątaniem. Pomijany z komunikatem, gdy remote crypt nie istnieje."""
    from eliczydlo.core import backup, config

    cfg_repo = config.wczytaj()
    remote = backup._rclone_remote_crypt(cfg_repo)
    if not remote or remote not in backup._rclone_remotes(cfg_repo):
        pytest.skip(f"Remote rclone '{remote}' (crypt) nie jest skonfigurowany.")
    tekst = (repo / "config.toml").read_text(encoding="utf-8")
    tekst = tekst.replace('rclone_exe = "rclone-falszywy-na-testy"', 'rclone_exe = "rclone"')
    tekst = tekst.replace('"gdrive-crypt"', f'"{remote}"')
    tekst = tekst.replace('sciezka = "gdrive-crypt:"', f'sciezka = "{remote}:_test"')
    (repo / "config.toml").write_text(tekst, encoding="utf-8", newline="\n")
    try:
        assert _uruchom(repo, "backup", "pliki") == 0
        assert len(_dziennik(repo, "backup_pliki")) == 1
    finally:
        backup._rclone_uruchom(cfg_repo, ["purge", f"{remote}:_test"])
