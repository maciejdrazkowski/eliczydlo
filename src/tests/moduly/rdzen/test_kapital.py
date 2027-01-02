"""Kapitał zakładowy, struktura udziałów i kontrola wypłat: przykłady kapital/001–015, wyplata/001–004 i usługa kapitału z opisu N10-2-3.

Wartości oczekiwane są przepisane z przykładów i opisu kroku, a nie liczone funkcjami testowanymi.
Zegar testowy to 1.07.2026 w Warszawie. Dzień przykładów to 30.06.2026, gdy przykład nie podaje innego.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_uchwaly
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
from eliczydlo.moduly.rdzen.dane_zawiazanie import ZapiszUmoweSpolki
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy
from eliczydlo.moduly.rdzen import baza_kapital as baza
from eliczydlo.moduly.rdzen.reguly_kapital import W_STRUKTURA_KAPITALU, W_WYPLATA_WSPOLNIKOWI
from eliczydlo.moduly.rdzen.usluga_kapital import (
    kapital_zakladowy,
    sprawdz_wyplate,
    umorzone_z_zysku,
    umowa_z_wzorca,
    wycofaj_kapital_poczatkowy,
    zapisz_kapital_poczatkowy,
)
from eliczydlo.moduly.rdzen.usluga_uchwaly_kapital import wymagaj_uchwaly
from eliczydlo.moduly.rdzen.usluga_zawiazanie import zapisz_umowe_spolki
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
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
_UMOWA = date(2026, 1, 10)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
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


def _kapital(kapital: str, *pakiety: PakietUdzialow, jeden: bool = False, umorzone: str = "0") -> DaneKapitalu:
    return DaneKapitalu(
        kapital=Decimal(kapital),
        pakiety=pakiety,
        umorzone_z_zysku=Decimal(umorzone),
        jeden_udzial_na_wspolnika=jeden,
    )


def _struktura(dane: DaneKapitalu, dzien: date, przepisy: ZbiorPrzepisow) -> Obliczenie:
    return policz(W_STRUKTURA_KAPITALU, dane, cechy=_CECHY_ZOO, na_dzien=dzien, przepisy=przepisy)


def _wartosc(obliczenie: Obliczenie, klucz: str) -> Decimal:
    wartosc = obliczenie.kwota(klucz).wartosc
    assert isinstance(wartosc, Decimal)
    return wartosc


# kapital/001–015 z przykładów: dane, dzień i albo (suma udziałów, do zapasowego), albo kod odmowy, albo None gdy przechodzi.
_KAPITAL_PRZYKLADY: tuple[tuple[str, DaneKapitalu, date, tuple[str, str] | str | None], ...] = (
    ("kapital/001", _kapital("5000", _pakiet(100, "50")), _DZIEN, ("5000", "0")),
    ("kapital/002", _kapital("4999", _pakiet(1, "4999")), _DZIEN, "rdzen.kapital_za_maly"),
    ("kapital/003", _kapital("5001", _pakiet(1, "5001")), _DZIEN, ("5001", "0")),
    ("kapital/004", _kapital("4900", _pakiet(100, "49")), _DZIEN, "rdzen.kapital_za_maly"),
    ("kapital/005", _kapital("9800", _pakiet(200, "49")), _DZIEN, "rdzen.udzial_za_maly"),
    ("kapital/006 5099", _kapital("5099", _pakiet(100, "51")), _DZIEN, "rdzen.kapital_niezgodny"),
    ("kapital/006 5100", _kapital("5100", _pakiet(100, "51")), _DZIEN, ("5100", "0")),
    ("kapital/006 5101", _kapital("5101", _pakiet(100, "51")), _DZIEN, "rdzen.kapital_niezgodny"),
    (
        "kapital/007",
        _kapital("5000", _pakiet(100, "50", cena="49.99")),
        _DZIEN,
        "rdzen.udzial_ponizej_nominalu",
    ),
    ("kapital/008", _kapital("5000", _pakiet(100, "50", cena="50.01")), _DZIEN, ("5000", "1.00")),
    ("kapital/009 2 głosy", _kapital("5000", _pakiet(100, "50", glosy=2)), _DZIEN, ("5000", "0")),
    ("kapital/009 3 głosy", _kapital("5000", _pakiet(100, "50", glosy=3)), _DZIEN, ("5000", "0")),
    ("kapital/009 4 głosy", _kapital("5000", _pakiet(100, "50", glosy=4)), _DZIEN, "rdzen.za_duzo_glosow"),
    (
        "kapital/010",
        _kapital("7500", _pakiet(1, "5000", glosy=2), _pakiet(1, "2500"), jeden=True),
        _DZIEN,
        "rdzen.glosy_rozna_wartosc",
    ),
    (
        "kapital/011",
        _kapital("7500", _pakiet(50, "100"), _pakiet(50, "50")),
        _DZIEN,
        "rdzen.udzialy_nierowne",
    ),
    ("kapital/012", _kapital("5000", _pakiet(100, "50")), date(2025, 1, 1), ("5000", "0")),
    ("kapital/013", _kapital("5000", _pakiet(100, "50")), date(2023, 12, 4), "przepisy.brak_reguly"),
    (
        "kapital/014",
        _kapital("7500", _pakiet(1, "5000"), _pakiet(1, "2500"), jeden=True),
        _DZIEN,
        ("7500", "0"),
    ),
    ("kapital/015", _kapital("5000", _pakiet(90, "50"), umorzone="500"), _DZIEN, ("4500", "0")),
)


@pytest.mark.parametrize(
    ("opis", "dane", "dzien", "oczekiwany"),
    _KAPITAL_PRZYKLADY,
    ids=[przyklad[0] for przyklad in _KAPITAL_PRZYKLADY],
)
def test_struktura_kapitalu_przyklady(
    opis: str,
    dane: DaneKapitalu,
    dzien: date,
    oczekiwany: tuple[str, str] | str | None,
    przepisy: ZbiorPrzepisow,
) -> None:
    if isinstance(oczekiwany, str):
        with pytest.raises(Odmowa) as blad:
            _struktura(dane, dzien, przepisy)
        assert blad.value.kod == oczekiwany
        return
    obliczenie = _struktura(dane, dzien, przepisy)
    assert oczekiwany is not None
    suma, zapasowy = oczekiwany
    assert _wartosc(obliczenie, "suma_udzialow") == Decimal(suma)
    assert _wartosc(obliczenie, "do_zapasowego") == Decimal(zapasowy)


def test_kapital_011_wskazuje_drugi_pakiet(przepisy: ZbiorPrzepisow) -> None:
    # Pole wskazuje pierwszy pakiet różny od pakietu 0, czyli pakiet 1 w przykładzie.
    with pytest.raises(Odmowa) as blad:
        _struktura(_kapital("7500", _pakiet(50, "100"), _pakiet(50, "50")), _DZIEN, przepisy)
    assert blad.value.pole == "pakiety.1.wartosc_nominalna"


def test_kapital_010_wskazuje_pakiet_z_wieloma_glosami(przepisy: ZbiorPrzepisow) -> None:
    with pytest.raises(Odmowa) as blad:
        _struktura(_kapital("7500", _pakiet(1, "5000", glosy=2), _pakiet(1, "2500"), jeden=True), _DZIEN, przepisy)
    assert blad.value.pole == "pakiety.0.glosow_na_udzial"


def test_jdg_nie_liczy_struktury_udzialow(przepisy: ZbiorPrzepisow) -> None:
    # Wybór ZOO: dla JDG reguła nie liczy, bo udziały dotyczą spółki z o.o.
    with pytest.raises(Odmowa) as blad:
        policz(
            W_STRUKTURA_KAPITALU,
            _kapital("5000", _pakiet(100, "50")),
            cechy=_CECHY_JDG,
            na_dzien=_DZIEN,
            przepisy=przepisy,
        )
    assert blad.value.kod == "rdzen.tylko_spolka_zoo"


_WYPLATY_PRZYKLADY: tuple[tuple[str, TytulWyplatyZUdzialu, str, date, str | None], ...] = (
    # (opis, tytuł, kwota, dzień, oczekiwany kod albo None, gdy przechodzi)
    ("wyplata/001 19999,99", TytulWyplatyZUdzialu.DYWIDENDA, "19999.99", _DZIEN, None),
    ("wyplata/001 20000", TytulWyplatyZUdzialu.DYWIDENDA, "20000", _DZIEN, None),
    ("wyplata/001 20000,01", TytulWyplatyZUdzialu.DYWIDENDA, "20000.01", _DZIEN, "rdzen.wyplata_z_kapitalu"),
    ("wyplata/002 zwrot wkładu", TytulWyplatyZUdzialu.ZWROT_WKLADU, "1000", _DZIEN, "rdzen.zakaz_zwrotu_wkladu"),
    (
        "wyplata/002 odsetki od wkładu",
        TytulWyplatyZUdzialu.ODSETKI_OD_WKLADU,
        "1000",
        _DZIEN,
        "rdzen.zakaz_odsetek_od_udzialu",
    ),
    (
        "wyplata/002 odsetki od udziału",
        TytulWyplatyZUdzialu.ODSETKI_OD_UDZIALU,
        "1000",
        _DZIEN,
        "rdzen.zakaz_odsetek_od_udzialu",
    ),
    ("wyplata/003 zaliczka", TytulWyplatyZUdzialu.ZALICZKA, "1000", _DZIEN, None),
    ("wyplata/003 zwrot dopłat", TytulWyplatyZUdzialu.ZWROT_DOPLAT, "1000", _DZIEN, None),
    ("wyplata/003 za umorzenie", TytulWyplatyZUdzialu.ZA_UMORZENIE, "1000", _DZIEN, None),
    ("wyplata/003 inny tytuł", TytulWyplatyZUdzialu.INNY_Z_UDZIALU, "1000", _DZIEN, None),
    ("wyplata/004 10.05.2025", TytulWyplatyZUdzialu.DYWIDENDA, "1000", date(2025, 5, 10), None),
)


@pytest.mark.parametrize(
    ("opis", "tytul", "kwota", "dzien", "oczekiwany"),
    _WYPLATY_PRZYKLADY,
    ids=[przyklad[0] for przyklad in _WYPLATY_PRZYKLADY],
)
def test_wyplata_wspolnikowi_przyklady(
    opis: str,
    tytul: TytulWyplatyZUdzialu,
    kwota: str,
    dzien: date,
    oczekiwany: str | None,
    przepisy: ZbiorPrzepisow,
) -> None:
    # Aktywa netto 25 000 zł i kapitał 5000 zł jak w wyplata/001.
    dane = DaneWyplaty(
        tytul=tytul,
        kwota=Decimal(kwota),
        aktywa_netto=Decimal("25000"),
        kapital_zakladowy=Decimal("5000"),
    )
    if oczekiwany is not None:
        with pytest.raises(Odmowa) as blad:
            policz(W_WYPLATA_WSPOLNIKOWI, dane, cechy=_CECHY_ZOO, na_dzien=dzien, przepisy=przepisy)
        assert blad.value.kod == oczekiwany
        return
    obliczenie = policz(W_WYPLATA_WSPOLNIKOWI, dane, cechy=_CECHY_ZOO, na_dzien=dzien, przepisy=przepisy)
    assert _wartosc(obliczenie, "po_wyplacie") == Decimal("25000") - Decimal(kwota)


def test_wyplata_po_wyplacie_przy_19999_99_zostaje_5000_01(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneWyplaty(
        tytul=TytulWyplatyZUdzialu.DYWIDENDA,
        kwota=Decimal("19999.99"),
        aktywa_netto=Decimal("25000"),
        kapital_zakladowy=Decimal("5000"),
    )
    obliczenie = policz(W_WYPLATA_WSPOLNIKOWI, dane, cechy=_CECHY_ZOO, na_dzien=_DZIEN, przepisy=przepisy)
    assert _wartosc(obliczenie, "po_wyplacie") == Decimal("5000.01")


def _stan(k: Kontekst, dzien: date, kapital: str) -> int:
    return zapisz_kapital_poczatkowy(k, ZapiszKapitalPoczatkowy(dzien=dzien, kapital=Decimal(kapital))).id


def _stan_bez_kontroli_dnia(k: Kontekst, dzien: date, kapital: str) -> None:
    # Stan z przyszłego dnia zapisuje tylko wpis z KRS, więc test wstawia go wprost, jak zrobi to zapis po dacie.
    baza.wstaw_stan(k.conn, k.zegar.teraz(), dzien, Decimal(kapital))


def _umowa(k: Kontekst, forma: FormaUmowy) -> None:
    oplaty = Decimal("19.00") if forma is FormaUmowy.S24 else None
    zapisz_umowe_spolki(k, ZapiszUmoweSpolki(_UMOWA, forma, Decimal("5000.00"), Decimal("50.00"), oplaty))


def _zmiana(k: Kontekst, rodzaj: str, dzien: date, zmiana_gr: int, nominal_gr: int | None = None) -> None:
    """Wpisuje zmianę kapitału tak, jak zrobi ją zapis udziałów (N10-2-8): z obliczeniem i datą wpisu do KRS."""
    obliczenie = policz(
        W_STRUKTURA_KAPITALU,
        _kapital("5000", _pakiet(100, "50")),
        cechy=_CECHY_ZOO,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    obliczenie_id = zapisz_obliczenie(
        k.conn,
        obliczenie,
        rodzaj=rodzaj,
        okres=Okres(od=date(dzien.year, 1, 1), do=date(dzien.year, 12, 31)),
        teraz=k.zegar.teraz(),
    )
    k.conn.execute(
        "INSERT INTO zmiana_kapitalu (rodzaj, uchwala_id, dzien, zmiana_gr, nominal_umorzony_gr, ogloszono, wpisano,"
        " zdarzenie_id, obliczenie_id, wycofano, powod_wycofania, utworzono)"
        " VALUES (?, NULL, ?, ?, ?, NULL, ?, NULL, ?, NULL, NULL, ?)",
        (rodzaj, dzien.isoformat(), zmiana_gr, nominal_gr, dzien.isoformat(), obliczenie_id, chwila_utc(k.zegar.teraz())),
    )


def test_brak_kapitalu_bez_zapisu(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        kapital_zakladowy(k, _DZIEN)
    assert blad.value.kod == "rdzen.brak_kapitalu"


def test_umowa_daje_kapital_od_swojego_dnia(k: Kontekst) -> None:
    _umowa(k, FormaUmowy.S24)
    with pytest.raises(Odmowa) as przed:
        kapital_zakladowy(k, date(2026, 1, 9))
    assert przed.value.kod == "rdzen.brak_kapitalu"
    assert kapital_zakladowy(k, _UMOWA) == Decimal("5000")


def test_podwyzszenie_liczy_sie_od_dnia_wpisu(k: Kontekst) -> None:
    _umowa(k, FormaUmowy.S24)
    _zmiana(k, "podwyzszenie", date(2027, 4, 20), 1_000_000)
    assert kapital_zakladowy(k, date(2027, 4, 19)) == Decimal("5000")
    assert kapital_zakladowy(k, date(2027, 4, 20)) == Decimal("15000")


def test_stan_pozniejszy_niz_umowa_jest_punktem_wyjscia(k: Kontekst) -> None:
    _umowa(k, FormaUmowy.S24)
    _zmiana(k, "podwyzszenie", date(2027, 4, 20), 1_000_000)
    _stan_bez_kontroli_dnia(k, date(2027, 5, 1), "15000")
    # Zmiana sprzed punktu wyjścia nie dolicza się drugi raz.
    assert kapital_zakladowy(k, date(2027, 5, 1)) == Decimal("15000")


def test_umorzenie_z_czystego_zysku_nie_zmienia_kapitalu(k: Kontekst) -> None:
    _umowa(k, FormaUmowy.S24)
    _zmiana(k, "umorzenie", date(2027, 6, 1), 0, nominal_gr=50_000)
    assert kapital_zakladowy(k, date(2027, 6, 1)) == Decimal("5000")
    assert umorzone_z_zysku(k, date(2027, 6, 1)) == Decimal("500")


def test_zapis_kapitalu_zero_i_grosze_sa_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as zero:
        zapisz_kapital_poczatkowy(k, ZapiszKapitalPoczatkowy(dzien=date(2025, 1, 1), kapital=Decimal("0")))
    assert zero.value.kod == "rdzen.kapital_zero"
    with pytest.raises(Odmowa) as grosze:
        zapisz_kapital_poczatkowy(k, ZapiszKapitalPoczatkowy(dzien=date(2025, 1, 1), kapital=Decimal("4999.999")))
    assert grosze.value.kod == "rdzen.kwota_bledna"


def test_zapis_kapitalu_z_przyszlego_dnia_jest_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        zapisz_kapital_poczatkowy(k, ZapiszKapitalPoczatkowy(dzien=date(2027, 1, 1), kapital=Decimal("5000")))
    assert blad.value.kod == "rdzen.dzien_z_przyszlosci"


def test_wycofany_stan_przestaje_liczyc_kapital(k: Kontekst) -> None:
    wpis_id = _stan(k, date(2025, 1, 1), "5000")
    wycofaj_kapital_poczatkowy(k, WycofajKapitalPoczatkowy(id=wpis_id, powod="pomyłka w KRS"))
    with pytest.raises(Odmowa) as brak:
        kapital_zakladowy(k, _DZIEN)
    assert brak.value.kod == "rdzen.brak_kapitalu"
    with pytest.raises(Odmowa) as ponownie:
        wycofaj_kapital_poczatkowy(k, WycofajKapitalPoczatkowy(id=wpis_id, powod="drugi raz"))
    assert ponownie.value.kod == "rdzen.kapital_poczatkowy_nie_ma"


def test_umowa_s24_jest_wzorcem_notarialna_nie(k: Kontekst) -> None:
    assert umowa_z_wzorca(k) is False
    _umowa(k, FormaUmowy.NOTARIALNA)
    assert umowa_z_wzorca(k) is False


def test_umowa_s24_jest_wzorcem(k: Kontekst) -> None:
    _umowa(k, FormaUmowy.S24)
    assert umowa_z_wzorca(k) is True


def test_sprawdz_wyplate_odmawia_bez_kapitalu(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        sprawdz_wyplate(
            k,
            SprawdzWyplate(
                tytul=TytulWyplatyZUdzialu.DYWIDENDA,
                dzien=_DZIEN,
                kwota=Decimal("1000"),
                aktywa_netto=Decimal("25000"),
            ),
        )
    assert blad.value.kod == "rdzen.brak_kapitalu"


def test_sprawdz_wyplate_liczy_kapital_z_zapisu(k: Kontekst) -> None:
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
    assert _wartosc(obliczenie, "po_wyplacie") == Decimal("5000.01")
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


def _uchwala(k: Kontekst, rodzaj: RodzajUchwaly, *, za: int, przeciw: int, kwota: Decimal | None) -> int:
    uchwala = usluga_uchwaly.zapisz_uchwale(
        k,
        ZapiszUchwale(
            dzien=date(2026, 6, 25),
            rodzaj=rodzaj,
            tryb=TrybUchwaly.ZGROMADZENIE,
            forma=FormaProtokolu.ZWYKLA,
            tresc="Uchwała testowa.",
            bilans=date(2025, 12, 31),
            kwota=kwota,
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


def _podzial(k: Kontekst, *, za: int = 3, przeciw: int = 0) -> int:
    return _uchwala(k, RodzajUchwaly.PODZIAL_ZYSKU, za=za, przeciw=przeciw, kwota=Decimal("1000"))


def test_wymagaj_uchwaly_przyjmuje_podjeta_uchwale(k: Kontekst) -> None:
    uchwala_id = _podzial(k)
    assert wymagaj_uchwaly(k, uchwala_id, RodzajUchwaly.PODZIAL_ZYSKU).id == uchwala_id


def test_wymagaj_uchwaly_odmawia_uchwaly_rodzaju_absolutorium(k: Kontekst) -> None:
    uchwala_id = _uchwala(k, RodzajUchwaly.ABSOLUTORIUM, za=3, przeciw=0, kwota=None)
    with pytest.raises(Odmowa) as blad:
        wymagaj_uchwaly(k, uchwala_id, RodzajUchwaly.PODZIAL_ZYSKU)
    assert blad.value.kod == "rdzen.uchwala_innego_rodzaju"
    assert blad.value.pole == "uchwala_id"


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


def test_wymagaj_uchwaly_odmawia_podzialu_bez_kwoty(k: Kontekst, monkeypatch: pytest.MonkeyPatch) -> None:
    # Zapis podziału bez kwoty odmawia już w regule uchwały, więc brak kwoty wstawiamy tylko w odczycie.
    uchwala_id = _podzial(k)
    prawdziwa = usluga_uchwaly.uchwala
    monkeypatch.setattr(usluga_uchwaly, "uchwala", lambda kontekst, nr: replace(prawdziwa(kontekst, nr), kwota=None))
    with pytest.raises(Odmowa) as blad:
        wymagaj_uchwaly(k, uchwala_id, RodzajUchwaly.PODZIAL_ZYSKU)
    assert blad.value.kod == "rdzen.uchwala_bez_kwoty"
