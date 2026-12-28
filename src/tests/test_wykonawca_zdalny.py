"""Wykonawca na serwerze (`eliczydlo zdalnie`): protokół, odmowy, kopia.

Testy biegną na bazie testowej z fikcyjnym podmiotem (NIP 1122003017 ma
poprawną sumę kontrolną), nigdy na kopii prawdziwej bazy. Większość woła
`wykonawca_zdalny.uruchom` w procesie testu na strumieniach w pamięci;
kopia przez rurę i odporność na `SSH_ORIGINAL_COMMAND` idą prawdziwym
procesem potomnym (`python -m eliczydlo zdalnie`).

Kształty odpowiedzi to kształty z protokołu: jedna linia nagłówka (kodek),
potem, tylko dla `kopia` i `plik`, surowe bajty o długości i SHA-256 z
nagłówka."""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import uuid
from datetime import date
from pathlib import Path
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from eliczydlo import __version__
from eliczydlo.core import db
from eliczydlo.klienci import polecenia, wykonawca_zdalny, zdalne_kodek as kodek
from eliczydlo.klienci.wykonawca_zdalny import (
    KOD_ARGUMENTY,
    KOD_BRAK_POTWIERDZENIA,
    KOD_COMMAND_ID_ZREALIZOWANY,
    KOD_KOPIA_NIEAKTUALNA,
    KOD_NIEZNANA_FUNKCJA,
    KOD_PLIK_BRAK,
    KOD_PLIK_POZA_KORZENIAMI,
    KOD_PODMIOT,
    KOD_ROZJAZD_WERSJI,
    KOD_SEKRET_W_CONFIGU,
    KOD_WYJATEK,
    KOD_ZADANIE_ZA_DUZE,
    KOD_ZLE_ZADANIE,
)
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

SRC = Path(__file__).resolve().parents[1]
KORZEN_REPO = SRC.parent
IBAN_TESTOWY = "PL61109010140000071219812874"
KWOTA_POUFNA = "123456.78"


def _config(
    ekstra: str = "",
    sekrety: str = "",
) -> str:
    return (
        '[baza]\nmigracja_przy_starcie = false\n\n[harmonogram]\nsystem = "schtasks"\n\n'
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        '[podatnik]\nimie = "Jan"\nnazwisko = "Testowy"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-04-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[backup]\nzrzuty_katalog_lokalny = "dane/backup"\n'
        f"{sekrety}{ekstra}"
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane" / "eksport").mkdir(parents=True)
    (tmp_path / "biezace").mkdir()
    (tmp_path / "config.toml").write_text(_config(), encoding="utf-8")
    polaczenie = db.polacz(tmp_path / "dane" / "k.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie, nip=NIP_TESTOWY, nazwa="Testowa")
    polaczenie.close()
    return tmp_path


def _migracje() -> list[str]:
    return sorted(p.stem for p in db.dostepne_migracje())


def _naglowek_i_bajty(dane: bytes) -> tuple[dict[str, Any], bytes]:
    linia, _, reszta = dane.partition(b"\n")
    naglowek = kodek.z_json(linia.decode("utf-8"))
    assert isinstance(naglowek, dict)
    return naglowek, reszta


def wywolaj(repo: Path, zadanie: dict[str, Any] | None, *, surowe: bytes | None = None) -> tuple[int, dict[str, Any], bytes]:
    we = io.BytesIO(surowe if surowe is not None else kodek.do_json(zadanie).encode("utf-8"))
    wy = io.BytesIO()
    kod = wykonawca_zdalny.uruchom(sciezka_config=repo / "config.toml", wejscie=we, wyjscie=wy)
    naglowek, reszta = _naglowek_i_bajty(wy.getvalue())
    return kod, naglowek, reszta


def _zgodnosc() -> dict[str, Any]:
    return {
        "wersja_programu": __version__,
        "migracje": _migracje(),
        "skrot_rejestru": kodek.skrot_rejestru(),
    }


def _kopia(repo: Path, podmiot: str = NIP_TESTOWY) -> tuple[dict[str, Any], bytes]:
    kod, naglowek, bajty = wywolaj(repo, {"op": "kopia", "podmiot": podmiot, **_zgodnosc()})
    assert kod == 0
    assert naglowek["ok"] is True, naglowek
    return naglowek, bajty


def _znacznik(repo: Path) -> str:
    znacznik = _kopia(repo)[0]["znacznik"]
    assert isinstance(znacznik, str)
    return znacznik


def _wykonaj(
    repo: Path,
    nazwa: str,
    *,
    argumenty: tuple[Any, ...] = (),
    nazwane: dict[str, Any] | None = None,
    command_id: str | None = None,
    wersja_kopii: str | None = "AKTUALNA",
    podmiot: str = NIP_TESTOWY,
    zgodnosc: dict[str, Any] | None = None,
    potwierdzenie: bool = False,
    powod: str = "test",
) -> tuple[int, dict[str, Any]]:
    if wersja_kopii == "AKTUALNA":
        wersja_kopii = _znacznik(repo)
    zadanie = {
        "op": "wykonaj",
        "podmiot": podmiot,
        "nazwa": nazwa,
        "argumenty": list(argumenty),
        "nazwane": nazwane or {},
        "command_id": command_id or str(uuid.uuid4()),
        "wersja_kopii": wersja_kopii,
        "powod": powod,
        "potwierdzenie": potwierdzenie,
        **(zgodnosc if zgodnosc is not None else _zgodnosc()),
    }
    kod, naglowek, _ = wywolaj(repo, zadanie)
    return kod, naglowek


def _dziennik_wierszy(repo: Path) -> int:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    try:
        return int(conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0])
    finally:
        conn.close()


def _dziennik_command(repo: Path, command_id: str) -> int:
    conn = sqlite3.connect(repo / "dane" / "k.db")
    try:
        return int(conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE command_id = ?", (command_id,)).fetchone()[0])
    finally:
        conn.close()


def _dziennik_adaptera(repo: Path, command_id: str) -> int:
    """Wpisy dziennika polecenia poza rezerwacją i zakończeniem wykonawcy."""
    conn = sqlite3.connect(repo / "dane" / "k.db")
    try:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM dziennik_zdarzen WHERE command_id = ? AND operacja NOT LIKE 'zdalne.%'",
                (command_id,),
            ).fetchone()[0]
        )
    finally:
        conn.close()


def _odmowa(naglowek: dict[str, Any], kod: str) -> None:
    assert naglowek["ok"] is False, naglowek
    assert naglowek["kod"] == kod, naglowek
    assert isinstance(naglowek["wyjatek"], BaseException)


# --- wersja, podmioty, stan ---------------------------------------------------


def test_wersja_oddaje_wersje_programu_migracje_i_skrot_rejestru(repo: Path) -> None:
    kod, naglowek, reszta = wywolaj(repo, {"op": "wersja"})
    assert kod == 0 and reszta == b""
    assert naglowek == {
        "ok": True,
        "op": "wersja",
        "wersja_programu": __version__,
        "migracje": _migracje(),
        "skrot_rejestru": kodek.skrot_rejestru(),
    }


def test_kopia_i_wykonaj_odmawiaja_przy_innym_skrocie_rejestru(repo: Path) -> None:
    rozjazd = {**_zgodnosc(), "skrot_rejestru": "0" * 12}
    kod, naglowek, _ = wywolaj(repo, {"op": "kopia", "podmiot": NIP_TESTOWY, **rozjazd})
    _odmowa(naglowek, KOD_ROZJAZD_WERSJI)
    assert "różne kompilacje" in str(naglowek["wyjatek"])
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", zgodnosc=rozjazd)
    _odmowa(naglowek, KOD_ROZJAZD_WERSJI)


def test_stare_okno_bez_skrotu_rejestru_dostaje_odmowe_z_prosba_o_aktualizacje(repo: Path) -> None:
    bez_skrotu = {k: v for k, v in _zgodnosc().items() if k != "skrot_rejestru"}
    _, naglowek, reszta = wywolaj(repo, {"op": "kopia", "podmiot": NIP_TESTOWY, **bez_skrotu})
    _odmowa(naglowek, KOD_ROZJAZD_WERSJI)
    assert reszta == b""
    assert "zaktualizuj program" in str(naglowek["wyjatek"])
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", zgodnosc=bez_skrotu)
    _odmowa(naglowek, KOD_ROZJAZD_WERSJI)
    assert "zaktualizuj program" in str(naglowek["wyjatek"])


def test_podmioty_oddaje_liste_z_configu_i_rejestru(repo: Path) -> None:
    kod, naglowek, _ = wywolaj(repo, {"op": "podmioty"})
    assert kod == 0 and naglowek["ok"] is True
    assert [p.entity_id for p in naglowek["wynik"]] == [NIP_TESTOWY]


def test_stan_oddaje_wpisy_dziennika_z_command_id_bez_danych(repo: Path) -> None:
    command_id = str(uuid.uuid4())
    _, wynik = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
    assert wynik["ok"] is True
    kod, naglowek, _ = wywolaj(repo, {"op": "stan", "podmiot": NIP_TESTOWY, "command_id": command_id})
    assert kod == 0 and naglowek["ok"] is True
    wpisy = naglowek["wpisy"]
    assert len(wpisy) == _dziennik_command(repo, command_id) >= 1
    assert set(wpisy[0]) == {"id", "ts", "operacja", "encja", "encja_id", "source", "reason"}
    assert {w["source"] for w in wpisy} == {"gui"}
    assert {w["reason"] for w in wpisy} == {"test"}
    _, pusty, _ = wywolaj(repo, {"op": "stan", "podmiot": NIP_TESTOWY, "command_id": str(uuid.uuid4())})
    assert pusty["wpisy"] == []


# --- kopia ------------------------------------------------------------------


def _bez_transakcji(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.isolation_level = None
    return conn


def _tabele(sciezka: Path) -> dict[str, int]:
    conn = sqlite3.connect(f"{sciezka.as_uri()}?mode=ro", uri=True)
    try:
        nazwy = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in nazwy}
    finally:
        conn.close()


def test_kopia_jest_spojna_i_nie_zostawia_sladu(repo: Path, tmp_path: Path) -> None:
    assert _wykonaj(
        repo, "dodaj_rachunek", nazwane={"wlasciciel_nazwa": "Testowa", "iban": IBAN_TESTOWY, "waluta": "PLN"}
    )[1]["ok"]
    wierszy_przed = _dziennik_wierszy(repo)
    naglowek, bajty = _kopia(repo)
    assert _dziennik_wierszy(repo) == wierszy_przed
    assert not (repo / "dane" / "backup").exists()
    assert naglowek["op"] == "kopia"
    assert naglowek["wersja_programu"] == __version__
    assert naglowek["migracje"] == _migracje()
    assert naglowek["rozmiar"] == len(bajty)
    assert naglowek["sha256"] == hashlib.sha256(bajty).hexdigest()
    assert naglowek["config_toml"] == (repo / "config.toml").read_text(encoding="utf-8")
    plik = tmp_path / "odebrana.db"
    plik.write_bytes(bajty)
    assert _tabele(plik) == _tabele(repo / "dane" / "k.db")
    kopia = sqlite3.connect(f"{plik.as_uri()}?mode=ro", uri=True)
    try:
        assert kopia.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert kopia.execute("SELECT MAX(id) FROM dziennik_zdarzen").fetchone()[0] == naglowek["max_id_dziennika"]
        assert wykonawca_zdalny.znacznik_swiezosci(_bez_transakcji(kopia)) == naglowek["znacznik"]
    finally:
        kopia.close()
    zywa = wykonawca_zdalny._otworz_do_odczytu(repo / "dane" / "k.db")
    try:
        assert wykonawca_zdalny.znacznik_swiezosci(zywa) == naglowek["znacznik"]
    finally:
        zywa.close()


