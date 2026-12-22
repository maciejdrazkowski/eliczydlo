"""Znacznik podmiotu i koperta kontekstu.

Sprawdzane są trzy rzeczy, bo trzy mogą się zepsuć osobno: że każda
tabela biznesowa NAPRAWDĘ ma kolumnę `entity_id` (nie tylko te, o
których pamiętał autor migracji), że wyzwalacz wypełnia ją bez udziału
kodu aplikacji, i że warstwa usług odmawia pracy na cudzej bazie."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import db, podmiot as core_podmiot
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst, biezacy, ustaw
from eliczydlo.uslugi.podmiot import zapewnij_podmiot
from eliczydlo.uslugi.wejscie import operacja

_NIP = "1122003017"
_NAZWA = "kowalski.example Jan Kowalski"

#: Tabele techniczne, celowo bez znacznika podmiotu: `podmiot` sam jest
#: znacznikiem, a pozostałe dwie należą do SQLite/mechanizmu migracji i
#: nie niosą żadnych danych podatnika.
_TABELE_TECHNICZNE = frozenset({"podmiot", "schema_migrations", "sqlite_sequence"})


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path: Path, nip: str = _NIP, nazwa: str = _NAZWA) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": nip, "nazwa": nazwa, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def test_kazda_tabela_biznesowa_ma_znacznik_podmiotu(conn: sqlite3.Connection):
    """Zapadka na przyszłe migracje: nowa tabela bez `entity_id`
    przewróci ten test, zamiast po cichu wypaść poza mechanizm."""
    tabele = [
        w[0]
        for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        if w[0] not in _TABELE_TECHNICZNE
    ]
    assert tabele, "brak tabel — migracje się nie wykonały"

    bez_znacznika = [
        t
        for t in tabele
        if "entity_id" not in [k[1] for k in conn.execute(f"PRAGMA table_info({t})")]
    ]
    assert bez_znacznika == []


def test_kazda_tabela_ze_znacznikiem_ma_wyzwalacz_uzupelniajacy(conn: sqlite3.Connection):
    """Kolumna `entity_id` bez wyzwalacza `AFTER INSERT` nie wystarcza: wiersz zapisany bez niej zostaje
    z pustym znacznikiem. Każda tabela z tą kolumną ma więc wyzwalacz w `sqlite_master`, który go uzupełnia."""
    tabele = [
        w[0]
        for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        if w[0] not in _TABELE_TECHNICZNE
    ]
    wyzwalacze = [
        (tbl, sql.upper())
        for tbl, sql in conn.execute("SELECT tbl_name, sql FROM sqlite_master WHERE type = 'trigger'")
    ]
    bez_wyzwalacza = [
        t
        for t in tabele
        if "entity_id" in [k[1] for k in conn.execute(f"PRAGMA table_info({t})")]
        and not any(tbl == t and "AFTER INSERT" in sql and "ENTITY_ID" in sql for tbl, sql in wyzwalacze)
    ]
    assert bez_wyzwalacza == []


def test_wyzwalacz_uzupelnia_znacznik_w_tabeli_sprawozdania_bez_udzialu_kodu(conn: sqlite3.Connection):
    """Wiersz `sprawozdanie_teksty` wstawiony bez `entity_id` dostaje znacznik podmiotu (migracja 0372)."""
    core_podmiot.zapisz_podmiot(conn, _NIP, _NAZWA)
    conn.execute("INSERT INTO sprawozdanie_teksty (rok) VALUES (2026)")
    assert conn.execute("SELECT entity_id FROM sprawozdanie_teksty").fetchone()[0] == _NIP


def test_wyzwalacz_stempluje_wiersz_bez_udzialu_kodu(conn: sqlite3.Connection):
    """Kod aplikacji nie wymienia `entity_id` w żadnym INSERT — o to
    właśnie chodziło. Ten test wykonuje INSERT bez tej kolumny."""
    core_podmiot.zapisz_podmiot(conn, _NIP, _NAZWA)
    conn.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja) VALUES ('proba', 'test')"
    )
    assert (
        conn.execute("SELECT entity_id FROM dziennik_zdarzen").fetchone()[0] == _NIP
    )


def test_wyzwalacz_stempluje_zmiane_chorobowej_wspolnika(conn: sqlite3.Connection):
    """Zmiana odpowiedzi o chorobową wspólnika wstawiona bez `entity_id` dostaje znacznik podmiotu (migracja 0418).
    Bez tej migracji kolumna nie istnieje i zapytanie o nią pada, zanim dojdzie do porównania."""
    core_podmiot.zapisz_podmiot(conn, _NIP, _NAZWA)
    ubezpieczony_id = conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) VALUES ('Jan', 'Kowalski', '44051401458', 'wlasciciel')"
    ).lastrowid
    okres_id = conn.execute(
        "INSERT INTO okres_wspolnika (ubezpieczony_id, obowiazuje_od) VALUES (?, '2026-09-01')",
        (ubezpieczony_id,),
    ).lastrowid
    conn.execute(
        "INSERT INTO okres_wspolnika_chorobowa (okres_wspolnika_id, od, chorobowa) VALUES (?, '2026-10-01', 0)",
        (okres_id,),
    )
    assert conn.execute("SELECT entity_id FROM okres_wspolnika_chorobowa").fetchone()[0] == _NIP


def test_bez_wiersza_podmiotu_znacznik_zostaje_pusty(conn: sqlite3.Connection):
    """Baza jeszcze nieoznaczona nie wymyśla sobie właściciela —
    wyzwalacz milczy, a `wymagaj_zgodny` odmawia."""
    conn.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja) VALUES ('proba', 'test')"
    )
    assert conn.execute("SELECT entity_id FROM dziennik_zdarzen").fetchone()[0] == ""
    with pytest.raises(BazaError):
        core_podmiot.wymagaj_zgodny(conn, _NIP)


def test_zapewnij_podmiot_zaklada_i_jest_idempotentne(tmp_path, conn):
    cfg = _cfg(tmp_path)
    pierwszy = zapewnij_podmiot(cfg, conn)
    drugi = zapewnij_podmiot(cfg, conn)

    assert pierwszy.entity_id == _NIP
    assert pierwszy.nazwa == _NAZWA
    assert drugi == pierwszy
    assert conn.execute("SELECT count(*) FROM podmiot").fetchone()[0] == 1


def test_cudza_baza_konczy_sie_odmowa_przy_otwarciu(tmp_path, conn):
    """Pomyłka, przed którą to wszystko chroni: ten sam program, inny
    plik bazy. Bez odmowy dokument trafiłby do księgi innej firmy."""
    zapewnij_podmiot(_cfg(tmp_path), conn)

    obcy = _cfg(tmp_path, nip="1111111111", nazwa="Inna Firma sp. z o.o.")
    with pytest.raises(BazaError) as e:
        zapewnij_podmiot(obcy, conn)

    tresc = str(e.value)
    assert _NIP in tresc and "1111111111" in tresc, (
        "komunikat musi wymienić OBA identyfikatory — inaczej nie da się "
        "rozstrzygnąć, która to baza"
    )
    assert "--baza" not in tresc, (
        "program nie ma flagi `--baza` (zero wystąpień w repo) — komunikat "
        "nie może odsyłać do czegoś, czego nie ma"
    )
    assert "--config" in tresc and "baza_danych" in tresc, (
        "komunikat ma wskazywać PRAWDZIWĄ drogę wyjścia: który config.toml "
        "jest w użyciu (`--config` / ELICZYDLO_CONFIG) i jego "
        "`[sciezki] baza_danych`"
    )


def test_wejscie_w_operacje_odmawia_na_cudzej_bazie(tmp_path, conn):
    zapewnij_podmiot(_cfg(tmp_path), conn)
    obcy = Kontekst.nowy(entity_id="1111111111", source="test")

    with pytest.raises(BazaError) as e:
        with operacja(conn, obcy):
            pass

    tresc = str(e.value)
    assert "--baza" not in tresc, (
        "ta sama nieistniejąca flaga w drugim miejscu, gdzie podnoszony "
        "jest ten sam wyjątek (core.podmiot.wymagaj_zgodny)"
    )
    assert "--config" in tresc and "baza_danych" in tresc


def test_wejscie_w_operacje_ustawia_i_sprzata_koperte(tmp_path, conn):
    zapewnij_podmiot(_cfg(tmp_path), conn)
    kontekst = Kontekst.nowy(entity_id=_NIP, source="test", reason="dowód")

    assert biezacy() is None
    with operacja(conn, kontekst):
        assert biezacy() == kontekst
    assert biezacy() is None, "koperta ma zniknąć po wyjściu z operacji"


def test_koperta_wraca_do_poprzedniej_takze_przy_wyjatku():
    """Zagnieżdżenie i wyjątek to dwa osobne sposoby na zostawienie
    cudzej koperty jako bieżącej — oba sprawdzone tu naraz."""
    zewnetrzny = Kontekst.nowy(entity_id=_NIP, source="cli")
    wewnetrzny = Kontekst.nowy(entity_id=_NIP, source="gui")

    with ustaw(zewnetrzny):
        with pytest.raises(RuntimeError):
            with ustaw(wewnetrzny):
                assert biezacy() == wewnetrzny
                raise RuntimeError("awaria w środku")
        assert biezacy() == zewnetrzny


def test_kazde_polecenie_ma_wlasny_identyfikator():
    a = Kontekst.nowy(entity_id=_NIP, source="cli")
    b = Kontekst.nowy(entity_id=_NIP, source="cli")
    assert a.command_id != b.command_id


def test_prawdziwa_usluga_odmawia_pracy_na_cudzej_bazie(tmp_path, conn):
    """Dowód, że koperta działa NA ŚCIEŻCE PRODUKCYJNEJ, nie tylko w
    `operacja` wołanym wprost.

    Bez tego testu wszystkie sprawdzenia wyżej dowodziłyby jedynie, że
    menedżer kontekstu robi to, co ma — a nie, że ktokolwiek go używa."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    zapewnij_podmiot(_cfg(tmp_path), conn)
    obcy = Kontekst.nowy(entity_id="1111111111", source="test", reason="obca firma")

    with pytest.raises(BazaError):
        uslugi_kpir.zapisz_remanent_i_eksportuj(
            _cfg(tmp_path),
            conn,
            rok=2026,
            data_spisu=date(2026, 7, 14),
            wartosc=Decimal("0"),
            kontekst=obcy,
        )

    assert conn.execute("SELECT count(*) FROM remanent").fetchone()[0] == 0, (
        "odmowa ma nastąpić PRZED jakimkolwiek zapisem"
    )


def test_koperta_ląduje_w_dzienniku_zdarzen(tmp_path, conn):
    """Po to jest cała koperta: żeby za rok dało się odpowiedzieć, które
    polecenie zrobiło ten wpis i skąd przyszło."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    cfg = _cfg(tmp_path)
    zapewnij_podmiot(cfg, conn)
    kontekst = Kontekst.nowy(
        entity_id=_NIP, source="cli", reason="kpir remanent początkowy"
    )

    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg,
        conn,
        rok=2026,
        data_spisu=date(2026, 7, 14),
        wartosc=Decimal("0"),
        kontekst=kontekst,
    )

    conn.row_factory = sqlite3.Row
    wpisy = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE command_id = ?",
        (kontekst.command_id,),
    ).fetchall()
    assert wpisy, "wpis dziennika nie dostał identyfikatora polecenia"
    for w in wpisy:
        assert w["source"] == "cli"
        assert w["reason"] == "kpir remanent początkowy"
        assert w["entity_id"] == _NIP
