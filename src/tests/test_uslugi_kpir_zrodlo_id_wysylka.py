"""Test — bramka `waliduj_gotowosc_wysylki` odsyła do
`python -m eliczydlo faktury dokoncz-ksiegowanie --faktura N` przy fakturze
sprzedaży bez wpisu w KPiR. Wpis, który ta komenda dopisuje, wiąże się z fakturą
przez `zrodlo_id`. Wpis osierocony (bez tego wiązania) JOIN w
`uslugi.faktury.niezaksiegowane` nie widzi, a bramka odmawia dalej tym samym komunikatem.
Właściciel wykonuje dokładnie to, co program mu każe.

Test przechodzi CAŁĄ drogę właściciela przez `main`, nie przez funkcję:
1. bramka odmawia z komunikatem o braku wpisu w KPiR,
2. polecenie z komunikatu, `faktury dokoncz-ksiegowanie --faktura N`, zapisuje
   wpis z `zrodlo_id` wskazującym fakturę,
3. bramka przepuszcza."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie
from tests.conftest import oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

OKRES = "2026-08"


def _zapisz_xml_sprzedazy(conn: sqlite3.Connection, katalog: Path, faktura_id: int) -> None:
    """Zapisuje XML FA(3) faktury, tak jak zostawia go wysyłka. Bez XML-u odtworzenie wizualizacji po zatwierdzeniu
    odmawia, a `faktury dokoncz-ksiegowanie` kończy się kodem 1. Dane zgodne z `_dodaj_fakture_sprzedazy`: pozycja
    23 %, netto 1000,00, VAT 230,00, nabywca 1111111111. Nagłówek dostaje sumy z XML-u, bo wysyłka je zapisuje."""
    dane = DaneFaktury(
        jst=False,
        gv=False,
        numer="FV/2026/1",
        data_wystawienia=date(2026, 8, 5),
        data_sprzedazy=date(2026, 8, 5),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip="1122003017", nazwa="Test", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        nabywca=Podmiot(nip="1111111111", nazwa="Gmina Testowa", adres_l1="ul. Testowa 1", adres_l2="00-001 Warszawa"),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa programistyczna",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("1000.00"),
                stawka_vat="23",
            ),
        ),
    )
    sciezka = katalog / "FV_2026_1.xml"
    sciezka.write_bytes(buduj_fa3(dane, data_wytworzenia=datetime(2026, 8, 5, 12, 0, 0)))
    conn.execute(
        "UPDATE faktura_sprzedazy SET sciezka_xml = ?, netto = '1000.00', vat = '230.00', brutto = '1230.00' "
        "WHERE id = ?",
        (str(sciezka), faktura_id),
    )
    conn.commit()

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
    _zapisz_xml_sprzedazy(conn, tmp_path, faktura_id)
    # Wysyłka online zostawia zakończoną próbę z środowiskiem KSeF. Bez niej PDF po zatwierdzeniu nie wie,
    # w którym środowisku jest faktura, i odmawia (`_srodowisko_faktury`).
    conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, zakonczono_ts, wynik, nr_ksef) "
        "VALUES (?, 'test', '2026-08-05T10:00:00Z', 'przyjeta', (SELECT nr_ksef FROM faktura_sprzedazy WHERE id = ?))",
        (faktura_id, faktura_id),
    )
    conn.commit()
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
    assert f"faktury dokoncz-ksiegowanie --faktura {faktura_id}" in problem.rozwiazanie

    # --- 2. dokładnie to, do czego komunikat odsyła: `faktury dokoncz-ksiegowanie --faktura N` przez `main` ---
    (tmp_path / "config.toml").write_text(
        '[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n'
        '[firma]\nnip = "1122003017"\nnazwa = "Test"\nforma_prawna = "jdg"\n\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n\n"
        '[sciezki]\nbaza_danych = "test.db"\neksport = "eksport"\nbiezace = "biezace"\n',
        encoding="utf-8",
    )
    conn.commit()
    assert main(
        ["--config", str(tmp_path / "config.toml"), "faktury", "dokoncz-ksiegowanie", "--faktura", str(faktura_id)]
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



def test_przychod_reczny_nie_przyjmuje_faktura_id(tmp_path: Path):
    """Ręczny przychód nie wiąże się z fakturą: `kpir zaksieguj przychod` nie zna `--faktura-id`, więc argparse
    odmawia kodem 2. Wiązanie z fakturą robi `faktury dokoncz-ksiegowanie`."""
    with pytest.raises(SystemExit) as blad:
        main(
            [
                "--config", str(tmp_path / "config.toml"), "kpir", "zaksieguj", "przychod",
                "--rok", "2026", "--miesiac", OKRES, "--data", "2026-08-05",
                "--nip", "1111111111", "--nazwa", "Gmina Testowa", "--opis", "Faktura FV/2026/1",
                "--kwota", "1000.00", "--faktura-id", "1",
            ]
        )
    assert blad.value.code == 2
