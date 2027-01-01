"""Dwa inwarianty najwyższej stawki w
`eliczydlo.uslugi.kpir`, dotąd nieegzekwowane żadnym testem WPROST przez
warstwę usług.

K-A — `zaksieguj_zakup_i_eksportuj`: koszt w KPIR i VAT naliczony w
rejestrze VAT muszą powstać razem albo wcale (ten sam inwariant, którego
bliźniaka po stronie sprzedaży pilnuje `test_awaria_ksiegowania_
wycofuje_wszystko_ale_zostawia_slad` w `test_integracja_faktury_kpir.py`
— stąd wzorzec awarii wstrzykniętej przez `monkeypatch`). Do tego testu
odmowa `kpir.blad_rejestru_vat` miała zero trafień w `src/tests/*.py`.

K-C — `zaksieguj_odpis_i_eksportuj`: blokady `kpir.miesiac_zamkniety` i
`kpir.remanent_wymagany` są dziś wymuszane WYŁĄCZNIE wewnątrz
`kpir.srodki_trwale.zaksieguj_odpis` (`test_kpir_zamkniecie.py` i
`test_kpir_model.py` odpowiednio) — żaden test nie sprawdzał, że te same
blokady działają na drodze przez warstwę usług (`uslugi.kpir.
zaksieguj_odpis_i_eksportuj`), którą realnie woła GUI."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.stare_fikstury import oznacz_podmiot, wstaw_rachunek_wlasny_domyslny

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

def _wstaw_fakture_zakupu(conn, *, faktura_id: int = 1) -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'NR-KSEF-ZAKUP-1', 'FV/ZAKUP/1', '1112223344', 'Dostawca Testowy',
                  '1122003017', '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  1000.00, 230.00, 1230.00, 'PLN', 'zakup.xml', 'ok')
        """,
        (faktura_id,),
    )
    conn.commit()

# --- K-A: koszt w KPIR i VAT naliczony razem albo wcale ---------------------

def test_zaksieguj_zakup_i_eksportuj_wycofuje_koszt_i_rejestr_vat_razem_gdy_rejestr_vat_pada(
    cfg, conn, kontekst, monkeypatch
):
    """Awaria PO zapisie kosztu w KPIR, ale W TRAKCIE zasilenia rejestru
    VAT (wzorzec: `test_awaria_ksiegowania_wycofuje_wszystko_ale_zostawia_
    slad` w `test_integracja_faktury_kpir.py`, tam dla przychodu/sprzedaży
    — tu ten sam mechanizm dla kosztu/zakupu). Do (analogia po stronie
    sprzedaży) taka awaria zostawiała koszt w księdze bez wpisu w rejestrze
    VAT — deklarację niezgodną z księgą, bez żadnego sygnału. Księgowanie
    zakupu musi być tak samo niepodzielne: albo oba wpisy, albo żaden."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    _wstaw_fakture_zakupu(conn)

    monkeypatch.setattr(
        uslugi_kpir.rv_model,
        "zasilanie_zakup",
        lambda *a, **k: (_ for _ in ()).throw(ValueError("symulacja awarii rejestru VAT")),
    )

    with pytest.raises(uslugi_kpir.NieprawidloweDaneError, match="symulacja awarii rejestru VAT"):
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, 1, miesiac="2026-08", kolumna_kosztu="15", kontekst=kontekst
        )

    # Koszt w KPIR NIE został — wycofany razem z rejestrem VAT, mimo że
    # zapis kosztu (kpir_model.zaksieguj_fakture_zakupu) zdążył się udać
    # PRZED wybuchem zasilenia rejestru.
    assert (
        conn.execute(
            "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
            (1,),
        ).fetchone()[0]
        == 0
    )
    # Rejestr VAT też pusty dla tej faktury — nic nie zdążyło powstać.
    assert (
        conn.execute(
            "SELECT count(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (1,)
        ).fetchone()[0]
        == 0
    )
    # Status faktury zakupu też wrócił do stanu sprzed próby księgowania —
    # UPDATE na 'zaksiegowana' był w tej samej transakcji.
    status = conn.execute(
        "SELECT status_ksiegowania FROM faktura_zakupu WHERE id = 1"
    ).fetchone()[0]
    assert status != "zaksiegowana"

# --- K-C: blokady zaksieguj_odpis wymuszone także przez warstwę usług ----

def _przyjmij_laptop(conn) -> int:
    return kpir_srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

def test_zaksieguj_odpis_i_eksportuj_odmawia_bez_remanentu_i_nie_zostawia_sladu(
    cfg, conn, kontekst
):
    """Bez remanentu początkowego roku `srodki_trwale.zaksieguj_odpis`
    rzuca `KpirError` (`kpir.remanent_wymagany`) — ale dotąd sprawdzał to wyłącznie
    `test_kpir_model.py`, wołając funkcję domenową wprost. Tu ta sama
    blokada, na drodze przez `uslugi.kpir.zaksieguj_odpis_i_eksportuj`,
    czyli tej, którą realnie woła GUI."""
    srodek_id = _przyjmij_laptop(conn)
    plik = cfg.katalog_glowny / "eksport" / "kpir-2026.csv"

    with pytest.raises(kpir_model.KpirError):
        uslugi_kpir.zaksieguj_odpis_i_eksportuj(cfg, conn, srodek_id, "2026-08", kontekst=kontekst)

    assert (
        conn.execute(
            "SELECT count(*) FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
        ).fetchone()[0]
        == 0
    )
    assert (
        conn.execute(
            "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'odpis_amortyzacyjny'"
        ).fetchone()[0]
        == 0
    )
    # Odmowa PRZED jakąkolwiek mutacją księgi — eksport audytowy nie miał
    # czego odświeżać i nie powstał.
    assert not plik.exists()

def test_zaksieguj_odpis_i_eksportuj_odmawia_gdy_miesiac_zamkniety_i_nie_odswieza_eksportu(
    cfg, conn, kontekst
):
    """Miesiąc zamknięty blokuje odpis tak samo jak każdy inny wpis KPIR
    (`kpir.miesiac_zamkniety`) — dotąd sprawdzone wyłącznie w
    `test_kpir_zamkniecie.py` na funkcji domenowej. Tu ta sama blokada
    przez `uslugi.kpir.zaksieguj_odpis_i_eksportuj`: próba odpisu w
    zamkniętym miesiącu ani nie dopisuje wpisu, ani nie odświeża pliku
    eksportu, który już istnieje od remanentu."""
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    srodek_id = _przyjmij_laptop(conn)

    kpir_zamkniecie.zamknij_miesiac(conn, "2026-08")
    assert kpir_zamkniecie.czy_zamkniety(conn, "2026-08") is True

    plik = cfg.katalog_glowny / "eksport" / "kpir-2026.csv"
    tresc_przed = plik.read_bytes()

    with pytest.raises(kpir_model.KpirError):
        uslugi_kpir.zaksieguj_odpis_i_eksportuj(cfg, conn, srodek_id, "2026-08", kontekst=kontekst)

    assert (
        conn.execute(
            "SELECT count(*) FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
        ).fetchone()[0]
        == 0
    )
    assert (
        conn.execute(
            "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'odpis_amortyzacyjny'"
        ).fetchone()[0]
        == 0
    )
    assert plik.read_bytes() == tresc_przed
