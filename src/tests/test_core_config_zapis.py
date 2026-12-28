"""Zapis pól `config.toml` (`core.config_zapis`).

Oczekiwane bajty liczone ręcznie: tylko wiersz zmienianego pola różni się od
pliku wejściowego, komentarze i końce wierszy zostają takie, jak były. Dane
fikcyjne: NIP 1122003017, adres „ul. Testowa 1”."""

from __future__ import annotations

import hashlib
import os
import stat
import tomllib
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config_zapis

NIP = "1122003017"

PLIK_LF = (
    "# Dokumentacja decyzji: adres zmieniany ręcznie.\n"
    "[firma]\n"
    f'nip = "{NIP}"\n'
    'nazwa = "Testowa"\n'
    'forma_prawna = "jdg"\n'
    'adres = "ul. Testowa 1, 00-001 Warszawa"\n'
    "[podatnik]\n"
    'email = "test@example.com"\n'
    "[dzialalnosc]\n"
    "data_rozpoczecia = 2026-01-01\n"
    'status_vat = "czynny"\n'
    "[jpk]\n"
    '# kod urzędu bez komentarza\n'
    'kod_urzedu_skarbowego = "0202"\n'
    "[sciezki]\n"
    'baza_danych = "dane/k.db"\n'
    'eksport = "dane/eksport"\n'
    'biezace = "biezace"\n'
    "[ksef]\n"
    'srodowisko_domyslne = "test"\n'
    "[baza]\n"
    "migracja_przy_starcie = true\n"
    "[kolejka]\n"
    "limit_porzucenia_s = 600\n"
    "odstep_s = 0.01\n"
)


def _skrot(bajty: bytes) -> str:
    return hashlib.sha256(bajty).hexdigest()


def _plik(tmp_path: Path, tresc: bytes) -> Path:
    plik = tmp_path / "config.toml"
    plik.write_bytes(tresc)
    return plik


def _pliki_robocze(katalog: Path) -> list[str]:
    return sorted(p.name for p in katalog.iterdir() if p.name.startswith(".config.sprawdzenie."))


def test_skrot_configu_to_sha256_bajtow_pliku(tmp_path):
    plik = _plik(tmp_path, PLIK_LF.encode("utf-8"))
    assert config_zapis.skrot_configu(plik) == _skrot(PLIK_LF.encode("utf-8"))


def test_zmiana_adresu_zmienia_jeden_wiersz_i_zostawia_komentarze(tmp_path):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)
    os.chmod(plik, 0o660)

    nowy = config_zapis.zapisz_pola(
        plik,
        {"firma.adres": "ul. Nowa 2, 00-002 Warszawa"},
        oczekiwany_skrot=_skrot(stare),
    )

    oczekiwane = PLIK_LF.replace(
        'adres = "ul. Testowa 1, 00-001 Warszawa"', 'adres = "ul. Nowa 2, 00-002 Warszawa"'
    ).encode("utf-8")
    nowe_bajty = plik.read_bytes()
    assert nowe_bajty == oczekiwane
    assert nowy == _skrot(oczekiwane)
    assert tomllib.loads(nowe_bajty.decode("utf-8"))["firma"]["adres"] == "ul. Nowa 2, 00-002 Warszawa"
    assert stat.S_IMODE(plik.stat().st_mode) == 0o660


def test_poprzednia_tresc_zostaje_w_pliku_poprzedni(tmp_path):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)

    config_zapis.zapisz_pola(
        plik,
        {"firma.adres": "ul. Nowa 2, 00-002 Warszawa"},
        oczekiwany_skrot=_skrot(stare),
    )

    assert (tmp_path / "config.toml.poprzedni").read_bytes() == stare


def test_plik_z_crlf_zachowuje_konce_wierszy(tmp_path):
    stare = PLIK_LF.replace("\n", "\r\n").encode("utf-8")
    plik = _plik(tmp_path, stare)

    config_zapis.zapisz_pola(
        plik,
        {"firma.adres": "ul. Nowa 2, 00-002 Warszawa"},
        oczekiwany_skrot=_skrot(stare),
    )

    oczekiwane = (
        PLIK_LF.replace('adres = "ul. Testowa 1, 00-001 Warszawa"', 'adres = "ul. Nowa 2, 00-002 Warszawa"')
        .replace("\n", "\r\n")
        .encode("utf-8")
    )
    nowe_bajty = plik.read_bytes()
    assert nowe_bajty == oczekiwane
    assert nowe_bajty.count(b"\n") == nowe_bajty.count(b"\r\n")


def test_brakujaca_sekcja_dodana_na_koncu_w_stylu_pliku(tmp_path):
    stare = PLIK_LF.replace("\n", "\r\n").encode("utf-8")
    plik = _plik(tmp_path, stare)

    config_zapis.zapisz_pola(plik, {"spolka.email": "jan@example.test"}, oczekiwany_skrot=_skrot(stare))

    nowe_bajty = plik.read_bytes()
    dane = tomllib.loads(nowe_bajty.decode("utf-8"))
    assert dane["spolka"] == {"email": "jan@example.test"}
    assert nowe_bajty.startswith(stare)
    assert nowe_bajty.count(b"\n") == nowe_bajty.count(b"\r\n")


