"""Odmowy sekretów bez testu: uszkodzony secrets.toml bez hasła w komunikacie, pusty wynik portfela i błędy zapisu.

Portfel i DPAPI są atrapami, tak jak w `test_sekrety.py`. Wartości testowe są fikcyjne.
"""

from __future__ import annotations

import base64
import subprocess
from pathlib import Path

import pytest

from eliczydlo.sekrety import DPAPI, SECRET_SERVICE, odczytaj, secret_service
from eliczydlo.silnik.odmowa import Odmowa

NIP = "1122003017"
HASLO = "HASLO-FIKCYJNE-7315"
SZYFROGRAM = base64.b64encode(HASLO.encode("utf-8")).decode("ascii")


def test_uszkodzony_secrets_toml_nie_ujawnia_hasla(tmp_path: Path) -> None:
    katalog = tmp_path / NIP
    katalog.mkdir()
    # Błąd składni stoi w wierszu z hasłem, więc komunikat parsera mógłby je przepisać.
    (katalog / "secrets.toml").write_text(
        f'[ksef]\nhaslo_p12_prod_dpapi = "{SZYFROGRAM}"\nzle = "{HASLO}" zle\n', encoding="utf-8"
    )

    with pytest.raises(Odmowa) as blad:
        odczytaj(DPAPI, tmp_path, NIP, "haslo_p12_prod")

    assert blad.value.kod == "sekrety.secrets_toml_nieczytelny"
    assert "secrets.toml" in blad.value.komunikat
    for tekst in (HASLO, SZYFROGRAM):
        assert tekst not in blad.value.komunikat
        assert tekst not in blad.value.co_dalej


def test_zero_z_pustym_wyjsciem_secret_tool_to_brak_wpisu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def pusty_wynik(argv: list[str], **_argumenty: object) -> subprocess.CompletedProcess[str]:
        # Kod 0 bez treści nie jest hasłem. Bez tej gałęzi pusty napis trafiłby do wołającego jako sekret.
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(secret_service.subprocess, "run", pusty_wynik)

    with pytest.raises(Odmowa) as blad:
        odczytaj(SECRET_SERVICE, tmp_path, NIP, "haslo_p12_prod")

    assert blad.value.kod == "sekrety.brak_wpisu"


def test_zapis_bez_secret_tool_to_brak_programu_bez_hasla(monkeypatch: pytest.MonkeyPatch) -> None:
    def brak_programu(_argv: list[str], **_argumenty: object) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("secret-tool")

    monkeypatch.setattr(secret_service.subprocess, "run", brak_programu)

    with pytest.raises(Odmowa) as blad:
        secret_service.zapisz(NIP, "haslo_p12_prod", HASLO)

    assert blad.value.kod == "sekrety.brak_programu"
    assert HASLO not in blad.value.komunikat
    assert HASLO not in blad.value.co_dalej


def test_zapis_z_przekroczeniem_czasu_to_portfel_zablokowany(monkeypatch: pytest.MonkeyPatch) -> None:
    def zawieszony(argv: list[str], **_argumenty: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(argv, secret_service.LIMIT_SEKUNDY)

    monkeypatch.setattr(secret_service.subprocess, "run", zawieszony)

    with pytest.raises(Odmowa) as blad:
        secret_service.zapisz(NIP, "haslo_p12_prod", HASLO)

    assert blad.value.kod == "sekrety.portfel_zablokowany"
    assert HASLO not in blad.value.komunikat
