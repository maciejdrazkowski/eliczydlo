"""Usunięcie błędnego raportu kasy (RO) przez jedną funkcję: CLI, okno i strona (C017#4).

Dane fikcyjne. Raport 1230,00 zł brutto na stawkę 23 % liczy się ręcznie: netto
1230 × 100 / 123 = 1000,00 zł, VAT 230,00 zł. Test sprawdza skutek w bazie: wiersz raportu,
wpis w dzienniku zdarzeń (ślad z numerem i kwotami), odmowę w zamkniętym miesiącu i to, że
numer usuniętego raportu nie wraca.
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
_OKRES = "2026-12"


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z okresem obrotowym 2026 i planem kont (wzór z `test_ksiegi_storno_odpisu`)."""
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
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    yield cfg, conn
    conn.close()


def _kontekst() -> Kontekst:
    return kontekst_testowy("usunięcie raportu kasy")


def _zapisz(cfg, conn, **kwargs):
    domyslne = {
        "kontekst": kontekst_testowy("raport kasy"),
        "data_raportu": _DATA,
        "brutto": "1230,00",
        "stawka": "23",
    }
    return uslugi_rejestr_vat.zapisz_raport_kasy(conn, **(domyslne | kwargs))


def _liczba(conn, sql: str, *parametry: object) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


def test_usuniecie_raportu_zdejmuje_wiersz_i_zostawia_slad_w_dzienniku(spolka) -> None:
    cfg, conn = spolka
    wynik = _zapisz(cfg, conn)
    assert wynik.dowod == "RO/2026/0001"

    usuniety = uslugi_rejestr_vat.usun_raport_kasy(
        cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001"
    )

    assert usuniety == "RO/2026/0001"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 0
    dane = conn.execute(
        "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy'"
    ).fetchone()
    assert dane is not None
    przed = json.loads(dane[0])
    assert przed["dowod"] == "RO/2026/0001"
    assert przed["okres"] == _OKRES
    assert przed["brutto"] == "1230.00"
    assert Decimal(przed["netto"]) == Decimal("1000.00")
    assert Decimal(przed["podatek"]) == Decimal("230.00")


def test_numer_usunietego_raportu_nie_wraca_do_puli(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    _zapisz(cfg, conn, brutto="615,00")
    uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0002")

    nastepny = _zapisz(cfg, conn, brutto="999,00")

    assert nastepny.dowod == "RO/2026/0003"


def test_usuniecie_nieistniejacego_numeru_to_odmowa_bez_zmian(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)

    with pytest.raises(NieprawidloweDaneError):
        uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0099")

    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1


def test_usuniecie_raportu_z_zamknietego_miesiaca_odmawia(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)
    # Zamknięcie okresu wymaga polityki rachunkowości obowiązującej od jego początku (uchwalonej
    # przez zgromadzenie); bez niej program odmawia zamknięcia, zanim dojdzie do odmowy usunięcia.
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
    uslugi_ksiegi.zamknij_okres(
        conn, kontekst=kontekst_testowy("zamknięcie okresu"), okres_id=_okres_id(conn)
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_rejestr_vat.usun_raport_kasy(cfg, conn, kontekst=_kontekst(), dowod="RO/2026/0001")

    assert blad.value.kod == "rejestr_vat.raport_kasy_zamkniety"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1
    assert _liczba(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy'") == 0


def _okres_id(conn) -> int:
    return _liczba(conn, "SELECT id FROM okres_obrotowy ORDER BY id LIMIT 1")


def test_druga_kasa_z_ta_sama_kwota_przechodzi_dopiero_po_potwierdzeniu(spolka) -> None:
    cfg, conn = spolka
    _zapisz(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn)
    assert blad.value.kod == "rejestr_vat.raport_kasy"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 1

    wynik = _zapisz(cfg, conn, potwierdz_druga_kase=True)

    assert wynik.dowod == "RO/2026/0002"
    assert _liczba(conn, "SELECT COUNT(*) FROM rejestr_vat_raport_kasy") == 2
