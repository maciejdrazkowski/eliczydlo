"""Odpis podatkowy CIT na prawdziwych danych przepisu: metody, zawieszenia, sezon, firma z leasingu i ewidencja.

Oczekiwane wartości są przepisane z przykładów kroku N09-3-10, nie z wyniku programu.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import usluga_amortyzacja as usluga
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit import usluga_roznice
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_amortyzacja import (
    DaneOdpisuCit,
    DzielnikSezonu,
    MetodaCit,
    PodstawaSkladnika,
    RytmCit,
    UjmijOdpis,
)
from eliczydlo.moduly.cit.dane_roznice import OdwrocRoznice, ZrodloPrzychodow
from eliczydlo.moduly.cit.reguly_amortyzacja import WYBOR_ODPIS_PODATKOWY
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)


def _dane(**zmiany: object) -> DaneOdpisuCit:
    """Środek za 60 000 zł, liniowo 20 %, oddany w marcu 2026 r., rata kwiecień 2026 r., bez zawieszeń."""
    baza = DaneOdpisuCit(
        podstawa=PodstawaSkladnika.SRODEK_TRWALY,
        wlasny_lub_uprawniony=True,
        kompletny=True,
        samochod_osobowy=False,
        metoda=MetodaCit.LINIOWA,
        wartosc_poczatkowa=Decimal("60000"),
        wprowadzono=date(2026, 3, 15),
        oddano=date(2026, 3, 15),
        stawka=Decimal("0.20"),
        wspolczynnik=None,
        rytm=RytmCit.MIESIECZNY,
        rata=Okres(date(2026, 4, 1), date(2026, 4, 30)),
        suma_odpisow=Decimal("0"),
        suma_odpisow_na_poczatek_roku=Decimal("0"),
        poczatek_roku_podatkowego=date(2026, 1, 1),
        zakonczono=None,
        zawieszenia=(),
        sezon_od=None,
        sezon_do=None,
        dzielnik_sezonu=None,
        czesc_sfinansowana=Decimal("0"),
    )
    return replace(baza, **zmiany)


def _liczy(dane: DaneOdpisuCit) -> Obliczenie:
    return policz(
        WYBOR_ODPIS_PODATKOWY,
        dane,
        cechy=SPOLKA_CIT,
        na_dzien=dane.rata.do,
        przepisy=wczytaj_przepisy(),
    )


def _odmowa_kod(dane: DaneOdpisuCit) -> str:
    with pytest.raises(Odmowa) as blad:
        _liczy(dane)
    return blad.value.kod


# Przykłady 001 do 008 kroku N09-3-10: metoda liniowa, zakończenie, próg jednorazowy i miesiąc oddania.
@pytest.mark.parametrize(
    ("dane", "odpis", "nkup"),
    [
        pytest.param(_dane(), "1000", "0", id="001-kwiecien"),
        pytest.param(_dane(rata=Okres(date(2026, 3, 1), date(2026, 3, 31))), "0", "0", id="002-przed-poczatkiem"),
        pytest.param(_dane(suma_odpisow=Decimal("59400")), "600", "0", id="003-zostalo-600"),
        pytest.param(
            _dane(zakonczono=date(2026, 5, 10), rata=Okres(date(2026, 5, 1), date(2026, 5, 31))),
            "1000",
            "0",
            id="004-maj-wlacznie",
        ),
        pytest.param(
            _dane(zakonczono=date(2026, 5, 10), rata=Okres(date(2026, 6, 1), date(2026, 6, 30))),
            "0",
            "0",
            id="004-czerwiec-po-zbyciu",
        ),
        pytest.param(
            _dane(
                metoda=MetodaCit.JEDNORAZOWA_NISKA_WARTOSC,
                wartosc_poczatkowa=Decimal("10000"),
                stawka=None,
                rata=Okres(date(2026, 3, 1), date(2026, 3, 31)),
            ),
            "10000",
            "0",
            id="005-prog-rowno",
        ),
        pytest.param(
            _dane(
                metoda=MetodaCit.JEDNORAZOWA_NISKA_WARTOSC,
                wartosc_poczatkowa=Decimal("9999.99"),
                stawka=None,
                rata=Okres(date(2026, 4, 1), date(2026, 4, 30)),
            ),
            "9999.99",
            "0",
            id="007-miesiac-po-oddaniu",
        ),
    ],
)
def test_odpis_liniowy_i_jednorazowy_jak_w_przykladach(dane: DaneOdpisuCit, odpis: str, nkup: str) -> None:
    wynik = _liczy(dane)
    assert wynik.kwota("odpis").wartosc == Decimal(odpis)
    assert wynik.kwota("nkup").wartosc == Decimal(nkup)


def test_przyklad_006_ponad_prog_to_odmowa() -> None:
    dane = _dane(metoda=MetodaCit.JEDNORAZOWA_NISKA_WARTOSC, wartosc_poczatkowa=Decimal("10000.01"), stawka=None)
    assert _odmowa_kod(dane) == "cit.odpis_ponad_prog"


def test_przyklad_008_dwa_miesiace_po_oddaniu_to_odmowa() -> None:
    dane = _dane(
        metoda=MetodaCit.JEDNORAZOWA_NISKA_WARTOSC,
        wartosc_poczatkowa=Decimal("10000"),
        stawka=None,
        rata=Okres(date(2026, 5, 1), date(2026, 5, 31)),
    )
    assert _odmowa_kod(dane) == "cit.odpis_miesiac"


# Przykłady 009 do 015: degresywna z pierwszym rokiem, kolejnymi latami i granicą przejścia na liniową.
@pytest.mark.parametrize(
    ("dane", "odpis"),
    [
        pytest.param(
            _dane(
                metoda=MetodaCit.DEGRESYWNA,
                wartosc_poczatkowa=Decimal("120000"),
                stawka=Decimal("0.14"),
                wspolczynnik=Decimal("2.0"),
            ),
            "2800",
            id="009-pierwszy-rok",
        ),
        pytest.param(
            _dane(
                metoda=MetodaCit.DEGRESYWNA,
                wartosc_poczatkowa=Decimal("120000"),
                stawka=Decimal("0.14"),
                wspolczynnik=Decimal("2.0"),
                wprowadzono=date(2025, 6, 15),
                suma_odpisow=Decimal("16800"),
                suma_odpisow_na_poczatek_roku=Decimal("16800"),
            ),
            "2408",
            id="010-drugi-rok",
        ),
        pytest.param(
            _dane(
                metoda=MetodaCit.DEGRESYWNA,
                wartosc_poczatkowa=Decimal("120000"),
                stawka=Decimal("0.14"),
                wspolczynnik=Decimal("2.0"),
                wprowadzono=date(2025, 6, 15),
                suma_odpisow=Decimal("60000"),
                suma_odpisow_na_poczatek_roku=Decimal("60000"),
            ),
            "1400",
            id="011-rowno-zostaje-degresywna",
        ),
        pytest.param(
            _dane(
                metoda=MetodaCit.DEGRESYWNA,
                wartosc_poczatkowa=Decimal("120000"),
                stawka=Decimal("0.14"),
                wspolczynnik=Decimal("2.0"),
                wprowadzono=date(2025, 6, 15),
                suma_odpisow=Decimal("60001"),
                suma_odpisow_na_poczatek_roku=Decimal("60001"),
            ),
            "1400",
            id="012-ponizej-przechodzi-na-liniowa",
        ),
        pytest.param(
            _dane(
                metoda=MetodaCit.DEGRESYWNA,
                wartosc_poczatkowa=Decimal("120000"),
                stawka=Decimal("0.14"),
                wspolczynnik=Decimal("2.0"),
                wprowadzono=date(2025, 6, 15),
                suma_odpisow=Decimal("59999"),
                suma_odpisow_na_poczatek_roku=Decimal("59999"),
            ),
            "1400.02",
            id="013-grosze",
        ),
        pytest.param(
            _dane(
                metoda=MetodaCit.DEGRESYWNA,
                wartosc_poczatkowa=Decimal("120000"),
                stawka=Decimal("0.14"),
                wspolczynnik=Decimal("1.99"),
            ),
            "2786",
            id="015-wspolczynnik-1-99",
        ),
    ],
)
def test_odpis_degresywny_jak_w_przykladach(dane: DaneOdpisuCit, odpis: str) -> None:
    assert _liczy(dane).kwota("odpis").wartosc == Decimal(odpis)


def test_przyklad_014_degresywna_samochod_osobowy_to_odmowa() -> None:
    dane = _dane(
        metoda=MetodaCit.DEGRESYWNA,
        samochod_osobowy=True,
        wartosc_poczatkowa=Decimal("120000"),
        stawka=Decimal("0.14"),
        wspolczynnik=Decimal("2.0"),
    )
    assert _odmowa_kod(dane) == "cit.odpis_degresywna_niedozwolona"


def test_przyklad_015_wspolczynnik_2_01_to_odmowa() -> None:
    dane = _dane(
        metoda=MetodaCit.DEGRESYWNA,
        wartosc_poczatkowa=Decimal("120000"),
        stawka=Decimal("0.14"),
        wspolczynnik=Decimal("2.01"),
    )
    assert _odmowa_kod(dane) == "cit.odpis_degresywna_niedozwolona"


# Przykłady 016 do 019: część sfinansowana, rytm, sezon i jego dzielnik.
@pytest.mark.parametrize(
    ("dane", "odpis", "nkup"),
    [
        pytest.param(_dane(czesc_sfinansowana=Decimal("15000")), "1000", "250", id="016-nkup"),
        pytest.param(
            _dane(
                rytm=RytmCit.KWARTALNY,
                rata=Okres(date(2026, 4, 1), date(2026, 6, 30)),
            ),
            "3000",
            "0",
            id="017-kwartal",
        ),
        pytest.param(
            _dane(
                rata=Okres(date(2026, 5, 1), date(2026, 5, 31)),
                sezon_od=5,
                sezon_do=8,
                dzielnik_sezonu=DzielnikSezonu.MIESIACE_SEZONU,
            ),
            "3000",
            "0",
            id="018-sezon-przez-4",
        ),
        pytest.param(
            _dane(
                rata=Okres(date(2026, 5, 1), date(2026, 5, 31)),
                sezon_od=5,
                sezon_do=8,
                dzielnik_sezonu=DzielnikSezonu.DWANASCIE,
            ),
            "1000",
            "0",
            id="019-sezon-przez-12",
        ),
        pytest.param(
            _dane(
                rata=Okres(date(2026, 9, 1), date(2026, 9, 30)),
                sezon_od=5,
                sezon_do=8,
                dzielnik_sezonu=DzielnikSezonu.DWANASCIE,
            ),
            "0",
            "0",
            id="019-wrzesien-poza-sezonem",
        ),
    ],
)
def test_nkup_rytm_i_sezon_jak_w_przykladach(dane: DaneOdpisuCit, odpis: str, nkup: str) -> None:
    wynik = _liczy(dane)
    assert wynik.kwota("odpis").wartosc == Decimal(odpis)
    assert wynik.kwota("nkup").wartosc == Decimal(nkup)


# Przykłady 020 do 024: firma z leasingu, składnik bez tytułu, brak stawki i brak dzielnika.
def test_przyklad_020_firma_z_leasingu_przed_koncem_okresu_liczy_sie() -> None:
    dane = _dane(
        podstawa=PodstawaSkladnika.FIRMA_Z_LEASINGU,
        wartosc_poczatkowa=Decimal("600000"),
        poczatek_roku_podatkowego=date(2026, 12, 1),
        rata=Okres(date(2026, 12, 1), date(2026, 12, 31)),
    )
    assert _liczy(dane).kwota("odpis").wartosc == Decimal("10000")


def test_przyklad_021_firma_z_leasingu_po_uchyleniu_to_odmowa() -> None:
    dane = _dane(
        podstawa=PodstawaSkladnika.FIRMA_Z_LEASINGU,
        wartosc_poczatkowa=Decimal("600000"),
        poczatek_roku_podatkowego=date(2027, 1, 1),
        rata=Okres(date(2027, 1, 1), date(2027, 1, 31)),
    )
    assert _odmowa_kod(dane) == "cit.odpis_firma_z_leasingu"


def test_przyklad_031_firma_przeniesiona_z_ue_nie_podlega_uchyleniu() -> None:
    dane = _dane(
        podstawa=PodstawaSkladnika.FIRMA_PRZENIESIONA,
        wartosc_poczatkowa=Decimal("600000"),
        wprowadzono=date(2026, 12, 15),
        poczatek_roku_podatkowego=date(2027, 1, 1),
        rata=Okres(date(2027, 1, 1), date(2027, 1, 31)),
    )
    assert _liczy(dane).kwota("odpis").wartosc == Decimal("10000")


def test_przyklad_022_niekompletny_skladnik_to_odmowa() -> None:
    assert _odmowa_kod(_dane(kompletny=False)) == "cit.odpis_skladnik_nie_podlega"


def test_przyklad_023_brak_stawki_to_odmowa() -> None:
    assert _odmowa_kod(_dane(stawka=None)) == "cit.odpis_brak_stawki"


def test_przyklad_024_sezon_bez_dzielnika_to_odmowa() -> None:
    dane = _dane(sezon_od=5, sezon_do=8, dzielnik_sezonu=None, rata=Okres(date(2026, 5, 1), date(2026, 5, 31)))
    assert _odmowa_kod(dane) == "cit.odpis_brak_dzielnika"


# Przykłady 025 do 030: zaokrąglenie do grosza i zawieszenie działalności, art. 16c pkt 5.
def test_przyklad_025_zaokraglenie_do_grosza() -> None:
    dane = _dane(wartosc_poczatkowa=Decimal("10000"), stawka=Decimal("0.14"))
    assert _liczy(dane).kwota("odpis").wartosc == Decimal("116.67")


@pytest.mark.parametrize(
    ("dane", "odpis"),
    [
        pytest.param(
            _dane(
                wprowadzono=date(2026, 1, 15),
                zawieszenia=(Okno(date(2026, 3, 10), None),),
                rata=Okres(date(2026, 3, 1), date(2026, 3, 31)),
            ),
            "1000",
            id="026-miesiac-zawieszenia-ma-odpis",
        ),
        pytest.param(
            _dane(
                wprowadzono=date(2026, 1, 15),
                zawieszenia=(Okno(date(2026, 3, 10), None),),
                rata=Okres(date(2026, 4, 1), date(2026, 4, 30)),
            ),
            "0",
            id="027-po-zawieszeniu-bez-odpisu",
        ),
        pytest.param(
            _dane(
                wprowadzono=date(2026, 1, 15),
                zawieszenia=(Okno(date(2026, 3, 10), date(2026, 5, 14)),),
                rata=Okres(date(2026, 5, 1), date(2026, 5, 31)),
            ),
            "1000",
            id="028-wznowienie-w-maju",
        ),
        pytest.param(
            _dane(
                wprowadzono=date(2026, 1, 15),
                zawieszenia=(Okno(date(2026, 3, 10), date(2026, 5, 14)),),
                rytm=RytmCit.KWARTALNY,
                rata=Okres(date(2026, 4, 1), date(2026, 6, 30)),
            ),
            "2000",
            id="029-kwartal-bez-kwietnia",
        ),
        pytest.param(
            _dane(
                wprowadzono=date(2026, 1, 15),
                zawieszenia=(Okno(date(2026, 3, 1), None),),
                rata=Okres(date(2026, 3, 1), date(2026, 3, 31)),
            ),
            "1000",
            id="030-zawieszenie-od-poczatku-marca",
        ),
        pytest.param(
            _dane(
                wprowadzono=date(2026, 1, 15),
                zawieszenia=(Okno(date(2026, 3, 1), None),),
                rata=Okres(date(2026, 4, 1), date(2026, 4, 30)),
            ),
            "0",
            id="030-kwiecien-po-zawieszeniu",
        ),
    ],
)
def test_zawieszenie_jak_w_przykladach(dane: DaneOdpisuCit, odpis: str) -> None:
    assert _liczy(dane).kwota("odpis").wartosc == Decimal(odpis)


# Przykłady 033 i 034: pierwszy miesiąc odpisów i granica stanu prawnego.
def test_przyklad_033_odpis_za_styczen_2026() -> None:
    dane = _dane(
        wprowadzono=date(2025, 12, 15),
        rata=Okres(date(2026, 1, 1), date(2026, 1, 31)),
    )
    assert _liczy(dane).kwota("odpis").wartosc == Decimal("1000")


def test_przyklad_034_rata_przed_granica_stanu_prawnego_to_odmowa() -> None:
    dane = _dane(
        wprowadzono=date(2024, 10, 15),
        rata=Okres(date(2024, 12, 1), date(2024, 12, 31)),
    )
    assert _odmowa_kod(dane) == "przepisy.brak_reguly"


# Usługa: odpis za miesiąc, zapis różnic i odwrócenie w ewidencji CIT.
@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "odpisy.sqlite")
    yield polaczenie
    polaczenie.close()


def _otworz(k: Kontekst, nazwa: str, od: date, do: date) -> None:
    ksiegi_usluga.otworz_okres(k, OtworzOkres(nazwa, od, do, RodzajOkresu.ZWYKLY, None, None))


def _opisz(k: Kontekst, rok: date) -> None:
    usluga_rok.opisz_rok(
        k,
        OpiszRok(
            rok=rok,
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-odpisy",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=wczytaj_przepisy(),
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    _otworz(kontekst, "2026", date(2026, 1, 1), date(2026, 12, 31))
    _opisz(kontekst, date(2026, 6, 1))
    return kontekst


def test_usluga_odpis_za_styczen_2026_daje_kwote(k: Kontekst) -> None:
    dane = _dane(wprowadzono=date(2025, 12, 15), rata=Okres(date(2026, 1, 1), date(2026, 1, 31)))
    assert usluga.odpis_miesiaca(k, dane).kwota("odpis").wartosc == Decimal("1000")


def test_storno_odpisu_odwraca_wszystkie_trzy_roznice(k: Kontekst) -> None:
    dzien = date(2026, 3, 31)
    wynik = usluga.ujmij_odpis(
        k,
        UjmijOdpis(
            srodek_opis="Maszyna testowa",
            dzien=dzien,
            zrodlo=ZrodloPrzychodow.INNE,
            odpis=Decimal("1000"),
            odpis_bilansowy=Decimal("1200"),
            nkup=Decimal("250"),
            samochod_nkup=Decimal("100"),
            dekret_id=None,
        ),
    )
    # Bilansowy odpis większy od podatkowego daje jedną różnicę, a dwie części niepodatkowe po jednej.
    assert len(wynik.roznice) == 3
    assert usluga.odwroc_odpis(k, wynik.roznice, dzien) is None
    for roznica_id in wynik.roznice:
        with pytest.raises(Odmowa) as blad:
            usluga_roznice.odwroc_roznice(k, OdwrocRoznice(roznica_id=roznica_id, data_ujecia=dzien))
        assert blad.value.kod == "cit.roznica_odwrocona"


def test_import_cit_usluga_nie_laduje_kpir() -> None:
    kod = (
        "import sys; import eliczydlo.moduly.cit.usluga; "
        "print(any(n.startswith(('eliczydlo.moduly.kpir', 'eliczydlo.uslugi.kpir')) for n in sys.modules))"
    )
    wynik = subprocess.run(
        [sys.executable, "-c", kod],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
        check=True,
    )
    assert wynik.stdout.strip() == "False"
