"""Storno raportu kasy (RO) z zamkniętego miesiąca (migracja 0352, `uslugi.rejestr_vat.storno_raportu_kasy`).

Dane fikcyjne. Raport 1230,00 zł brutto na stawkę 23 % liczy się ręcznie: netto 1230 × 100 / 123 = 1000,00 zł,
VAT 230,00 zł. Storno tego raportu to wiersz z kwotami −1230,00, −1000,00 i −230,00 zł (K_19 −1000,00, K_20 −230,00).

Test sprawdza skutek w bazie: wiersz storna z minusem w miesiącu storna, odniesienie do raportu, ślad w dzienniku,
odmowy (zamknięty miesiąc storna, drugie storno, storno wcześniejsze niż raport, storno storna, usunięcie raportu
mającego storno) i to, że oryginał zostaje w rejestrze.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.ksiegi import osoba
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_DATA = "2026-12-10"


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026 i planem kont (wzór z `test_raport_kasy_usuwanie`)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    yield cfg, conn
    conn.close()


def _kontekst() -> Kontekst:
    return kontekst_testowy("storno raportu kasy")


def _zapisz(cfg, conn, **kwargs):
    domyslne = {
        "kontekst": kontekst_testowy("raport kasy"),
        "data_raportu": _DATA,
        "brutto": "1230,00",
        "stawka": "23",
    }
    return uslugi_rejestr_vat.zapisz_raport_kasy(cfg, conn, **(domyslne | kwargs))


def _liczba(conn, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


def _zamknij_rok_2026(cfg, conn) -> None:
    """Zamknięcie okresu wymaga polityki rachunkowości obowiązującej od jego początku (jak w
    `test_raport_kasy_usuwanie`); bez niej program odmawia zamknięcia."""
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=_START,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    okres_id = _liczba(conn, "SELECT id FROM okres_obrotowy ORDER BY id LIMIT 1")
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=okres_id)


def test_storno_z_zamknietego_miesiaca_wpisuje_ujemny_wiersz_i_zostawia_oryginal(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zamknij_rok_2026(cfg, conn)

    komunikat = uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2027-01-05"
    )

    assert "RO/2027/0001" in komunikat
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2
    oryginal = conn.execute(
        "SELECT okres, brutto, netto, podatek, koryguje_dowod FROM rejestr_vat_raport_kasy "
        "WHERE dowod_sprzedazy = 'RO/2026/0001'"
    ).fetchone()
    assert tuple(oryginal) == ("2026-12", "1230.00", "1000.00", "230.00", None)
    storno = conn.execute(
        "SELECT okres, data_raportu, stawka, brutto, netto, podatek, k_19, k_20, koryguje_dowod "
        "FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = 'RO/2027/0001'"
    ).fetchone()
    assert storno[:3] == ("2027-01", "2027-01-05", "23")
    assert Decimal(storno[3]) == Decimal("-1230.00")
    assert Decimal(storno[4]) == Decimal("-1000.00")
    assert Decimal(storno[5]) == Decimal("-230.00")
    assert Decimal(storno[6]) == Decimal("-1000.00")
    assert Decimal(storno[7]) == Decimal("-230.00")
    assert storno[8] == "RO/2026/0001"
    dane = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat.raport_kasy.storno'"
    ).fetchone()
    assert dane is not None
    assert json.loads(dane[0])["koryguje"] == "RO/2026/0001"


def test_storno_w_zamknietym_miesiacu_storna_odmawia_bez_zmian(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zamknij_rok_2026(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-20"
        )

    assert blad.value.kod == "rejestr_vat.raport_kasy_zamkniety"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1


def test_drugie_storno_tego_samego_raportu_odmawia(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-11"
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-12"
        )

    assert blad.value.kod == "rejestr_vat.raport_kasy"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2


def test_storno_wczesniejsze_niz_raport_odmawia(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-01"
        )

    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1


def test_storno_storna_i_nieistniejacego_numeru_odmawia(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-11"
    )

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0002", data_storna="2026-12-12"
        )
    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.storno_raportu_kasy(
            cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0099", data_storna="2026-12-12"
        )

    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2


def test_raport_ze_stornem_nie_da_sie_usunac_dopoki_storno_istnieje(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    uslugi_rejestr_vat.storno_raportu_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001", data_storna="2026-12-11"
    )

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy'") == 0


def test_zapis_raportu_zostawia_wpis_w_dzienniku_z_kwotami(spolka) -> None:
    """Zapis RO wpisuje do dziennika numer i kwoty w tej samej transakcji. Ręcznie: 1230,00 zł brutto na 23 %
    to netto 1000,00 zł i VAT 230,00 zł."""
    cfg, conn = spolka
    wynik = _zapisz(cfg, conn)

    wpisy = conn.execute(
        "SELECT encja, encja_id, dane_po FROM dziennik_zdarzen WHERE operacja = 'zapis_raportu_kasy'"
    ).fetchall()
    assert len(wpisy) == 1
    encja, encja_id, po = wpisy[0]
    assert (encja, encja_id) == ("rejestr_vat_raport_kasy", wynik.rejestr_id)
    po = json.loads(po)
    assert po["dowod"] == "RO/2026/0001"
    assert (po["brutto"], po["netto"], po["podatek"]) == ("1230.00", "1000.00", "230.00")
