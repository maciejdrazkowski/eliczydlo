"""Odczyt i zapis sekretów przez trzy źródła.

Żadnego prawdziwego sekretu, klucza ani pliku env nie czytamy. `secret-tool` i DPAPI są atrapami,
a katalog sekretów to katalog tymczasowy. Wartości testowe są fikcyjne.
"""

from __future__ import annotations

import base64
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from eliczydlo.sekrety import SECRET_SERVICE, DPAPI, SYSTEMD_CREDENTIALS, dpapi, odczytaj, secret_service, zapisz_plik
from eliczydlo.silnik.odmowa import Odmowa

NIP = "1122003017"
HASLO = "HASLO-FIKCYJNE-7315"
HASLO_BAJTY = HASLO.encode("utf-8")
P12 = b"\x30\x82FIKCYJNY-PLIK-P12\x00\r\n"
KLUCZ_GUS = b"KLUCZ-FIKCYJNY-GUS-0042"


class AtrapaSecretTool:
    """Zastępuje `subprocess.run` dla `secret-tool` i zapamiętuje, co dostał."""

    def __init__(self) -> None:
        self.argumenty: list[list[str]] = []
        self.wejscia: list[object] = []
        self.wyjscie = ""
        self.kod = 0
        self.stderr = ""
        self.wyjatek: BaseException | None = None

    def __call__(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.argumenty.append(argv)
        self.wejscia.append(kwargs.get("input"))
        if self.wyjatek is not None:
            raise self.wyjatek
        return subprocess.CompletedProcess(argv, self.kod, stdout=self.wyjscie, stderr=self.stderr)


@pytest.fixture
def secret_tool(monkeypatch: pytest.MonkeyPatch) -> AtrapaSecretTool:
    atrapa = AtrapaSecretTool()
    monkeypatch.setattr(secret_service.subprocess, "run", atrapa)
    return atrapa


@pytest.fixture
def dpapi_atrapa(monkeypatch: pytest.MonkeyPatch) -> None:
    # Szyfrogram w atrapie to zwykłe base64 jawnego tekstu. Prawdziwe DPAPI działa tylko na Windows.
    monkeypatch.setattr(dpapi, "odszyfruj", lambda szyfrogram: base64.b64decode(szyfrogram))


@pytest.fixture
def katalog_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    katalog = tmp_path / "credentials"
    katalog.mkdir()
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(katalog))
    return katalog


def _zapisz_secrets_toml(katalog: Path, tresc: str) -> None:
    (katalog / NIP).mkdir(parents=True, exist_ok=True)
    (katalog / NIP / "secrets.toml").write_text(tresc, encoding="utf-8")


def _szyfrogram() -> str:
    return base64.b64encode(HASLO_BAJTY).decode("ascii")


def _przygotuj_klucz_gus(zrodlo: str, katalog: Path, credentials: Path) -> None:
    if zrodlo == SYSTEMD_CREDENTIALS:
        (credentials / f"{NIP}.klucz-gus.txt").write_bytes(KLUCZ_GUS)
    else:
        (katalog / NIP).mkdir(parents=True, exist_ok=True)
        (katalog / NIP / "klucz-gus.txt").write_bytes(KLUCZ_GUS)


# --- Odczyt hasła i pliku .p12 w każdym źródle ---


def test_secret_service_oddaje_haslo_z_secret_tool(tmp_path: Path, secret_tool: AtrapaSecretTool) -> None:
    secret_tool.wyjscie = HASLO
    assert odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod") == HASLO_BAJTY
    assert secret_tool.argumenty == [
        ["secret-tool", "lookup", "service", "eliczydlo", "nip", NIP, "nazwa", "haslo_p12_prod"]
    ]


def test_secret_service_oddaje_p12_z_katalogu_podmiotu(tmp_path: Path, secret_tool: AtrapaSecretTool) -> None:
    (tmp_path / NIP).mkdir()
    (tmp_path / NIP / "ksef-prod.p12").write_bytes(P12)
    assert odczytaj(SECRET_SERVICE, tmp_path, NIP, "ksef-prod.p12") == P12
    assert secret_tool.argumenty == []


def test_dpapi_oddaje_haslo_z_secrets_toml(tmp_path: Path, dpapi_atrapa: None) -> None:
    _zapisz_secrets_toml(tmp_path, f'[ksef]\nhaslo_p12_prod_dpapi = "{_szyfrogram()}"\n')
    assert odczytaj(DPAPI, tmp_path, NIP, "haslo_p12_prod") == HASLO_BAJTY


