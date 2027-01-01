"""Test — bramka `waliduj_gotowosc_wysylki` odsyła do
`python -m eliczydlo kpir zaksieguj przychod --faktura-id N` przy fakturze
sprzedaży bez wpisu w KPiR. Bez przekazania `--faktura-id` do `zrodlo_id`
wpis powstaje osierocony, JOIN w `uslugi.faktury.niezaksiegowane` go nie
widzi, a bramka odmawia dalej tym samym komunikatem. Właściciel wykonuje
dokładnie to, co program mu każe, i nic się nie zmienia.

Test przechodzi CAŁĄ drogę właściciela przez `main`, nie przez funkcję:
1. bramka odmawia z komunikatem o braku wpisu w KPiR,
2. polecenie z komunikatu, `kpir zaksieguj przychod --faktura-id N`, zapisuje
   wpis z `zrodlo_id` wskazującym fakturę,
3. bramka przepuszcza."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import KpirError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie
from tests.stare_fikstury import oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

OKRES = "2026-08"

@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Test", "nip": "1122003017", "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "podatki": {},
            "jpk": {},
        },
    )

def test_droga_z_komunikatu_bramki_faktycznie_odblokowuje_wysylke(cfg, conn, tmp_path: Path):
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", status="wyslana", data="2026-08-05"
    )
    # Rejestr VAT sprzedaży już zasilony — jedyny brak to wpis w KPiR, tak
    # żeby test dowodził DOKŁADNIE drogi z komunikatu, nie mieszał jej z
    # innym brakiem (`czego_brakuje` potrafi zgłosić kilka naraz).
    rv.zasilanie_sprzedaz(conn, faktura_id)

    # --- 1. bramka odmawia ---
    with pytest.raises(rozliczenie.RozliczenieError) as blad:
        rozliczenie.waliduj_gotowosc_wysylki(cfg, conn, OKRES)
    # Blokady z tego samego zrodla, co bramka (`stan_miesiaca`) — scalona
    # klasa odmowy niesie juz tylko tresc komunikatu.
    (problem,) = [
        p
        for p in rozliczenie.stan_miesiaca(cfg, conn, OKRES).problemy
        if p.kod == "faktura_sprzedazy_niekompletna" and p.blokuje_wysylke
    ]
    assert "wpisu w KPiR" in problem.opis
    assert "--faktura-id" in problem.rozwiazanie
    assert str(faktura_id) in problem.rozwiazanie

    # --- 2. dokładnie to, do czego komunikat odsyła: `kpir zaksieguj przychod --faktura-id N` przez `main` ---
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n'
        '[firma]\nnip = "1122003017"\nnazwa = "Test"\nforma_prawna = "jdg"\n\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n\n"
        '[sciezki]\nbaza_danych = "test.db"\neksport = "eksport"\nbiezace = "biezace"\n',
        encoding="utf-8",
    )
    conn.commit()
    assert main(
        [
            "--config", str(tmp_path / "config.toml"), "kpir", "zaksieguj", "przychod",
            "--rok", "2026", "--miesiac", OKRES, "--data", "2026-08-05",
            "--nip", "1111111111", "--nazwa", "Gmina Testowa", "--opis", "Faktura FV/2026/1",
            "--kwota", "1000.00", "--faktura-id", str(faktura_id),
        ]
    ) == 0
    # Wpis ma wskazywać fakturę: bez `zrodlo_id` byłby osierocony (patrz test niżej).
    # Połączenie współdzielone z usługami ma row_factory = sqlite3.Row, a Row nie równa się krotce.
    assert [tuple(w) for w in conn.execute(
        "SELECT zrodlo_typ, zrodlo_id FROM kpir_wpis WHERE miesiac = ?", (OKRES,)
    ).fetchall()] == [("faktura_sprzedazy", faktura_id)]

    # --- 3. bramka przepuszcza ---
    rozliczenie.waliduj_gotowosc_wysylki(cfg, conn, OKRES)  # cicho — bez wyjątku

def test_bez_zrodlo_id_wpis_zostaje_osierocony_i_bramka_odmawia_dalej(cfg, conn, kontekst):
    """Kontrast z testem wyżej — bez `zrodlo_id` wpis powstaje, ale JOIN
    `uslugi.faktury.niezaksiegowane` go nie widzi (patrzy na
    `zrodlo_typ`/`zrodlo_id`, nie na samo istnienie jakiegoś wiersza w
    danym miesiącu), więc bramka odmawia DALEJ tym samym komunikatem —
    to jest dokładnie ten stan, który opisuje jako pułapkę."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", status="wyslana", data="2026-08-05"
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)

    uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        rok=2026,
        miesiac=OKRES,
        data_zdarzenia=date(2026, 8, 5),
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura FV/2026/1 (osierocona)",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_dowodu="FV/2026/1",
        # brak zrodlo_id — celowo
    )

    #: dowód WPROST, nie tylko przez skutek. Sam fakt, że bramka
    # odmawia dalej (krok niżej), nie odróżnia „wpis powstał, ale
    # osierocony" od „wpis w ogóle nie powstał" — `k.zrodlo_id = f.id` w
    # `_ZAPYTANIE_NIEZAKSIEGOWANE` (uslugi/faktury.py) daje `k.id IS NULL`
    # w OBU przypadkach (SQL: `NULL = cokolwiek` nigdy nie jest prawdą).
    # Zapytanie wprost do `kpir_wpis` sprawdza, że wiersz NAPRAWDĘ istnieje
    # i że to WŁAŚNIE `zrodlo_id IS NULL` czyni go osieroconym, nie jego
    # nieobecność.
    conn.row_factory = sqlite3.Row
    wpis = conn.execute(
        "SELECT zrodlo_typ, zrodlo_id FROM kpir_wpis WHERE miesiac = ?", (OKRES,)
    ).fetchone()
    assert wpis is not None, (
        "wpis w KPiR miał POWSTAĆ — bez tego test dowodziłby tylko, że nic "
        "się nie stało, nie że wpis jest osierocony"
    )
    assert wpis["zrodlo_typ"] == "faktura_sprzedazy"
    assert wpis["zrodlo_id"] is None, (
        "to WŁAŚNIE brak zrodlo_id czyni wpis niewidocznym dla JOIN-a w "
        "uslugi.faktury.niezaksiegowane(), nie coś innego"
    )

    with pytest.raises(rozliczenie.RozliczenieError) as blad:
        rozliczenie.waliduj_gotowosc_wysylki(cfg, conn, OKRES)
    (problem,) = [
        p
        for p in rozliczenie.stan_miesiaca(cfg, conn, OKRES).problemy
        if p.kod == "faktura_sprzedazy_niekompletna" and p.blokuje_wysylke
    ]
    assert "wpisu w KPiR" in problem.opis


