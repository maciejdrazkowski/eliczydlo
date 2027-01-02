"""Korekta roczna VAT i sprzedaż środka trwałego: przykłady C-01 do C-20 z opisu kroku N04-2-8 oraz ścieżka z ewidencją."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import reguly_korekta_roczna as reguly
from eliczydlo.moduly.vat import usluga_korekta_roczna as usluga
from eliczydlo.moduly.vat import usluga_proporcja, usluga_wpis
from eliczydlo.moduly.vat.dane_korekta_roczna import (
    DaneKorektyRocznej,
    DaneSprzedazySrodka,
    KorektaRoczna,
    SprzedajSrodek,
    SrodekKorekty,
)
from eliczydlo.moduly.vat.dane_okres import RodzajOkresu
from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, DaneProporcji, RodzajProporcji
from eliczydlo.moduly.rdzen.usluga_zapisy import oswiadczenia
from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, PrawoOdliczenia, RodzajWpisu
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.zapis import dodaj_zapis
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Tabela, WierszTabeli
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
ROK = 2026
# Wpisy, które usługa dodaje, potrzebują kodów pól ewidencji. Prawdziwe tabele piszą inne kroki.
_POLA = ("K_40", "K_41", "K_44", "K_45")


def _cechy(vat: StatusVat) -> Cechy:
    return Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=vat)


def _srodek(
    srodek_id: int = 1,
    podatek: str = "46000",
    wartosc: str = "200000",
    nabycie: str = "0.70",
    oddany: int = 2024,
    nieruchomosc: bool = False,
) -> SrodekKorekty:
    return SrodekKorekty(
        id=srodek_id,
        nazwa=f"Środek {srodek_id}",
        podatek=Decimal(podatek),
        wartosc_poczatkowa=Decimal(wartosc),
        nieruchomosc=nieruchomosc,
        rok_oddania=oddany,
        proporcja_przy_nabyciu=Decimal(nabycie),
    )


def _korekta(
    *,
    rodzaj: RodzajProporcji = RodzajProporcji.SPRZEDAZ,
    podatek: str = "0",
    wstepna: str = "0.80",
    roku: str = "0.80",
    srodki: tuple[SrodekKorekty, ...] = (),
    rezygnacja: bool = False,
    koniec: date | None = None,
    rodzaj_okresu: RodzajOkresu = RodzajOkresu.MIESIAC,
) -> DaneKorektyRocznej:
    return DaneKorektyRocznej(
        rodzaj=rodzaj,
        rok=ROK,
        podatek_mieszany=Decimal(podatek),
        proporcja_wstepna=Decimal(wstepna),
        proporcja_roku=Decimal(roku),
        srodki=srodki,
        rezygnacja=rezygnacja,
        koniec_dzialalnosci=koniec,
        rodzaj_okresu=rodzaj_okresu,
    )


def _korekta_policz(d: DaneKorektyRocznej, cechy: Cechy | None = None) -> Obliczenie:
    return policz(
        reguly.WYBOR_KOREKTA_ROCZNA,
        d,
        cechy=cechy or _cechy(StatusVat.CZYNNY),
        na_dzien=date(d.rok, 12, 31),
        przepisy=PRZEPISY,
    )


def _sprzedaz_policz(d: DaneSprzedazySrodka, cechy: Cechy | None = None) -> Obliczenie:
    return policz(
        reguly.WYBOR_SPRZEDAZ_SRODKA,
        d,
        cechy=cechy or _cechy(StatusVat.CZYNNY),
        na_dzien=d.dzien_sprzedazy,
        przepisy=PRZEPISY,
    )


def _k45(o: Obliczenie) -> Decimal:
    return o.kwota("korekta_pozostale").wartosc


def _k44(o: Obliczenie) -> Decimal:
    return o.kwota("korekta_srodki").wartosc


def test_c01_pozostale_z_roznicy_proporcji() -> None:
    o = _korekta_policz(_korekta(podatek="20000", wstepna="0.70", roku="0.75"))
    assert _k45(o) == Decimal("1000.00")
    assert _k44(o) == Decimal("0.00")


def test_c02_rezygnacja_granica_dwoch_punktow() -> None:
    assert _k45(_korekta_policz(_korekta(podatek="20000", wstepna="0.70", roku="0.71", rezygnacja=True))) == 0
    assert _k45(_korekta_policz(_korekta(podatek="20000", wstepna="0.70", roku="0.72", rezygnacja=True))) == 0
    with pytest.raises(Odmowa) as blad:
        _korekta_policz(_korekta(podatek="20000", wstepna="0.70", roku="0.73", rezygnacja=True))
    assert blad.value.kod == "vat.rezygnacja_niedozwolona"


@pytest.mark.parametrize(("podatek", "oczekiwane"), [("499950", Decimal(0)), ("500000", Decimal(0)), ("500050", None)])
def test_c03_rezygnacja_suma_ujemnych_nie_wieksza_niz_10000(podatek: str, oczekiwane: Decimal | None) -> None:
    d = _korekta(podatek=podatek, wstepna="0.70", roku="0.68", rezygnacja=True)
    if oczekiwane is None:
        with pytest.raises(Odmowa) as blad:
            _korekta_policz(d)
        assert blad.value.kod == "vat.rezygnacja_niedozwolona"
    else:
        assert _k45(_korekta_policz(d)) == oczekiwane


def test_c04_maszyna_przez_piec_lat_od_roku_oddania() -> None:
    srodek = _srodek(podatek="46000", wartosc="20000", nabycie="0.70", oddany=2022)
    d_2026 = _korekta(wstepna="0.80", roku="0.80", srodki=(srodek,))
    assert _k44(_korekta_policz(d_2026)) == Decimal("920.00")
    d_2027 = replace(d_2026, rok=2027)
    assert _k44(_korekta_policz(d_2027)) == Decimal("0.00")


def test_c05_budynek_przez_dziesiec_lat() -> None:
    srodek = _srodek(podatek="230000", wartosc="230000", nabycie="0.70", oddany=2020, nieruchomosc=True)
    assert _k44(_korekta_policz(_korekta(wstepna="0.80", roku="0.80", srodki=(srodek,)))) == Decimal("2300.00")


@pytest.mark.parametrize(("wartosc", "oczekiwane"), [("14999", "300.00"), ("15000", "300.00"), ("15001", "60.00")])
def test_c06_prog_15000_jednorazowo_albo_przez_piec_lat(wartosc: str, oczekiwane: str) -> None:
    srodek = _srodek(podatek="3000", wartosc=wartosc, nabycie="0.70", oddany=2026)
    o = _korekta_policz(_korekta(wstepna="0.80", roku="0.80", srodki=(srodek,)))
    assert _k44(o) == Decimal(oczekiwane)


def test_c07_okres_ujecia() -> None:
    def okres(d: DaneKorektyRocznej) -> date:
        wartosc = _korekta_policz(d).ustalenie("okres_ujecia").wartosc
        assert isinstance(wartosc, date)
        return wartosc

    assert okres(_korekta(rodzaj_okresu=RodzajOkresu.MIESIAC)) == date(2027, 1, 1)
    assert okres(_korekta(rodzaj_okresu=RodzajOkresu.KWARTAL)) == date(2027, 1, 1)
    assert okres(_korekta(koniec=date(2026, 11, 15), rodzaj_okresu=RodzajOkresu.MIESIAC)) == date(2026, 11, 1)
    assert okres(_korekta(koniec=date(2026, 11, 15), rodzaj_okresu=RodzajOkresu.KWARTAL)) == date(2026, 10, 1)


def test_c08_korekta_dziala_dla_zwolnionego() -> None:
    o = _korekta_policz(_korekta(podatek="20000", wstepna="0.70", roku="0.60"), _cechy(StatusVat.ZWOLNIONY))
    assert _k45(o) == Decimal("-2000.00")


def test_c09_zaokraglenie_od_polowy_grosza() -> None:
    assert _k45(_korekta_policz(_korekta(podatek="0.50", wstepna="0.70", roku="0.71"))) == Decimal("0.01")


def test_c11_rezygnacja_pomija_pozostale_i_liczy_drogi_srodek() -> None:
    srodek = _srodek(podatek="46000", wartosc="200000", nabycie="0.70", oddany=2024)
    o = _korekta_policz(
        _korekta(podatek="20000", wstepna="0.75", roku="0.76", srodki=(srodek,), rezygnacja=True)
    )
    assert _k45(o) == Decimal("0.00")
    assert _k44(o) == Decimal("552.00")
    assert o.ustalenie("pominieto.pozostale").wartosc is True
    assert o.ustalenie("pominieto.srodek.1").wartosc is False


def test_c12_spadek_proporcji_bez_rezygnacji() -> None:
    assert _k45(_korekta_policz(_korekta(podatek="5000", wstepna="0.80", roku="0.50"))) == Decimal("-1500.00")


def test_c13_rezygnacja_dla_dzialalnosci_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _korekta_policz(_korekta(rodzaj=RodzajProporcji.DZIALALNOSC, podatek="1000", wstepna="0.80", roku="0.81", rezygnacja=True))
    assert blad.value.kod == "vat.rezygnacja_niedozwolona"


def test_c16_sprzedaz_opodatkowana_w_roku_sprzedazy() -> None:
    d = DaneSprzedazySrodka(srodek=_srodek(), dzien_sprzedazy=date(2026, 6, 10), opodatkowana=True)
    assert _sprzedaz_policz(d).kwota("korekta_sprzedaz").wartosc == Decimal("8280.00")


def test_c17_sprzedaz_zwolniona_i_nieznana() -> None:
    zwolniona = DaneSprzedazySrodka(srodek=_srodek(), dzien_sprzedazy=date(2026, 6, 10), opodatkowana=False)
    assert _sprzedaz_policz(zwolniona).kwota("korekta_sprzedaz").wartosc == Decimal("-19320.00")
    nieznana = DaneSprzedazySrodka(srodek=_srodek(), dzien_sprzedazy=date(2026, 6, 10), opodatkowana=None)
    with pytest.raises(Odmowa) as blad:
        _sprzedaz_policz(nieznana)
    assert blad.value.kod == "vat.sprzedaz_srodka_nieznana"


def test_c18_po_okresie_korekty_i_do_progu_daje_zero() -> None:
    po_okresie = DaneSprzedazySrodka(srodek=_srodek(), dzien_sprzedazy=date(2029, 1, 10), opodatkowana=True)
    assert _sprzedaz_policz(po_okresie).kwota("korekta_sprzedaz").wartosc == Decimal("0.00")
    prog = DaneSprzedazySrodka(
        srodek=_srodek(wartosc="15000"), dzien_sprzedazy=date(2026, 6, 10), opodatkowana=True
    )
    assert _sprzedaz_policz(prog).kwota("korekta_sprzedaz").wartosc == Decimal("0.00")


def test_c20_zwolniony_sprzedaje_z_korekta() -> None:
    d = DaneSprzedazySrodka(srodek=_srodek(), dzien_sprzedazy=date(2026, 6, 10), opodatkowana=True)
    o = _sprzedaz_policz(d, _cechy(StatusVat.ZWOLNIONY))
    assert o.kwota("korekta_sprzedaz").wartosc == Decimal("8280.00")


# Ścieżka z ewidencją: proporcje, wpisy zakupu i oświadczenie o sprzedaży.


class _PrzepisyZPolami:
    """Przepisy z wczytanego zbioru i tabelą pól ewidencji tylko dla tych testów."""

    def __init__(self, bazowe: object) -> None:
        self._bazowe = bazowe

    def __getattr__(self, nazwa: str) -> object:
        return getattr(self._bazowe, nazwa)

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        if klucz == "vat.pola_ewidencji":
            wiersze = tuple(
                WierszTabeli(kod=kod, nazwa=kod, ponad=None, do=None, do_wlacznie=False, wartosci=()) for kod in _POLA
            )
            return Tabela(
                klucz=klucz,
                nazwa=klucz,
                jednostka_progu=None,
                wiersze=wiersze,
                okno=Okno(date(2025, 1, 1), None),
                podstawy=(),
            )
        return self._bazowe.tabela(klucz, dzien)  # type: ignore[attr-defined]


def _czynna() -> Firma:
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=_cechy(StatusVat.CZYNNY)),),
    )


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    yield replace(kontekst_testowy(conn), firma=_czynna(), przepisy=_PrzepisyZPolami(PRZEPISY))
    conn.close()


def _zapisz_proporcje(k: Kontekst) -> None:
    def dane(rodzaj: RodzajProporcji, cel: CelProporcji, licznik: str) -> DaneProporcji:
        return DaneProporcji(
            rodzaj=rodzaj,
            cel=cel,
            licznik=Decimal(licznik),
            mianownik=Decimal(100),
            niereprezentatywna=False,
            szacunkowa=None,
            uproszczenie=False,
            nieodliczony_rok=None,
            pierwsze_zastosowanie=None,
            przeslanie_jpk=None,
        )

    usluga_proporcja.zapisz_proporcje(k, ROK, dane(RodzajProporcji.SPRZEDAZ, CelProporcji.WSTEPNA, "70"))
    usluga_proporcja.zapisz_proporcje(k, ROK, dane(RodzajProporcji.SPRZEDAZ, CelProporcji.ZAKONCZONY_ROK, "75"))
    usluga_proporcja.zapisz_proporcje(k, ROK, dane(RodzajProporcji.DZIALALNOSC, CelProporcji.WSTEPNA, "80"))
    usluga_proporcja.zapisz_proporcje(k, ROK, dane(RodzajProporcji.DZIALALNOSC, CelProporcji.ZAKONCZONY_ROK, "90"))


def _wpis_zakupu(
    k: Kontekst,
    dowod: str,
    podatek: Decimal | None,
    *,
    prawo: PrawoOdliczenia = PrawoOdliczenia.CZESCIOWE,
    proporcja: Decimal | None = Decimal("0.70"),
    kwoty: tuple[KwotaPola, ...] = (),
    srodek_trwaly: bool | None = None,
) -> int:
    wpis = usluga_wpis.dodaj_wpis(
        k,
        NowyWpis(
            rodzaj=RodzajWpisu.ZAKUP,
            okres=Okres.miesiac(ROK, 3),
            dowod=dowod,
            data_wystawienia=date(ROK, 3, 10),
            data_sprzedazy=None,
            data_obowiazku=None,
            data_wplywu=None,
            nr_ksef=None,
            off=False,
            bfk=False,
            typ_dokumentu=None,
            faktura_sprzedazy_id=None,
            faktura_zakupu_id=None,
            kraj=None,
            nr_kontrahenta=None,
            nazwa_kontrahenta=None,
            waluta="PLN",
            kwota_wal=None,
            kurs=None,
            tabela_nbp=None,
            stawka=None,
            wartosc=None,
            ilosc=None,
            opis=None,
            prawo_do_odliczenia=prawo,
            proporcja=proporcja,
            srodek_trwaly=srodek_trwaly,
            podatek_dokumentu=podatek,
            udzial_pojazdu=None,
            kasowa=False,
            nabywca_czynny=None,
            tp=False,
            powod_braku_vat=None,
            data_powrotu=None,
            call_off_id=None,
            wylaczenie_id=None,
            kwoty=kwoty,
            oznaczenia=(),
        ),
    )
    return wpis.id


def test_c14_dwa_rodzaje_rozbijaja_roznice_iloczynow(k: Kontekst) -> None:
    _zapisz_proporcje(k)
    _wpis_zakupu(k, "FZ/1/2026", Decimal("10000.00"))
    obliczenia = usluga.policz_korekte_roczna(k, KorektaRoczna(rok=ROK, rezygnacja=False))
    razem = sum((_k45(o) for o in obliczenia), Decimal(0))
    assert razem == Decimal("1150.00")
    assert sorted(_k45(o) for o in obliczenia) == [Decimal("450.00"), Decimal("700.00")]


def test_c15_brak_proporcji_odmawia(k: Kontekst) -> None:
    _wpis_zakupu(k, "FZ/2/2026", Decimal("10000.00"))
    with pytest.raises(Odmowa) as blad:
        usluga.policz_korekte_roczna(k, KorektaRoczna(rok=ROK, rezygnacja=False))
    assert blad.value.kod == "vat.brak_proporcji"


def test_j09_zakup_bez_pelnego_podatku_odmawia_korekty(k: Kontekst) -> None:
    _zapisz_proporcje(k)
    _wpis_zakupu(k, "FZ/3/2026", None)
    with pytest.raises(Odmowa) as blad:
        usluga.policz_korekte_roczna(k, KorektaRoczna(rok=ROK, rezygnacja=False))
    assert blad.value.kod == "vat.brak_podatku_dokumentu"


def test_korekta_roczna_zapisuje_wpis_w_miesiacu_ujecia(k: Kontekst) -> None:
    _zapisz_proporcje(k)
    _wpis_zakupu(k, "FZ/4/2026", Decimal("20000.00"))
    wpisy = usluga.korekta_roczna(k, KorektaRoczna(rok=ROK, rezygnacja=False))
    # Dwa rodzaje proporcji dają dwa wpisy: działalność 1400,00 zł i sprzedaż 900,00 zł.
    assert sorted(wpis.kwoty[0].kwota for wpis in wpisy) == [Decimal("900.00"), Decimal("1400.00")]
    ewidencja = usluga_wpis.ewidencja_okresu(k, Okres.miesiac(ROK + 1, 1))
    suma = {kwota.pole: kwota.kwota for kwota in ewidencja.sumy}
    assert suma["K_45"] == Decimal("2300.00")


def test_sprzedaz_srodka_zapisuje_oswiadczenie_i_wpis(k: Kontekst) -> None:
    zakup = _wpis_zakupu(
        k,
        "FZ/5/2024",
        Decimal("46000.00"),
        proporcja=Decimal("0.70"),
        kwoty=(KwotaPola("K_40", Decimal("186200.00")), KwotaPola("K_41", Decimal("32200.00"))),
        srodek_trwaly=True,
    )
    dodaj_zapis(
        k.conn,
        "vat_srodek_korekty",
        {"faktura_zakupu_id": None, "vat_wpis_id": zakup, "rok_oddania": 2024, "miesiac_oddania": None, "nieruchomosc": 0},
        {},
        teraz=k.zegar.teraz(),
    )
    wpis = usluga.sprzedaz_srodka(
        k, SprzedajSrodek(srodek_id=_srodek_id(k), dzien=date(2026, 6, 10), opodatkowana=True)
    )
    assert wpis is not None
    assert wpis.kwoty == (KwotaPola("K_44", Decimal("8280.00")),)
    assert len(oswiadczenia(k, "vat.srodek_sprzedany", Okres.miesiac(ROK, 6))) == 1


def _srodek_id(k: Kontekst) -> int:
    wiersz: tuple[int] = k.conn.execute("SELECT MAX(id) FROM vat_srodek_korekty").fetchone()
    return wiersz[0]


def test_c19_srodek_bez_wartosci_odmawia(k: Kontekst) -> None:
    zakup = _wpis_zakupu(k, "FZ/6/2024", Decimal("46000.00"), proporcja=Decimal("0.70"), srodek_trwaly=True)
    dodaj_zapis(
        k.conn,
        "vat_srodek_korekty",
        {"faktura_zakupu_id": None, "vat_wpis_id": zakup, "rok_oddania": 2024, "miesiac_oddania": None, "nieruchomosc": 0},
        {},
        teraz=k.zegar.teraz(),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.sprzedaz_srodka(k, SprzedajSrodek(srodek_id=_srodek_id(k), dzien=date(2026, 6, 10), opodatkowana=True))
    assert blad.value.kod == "vat.srodek_bez_wartosci"