def test_dpapi_oddaje_p12_z_katalogu_podmiotu(tmp_path: Path, dpapi_atrapa: None) -> None:
    (tmp_path / NIP).mkdir()
    (tmp_path / NIP / "ksef-prod.p12").write_bytes(P12)
    assert odczytaj(DPAPI, tmp_path, NIP, "ksef-prod.p12") == P12


def test_systemd_oddaje_haslo_i_p12_z_poswiadczen(katalog_credentials: Path, tmp_path: Path) -> None:
    (katalog_credentials / f"{NIP}.haslo_p12_prod").write_bytes(HASLO_BAJTY)
    (katalog_credentials / f"{NIP}.ksef-prod.p12").write_bytes(P12)
    assert odczytaj(SYSTEMD_CREDENTIALS, tmp_path, NIP, "haslo_p12_prod") == HASLO_BAJTY
    assert odczytaj(SYSTEMD_CREDENTIALS, tmp_path, NIP, "ksef-prod.p12") == P12


# --- Klucz GUS: treść pliku klucz-gus.txt w każdym źródle ---


@pytest.mark.parametrize("zrodlo", [SECRET_SERVICE, DPAPI, SYSTEMD_CREDENTIALS])
def test_klucz_gus_oddaje_tresc_pliku_w_kazdym_zrodle(
    zrodlo: str, tmp_path: Path, katalog_credentials: Path, dpapi_atrapa: None, secret_tool: AtrapaSecretTool
) -> None:
    _przygotuj_klucz_gus(zrodlo, tmp_path, katalog_credentials)
    assert odczytaj(zrodlo, tmp_path, NIP, "klucz-gus") == KLUCZ_GUS
    assert secret_tool.argumenty == []


@pytest.mark.parametrize("zrodlo", [SECRET_SERVICE, DPAPI, SYSTEMD_CREDENTIALS])
def test_brak_klucza_gus_to_odmowa_brak_wpisu(
    zrodlo: str, tmp_path: Path, katalog_credentials: Path, dpapi_atrapa: None, secret_tool: AtrapaSecretTool
) -> None:
    with pytest.raises(Odmowa) as blad:
        odczytaj(zrodlo, tmp_path, NIP, "klucz-gus")
    assert blad.value.kod == "sekrety.brak_wpisu"


# --- Trzy różne odmowy portfela, brak programu i brak wpisu ---


def test_brak_programu_secret_tool_to_odmowa(tmp_path: Path, secret_tool: AtrapaSecretTool) -> None:
    secret_tool.wyjatek = FileNotFoundError("secret-tool")
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.brak_programu"


def test_zamkniety_portfel_to_odmowa(tmp_path: Path, secret_tool: AtrapaSecretTool) -> None:
    secret_tool.kod = 1
    secret_tool.stderr = "Cannot unlock: the collection is locked"
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.portfel_zablokowany"


def test_zawieszony_portfel_to_odmowa_zamkniety(tmp_path: Path, secret_tool: AtrapaSecretTool) -> None:
    secret_tool.wyjatek = subprocess.TimeoutExpired(["secret-tool"], 30.0)
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.portfel_zablokowany"


def test_brak_wpisu_w_portfelu_to_odmowa(tmp_path: Path, secret_tool: AtrapaSecretTool) -> None:
    secret_tool.kod = 1
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.brak_wpisu"


def test_trzy_odmowy_portfela_maja_rozne_kody(tmp_path: Path, secret_tool: AtrapaSecretTool) -> None:
    kody: set[str] = set()
    secret_tool.wyjatek = FileNotFoundError("secret-tool")
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    kody.add(blad.value.kod)
    secret_tool.wyjatek = None
    secret_tool.kod = 1
    secret_tool.stderr = "Cannot unlock"
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    kody.add(blad.value.kod)
    secret_tool.stderr = ""
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    kody.add(blad.value.kod)
    assert len(kody) == 3


# --- Systemd: brak zmiennej, brak wpisu, znak nowej linii ---


