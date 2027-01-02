"""Kapitał zakładowy, udziały i wypłaty wspólnikom: przykłady kapital/001 do 015 i wyplata/001 do 004 z opisu N10-2-3.

Wartości oczekiwane są przepisane z opisu kroku i przykładów, a nie liczone funkcjami testowanymi.
Zegar testowy to 1.07.2026 w Warszawie. Kapitał z umowy albo stanu wpisuje się przed tym dniem.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_uchwaly
from eliczydlo.moduly.rdzen.dane_kapital import (
    DaneKapitalu,
    DaneWyplaty,
    PakietUdzialow,
    SprawdzWyplate,
    TytulWyplatyZUdzialu,
    WycofajKapitalPoczatkowy,
    ZapiszKapitalPoczatkowy,
)
from eliczydlo.moduly.rdzen.dane_uchwaly import CofnijUchwale, FormaProtokolu, RodzajUchwaly, TrybUchwaly, ZapiszUchwale
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, NoweZdarzenie, RodzajZdarzenia
from eliczydlo.moduly.rdzen.reguly_kapital import W_STRUKTURA_KAPITALU, W_WYPLATA_WSPOLNIKOWI
from eliczydlo.moduly.rdzen.usluga_kapital import (
    kapital_zakladowy,
    sprawdz_wyplate,
    umowa_z_wzorca,
    umorzone_z_zysku,
    wycofaj_kapital_poczatkowy,
    zapisz_kapital_poczatkowy,
)
from eliczydlo.moduly.rdzen.usluga_uchwaly_kapital import wymagaj_uchwaly
from eliczydlo.moduly.rdzen.usluga_zlozenia import zapisz_zdarzenie
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
_CECHY_JDG = Cechy(
    forma=Forma.JDG,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.ZWOLNIONY,
)
_DZIEN = date(2026, 6, 30)


@pytest.fixture(scope="module")
def przepisy() -> object:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "kapital.sqlite")
    firma = Firma(
        id="firma-kapital",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=_CECHY_ZOO),),
    )
    zegar = Zegar(staly=datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA))
    yield replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=firma, zegar=zegar)
    conn.close()


def _pakiet(liczba: int, nominal: str, cena: str | None = None, glosy: int = 1) -> PakietUdzialow:
    wartosc = Decimal(nominal)
    return PakietUdzialow(
        liczba=liczba,
        wartosc_nominalna=wartosc,
        cena_objecia=wartosc if cena is None else Decimal(cena),
        glosow_na_udzial=glosy,
    )


def _kapital(
    kapital: str,
    *pakiety: PakietUdzialow,
    jeden: bool = False,
    umorzone: str = "0",
) -> DaneKapitalu:
    return DaneKapitalu(
        kapital=Decimal(kapital),
        pakiety=pakiety,
        umorzone_z_zysku=Decimal(umorzone),
        jeden_udzial_na_wspolnika=jeden,
    )


def _licz_kapital(dane: DaneKapitalu, dzien: date, przepisy: object) -> object:
    return policz(W_STRUKTURA_KAPITALU, dane, cechy=_CECHY_ZOO, na_dzien=dzien, przepisy=przepisy)  # type: ignore[arg-type]


# Przykłady kapital/001 do 015: (opis, dane, dzień, oczekiwany wynik). Wynik to (suma udziałów, do zapasowego) albo kod odmowy.
_DZIEN_UCHWALY = date(2026, 6, 30)
_KAPITAL_PRZYKLADY: tuple[tuple[str, DaneKapitalu, date, tuple[str, str] | str], ...] = (
    ("kapital/001", _kapital("5000", _pakiet(100, "50")), _DZIEN_UCHWALY, ("5000", "0")),
    ("kapital/002", _kapital("4999", _pakiet(1, "4999")), _DZIEN_UCHWALY, "rdzen.kapital_za_maly"),
    ("kapital/003", _kapital("5001", _pakiet(1, "5001")), _DZIEN_UCHWALY, ("5001", "0")),
    ("kapital/004", _kapital("4900", _pakiet(100, "49")), _DZIEN_UCHWALY, "rdzen.kapital_za_maly"),
    ("kapital/005", _kapital("9800", _pakiet(200, "49")), _DZIEN_UCHWALY, "rdzen.udzial_za_maly"),
    ("kapital/006 za mało", _kapital("5099", _pakiet(100, "51")), _DZIEN_UCHWALY, "rdzen.kapital_niezgodny"),
    ("kapital/006 zgodnie", _kapital("5100", _pakiet(100, "51")), _DZIEN_UCHWALY, ("5100", "0")),
    ("kapital/006 za dużo", _kapital("5101", _pakiet(100, "51")), _DZIEN_UCHWALY, "rdzen.kapital_niezgodny"),
    (
        "kapital/007",
        _kapital("5000", _pakiet(100, "50", cena="49.99")),
        _DZIEN_UCHWALY,
        "rdzen.udzial_ponizej_nominalu",
    ),
    ("kapital/008", _kapital("5000", _pakiet(100, "50", cena="50.01")), _DZIEN_UCHWALY, ("5000", "1.00")),
    ("kapital/009 dwa głosy", _kapital("5000", _pakiet(100, "50", glosy=2)), _DZIEN_UCHWALY, ("5000", "0")),
    ("kapital/009 trzy głosy", _kapital("5000", _pakiet(100, "50", glosy=3)), _DZIEN_UCHWALY, ("5000", "0")),
    ("kapital/009 cztery głosy", _kapital("5000", _pakiet(100, "50", glosy=4)), _DZIEN_UCHWALY, "rdzen.za_duzo_glosow"),
    (
        "kapital/010",
        _kapital("7500", _pakiet(1, "5000", glosy=2), _pakiet(1, "2500"), jeden=True),
        _DZIEN_UCHWALY,
        "rdzen.glosy_rozna_wartosc",
    ),
    (
        "kapital/011",
        _kapital("7500", _pakiet(50, "100"), _pakiet(50, "50")),
        _DZIEN_UCHWALY,
        "rdzen.udzialy_nierowne",
    ),
    ("kapital/012 początek okresu", _kapital("5000", _pakiet(100, "50")), date(2025, 1, 1), ("5000", "0")),
    ("kapital/013 przed początkiem", _kapital("5000", _pakiet(100, "50")), date(2023, 12, 4), "przepisy.brak_reguly"),
    (
        "kapital/014 jeden udział na wspólnika",
        _kapital("7500", _pakiet(1, "5000"), _pakiet(1, "2500"), jeden=True),
        _DZIEN_UCHWALY,
        ("7500", "0"),
    ),
    (
        "kapital/015 umorzone z zysku",
        _kapital("5000", _pakiet(90, "50"), umorzone="500"),
        _DZIEN_UCHWALY,
        "przechodzi",
    ),
)


@pytest.mark.parametrize(
    ("opis", "dane", "dzien", "oczekiwany"),
    _KAPITAL_PRZYKLADY,
    ids=[przyklad[0] for przyklad in _KAPITAL_PRZYKLADY],
)
def test_struktura_kapitalu_przyklady(
    opis: str, dane: DaneKapitalu, dzien: date, oczekiwany: tuple[str, str] | str, przepisy: object
) -> None:
    if isinstance(oczekiwany, str) and oczekiwany not in ("przechodzi",):
        with pytest.raises(Odmowa) as blad:
            _licz_kapital(dane, dzien, przepisy)
        assert blad.value.kod == oczekiwany
        return
    obliczenie = _licz_kapital(dane, dzien, przepisy)
    if oczekiwany == "przechodzi":
        return
    suma, zapasowy = oczekiwany
    assert obliczenie.kwota("suma_udzialow").wartosc == Decimal(suma)  # type: ignore[attr-defined]
    assert obliczenie.kwota("do_zapasowego").wartosc == Decimal(zapasowy)  # type: ignore[attr-defined]


def test_udzialy_nierowne_wskazuje_drugi_pakiet(przepisy: object) -> None:
    # Pole odmowy wskazuje pierwszy pakiet różny od pakietu 0 (K:3610).
    with pytest.raises(Odmowa) as blad:
        _licz_kapital(_kapital("7500", _pakiet(50, "100"), _pakiet(50, "50")), _DZIEN_UCHWALY, przepisy)
    assert blad.value.pole == "pakiety.1.wartosc_nominalna"


def test_glosy_rozna_wartosc_wskazuje_pakiet_z_wieloma_glosami(przepisy: object) -> None:
    # Gdy nominały są różne, pole odmowy wskazuje pakiet z więcej niż jednym głosem.
    dane = _kapital("7500", _pakiet(1, "5000"), _pakiet(1, "2500", glosy=2), jeden=True)
    with pytest.raises(Odmowa) as blad:
        _licz_kapital(dane, _DZIEN_UCHWALY, przepisy)
    assert blad.value.pole == "pakiety.1.glosow_na_udzial"


_WYPLATY_PRZYKLADY: tuple[tuple[str, TytulWyplatyZUdzialu, str, str, str, date, str | None], ...] = (
    # (opis, tytuł, kwota, aktywa netto, kapitał, dzień, oczekiwany kod albo None gdy przechodzi)
    ("wyplata/001 19999,99", TytulWyplatyZUdzialu.DYWIDENDA, "19999.99", "25000", "5000", _DZIEN_UCHWALY, None),
    ("wyplata/001 20000", TytulWyplatyZUdzialu.DYWIDENDA, "20000", "25000", "5000", _DZIEN_UCHWALY, None),
    ("wyplata/001 20000,01", TytulWyplatyZUdzialu.DYWIDENDA, "20000.01", "25000", "5000", _DZIEN_UCHWALY, "rdzen.wyplata_z_kapitalu"),
    ("wyplata/002 zwrot wkładu", TytulWyplatyZUdzialu.ZWROT_WKLADU, "1000", "25000", "5000", _DZIEN_UCHWALY, "rdzen.zakaz_zwrotu_wkladu"),
    ("wyplata/002 odsetki od wkładu", TytulWyplatyZUdzialu.ODSETKI_OD_WKLADU, "1000", "25000", "5000", _DZIEN_UCHWALY, "rdzen.zakaz_odsetek_od_udzialu"),
    ("wyplata/002 odsetki od udziału", TytulWyplatyZUdzialu.ODSETKI_OD_UDZIALU, "1000", "25000", "5000", _DZIEN_UCHWALY, "rdzen.zakaz_odsetek_od_udzialu"),
    ("wyplata/003 zaliczka", TytulWyplatyZUdzialu.ZALICZKA, "1000", "25000", "5000", _DZIEN_UCHWALY, None),
    ("wyplata/003 zwrot dopłat", TytulWyplatyZUdzialu.ZWROT_DOPLAT, "1000", "25000", "5000", _DZIEN_UCHWALY, None),
    ("wyplata/003 za umorzenie", TytulWyplatyZUdzialu.ZA_UMORZENIE, "1000", "25000", "5000", _DZIEN_UCHWALY, None),
    ("wyplata/003 inny tytuł", TytulWyplatyZUdzialu.INNY_Z_UDZIALU, "1000", "25000", "5000", _DZIEN_UCHWALY, None),
    ("wyplata/004 10.05.2025", TytulWyplatyZUdzialu.DYWIDENDA, "1000", "25000", "5000", date(2025, 5, 10), None),
)


@pytest.mark.parametrize(
    ("opis", "tytul", "kwota", "aktywa", "kapital", "dzien", "oczekiwany"),
    _WYPLATY_PRZYKLADY,
    ids=[przyklad[0] for przyklad in _WYPLATY_PRZYKLADY],
)
def test_wyplata_wspolnikowi_przyklady(
    opis: str,
    tytul: TytulWyplatyZUdzialu,
    kwota: str,
    aktywa: str,
    kapital: str,
    dzien: date,
    oczekiwany: str | None,
    przepisy: object,
) -> None:
    dane = DaneWyplaty(
        tytul=tytul,
        kwota=Decimal(kwota),
        aktywa_netto=Decimal(aktywa),
        kapital_zakladowy=Decimal(kapital),
    )
    if oczekiwany is not None:
        with pytest.raises(Odmowa) as blad:
            policz(W_WYPLATA_WSPOLNIKOWI, dane, cechy=_CECHY_ZOO, na_dzien=dzien, przepisy=przepisy)  # type: ignore[arg-type]
        assert blad.value.kod == oczekiwany
        return
    obliczenie = policz(W_WYPLATA_WSPOLNIKOWI, dane, cechy=_CECHY_ZOO, na_dzien=dzien, przepisy=przepisy)  # type: ignore[arg-type]
    assert obliczenie.kwota("po_wyplacie").wartosc == Decimal(aktywa) - Decimal(kwota)  # type: ignore[attr-defined]


def test_wyplata_po_wyplacie_przy_dywidendzie_19999_99(przepisy: object) -> None:
    dane = DaneWyplaty(
        tytul=TytulWyplatyZUdzialu.DYWIDENDA,
        kwota=Decimal("19999.99"),
        aktywa_netto=Decimal("25000"),
        kapital_zakladowy=Decimal("5000"),
    )
    obliczenie = policz(W_WYPLATA_WSPOLNIKOWI, dane, cechy=_CECHY_ZOO, na_dzien=_DZIEN_UCHWALY, przepisy=przepisy)  # type: ignore[arg-type]
    assert obliczenie.kwota("po_wyplacie").wartosc == Decimal("5000.01")  # type: ignore[attr-defined]


def _stan(k: Kontekst, dzien: date, kapital: str) -> int:
    return zapisz_kapital_poczatkowy(k, ZapiszKapitalPoczatkowy(dzien=dzien, kapital=Decimal(kapital))).id


def test_brak_kapitalu_bez_zapisu(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        kapital_zakladowy(k, _DZIEN)
    assert blad.value.kod == "rdzen.brak_kapitalu"


def test_stan_poczatkowy_liczy_kapital_od_dnia(k: Kontekst) -> None:
    wpis = zapisz_kapital_poczatkowy(k, ZapiszKapitalPoczatkowy(dzien=date(2025, 1, 1), kapital=Decimal("5000")))
    assert wpis.id >= 1
    assert kapital_zakladowy(k, _DZIEN) == Decimal("5000")
    assert umorzone_z_zysku(k, _DZIEN) == Decimal("0")
    with pytest.raises(Odmowa) as blad:
        kapital_zakladowy(k, date(2024, 12, 31))
    assert blad.value.kod == "rdzen.brak_kapitalu"


def test_kapital_zero_i_grosze_sa_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as zero:
        zapisz_kapital_poczatkowy(k, ZapiszKapitalPoczatkowy(dzien=date(2025, 1, 1), kapital=Decimal("0")))
    assert zero.value.kod == "rdzen.kapital_zero"
    with pytest.raises(Odmowa) as grosze:
        zapisz_kapital_poczatkowy(k, ZapiszKapitalPoczatkowy(dzien=date(2025, 1, 1), kapital=Decimal("4999.999")))
    assert grosze.value.kod == "rdzen.kwota_bledna"


def test_wycofany_stan_przestaje_liczyc_kapital(k: Kontekst) -> None:
    wpis_id = _stan(k, date(2025, 1, 1), "5000")
    wycofaj_kapital_poczatkowy(k, WycofajKapitalPoczatkowy(id=wpis_id, powod="pomyłka w KRS"))
    with pytest.raises(Odmowa) as brak:
        kapital_zakladowy(k, _DZIEN)
    assert brak.value.kod == "rdzen.brak_kapitalu"
    with pytest.raises(Odmowa) as ponownie:
        wycofaj_kapital_poczatkowy(k, WycofajKapitalPoczatkowy(id=wpis_id, powod="drugi raz"))
    assert ponownie.value.kod == "rdzen.kapital_poczatkowy_nie_ma"


def test_umowa_s24_daje_kapital_i_wzorzec(k: Kontekst) -> None:
    with transakcja(k.conn):
        zapisz_zdarzenie(
            k,
            NoweZdarzenie(
                RodzajZdarzenia.UMOWA_SPOLKI,
                data=date(2026, 3, 1),
                forma=FormaUmowy.S24,
                kapital=Decimal("5000"),
                udzial=Decimal("50"),
                oplaty=Decimal("0"),
            ),
        )
    assert umowa_z_wzorca(k) is True
    assert kapital_zakladowy(k, _DZIEN) == Decimal("5000")


def test_sprawdz_wyplate_odmawia_przed_zapisem(k: Kontekst) -> None:
    _stan(k, date(2025, 1, 1), "5000")
    obliczenie = sprawdz_wyplate(
        k,
        SprawdzWyplate(
            tytul=TytulWyplatyZUdzialu.DYWIDENDA,
            dzien=_DZIEN,
            kwota=Decimal("19999.99"),
            aktywa_netto=Decimal("25000"),
        ),
    )
    assert obliczenie.kwota("po_wyplacie").wartosc == Decimal("5000.01")
    with pytest.raises(Odmowa) as blad:
        sprawdz_wyplate(
            k,
            SprawdzWyplate(
                tytul=TytulWyplatyZUdzialu.DYWIDENDA,
                dzien=_DZIEN,
                kwota=Decimal("20000.01"),
                aktywa_netto=Decimal("25000"),
            ),
        )
    assert blad.value.kod == "rdzen.wyplata_z_kapitalu"


def _podzial(k: Kontekst, *, za: int = 3, przeciw: int = 0) -> int:
    uchwala = usluga_uchwaly.zapisz_uchwale(
        k,
        ZapiszUchwale(
            dzien=date(2026, 6, 25),
            rodzaj=RodzajUchwaly.PODZIAL_ZYSKU,
            tryb=TrybUchwaly.ZGROMADZENIE,
            forma=FormaProtokolu.ZWYKLA,
            tresc="Podział zysku za 2025 rok.",
            bilans=date(2025, 12, 31),
            kwota=Decimal("1000"),
            glosy_za=za,
            glosy_przeciw=przeciw,
            glosy_wstrzymane=0,
            glosy_wylaczone=0,
            wszyscy_zgodzili=None,
            wszyscy_glosowali=None,
            zmienia_umowe=None,
            zwieksza_swiadczenia=False,
            zgoda_dotyczonych=None,
            strata_art_233=False,
            umowa_licznik=None,
            umowa_mianownik=None,
        ),
    )
    return uchwala.id


def test_wymagaj_uchwaly_przyjmuje_podjeta_uchwale(k: Kontekst) -> None:
    uchwala_id = _podzial(k)
    assert wymagaj_uchwaly(k, uchwala_id, RodzajUchwaly.PODZIAL_ZYSKU).id == uchwala_id


def test_wymagaj_uchwaly_odmawia_innego_rodzaju(k: Kontekst) -> None:
    uchwala_id = _podzial(k)
    with pytest.raises(Odmowa) as blad:
        wymagaj_uchwaly(k, uchwala_id, RodzajUchwaly.DOPLATY)
    assert blad.value.kod == "rdzen.uchwala_innego_rodzaju"


def test_wymagaj_uchwaly_odmawia_niepodjetej(k: Kontekst) -> None:
    uchwala_id = _podzial(k, za=0, przeciw=3)
    with pytest.raises(Odmowa) as blad:
        wymagaj_uchwaly(k, uchwala_id, RodzajUchwaly.PODZIAL_ZYSKU)
    assert blad.value.kod == "rdzen.uchwala_niepodjeta"


def test_wymagaj_uchwaly_odmawia_wycofanej(k: Kontekst) -> None:
    uchwala_id = _podzial(k)
    usluga_uchwaly.cofnij_uchwale(k, CofnijUchwale(id=uchwala_id, powod="test"))
    with pytest.raises(Odmowa) as blad:
        wymagaj_uchwaly(k, uchwala_id, RodzajUchwaly.PODZIAL_ZYSKU)
    assert blad.value.kod == "rdzen.uchwala_wycofana"


def test_zapis_wymaga_dnia_nie_z_przyszlosci(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_kapital_poczatkowy(
            k,
            ZapiszKapitalPoczatkowy(dzien=date(2027, 1, 1), kapital=Decimal("5000")),
        )
    assert blad.value.kod == "rdzen.dzien_z_przyszlosci"


def test_jdg_nie_liczy_kapitalu_zakladowego(przepisy: object) -> None:
    # Wybór ZOO: dla JDG reguła nie liczy, bo kapitał zakładowy dotyczy spółki z o.o.
    with pytest.raises(Odmowa) as blad:
        policz(
            W_STRUKTURA_KAPITALU,
            _kapital("5000", _pakiet(100, "50")),
            cechy=_CECHY_JDG,
            na_dzien=_DZIEN_UCHWALY,
            przepisy=przepisy,  # type: ignore[arg-type]
        )
    assert blad.value.kod == "rdzen.tylko_spolka_zoo"