def test_kopia_przez_rure_procesu_przechodzi_bajt_w_bajt(repo: Path, tmp_path: Path) -> None:
    # Bajty, które rura tekstowa by zmieniła: CRLF, NUL, wszystkie wartości 0-255 i dużo losowych.
    blob = b"\r\n" * 5000 + bytes(range(256)) * 400 + os.urandom(400_000) + b"\x1a\x00\r"
    conn = sqlite3.connect(repo / "dane" / "k.db")
    conn.execute("CREATE TABLE proba_blob (id INTEGER PRIMARY KEY, b BLOB NOT NULL)")
    conn.execute("INSERT INTO proba_blob (b) VALUES (?)", (blob,))
    conn.commit()
    conn.close()
    zadanie = kodek.do_json({"op": "kopia", "podmiot": NIP_TESTOWY, **_zgodnosc()}).encode("utf-8")
    wynik = subprocess.run(
        [sys.executable, "-m", "eliczydlo", "--config", str(repo / "config.toml"), "zdalnie"],
        input=zadanie,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONPATH": str(SRC)},
        check=False,
        timeout=120,
    )
    assert wynik.returncode == 0, wynik.stderr.decode("utf-8", "replace")
    naglowek, bajty = _naglowek_i_bajty(wynik.stdout)
    assert naglowek["ok"] is True
    assert len(bajty) == naglowek["rozmiar"] > 400_000
    assert hashlib.sha256(bajty).hexdigest() == naglowek["sha256"]
    plik = tmp_path / "z_rury.db"
    plik.write_bytes(bajty)
    kopia = sqlite3.connect(f"{plik.as_uri()}?mode=ro", uri=True)
    try:
        assert kopia.execute("SELECT b FROM proba_blob").fetchone()[0] == blob
        assert kopia.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    finally:
        kopia.close()
    assert wynik.stderr == b""


def test_kopia_odmawia_przy_rozjezdzie_wersji_i_nieznanym_podmiocie(repo: Path) -> None:
    _, naglowek, reszta = wywolaj(repo, {"op": "kopia", "podmiot": NIP_TESTOWY, "wersja_programu": "9.9.9", "migracje": _migracje(), "skrot_rejestru": kodek.skrot_rejestru()})
    _odmowa(naglowek, KOD_ROZJAZD_WERSJI)
    assert reszta == b""
    _, naglowek, _ = wywolaj(repo, {"op": "kopia", "podmiot": NIP_TESTOWY, "wersja_programu": __version__, "migracje": _migracje()[:-1], "skrot_rejestru": kodek.skrot_rejestru()})
    _odmowa(naglowek, KOD_ROZJAZD_WERSJI)
    _, naglowek, _ = wywolaj(repo, {"op": "kopia", "podmiot": "1132988888", **_zgodnosc()})
    _odmowa(naglowek, KOD_PODMIOT)


def test_kopia_podmiotu_z_rejestru_niesie_jego_config(dwa_podmioty_jdg_i_spolka: Any, tmp_path: Path) -> None:
    jdg, spolka = dwa_podmioty_jdg_i_spolka.jdg, dwa_podmioty_jdg_i_spolka.spolka
    we = io.BytesIO(kodek.do_json({"op": "kopia", "podmiot": spolka.entity_id, **_zgodnosc()}).encode("utf-8"))
    wy = io.BytesIO()
    kod = wykonawca_zdalny.uruchom(sciezka_config=jdg.plik_config, wejscie=we, wyjscie=wy)
    naglowek, bajty = _naglowek_i_bajty(wy.getvalue())
    assert kod == 0 and naglowek["ok"] is True, naglowek
    assert naglowek["config_toml"] == spolka.plik_config.read_text(encoding="utf-8")
    assert naglowek["config_toml"] != jdg.plik_config.read_text(encoding="utf-8")
    assert hashlib.sha256(bajty).hexdigest() == naglowek["sha256"]
    # Bajty to baza spółki, a nie JDG: tabela `podmiot` ma jeden wiersz, a jego identyfikatorem jest NIP.
    kopia = tmp_path / "kopia.db"
    kopia.write_bytes(bajty)
    conn = sqlite3.connect(kopia)
    try:
        assert conn.execute("SELECT entity_id FROM podmiot").fetchall() == [(spolka.entity_id,)]
    finally:
        conn.close()


# --- idempotencja i świeżość -----------------------------------------------


def test_ponowienie_tego_samego_command_id_daje_odmowe_bez_drugiego_skutku(repo: Path) -> None:
    command_id = str(uuid.uuid4())
    _, pierwszy = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
    assert pierwszy["ok"] is True
    wpisow = _dziennik_command(repo, command_id)
    wierszy = _dziennik_wierszy(repo)
    assert wpisow >= 1
    _, drugi = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
    _odmowa(drugi, KOD_COMMAND_ID_ZREALIZOWANY)
    assert _dziennik_command(repo, command_id) == wpisow
    assert _dziennik_wierszy(repo) == wierszy


def test_zapis_po_cudzym_zapisie_to_kopia_nieaktualna(repo: Path) -> None:
    stary = _znacznik(repo)
    assert _wykonaj(repo, "sprawdz_integralnosc_bazy")[1]["ok"] is True
    wierszy = _dziennik_wierszy(repo)
    drugi = str(uuid.uuid4())
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=drugi, wersja_kopii=stary)
    _odmowa(naglowek, KOD_KOPIA_NIEAKTUALNA)
    assert _dziennik_wierszy(repo) == wierszy
    assert _dziennik_command(repo, drugi) == 0


def test_zapis_bez_znacznika_kopii_jest_odrzucony(repo: Path) -> None:
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", wersja_kopii=None)
    _odmowa(naglowek, KOD_ZLE_ZADANIE)


# --- wysyłka do KSeF wymaga potwierdzenia ------------------------------------