def test_systemd_bez_credentials_directory_to_odmowa(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    with pytest.raises(Odmowa) as blad:
        odczytaj(SYSTEMD_CREDENTIALS, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.brak_credentials_directory"


def test_systemd_haslo_z_nowa_linia_to_odmowa_nie_obciecie(katalog_credentials: Path, tmp_path: Path) -> None:
    (katalog_credentials / f"{NIP}.haslo_p12_prod").write_bytes(HASLO_BAJTY + b"\n")
    with pytest.raises(Odmowa) as blad:
        odczytaj(SYSTEMD_CREDENTIALS, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.poswiadczenie_znak_nowej_linii"


def test_systemd_p12_z_nowa_linia_jest_tresca_bez_zmian(katalog_credentials: Path, tmp_path: Path) -> None:
    (katalog_credentials / f"{NIP}.ksef-prod.p12").write_bytes(P12)
    assert P12.endswith(b"\n")
    assert odczytaj(SYSTEMD_CREDENTIALS, tmp_path, NIP, "ksef-prod.p12") == P12


# --- DPAPI: bieg na Windows i wpisy w secrets.toml ---


@pytest.mark.skipif(sys.platform == "win32", reason="test sprawdza odmowę poza Windows")
def test_dpapi_poza_windows_to_odmowa(tmp_path: Path) -> None:
    _zapisz_secrets_toml(tmp_path, f'[ksef]\nhaslo_p12_prod_dpapi = "{_szyfrogram()}"\n')
    with pytest.raises(Odmowa) as blad:
        odczytaj(DPAPI, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.dpapi_nie_windows"


def test_dpapi_brak_wpisu_w_secrets_toml_to_odmowa(tmp_path: Path, dpapi_atrapa: None) -> None:
    _zapisz_secrets_toml(tmp_path, '[ksef]\ninne = "x"\n')
    with pytest.raises(Odmowa) as blad:
        odczytaj(DPAPI, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.brak_wpisu"


def test_dpapi_brak_secrets_toml_to_odmowa(tmp_path: Path, dpapi_atrapa: None) -> None:
    with pytest.raises(Odmowa) as blad:
        odczytaj(DPAPI, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.brak_wpisu"


def test_dpapi_wpis_w_dwoch_sekcjach_to_odmowa(tmp_path: Path, dpapi_atrapa: None) -> None:
    _zapisz_secrets_toml(
        tmp_path,
        f'[ksef]\nhaslo_p12_prod_dpapi = "{_szyfrogram()}"\n\n[mail]\nhaslo_p12_prod_dpapi = "{_szyfrogram()}"\n',
    )
    with pytest.raises(Odmowa) as blad:
        odczytaj(DPAPI, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.wpis_niejednoznaczny"


# --- Brak pliku, układ płaski i nazwy ---


def test_brak_p12_w_secret_service_to_odmowa(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "ksef-prod.p12")
    assert blad.value.kod == "sekrety.brak_wpisu"


def test_plik_w_ukladzie_plaskim_to_odmowa_nie_odczyt(tmp_path: Path, dpapi_atrapa: None) -> None:
    (tmp_path / "ksef-prod.p12").write_bytes(P12)
    with pytest.raises(Odmowa) as blad:
        odczytaj(DPAPI, tmp_path, NIP, "ksef-prod.p12")
    assert blad.value.kod == "sekrety.uklad_plaski"


@pytest.mark.parametrize("nazwa", ["", ".", "..", "../ksef-prod.p12", "podkatalog/ksef-prod.p12"])
def test_nazwa_poza_katalogiem_podmiotu_to_odmowa(nazwa: str, tmp_path: Path, secret_tool: AtrapaSecretTool) -> None:
    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, nazwa)
    assert blad.value.kod == "sekrety.zla_nazwa"


@pytest.mark.parametrize("zrodlo", ["", "plik", "DPAPI"])
def test_nieznane_zrodlo_to_odmowa(zrodlo: str, tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        odczytaj(zrodlo, tmp_path, NIP, "haslo_p12_prod")
    assert blad.value.kod == "sekrety.zrodlo_nieznane"
    with pytest.raises(Odmowa) as blad:
        zapisz_plik(zrodlo, tmp_path, NIP, "ksef-prod.p12", P12)
    assert blad.value.kod == "sekrety.zrodlo_nieznane"


# --- Zapis pliku .p12 ---


@pytest.mark.parametrize("zrodlo", [SECRET_SERVICE, DPAPI])
def test_zapisz_plik_i_odczyt_daja_te_same_bajty(zrodlo: str, tmp_path: Path, dpapi_atrapa: None) -> None:
    zapisz_plik(zrodlo, tmp_path, NIP, "ksef-prod.p12", P12)
    assert odczytaj(zrodlo, tmp_path, NIP, "ksef-prod.p12") == P12


@pytest.mark.skipif(sys.platform == "win32", reason="prawa POSIX nie dotyczą Windows")
@pytest.mark.parametrize("zrodlo", [SECRET_SERVICE, DPAPI])
def test_zapisany_plik_ma_prawa_0600(zrodlo: str, tmp_path: Path) -> None:
    zapisz_plik(zrodlo, tmp_path, NIP, "ksef-prod.p12", P12)
    assert (tmp_path / NIP / "ksef-prod.p12").stat().st_mode & 0o777 == 0o600


def test_przerwany_zapis_zostawia_poprzedni_plik(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zapisz_plik(SECRET_SERVICE, tmp_path, NIP, "ksef-prod.p12", b"WERSJA-1")

    def przerwanie(_zrodlo: str, _cel: str) -> None:
        raise OSError("przerwanie przed zmianą nazwy")

    monkeypatch.setattr(os, "replace", przerwanie)
    with pytest.raises(OSError):
        zapisz_plik(SECRET_SERVICE, tmp_path, NIP, "ksef-prod.p12", b"WERSJA-2")
    assert odczytaj(SECRET_SERVICE, tmp_path, NIP, "ksef-prod.p12") == b"WERSJA-1"
    assert sorted(p.name for p in (tmp_path / NIP).iterdir()) == ["ksef-prod.p12"]


def test_systemd_odmawia_zapisu_i_nic_nie_tworzy(katalog_credentials: Path, tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_plik(SYSTEMD_CREDENTIALS, tmp_path, NIP, "ksef-prod.p12", P12)
    assert blad.value.kod == "sekrety.zapis_systemd"
    assert list(katalog_credentials.iterdir()) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["credentials"]


def test_zapisz_plik_przyjmuje_tylko_p12(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_plik(DPAPI, tmp_path, NIP, "klucz-gus.txt", KLUCZ_GUS)
    assert blad.value.kod == "sekrety.zapis_nie_p12"
    assert list(tmp_path.iterdir()) == []


# --- Zapis hasła do portfela: wartość idzie wejściem ---


def test_zapisz_haslo_podaje_wartosc_wejsciem(secret_tool: AtrapaSecretTool) -> None:
    secret_service.zapisz(NIP, "haslo_p12_prod", HASLO)
    assert len(secret_tool.argumenty) == 1
    argumenty = secret_tool.argumenty[0]
    assert argumenty[0:2] == ["secret-tool", "store"]
    assert all(HASLO not in argument for argument in argumenty)
    assert secret_tool.wejscia == [HASLO]


def test_zapisz_haslo_przy_bledzie_portfela_to_odmowa(secret_tool: AtrapaSecretTool) -> None:
    secret_tool.kod = 1
    with pytest.raises(Odmowa) as blad:
        secret_service.zapisz(NIP, "haslo_p12_prod", HASLO)
    assert blad.value.kod == "sekrety.zapis_hasla_nieudany"
    assert HASLO not in blad.value.komunikat


# --- Hasło nie trafia do komunikatów ani do logu ---


def test_haslo_nie_trafia_do_komunikatow_ani_logu(
    tmp_path: Path,
    katalog_credentials: Path,
    dpapi_atrapa: None,
    secret_tool: AtrapaSecretTool,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    secret_tool.wyjscie = HASLO
    odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    _zapisz_secrets_toml(tmp_path, f'[ksef]\nhaslo_p12_prod_dpapi = "{_szyfrogram()}"\n')
    odczytaj(DPAPI, tmp_path, NIP, "haslo_p12_prod")
    (katalog_credentials / f"{NIP}.haslo_p12_prod").write_bytes(HASLO_BAJTY + b"\n")
    odmowy: list[Odmowa] = []
    try:
        odczytaj(SYSTEMD_CREDENTIALS, tmp_path, NIP, "haslo_p12_prod")
    except Odmowa as blad:
        odmowy.append(blad)
    secret_tool.wyjatek = FileNotFoundError("secret-tool")
    try:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")
    except Odmowa as blad:
        odmowy.append(blad)

    wyjscie = capsys.readouterr()
    assert HASLO not in wyjscie.out + wyjscie.err
    assert HASLO not in caplog.text
    assert len(odmowy) == 2
    for blad in odmowy:
        assert HASLO not in blad.komunikat
        assert HASLO not in blad.co_dalej


def test_dpapi_odszyfrowuje_prawdziwy_szyfrogram_na_windows() -> None:
    if sys.platform != "win32":
        pytest.skip("prawdziwe DPAPI działa tylko na Windows")
    # Szyfrogram robi CryptProtectData konta, które uruchomiło test, a odszyfrowuje go dpapi.odszyfruj bez atrapy.
    import ctypes
    from ctypes import wintypes

    class _Bufor(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    jawny = ctypes.create_string_buffer(HASLO_BAJTY, len(HASLO_BAJTY))
    wejscie = _Bufor(len(HASLO_BAJTY), ctypes.cast(jawny, ctypes.POINTER(ctypes.c_char)))
    wyjscie = _Bufor()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(wejscie), None, None, None, None, 0, ctypes.byref(wyjscie)
    )
    assert ok
    szyfrogram = ctypes.string_at(wyjscie.pbData, wyjscie.cbData)
    ctypes.windll.kernel32.LocalFree(wyjscie.pbData)
    assert dpapi.odszyfruj(base64.b64encode(szyfrogram).decode("ascii")) == HASLO_BAJTY