def test_data_zapisuje_sie_jako_data_toml(tmp_path):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)

    config_zapis.zapisz_pola(
        plik, {"dzialalnosc.data_zakonczenia": date(2026, 12, 31)}, oczekiwany_skrot=_skrot(stare)
    )

    nowe_bajty = plik.read_bytes()
    assert b"data_zakonczenia = 2026-12-31" in nowe_bajty
    assert tomllib.loads(nowe_bajty.decode("utf-8"))["dzialalnosc"]["data_zakonczenia"] == date(2026, 12, 31)


@pytest.mark.parametrize(
    ("klucz", "wartosc", "dozwolone"),
    [
        ("firma.regon", "12-34", "9 albo 14 cyfr"),
        ("dzialalnosc.status_vat", "zwolniony", "czynny, niezarejestrowany"),
    ],
)
def test_zla_wartosc_pola_odmowa_przed_zapisem_z_nazwa_i_dozwolonymi(tmp_path, klucz, wartosc, dozwolone):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)

    with pytest.raises(KonfiguracjaError) as blad:
        config_zapis.zapisz_pola(plik, {klucz: wartosc}, oczekiwany_skrot=_skrot(stare))

    assert klucz in str(blad.value) and dozwolone in str(blad.value)
    assert ".config.sprawdzenie" not in str(blad.value)
    assert plik.read_bytes() == stare
    # Odmowa nie zostawia żadnego pliku obok configu, ani kopii, ani pliku roboczego.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.toml"]


def test_zapis_zachowuje_tryb_pliku_i_kopii(tmp_path):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)
    os.chmod(plik, 0o600)

    config_zapis.zapisz_pola(plik, {"firma.adres": "ul. Nowa 2"}, oczekiwany_skrot=_skrot(stare))

    poprzedni = plik.with_name(plik.name + ".poprzedni")
    assert stat.S_IMODE(plik.stat().st_mode) == 0o600
    # Kopia z danymi autoryzującymi JPK nie może dostać praw z umask procesu.
    assert stat.S_IMODE(poprzedni.stat().st_mode) == 0o600


def test_bledy_chmod_przed_podmiana_nie_zostawia_zmiany(tmp_path, monkeypatch):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)

    def chmod_pada(*_args, **_kwargs):
        raise PermissionError("brak prawa")

    monkeypatch.setattr(os, "chmod", chmod_pada)
    with pytest.raises(KonfiguracjaError, match="Nic nie zostało zmienione"):
        config_zapis.zapisz_pola(plik, {"firma.adres": "ul. Nowa 2"}, oczekiwany_skrot=_skrot(stare))

    assert plik.read_bytes() == stare
    assert not plik.with_name(plik.name + ".poprzedni").exists()


@pytest.mark.skipif(os.name == "nt", reason="dowiązanie symboliczne w Windows wymaga uprawnień")
def test_dowiazanie_symboliczne_zostaje_a_zmienia_sie_cel(tmp_path):
    stare = PLIK_LF.encode("utf-8")
    cel = tmp_path / "cel" / "config.toml"
    cel.parent.mkdir()
    cel.write_bytes(stare)
    plik = tmp_path / "config.toml"
    plik.symlink_to(cel)

    config_zapis.zapisz_pola(plik, {"firma.adres": "ul. Nowa 2"}, oczekiwany_skrot=_skrot(stare))

    assert plik.is_symlink()
    assert b"ul. Nowa 2" in cel.read_bytes()


def test_pliku_nie_wolno_zostawic_z_plikiem_roboczym(tmp_path):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)

    config_zapis.zapisz_pola(plik, {"firma.nazwa": "Nowa"}, oczekiwany_skrot=_skrot(stare))

    assert _pliki_robocze(tmp_path) == []


@pytest.mark.parametrize("klucz", ["backup.rclone_exe", "firma.nip", "firma", "dzialalnosc.status_vat_x"])
def test_klucz_spoza_bialej_listy_odmowa_bez_zmiany_pliku(tmp_path, klucz):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)

    with pytest.raises(KonfiguracjaError) as blad:
        config_zapis.zapisz_pola(plik, {klucz: "x"}, oczekiwany_skrot=_skrot(stare))

    assert blad.value.kod == "konfiguracja.pole_niedozwolone"
    assert f"Pola {klucz} program nie zmienia. Zmień je w pliku {plik}." in str(blad.value)
    assert plik.read_bytes() == stare
    assert _pliki_robocze(tmp_path) == []


def test_zly_typ_wartosci_to_odmowa_pole_niedozwolone(tmp_path):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)

    with pytest.raises(KonfiguracjaError) as blad:
        config_zapis.zapisz_pola(plik, {"firma.nazwa": date(2026, 1, 1)}, oczekiwany_skrot=_skrot(stare))

    assert blad.value.kod == "konfiguracja.pole_niedozwolone"
    assert plik.read_bytes() == stare


