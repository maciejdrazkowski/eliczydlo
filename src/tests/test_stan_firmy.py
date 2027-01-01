"""Stan firmy: nowy plik, znacznik i stary plik rozstrzygają, którym programem prowadzi się firmę."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import db
from eliczydlo.core.backup import zrob_snapshot
from eliczydlo.core.config import Konfiguracja
from eliczydlo.przeniesienie.blokada import uzupelnij_znacznik, zablokuj
from eliczydlo.stan_firmy import (
    StanFirmy,
    StanZnacznika,
    Znacznik,
    napraw_znacznik,
    sciezka_nowej,
    sciezka_starej,
    sciezka_znacznika,
    stan_firmy,
    zapisz_znacznik,
)

NIECZYTELNY_ZNACZNIK = "{to nie jest json"


def _scena(tmp_path: Path, *, nowy: bool, znacznik: str | None, stary: bool) -> Path:
    stara = tmp_path / "eliczydlo.db"
    if stary:
        stara.write_bytes(b"stary plik")
    if nowy:
        sciezka_nowej(stara).write_bytes(b"nowy plik")
    if znacznik == "nieczytelny":
        sciezka_znacznika(stara).write_text(NIECZYTELNY_ZNACZNIK, encoding="utf-8")
    elif znacznik is not None:
        zapisz_znacznik(stara, Znacznik(StanZnacznika(znacznik), None, None, None, None, None, None))
    return stara


@pytest.mark.parametrize(
    ("nowy", "znacznik", "stary", "oczekiwany"),
    [
        (True, None, True, StanFirmy.NOWA),
        (True, "cofnieto", True, StanFirmy.NOWA),
        (True, "przelaczono", False, StanFirmy.NOWA),
        (True, "nieczytelny", True, StanFirmy.NOWA),
        (False, "przelaczono", True, StanFirmy.ZAGUBIONA),
        (False, "przelaczono", False, StanFirmy.ZAGUBIONA),
        (False, "nieczytelny", False, StanFirmy.ZAGUBIONA),
        (False, "nieczytelny", True, StanFirmy.ZAGUBIONA),
        (False, None, True, StanFirmy.STARA),
        (False, "cofnieto", True, StanFirmy.STARA),
        (False, "cofnieto", False, StanFirmy.ZAGUBIONA),
        (False, None, False, StanFirmy.BRAK),
    ],
)
def test_kazdy_wiersz_tabeli_stanow_daje_podany_stan(
    tmp_path: Path,
    nowy: bool,
    znacznik: str | None,
    stary: bool,
    oczekiwany: StanFirmy,
) -> None:
    stara = _scena(tmp_path, nowy=nowy, znacznik=znacznik, stary=stary)

    assert stan_firmy(stara) is oczekiwany


def test_nowy_plik_ze_znacznikiem_cofnieto_to_nowa_a_naprawa_ustawia_przelaczono(tmp_path: Path) -> None:
    stara = _scena(tmp_path, nowy=True, znacznik="cofnieto", stary=True)
    assert stan_firmy(stara) is StanFirmy.NOWA

    napraw_znacznik(stara)

    znacznik = json.loads(sciezka_znacznika(stara).read_text(encoding="utf-8"))
    assert znacznik["stan"] == "przelaczono"
    assert stan_firmy(stara) is StanFirmy.NOWA


def test_naprawa_brakujacego_znacznika_nie_zapisuje_stanu_plikow(tmp_path: Path) -> None:
    # Stary plik może się zmienić przed naprawą, więc jego rozmiar i czas nie są punktem odniesienia. Puste pola
    # każą alarmowi porównać skróty tabel.
    stara = _scena(tmp_path, nowy=True, znacznik=None, stary=True)

    napraw_znacznik(stara)

    znacznik = json.loads(sciezka_znacznika(stara).read_text(encoding="utf-8"))
    assert znacznik == {
        "stan": "przelaczono",
        "czas": None,
        "id_polecenia": None,
        "stary_rozmiar": None,
        "stary_zmieniono_ns": None,
        "wal_rozmiar": None,
        "wal_zmieniono_ns": None,
    }


def test_po_usunieciu_nowego_pliku_stan_to_zagubiona_i_stare_polacz_odmawia(tmp_path: Path) -> None:
    stara = tmp_path / "eliczydlo.db"
    db.polacz(stara).close()
    sciezka_nowej(stara).write_bytes(b"nowy plik")
    napraw_znacznik(stara)
    sciezka_nowej(stara).unlink()

    assert stan_firmy(stara) is StanFirmy.ZAGUBIONA
    with pytest.raises(BazaError) as blad:
        db.polacz(stara)
    assert blad.value.kod == "przeniesienie.zagubiona"


def test_stare_polacz_odmawia_w_stanie_nowa(tmp_path: Path) -> None:
    stara = _scena(tmp_path, nowy=True, znacznik="przelaczono", stary=True)

    with pytest.raises(BazaError) as blad:
        db.polacz(stara)
    assert blad.value.kod == "przeniesienie.juz_przelaczona"


def test_stare_polacz_czekajace_na_blokade_odmawia_po_jej_uzyskaniu(tmp_path: Path) -> None:
    # Przełączenie trzyma blokadę, a stary program czeka na nią w `polacz`. W tym czasie powstaje nowy plik.
    # Po zwolnieniu blokady drugie sprawdzenie stanu musi odmówić, a nie otworzyć starej bazy.
    stara = tmp_path / "eliczydlo.db"
    sqlite3.connect(stara).execute("CREATE TABLE t (x INTEGER)").connection.close()
    trzymajacy = sqlite3.connect(stara, isolation_level=None)
    trzymajacy.execute("PRAGMA locking_mode = EXCLUSIVE")
    trzymajacy.execute("SELECT COUNT(*) FROM t").fetchone()
    wynik: dict[str, BazaError] = {}

    def otworz() -> None:
        try:
            db.polacz(stara, busy_timeout_ms=10_000).close()
        except BazaError as blad:
            wynik["blad"] = blad

    watek = threading.Thread(target=otworz)
    watek.start()
    time.sleep(0.5)
    assert watek.is_alive()
    sqlite3.connect(tmp_path / "eliczydlo.ksiegi.sqlite").close()
    trzymajacy.close()
    watek.join(20)

    assert not watek.is_alive()
    assert wynik["blad"].kod == "przeniesienie.juz_przelaczona"


def test_stare_polacz_w_stanie_stara_otwiera_baze(tmp_path: Path) -> None:
    stara = tmp_path / "eliczydlo.db"
    db.polacz(stara).close()

    conn = db.polacz(stara)
    conn.close()

    assert stan_firmy(stara) is StanFirmy.STARA


def test_stare_polacz_pyta_drugi_raz_po_uzyskaniu_polaczenia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stara = tmp_path / "eliczydlo.db"
    # Pierwsze pytanie przed połączeniem: firmy jeszcze nie ma. Drugie po połączeniu: przełączenie już nastąpiło.
    odpowiedzi = iter([StanFirmy.BRAK, StanFirmy.NOWA])
    monkeypatch.setattr(db, "stan_firmy", lambda _sciezka: next(odpowiedzi))

    with pytest.raises(BazaError) as blad:
        db.polacz(stara)

    assert blad.value.kod == "przeniesienie.juz_przelaczona"
    assert next(odpowiedzi, "wyczerpane") == "wyczerpane"


def test_zrzut_bazy_przeniesionej_firmy_odmawia_przed_katalogiem_kopii(tmp_path: Path) -> None:
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "backup": {"zrzuty_katalog_lokalny": "kopie"},
            "sciezki": {"baza_danych": "eliczydlo.db"},
        },
    )
    stara = tmp_path / "eliczydlo.db"
    stara.write_bytes(b"stary plik")
    sciezka_nowej(stara).write_bytes(b"nowy plik")

    with pytest.raises(BazaError) as blad:
        zrob_snapshot(cfg)

    assert blad.value.kod == "przeniesienie.juz_przelaczona"
    assert not (tmp_path / "kopie").exists()


def test_sciezki_wedlug_configu_i_nazw_plikow(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[sciezki]\nbaza_danych = "dane/eliczydlo.db"\n', encoding="utf-8")

    stara = sciezka_starej(config)

    assert stara == tmp_path / "dane" / "eliczydlo.db"
    assert sciezka_nowej(stara) == tmp_path / "dane" / "eliczydlo.ksiegi.sqlite"
    assert sciezka_znacznika(stara) == tmp_path / "dane" / "eliczydlo.ksiegi.znacznik.json"


def test_zapis_znacznika_zapisuje_wszystkie_pola(tmp_path: Path) -> None:
    stara = tmp_path / "eliczydlo.db"
    znacznik = Znacznik(
        stan=StanZnacznika.COFNIETO,
        czas=None,
        id_polecenia="ab12",
        stary_rozmiar=4096,
        stary_zmieniono_ns=1,
        wal_rozmiar=0,
        wal_zmieniono_ns=2,
    )

    zapisz_znacznik(stara, znacznik)

    zapisany = json.loads(sciezka_znacznika(stara).read_text(encoding="utf-8"))
    assert zapisany == {
        "stan": "cofnieto",
        "czas": None,
        "id_polecenia": "ab12",
        "stary_rozmiar": 4096,
        "stary_zmieniono_ns": 1,
        "wal_rozmiar": 0,
        "wal_zmieniono_ns": 2,
    }
    assert not sciezka_znacznika(stara).with_name(sciezka_znacznika(stara).name + ".tmp").exists()


def _baza_sqlite(sciezka: Path, *, wal: bool = False) -> None:
    # Prawdziwa baza, bo uzupełnienie znacznika otwiera starą bazę pod blokadą, a pusty plik jej nie wystarcza.
    # Stara baza ma tryb WAL jak u starego programu. W trybie DELETE druga blokada przechodzi, więc test by tego nie widział.
    polaczenie = sqlite3.connect(sciezka)
    if wal:
        polaczenie.execute("PRAGMA journal_mode = WAL")
    polaczenie.execute("CREATE TABLE t (x INTEGER)")
    polaczenie.close()


def _firma_w_nowych_ksiegach_bez_znacznika(tmp_path: Path) -> Path:
    # Stan jak po przełączeniu przerwanym po zmianie nazwy: nowy plik jest, znacznika nie ma.
    stara = tmp_path / "eliczydlo.db"
    _baza_sqlite(stara, wal=True)
    _baza_sqlite(sciezka_nowej(stara))
    return stara


def test_przerwanie_przed_znacznikiem_uzupelnia_sie_przy_starcie(tmp_path: Path) -> None:
    stara = _firma_w_nowych_ksiegach_bez_znacznika(tmp_path)

    uzupelnij_znacznik(stara)

    znacznik = json.loads(sciezka_znacznika(stara).read_text(encoding="utf-8"))
    assert znacznik["stan"] == "przelaczono"
    assert stan_firmy(stara) is StanFirmy.NOWA
    sciezka_nowej(stara).unlink()
    assert stan_firmy(stara) is StanFirmy.ZAGUBIONA


def test_zwykly_start_nie_przepisuje_znacznika_przelaczono(tmp_path: Path) -> None:
    stara = _firma_w_nowych_ksiegach_bez_znacznika(tmp_path)
    # Zapis w innym formacie niż ten, który program pisze, zdradziłby przepisanie pliku.
    sciezka_znacznika(stara).write_text('{"stan": "przelaczono"}', encoding="utf-8")
    przed = sciezka_znacznika(stara).read_bytes()

    uzupelnij_znacznik(stara)
    napraw_znacznik(stara)

    assert sciezka_znacznika(stara).read_bytes() == przed


def test_przerwanie_po_cofnieciu_ustawia_przelaczono_bo_nowy_plik_istnieje(tmp_path: Path) -> None:
    # Po cofnięciu znacznik mówi `cofnieto`, a ponowne przełączenie przerwało się przed jego zapisem.
    stara = _firma_w_nowych_ksiegach_bez_znacznika(tmp_path)
    zapisz_znacznik(stara, Znacznik(StanZnacznika.COFNIETO, None, None, None, None, None, None))

    uzupelnij_znacznik(stara)

    assert json.loads(sciezka_znacznika(stara).read_text(encoding="utf-8"))["stan"] == "przelaczono"
    sciezka_nowej(stara).unlink()
    assert stan_firmy(stara) is StanFirmy.ZAGUBIONA


def test_firma_bez_starej_bazy_dostaje_znacznik_i_po_zniknieciu_nowego_pliku_jest_zagubiona(tmp_path: Path) -> None:
    # Firma założona w nowym programie nie ma starego pliku, więc bez znacznika zniknięcie nowego dawało BRAK.
    stara = tmp_path / "eliczydlo.db"
    _baza_sqlite(sciezka_nowej(stara))

    uzupelnij_znacznik(stara)

    assert sciezka_znacznika(stara).is_file()
    sciezka_nowej(stara).unlink()
    assert stan_firmy(stara) is StanFirmy.ZAGUBIONA


def test_uzupelnienie_nie_rusza_cofniecia_w_toku(tmp_path: Path) -> None:
    # Cofnięcie trzyma blokadę od zablokowania starej bazy do zmiany nazwy. Między zapisem `cofnieto` a zmianą nazwy
    # naprawa przepisałaby znacznik na `przelaczono`, a po zmianie nazwy firma wyszłaby jako ZAGUBIONA.
    stara = _firma_w_nowych_ksiegach_bez_znacznika(tmp_path)
    zapisz_znacznik(stara, Znacznik(StanZnacznika.COFNIETO, None, None, None, None, None, None))
    przed = sciezka_znacznika(stara).read_bytes()
    trzymajacy = zablokuj(stara)
    try:
        uzupelnij_znacznik(stara)
        assert sciezka_znacznika(stara).read_bytes() == przed
        sciezka_nowej(stara).rename(tmp_path / "eliczydlo.ksiegi-cofnieta.sqlite")
    finally:
        trzymajacy.close()

    assert stan_firmy(stara) is StanFirmy.STARA


def test_uzupelnienie_nie_tworzy_znacznika_firmy_w_starym_programie(tmp_path: Path) -> None:
    # Bez nowego pliku firma jest w starym programie. Znacznik `przelaczono` zamieniłby ją w ZAGUBIONA.
    stara = tmp_path / "eliczydlo.db"
    _baza_sqlite(stara, wal=True)

    uzupelnij_znacznik(stara)

    assert not sciezka_znacznika(stara).exists()
    assert stan_firmy(stara) is StanFirmy.STARA
