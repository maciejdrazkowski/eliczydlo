"""Migracja 0028 — `entity_id` na `zakres_skladek_okresu`.

`test_core_podmiot.py::test_kazda_tabela_biznesowa_ma_znacznik_podmiotu`
pilnuje, że kolumna ISTNIEJE na każdej tabeli biznesowej — ten plik
sprawdza coś, czego tamten test nie potrafi na świeżej bazie: co dzieje
się z WIERSZAMI wstawionymi PRZED tą migracją, gdy baza już ma podmiot,
i że backfill jest świadomą decyzją migracji, nie efektem ubocznym
`ALTER TABLE ... DEFAULT ''`. Wzorzec kopiowania katalogu migracji
obciętego do numeru wprost z `test_migracja_0026_kartoteki.py`."""

from __future__ import annotations

import shutil

from eliczydlo.core import db

#: Ostatnia migracja przed tą, którą ten plik bada.
POPRZEDNIA = "0027_faktura_rachunek_bankowy"
BADANA = "0028_zakres_skladek_okresu_entity_id"

_NIP = "1122003017"


def _katalog_do(numer: str, tmp_path):
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem <= numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _oznacz_podmiot(conn, nip: str = _NIP, nazwa: str = "Kowalski.example") -> None:
    conn.execute(
        "INSERT OR REPLACE INTO podmiot (id, entity_id, nazwa) VALUES (1, ?, ?)",
        (nip, nazwa),
    )
    conn.commit()


def _ubezpieczony(conn, pesel: str = "87010112345") -> int:
    kursor = conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) "
        "VALUES ('Anna', 'Kowalska', ?, 'wlasciciel')",
        (pesel,),
    )
    return int(kursor.lastrowid or 0)


def _okres(conn, osoba: int, od: str = "2024-07-01") -> int:
    kursor = conn.execute(
        "INSERT INTO okres_ubezpieczenia "
        "(ubezpieczony_id, kod_tytulu, obowiazuje_od, podstawa_zdrowotnej) "
        "VALUES (?, '051100', ?, 'dochod')",
        (osoba, od),
    )
    return int(kursor.lastrowid or 0)


def _zakres(conn, okres_id: int, skladka: str = "chorobowe") -> None:
    conn.execute(
        "INSERT INTO zakres_skladek_okresu (okres_ubezpieczenia_id, skladka) "
        "VALUES (?, ?)",
        (okres_id, skladka),
    )
    conn.commit()


def test_swieza_baza_ma_kolumne_entity_id(tmp_path):
    conn = db.polacz(tmp_path / "swieza.db")
    zastosowane = db.migruj(conn)
    assert BADANA in zastosowane

    kolumny = [k[1] for k in conn.execute("PRAGMA table_info(zakres_skladek_okresu)")]
    assert "entity_id" in kolumny
    conn.close()


def test_wiersz_sprzed_migracji_dostaje_backfill_gdy_podmiot_juz_jest(tmp_path):
    """Sedno zadania: baza właściciela mogła przyjąć migrację 0026 i
    wiersz `zakres_skladek_okresu`, ZANIM ta migracja w ogóle istniała.
    `entity_id` tego wiersza nie ma prawa zostać puste na zawsze — ma
    dostać znacznik JEDYNEGO podmiotu tej bazy, i to migracja ma to
    zrobić, nie kod aplikacji przy następnym starcie."""
    katalog_przed = _katalog_do(POPRZEDNIA, tmp_path)
    conn = db.polacz(tmp_path / "istniejaca.db")
    zastosowane_przed = db.migruj(conn, katalog_przed)
    assert BADANA not in zastosowane_przed

    _oznacz_podmiot(conn)
    osoba = _ubezpieczony(conn)
    okres_id = _okres(conn, osoba)
    _zakres(conn, okres_id)

    # Wiersz istnieje SPRZED migracji 0028 — kolumna `entity_id` jeszcze
    # nawet nie istnieje w tym momencie testu.
    kolumny_przed = [k[1] for k in conn.execute("PRAGMA table_info(zakres_skladek_okresu)")]
    assert "entity_id" not in kolumny_przed

    katalog_pelny = _katalog_do(BADANA, tmp_path)
    zastosowane_teraz = db.migruj(conn, katalog_pelny)
    assert BADANA in zastosowane_teraz

    wiersz = conn.execute(
        "SELECT entity_id FROM zakres_skladek_okresu WHERE okres_ubezpieczenia_id = ?",
        (okres_id,),
    ).fetchone()
    assert wiersz[0] == _NIP, (
        "backfill migracji 0028 miał oznaczyć wiersz sprzed migracji "
        "jedynym podmiotem tej bazy, nie zostawić entity_id=''"
    )
    conn.close()


def test_wiersz_sprzed_migracji_bez_podmiotu_zostaje_pusty_nie_wymysla_wlasciciela(tmp_path):
    """Gdyby podmiot NIE był jeszcze ustawiony w chwili migracji (baza
    dopiero co założona, nikt nie wpisał NIP-u w config.toml), backfill
    NIE MA prawa zgadnąć właściciela — `entity_id` zostaje puste,
    dokładnie jak przy każdej innej tabeli biznesowej (migracja 0016)."""
    katalog_przed = _katalog_do(POPRZEDNIA, tmp_path)
    conn = db.polacz(tmp_path / "bez_podmiotu.db")
    db.migruj(conn, katalog_przed)

    # ŻADNEGO `_oznacz_podmiot` — baza celowo bez podmiotu.
    osoba = _ubezpieczony(conn)
    okres_id = _okres(conn, osoba)
    _zakres(conn, okres_id)

    katalog_pelny = _katalog_do(BADANA, tmp_path)
    db.migruj(conn, katalog_pelny)

    wiersz = conn.execute(
        "SELECT entity_id FROM zakres_skladek_okresu WHERE okres_ubezpieczenia_id = ?",
        (okres_id,),
    ).fetchone()
    assert wiersz[0] == "", (
        "backfill nie ma prawa zmyślić podmiotu, którego jeszcze nie ma "
        "w bazie"
    )
    conn.close()


def test_nowy_wiersz_po_migracji_dostaje_wyzwalacz_bez_udzialu_kodu(tmp_path):
    """Kod aplikacji (`podatki.ubezpieczenie`) nie wymienia `entity_id` w
    swoim INSERT-cie — wyzwalacz ma to zrobić sam, tak jak na każdej
    innej tabeli biznesowej."""
    conn = db.polacz(tmp_path / "po_migracji.db")
    zastosowane = db.migruj(conn)
    assert BADANA in zastosowane

    _oznacz_podmiot(conn)
    osoba = _ubezpieczony(conn)
    okres_id = _okres(conn, osoba)
    _zakres(conn, okres_id)  # bez entity_id w INSERT-cie, jak produkcyjny kod

    wiersz = conn.execute(
        "SELECT entity_id FROM zakres_skladek_okresu WHERE okres_ubezpieczenia_id = ?",
        (okres_id,),
    ).fetchone()
    assert wiersz[0] == _NIP
    conn.close()
