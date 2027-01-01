"""Usługa okresowa w walucie obcej wystawiona przed końcem okresu: kurs KPiR dopisuje się po tym dniu.

Abonament EUR za okres do 31.12.2026 wystawiony 25.08.2026. Dzień uzyskania przychodu to 31.12.2026 (czwartek), więc
tabela KPiR to ostatni dzień roboczy przed nim: 30.12.2026 (środa, art. 11a ust. 1 PIT). Kurs VAT z dnia 24.08 zostaje.
Kwoty liczone ręcznie: netto 1000,00 EUR x 4,3100 = 4310,00 zł (kurs z tabeli 30.12.2026).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.faktury.model import DaneFaktury, KursNbp
from eliczydlo.kursy import nbp
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.uslugi import kursy as uslugi_kursy
from eliczydlo.uslugi import skrzynka
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot
from tests.test_faktury_sprzedaz_zagraniczna import _KURS_VAT, _NABYWCA_UE, _SPRZEDAWCA, _poz


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path):
    from eliczydlo.core.config import Konfiguracja

    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1234563218", "nazwa": "Testowa JDG", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

_KURS_PIT_30_12 = KursNbp(
    waluta="EUR", kurs=Decimal("4.3100"), tabela="250/A/NBP/2026", data_publikacji=date(2026, 12, 30)
)


def _abonament(*, kurs_pit: KursNbp | None) -> DaneFaktury:
    return DaneFaktury(
        jst=False,
        gv=False,
        numer="FV/2026/9",
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 12, 31),
        miejsce_wystawienia="Warszawa",
        sprzedawca=_SPRZEDAWCA,
        nabywca=_NABYWCA_UE,
        tryb_vat="vat",
        pozycje=(_poz("0 WDT", "1000.00"),),
        waluta="EUR",
        kurs=_KURS_VAT,
        kurs_pit=kurs_pit,
        usluga_okresowa=True,
    )


def test_abonament_bez_kursu_kpir_przed_koncem_okresu_sie_wystawia():
    dane = _abonament(kurs_pit=None)
    assert dane.kurs_pit is None
    # Bez kursu KPiR kwota KPiR nie istnieje: nie wolno zwracać netta w EUR jako złotych.
    assert dane.netto_pln_kpir is None


def test_abonament_bez_kursu_kpir_po_koncu_okresu_to_odmowa():
    # Ten sam abonament, ale wystawiony już po dniu przychodu: kurs KPiR musi być od razu.
    with pytest.raises(ValueError, match="dwóch kursów"):
        DaneFaktury(
            jst=False,
            gv=False,
            numer="FV/2026/10",
            data_wystawienia=date(2027, 1, 5),
            data_sprzedazy=date(2026, 12, 31),
            miejsce_wystawienia="Warszawa",
            sprzedawca=_SPRZEDAWCA,
            nabywca=_NABYWCA_UE,
            tryb_vat="vat",
            pozycje=(_poz("0 WDT", "1000.00"),),
            waluta="EUR",
            kurs=_KURS_VAT,
            kurs_pit=None,
            usluga_okresowa=True,
        )


def test_kurs_pit_z_innej_tabeli_niz_dzien_przychodu_to_odmowa():
    with pytest.raises(ValueError, match="z dnia 2026-12-30"):
        DaneFaktury(
            jst=False,
            gv=False,
            numer="FV/2026/11",
            data_wystawienia=date(2026, 8, 25),
            data_sprzedazy=date(2026, 12, 31),
            miejsce_wystawienia="Warszawa",
            sprzedawca=_SPRZEDAWCA,
            nabywca=_NABYWCA_UE,
            tryb_vat="vat",
            pozycje=(_poz("0 WDT", "1000.00"),),
            waluta="EUR",
            kurs=_KURS_VAT,
            kurs_pit=KursNbp(
                waluta="EUR", kurs=Decimal("4.2600"), tabela="172/A/NBP/2026", data_publikacji=date(2026, 8, 24)
            ),
            usluga_okresowa=True,
        )


def test_kurs_pit_z_tabeli_30_12_daje_przychod_w_zlotych():
    dane = _abonament(kurs_pit=_KURS_PIT_30_12)
    assert dane.netto_pln_kpir == Decimal("4310.00")


def test_skrzynka_pokazuje_abonament_bez_kursu_kpir(conn):
    fid = _wstaw_abonament_bez_kursu(conn)
    pozycje = skrzynka._pozycje_kursow_sprzedazy(conn)
    assert [p.identyfikator for p in pozycje] == [f"kurs:sprzedaz-bez-kursu:{fid}"]


def test_uzupelnienie_kursu_zapisuje_kurs_i_netto_pln_bez_nadpisania(conn, monkeypatch):
    monkeypatch.setattr(nbp, "_dzis", lambda: date(2027, 1, 4))
    fid = _wstaw_abonament_bez_kursu(conn)
    klient = _klient_nbp(data_tabeli="2026-12-30", kurs=4.31)

    wynik = uslugi_kursy.uzupelnij_kurs_sprzedazy(
        None, conn, fid, kontekst=kontekst_testowy(), z_nbp=True, client=klient
    )

    assert wynik.kurs == Decimal("4.31")
    assert wynik.netto_pln_kpir == Decimal("4310.00")
    wiersz = conn.execute(
        "SELECT kurs_pit_nbp, tabela_pit_nbp, data_publikacji_pit_kursu, netto_pln_kpir FROM faktura_sprzedazy WHERE id = ?",
        (fid,),
    ).fetchone()
    assert tuple(wiersz) == ("4.31", "173/A/NBP/2026", "2026-12-30", "4310.00")
    # Skrzynka przestaje pokazywać fakturę po uzupełnieniu.
    assert skrzynka._pozycje_kursow_sprzedazy(conn) == ()


def test_uzupelnienie_bez_z_nbp_to_odmowa_i_nic_nie_zapisuje(conn):
    fid = _wstaw_abonament_bez_kursu(conn)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_sprzedazy(None, conn, fid, kontekst=kontekst_testowy(), z_nbp=False)
    assert blad.value.kod == "kurs.tryb"
    assert conn.execute("SELECT kurs_pit_nbp FROM faktura_sprzedazy WHERE id = ?", (fid,)).fetchone()[0] is None


def test_uzupelnienie_z_tabela_sprzed_dnia_przychodu_to_odmowa(conn, monkeypatch):
    monkeypatch.setattr(nbp, "_dzis", lambda: date(2027, 1, 4))
    fid = _wstaw_abonament_bez_kursu(conn)
    klient = _klient_nbp(data_tabeli="2026-12-29", kurs=4.30)
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kursy.uzupelnij_kurs_sprzedazy(
            None, conn, fid, kontekst=kontekst_testowy(), z_nbp=True, client=klient
        )
    assert blad.value.kod == "kurs.zla_tabela"
    assert conn.execute("SELECT kurs_pit_nbp FROM faktura_sprzedazy WHERE id = ?", (fid,)).fetchone()[0] is None


def test_brak_kursu_kpir_daje_netto_none_zamiast_zera(conn, cfg):
    fid = _wstaw_abonament_bez_kursu(conn)
    pozycje = [f for f in uslugi_faktury.niezaksiegowane(cfg, conn) if f.faktura_id == fid]
    assert pozycje, "faktura bez kursu KPiR ma się pojawić w brakach"
    # Netto bez kursu to None, nie zero: zero wpisane do KPiR byłoby cichym błędem.
    assert pozycje[0].netto is None


def _wstaw_abonament_bez_kursu(conn: sqlite3.Connection) -> int:
    """Wiersz faktury EUR, usługa okresowa, wysłana do KSeF, bez kursu KPiR. Zapisane jak `faktury.wystaw`."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, seria, rok, nr_w_roku, data_wystawienia, data_sprzedazy, "
        "status, sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_kod_kraju, tryb_vat, netto, vat, brutto, "
        "netto_przychodu, waluta, netto_pln_kpir, kurs_nbp, tabela_nbp, data_publikacji_kursu, usluga_okresowa, "
        "nr_ksef, potwierdzono_9a) "
        "VALUES ('FV/2026/9', 'FV', 2026, 9, '2026-08-25', '2026-12-31', 'wyslana', '1234563218', '123456789', "
        "'Muster GmbH', 'DE', 'vat', '1000.00', '0.00', '1000.00', '1000.00', 'EUR', NULL, '4.2500', "
        "'171/A/NBP/2026', '2026-08-24', 1, '1234563218-20260825-ABCDEF654321-AB', 0)"
    )
    faktura_id = int(conn.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/9'").fetchone()[0])
    # Netto w złotych liczy się z pozycji faktury, więc bez niej wyszłoby zero.
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        "stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15) "
        "VALUES (?, 1, 'Abonament', '1', 'szt', '1000.00', '1000.00', '0 WDT', '0.00', '1000.00', 0)",
        (faktura_id,),
    )
    return faktura_id


def _klient_nbp(*, data_tabeli: str, kurs: float):
    def odpowiedz(request: httpx.Request) -> httpx.Response:
        tabela = [
            {
                "table": "A",
                "no": "173/A/NBP/2026",
                "effectiveDate": data_tabeli,
                "rates": [{"code": "EUR", "mid": kurs}],
            }
        ]
        return httpx.Response(200, text=json.dumps(tabela))

    return httpx.Client(transport=httpx.MockTransport(odpowiedz))
