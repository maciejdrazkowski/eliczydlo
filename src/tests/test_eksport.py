"""Testy eksportów deterministycznych (core.eksport, kpir.eksport).

Dowód determinizmu: ten sam stan bazy
eksportowany DWA RAZY musi dać pliki identyczne bajt w bajt (sha256
równe, nie tylko "wyglądają podobnie"). Sprawdzone tu wprost przez
dwukrotne wywołanie eksportu i porównanie hashy oraz surowych bajtów."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import types
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db, dziennik
from eliczydlo.core import eksport as core_eksport
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import eksport as kpir_eksport
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.kpir import zamkniecie
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _sha256(sciezka) -> str:
    return hashlib.sha256(sciezka.read_bytes()).hexdigest()


def _przygotuj_dane(conn: sqlite3.Connection) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent A",
        opis="Usługa 1",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    zamkniecie.zamknij_miesiac(conn, "2026-07")


def test_eksport_ksiegi_bez_wpisow_nie_tworzy_pliku(conn: sqlite3.Connection, tmp_path):
    """Rok bez wpisów w księdze: `eksportuj_ksiege` zwraca None i nie zostawia `kpir-2025.csv` z samym
    nagłówkiem. Przed poprawką plik powstawał, bo `eksportuj_kpir` nie sprawdzał wierszy."""
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )

    assert uslugi_kpir.eksportuj_ksiege(cfg, conn, 2025) is None
    assert not (tmp_path / "eksport" / "kpir-2025.csv").exists()


# --- Determinizm: dwa eksporty tego samego stanu = bajt w bajt ten sam plik ---


def test_eksport_kpir_deterministyczny(conn: sqlite3.Connection, tmp_path):
    _przygotuj_dane(conn)
    p1 = kpir_eksport.eksportuj_kpir(conn, 2026, tmp_path / "run1" / "kpir-2026.csv")
    p2 = kpir_eksport.eksportuj_kpir(conn, 2026, tmp_path / "run2" / "kpir-2026.csv")
    assert _sha256(p1) == _sha256(p2)
    assert p1.read_bytes() == p2.read_bytes()


def test_eksport_remanenty_deterministyczny(conn: sqlite3.Connection, tmp_path):
    _przygotuj_dane(conn)
    p1 = kpir_eksport.eksportuj_remanenty(conn, tmp_path / "run1" / "remanenty.csv")
    p2 = kpir_eksport.eksportuj_remanenty(conn, tmp_path / "run2" / "remanenty.csv")
    assert _sha256(p1) == _sha256(p2)


def test_eksport_srodki_trwale_deterministyczny(conn: sqlite3.Connection, tmp_path):
    _przygotuj_dane(conn)
    p1 = kpir_eksport.eksportuj_srodki_trwale(conn, tmp_path / "run1" / "srodki-trwale.csv")
    p2 = kpir_eksport.eksportuj_srodki_trwale(conn, tmp_path / "run2" / "srodki-trwale.csv")
    assert _sha256(p1) == _sha256(p2)


def test_eksport_zamkniecia_deterministyczny(conn: sqlite3.Connection, tmp_path):
    _przygotuj_dane(conn)
    p1 = kpir_eksport.eksportuj_zamkniecia(conn, tmp_path / "run1" / "zamkniecia.csv")
    p2 = kpir_eksport.eksportuj_zamkniecia(conn, tmp_path / "run2" / "zamkniecia.csv")
    assert _sha256(p1) == _sha256(p2)


def test_eksport_dziennik_zdarzen_deterministyczny(conn: sqlite3.Connection, tmp_path):
    _przygotuj_dane(conn)
    p1 = core_eksport.eksportuj_dziennik_zdarzen(conn, tmp_path / "run1" / "dziennik-zdarzen.jsonl")
    p2 = core_eksport.eksportuj_dziennik_zdarzen(conn, tmp_path / "run2" / "dziennik-zdarzen.jsonl")
    assert _sha256(p1) == _sha256(p2)


def test_kolejny_eksport_po_nowym_wpisie_daje_inny_hash_ale_wciaz_deterministyczny(
    conn: sqlite3.Connection, tmp_path
):
    # Dowód, że determinizm NIE oznacza "eksport zawsze taki sam" —
    # oznacza "ten sam stan bazy -> ten sam plik". Zmiana stanu bazy
    # MUSI zmienić hash, powtórzenie na NOWYM stanie musi znów być
    # stabilne.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    p_przed = kpir_eksport.eksportuj_kpir(conn, 2026, tmp_path / "przed" / "kpir-2026.csv")
    hash_przed = _sha256(p_przed)

    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="2222222222",
        nazwa_kontrahenta="Kontrahent B",
        opis="Usługa 2",
        kwota_netto=Decimal("1000"),
        nip_pracodawcow=[],
    )
    p_po_1 = kpir_eksport.eksportuj_kpir(conn, 2026, tmp_path / "po1" / "kpir-2026.csv")
    p_po_2 = kpir_eksport.eksportuj_kpir(conn, 2026, tmp_path / "po2" / "kpir-2026.csv")

    assert hash_przed != _sha256(p_po_1)  # stan się zmienił -> hash się zmienił
    assert _sha256(p_po_1) == _sha256(p_po_2)  # ten sam nowy stan -> ten sam plik


# --- Poprawność treści (nie tylko determinizm) ---


def test_eksport_kpir_naglowek_i_tresc(conn: sqlite3.Connection, tmp_path):
    _przygotuj_dane(conn)
    sciezka = kpir_eksport.eksportuj_kpir(conn, 2026, tmp_path / "kpir-2026.csv")
    tresc = sciezka.read_text(encoding="utf-8")
    linie = tresc.split("\n")
    assert linie[0].startswith("Lp.,Data zdarzenia gospodarczego")
    assert "\r" not in tresc  # lineterminator="\n" wymuszony, nie \r\n
    # 3 wiersze danych: remanent (Lp.1), przychód (Lp.2), odpis (Lp.3).
    wiersze_danych = [w for w in linie if w and not w.startswith("Lp.")]
    assert len(wiersze_danych) == 3
    assert wiersze_danych[0].startswith("1,")  # remanent = pozycja 1


def test_eksport_wszystko_tworzy_cztery_pliki(conn: sqlite3.Connection, tmp_path):
    _przygotuj_dane(conn)
    pliki = kpir_eksport.eksportuj_wszystko(conn, tmp_path / "eksport", 2026)
    assert len(pliki) == 4
    for p in pliki:
        assert p.exists()


# --- Formuły w eksporcie CSV: tekst z zewnątrz nie może wykonać się w arkuszu ---


def test_pisarz_csv_dokleja_apostrof_tylko_tekstom_formul():
    from eliczydlo.core.pliki import pisarz_csv

    bufor = io.StringIO(newline="")
    pisarz_csv(bufor, lineterminator="\n").writerow(
        ["=1+1", "-12.00", "-2+3", "+48 22", "\tx", "@SUM", 5, Decimal("-0.50"), ""]
    )
    # Kwoty z minusem (`-12.00`, `-0.50`) i liczby zostają; `-2+3` to już formuła, więc dostaje apostrof.
    assert bufor.getvalue() == "'=1+1,-12.00,'-2+3,'+48 22,'\tx,'@SUM,5,-0.50,\n"


def test_eksport_kpir_nie_zostawia_opisu_jako_formuly(conn: sqlite3.Connection, tmp_path):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 5),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent A",
        opis="=2+3",
        kwota_netto=Decimal("5000"),
        nip_pracodawcow=[],
    )
    sciezka = kpir_eksport.eksportuj_kpir(conn, 2026, tmp_path / "kpir-2026.csv")
    wiersze = list(csv.reader(sciezka.read_text(encoding="utf-8").splitlines()))
    # Wiersz 0 to nagłówek, wiersz 1 remanent, wiersz 2 przychód; kol. 8 (indeks 7) to opis zdarzenia.
    assert wiersze[2][0] == "2"
    assert wiersze[2][7] == "'=2+3"


def test_przerwany_eksport_dziennika_nie_zostawia_uciętego_pliku(conn, tmp_path, monkeypatch):
    """Błąd w połowie eksportu nie zostawia obciętego pliku, który wygląda na kompletny.

    Stary plik zostaje co do bajta, a w katalogu nie ma pliku tymczasowego. Na starym kodzie plik jest
    otwarty trybem `w` przed pierwszym wpisem, więc po błędzie zostaje w nim jedna nowa linia zamiast `stare\\n`."""
    sciezka = tmp_path / "dziennik-zdarzen.jsonl"
    sciezka.write_text("stare\n", encoding="utf-8")
    with transakcja(conn):
        dziennik.zapisz(conn, operacja="test", encja="test_eksport", dane_po={"nr": 1})
        dziennik.zapisz(conn, operacja="test", encja="test_eksport", dane_po={"nr": 2})

    prawdziwy_dumps = json.dumps
    wywolania = {"n": 0}

    def dumps_z_bledem(*args, **kwargs):
        wywolania["n"] += 1
        if wywolania["n"] == 2:
            raise RuntimeError("awaria w połowie eksportu")
        return prawdziwy_dumps(*args, **kwargs)

    monkeypatch.setattr(core_eksport, "json", types.SimpleNamespace(dumps=dumps_z_bledem, loads=json.loads))

    with pytest.raises(RuntimeError):
        core_eksport.eksportuj_dziennik_zdarzen(conn, sciezka)

    assert sciezka.read_bytes() == b"stare\n"
    assert list(tmp_path.glob(".*.tmp")) == []


def test_eksport_dziennika_pokazuje_czego_dotyczy_wpis(conn, tmp_path):
    """Wpis z `encja_id` ma w eksporcie jego id i znaczniki: command_id, source, reason, entity_id.

    Na starym kodzie SELECT nie zna tych kolumn, więc linia nie ma żadnego z tych kluczy."""
    with transakcja(conn):
        dziennik.zapisz(conn, operacja="test", encja="test_eksport", dane_po={"nr": 1}, encja_id=7)
    sciezka = core_eksport.eksportuj_dziennik_zdarzen(conn, tmp_path / "dziennik-zdarzen.jsonl")

    rekord = json.loads(sciezka.read_text(encoding="utf-8").splitlines()[-1])

    assert rekord["encja_id"] == 7
    for klucz in ("command_id", "source", "reason", "entity_id"):
        assert klucz in rekord


def _policz_dumps(monkeypatch) -> dict[str, int]:
    """Licznik wywołań `json.dumps` w `core.eksport`; wynik i tak idzie z prawdziwego `json.dumps`."""
    licznik = {"n": 0}
    prawdziwy = json.dumps

    def liczony(*args, **kwargs):
        licznik["n"] += 1
        return prawdziwy(*args, **kwargs)

    monkeypatch.setattr(core_eksport, "json", types.SimpleNamespace(dumps=liczony, loads=json.loads))
    return licznik


def test_kolejny_eksport_dopisuje_tylko_nowe_wiersze(conn, tmp_path, monkeypatch):
    """Kolejny eksport serializuje tylko nowe wiersze (plus jedną kontrolną linię), a wynik jest bajt w bajt
    jak pełny zrzut. Gdy plik nie zgadza się z bazą (usunięta linia), eksport robi pełny zrzut i naprawia plik.

    Na starym kodzie drugi eksport serializuje cały dziennik: 102 wywołania zamiast 3."""
    sciezka = tmp_path / "dziennik-zdarzen.jsonl"
    with transakcja(conn):
        for nr in range(100):
            dziennik.zapisz(conn, operacja="test", encja="test_eksport", dane_po={"nr": nr})
    core_eksport.eksportuj_dziennik_zdarzen(conn, sciezka)
    with transakcja(conn):
        for nr in (100, 101):
            dziennik.zapisz(conn, operacja="test", encja="test_eksport", dane_po={"nr": nr})

    licznik = _policz_dumps(monkeypatch)
    core_eksport.eksportuj_dziennik_zdarzen(conn, sciezka)

    # Kontrola ostatniej linii (1) i dwa nowe wiersze.
    assert licznik["n"] == 3
    pelny = tmp_path / "pelny" / "dziennik-zdarzen.jsonl"
    core_eksport.eksportuj_dziennik_zdarzen(conn, pelny)
    assert sciezka.read_bytes() == pelny.read_bytes()

    linie = sciezka.read_bytes().split(b"\n")
    del linie[50]
    sciezka.write_bytes(b"\n".join(linie))
    core_eksport.eksportuj_dziennik_zdarzen(conn, sciezka)

    assert sciezka.read_bytes() == pelny.read_bytes()
