"""Metoda kasowa VAT: wybór, rezygnacja, utrata limitu i poziom limitu, z przykładami z opisu kroku N04-1-12.

Zegar w fixture stoi na 2.01.2027, a daty i kwoty są z przykładów opisu. Sprzedaż, wybór małego podatnika i okno
profilu VAT są podstawione w teście, bo ich źródła leżą w innych krokach. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from eliczydlo.moduly.rdzen import usluga_firma, usluga_profile
from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, ProfilVat, StatusRejestracji
from eliczydlo.moduly.rdzen.dane_profile import WynikProfilu, ZmienVat
from eliczydlo.moduly.vat import usluga_kasowa, usluga_limit, usluga_metoda, usluga_okres, usluga_wpis
from eliczydlo.moduly.vat.dane import (
    PokazLimit,
    PoziomLimitu,
    SprawdzUtrate,
    StanLimitu,
    UstawMetode,
    WynikMetody,
)
from eliczydlo.moduly.vat.dane_okres import RodzajOkresu
from eliczydlo.moduly.vat.dane_wpis import EwidencjaOkresu, KwotaPola, RodzajWpisu, ZapisanyWpis
from eliczydlo.moduly.vat.operacje_metoda import OPERACJE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
LIMIT_2027 = Decimal("8469000")
PODSTAWA = "Zgłoszenie w urzędzie"


class _Maly:
    """Wynik `maly_podatnik` podstawiony w teście: tylko ustalenie i kwota, której czyta usługa."""

    def __init__(self, maly: bool, limit: Decimal) -> None:
        self._maly = maly
        self._limit = limit

    def ustalenie(self, klucz: str) -> _Wartosc:
        assert klucz == "maly_podatnik"
        return _Wartosc(self._maly)

    def kwota(self, klucz: str) -> _Wartosc:
        assert klucz == "limit_zl"
        return _Wartosc(self._limit)


class _Wartosc:
    def __init__(self, wartosc: bool | Decimal) -> None:
        self.wartosc = wartosc


def _firma(cechy: Cechy) -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )


def _profil(od: date, metoda: bool | None, do: date | None = None) -> ProfilVat:
    return ProfilVat(
        id=1,
        status=StatusRejestracji.CZYNNY,
        czestotliwosc=Czestotliwosc.KWARTALNA,
        metoda_kasowa=metoda,
        podstawa=PODSTAWA,
        od=od,
        do=do,
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    try:
        yield replace(
            kontekst_testowy(conn),
            przepisy=wczytaj(),
            firma=_firma(CZYNNY),
            zegar=Zegar(staly=datetime(2027, 1, 2, 12, tzinfo=UTC)),
        )
    finally:
        conn.close()


def _ustaw_malego(monkeypatch: pytest.MonkeyPatch, maly: bool = True, limit: Decimal = LIMIT_2027) -> None:
    monkeypatch.setattr(usluga_kasowa, "maly_podatnik", lambda _k, _p: _Maly(maly, limit))


def _ustaw_rodzaj(monkeypatch: pytest.MonkeyPatch, rodzaj: RodzajOkresu) -> None:
    monkeypatch.setattr(usluga_okres, "rodzaj_okresu", lambda _k, _miesiac: rodzaj)


def _ustaw_profile(monkeypatch: pytest.MonkeyPatch, *okna: ProfilVat) -> None:
    def na_dzien(_k: Kontekst, dzien: date) -> ProfilVat | None:
        return next((okno for okno in okna if okno.od <= dzien and (okno.do is None or dzien <= okno.do)), None)

    monkeypatch.setattr(usluga_firma, "profil_vat_na_dzien", na_dzien)


def _ustaw_sprzedaz_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    # Kwiecień jest na limicie, maj go przekracza o grosz. Wpis zakupu w kwietniu nie liczy się do sprzedaży.
    wpisy: dict[int, tuple[ZapisanyWpis, ...]] = {
        4: (
            ZapisanyWpis(
                id=1,
                okres=Okres.miesiac(2027, 4),
                rodzaj=RodzajWpisu.SPRZEDAZ,
                kwoty=(KwotaPola("K_19", Decimal("8469000.00")),),
                storno_do=None,
            ),
            ZapisanyWpis(
                id=3,
                okres=Okres.miesiac(2027, 4),
                rodzaj=RodzajWpisu.ZAKUP,
                kwoty=(KwotaPola("K_19", Decimal("1000000.00")),),
                storno_do=None,
            ),
        ),
        5: (
            ZapisanyWpis(
                id=2,
                okres=Okres.miesiac(2027, 5),
                rodzaj=RodzajWpisu.RAPORT_KASY,
                kwoty=(KwotaPola("K_19", Decimal("0.01")),),
                storno_do=None,
            ),
        ),
    }

    def ewidencja(_k: Kontekst, okres: Okres) -> EwidencjaOkresu:
        return EwidencjaOkresu(okres=okres, wiersze=wpisy.get(okres.od.month, ()), sumy=())

    monkeypatch.setattr(usluga_wpis, "ewidencja_okresu", ewidencja)


def test_wybor_kwartalny_zawiadomienie_do_konca_miesiaca_przed_okresem(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Zegar stoi na 20.03.2027, więc zawiadomienie o wyborze od 1.04.2027 jeszcze nie jest spóźnione.
    _ustaw_malego(monkeypatch)
    _ustaw_rodzaj(monkeypatch, RodzajOkresu.KWARTAL)
    k = replace(k, zegar=Zegar(staly=datetime(2027, 3, 20, 12, tzinfo=UTC)))
    podglad = usluga_metoda.podglad_ustaw_metode(k, UstawMetode(stosowana=True, od=date(2027, 4, 1)))
    assert podglad.zawiadomienie_do == date(2027, 3, 31)
    assert podglad.po_terminie is False


def test_wybor_po_terminie_zawiadomienia_ma_ostrzezenie(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Zegar 5.04.2027 jest po 31.03.2027, więc podgląd ma ostrzeżenie o minionym terminie.
    _ustaw_malego(monkeypatch)
    _ustaw_rodzaj(monkeypatch, RodzajOkresu.KWARTAL)
    k = replace(k, zegar=Zegar(staly=datetime(2027, 4, 5, 12, tzinfo=UTC)))
    podglad = usluga_metoda.podglad_ustaw_metode(k, UstawMetode(stosowana=True, od=date(2027, 4, 1)))
    assert podglad.zawiadomienie_do == date(2027, 3, 31)
    assert podglad.po_terminie is True


def test_wybor_od_dnia_poza_poczatkiem_okresu_odmawia(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_malego(monkeypatch)
    _ustaw_rodzaj(monkeypatch, RodzajOkresu.KWARTAL)
    with pytest.raises(Odmowa) as blad:
        usluga_metoda.podglad_ustaw_metode(k, UstawMetode(stosowana=True, od=date(2027, 4, 2)))
    assert blad.value.kod == "vat.kasowa_poczatek_okresu"


def test_wybor_firmy_niemalej_odmawia(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_malego(monkeypatch, maly=False)
    _ustaw_rodzaj(monkeypatch, RodzajOkresu.KWARTAL)
    with pytest.raises(Odmowa) as blad:
        usluga_metoda.podglad_ustaw_metode(k, UstawMetode(stosowana=True, od=date(2027, 4, 1)))
    assert blad.value.kod == "vat.kasowa_nie_maly"


def test_rezygnacja_przed_dwunastoma_miesiacami_odmawia(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Metoda od 1.01.2027, rezygnacja od 1.10.2027: bez utraty limitu trzeba czekać 12 miesięcy.
    _ustaw_profile(monkeypatch, _profil(date(2027, 1, 1), metoda=True))
    _ustaw_malego(monkeypatch)
    with pytest.raises(Odmowa) as blad:
        usluga_metoda.podglad_ustaw_metode(k, UstawMetode(stosowana=False, od=date(2027, 10, 1)))
    assert blad.value.kod == "vat.kasowa_za_wczesnie"
    assert blad.value.pole == "od"


def test_rezygnacja_po_dwunastu_miesiacach_zawiadamia_do_terminu_kwartalnego(
    k: Kontekst, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Metoda od 1.01.2027, rezygnacja od 1.01.2028: termin zawiadomienia to koniec grudnia 2027.
    _ustaw_profile(monkeypatch, _profil(date(2027, 1, 1), metoda=True))
    _ustaw_malego(monkeypatch)
    _ustaw_sprzedaz_2027(monkeypatch)
    podglad = usluga_metoda.podglad_ustaw_metode(k, UstawMetode(stosowana=False, od=date(2028, 1, 1)))
    assert podglad.zawiadomienie_do == date(2027, 12, 31)


def test_rezygnacja_bez_metody_odmawia(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_profile(monkeypatch, _profil(date(2027, 1, 1), metoda=False))
    with pytest.raises(Odmowa) as blad:
        usluga_metoda.podglad_ustaw_metode(k, UstawMetode(stosowana=False, od=date(2027, 10, 1)))
    assert blad.value.kod == "vat.kasowa_nie_stosowana"
    assert blad.value.pole == "od"


def test_rezygnacja_po_utracie_nie_wymaga_dwunastu_miesiecy(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Metoda od 1.01.2027, utrata z maja 2027 wyłącza ją od 1.07.2027 bez 12 miesięcy i bez zawiadomienia.
    _ustaw_profile(monkeypatch, _profil(date(2027, 1, 1), metoda=True))
    _ustaw_malego(monkeypatch)
    _ustaw_sprzedaz_2027(monkeypatch)
    podglad = usluga_metoda.podglad_ustaw_metode(k, UstawMetode(stosowana=False, od=date(2027, 7, 1)))
    assert podglad.zawiadomienie_do == date(2027, 7, 1)
    assert podglad.stosowana is False


def test_utrata_pokazuje_dzien_od_ktorego_wylaczyc_metode(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Przykład z opisu: sprzedaż kwietnia 8 469 000,00 i maja 0,01 przy limicie 8 469 000,00 daje utratę od 1.07.2027.
    _ustaw_malego(monkeypatch)
    _ustaw_sprzedaz_2027(monkeypatch)
    wynik = usluga_metoda.kasowa_sprawdz(k, SprawdzUtrate(rok=2027))
    assert wynik.ustalenie("utrata").wartosc is True
    assert wynik.ustalenie("utrata_od").wartosc == date(2027, 7, 1)
    assert wynik.ustalenie("dzien_przekroczenia").wartosc == date(2027, 5, 31)


def test_sprzedaz_rowna_limitowi_nie_przekracza(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_malego(monkeypatch, limit=Decimal("8469000.01"))
    _ustaw_sprzedaz_2027(monkeypatch)
    wynik = usluga_metoda.kasowa_sprawdz(k, SprawdzUtrate(rok=2027))
    assert wynik.ustalenie("utrata").wartosc is False


def test_kasowa_sprawdz_zwolniony_odmawia_tylko_czynnego(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    _ustaw_malego(monkeypatch)
    k = replace(k, firma=_firma(ZWOLNIONY))
    with pytest.raises(Odmowa) as blad:
        usluga_metoda.kasowa_sprawdz(k, SprawdzUtrate(rok=2027))
    assert blad.value.kod == "vat.tylko_czynny"


def test_ustaw_metode_zapisuje_profil_z_okna_na_dzien_zmiany(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Zapis przepisuje status, częstotliwość i podstawę z okna na 1.07.2027 i zmienia tylko metodę kasową.
    _ustaw_profile(monkeypatch, _profil(date(2027, 1, 1), metoda=True))
    _ustaw_malego(monkeypatch)
    _ustaw_sprzedaz_2027(monkeypatch)
    zapisane: list[ZmienVat] = []

    def zmien(_k: Kontekst, p: ZmienVat) -> WynikProfilu:
        zapisane.append(p)
        return WynikProfilu(id=7, od=p.od, skutek=None)

    monkeypatch.setattr(usluga_profile, "zmien_profil_vat", zmien)
    wynik = usluga_metoda.ustaw_metode(k, UstawMetode(stosowana=False, od=date(2027, 7, 1)))
    assert zapisane == [
        ZmienVat(
            od=date(2027, 7, 1),
            status=StatusRejestracji.CZYNNY,
            czestotliwosc=Czestotliwosc.KWARTALNA,
            metoda_kasowa=False,
            podstawa=PODSTAWA,
        )
    ]
    assert wynik == WynikMetody(profil_id=7, stosowana=False, od=date(2027, 7, 1), zawiadomienie_do=date(2027, 7, 1))


def _limit(zwolnienie: bool, sprzedaz: Decimal) -> StanLimitu:
    return StanLimitu(
        rok=2027,
        obliczenie=cast(Obliczenie, None),
        zwolnienie=zwolnienie,
        dzien_utraty=None,
        czynnosc=None,
        wartosc_sprzedazy=sprzedaz,
        limit=Decimal("240000"),
        miesiace=(),
        wylaczenia_sprawdzone=True,
        uwagi=(),
    )


@pytest.mark.parametrize(
    ("sprzedaz", "zwolnienie", "poziom"),
    [
        (Decimal("191999.99"), True, PoziomLimitu.BRAK),
        (Decimal("192000.00"), True, PoziomLimitu.OSTRZEZENIE),
        (Decimal("228000.00"), True, PoziomLimitu.ALARM),
        (Decimal("240000.01"), False, PoziomLimitu.UTRATA),
    ],
)
def test_limit_z_poziomem_progi_80_i_95_procent(
    k: Kontekst,
    monkeypatch: pytest.MonkeyPatch,
    sprzedaz: Decimal,
    zwolnienie: bool,
    poziom: PoziomLimitu,
) -> None:
    # Limit 240 000 zł: 80 % to 192 000 zł, 95 % to 228 000 zł, a ponad limit firma traci zwolnienie.
    monkeypatch.setattr(usluga_limit, "limit_zwolnienia", lambda _k, _p: _limit(zwolnienie, sprzedaz))
    k = replace(k, firma=_firma(ZWOLNIONY))
    wynik = usluga_metoda.limit_z_poziomem(k, PokazLimit(rok=2027))
    assert wynik.poziom is poziom


def test_operacje_metody_maja_zapis_z_potwierdzeniem_i_odczyt() -> None:
    operacje = {operacja.klucz: operacja for operacja in OPERACJE}
    assert set(operacje) == {"vat.metoda_kasowa_ustaw", "vat.kasowa_sprawdz"}
    ustaw = operacje["vat.metoda_kasowa_ustaw"]
    assert ustaw.potwierdzenie is not None
    assert [pole.nazwa for pole in ustaw.pola] == ["stosowana", "od"]
    assert operacje["vat.kasowa_sprawdz"].potwierdzenie is None
