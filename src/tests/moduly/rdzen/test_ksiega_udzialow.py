"""Księga udziałów: przykłady zbycie/001 do 008, usługa z opisu N10-2-4 i odmowy z opisu.

Wartości oczekiwane są przepisane z przykładów i opisu kroku, a nie liczone funkcjami testowanymi.
Zegar testowy to 1.07.2026 w Warszawie. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza_ksiega_udzialow as baza
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_ksiega_udzialow import (
    CofnijRuch,
    DaneZbycia,
    DodajUdzialowca,
    FormaZbycia,
    ObejmijUdzialy,
    ObjecieUdzialow,
    PokazWspolnikow,
    WycofajUdzialowca,
    ZbyjUdzialy,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, NoweZdarzenie, RodzajZdarzenia
from eliczydlo.moduly.rdzen.reguly_ksiega_udzialow import W_ZBYCIE
from eliczydlo.moduly.rdzen.usluga_ksiega_udzialow import (
    cofnij_ruch,
    dodaj_udzialowca,
    lista_wspolnikow,
    obejmij_udzialy,
    osoba_udzialowca,
    udzialowiec_spolka,
    udzialy_na_dzien,
    wycofaj_udzialowca,
    zbyj_udzialy,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

_CECHY_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
_UMOWA = date(2026, 1, 10)

_BAZA_ZBYCIA = DaneZbycia(
    forma=FormaZbycia.PODPISY_POSWIADCZONE,
    umowa_z_wzorca=False,
    dzien_umowy=date(2027, 3, 10),
    dzien_zawiadomienia=date(2027, 3, 15),
    dowod=True,
    liczba=10,
    posiadane=60,
)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "ksiega.sqlite")
    firma = Firma(
        id="firma-ksiega",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=_CECHY_ZOO),),
    )
    zegar = Zegar(staly=datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA))
    yield replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=firma, zegar=zegar)
    conn.close()


def _regula(dane: DaneZbycia, przepisy: ZbiorPrzepisow) -> Obliczenie:
    return policz(W_ZBYCIE, dane, cechy=_CECHY_ZOO, na_dzien=dane.dzien_umowy, przepisy=przepisy)


def _umowa(k: Kontekst, kapital: str) -> None:
    usluga_zlozenia.zapisz_zdarzenie(
        k,
        NoweZdarzenie(
            RodzajZdarzenia.UMOWA_SPOLKI,
            data=_UMOWA,
            forma=FormaUmowy.NOTARIALNA,
            kapital=Decimal(kapital),
            udzial=Decimal("50"),
        ),
    )


def _wspolnik(k: Kontekst, nazwa: str, *, fizyczna: bool = False) -> int:
    return dodaj_udzialowca(
        k, DodajUdzialowca(nazwa=nazwa, osoba_fizyczna=fizyczna, osoba_id=None, adres="ul. Testowa 1")
    )


def _poz(udzialowiec_id: int, liczba: int, nominal: str = "50") -> ObjecieUdzialow:
    return ObjecieUdzialow(
        udzialowiec_id=udzialowiec_id,
        liczba=liczba,
        wartosc_nominalna=Decimal(nominal),
        cena_objecia=Decimal(nominal),
        glosow_na_udzial=1,
        mnoznik_dywidendy=Decimal("1"),
        uprzywilejowanie_likwidacja=False,
    )


def _zbyj(
    k: Kontekst,
    zbywca: int,
    nabywca: int,
    liczba: int,
    dzien_umowy: date,
    dzien_zawiadomienia: date | None,
    *,
    dowod: bool = True,
    forma: FormaZbycia = FormaZbycia.PODPISY_POSWIADCZONE,
) -> None:
    zbyj_udzialy(
        k,
        ZbyjUdzialy(
            zbywca_id=zbywca,
            nabywca_id=nabywca,
            forma=forma,
            dzien_umowy=dzien_umowy,
            dzien_zawiadomienia=dzien_zawiadomienia,
            dowod=dowod,
            liczba=liczba,
            wartosc_nominalna=Decimal("50"),
            glosow_na_udzial=1,
            mnoznik_dywidendy=Decimal("1"),
            uprzywilejowanie_likwidacja=False,
        ),
    )


def _stan(k: Kontekst, dzien: date) -> dict[int, int]:
    return {stan.udzialowiec_id: stan.liczba for stan in udzialy_na_dzien(k, dzien)}


def _ruchy_zbycia(k: Kontekst) -> tuple[baza.RuchWiersz, ...]:
    return tuple(ruch for ruch in baza.czynne_ruchy(k.conn) if ruch.rodzaj == "zbycie")


# zbycie/001 do 008 z opisu: reguła zbycia, bez usługi.


@pytest.mark.parametrize(
    ("forma", "z_wzorca"),
    [
        (FormaZbycia.PODPISY_POSWIADCZONE, False),
        (FormaZbycia.AKT_NOTARIALNY, False),
        (FormaZbycia.WZORZEC_S24, True),
    ],
)
def test_zbycie_001_i_002_skuteczne_od_zawiadomienia_i_przedawnienie(
    przepisy: ZbiorPrzepisow, forma: FormaZbycia, z_wzorca: bool
) -> None:
    # zbycie/001: umowa 10.03.2027, zawiadomienie z dowodem 15.03.2027, 10 z 60.
    # zbycie/002: akt notarialny; wzorzec S24 w spółce z wzorca.
    dane = replace(_BAZA_ZBYCIA, forma=forma, umowa_z_wzorca=z_wzorca)
    o = _regula(dane, przepisy)
    assert o.ustalenie("skuteczne_wobec_spolki").wartosc is True
    assert o.ustalenie("skuteczne_od").wartosc == date(2027, 3, 15)
    assert o.ustalenie("przedawnienie").wartosc == date(2030, 3, 15)


def test_zbycie_003_zwykla_forma_pisemna_odmawia(przepisy: ZbiorPrzepisow) -> None:
    dane = replace(_BAZA_ZBYCIA, forma=FormaZbycia.ZWYKLA_PISEMNA)
    with pytest.raises(Odmowa) as blad:
        _regula(dane, przepisy)
    assert blad.value.kod == "rdzen.zbycie_zla_forma"


@pytest.mark.parametrize(
    ("dzien_zawiadomienia", "dowod"),
    [(None, True), (date(2027, 3, 15), False)],
)
def test_zbycie_004_i_005_bez_zawiadomienia_z_dowodem_nieskuteczne_bez_dat(
    przepisy: ZbiorPrzepisow, dzien_zawiadomienia: date | None, dowod: bool
) -> None:
    dane = replace(_BAZA_ZBYCIA, dzien_zawiadomienia=dzien_zawiadomienia, dowod=dowod)
    o = _regula(dane, przepisy)
    assert o.ustalenie("skuteczne_wobec_spolki").wartosc is False
    klucze = {ustalenie.klucz for ustalenie in o.ustalenia}
    assert "skuteczne_od" not in klucze
    assert "przedawnienie" not in klucze


@pytest.mark.parametrize(("liczba", "przechodzi"), [(59, True), (60, True), (61, False)])
def test_zbycie_006_liczba_nie_wieksza_niz_posiadane(
    przepisy: ZbiorPrzepisow, liczba: int, przechodzi: bool
) -> None:
    dane = replace(_BAZA_ZBYCIA, liczba=liczba, posiadane=60)
    if przechodzi:
        assert _regula(dane, przepisy).ustalenie("skuteczne_wobec_spolki").wartosc is True
    else:
        with pytest.raises(Odmowa) as blad:
            _regula(dane, przepisy)
        assert blad.value.kod == "rdzen.za_malo_udzialow"


def test_zbycie_007_przedawnienie_w_roku_bez_29_lutego(przepisy: ZbiorPrzepisow) -> None:
    dane = replace(
        _BAZA_ZBYCIA,
        dzien_umowy=date(2024, 2, 29),
        dzien_zawiadomienia=date(2024, 2, 29),
    )
    o = _regula(dane, przepisy)
    assert o.ustalenie("przedawnienie").wartosc == date(2027, 2, 28)


def test_zbycie_008_wzorzec_s24_poza_spolka_z_wzorca_odmawia(przepisy: ZbiorPrzepisow) -> None:
    dane = replace(_BAZA_ZBYCIA, forma=FormaZbycia.WZORZEC_S24, umowa_z_wzorca=False)
    with pytest.raises(Odmowa) as blad:
        _regula(dane, przepisy)
    assert blad.value.kod == "rdzen.wzorzec_niedostepny"


# Usługa z opisu N10-2-4.


def test_objecie_100_po_50_przy_kapitale_5000_przechodzi(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    uwagi = obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 100),)))
    assert uwagi == ()
    assert _stan(k, date(2026, 6, 30)) == {a: 100}


def test_objecie_przy_kapitale_6000_odmawia_bez_wierszy(k: Kontekst) -> None:
    _umowa(k, "6000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    with pytest.raises(Odmowa) as blad:
        obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 100),)))
    assert blad.value.kod == "rdzen.kapital_niezgodny"
    assert baza.czynne_ruchy(k.conn) == ()


def test_objecie_1_06_2020_zapisuje_sie_z_uwaga_bez_obliczenia(k: Kontekst) -> None:
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    uwagi = obejmij_udzialy(k, ObejmijUdzialy(date(2020, 6, 1), False, (_poz(a, 100),)))
    assert uwagi == ("Warunków dla tak dawnego objęcia program nie sprawdził.",)
    ruchy = baza.czynne_ruchy(k.conn)
    assert len(ruchy) == 1
    assert ruchy[0].obliczenie_id is None


def test_objecie_cofniete_zdejmuje_udzialy(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 100),)))
    ruch = baza.czynne_ruchy(k.conn)[0]
    cofnij_ruch(k, CofnijRuch(ruch_id=ruch.id, powod="Pomyłka przy wpisie"))
    assert _stan(k, date(2026, 6, 30)) == {}


def test_zbycie_001_stan_60_40_i_15_03_50_50_oraz_zdarzenie(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    b = _wspolnik(k, "Bogdan Testowy", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 60), _poz(b, 40))))
    _zbyj(k, a, b, 10, date(2027, 3, 10), date(2027, 3, 15))
    assert _stan(k, date(2027, 3, 14)) == {a: 60, b: 40}
    assert _stan(k, date(2027, 3, 15)) == {a: 50, b: 50}
    zdarzenia = usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.ZBYCIE_UDZIALOW)
    assert [zdarzenie.data for zdarzenie in zdarzenia] == [date(2027, 3, 15)]
    ruchy = _ruchy_zbycia(k)
    assert {ruch.zdarzenie_id for ruch in ruchy} == {zdarzenia[0].id}


def test_zbycie_001_cofniete_przywraca_60_40_i_zdarzenie(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    b = _wspolnik(k, "Bogdan Testowy", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 60), _poz(b, 40))))
    _zbyj(k, a, b, 10, date(2027, 3, 10), date(2027, 3, 15))
    cofnij_ruch(k, CofnijRuch(ruch_id=_ruchy_zbycia(k)[0].id, powod="Pomyłka"))
    assert _stan(k, date(2027, 3, 15)) == {a: 60, b: 40}
    assert usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.ZBYCIE_UDZIALOW) == ()


def test_zbycie_004_bez_zawiadomienia_nic_nie_zapisuje(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    b = _wspolnik(k, "Bogdan Testowy", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 60), _poz(b, 40))))
    with pytest.raises(Odmowa) as blad:
        _zbyj(k, a, b, 10, date(2027, 3, 10), None)
    assert blad.value.kod == "rdzen.brak_zawiadomienia_spolki"
    assert len(baza.czynne_ruchy(k.conn)) == 2
    assert usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.ZBYCIE_UDZIALOW) == ()


def test_zbycie_006_61_z_60_odmawia_bez_wierszy(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    b = _wspolnik(k, "Bogdan Testowy", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 60), _poz(b, 40))))
    with pytest.raises(Odmowa) as blad:
        _zbyj(k, a, b, 61, date(2027, 3, 10), date(2027, 3, 15))
    assert blad.value.kod == "rdzen.za_malo_udzialow"
    assert len(baza.czynne_ruchy(k.conn)) == 2


def test_cofniecie_zbycia_gdy_nabywca_zbyl_za_duzo_odmawia(k: Kontekst) -> None:
    # A ma 60, B 40. Po zbyciu 001 B ma 50, więc zbycie 45 z 50 zostaje. Cofnięcie pierwszego zbycia
    # zostawia B z 40 − 45 < 0.
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    b = _wspolnik(k, "Bogdan Testowy", fizyczna=True)
    c = _wspolnik(k, "Cezary Testowy", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 60), _poz(b, 40))))
    _zbyj(k, a, b, 10, date(2027, 3, 10), date(2027, 3, 15))
    _zbyj(k, b, c, 45, date(2027, 4, 1), date(2027, 4, 2))
    pierwsze = next(ruch for ruch in _ruchy_zbycia(k) if ruch.udzialowiec_id == a)
    with pytest.raises(Odmowa) as blad:
        cofnij_ruch(k, CofnijRuch(ruch_id=pierwsze.id, powod="Pomyłka"))
    assert blad.value.kod == "rdzen.ruch_ma_nastepstwa"
    assert _stan(k, date(2027, 4, 2)) == {a: 50, b: 5, c: 45}


def test_zbycie_wszystkich_60_usuwa_wspolnika_z_listy(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    b = _wspolnik(k, "Bogdan Testowy", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 60), _poz(b, 40))))
    _zbyj(k, a, b, 60, date(2027, 3, 10), date(2027, 3, 15))
    lista = lista_wspolnikow(k, PokazWspolnikow(date(2027, 3, 15)))
    assert tuple(wiersz.id for wiersz in lista.wiersze) == (b,)
    assert lista.wiersze[0].liczba == 100


def test_zbycie_sobie_odmawia(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 100),)))
    with pytest.raises(Odmowa) as blad:
        _zbyj(k, a, a, 10, date(2027, 3, 10), date(2027, 3, 15))
    assert blad.value.kod == "rdzen.zbycie_sobie"


def test_udzialy_wlasne_spolki_sa_w_stanie_z_flaga_to_spolka(k: Kontekst) -> None:
    # Spółkę jako wspólnika zakłada się w bazie bez dnia firmy, żeby nie szukać podmiotu w teście.
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 100),)))
    with transakcja(k.conn):
        spolka = baza.wstaw_udzialowca(
            k.conn,
            k.zegar.teraz(),
            nazwa="Przykładowa spółka",
            osoba_fizyczna=False,
            osoba_id=None,
            adres=None,
            to_spolka=True,
        )
    assert udzialowiec_spolka(k) == spolka
    _zbyj(k, a, spolka, 20, date(2027, 2, 1), date(2027, 2, 1))
    stany = {stan.udzialowiec_id: stan for stan in udzialy_na_dzien(k, date(2027, 2, 1))}
    assert stany[spolka].liczba == 20
    assert stany[spolka].to_spolka is True
    assert stany[a].liczba == 80
    assert stany[a].to_spolka is False


def test_osoba_udzialowca_bez_osoby_i_spolka_odmawiaja(k: Kontekst) -> None:
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    b = _wspolnik(k, "Przykładowa firma Sp. z o.o.", fizyczna=False)
    with pytest.raises(Odmowa) as blad_a:
        osoba_udzialowca(k, a)
    assert blad_a.value.kod == "rdzen.udzialowiec_bez_osoby"
    with pytest.raises(Odmowa) as blad_b:
        osoba_udzialowca(k, b)
    assert blad_b.value.kod == "rdzen.udzialowiec_nie_osoba"


def test_wycofanie_wspolnika_z_udzialami_odmawia(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 100),)))
    with pytest.raises(Odmowa) as blad:
        wycofaj_udzialowca(k, WycofajUdzialowca(id=a, powod="Błąd wpisu"))
    assert blad.value.kod == "rdzen.udzialowiec_ma_ruchy"


def test_wycofanie_wspolnika_bez_ruchow_przechodzi(k: Kontekst) -> None:
    d = _wspolnik(k, "Dorota Testowa", fizyczna=True)
    wycofaj_udzialowca(k, WycofajUdzialowca(id=d, powod="Dodany przez pomyłkę"))
    wiersz = baza.udzialowiec(k.conn, d)
    assert wiersz is not None
    assert wiersz.wycofany is True


def test_lista_bez_kapitalu_pokazuje_brak_kapitalu(k: Kontekst) -> None:
    lista = lista_wspolnikow(k, PokazWspolnikow(date(2026, 6, 30)))
    assert lista.kapital is None
    assert lista.wiersze == ()
    assert lista.uwagi == ("Nie ma zapisanego kapitału zakładowego.",)


def test_lista_z_udzialami_zgodnymi_z_kapitalem_bez_uwagi(k: Kontekst) -> None:
    _umowa(k, "5000")
    a = _wspolnik(k, "Anna Testowa", fizyczna=True)
    obejmij_udzialy(k, ObejmijUdzialy(_UMOWA, False, (_poz(a, 100),)))
    lista = lista_wspolnikow(k, PokazWspolnikow(date(2026, 6, 30)))
    assert lista.kapital == Decimal("5000")
    assert lista.uwagi == ()
    assert lista.wiersze[0].liczba == 100
    assert lista.wiersze[0].razem == Decimal("5000")
