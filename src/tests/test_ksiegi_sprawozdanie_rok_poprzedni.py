"""Kolumna roku poprzedniego na koniec okresu (art. 46 ust. 1 i art. 47 ust. 1 ustawy o rachunkowości).

Spółka, która istniała przed początkiem jedynego okresu w księgach, nie ma danych roku
poprzedniego: sprawozdanie, e-Sprawozdanie i progi odmawiają, a P_8 nie wychodzi (C044#1,
C045#5). Spółka, która powstała w tym okresie, ma kwotę roku poprzedniego 0,00 i sprawozdanie
powstaje.

Oczekiwania policzono ręcznie: bilans otwarcia 5000,00 zł, konto 130 Wn to aktywa B.III,
konto 800 Ma to pasywa A.I (zał. 5 w `sprawozdanie_zal5.csv`).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import zdarzenia_podmiotu
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy
from tests.test_ksiegi_sprawozdanie_xml import _podpis, _teksty, _uzupelnij_config

_START_2027 = date(2027, 1, 1)
_KONIEC_2027 = date(2027, 12, 31)


@pytest.fixture(autouse=True)
def _rok_2027_juz_po_dniu_bilansowym(monkeypatch: pytest.MonkeyPatch) -> None:
    """e-Sprawozdanie za 2027 powstaje po 31.12.2027 (`ksiegi.xml_rok_niezakonczony`)."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2028, 1, 10))
_OTWARCIE = Decimal("5000.00")