def _podstaw_wystawienie(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Zastępuje adapter wystawienia obserwatorem o tej samej sygnaturze:
    prawdziwe wystawienie poszłoby do KSeF."""
    import functools

    wywolania: list[dict[str, Any]] = []
    oryginal = polecenia.wystaw_fakture_z_formularza

    @functools.wraps(oryginal)
    def obserwator(*args: Any, **kwargs: Any) -> str:
        wywolania.append(kwargs)
        return "wystawiono"

    monkeypatch.setattr(polecenia, "wystaw_fakture_z_formularza", obserwator)
    return wywolania


_NAZWANE_FAKTURY: dict[str, Any] = {
    "rok": 2026,
    "nabywca_nip": "1122003158",
    "srodowisko": "test",
    "pola": {},
    "pozycje": [],
}


def test_zapis_nieodwracalny_bez_potwierdzenia_jest_odrzucona_przed_jakimkolwiek_krokiem(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wywolania = _podstaw_wystawienie(monkeypatch)
    command_id = str(uuid.uuid4())
    wierszy = _dziennik_wierszy(repo)
    # Żądanie zepsute też gdzie indziej (rozjazd wersji, brak znacznika kopii):
    # odmowa potwierdzenia wyprzedza każdy inny krok.
    _, naglowek = _wykonaj(
        repo,
        "wystaw_fakture_z_formularza",
        nazwane=_NAZWANE_FAKTURY,
        command_id=command_id,
        wersja_kopii=None,
        zgodnosc={"wersja_programu": "0.0.0", "migracje": [], "skrot_rejestru": kodek.skrot_rejestru()},
        potwierdzenie=False,
    )
    _odmowa(naglowek, KOD_BRAK_POTWIERDZENIA)
    assert wywolania == []
    assert _dziennik_wierszy(repo) == wierszy
    assert _dziennik_command(repo, command_id) == 0


def test_zapis_nieodwracalny_z_potwierdzeniem_przechodzi_do_adaptera(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wywolania = _podstaw_wystawienie(monkeypatch)
    _, naglowek = _wykonaj(
        repo, "wystaw_fakture_z_formularza", nazwane=_NAZWANE_FAKTURY, potwierdzenie=True
    )
    assert naglowek["ok"] is True, naglowek
    assert naglowek["wynik"] == "wystawiono"
    assert len(wywolania) == 1
    assert wywolania[0]["nabywca_nip"] == "1122003158"


def test_potwierdzenie_musi_byc_wartoscia_logiczna_a_brak_klucza_to_zle_zadanie(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wywolania = _podstaw_wystawienie(monkeypatch)
    for zla in ("tak", 1, None):
        _, naglowek = _wykonaj(
            repo, "wystaw_fakture_z_formularza", nazwane=_NAZWANE_FAKTURY, potwierdzenie=zla  # type: ignore[arg-type]
        )
        _odmowa(naglowek, KOD_ZLE_ZADANIE)
    zadanie = {
        "op": "wykonaj",
        "podmiot": NIP_TESTOWY,
        "nazwa": "wystaw_fakture_z_formularza",
        "argumenty": [],
        "nazwane": _NAZWANE_FAKTURY,
        "command_id": str(uuid.uuid4()),
        "wersja_kopii": _znacznik(repo),
        "powod": "test",
        **_zgodnosc(),
    }
    _, bez_klucza, _ = wywolaj(repo, zadanie)
    _odmowa(bez_klucza, KOD_ZLE_ZADANIE)
    assert wywolania == []


def test_potwierdzenie_nie_jest_potrzebne_zapisom_zwyklym(repo: Path) -> None:
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", potwierdzenie=False)
    assert naglowek["ok"] is True, naglowek


def test_lista_wymagajacych_potwierdzenia_to_zapisy_z_klientem_http_i_nieodwracalne_bez_klienta() -> None:
    import inspect

    from eliczydlo.klienci import zdalne

    # Adapter z klientem sieciowym (`http`, `client` albo `klient`) może wyjść poza program. Zbiór liczy się
    # z sygnatur, a nie z ręcznej listy, więc nowy taki zapis bez potwierdzenia nie przejdzie po cichu.
    sieciowe = {
        nazwa
        for nazwa in zdalne.ZAPISY
        if {"http", "client", "klient"} & set(inspect.signature(getattr(polecenia, nazwa)).parameters)
    }
    assert zdalne.WYMAGAJA_POTWIERDZENIA <= set(zdalne.ZAPISY)
    # Każdy zapis z dołożonym klientem w `dokladane_na_serwerze` musi mieć taki klient w sygnaturze.
    assert {nazwa for nazwa, opis in zdalne.ZAPISY.items() if opis.dokladane_na_serwerze} <= sieciowe
    # Sieciowe bez potwierdzenia: odczyty z NBP, GUS, VIES, KSeF i rejestrów, zapisy potwierdzeń stawki
    # i kursu w bazie oraz wysyłka do środowiska testowego e-Deklaracji. Każdy z nich świadomie bez potwierdzenia.
    assert sieciowe - zdalne.WYMAGAJA_POTWIERDZENIA == {
        "sprawdz_kontrahenta",
        "pobierz_kurs_nbp",
        "rozstrzygnij_probe_ksef",
        # Sprawdzenie identyfikatorów zbiorczych tylko odczytuje stan z KSeF, więc bez potwierdzenia jak pobranie.
        "wykonaj_ksef_zbiorcze",
        # Dopytanie o status wysyłki JPK tylko odczytuje stan z bramki i nic nie składa, więc bez potwierdzenia jak rozstrzyganie próby KSeF.
        "dopytaj_status_jpk",
        # Wniosek o certyfikat KSeF nie wysyła dokumentu; czy ma wymagać potwierdzenia, decyduje właściciel.
        "wniosek_certyfikat_ksef",
        "wykonaj_ksef_pull",
        "sprawdz_rachunek_dostawcy",
        "uzupelnij_kurs_zakupu",
        "uzupelnij_kurs_sprzedazy",
        "sprawdz_kontrahenta_gus",
        "sprawdz_vies_kontrahenta",
        "potwierdz_kurs_malego_podatnika",
        "potwierdz_stawke_cit",
        "zapisz_kurs_roku_art38ae_cit",
        "wyslij_zeznanie_testowo_edeklaracje",
        "sprawdz_status_zeznania_testowo_edeklaracje",
        "wyslij_zeznanie_testowo_edeklaracje_z_konfiguracji",
    }
    # Zapisy bez klienta sieciowego, które wymagają potwierdzenia: zamknięcia, usunięcia strat i odliczeń,
    # anulowania, cofnięcia i storna, czyli skutek w księgach albo w rejestrze VAT.
    assert zdalne.WYMAGAJA_POTWIERDZENIA - sieciowe == {
        "zamknij_miesiac",
        "zamknij_rok",
        "zamknij_okres",
        "zamknij_probe_jpk",
        "rozstrzygnij_probe_ksef_recznie",
        "odrzuc_numer_zajety",
        "usun_odliczenie_straty",
        "usun_odliczenie_straty_cit8",
        "usun_strate_cit8",
        "usun_strate",
        # Usunięcie okresu obrotowego zmienia ciągłość okresów roku, a ponowne założenie daje nowy okres, więc potwierdza się je przed zapisem.
        "usun_okres_obrotowy",
        "usun_raport_kasy",
        "usun_pozyczke_wspolnika",
        "storno_raportu_kasy",
        "cofnij_zaplate_kasowa",
        # Cofnięcie zapłaty gotówką zmienia koszt w KPiR i zapis dziennika, tak jak cofnięcie zapłaty kasowej.
        "cofnij_zaplate_bez_rachunku",
        "wycofaj_czynnosc_cywilnoprawna",
        # Usunięcie ostatniej kartoteki CIT nie ma cofnięcia w programie (brak odczytu `dane_przed` i ścieżki
        # odtworzenia), więc potwierdza się je przed zapisem jak usunięcie strat i okresu obrotowego.
        "usun_profil_cit",
        "wycofaj_remanent_miesieczny",
        "zasiej_plan_kont",
        "stornuj_dekret",
        # Wycofanie wiersza VAT zakupu zdejmuje go z rejestru, z którego liczy się JPK.
        "wycofaj_wiersz_vat_zakupu",
        "uzupelnij_dowod_dekretu",
        # Wycena zobowiązań zapisuje różnice kursowe w księgach i ewidencji CIT, a cofnięcie wyceny to ich storno.
        "wycen_zobowiazania_walutowe",
        "cofnij_wycene_zobowiazania",
        "anuluj_dokument_wewnetrzny",
        "anuluj_przemieszczenie",
        "anuluj_call_off",
        "anuluj_zdarzenie_call_off",
        "ustanie_wylaczenia",
        "korekta_przeksztalcenia",
        "usun_nabycie_ue",
        "wycofaj_dowod_ue",
        "wycofaj_zakup_poza_ksef",
        # Odnotowanie korekty call-off zmienia pozycje CO w informacjach VAT-UE, od których liczy się kolejna korekta.
        "odnotuj_korekte_call_off_vat_ue",
    }


def test_command_id_musi_byc_kanonicznym_uuid(repo: Path) -> None:
    for zly in ("", "abc", str(uuid.uuid4()).upper(), "x" * 36):
        _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=zly or "-")
        _odmowa(naglowek, KOD_ZLE_ZADANIE)


def _atrapa_bialej_listy(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "subject": {
                        "name": "Gmina Testowa",
                        "statusVat": "Czynny",
                        "workingAddress": "ul. Urzędowa 5, 00-002 Testowo",
                        "accountNumbers": [],
                    }
                }
            },
        )

    oryginal = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: oryginal(transport=httpx.MockTransport(handler)))


def test_zapis_bez_wpisu_w_dzienniku_zmienia_znacznik_a_max_id_nie(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dowód, że `max(id)` dziennika nie wystarcza: `sprawdz_kontrahenta` zapisuje
    `kontrahenci_cache` i nie zostawia wpisu w `dziennik_zdarzen`."""
    przed, _ = _kopia(repo)
    _atrapa_bialej_listy(monkeypatch)
    command_id = str(uuid.uuid4())
    _, wynik = _wykonaj(
        repo,
        "sprawdz_kontrahenta",
        argumenty=("1111111111", date(2026, 8, 26)),
        command_id=command_id,
        wersja_kopii=przed["znacznik"],
    )
    assert wynik["ok"] is True, wynik
    assert wynik["wynik"].znaleziony is True
    # adapter nie zostawił wpisu; są tylko wpisy samego wykonawcy (rezerwacja i zakończenie)
    assert _dziennik_command(repo, command_id) == 2
    assert _dziennik_adaptera(repo, command_id) == 0
    po, _ = _kopia(repo)
    assert po["znacznik"] != przed["znacznik"]
    # a kolejny zapis na starej kopii jest odrzucony, mimo że dziennik się nie ruszył
    _, odmowa = _wykonaj(repo, "sprawdz_integralnosc_bazy", wersja_kopii=przed["znacznik"])
    _odmowa(odmowa, KOD_KOPIA_NIEAKTUALNA)


def test_znacznik_widzi_zmiane_w_miejscu_i_nie_zalezy_od_ukladu_pliku(repo: Path) -> None:
    sciezka = repo / "dane" / "k.db"

    def znacznik() -> str:
        c = wykonawca_zdalny._otworz_do_odczytu(sciezka)
        try:
            return wykonawca_zdalny.znacznik_swiezosci(c)
        finally:
            c.close()

    conn = sqlite3.connect(sciezka)
    conn.execute("CREATE TABLE t (k TEXT, v TEXT)")
    conn.executemany("INSERT INTO t VALUES (?, ?)", [("a", "1"), ("b", "2")])
    conn.commit()
    bazowy = znacznik()
    conn.execute("UPDATE t SET v = '3' WHERE k = 'b'")
    conn.commit()
    zmieniony = znacznik()
    assert zmieniony != bazowy
    conn.execute("UPDATE t SET v = '2' WHERE k = 'b'")
    conn.commit()
    assert znacznik() == bazowy
    # to samo po VACUUM (przenumerowanie rowid) i po wstawieniu w innej kolejności
    conn.execute("DELETE FROM t WHERE k = 'a'")
    conn.execute("INSERT INTO t VALUES ('a', '1')")
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    assert znacznik() == bazowy


# --- wykonaj: listy, argumenty, ścieżki ---------------------------------------


def test_funkcja_spoza_list_i_odczyt_lokalny_to_odmowa_bez_dotkniecia_bazy(repo: Path) -> None:
    wierszy = _dziennik_wierszy(repo)
    for nazwa in ("os.system", "__import__", "exec", "pobierz_dziennik", "wystaw_fakture", "polacz", "_zawiera_sciezke"):
        _, naglowek = _wykonaj(repo, nazwa, wersja_kopii=None)
        _odmowa(naglowek, KOD_NIEZNANA_FUNKCJA)
    _, naglowek = _wykonaj(repo, "pobierz_dziennik", nazwane={"x": 1}, wersja_kopii=None)
    _odmowa(naglowek, KOD_NIEZNANA_FUNKCJA)
    assert _dziennik_wierszy(repo) == wierszy


def test_rozjazd_wersji_w_wykonaj(repo: Path) -> None:
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", zgodnosc={"wersja_programu": "0.0.1", "migracje": _migracje(), "skrot_rejestru": kodek.skrot_rejestru()})
    _odmowa(naglowek, KOD_ROZJAZD_WERSJI)


@pytest.mark.parametrize(
    "nazwane",
    [
        {"kontekst": None},
        {"cfg": None},
        {"conn": None},
        {"client": None},
        {"nieistniejacy": 1},
    ],
)
def test_koperty_i_klienta_dokłada_serwer_nieznane_argumenty_odmowa(repo: Path, nazwane: dict[str, Any]) -> None:
    _, naglowek = _wykonaj(repo, "sprawdz_kontrahenta", argumenty=("1111111111", date(2026, 8, 26)), nazwane=nazwane)
    _odmowa(naglowek, KOD_ARGUMENTY)


def test_brak_wymaganego_argumentu_to_odmowa_przed_baza(repo: Path) -> None:
    wierszy = _dziennik_wierszy(repo)
    _, naglowek = _wykonaj(repo, "dodaj_rachunek", nazwane={"wlasciciel_nazwa": "Testowa"})
    _odmowa(naglowek, KOD_ARGUMENTY)
    assert _dziennik_wierszy(repo) == wierszy


def test_sciezka_w_argumencie_niebedacym_plikiem_serwera_to_odmowa(repo: Path) -> None:
    _, naglowek = _wykonaj(
        repo, "dodaj_rachunek", nazwane={"wlasciciel_nazwa": "Testowa", "iban": IBAN_TESTOWY, "nazwa_banku": Path("/etc/passwd")}
    )
    _odmowa(naglowek, KOD_ARGUMENTY)
    _, naglowek = _wykonaj(
        repo, "dodaj_rachunek", nazwane={"wlasciciel_nazwa": "Testowa", "iban": IBAN_TESTOWY, "nazwa_banku": [Path("/etc/passwd")]}
    )
    _odmowa(naglowek, KOD_ARGUMENTY)


def test_zaloz_podmiot_przez_laczo_to_odmowa_przed_adapterem(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Katalog nowego podmiotu leży na maszynie okna, przed łączem i przed bazą: wykonawca
    odmawia, zanim wywoła adapter, i nic nie trafia do dziennika."""
    wywolania: list[tuple[Any, ...]] = []

    def atrapa(*args: Any, **kwargs: Any) -> None:
        wywolania.append(args)

    monkeypatch.setattr(polecenia, "zaloz_podmiot", atrapa)
    wierszy = _dziennik_wierszy(repo)
    _, naglowek = _wykonaj(
        repo,
        "zaloz_podmiot",
        argumenty=(repo / "nowy",),
        nazwane={
            "nip": NIP_TESTOWY,
            "nazwa": "Nowa",
            "data_rozpoczecia": date(2026, 4, 1),
            "forma_prawna": "jdg",
        },
    )
    _odmowa(naglowek, KOD_ARGUMENTY)
    assert "zaloz_podmiot" in str(naglowek["wyjatek"])
    assert wywolania == []
    assert _dziennik_wierszy(repo) == wierszy


def test_zapis_z_bajtami_pliku_i_sciezka_wyniku_z_serwera(repo: Path) -> None:
    kod, naglowek = _wykonaj(repo, "zapisz_plik_zeznania_z_bajtow", argumenty=(2026, "zeznanie.xml", b"<x/>\r\n\x00"))
    assert kod == 0 and naglowek["ok"] is True, naglowek
    sciezka = naglowek["wynik"]
    assert Path(sciezka).resolve().is_relative_to((repo / "biezace").resolve())
    assert Path(sciezka).read_bytes() == b"<x/>\r\n\x00"


def test_argument_plikowy_z_bajtami_zastepuje_wywolanie_odmowa_dla_oryginalu(repo: Path) -> None:
    _, naglowek = _wykonaj(repo, "zarejestruj_zalacznik_roczny", argumenty=(str(repo / "biezace" / "a.pdf"),))
    _odmowa(naglowek, KOD_ARGUMENTY)
    assert "zarejestruj_zalacznik_roczny_z_bajtow" in str(naglowek["wyjatek"])


def test_sciezka_serwera_argumentu_musi_lezec_w_korzeniu(repo: Path) -> None:
    zrzuty = repo / "dane" / "backup"
    zrzuty.mkdir(parents=True)
    obcy = repo / "obcy.db"
    obcy.write_bytes(b"x")
    for cel in (obcy, repo / "dane" / "k.db", Path("/etc/passwd"), zrzuty / ".." / "k.db", Path("wzgledna.db")):
        _, naglowek = _wykonaj(repo, "wyslij_kopie_do_celow", argumenty=(cel,))
        assert naglowek["ok"] is False, cel
        assert naglowek["kod"] in (KOD_ARGUMENTY, KOD_PLIK_POZA_KORZENIAMI, KOD_PLIK_BRAK), (cel, naglowek)


def test_sciezka_serwera_w_zrzutach_przechodzi_do_adaptera(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zrzuty = repo / "dane" / "backup"
    zrzuty.mkdir(parents=True)
    zrzut = zrzuty / "eliczydlo-1122003017-20260302T100000Z.db"
    zrzut.write_bytes(b"x")
    widziane: list[Path] = []

    def atrapa(cfg, conn, zrzut, *, kontekst):  # noqa: ANN001
        widziane.append(zrzut)
        return ("ok",)

    monkeypatch.setattr(polecenia, "wyslij_kopie_do_celow", atrapa)
    _, naglowek = _wykonaj(repo, "wyslij_kopie_do_celow", argumenty=(zrzut,))
    assert naglowek["ok"] is True, naglowek
    assert widziane == [zrzut.resolve()]


def test_sama_nazwa_zrzutu_jest_dopelniana_katalogiem_zrzutow_serwera(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zrzuty = repo / "dane" / "backup"
    zrzuty.mkdir(parents=True)
    zrzut = zrzuty / "eliczydlo-1122003017-20261202T100000Z.db"
    zrzut.write_bytes(b"x")
    widziane: list[Path] = []

    def atrapa(cfg, conn, zrzut, *, kontekst):  # noqa: ANN001
        widziane.append(zrzut)
        return ("ok",)

    monkeypatch.setattr(polecenia, "wyslij_kopie_do_celow", atrapa)
    _, naglowek = _wykonaj(repo, "wyslij_kopie_do_celow", argumenty=(Path(zrzut.name),))
    assert naglowek["ok"] is True, naglowek
    assert widziane == [zrzut.resolve()]
    for odmowiona in (Path(".."), Path("podkatalog") / zrzut.name, Path("nie-ma.db")):
        _, naglowek = _wykonaj(repo, "wyslij_kopie_do_celow", argumenty=(odmowiona,))
        assert naglowek["ok"] is False, odmowiona
    assert widziane == [zrzut.resolve()]


def test_katalog_probny_wybiera_serwer_a_okno_go_nie_przesyla(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    katalogi: list[Path] = []

    def atrapa(cfg, conn, katalog_probny, *, kontekst):  # noqa: ANN001
        katalogi.append(katalog_probny)
        assert katalog_probny.parent.is_dir()
        return ("ok",)

    monkeypatch.setattr(polecenia, "testuj_odtworzenie_kopii", atrapa)
    _, naglowek = _wykonaj(repo, "testuj_odtworzenie_kopii")
    assert naglowek["ok"] is True, naglowek
    assert len(katalogi) == 1 and katalogi[0].name == "probne"
    assert not katalogi[0].parent.exists(), "katalog próby sprzątany po wywołaniu"
    _, naglowek = _wykonaj(repo, "testuj_odtworzenie_kopii", nazwane={"katalog_probny": Path("/tmp/x")})
    _odmowa(naglowek, KOD_ARGUMENTY)
    assert len(katalogi) == 1


def test_wyjatek_adaptera_wraca_jako_typ_a_nic_nie_zostaje(repo: Path) -> None:
    command_id = str(uuid.uuid4())
    _, naglowek = _wykonaj(
        repo,
        "dodaj_rachunek",
        nazwane={"wlasciciel_nazwa": "Testowa", "iban": "PL00", "waluta": "PLN"},
        command_id=command_id,
    )
    assert naglowek["ok"] is False and naglowek["kod"] == KOD_WYJATEK
    assert isinstance(naglowek["wyjatek"], BaseException)
    # po adapterze zostają tylko wpisy wykonawcy (rezerwacja i zakończenie)
    assert _dziennik_adaptera(repo, command_id) == 0
    assert _dziennik_command(repo, command_id) == 2


def test_odczyt_serwera_nie_wymaga_znacznika_i_nie_zostawia_wpisu(repo: Path) -> None:
    wierszy = _dziennik_wierszy(repo)
    kod, naglowek = _wykonaj(repo, "pobierz_dane_firmy", wersja_kopii=None)
    assert kod == 0 and naglowek["ok"] is True, naglowek
    kod, naglowek = _wykonaj(repo, "pobierz_podmioty_rejestru", wersja_kopii=None)
    assert naglowek["ok"] is True
    assert [p.entity_id for p in naglowek["wynik"]] == [NIP_TESTOWY]
    assert _dziennik_wierszy(repo) == wierszy


# --- plik -------------------------------------------------------------------


def _plik(repo: Path, sciezka: Any) -> tuple[dict[str, Any], bytes]:
    kod, naglowek, bajty = wywolaj(repo, {"op": "plik", "podmiot": NIP_TESTOWY, "plik": sciezka})
    assert kod == 0
    return naglowek, bajty


def test_plik_w_korzeniach_wraca_z_sha256(repo: Path) -> None:
    tresc = b"%PDF-1.7\r\n\x00\xff" * 1000
    for korzen in ("biezace", "dane/eksport"):
        cel = repo / korzen / "faktura.pdf"
        cel.write_bytes(tresc)
        naglowek, bajty = _plik(repo, cel)
        assert naglowek["ok"] is True and naglowek["nazwa"] == "faktura.pdf"
        assert bajty == tresc
        assert naglowek["rozmiar"] == len(tresc)
        assert naglowek["sha256"] == hashlib.sha256(tresc).hexdigest()


def test_plik_poza_korzeniami_przez_kropki_symlink_i_baze_to_odmowa(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    na_zewnatrz = tmp_path_factory.mktemp("zewnatrz") / "tajny.txt"
    na_zewnatrz.write_text("tajne", encoding="utf-8")
    (repo / "biezace" / "dobry.txt").write_text("ok", encoding="utf-8")
    (repo / "biezace" / "link.txt").symlink_to(na_zewnatrz)
    (repo / "biezace" / "katalog_link").symlink_to(na_zewnatrz.parent)
    for cel in (
        repo / "biezace" / ".." / ".." / na_zewnatrz.name,
        repo / "biezace" / "..",
        repo / "biezace" / "link.txt",
        repo / "biezace" / "katalog_link" / "tajny.txt",
        repo / "dane" / "k.db",
        repo / "config.toml",
        na_zewnatrz,
        Path("/etc/passwd"),
    ):
        naglowek, bajty = _plik(repo, cel)
        assert naglowek["ok"] is False and naglowek["kod"] in (KOD_PLIK_POZA_KORZENIAMI, KOD_PLIK_BRAK), (cel, naglowek)
        assert bajty == b""
    # symlink kończący się w korzeniu jest dozwolony (decyduje cel po rozwinięciu)
    (repo / "biezace" / "wewnetrzny.txt").symlink_to(repo / "biezace" / "dobry.txt")
    naglowek, bajty = _plik(repo, repo / "biezace" / "wewnetrzny.txt")
    assert naglowek["ok"] is True and bajty == b"ok"


def test_plik_w_korzeniu_bedacym_symlinkiem_jest_oddawany(repo: Path) -> None:
    prawdziwy = repo / "prawdziwy_eksport"
    prawdziwy.mkdir()
    (prawdziwy / "raport.txt").write_text("raport", encoding="utf-8")
    (repo / "dane" / "eksport").rmdir()
    (repo / "dane" / "eksport").symlink_to(prawdziwy)
    naglowek, bajty = _plik(repo, repo / "dane" / "eksport" / "raport.txt")
    assert naglowek["ok"] is True and bajty == b"raport"


def test_plik_odmawia_sciezki_wzglednej_nieistniejacej_i_katalogu(repo: Path) -> None:
    for cel in ("biezace/dobry.txt", repo / "biezace" / "nie_ma.pdf", repo / "biezace", "", 5):
        naglowek, _ = _plik(repo, cel)
        assert naglowek["ok"] is False
        assert naglowek["kod"] in (KOD_PLIK_POZA_KORZENIAMI, KOD_PLIK_BRAK, KOD_ZLE_ZADANIE)


def test_plik_za_duzy(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cel = repo / "biezace" / "duzy.csv"
    cel.write_bytes(b"x" * 2000)
    monkeypatch.setattr(wykonawca_zdalny, "LIMIT_PLIKU", 1000)
    naglowek, bajty = _plik(repo, cel)
    assert naglowek["ok"] is False and naglowek["kod"] == wykonawca_zdalny.KOD_PLIK_ZA_DUZY
    assert bajty == b""


# --- żądanie ----------------------------------------------------------------


def test_zadanie_ponad_limit_to_odmowa(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wykonawca_zdalny, "LIMIT_ZADANIA", 1000)
    _, naglowek, _ = wywolaj(repo, None, surowe=b" " * 1001)
    _odmowa(naglowek, KOD_ZADANIE_ZA_DUZE)
    _, naglowek, _ = wywolaj(repo, {"op": "wersja"}, surowe=None)
    assert naglowek["ok"] is True


@pytest.mark.parametrize(
    "surowe",
    [
        b"",
        b"nie json",
        b'{"op":"wersja"}',  # słownik bez znacznika kodeka
        kodek.do_json({"op": "wersja", "nadmiarowy": 1}).encode(),
        kodek.do_json({"op": "kopia", "podmiot": NIP_TESTOWY}).encode(),
        kodek.do_json({"op": "nieznana"}).encode(),
        kodek.do_json(["op", "wersja"]).encode(),
        b'{"$t":"dict","v":[["op","wersja"],["x",1.5]]}',
        b"[" * 200000,
        b"\xff\xfe",
    ],
)
def test_zle_zadanie_to_odmowa_a_nie_awaria(repo: Path, surowe: bytes) -> None:
    kod, naglowek, _ = wywolaj(repo, None, surowe=surowe)
    assert kod == 0
    _odmowa(naglowek, KOD_ZLE_ZADANIE)


def test_zadanie_ktore_nie_konczy_sie_to_odmowa_po_limicie_czasu(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wykonawca_zdalny, "CZAS_ODCZYTU_S", 1)
    czytanie, pisanie = os.pipe()
    try:
        with os.fdopen(czytanie, "rb") as we:
            wy = io.BytesIO()
            kod = wykonawca_zdalny.uruchom(sciezka_config=repo / "config.toml", wejscie=we, wyjscie=wy)
    finally:
        os.close(pisanie)
    assert kod == 0
    naglowek, _ = _naglowek_i_bajty(wy.getvalue())
    _odmowa(naglowek, KOD_ZLE_ZADANIE)


def test_zerwana_rura_wyjscia_to_kod_1_a_nie_wyjatek(repo: Path) -> None:
    class Zerwana(io.BytesIO):
        def write(self, _dane: Any) -> int:
            raise BrokenPipeError

    kod = wykonawca_zdalny.uruchom(
        sciezka_config=repo / "config.toml",
        wejscie=io.BytesIO(kodek.do_json({"op": "wersja"}).encode()),
        wyjscie=Zerwana(),
    )
    assert kod == 1


# --- proces: nic z SSH_ORIGINAL_COMMAND, nic przez powłokę -----------------------


def _proces(repo: Path, *argv: str, zadanie: bytes = b"", env: dict[str, str] | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "eliczydlo", "--config", str(repo / "config.toml"), *argv],
        input=zadanie,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONPATH": str(SRC), **(env or {})},
        check=False,
        timeout=120,
    )


def test_proces_ignoruje_ssh_original_command_i_nie_uzywa_powloki(repo: Path, tmp_path: Path) -> None:
    ofiara = tmp_path / "zlamane"
    wrogie = f"kopia; touch {ofiara}; $(touch {ofiara})"
    wynik = _proces(
        repo,
        "zdalnie",
        zadanie=kodek.do_json({"op": "wersja"}).encode(),
        env={"SSH_ORIGINAL_COMMAND": wrogie},
    )
    assert wynik.returncode == 0, wynik.stderr
    naglowek, _ = _naglowek_i_bajty(wynik.stdout)
    assert naglowek["op"] == "wersja" and naglowek["ok"] is True
    assert not ofiara.exists()
    assert wynik.stderr == b""


def test_proces_nie_przyjmuje_polecenia_z_argumentow(repo: Path) -> None:
    wynik = _proces(repo, "zdalnie", "kopia", zadanie=kodek.do_json({"op": "wersja"}).encode())
    assert wynik.returncode == 2
    assert wynik.stdout == b""


def test_stdout_adaptera_nie_psuje_protokolu(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    def gadatliwy(cfg, conn, *, kontekst):  # noqa: ANN001
        print("ŚMIECI NA STDOUT")
        print("ŚMIECI NA STDERR", file=sys.stderr)
        return "ok"

    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", gadatliwy)
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy")
    assert naglowek["ok"] is True and naglowek["wynik"] == "ok"
    # Wyjście adaptera nie wycieka ani do stdout, ani do stderr procesu.
    assert capfd.readouterr() == ("", "")


def test_wynik_bez_kodowania_to_odmowa_z_informacja_ze_operacja_poszla(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def zwraca_float(cfg, conn, *, kontekst):  # noqa: ANN001
        return 1.5

    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", zwraca_float)
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy")
    _odmowa(naglowek, wykonawca_zdalny.KOD_WYNIK_NIEPRZESYLALNY)
    assert "został wykonany" in str(naglowek["wyjatek"])


# --- argumenty nie trafiają do logów ---------------------------------------------


def test_kwota_wiersza_43_nie_trafia_do_logu_stderr_ani_dziennika(
    repo: Path, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import logging
    import threading

    xml = repo / "biezace" / "2026" / "deklaracje"
    xml.mkdir(parents=True)
    plik = xml / "pit36l.xml"
    plik.write_bytes(b"<Deklaracja/>")
    with caplog.at_level(logging.DEBUG):
        _, naglowek = _wykonaj(
            repo,
            "wyslij_zeznanie_testowo_edeklaracje",
            argumenty=(plik,),
            nazwane={"kwota_przychodu": KWOTA_POUFNA},
        )
    # adapter został naprawdę wywołany; w tym procesie odmowa bierze się z blokady sieci z conftest, nie z e-Deklaracji
    assert naglowek["ok"] is False and naglowek["kod"] == KOD_WYJATEK
    zrzut = capfd.readouterr()
    assert KWOTA_POUFNA not in caplog.text
    assert KWOTA_POUFNA not in zrzut.out + zrzut.err
    conn = sqlite3.connect(repo / "dane" / "k.db")
    try:
        dziennik = repr(conn.execute("SELECT * FROM dziennik_zdarzen").fetchall())
    finally:
        conn.close()
    assert KWOTA_POUFNA not in dziennik

    # Proces potomny nie ma blokady z conftest, więc jego HTTPS idzie przez proxy na lokalnym gnieździe.
    # Proxy odrzuca CONNECT: test dowodzi, że adapter doszedł do sieci, a nic realnie nie wyszło do bramki MF.
    gniazdo = socket.create_server(("127.0.0.1", 0))
    gniazdo.settimeout(60)
    odebrane: list[bytes] = []

    def proxy_odrzuca() -> None:
        try:
            polaczenie, _ = gniazdo.accept()
        except OSError:
            return
        with polaczenie:
            odebrane.append(polaczenie.recv(65536))
            polaczenie.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")

    watek = threading.Thread(target=proxy_odrzuca, daemon=True)
    watek.start()
    adres_proxy = f"http://127.0.0.1:{gniazdo.getsockname()[1]}"
    for nazwa in ("HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(nazwa, adres_proxy)
    for nazwa in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(nazwa, raising=False)
    try:
        wynik = _proces(
            repo,
            "zdalnie",
            zadanie=kodek.do_json(
                {
                    "op": "wykonaj",
                    "podmiot": NIP_TESTOWY,
                    "nazwa": "wyslij_zeznanie_testowo_edeklaracje",
                    "argumenty": [plik],
                    "nazwane": {"kwota_przychodu": KWOTA_POUFNA},
                    "command_id": str(uuid.uuid4()),
                    "wersja_kopii": _znacznik(repo),
                    "powod": "test",
                    "potwierdzenie": False,
                    **_zgodnosc(),
                }
            ).encode(),
        )
    finally:
        gniazdo.close()
        watek.join(timeout=60)
    assert wynik.returncode == 0, wynik.stderr
    naglowek_procesu, _ = _naglowek_i_bajty(wynik.stdout)
    assert naglowek_procesu["ok"] is False and naglowek_procesu["kod"] == KOD_WYJATEK
    assert odebrane and b"CONNECT test-bramka.edeklaracje.gov.pl:443" in odebrane[0]
    assert KWOTA_POUFNA.encode() not in wynik.stdout + wynik.stderr


# --- config bez sekretów -------------------------------------------------------


def test_config_repo_wzor_serwera_i_fixture_nie_maja_sekretow(repo: Path) -> None:
    import tomllib

    for plik in (KORZEN_REPO / "config.toml", KORZEN_REPO / "deploy" / "config-serwer.toml", repo / "config.toml"):
        with plik.open("rb") as f:
            assert wykonawca_zdalny.klucze_sekretow_w_configu(tomllib.load(f)) == [], plik


def test_wykrywanie_sekretow_w_configu_widzi_zagniezdzone_i_tablice() -> None:
    dane = {
        "backup": {"rclone_haslo": "x", "cele": [{"nazwa": "a", "klucz_api": "k"}]},
        "ksef": {"token": "t", "tryb": ""},
        "web": {"secret": 5, "haslo": ""},
        "sekrety": {"zrodlo": "systemd-credentials", "katalog": "sekrety"},
    }
    assert sorted(wykonawca_zdalny.klucze_sekretow_w_configu(dane)) == [
        "backup.cele[0].klucz_api",
        "backup.rclone_haslo",
        "ksef.token",
    ]


def test_config_z_sekretem_zatrzymuje_kopie_a_wartosc_nie_wychodzi(repo: Path) -> None:
    (repo / "config.toml").write_text(_config(ekstra='[web]\nhaslo_proxy = "TAJNE-HASLO-123"\n'), encoding="utf-8")
    kod, naglowek, reszta = wywolaj(repo, {"op": "kopia", "podmiot": NIP_TESTOWY, **_zgodnosc()})
    assert kod == 0
    _odmowa(naglowek, KOD_SEKRET_W_CONFIGU)
    assert reszta == b""
    assert "web.haslo_proxy" in str(naglowek["wyjatek"])
    assert "TAJNE-HASLO-123" not in str(naglowek["wyjatek"])


def test_wartosci_z_katalogu_sekretow_nie_jada_z_kopia(repo: Path) -> None:
    sekrety = repo / "sekrety" / NIP_TESTOWY
    sekrety.mkdir(parents=True)
    (sekrety / "secrets.toml").write_text('[jpk]\ntoken_eus = "SEKRET-EUS-777"\n[ksef]\nhaslo_p12_test = "SEKRET-P12-888"\n', encoding="utf-8")
    (repo / "config.toml").write_text(_config(sekrety='[sekrety]\nzrodlo = "dpapi"\nkatalog = "sekrety"\n'), encoding="utf-8")
    naglowek, bajty = _kopia(repo)
    caly = kodek.do_json(naglowek).encode() + bajty
    for sekret in (b"SEKRET-EUS-777", b"SEKRET-P12-888"):
        assert sekret not in caly


# --- zależności modułu -------------------------------------------------------------


def test_modul_nie_importuje_fastapi_ani_okna() -> None:
    kod = (
        "import sys; import eliczydlo.klienci.wykonawca_zdalny; "
        "zle = [m for m in sys.modules if m.split('.')[0] in ('fastapi', 'PySide6', 'starlette')]; "
        "sys.exit(1 if zle else 0)"
    )
    wynik = subprocess.run([sys.executable, "-c", kod], env={**os.environ, "PYTHONPATH": str(SRC)}, check=False, timeout=120)
    assert wynik.returncode == 0


def test_strona_importuje_korzenie_z_malego_modulu_a_nie_z_wykonawcy() -> None:
    from eliczydlo.klienci import korzenie_plikow
    from eliczydlo.web import pobieranie

    assert pobieranie.dozwolone_korzenie is korzenie_plikow.dozwolone_korzenie
    kod = (
        "import sys; import eliczydlo.web.pobieranie; "
        "sys.exit(1 if 'eliczydlo.klienci.wykonawca_zdalny' in sys.modules else 0)"
    )
    wynik = subprocess.run([sys.executable, "-c", kod], env={**os.environ, "PYTHONPATH": str(SRC)}, check=False, timeout=120)
    assert wynik.returncode == 0


# --- potwierdzenia, stan polecenia, granice zaufania -----------------------------


def _podstaw_adapter(monkeypatch: pytest.MonkeyPatch, nazwa: str, wynik: Any = "ok") -> list[dict[str, Any]]:
    """Obserwator o sygnaturze prawdziwego adaptera: pokazuje, czy został wywołany."""
    import functools

    wywolania: list[dict[str, Any]] = []
    oryginal = getattr(polecenia, nazwa)

    @functools.wraps(oryginal)
    def obserwator(*args: Any, **kwargs: Any) -> Any:
        wywolania.append(kwargs)
        return wynik

    monkeypatch.setattr(polecenia, nazwa, obserwator)
    return wywolania


_NIEODWRACALNE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {
    "wyslij_jpk_v7m": (("2026-06",), {"srodowisko": "test"}),
    "zamknij_miesiac": (("2026-06",), {}),
    "zamknij_rok": ((2026,), {}),
    "zamknij_okres": ((1,), {"data_zatwierdzenia": date(2026, 3, 31)}),
    "rozstrzygnij_probe_ksef_recznie": ((1,), {"doszla": False, "uzasadnienie": "test"}),
    "odrzuc_numer_zajety": ((1,), {"uzasadnienie": "test"}),
}


@pytest.mark.parametrize("nazwa", sorted(_NIEODWRACALNE))
def test_zapis_nieodwracalny_bez_potwierdzenia_jest_odrzucony_a_z_potwierdzeniem_przechodzi(
    repo: Path, monkeypatch: pytest.MonkeyPatch, nazwa: str
) -> None:
    wywolania = _podstaw_adapter(monkeypatch, nazwa)
    argumenty, nazwane = _NIEODWRACALNE[nazwa]
    wierszy = _dziennik_wierszy(repo)
    _, naglowek = _wykonaj(repo, nazwa, argumenty=argumenty, nazwane=nazwane, wersja_kopii=None)
    _odmowa(naglowek, KOD_BRAK_POTWIERDZENIA)
    assert wywolania == []
    assert _dziennik_wierszy(repo) == wierszy
    _, naglowek = _wykonaj(repo, nazwa, argumenty=argumenty, nazwane=nazwane, potwierdzenie=True)
    assert naglowek["ok"] is True, naglowek
    assert len(wywolania) == 1


def test_pole_spoza_protokolu_jest_odmowa(repo: Path) -> None:
    zadanie = {
        "op": "wykonaj",
        "podmiot": NIP_TESTOWY,
        "nazwa": "sprawdz_integralnosc_bazy",
        "argumenty": [],
        "nazwane": {},
        "command_id": str(uuid.uuid4()),
        "wersja_kopii": _znacznik(repo),
        "powod": "test",
        "potwierdzenie_ksef": True,
        **_zgodnosc(),
    }
    _, naglowek, _ = wywolaj(repo, zadanie)
    _odmowa(naglowek, KOD_ZLE_ZADANIE)


def _stan(repo: Path, command_id: str) -> dict[str, Any]:
    kod, naglowek, _ = wywolaj(repo, {"op": "stan", "podmiot": NIP_TESTOWY, "command_id": command_id})
    assert kod == 0 and naglowek["ok"] is True, naglowek
    return naglowek


def test_stan_odroznia_brak_polecenia_w_toku_i_zakonczone(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command_id = str(uuid.uuid4())
    widziane: list[str] = []

    def adapter(cfg, conn, *, kontekst):  # noqa: ANN001
        widziane.append(_stan(repo, command_id)["stan"])
        return "ok"

    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", adapter)
    assert _stan(repo, command_id)["stan"] == "brak"
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
    assert naglowek["ok"] is True, naglowek
    assert widziane == ["w_toku"]
    po = _stan(repo, command_id)
    assert po["stan"] == "zakonczone"
    assert [w["operacja"] for w in po["wpisy"]] == [
        wykonawca_zdalny.OPERACJA_REZERWACJI,
        wykonawca_zdalny.OPERACJA_ZAKONCZENIA,
    ]


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="dziennik syslog to gniazdo AF_UNIX")
def test_wyjatek_zdalnie_trafia_do_dziennika_procesu_a_nie_do_stderr(repo: Path, tmp_path: Path) -> None:
    """Prawdziwy proces `zdalnie` z wyjątkiem spoza pakietu: stderr jest odrzucany, a `systemd-run --pipe` kieruje go do
    ssh, więc treść wyjątku ma iść do dziennika (tu gniazdo testowe). Na wyjściu protokołu zostaje tylko odmowa."""
    gniazdo = tmp_path / "dziennik.gniazdo"
    odbiorca = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    odbiorca.bind(str(gniazdo))
    kod = (
        "import sys\n"
        "from eliczydlo.klienci import wykonawca_zdalny as w\n"
        f"w.GNIAZDO_DZIENNIKA = {str(gniazdo)!r}\n"
        "def pada(wejscie):\n"
        "    raise OSError('awaria bazy')\n"
        "w._wczytaj_zadanie = pada\n"
        f"sys.exit(w.uruchom(sciezka_config={str(repo / 'config.toml')!r}))\n"
    )
    try:
        wynik = subprocess.run(
            [sys.executable, "-c", kod],
            input=b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "PYTHONPATH": str(SRC)},
            check=False,
            timeout=120,
        )
        odbiorca.settimeout(5)
        wiadomosci: list[str] = []
        while True:
            try:
                wiadomosci.append(odbiorca.recv(65536).decode("utf-8"))
            except TimeoutError:
                break
    finally:
        odbiorca.close()

    assert wynik.returncode == 0
    dziennik = "\n".join(wiadomosci)
    assert "zdalnie: wyjątek builtins.OSError: awaria bazy" in dziennik
    assert "Traceback" in dziennik
    assert b"awaria bazy" not in wynik.stdout


def test_nieudany_adapter_zostawia_polecenie_zakonczone_a_command_id_zajety(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def pada(cfg, conn, *, kontekst):  # noqa: ANN001
        raise RuntimeError("odmowa domenowa")

    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", pada)
    command_id = str(uuid.uuid4())
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
    assert naglowek["ok"] is False and naglowek["kod"] == KOD_WYJATEK
    assert _stan(repo, command_id)["stan"] == "zakonczone"
    _, ponowny = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
    _odmowa(ponowny, KOD_COMMAND_ID_ZREALIZOWANY)


def test_rownolegle_zadanie_z_tym_samym_command_id_nie_wykonuje_adaptera_drugi_raz(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dwa równoległe żądania z tym samym `command_id` dochodzą do założenia blokady polecenia, zanim którekolwiek
    ją założy: bariera trzyma je przed blokadą, a potem każde idzie po nią naraz. Odrzuca drugie blokada polecenia,
    więc adapter wykonuje się raz. Warstwę transakcyjną sprawdza osobny test (`..._rezerwacja_w_transakcji`)."""
    command_id = str(uuid.uuid4())
    znacznik = _znacznik(repo)
    wywolania: list[int] = []
    wyniki: list[dict[str, Any]] = []
    bariera = threading.Barrier(2, timeout=10)
    prawdziwa_blokada = wykonawca_zdalny._zajmij_blokade

    def czekaj_i_zajmij_blokade(*args: Any) -> Any:
        bariera.wait()
        return prawdziwa_blokada(*args)

    def adapter(cfg, conn, *, kontekst):  # noqa: ANN001
        wywolania.append(1)
        return "ok"

    def zadanie() -> None:
        _, odpowiedz = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id, wersja_kopii=znacznik)
        wyniki.append(odpowiedz)

    monkeypatch.setattr(wykonawca_zdalny, "_zajmij_blokade", czekaj_i_zajmij_blokade)
    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", adapter)
    watki = [threading.Thread(target=zadanie) for _ in range(2)]
    for watek in watki:
        watek.start()
    for watek in watki:
        watek.join(timeout=60)
    assert len(wyniki) == 2, wyniki
    zwyciezca = [w for w in wyniki if w["ok"] is True]
    odrzucone = [w for w in wyniki if w["ok"] is False]
    assert len(zwyciezca) == 1, wyniki
    assert len(odrzucone) == 1, wyniki
    _odmowa(odrzucone[0], KOD_COMMAND_ID_ZREALIZOWANY)
    assert len(wywolania) == 1


def test_wyjatek_systemowy_oddaje_na_laptop_sam_typ_a_tresc_idzie_do_logu(
    repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    def pada(cfg, conn, *, kontekst):  # noqa: ANN001
        raise NotADirectoryError(20, "Not a directory", "/var/lib/eliczydlo/TAJNA-SCIEZKA/2026")

    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", pada)
    with caplog.at_level(logging.INFO):
        _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy")
    assert naglowek["ok"] is False and naglowek["kod"] == KOD_WYJATEK
    tekst = str(naglowek["wyjatek"])
    assert "NotADirectoryError" in tekst
    assert "TAJNA-SCIEZKA" not in tekst and "TAJNA-SCIEZKA" not in kodek.do_json(naglowek)
    assert "TAJNA-SCIEZKA" in caplog.text


def test_odmowa_domenowa_z_rejestru_kodeka_idzie_na_laptop_w_calosci_a_do_logu_tylko_skrot(
    repo: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    def odmawia(cfg, conn, *, kontekst):  # noqa: ANN001
        raise ValueError("Rok 2026 jest już zamknięty, pole X-DOMENOWE.")

    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", odmawia)
    with caplog.at_level(logging.INFO):
        _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy")
    assert isinstance(naglowek["wyjatek"], ValueError)
    assert "X-DOMENOWE" in str(naglowek["wyjatek"])
    assert "X-DOMENOWE" not in caplog.text
    assert "builtins.ValueError" in caplog.text


def test_powod_ze_znakami_sterujacymi_jest_odrzucony_przed_wykonaniem(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wywolania = _podstaw_adapter(monkeypatch, "sprawdz_integralnosc_bazy")
    wierszy = _dziennik_wierszy(repo)
    for zly in ("a\nb", "a\tb", "a\x00b", "a\x1b[31mb", "a\u202eb", "a\u2028b"):
        _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", powod=zly)
        _odmowa(naglowek, KOD_ZLE_ZADANIE)
    assert wywolania == []
    assert _dziennik_wierszy(repo) == wierszy
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", powod="Zamknięcie roku 2026 – zażółć gęślą jaźń")
    assert naglowek["ok"] is True, naglowek


def test_zmiana_srodowiska_ksef_przyjmuje_tylko_test_i_prod(repo: Path) -> None:
    wierszy = _dziennik_wierszy(repo)
    for stare, nowe in (("test", "wymyslone"), ("x", "prod"), ("prod", "")):
        _, naglowek = _wykonaj(repo, "zmien_srodowisko_ksef", argumenty=(stare, nowe))
        assert naglowek["ok"] is False and naglowek["kod"] == KOD_WYJATEK, naglowek
        assert "dozwolone test, prod" in str(naglowek["wyjatek"])
    conn = sqlite3.connect(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ksef_zmiana_srodowiska'").fetchone()[0] == 0
    finally:
        conn.close()
    assert _dziennik_wierszy(repo) > wierszy  # tylko wpisy wykonawcy (rezerwacja i zakończenie)
    _, naglowek = _wykonaj(repo, "zmien_srodowisko_ksef", argumenty=("test", "prod"))
    assert naglowek["ok"] is True, naglowek


def test_wyjatek_w_argumentach_zadania_jest_odrzucany(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wywolania = _podstaw_adapter(monkeypatch, "dodaj_rachunek")
    pelne = {"wlasciciel_nazwa": "Testowa", "iban": "PL61109010140000071219812874", "waluta": "PLN"}
    for podmiana in (
        {"nazwa_banku": ValueError("x")},
        {"nazwa_banku": [1, (ValueError("x"),)]},
        {"nazwa_banku": {"k": RuntimeError("x")}},
    ):
        _, naglowek = _wykonaj(repo, "dodaj_rachunek", nazwane={**pelne, **podmiana})
        _odmowa(naglowek, KOD_ARGUMENTY)
        assert "wyjątków" in str(naglowek["wyjatek"])
    assert wywolania == []
    # bez wyjątku to samo żądanie przechodzi do adaptera
    _, naglowek = _wykonaj(repo, "dodaj_rachunek", nazwane={**pelne, "nazwa_banku": "Bank"})
    assert naglowek["ok"] is True, naglowek
    assert len(wywolania) == 1


def test_wykrywanie_sekretow_widzi_dodatkowe_nazwy_i_adresy_z_haslem() -> None:
    dane = {
        "a": {"auth": "x", "pin": "1234", "cookie": "c", "bearer": "b", "webhook": "w"},
        "b": {"otp": "1", "totp_seed": "2", "2fa": "3", "dsn": "d", "cert": "c", "certyfikat_pem": "p", "passkey": "k"},
        "c": {"url": "https://login:haslo@host.example/ścieżka", "adres": "socks5://u:p@10.0.0.1:1080"},
    }
    assert len(wykonawca_zdalny.klucze_sekretow_w_configu(dane)) == 14
    bez_sekretow = {
        "mapping": "x",
        "pinned": "y",
        "ksef": {"adres": "https://ksef.mf.gov.pl/api", "tryb_autoryzacji": "token_eus", "cert": ""},
        "proxy": "http://proxy.example:3128",
        "mail": "jan@example.com",
    }
    assert wykonawca_zdalny.klucze_sekretow_w_configu(bez_sekretow) == []


def test_za_dlugi_identyfikator_jest_odrzucony_a_nazwy_adapterow_mieszcza_sie_w_limicie(repo: Path) -> None:
    from eliczydlo.klienci import zdalne

    assert max(len(n) for n in (*zdalne.ZAPISY, *zdalne.ODCZYTY_SERWERA)) <= wykonawca_zdalny._LIMIT_IDENTYFIKATORA
    dlugi = "9" * 10_000
    for zadanie in (
        {"op": "stan", "podmiot": dlugi, "command_id": str(uuid.uuid4())},
        {"op": "plik", "podmiot": dlugi, "plik": "/x"},
    ):
        _, naglowek, _ = wywolaj(repo, zadanie)
        _odmowa(naglowek, KOD_ZLE_ZADANIE)
        assert dlugi not in kodek.do_json(naglowek)


def test_odmowa_wykonawcy_trafia_do_logu_ze_zdaniem(repo: Path, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    with caplog.at_level(logging.INFO):
        _wykonaj(repo, "sprawdz_integralnosc_bazy", wersja_kopii="stara")
    assert KOD_KOPIA_NIEAKTUALNA in caplog.text
    assert "Kopia nieaktualna" in caplog.text


def test_wyjscie_adaptera_idzie_na_urzadzenie_puste_a_nie_do_pamieci(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    widziane: list[tuple[str, str]] = []

    def adapter(cfg, conn, *, kontekst):  # noqa: ANN001
        widziane.append((getattr(sys.stdout, "name", "?"), getattr(sys.stderr, "name", "?")))
        return "ok"

    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", adapter)
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy")
    assert naglowek["ok"] is True, naglowek
    assert widziane == [(os.devnull, os.devnull)]


def test_stan_czyta_baze_tylko_do_odczytu(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from eliczydlo.klienci import sesja

    def zakazane(*a: Any, **k: Any) -> None:
        raise AssertionError("stan nie ma otwierać bazy do zapisu")

    monkeypatch.setattr(sesja, "otworz_baze", zakazane)
    assert _stan(repo, str(uuid.uuid4()))["stan"] == "brak"


def _wywolaj_z_configu(plik_config: Path, zadanie: dict[str, Any]) -> tuple[int, dict[str, Any], bytes]:
    """Wykonawca uruchomiony z configu podanego podmiotu, czyli tak jak działa laptop tego podmiotu."""
    we = io.BytesIO(kodek.do_json(zadanie).encode("utf-8"))
    wy = io.BytesIO()
    kod = wykonawca_zdalny.uruchom(sciezka_config=plik_config, wejscie=we, wyjscie=wy)
    naglowek, bajty = _naglowek_i_bajty(wy.getvalue())
    return kod, naglowek, bajty


def _wpisy_dziennika(baza: Path, command_id: str | None = None) -> int:
    conn = sqlite3.connect(baza)
    try:
        if command_id is None:
            return int(conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0])
        return int(
            conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE command_id = ?", (command_id,)).fetchone()[0]
        )
    finally:
        conn.close()


def test_wykonaj_na_spolce_zapisuje_do_jej_bazy_a_baza_jdg_sie_nie_rusza(dwa_podmioty_jdg_i_spolka: Any) -> None:
    from eliczydlo.core import config as core_config

    jdg, spolka = dwa_podmioty_jdg_i_spolka.jdg, dwa_podmioty_jdg_i_spolka.spolka
    baza_jdg = core_config.wczytaj(sciezka_config=jdg.plik_config).sciezka("baza_danych")
    baza_spolki = core_config.wczytaj(sciezka_config=spolka.plik_config).sciezka("baza_danych")
    # Żądanie idzie przez wykonawcę z configu JDG, a podmiot w żądaniu to spółka: zapis ma trafić do bazy
    # spółki, a baza JDG ma zostać nietknięta.
    kod, kopia, _ = _wywolaj_z_configu(jdg.plik_config, {"op": "kopia", "podmiot": spolka.entity_id, **_zgodnosc()})
    assert kod == 0 and kopia["ok"] is True, kopia
    wpisy_jdg = _wpisy_dziennika(baza_jdg)
    command_id = str(uuid.uuid4())
    kod, naglowek, _ = _wywolaj_z_configu(
        jdg.plik_config,
        {
            "op": "wykonaj",
            "podmiot": spolka.entity_id,
            "nazwa": "sprawdz_integralnosc_bazy",
            "argumenty": [],
            "nazwane": {},
            "command_id": command_id,
            "wersja_kopii": kopia["znacznik"],
            "powod": "test",
            "potwierdzenie": False,
            **_zgodnosc(),
        },
    )
    assert kod == 0 and naglowek["ok"] is True, naglowek
    assert _wpisy_dziennika(baza_spolki, command_id) >= 1
    assert _wpisy_dziennika(baza_jdg, command_id) == 0
    assert _wpisy_dziennika(baza_jdg) == wpisy_jdg


def test_odmowa_adaptera_daje_w_historii_wpis_nieudany(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Prawdziwe wpisy po odmowie adaptera: rezerwacja (udana) i zakończenie z wynikiem blad.
    Filtr nieudanych ma łapać dokładnie zakończenie. Ręcznie: 2 wpisy polecenia, 1 nieudany."""
    from eliczydlo.uslugi import historia

    def pada(cfg, conn, *, kontekst):  # noqa: ANN001
        raise RuntimeError("odmowa domenowa")

    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", pada)
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy")
    assert naglowek["ok"] is False and naglowek["kod"] == KOD_WYJATEK

    conn = sqlite3.connect(repo / "dane" / "k.db")
    conn.row_factory = sqlite3.Row
    try:
        wszystkie = historia.strona(conn, filtr=historia.FiltrHistorii(encja="polecenie_zdalne")).wpisy
        nieudane = historia.strona(
            conn, filtr=historia.FiltrHistorii(encja="polecenie_zdalne", status="nieudane")
        ).wpisy
    finally:
        conn.close()

    assert {(w.operacja, w.udana) for w in wszystkie} == {
        (wykonawca_zdalny.OPERACJA_REZERWACJI, True),
        (wykonawca_zdalny.OPERACJA_ZAKONCZENIA, False),
    }
    assert [w.operacja for w in nieudane] == [wykonawca_zdalny.OPERACJA_ZAKONCZENIA]


def test_kopia_zmieniona_po_odczycie_odmawia_przed_adapterem_i_bez_rezerwacji(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Drugi proces dopisuje rachunek między otwarciem bazy przez wykonawcę a rezerwacją. Świeżość kopii liczy się
    przy rezerwacji, w transakcji z blokadą pisarza, więc zapis odmawia przed adapterem: adapter nie wywołany, brak
    wpisu rezerwacji, odmowa „kopia nieaktualna”. Dziennik nie rośnie: wpisów przed odmową i po niej jest tyle samo."""
    from eliczydlo.klienci import sesja

    znacznik = _znacznik(repo)
    wywolania = _podstaw_adapter(monkeypatch, "sprawdz_integralnosc_bazy")
    prawdziwe_otworz = sesja.otworz_baze
    command_id = str(uuid.uuid4())
    wierszy = _dziennik_wierszy(repo)

    def otworz_i_dopisz_z_drugiego_polaczenia(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        polaczenie = prawdziwe_otworz(*args, **kwargs)
        obcy = sqlite3.connect(repo / "dane" / "k.db")
        try:
            obcy.execute(
                "INSERT INTO rachunek_bankowy (wlasciciel_typ, wlasciciel_nazwa, iban, nazwa_banku, zrodlo, aktywny, "
                "domyslny) VALUES ('wlasny', 'Obca firma', ?, 'Bank testowy', 'recznie', 1, 0)",
                (IBAN_TESTOWY,),
            )
            obcy.commit()
        finally:
            obcy.close()
        return polaczenie

    monkeypatch.setattr(sesja, "otworz_baze", otworz_i_dopisz_z_drugiego_polaczenia)
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id, wersja_kopii=znacznik)

    _odmowa(naglowek, KOD_KOPIA_NIEAKTUALNA)
    assert wywolania == []
    assert _dziennik_command(repo, command_id) == 0
    assert _dziennik_wierszy(repo) == wierszy


# --- blokada polecenia i stan „przerwane” ------------------------------------------------------


def _rezerwacja_bez_procesu(repo: Path, command_id: str) -> None:
    """Rezerwacja zapisana przez wykonawcę, po której proces padł przed zakończeniem: bez zakończenia i bez blokady."""
    from eliczydlo.core.kontekst import Kontekst

    sciezka = repo / "dane" / "k.db"
    conn = _bez_transakcji(sqlite3.connect(sciezka))
    try:
        kontekst = Kontekst(entity_id=NIP_TESTOWY, command_id=command_id, source="gui", reason="test")
        wykonawca_zdalny._zarezerwuj(conn, kontekst, "sprawdz_integralnosc_bazy", sciezka, _znacznik(repo))
    finally:
        conn.close()


@contextlib.contextmanager
def _blokada_trzymana(repo: Path, command_id: str) -> Iterator[None]:
    """Druga strona trzyma blokadę polecenia, jak proces, który wciąż wykonuje adapter."""
    import fcntl

    sciezka = repo / "dane" / f".zdalne-{command_id}.lock"
    fd = os.open(sciezka, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


@pytest.mark.skipif(sys.platform == "win32", reason="blokada polecenia to flock, serwer jest linuksowy")
def test_rezerwacja_bez_zakonczenia_i_bez_procesu_to_przerwane(repo: Path) -> None:
    """Proces padł po rezerwacji, zanim zapisał zakończenie. Blokada jest wolna, więc stan to „przerwane”, nie
    „w_toku”. Dziś ten sam dziennik daje „w_toku”, a okno czeka na zakończenie, którego nie będzie."""
    command_id = str(uuid.uuid4())
    _rezerwacja_bez_procesu(repo, command_id)
    assert _stan(repo, command_id)["stan"] == "przerwane"


@pytest.mark.skipif(sys.platform == "win32", reason="blokada polecenia to flock, serwer jest linuksowy")
def test_rezerwacja_z_zywa_blokada_to_w_toku(repo: Path) -> None:
    command_id = str(uuid.uuid4())
    _rezerwacja_bez_procesu(repo, command_id)
    with _blokada_trzymana(repo, command_id):
        assert _stan(repo, command_id)["stan"] == "w_toku"


@pytest.mark.skipif(sys.platform == "win32", reason="blokada polecenia to flock, serwer jest linuksowy")
def test_zapis_przy_zajetej_blokadzie_odmawia_przed_adapterem_i_nie_rusza_pliku(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blokadę trzyma żywy proces z tym samym `command_id`. Zapis dostaje odmowę przed adapterem, a plik blokady
    zostaje, bo nie należy do żądania, które jej nie dostało."""
    wywolania = _podstaw_adapter(monkeypatch, "sprawdz_integralnosc_bazy")
    command_id = str(uuid.uuid4())
    with _blokada_trzymana(repo, command_id):
        _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
        assert (repo / "dane" / f".zdalne-{command_id}.lock").exists()
    _odmowa(naglowek, KOD_COMMAND_ID_ZREALIZOWANY)
    assert wywolania == []


@pytest.mark.skipif(sys.platform == "win32", reason="blokada polecenia to flock, serwer jest linuksowy")
def test_po_zakonczeniu_polecenia_nie_zostaje_plik_blokady(repo: Path) -> None:
    command_id = str(uuid.uuid4())
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
    assert naglowek["ok"] is True, naglowek
    assert not (repo / "dane" / f".zdalne-{command_id}.lock").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="blokada polecenia to flock, serwer jest linuksowy")
def test_odmowa_z_rezerwacji_zwalnia_blokade_i_usuwa_jej_plik(repo: Path) -> None:
    """Żądanie zdobyło blokadę, ale rezerwacja już istnieje: odmowa, a plik blokady, który założyło, znika."""
    command_id = str(uuid.uuid4())
    _rezerwacja_bez_procesu(repo, command_id)
    _, naglowek = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id)
    _odmowa(naglowek, KOD_COMMAND_ID_ZREALIZOWANY)
    assert not (repo / "dane" / f".zdalne-{command_id}.lock").exists()


def test_stan_orzeka_przerwane_dopiero_z_odczytu_po_sprawdzeniu_blokady(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Rezerwacja pojawia się między sprawdzeniem blokady a odczytem wpisów: proces zapisał rezerwację, ale jeszcze nie
    założył blokady albo właśnie ją zwolnił. Kolejność z uwagi: najpierw odczyt wpisów, potem blokada, a przy wolnej
    blokadzie drugi odczyt i orzeczenie wyłącznie z drugiego. Dzięki temu „przerwane” pada tylko wtedy, gdy rezerwacja
    jest w dzienniku w chwili sprawdzenia blokady.

    Atrapa `_blokada_wolna` przy pierwszym wywołaniu dopisuje rezerwację i zwraca wolną blokadę. Przy odczycie jedynie
    przed blokadą stan byłby `brak` (zanim rezerwacja powstała), przy drugim odczycie `przerwane`. Test pada, gdy
    orzekanie idzie z pierwszego odczytu."""
    command_id = str(uuid.uuid4())
    wywolania: list[bool] = []
    prawdziwa_wolna = wykonawca_zdalny._blokada_wolna

    def wolna_po_rezerwacji(cfg, cid):  # noqa: ANN001
        wywolania.append(True)
        if len(wywolania) == 1:
            _rezerwacja_bez_procesu(repo, cid)
            return True
        return prawdziwa_wolna(cfg, cid)

    monkeypatch.setattr(wykonawca_zdalny, "_blokada_wolna", wolna_po_rezerwacji)
    assert _stan(repo, command_id)["stan"] == "przerwane"


def test_rezerwacja_w_transakcji_odrzuca_drugie_zadanie_nawet_bez_blokady(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Blokada polecenia jest wyłączona atrapą, więc drugie równoległe żądanie dochodzi do rezerwacji. Tylko transakcja
    zapisu (`BEGIN IMMEDIATE` i sprawdzenie `command_id` w dzienniku) może je odrzucić: adapter wykonuje się raz.
    Bariera stoi tuż przed `_zarezerwuj`. Bez sprawdzenia w tej transakcji oba żądania zarezerwują polecenie i adapter
    pójdzie dwa razy, więc test pada."""
    command_id = str(uuid.uuid4())
    znacznik = _znacznik(repo)
    wywolania: list[int] = []
    wyniki: list[dict[str, Any]] = []
    bariera = threading.Barrier(2, timeout=10)
    prawdziwa_rezerwacja = wykonawca_zdalny._zarezerwuj

    def czekaj_i_zarezerwuj(conn, kontekst, nazwa, *reszta):  # noqa: ANN001
        bariera.wait()
        prawdziwa_rezerwacja(conn, kontekst, nazwa, *reszta)

    def adapter(cfg, conn, *, kontekst):  # noqa: ANN001
        wywolania.append(1)
        return "ok"

    def zadanie() -> None:
        _, odpowiedz = _wykonaj(repo, "sprawdz_integralnosc_bazy", command_id=command_id, wersja_kopii=znacznik)
        wyniki.append(odpowiedz)

    monkeypatch.setattr(wykonawca_zdalny, "_zajmij_blokade", lambda cfg, cid: (-1, Path("/nieistniejacy")))
    monkeypatch.setattr(wykonawca_zdalny, "_zwolnij_blokade", lambda blokada: None)
    monkeypatch.setattr(wykonawca_zdalny, "_zarezerwuj", czekaj_i_zarezerwuj)
    monkeypatch.setattr(polecenia, "sprawdz_integralnosc_bazy", adapter)
    watki = [threading.Thread(target=zadanie) for _ in range(2)]
    for watek in watki:
        watek.start()
    for watek in watki:
        watek.join(timeout=60)
    assert len(wyniki) == 2, wyniki
    assert len([w for w in wyniki if w["ok"] is True]) == 1, wyniki
    assert len(wywolania) == 1


def test_zajeta_blokada_bez_wpisow_to_w_toku_a_nie_brak(repo: Path) -> None:
    """Proces trzyma blokadę polecenia, ale nie zatwierdził jeszcze rezerwacji (czeka na `BEGIN IMMEDIATE` albo liczy
    skrót bazy). Dziennik jest pusty, a proces żyje, więc stan to `w_toku`. Okno nie może wtedy napisać „nie wystawiono”.
    Na starym kodzie wynik to `brak` i test pada."""
    command_id = str(uuid.uuid4())
    with _blokada_trzymana(repo, command_id):
        assert _stan(repo, command_id)["stan"] == "w_toku"


def test_opisy_stanu_wymieniaja_wszystkie_stany_zwracane_przez_serwer() -> None:
    """Opisy operacji `stan` w kliencie i w wykonawcy wymieniają te same stany, które zwraca `stan_polecenia`.
    Autor nowego klienta nie może pominąć „przerwane”, bo wtedy trafi w gałąź zakończonego polecenia."""
    from eliczydlo.klienci import zdalny_klient

    zwracane = {
        wykonawca_zdalny.stan_polecenia([], proces_zyje=False),
        wykonawca_zdalny.stan_polecenia([], proces_zyje=True),
        wykonawca_zdalny.stan_polecenia(
            [{"operacja": wykonawca_zdalny.OPERACJA_REZERWACJI}], proces_zyje=True
        ),
        wykonawca_zdalny.stan_polecenia(
            [{"operacja": wykonawca_zdalny.OPERACJA_REZERWACJI}], proces_zyje=False
        ),
        wykonawca_zdalny.stan_polecenia(
            [
                {"operacja": wykonawca_zdalny.OPERACJA_REZERWACJI},
                {"operacja": wykonawca_zdalny.OPERACJA_ZAKONCZENIA},
            ],
            proces_zyje=False,
        ),
    }
    assert zwracane == {"brak", "w_toku", "przerwane", "zakonczone"}
    for opis in (zdalny_klient.KlientZdalny.stan.__doc__, wykonawca_zdalny.__doc__):
        for stan in zwracane:
            assert f"`{stan}`" in opis, (stan, opis)
