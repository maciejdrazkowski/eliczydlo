"""Przyjęcia pośrednika: odmowy hasła, adres z zakodowanym hasłem i zadania dwóch firm.

Hasła są fikcyjne. Zadania idą prawdziwą bazą w katalogu tymczasowym, a firmę i spis źródeł podstawiam,
bo ich moduły powstają w innych krokach.
"""

from __future__ import annotations

import sqlite3
import threading
import types
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly import spis
from eliczydlo.operacje import srodowisko
from eliczydlo.operacje.cli import KOD_ODMOWA, _zrodlo_sekretow, main
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.operacje.posrednik import ustaw_posrednika
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, baza_firmy
from eliczydlo.operacje.wykonanie import Zlecenie, zlec
from eliczydlo.operacje.zadania import wykonuj_zadania
from eliczydlo.sekrety import SYSTEMD_CREDENTIALS
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Okno, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.porty import atrapy_portow

CHWILA = datetime(2026, 12, 31, 23, 30, tzinfo=ZoneInfo("Europe/Warsaw"))
KLUCZ = "rdzen.zadanie_probne"
WYKONAWCA = Wykonawca(osoba="Test", wejscie=Wejscie.CLI)
# Fikcyjne hasło z znakami, które w adresie musiałyby zmienić host, gdyby nie były zakodowane.
HASLO = "a/b@c"
HASLO_W_ADRESIE = "a%2Fb%40c"
FIRMA = Firma(
    id="1",
    nazwa="Firma testowa",
    okresy=(
        OkresCech(
            okno=Okno(od=date(2026, 1, 1), do=None),
            cechy=Cechy(
                forma=Forma.JDG,
                ksiega=Ksiega.KPIR,
                opodatkowanie=Opodatkowanie.SKALA,
                vat=StatusVat.ZWOLNIONY,
            ),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class Dane:
    numer: str
    ostatni: bool


@dataclass(frozen=True, slots=True)
class Wynik:
    tekst: str


@pytest.fixture(autouse=True)
def _podstaw_firme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srodowisko, "wczytaj_firme", lambda conn: FIRMA)
    monkeypatch.setattr(srodowisko.zbior, "wczytaj", lambda: None)
    monkeypatch.setattr(spis, "zrodla_zobowiazan", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_terminow", lambda: (), raising=False)
    monkeypatch.setattr(spis, "zrodla_spraw", lambda: (), raising=False)


def _katalog_z_haslem(tmp_path: Path, tresc: bytes | None) -> dict[str, str]:
    katalog = tmp_path / "creds"
    katalog.mkdir()
    if tresc is not None:
        (katalog / "proxy_haslo").write_bytes(tresc)
    return {"CREDENTIALS_DIRECTORY": str(katalog), "INNA": "bez zmian"}


@pytest.mark.parametrize("zrodlo", ["dpapi", "secret-service"])
def test_r1_inne_zrodlo_zwraca_brak_i_nie_rusza_srodowiska(tmp_path: Path, zrodlo: str) -> None:
    srodowisko_procesu = _katalog_z_haslem(tmp_path, HASLO.encode() + b"\n")
    kopia = dict(srodowisko_procesu)
    assert ustaw_posrednika(zrodlo, srodowisko_procesu, wymagany=True) is None
    assert srodowisko_procesu == kopia


def test_r2_haslo_zakodowane_w_adresie_a_zwrot_bez_hasla(tmp_path: Path) -> None:
    srodowisko_procesu = _katalog_z_haslem(tmp_path, HASLO.encode() + b"\n")
    wynik = ustaw_posrednika(SYSTEMD_CREDENTIALS, srodowisko_procesu, wymagany=True)
    assert srodowisko_procesu["HTTPS_PROXY"] == f"http://eliczydlo:{HASLO_W_ADRESIE}@127.0.0.1:3129"
    assert wynik == "http://127.0.0.1:3129"
    assert HASLO not in wynik and HASLO_W_ADRESIE not in wynik


def test_r3_brak_pliku_przy_wymaganym_odmawia(tmp_path: Path) -> None:
    srodowisko_procesu = _katalog_z_haslem(tmp_path, None)
    kopia = dict(srodowisko_procesu)
    with pytest.raises(Odmowa) as blad:
        ustaw_posrednika(SYSTEMD_CREDENTIALS, srodowisko_procesu, wymagany=True)
    assert blad.value.kod == "operacje.posrednik_brak"
    assert blad.value.komunikat == "Serwer nie dostał hasła pośrednika."
    assert blad.value.co_dalej == "Sprawdź poświadczenie proxy_haslo usługi."
    assert srodowisko_procesu == kopia


def test_r4_brak_pliku_bez_wymagania_zwraca_brak(tmp_path: Path) -> None:
    srodowisko_procesu = _katalog_z_haslem(tmp_path, None)
    kopia = dict(srodowisko_procesu)
    assert ustaw_posrednika(SYSTEMD_CREDENTIALS, srodowisko_procesu, wymagany=False) is None
    assert srodowisko_procesu == kopia


@pytest.mark.parametrize("wymagany", [True, False])
def test_r5_pusty_plik_zawsze_odmawia(tmp_path: Path, wymagany: bool) -> None:
    srodowisko_procesu = _katalog_z_haslem(tmp_path, b"\r\n")
    with pytest.raises(Odmowa) as blad:
        ustaw_posrednika(SYSTEMD_CREDENTIALS, srodowisko_procesu, wymagany=wymagany)
    assert blad.value.kod == "operacje.posrednik_pusty"
    assert blad.value.komunikat == "Hasło pośrednika jest puste."
    assert blad.value.co_dalej == "Zapisz poświadczenie ponownie."
    assert "HTTPS_PROXY" not in srodowisko_procesu


@pytest.mark.parametrize(
    ("tresc", "oczekiwane"),
    [
        ('[sekrety]\nzrodlo = "systemd-credentials"\n', "systemd-credentials"),
        ('[sciezki]\nbaza_danych = "eliczydlo.db"\n', ""),
        ("[sekrety\nzrodlo = ", ""),
    ],
)
def test_zrodlo_sekretow_czyta_klucz_z_configu(tmp_path: Path, tresc: str, oczekiwane: str) -> None:
    config = tmp_path / "config.toml"
    config.write_text(tresc, encoding="utf-8")
    assert _zrodlo_sekretow(config) == oczekiwane


def test_zrodlo_sekretow_bez_pliku_daje_brak(tmp_path: Path) -> None:
    assert _zrodlo_sekretow(tmp_path / "brak.toml") == ""


def test_zadania_bez_hasla_odmawiaja_przed_startem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Wiring w `cli.main`: `zadania` z firmą na systemd-credentials bez hasła kończy się odmową, zanim ruszy kolejka.
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    config = tmp_path / "config.toml"
    config.write_text('[sekrety]\nzrodlo = "systemd-credentials"\n', encoding="utf-8")
    sr = _srodowisko(tmp_path)
    kod = main(["zadania", "--config", str(config)], sr)
    wyjscie = capsys.readouterr()
    assert kod == KOD_ODMOWA
    assert "Serwer nie dostał hasła pośrednika." in wyjscie.out + wyjscie.err


def _atrapa(stop: threading.Event, wywolania: list[str]) -> Operacja[Dane, Wynik, object, object]:
    def wyslij(_k: Kontekst, dane: Dane) -> Wynik:
        wywolania.append(dane.numer)
        if dane.ostatni:
            stop.set()
        return Wynik(tekst=dane.numer)

    return Operacja(
        klucz=KLUCZ,
        nazwa="Zadanie próbne",
        opis="Atrapa wysyłki do zadania w tle.",
        skutek=Skutek.SIEC,
        polecenie=Dane,
        wykonaj=wyslij,
        pola=(PoleWejscia("numer", "Numer"), PoleWejscia("ostatni", "Ostatni")),
        wynik=WynikKarta(zdanie=lambda w: w.tekst),
        cofniecie="Wysłanego dokumentu nie da się cofnąć.",
        dzien=lambda _dane: date(2026, 12, 31),
        dostepnosc=None,
    )


def _srodowisko(katalog: Path, *operacje: Operacja[Dane, Wynik, object, object]) -> Srodowisko:
    modul = types.ModuleType("rdzen_probny")
    # Słownik modułu zamiast przypisania atrybutu, bo `ModuleType` nie deklaruje pól.
    modul.__dict__["OPERACJE"] = operacje
    return Srodowisko(
        rejestr=Rejestr(moduly=(modul,)),
        zegar=Zegar(staly=CHWILA),
        porty=lambda _config: atrapy_portow(),
        nowe_id=lambda: f"{1:032x}",
        katalog_danych=katalog,
        baza=baza_firmy,
    )


def _firma(katalog: Path) -> Path:
    katalog.mkdir()
    config = katalog / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "eliczydlo.db"\n', encoding="utf-8")
    conn = otworz(baza_firmy(config))
    try:
        migruj(conn, teraz=CHWILA)
    finally:
        conn.close()
    return config


def _polacz(config: Path) -> sqlite3.Connection:
    return otworz(baza_firmy(config), tylko_odczyt=True)


def _stan(config: Path, n: int) -> str:
    conn = _polacz(config)
    try:
        wiersz = conn.execute("SELECT stan FROM wykonanie_operacji WHERE id_polecenia = ?", (f"{n:032x}",)).fetchone()
    finally:
        conn.close()
    assert wiersz is not None
    return str(wiersz[0])


def _liczba_wierszy(config: Path) -> int:
    conn = _polacz(config)
    try:
        (liczba,) = conn.execute("SELECT COUNT(*) FROM wykonanie_operacji").fetchone()
    finally:
        conn.close()
    return int(liczba)


def test_r7_dwie_firmy_w_rejestrze_po_jednym_zadaniu_oba_wykonane(tmp_path: Path) -> None:
    firma_a = _firma(tmp_path / "a")
    firma_b = _firma(tmp_path / "b")
    stop = threading.Event()
    wywolania: list[str] = []
    op = _atrapa(stop, wywolania)
    sr = _srodowisko(tmp_path, op)
    zlec(sr, Zlecenie(config=firma_a, wykonawca=WYKONAWCA, op=op, dane=Dane("1", False), id_polecenia=f"{1:032x}"))
    zlec(sr, Zlecenie(config=firma_b, wykonawca=WYKONAWCA, op=op, dane=Dane("2", True), id_polecenia=f"{2:032x}"))

    # Rejestr podaje obie firmy w jednym przejściu. Sygnał ustawia dopiero zadanie firmy B, więc A idzie pierwsza.
    wykonuj_zadania(lambda: (firma_a, firma_b), stop, sr)

    assert wywolania == ["1", "2"]
    assert _stan(firma_a, 1) == "wykonane"
    assert _stan(firma_b, 2) == "wykonane"
    # Każdy wynik ląduje w bazie swojej firmy, a nie w cudzej.
    assert _liczba_wierszy(firma_a) == 1
    assert _liczba_wierszy(firma_b) == 1