def _zaloz(tmp_path: Path, *, data_rozpoczecia: date, krs: date | None):
    """Spółka z jednym okresem 2027 (bez roku 2026 w księgach) i bilansem otwarcia 5000,00 zł."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=data_rozpoczecia,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    if krs is not None:
        zdarzenia_podmiotu.zapisz_zdarzenie(conn, rodzaj="wpis_krs", data=krs, kontekst=kontekst)
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START_2027, data_do=_KONIEC_2027
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START_2027)
    uslugi_ksiegi.ustal_osobe_ksiag(conn, kontekst=kontekst, nazwa="Anna Testowa", od=_START_2027)
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START_2027,
        uchwala_data=date(2026, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
        konto_emerytalne=None,
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_2027,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=_OTWARCIE),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=_OTWARCIE),
        ],
    )
    uslugi_ksiegi.zapisz_zatrudnienie(
        conn,
        kontekst=kontekst,
        okres_id=okres_2027,
        zatrudnienie=Decimal("3"),
        oswiadczyl="Testowy Kierownik",
        dzien=date(2027, 1, 20),
    )
    _uzupelnij_config(wynik.plik_config, siedziba=True)
    cfg = core_config.wczytaj(katalog_glowny=wynik.katalog)
    return conn, kontekst, okres_2027, cfg


def test_bledna_data_z_configu_bez_krs_radzi_poprawe_configu(tmp_path: Path) -> None:
    # Brak wpisu KRS: data powstania pochodzi z configu, więc jej poprawka w configu jest właściwa.
    conn, _kontekst, okres_2027, cfg = _zaloz(tmp_path, data_rozpoczecia=date(2026, 1, 1), krs=None)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2027)

    assert blad.value.kod == "ksiegi.brak_okresu_poprzedniego"
    tresc = str(blad.value)
    assert "2026-01-01" in tresc
    assert "Data pochodzi z data_rozpoczecia w [dzialalnosc] configu" in tresc
    assert "popraw data_rozpoczecia w configu" in tresc
    conn.close()


def test_config_przed_krs_przed_okresem_nie_radzi_poprawki_configu(tmp_path: Path) -> None:
    # Config 2025-11-10 jest wcześniejszy niż wpis KRS 2025-12-15, a oba są przed okresem 2027. Zmiana configu
    # na dowolną datę nie usunie odmowy, więc komunikat nie może radzić jej poprawki.
    conn, _kontekst, okres_2027, cfg = _zaloz(
        tmp_path, data_rozpoczecia=date(2025, 11, 10), krs=date(2025, 12, 15)
    )

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2027)

    assert blad.value.kod == "ksiegi.brak_okresu_poprzedniego"
    tresc = str(blad.value)
    assert "2025-11-10" in tresc
    assert "wpis KRS z 2025-12-15 też jest przed okresem" in tresc
    assert "popraw data_rozpoczecia" not in tresc
    conn.close()


def test_config_przed_krs_w_okresie_radzi_poprawke_configu(tmp_path: Path) -> None:
    # Config 2026-01-01 przed okresem, wpis KRS 2027-03-01 w okresie: poprawka configu do daty w okresie
    # usuwa odmowę, więc rada zostaje.
    conn, _kontekst, okres_2027, cfg = _zaloz(
        tmp_path, data_rozpoczecia=date(2026, 1, 1), krs=date(2027, 3, 1)
    )

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2027)

    tresc = str(blad.value)
    assert "popraw data_rozpoczecia w configu" in tresc
    assert "wpis KRS z" not in tresc
    conn.close()


def test_spolka_z_krs_2020_bez_roku_poprzedniego_odmawia_sprawozdania(tmp_path: Path) -> None:
    # Config mówi 2027, ale wpis do KRS z 2020 r. czyni spółkę istniejącą przed okresem.
    conn, _kontekst, okres_2027, cfg = _zaloz(
        tmp_path, data_rozpoczecia=_START_2027, krs=date(2020, 3, 15)
    )

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2027)

    assert blad.value.kod == "ksiegi.brak_okresu_poprzedniego"
    tresc = str(blad.value)
    assert "2020-03-15" in tresc
    # Komunikat nie radzi zaksięgowania okresu z przeszłości ani poprawki configu, które niczego nie zmieniają.
    assert "Zaksięguj" not in tresc
    assert "popraw data_rozpoczecia" not in tresc
    assert "Data pochodzi z wpisu KRS" in tresc
    assert "Nie otwieraj okresu wcześniejszego niż polityka" in tresc
    assert "ksiegi obroty --okres N --csv" in tresc
    conn.close()


def test_xml_i_progi_bez_roku_poprzedniego_dla_spolki_z_krs_odmawiaja(tmp_path: Path) -> None:
    # P_8 (obowiązek badania) nie może wyjść bez danych roku poprzedniego: ani XML, ani progi.
    conn, kontekst, okres_2027, cfg = _zaloz(
        tmp_path, data_rozpoczecia=_START_2027, krs=date(2020, 3, 15)
    )
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)

    with pytest.raises(KsiegiError) as blad_xml:
        uslugi_ksiegi.sprawozdanie_xml(cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.25"))
    assert blad_xml.value.kod == "ksiegi.brak_okresu_poprzedniego"
    assert not (cfg.sciezka("eksport") / "e-sprawozdanie-SFJMAZ-2027.xml").exists()

    with pytest.raises(KsiegiError) as blad_progi:
        uslugi_ksiegi.progi_jednostki(cfg, conn, okres_id=okres_2027)
    assert blad_progi.value.kod == "ksiegi.brak_okresu_poprzedniego"
    conn.close()


def test_spolka_powstala_w_okresie_ma_zerowy_rok_poprzedni_w_xml(tmp_path: Path) -> None:
    # Start równy początkowi okresu: rok poprzedni to 0,00 i P_8 to nie (brak obowiązku bez roku poprzedniego).
    conn, kontekst, okres_2027, cfg = _zaloz(tmp_path, data_rozpoczecia=_START_2027, krs=None)
    _teksty(conn, kontekst)
    _podpis(conn, kontekst, okres_2027)

    spr = uslugi_ksiegi.sprawozdanie(cfg, conn, okres_id=okres_2027)
    assert spr.okres_poprzedni is None

    wynik = uslugi_ksiegi.sprawozdanie_xml(
        cfg, conn, rok=2027, kontekst=kontekst, kurs_eur=Decimal("4.25")
    )
    dokument = etree.fromstring(wynik.sciezka.read_bytes())
    assert dokument.xpath("(//*[local-name()='Aktywa'])[1]/*[local-name()='KwotaA']/text()") == ["5000.00"]
    assert dokument.xpath("(//*[local-name()='Aktywa'])[1]/*[local-name()='KwotaB']/text()") == ["0.00"]
    assert dokument.xpath("(//*[local-name()='Pasywa'])[1]/*[local-name()='KwotaB']/text()") == ["0.00"]
    assert dokument.xpath("string(//*[local-name()='P_8'])") == "2"
    conn.close()


def test_brak_daty_powstania_bez_roku_poprzedniego_odmawia(tmp_path: Path) -> None:
    conn, _kontekst, okres_2027, _cfg = _zaloz(tmp_path, data_rozpoczecia=_START_2027, krs=None)
    spr = ksiegi_sprawozdanie.sporzadz(conn, okres=ksiegi_model.okres_po_id(conn, okres_2027))

    with pytest.raises(KsiegiError) as blad:
        ksiegi_sprawozdanie.wymagaj_roku_poprzedniego(
            spr, poczatek_spolki=None, data_z_configu=False, data_krs=None
        )
    assert blad.value.kod == "ksiegi.brak_daty_powstania"

    ksiegi_sprawozdanie.wymagaj_roku_poprzedniego(
        spr, poczatek_spolki=_START_2027, data_z_configu=True, data_krs=None
    )
    conn.close()
