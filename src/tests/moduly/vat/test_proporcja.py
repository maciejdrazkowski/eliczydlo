"""Proporcja VAT: przykłady X-01 do X-15 z opisu kroku N04-2-7, zapis, odczyt i związek proporcji."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import reguly_proporcja
from eliczydlo.moduly.vat import usluga_proporcja as usluga
from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, DaneProporcji, RodzajProporcji
from eliczydlo.moduly.vat.podstawy import VAT_86_2G
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.baza.obliczenie import wczytaj_obliczenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# Dzień, w którym firma jest czynna przez cały rok 2026, więc każdy fakt z przepisów już obowiązuje.
DZIEN = date(2026, 12, 31)


def _cechy(vat: StatusVat) -> Cechy:
    return Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=vat)


def _firma(*okresy: OkresCech) -> Firma:
    return Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy)


def _czynna_2026() -> Firma:
    return _firma(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=_cechy(StatusVat.CZYNNY)))


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    yield replace(kontekst_testowy(conn), firma=_czynna_2026(), przepisy=wczytaj())
    conn.close()


def _dane(
    licznik: str,
    mianownik: str,
    *,
    rodzaj: RodzajProporcji = RodzajProporcji.SPRZEDAZ,
    cel: CelProporcji = CelProporcji.WSTEPNA,
    niereprezentatywna: bool = False,
    szacunkowa: str | None = None,
    uproszczenie: bool = False,
    nieodliczony: str | None = None,
    pierwsze: date | None = None,
    jpk: date | None = None,
) -> DaneProporcji:
    return DaneProporcji(
        rodzaj=rodzaj,
        cel=cel,
        licznik=Decimal(licznik),
        mianownik=Decimal(mianownik),
        niereprezentatywna=niereprezentatywna,
        szacunkowa=None if szacunkowa is None else Decimal(szacunkowa),
        uproszczenie=uproszczenie,
        nieodliczony_rok=None if nieodliczony is None else Decimal(nieodliczony),
        pierwsze_zastosowanie=pierwsze,
        przeslanie_jpk=jpk,
    )


def _proporcja(k: Kontekst, d: DaneProporcji, dzien: date = DZIEN) -> Decimal:
    return usluga.proporcja(k, d, dzien).kwota("proporcja").wartosc


def test_x01_proporcja_zaokragla_w_gore_do_procenta(k: Kontekst) -> None:
    assert _proporcja(k, _dane("72000", "100000")) == Decimal("0.72")
    assert _proporcja(k, _dane("72001", "100000")) == Decimal("0.73")


def test_x02_uproszczenie_do_100_procent_gdy_nieodliczony_ponizej_10000(k: Kontekst) -> None:
    assert _proporcja(k, _dane("98000", "100000", uproszczenie=True, nieodliczony="9999.00")) == Decimal("0.98")
    assert _proporcja(k, _dane("98001", "100000", uproszczenie=True, nieodliczony="9999.00")) == Decimal("1")


def test_x03_nieodliczony_rowny_lub_wiekszy_od_10000_nie_daje_100_procent(k: Kontekst) -> None:
    assert _proporcja(k, _dane("98001", "100000", uproszczenie=True, nieodliczony="10000.00")) == Decimal("0.99")
    assert _proporcja(k, _dane("98001", "100000", uproszczenie=True, nieodliczony="10001.00")) == Decimal("0.99")


def test_x04_uproszczenie_do_2_procent_daje_zero(k: Kontekst) -> None:
    assert _proporcja(k, _dane("1000", "100000", uproszczenie=True)) == Decimal("0")
    assert _proporcja(k, _dane("2000", "100000", uproszczenie=True)) == Decimal("0")
    assert _proporcja(k, _dane("2001", "100000", uproszczenie=True)) == Decimal("0.03")


def test_x05_bez_uproszczenia_98_001_daje_099(k: Kontekst) -> None:
    assert _proporcja(k, _dane("98001", "100000")) == Decimal("0.99")


def test_x06_prog_30000_zl_decyduje_o_proporcji_szacunkowej(k: Kontekst) -> None:
    ponizej = usluga.proporcja(k, _dane("15000", "29999", szacunkowa="0.60"), DZIEN)
    assert ponizej.kwota("proporcja").wartosc == Decimal("0.60")
    assert ponizej.ustalenie("szacunek").wartosc is True
    rowny = usluga.proporcja(k, _dane("15000", "30000", szacunkowa="0.60"), DZIEN)
    assert rowny.kwota("proporcja").wartosc == Decimal("0.50")
    assert rowny.ustalenie("szacunek").wartosc is False
    assert _proporcja(k, _dane("15000", "30001", szacunkowa="0.60")) == Decimal("0.50")


def test_x07_zawiadomienie_wczesniej_przez_dzien_przeslania_jpk(k: Kontekst) -> None:
    d = _dane(
        "50000", "100000", niereprezentatywna=True, szacunkowa="0.605",
        pierwsze=date(2026, 9, 10), jpk=date(2026, 10, 20),
    )
    o = usluga.proporcja(k, d, DZIEN)
    assert o.kwota("proporcja").wartosc == Decimal("0.61")
    assert o.ustalenie("termin_zawiadomienia").wartosc == date(2026, 10, 20)


def test_x08_bez_dnia_jpk_zawiadomienie_w_terminie_ustawowym(k: Kontekst) -> None:
    d = _dane("50000", "100000", niereprezentatywna=True, szacunkowa="0.605", pierwsze=date(2026, 9, 10))
    o = usluga.proporcja(k, d, DZIEN)
    assert o.ustalenie("termin_zawiadomienia").wartosc == date(2026, 10, 26)


def test_x09_szacunek_bez_proporcji_szacunkowej_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, _dane("5000", "10000"), DZIEN)
    assert blad.value.kod == "vat.proporcja_szacunkowa_brak"
    assert blad.value.pole == "szacunkowa"


def test_x10_uproszczenie_bez_nieodliczonego_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, _dane("99000", "100000", uproszczenie=True), DZIEN)
    assert blad.value.kod == "vat.nieodliczony_nieznany"
    assert blad.value.pole == "nieodliczony_rok"


def test_x11_dzialalnosc_zaokragla_w_gore_i_zerowy_mianownik_to_odmowa(k: Kontekst) -> None:
    assert _proporcja(k, _dane("1501", "2000", rodzaj=RodzajProporcji.DZIALALNOSC)) == Decimal("0.76")
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, _dane("1501", "0", rodzaj=RodzajProporcji.DZIALALNOSC), DZIEN)
    assert blad.value.kod == "vat.proporcja_bez_obrotu"


def test_x13_miara_dzialalnosci_z_groszami_i_ulamkiem_liczy_sie(k: Kontekst) -> None:
    # Przykład z recenzji: obrót z groszami i miara z ułamkiem. 150 000,50 z 200 000 to 75,00025 %, w górę 76 %.
    assert _proporcja(k, _dane("150000.50", "200000", rodzaj=RodzajProporcji.DZIALALNOSC)) == Decimal("0.76")
    assert _proporcja(k, _dane("2.5", "10", rodzaj=RodzajProporcji.DZIALALNOSC)) == Decimal("0.25")


@pytest.mark.parametrize(
    ("licznik", "mianownik", "szacunkowa", "pole"),
    [
        ("150000", "100000", None, "licznik"),
        ("-1", "100000", None, "licznik"),
        ("1000", "-100000", None, "mianownik"),
        ("50", "100", "75", "szacunkowa"),
        ("50", "100", "-0.1", "szacunkowa"),
    ],
)
def test_x14_wartosci_spoza_zakresu_to_odmowa_z_polem(
    k: Kontekst, licznik: str, mianownik: str, szacunkowa: str | None, pole: str
) -> None:
    # Proporcja przekracza 100 %, gdy licznik jest większy od mianownika; szacunek podany jako 75 zamiast 0,75 też.
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, _dane(licznik, mianownik, szacunkowa=szacunkowa), DZIEN)
    assert blad.value.kod == "vat.proporcja_poza_zakresem"
    assert blad.value.pole == pole


def test_x15_szacunek_jako_ulamek_od_zera_do_jednego_przechodzi(k: Kontekst) -> None:
    assert _proporcja(k, _dane("50", "100", szacunkowa="0.75")) == Decimal("0.75")
    assert _proporcja(k, _dane("50", "100", szacunkowa="1")) == Decimal("1")


def test_x12_firma_zwolniona_nie_liczy_proporcji_za_rok(k: Kontekst) -> None:
    zwolniona = replace(
        k,
        firma=_firma(OkresCech(okno=Okno(od=date(2025, 1, 1), do=None), cechy=_cechy(StatusVat.ZWOLNIONY))),
    )
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_proporcje(zwolniona, 2025, _dane("72001", "100000"))
    assert blad.value.kod == "vat.tylko_czynny"
    # Ta sama dana dla firmy czynnej daje 0,73.
    assert _proporcja(k, _dane("72001", "100000")) == Decimal("0.73")


def test_x13_zakonczony_rok_nie_szacuje_i_nie_zawiadamia(k: Kontekst) -> None:
    d = _dane(
        "10000", "20000", cel=CelProporcji.ZAKONCZONY_ROK, niereprezentatywna=True,
        szacunkowa="0.80", pierwsze=date(2026, 9, 10),
    )
    o = usluga.proporcja(k, d, DZIEN)
    assert o.kwota("proporcja").wartosc == Decimal("0.50")
    assert o.ustalenie("szacunek").wartosc is False
    with pytest.raises(KeyError):
        o.ustalenie("termin_zawiadomienia")


def test_x14_rok_zapisuje_proporcje_z_ostatniego_dnia_czynnej_czesci(k: Kontekst) -> None:
    czesciowo = replace(
        k,
        firma=_firma(
            OkresCech(okno=Okno(od=date(2026, 1, 1), do=date(2026, 6, 30)), cechy=_cechy(StatusVat.ZWOLNIONY)),
            OkresCech(okno=Okno(od=date(2026, 7, 1), do=None), cechy=_cechy(StatusVat.CZYNNY)),
        ),
    )
    numer = usluga.zapisz_proporcje(czesciowo, 2026, _dane("72001", "100000"))
    o = wczytaj_obliczenie(k.conn, numer)
    assert o is not None
    assert o.dzien == DZIEN
    assert o.kwota("proporcja").wartosc == Decimal("0.73")


def test_x15_zwiazek_mnozy_zapisane_proporcje_wstepne(k: Kontekst) -> None:
    usluga.zapisz_proporcje(k, 2026, _dane("80", "100", rodzaj=RodzajProporcji.DZIALALNOSC))
    usluga.zapisz_proporcje(k, 2026, _dane("70000", "100000"))
    assert usluga.zwiazek(k, 2026) == Decimal("0.56")


def test_x15_zwiazek_bez_zapisow_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.zwiazek(k, 2026)
    assert blad.value.kod == "vat.brak_proporcji"
    assert blad.value.komunikat == "Nie zapisano proporcji za 2026."


def test_x15_brak_proporcji_jest_kodem_uslugi_a_nie_reguly() -> None:
    assert "vat.brak_proporcji" in usluga.KODY_ODMOW
    assert "vat.brak_proporcji" not in reguly_proporcja.KODY_ODMOW


@pytest.mark.parametrize(
    ("licznik", "nieodliczony", "wynik"),
    [
        pytest.param("98001", "9999.00", "1", id="ponizej_10000_daje_100"),
        pytest.param("98001", "10000.00", "0.99", id="rowno_10000_nie_daje_100"),
        pytest.param("2000", None, "0", id="ponizej_2_procent_daje_0"),
    ],
)
def test_x16_dzialalnosc_uproszczenie_jak_przy_sprzedazy(
    k: Kontekst, licznik: str, nieodliczony: str | None, wynik: str
) -> None:
    d = _dane(licznik, "100000", rodzaj=RodzajProporcji.DZIALALNOSC, uproszczenie=True, nieodliczony=nieodliczony)
    assert _proporcja(k, d) == Decimal(wynik)


def test_x16_dzialalnosc_uproszczenie_cytuje_art_86_ust_2g(k: Kontekst) -> None:
    d = _dane("98001", "100000", rodzaj=RodzajProporcji.DZIALALNOSC, uproszczenie=True, nieodliczony="10000.00")
    assert VAT_86_2G in usluga.proporcja(k, d, DZIEN).kwota("proporcja").przepisy


def test_x17_bez_obrotu_przy_wstepnej_podpowiada_szacunek(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, _dane("1501", "0", rodzaj=RodzajProporcji.DZIALALNOSC), DZIEN)
    assert blad.value.kod == "vat.proporcja_bez_obrotu"
    assert blad.value.co_dalej == "Podaj dane z poprzedniego roku albo proporcję szacunkową."


def test_x17_bez_obrotu_za_zakonczony_rok_zostaje_bez_szacunku(k: Kontekst) -> None:
    d = _dane("1501", "0", rodzaj=RodzajProporcji.DZIALALNOSC, cel=CelProporcji.ZAKONCZONY_ROK)
    with pytest.raises(Odmowa) as blad:
        usluga.proporcja(k, d, DZIEN)
    assert blad.value.kod == "vat.proporcja_bez_obrotu"
    assert blad.value.co_dalej == "Podaj dane, z których liczy się proporcję."


# Dzień przed 26.08.2026 czyta tekst z 2025 r., który ma te same progi i terminy co tekst z sierpnia 2026 r.
def test_x18_zawiadomienie_po_pierwszym_zastosowaniu_w_2026_przed_26_08(k: Kontekst) -> None:
    # Pierwsze zastosowanie 31.01.2026: zawiadomienie do 25. dnia następnego miesiąca, czyli 25.02.2026 (art. 90 ust. 8).
    d = _dane("50000", "100000", niereprezentatywna=True, szacunkowa="0.60", pierwsze=date(2026, 1, 31))
    o = usluga.proporcja(k, d, DZIEN)
    assert o.kwota("proporcja").wartosc == Decimal("0.60")
    assert o.ustalenie("termin_zawiadomienia").wartosc == date(2026, 2, 25)


def test_x19_prog_obrotu_przed_26_08_2026_daje_szacunek(k: Kontekst) -> None:
    # Obrót 29 999 zł w 2026 r. jest poniżej 30 000 zł z art. 90 ust. 8, więc przyjmuje się proporcję szacunkową.
    o = usluga.proporcja(k, _dane("15000", "29999", szacunkowa="0.60"), date(2026, 3, 31))
    assert o.kwota("proporcja").wartosc == Decimal("0.60")
    assert o.ustalenie("szacunek").wartosc is True


def test_x20_uproszczenie_przed_26_08_2026_daje_100_procent_za_zakonczony_rok(k: Kontekst) -> None:
    # Proporcja 98,001 % z nieodliczonym VAT 9 999 zł jest powyżej 98 % i poniżej 10 000 zł, więc przyjmuje się 100 % (art. 90 ust. 10 pkt 1).
    d = _dane("98001", "100000", uproszczenie=True, nieodliczony="9999.00", cel=CelProporcji.ZAKONCZONY_ROK)
    assert usluga.proporcja(k, d, date(2026, 3, 31)).kwota("proporcja").wartosc == Decimal("1")
