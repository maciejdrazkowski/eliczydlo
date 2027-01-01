"""Adapter kopii zdalnej (`silnik/kopia_rclone.py`) na podstawionym programie rclone.

Podstawiony program to `atrapa_rclone`. Prawdziwy rclone nie jest uruchamiany i nic nie leci do sieci.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from atrapa_rclone import cel as _cel, rclone, wywolania as _wywolania  # noqa: F401

from eliczydlo.silnik.kopia_rclone import KopiaRclone
from eliczydlo.silnik.porty import BladKopii


def test_kolejnosc_list_copy_cryptcheck(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    # Filtr `--include` wymaga, żeby plik był na miejscu, bo adapter odmawia wysyłki bez niego.
    (tmp_path / "kopia.db").write_bytes(b"")
    KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30, tylko="kopia.db")
    polecenia = [w[0] for w in _wywolania(dziennik)]
    assert polecenia == ["listremotes", "copy", "cryptcheck"]


def test_copy_dostaje_filtr_include_a_sprawdzenie_tez(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    (tmp_path / "kopia.db").write_bytes(b"")
    KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30, tylko="kopia.db")
    _listy, kopia, sprawdzenie = _wywolania(dziennik)
    assert kopia[-2:] == ["--include", "kopia.db"]
    assert sprawdzenie[-2:] == ["--include", "kopia.db"]
    assert kopia[2] == "gdrive-crypt:123/db"


def test_nigdy_sync_ani_delete(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert not {w[0] for w in _wywolania(dziennik)} & {"sync", "delete", "purge"}


def test_zwykly_remote_uzywa_check(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    KopiaRclone(str(program)).wyslij_katalog(
        _cel(nazwa="zwykly", sciezka="zwykly:", szyfrowanie=False), tmp_path, "123/db", limit_s=30
    )
    assert [w[0] for w in _wywolania(dziennik)][-1] == "check"


def test_cel_z_szyfrowaniem_na_zwyklym_remote_to_odmowa_przed_copy(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(
            _cel(sciezka="zwykly:", szyfrowanie=True), tmp_path, "123/db", limit_s=30
        )
    assert blad.value.kod == "cel.nie_crypt"
    assert [w[0] for w in _wywolania(dziennik)] == ["listremotes"]


def test_brak_remote_w_rclone_to_odmowa_przed_copy(rclone: tuple[Path, Path], tmp_path: Path) -> None:
    program, dziennik = rclone
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(sciezka="nieznany:"), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "cel.brak_remote"
    assert [w[0] for w in _wywolania(dziennik)] == ["listremotes"]


def test_blad_copy_nie_uruchamia_sprawdzenia(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, dziennik = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_COPY", "7")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.kopiowanie"
    assert "cryptcheck" not in [w[0] for w in _wywolania(dziennik)]
    # Stderr nie trafia do komunikatu, więc użytkownik dostaje wskazówkę, co sprawdzić.
    assert "Sprawdź wolne miejsce w celu i dostęp do niego." in str(blad.value)
    assert "SEKRET-Z-CONFIGU-RCLONE" not in str(blad.value)


def test_niezgodnosc_po_sprawdzeniu_to_osobny_komunikat(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_CRYPTCHECK", "1")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.niezgodnosc"
    assert "NIE jest zweryfikowana" in str(blad.value)


@pytest.mark.parametrize("kod", ["5", "7"])
def test_kazdy_inny_blad_sprawdzenia_to_nieudane_sprawdzenie_a_nie_niezgodnosc(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kod: str
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_CRYPTCHECK", kod)
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.sprawdzenie"
    assert "Nie udało się sprawdzić kopii" in str(blad.value)
    assert "NIE jest zweryfikowana" in str(blad.value)
    assert "Sprawdź wolne miejsce w celu i dostęp do niego." in str(blad.value)


def test_zwykly_remote_niezgodnosc_check_kod_1(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_CHECK", "1")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(
            _cel(nazwa="zwykly", sciezka="zwykly:", szyfrowanie=False), tmp_path, "123/db", limit_s=30
        )
    assert blad.value.kod == "rclone.niezgodnosc"


def test_brak_programu_to_osobny_komunikat(tmp_path: Path) -> None:
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(tmp_path / "nie-ma-takiego")).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert blad.value.kod == "rclone.brak"


def test_przekroczony_czas_to_osobny_komunikat(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_SLEEP", "5")
    monkeypatch.setenv("FAKE_RCLONE_SLEEP_POLECENIE", "copy")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=1)
    assert blad.value.kod == "rclone.czas"


def test_komunikaty_nie_zawieraja_wyjscia_rclone(
    rclone: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program, _ = rclone
    monkeypatch.setenv("FAKE_RCLONE_KOD_CRYPTCHECK", "1")
    with pytest.raises(BladKopii) as blad:
        KopiaRclone(str(program)).wyslij_katalog(_cel(), tmp_path, "123/db", limit_s=30)
    assert "SEKRET-Z-CONFIGU-RCLONE" not in str(blad.value)


def test_porty_z_configu_bez_celow_zostaja_zabronione(tmp_path: Path) -> None:
    from eliczydlo.operacje.srodowisko import porty_z_configu

    config = tmp_path / "config.toml"
    config.write_text('[firma]\nnip = "1234567890"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        porty_z_configu(config).kopia_zdalna.wyslij_katalog(_cel(), tmp_path, "x", limit_s=1)


def test_porty_z_configu_z_celami_daje_adapter(tmp_path: Path) -> None:
    from eliczydlo.operacje.srodowisko import porty_z_configu

    config = tmp_path / "config.toml"
    config.write_text(
        '[[backup.cele]]\nnazwa = "g"\nsciezka = "gdrive-crypt:"\nszyfrowanie_wymagane = true\naktywny = true\n',
        encoding="utf-8",
    )
    assert isinstance(porty_z_configu(config).kopia_zdalna, KopiaRclone)