def test_dzisiejsza_wartosc_innego_typu_to_odmowa(tmp_path):
    """REGON zapisany w configu jako liczba nie jest napisem: program nie zgaduje, czym go zastąpić."""
    stare = PLIK_LF.replace('nazwa = "Testowa"', 'nazwa = "Testowa"\nregon = 112200301').encode("utf-8")
    plik = _plik(tmp_path, stare)

    with pytest.raises(KonfiguracjaError) as blad:
        config_zapis.zapisz_pola(plik, {"firma.regon": "123456789"}, oczekiwany_skrot=_skrot(stare))

    assert blad.value.kod == "konfiguracja.pole_niedozwolone"
    assert plik.read_bytes() == stare


def test_inny_skrot_pliku_to_odmowa_plik_zmieniony(tmp_path):
    """Cudza treść zapisana po otwarciu ekranu zostaje: zapis z dawnym skrótem nic nie nadpisuje."""
    stare = PLIK_LF.encode("utf-8")
    cudze = PLIK_LF.replace("Testowa 1", "Cudza 7").encode("utf-8")
    plik = _plik(tmp_path, cudze)

    with pytest.raises(KonfiguracjaError) as blad:
        config_zapis.zapisz_pola(plik, {"firma.adres": "ul. Nowa 2"}, oczekiwany_skrot=_skrot(stare))

    assert blad.value.kod == "konfiguracja.plik_zmieniony"
    assert str(blad.value) == "Plik ustawień zmienił się od otwarcia ekranu. Otwórz ekran ponownie i popraw dane."
    assert plik.read_bytes() == cudze
    assert not (tmp_path / "config.toml.poprzedni").exists()
    assert _pliki_robocze(tmp_path) == []


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root omija prawa katalogu")
def test_katalog_bez_prawa_zapisu_to_odmowa_bez_zmiany_bajtow(tmp_path):
    stare = PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, stare)
    os.chmod(tmp_path, 0o555)
    try:
        with pytest.raises(KonfiguracjaError) as blad:
            config_zapis.zapisz_pola(plik, {"firma.adres": "ul. Nowa 2"}, oczekiwany_skrot=_skrot(stare))
    finally:
        os.chmod(tmp_path, 0o755)

    assert blad.value.kod == "konfiguracja.zapis_pliku"
    assert str(blad.value).startswith(f"Nie mogę zapisać pliku {plik}: ")
    assert str(blad.value).endswith("Nic nie zostało zmienione.")
    assert plik.read_bytes() == stare
    assert _pliki_robocze(tmp_path) == []


def test_plik_nieutf8_to_odmowa_zly_toml(tmp_path):
    stare = b"[firma]\r\nnazwa = \"\xff\xfe\"\r\n"
    plik = _plik(tmp_path, stare)

    with pytest.raises(KonfiguracjaError) as blad:
        config_zapis.zapisz_pola(plik, {"firma.adres": "ul. Nowa 2"}, oczekiwany_skrot=_skrot(stare))

    assert blad.value.kod == "konfiguracja.zly_toml"
    assert plik.read_bytes() == stare


def test_wczytaj_z_skrotem_czyta_plik_z_bom(tmp_path):
    """Plik zapisany z BOM (Notatnik, PowerShell) daje te same dane co bez BOM; skrót liczy się z bajtów pliku.

    Na starym kodzie `_dekoduj` zostawia znacznik kolejności bajtów, więc tomllib odrzuca plik (`konfiguracja.zly_toml`)."""
    z_bom = b"\xef\xbb\xbf" + PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, z_bom)

    dane, skrot = config_zapis.wczytaj_z_skrotem(plik)

    assert dane == tomllib.loads(PLIK_LF)
    assert skrot == _skrot(z_bom)


def test_zapis_pola_na_pliku_z_bom_zostawia_bom_i_plik_sie_wczytuje(tmp_path):
    """Zapis zostawia BOM, jeśli był w pliku, a zmienia tylko podane pole. Po zapisie plik wczytuje się z nową wartością.

    Na starym kodzie `zapisz_pola` odmawia już przy dekodowaniu, bo znacznik zostaje w tekście dla tomlkit."""
    z_bom = b"\xef\xbb\xbf" + PLIK_LF.encode("utf-8")
    plik = _plik(tmp_path, z_bom)

    config_zapis.zapisz_pola(plik, {"firma.adres": "ul. Nowa 2, 00-002 Warszawa"}, oczekiwany_skrot=_skrot(z_bom))

    oczekiwane = (
        PLIK_LF.replace('adres = "ul. Testowa 1, 00-001 Warszawa"', 'adres = "ul. Nowa 2, 00-002 Warszawa"')
        .encode("utf-8")
    )
    assert plik.read_bytes() == b"\xef\xbb\xbf" + oczekiwane
    dane, _ = config_zapis.wczytaj_z_skrotem(plik)
    assert dane["firma"]["adres"] == "ul. Nowa 2, 00-002 Warszawa"
