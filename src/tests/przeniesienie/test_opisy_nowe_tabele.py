"""Opisy przeniesienia wskazują tylko tabele, które istnieją w nowej bazie po migracjach.

Tabela z `nowe`, której nie ma po migracjach, należy do modułu jeszcze niezbudowanego. Lista wyjątków
jest pełna: każda brakująca tabela musi w niej być, a wpis znikający po zbudowaniu modułu czerwieni test.
"""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from eliczydlo.przeniesienie.budowa import OPISY_DIR
from eliczydlo.przeniesienie.dowod import RoznicaKomorki, dowod
from eliczydlo.przeniesienie.opis import OpisModulu, wczytaj
from eliczydlo.silnik.baza import migruj, otworz

# Tabele, których nie ma po migracjach, z modułem, który je tworzy. Moduł bank ma migrację 0029, więc lista jest pusta.
BRAKI_MODULOW: dict[str, str] = {}


def _tabele_po_migracjach(katalog: Path) -> set[str]:
    conn = otworz(katalog / "nowa.sqlite")
    try:
        migruj(conn, teraz=datetime(2027, 1, 1, 8, 0, tzinfo=timezone.utc))
        return {wiersz[0] for wiersz in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()


def test_kazda_tabela_z_nowe_istnieje_albo_ma_wyjatek_modulu(tmp_path: Path) -> None:
    istnieja = _tabele_po_migracjach(tmp_path)

    brakujace = {
        nowa
        for plik in OPISY_DIR.glob("*.toml")
        for tabela in wczytaj(plik).tabele
        for nowa in tabela.nowe
        if nowa not in istnieja
    }

    assert brakujace == set(BRAKI_MODULOW)


def _opis_kontrahenci_cache() -> OpisModulu:
    # Prawdziwy opis rdzenia ograniczony do jednej tabeli: status VAT i data zapisu należą do modułu bank.
    opis = wczytaj(OPISY_DIR / "rdzen.toml")
    tabela = next(t for t in opis.tabele if t.stara == "kontrahenci_cache")
    return replace(opis, tabele=(tabela,), kontrole=())


def _stara_kontrahenci_cache(katalog: Path, wiersze: list[tuple[object, ...]]) -> Path:
    plik = katalog / "stara.sqlite"
    conn = sqlite3.connect(plik)
    try:
        conn.execute(
            "CREATE TABLE kontrahenci_cache (nip TEXT, nazwa TEXT, adres TEXT, data_zapisu TEXT, "
            "status_vat TEXT, entity_id TEXT)"
        )
        conn.executemany("INSERT INTO kontrahenci_cache VALUES (?, ?, ?, ?, ?, ?)", wiersze)
        conn.commit()
    finally:
        conn.close()
    return plik


def _nowa_po_migracjach(katalog: Path) -> Path:
    # Nowa baza po prawdziwych migracjach: są `kontrahent`, `kontrahent_sprawdzenie` i `przeniesienie_id`.
    plik = katalog / "nowa.sqlite"
    conn = otworz(plik)
    try:
        migruj(conn, teraz=datetime(2027, 1, 1, 8, 0, tzinfo=timezone.utc))
    finally:
        conn.close()
    return plik


def test_pusta_kontrahenci_cache_nie_daje_roznic_mimo_brakujacej_tabeli_banku(tmp_path: Path) -> None:
    stara = _stara_kontrahenci_cache(tmp_path, [])
    nowa = _nowa_po_migracjach(tmp_path)

    (wynik,) = dowod(stara, nowa, (_opis_kontrahenci_cache(),))

    assert wynik.roznice == ()


def test_kontrahenci_cache_z_statusem_pokazuje_roznice_z_tabela_i_kluczem(tmp_path: Path) -> None:
    nip = "1122003017"
    stara = _stara_kontrahenci_cache(
        tmp_path, [(nip, "Kontrahent Próbny", "ul. Testowa 1", "2026-12-30T09:00:00.000Z", "ZATW", "E1")]
    )
    nowa = _nowa_po_migracjach(tmp_path)
    conn = sqlite3.connect(nowa)
    try:
        kursor = conn.execute(
            "INSERT INTO kontrahent (nip, identyfikator, nazwa, adres, utworzono) VALUES (?, ?, ?, ?, ?)",
            (nip, f"PL{nip}", "Kontrahent Próbny", "ul. Testowa 1", "2026-12-30T09:00:00.000Z"),
        )
        conn.execute(
            "INSERT INTO przeniesienie_id (stara_tabela, stare_id, nowa_tabela, nowe_id) "
            "VALUES ('kontrahenci_cache', ?, 'kontrahent', ?)",
            (nip, kursor.lastrowid),
        )
        conn.commit()
    finally:
        conn.close()

    (wynik,) = dowod(stara, nowa, (_opis_kontrahenci_cache(),))

    # Odtworzenie nie zwraca statusu ani daty (pola należą do banku), więc oba są różnicą przy tym samym kluczu.
    assert wynik.roznice == (
        RoznicaKomorki("kontrahenci_cache", nip, "data_zapisu", "2026-12-30T09:00:00.000Z", "NULL"),
        RoznicaKomorki("kontrahenci_cache", nip, "status_vat", "ZATW", "NULL"),
    )