def test_drugi_wpis_tej_samej_faktury_odmawia_a_numer_dowodu_idzie_z_faktury(cfg, conn, kontekst):
    """Drugi wpis podwoiłby przychód, a wpisu nie da się usunąć. Bez podanego dowodu kol. 4 niesie numer faktury."""
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", status="wyslana", data="2026-08-05")

    def ksieguj(zrodlo_id: int) -> None:
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2026,
            miesiac=OKRES,
            data_zdarzenia=date(2026, 8, 5),
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Faktura FV/2026/1",
            kwota_netto=Decimal("1000.00"),
            nip_pracodawcow=[],
            zrodlo_id=zrodlo_id,
        )

    ksieguj(faktura_id)
    for zrodlo_id, kod in ((faktura_id, "kpir.faktura_sprzedazy_juz_zaksiegowana"), (999, "kpir.brak_faktury_sprzedazy")):
        with pytest.raises(KpirError) as blad:
            ksieguj(zrodlo_id)
        assert blad.value.kod == kod
    assert [tuple(w) for w in conn.execute("SELECT kol4_nr_dowodu, zrodlo_id FROM kpir_wpis WHERE zrodlo_id IS NOT NULL")] == [
        ("FV/2026/1", faktura_id)
    ]


def test_faktura_odrzucona_i_robocza_nie_wchodzi_do_przychodu(cfg, conn, kontekst):
    """E088 #5. Faktura odrzucona przez KSeF nie istnieje w KSeF, a robocza nie została wysłana: obie odmawiają przed
    zapisem, bo zastępcza faktura przyjdzie osobno. Faktura offline czekająca na numer KSeF księguje się jak dotychczas."""
    odrzucona = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/7", status="odrzucona", nr_ksef=None, data="2026-08-05"
    )
    robocza = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/8", status="robocza", nr_ksef=None, data="2026-08-05")

    def ksieguj(zrodlo_id: int) -> None:
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2026,
            miesiac=OKRES,
            data_zdarzenia=date(2026, 8, 5),
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Gmina Testowa",
            opis="Faktura sprzedaży",
            kwota_netto=Decimal("1000.00"),
            nip_pracodawcow=[],
            zrodlo_id=zrodlo_id,
        )

    for zrodlo_id, kod in (
        (odrzucona, "kpir.faktura_sprzedazy_odrzucona"),
        (robocza, "kpir.faktura_sprzedazy_robocza"),
    ):
        with pytest.raises(KpirError) as blad:
            ksieguj(zrodlo_id)
        assert blad.value.kod == kod
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_id IS NOT NULL").fetchone()[0] == 0

    offline = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9", status="offline", nr_ksef=None, data="2026-08-05")
    ksieguj(offline)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_id = ?", (offline,)).fetchone()[0] == 1
