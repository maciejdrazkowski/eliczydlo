"""Ustawienia logowania z configu serwera i poświadczeń: każda odmowa podaje przyczynę i to, co dalej.

Dane są fikcyjne. Config i poświadczenia leżą w katalogu tymczasowym, a zmienną poświadczeń podmienia test.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.logowanie import polecenia
from eliczydlo.strona.logowanie.ustawienia import (
    POSWIADCZENIE_SESJI,
    POSWIADCZENIE_TOTP,
    SekcjaStrona,
    czytaj_sekcje_strona,
    czytaj_ustawienia,
    wczytaj_klucz,
)
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony

T0 = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
HOST = "eliczydlo.example"
ORIGIN = f"https://{HOST}"
KLUCZ = "ab" * 32
DOBRA_SEKCJA = f'[strona]\nbaza_kont = "web.db"\norigin = "{ORIGIN}"\nrp_id = "{HOST}"\n'


def _config(tmp_path: Path, tresc: str) -> Path:
    cfg = tmp_path / "config.toml"
    cfg.write_text(tresc, encoding="utf-8")
    return cfg


def _poswiadczenia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    katalog = tmp_path / "poswiadczenia"
    katalog.mkdir()
    (katalog / POSWIADCZENIE_TOTP).write_text(KLUCZ, encoding="ascii")
    (katalog / POSWIADCZENIE_SESJI).write_text(KLUCZ, encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(katalog))
    return katalog


def test_brak_pliku_configu_daje_odmowe_z_rada(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        czytaj_sekcje_strona(tmp_path / "nie-ma.toml")
    assert blad.value.kod == "konto.config"
    assert blad.value.komunikat.startswith("Nie da się przeczytać configu")
    assert blad.value.co_dalej == "Wskaż config serwera, który istnieje i można go czytać."


def test_bledny_toml_daje_odmowe_z_rada(tmp_path: Path) -> None:
    cfg = _config(tmp_path, "[strona\nbaza_kont = ")
    with pytest.raises(Odmowa) as blad:
        czytaj_sekcje_strona(cfg)
    assert blad.value.kod == "konto.config"
    assert "nie jest poprawnym plikiem TOML" in blad.value.komunikat
    assert blad.value.co_dalej == "Popraw składnię configu serwera albo wskaż inny plik."


def test_config_bez_sekcji_strona_daje_odmowe(tmp_path: Path) -> None:
    cfg = _config(tmp_path, '[sciezki]\nbaza_danych = "eliczydlo.db"\n')
    with pytest.raises(Odmowa) as blad:
        czytaj_sekcje_strona(cfg)
    assert blad.value.kod == "konto.config"
    assert blad.value.komunikat == f"W {cfg} nie ma sekcji [strona]."


@pytest.mark.parametrize("brakujace", ["baza_kont", "origin", "rp_id"])
def test_brak_pola_w_sekcji_strona_daje_odmowe(tmp_path: Path, brakujace: str) -> None:
    wartosci = {"baza_kont": "web.db", "origin": ORIGIN, "rp_id": HOST}
    del wartosci[brakujace]
    cfg = _config(tmp_path, "[strona]\n" + "".join(f'{k} = "{v}"\n' for k, v in wartosci.items()))
    with pytest.raises(Odmowa) as blad:
        czytaj_sekcje_strona(cfg)
    assert blad.value.kod == "konto.config"
    assert blad.value.komunikat.startswith("W sekcji [strona] brakuje baza_kont, origin albo rp_id")


@pytest.mark.parametrize("pole", ["baza_kont", "origin", "rp_id"])
def test_pusta_wartosc_w_sekcji_strona_daje_odmowe(tmp_path: Path, pole: str) -> None:
    # Pusty napis przechodzi sprawdzenie typu, więc bez tej odmowy `baza_kont = ""` dałaby katalog configu
    wartosci = {"baza_kont": "web.db", "origin": ORIGIN, "rp_id": HOST}
    wartosci[pole] = "   "
    cfg = _config(tmp_path, "[strona]\n" + "".join(f'{k} = "{v}"\n' for k, v in wartosci.items()))
    with pytest.raises(Odmowa) as blad:
        czytaj_sekcje_strona(cfg)
    assert blad.value.kod == "konto.config"
    assert blad.value.komunikat.endswith("jest pusta.")


def test_poprawna_sekcja_strona_wskazuje_baze_wzgledem_configu(tmp_path: Path) -> None:
    cfg = _config(tmp_path, DOBRA_SEKCJA)
    assert czytaj_sekcje_strona(cfg) == SekcjaStrona(baza_kont=tmp_path / "web.db", origin=ORIGIN, rp_id=HOST)


def test_wczytaj_klucz_bez_katalogu_poswiadczen_daje_odmowe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    with pytest.raises(Odmowa) as blad:
        wczytaj_klucz(POSWIADCZENIE_TOTP)
    assert blad.value.kod == "konto.klucz"
    assert "CREDENTIALS_DIRECTORY" in blad.value.komunikat
    assert f"LoadCredentialEncrypted={POSWIADCZENIE_TOTP}" in blad.value.co_dalej


def test_wczytaj_klucz_bez_pliku_daje_odmowe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    katalog = tmp_path / "pusty"
    katalog.mkdir()
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(katalog))
    with pytest.raises(Odmowa) as blad:
        wczytaj_klucz(POSWIADCZENIE_SESJI)
    assert blad.value.kod == "konto.klucz"
    assert blad.value.komunikat.startswith("Brak poświadczenia")
    assert f"LoadCredentialEncrypted={POSWIADCZENIE_SESJI}" in blad.value.co_dalej


@pytest.mark.parametrize("metoda", ["is_file", "read_bytes"])
def test_blad_odczytu_poswiadczenia_daje_odmowe_bez_tresci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, metoda: str
) -> None:
    # Atrapa odczytu: plik istnieje, a system odmawia dostępu (np. zły właściciel po wdrożeniu)
    katalog = tmp_path / "bez-praw"
    katalog.mkdir()
    (katalog / POSWIADCZENIE_TOTP).write_text(KLUCZ, encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(katalog))

    def odmowa_dostepu(self: Path) -> object:
        raise PermissionError(13, "Brak uprawnień", str(self))

    monkeypatch.setattr(Path, metoda, odmowa_dostepu)
    with pytest.raises(Odmowa) as blad:
        wczytaj_klucz(POSWIADCZENIE_TOTP)
    assert blad.value.kod == "konto.klucz"
    assert blad.value.komunikat == f"Nie da się przeczytać poświadczenia {POSWIADCZENIE_TOTP}."
    assert blad.value.co_dalej == f"Sprawdź, czy usługa strony ma prawo czytać poświadczenie {POSWIADCZENIE_TOTP}."
    assert KLUCZ not in blad.value.komunikat
    assert KLUCZ not in blad.value.co_dalej
    assert isinstance(blad.value.__cause__, PermissionError)


@pytest.mark.parametrize("zawartosc", ["abcd", "z" * 64, KLUCZ + "0"])
def test_wczytaj_klucz_zly_format_daje_odmowe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, zawartosc: str) -> None:
    katalog = tmp_path / "zle"
    katalog.mkdir()
    (katalog / POSWIADCZENIE_TOTP).write_text(zawartosc, encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(katalog))
    with pytest.raises(Odmowa) as blad:
        wczytaj_klucz(POSWIADCZENIE_TOTP)
    assert blad.value.kod == "konto.klucz"
    assert blad.value.komunikat == f"Poświadczenie {POSWIADCZENIE_TOTP} ma mieć 64 znaki szesnastkowe."


def test_wczytaj_klucz_przyjmuje_wielkie_litery_i_koniec_linii(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    katalog = tmp_path / "dobre"
    katalog.mkdir()
    (katalog / POSWIADCZENIE_TOTP).write_text(KLUCZ.upper() + "\n", encoding="ascii")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(katalog))
    assert wczytaj_klucz(POSWIADCZENIE_TOTP) == bytes.fromhex(KLUCZ)


def test_czytaj_ustawienia_bez_configu_daje_odmowe(tmp_path: Path) -> None:
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=None,
        origin=ORIGIN,
        stan=None,
        zegar=Zegar(staly=T0),
    )
    with pytest.raises(Odmowa) as blad:
        czytaj_ustawienia(ust)
    assert blad.value.kod == "konto.config"
    assert blad.value.komunikat == "Logowanie potrzebuje configu serwera z sekcją [strona]."


def test_czytaj_ustawienia_bez_poswiadczen_daje_odmowe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=_config(tmp_path, DOBRA_SEKCJA),
        origin=ORIGIN,
        stan=None,
        zegar=Zegar(staly=T0),
    )
    with pytest.raises(Odmowa) as blad:
        czytaj_ustawienia(ust)
    assert blad.value.kod == "konto.klucz"


def test_czytaj_ustawienia_z_configu_i_poswiadczen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _poswiadczenia(tmp_path, monkeypatch)
    ust = UstawieniaStrony(
        tryb=Tryb.SERWER,
        rejestr=tmp_path / "podmioty.toml",
        config=_config(tmp_path, DOBRA_SEKCJA),
        origin=ORIGIN,
        stan=None,
        zegar=Zegar(staly=T0),
    )
    logowanie = czytaj_ustawienia(ust)
    assert logowanie.baza_kont == tmp_path / "web.db"
    assert logowanie.origin == ORIGIN
    assert logowanie.rp_id == HOST
    assert logowanie.klucz_totp == bytes.fromhex(KLUCZ)
    assert logowanie.klucz_sesji == bytes.fromhex(KLUCZ)


def test_polecenie_konta_przy_braku_configu_pokazuje_przyczyne(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Odmowa z configu ma wyjść jako komunikat z radą, a nie jako traceback
    brak = tmp_path / "nie-ma.toml"
    wynik = polecenia.main(["konto-odblokuj", "jan.kowalski", "--config", str(brak)], zegar=Zegar(staly=T0))
    wyjscie = capsys.readouterr().out
    assert wynik == 1
    assert f"BŁĄD: Nie da się przeczytać configu {brak}." in wyjscie
    assert "Wskaż config serwera, który istnieje i można go czytać." in wyjscie


def test_polecenie_konta_przy_zlym_toml_pokazuje_przyczyne(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = _config(tmp_path, "[strona\n")
    wynik = polecenia.main(["konto-odblokuj", "jan.kowalski", "--config", str(cfg)], zegar=Zegar(staly=T0))
    wyjscie = capsys.readouterr().out
    assert wynik == 1
    assert "BŁĄD: Config" in wyjscie
    assert "nie jest poprawnym plikiem TOML" in wyjscie
