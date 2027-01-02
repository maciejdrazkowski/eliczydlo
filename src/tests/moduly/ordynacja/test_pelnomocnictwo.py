"""Pełnomocnictwa: skutek, koniec i wzór. Oczekiwane wartości są z przykładów 5-01 do 5-16 w N11-2-5, nie z kodu."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import usluga_pelnomocnictwo as usluga
from eliczydlo.moduly.ordynacja.dane_pelnomocnictwo import (
    DanePelnomocnictwa,
    DaneZakonczenia,
    DodajPelnomocnictwo,
    PostacPelnomocnictwa,
    RodzajPelnomocnictwa,
    ZakonczPelnomocnictwo,
    Zakonczenie,
)
from eliczydlo.moduly.ordynacja.reguly_pelnomocnictwo import KONIEC, SKUTEK
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, firma_testowa
from tests.atrapy.porty import atrapy_portow

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)


def _d(dzien: str) -> date:
    """Data z przykładów w postaci `dd.mm.rrrr`."""
    dd, mm, rrrr = dzien.split(".")
    return date(int(rrrr), int(mm), int(dd))


def _skutek(
    rodzaj: RodzajPelnomocnictwa,
    postac: PostacPelnomocnictwa,
    wplynelo: str,
    awaria: bool = False,
) -> Obliczenie:
    dane = DanePelnomocnictwa(rodzaj=rodzaj, postac=postac, awaria_systemu=awaria, wplynelo=_d(wplynelo))
    return policz(SKUTEK, dane, cechy=JDG, na_dzien=_d(wplynelo), przepisy=PRZEPISY)


def _koniec(
    oswiadczono: str,
    wplynelo: str,
    zawodowy: bool = True,
    zwolniony: bool = False,
    zakonczenie: Zakonczenie = Zakonczenie.WYPOWIEDZENIE,
    rodzaj: RodzajPelnomocnictwa = RodzajPelnomocnictwa.SZCZEGOLNE,
) -> Obliczenie:
    dane = DaneZakonczenia(
        rodzaj=rodzaj,
        zakonczenie=zakonczenie,
        oswiadczono=_d(oswiadczono),
        wplynelo=_d(wplynelo),
        zawodowy=zawodowy,
        zwolniony=zwolniony,
    )
    return policz(KONIEC, dane, cechy=JDG, na_dzien=_d(wplynelo), przepisy=PRZEPISY)


def _kod(wywolanie: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    return blad.value.kod


def _data(o: Obliczenie, klucz: str) -> date:
    wartosc = o.ustalenie(klucz).wartosc
    assert isinstance(wartosc, date)
    return wartosc


def _kontekst(sciezka: Path, dzis: datetime) -> Kontekst:
    return Kontekst(
        conn=baza_testowa(sciezka),
        zegar=Zegar(dzis),
        przepisy=PRZEPISY,
        firma=firma_testowa(),
        wykonawca=Wykonawca(osoba="Osoba testowa", wejscie=Wejscie.CLI),
        porty=atrapy_portow(),
        config=Path("firma-testowa.toml"),
        katalog_plikow=Path("pliki-firmy-testowej"),
        zrodla_zobowiazan=(),
        zrodla_terminow=(),
        zrodla_spraw=(),
        id_polecenia=ID_POLECENIA_TESTOWY,
        potwierdzony_podglad=None,
    )


def _dodaj(k: Kontekst, rodzaj: RodzajPelnomocnictwa, wplynelo: str, zawodowy: bool = False) -> int:
    p = usluga.dodaj_pelnomocnictwo(
        k,
        DodajPelnomocnictwo(
            rodzaj=rodzaj,
            postac=PostacPelnomocnictwa.ELEKTRONICZNA,
            awaria_systemu=False,
            pelnomocnik="Jan Nowak",
            identyfikator=None,
            zawodowy=zawodowy,
            zakres="Deklaracje i sprawy podatkowe",
            wplynelo=_d(wplynelo),
            do=None,
            numer_crpo=None,
        ),
    )
    return p.id


# 5-01: ogólne elektroniczne od 1.10.2026, wzór z tabeli.
def test_ogolne_elektroniczne_od_1_10_2026_ma_skutek_i_znany_wzor() -> None:
    o = _skutek(RodzajPelnomocnictwa.OGOLNE, PostacPelnomocnictwa.ELEKTRONICZNA, "01.10.2026")
    assert _data(o, "skutek_od") == date(2026, 10, 1)
    assert o.ustalenie("wzor_nieznany").wartosc is False


# 5-02: ogólne na papierze bez awarii odmawia.
def test_ogolne_papierowe_bez_awarii_to_odmowa() -> None:
    kod = _kod(lambda: _skutek(RodzajPelnomocnictwa.OGOLNE, PostacPelnomocnictwa.PAPIEROWA, "01.10.2026"))
    assert kod == "ordynacja.ogolne_tylko_elektronicznie"


# 5-03: ogólne na papierze przy awarii ma skutek od wpływu.
def test_ogolne_papierowe_z_awaria_ma_skutek_od_wplywu() -> None:
    o = _skutek(RodzajPelnomocnictwa.OGOLNE, PostacPelnomocnictwa.PAPIEROWA, "05.10.2026", awaria=True)
    assert _data(o, "skutek_od") == date(2026, 10, 5)


# 5-04: szczególne ustnie do protokołu, wzór z DU/2026/1275.
def test_szczegolne_ustnie_do_protokolu_ma_skutek_i_znany_wzor() -> None:
    o = _skutek(RodzajPelnomocnictwa.SZCZEGOLNE, PostacPelnomocnictwa.USTNIE_DO_PROTOKOLU, "05.10.2026")
    assert _data(o, "skutek_od") == date(2026, 10, 5)
    assert o.ustalenie("wzor_nieznany").wartosc is False


# 5-05: do doręczeń wpłynęło przed 1.10.2026, wzór jeszcze nieznany.
def test_do_doreczen_przed_1_10_2026_ma_nieznany_wzor() -> None:
    o = _skutek(RodzajPelnomocnictwa.DO_DORECZEN, PostacPelnomocnictwa.ELEKTRONICZNA, "30.09.2026")
    assert _data(o, "skutek_od") == date(2026, 9, 30)
    assert o.ustalenie("wzor_nieznany").wartosc is True


# 5-06: do deklaracji skutkuje od wpływu; czynność sprawdza test usługi poniżej.
def test_do_deklaracji_ma_skutek_od_wplywu() -> None:
    o = _skutek(RodzajPelnomocnictwa.DO_DEKLARACJI, PostacPelnomocnictwa.ELEKTRONICZNA, "05.10.2026")
    assert _data(o, "skutek_od") == date(2026, 10, 5)


# 5-07: KSeF nie jest pełnomocnictwem do wpisania, uprawnienia nadaje KSeF.
def test_ksef_to_odmowa() -> None:
    kod = _kod(lambda: _skutek(RodzajPelnomocnictwa.KSEF, PostacPelnomocnictwa.ELEKTRONICZNA, "05.10.2026"))
    assert kod == "ordynacja.uprawnienia_ksef"


# 5-08: doradca wypowiada 1.10.2026, wpływ 2.10: dwa tygodnie, czyli 15.10.2026.
def test_wypowiedzenie_doradcy_dziala_dwa_tygodnie() -> None:
    o = _koniec("01.10.2026", "02.10.2026")
    assert _data(o, "skutek_do") == date(2026, 10, 15)


# 5-09: zwolniony albo pełnomocnik niezawodowy: bez dwóch tygodni, koniec we wpływie.
def test_wypowiedzenie_zwolnionego_albo_niezawodowego_konczy_sie_we_wplywie() -> None:
    assert _data(_koniec("01.10.2026", "02.10.2026", zwolniony=True), "skutek_do") == date(2026, 10, 2)
    assert _data(_koniec("01.10.2026", "02.10.2026", zawodowy=False), "skutek_do") == date(2026, 10, 2)


# 5-10: późniejsza z dat wygrywa: 14.10 daje 15.10, 15.10 daje 15.10, 16.10 daje 16.10.
@pytest.mark.parametrize(
    ("wplynelo", "oczekiwany"),
    [("14.10.2026", date(2026, 10, 15)), ("15.10.2026", date(2026, 10, 15)), ("16.10.2026", date(2026, 10, 16))],
)
def test_wypowiedzenie_pozna_wplyw_wygrywa_z_dwoma_tygodniami(wplynelo: str, oczekiwany: date) -> None:
    assert _data(_koniec("01.10.2026", wplynelo), "skutek_do") == oczekiwany


# 5-12: najstarszy dzień reguły 21.04.2026, ogólne elektroniczne: wzór jeszcze nieznany.
def test_najstarszy_dzien_reguly_ma_skutek_i_nieznany_wzor() -> None:
    o = _skutek(RodzajPelnomocnictwa.OGOLNE, PostacPelnomocnictwa.ELEKTRONICZNA, "21.04.2026")
    assert _data(o, "skutek_od") == date(2026, 4, 21)
    assert o.ustalenie("wzor_nieznany").wartosc is True


# 5-13: odwołanie przez mocodawcę: koniec we wpływie, bez dwóch tygodni.
def test_odwolanie_konczy_sie_we_wplywie_bez_dwoch_tygodni() -> None:
    o = _koniec("01.10.2026", "02.10.2026", zakonczenie=Zakonczenie.ODWOLANIE, zawodowy=True)
    assert _data(o, "skutek_do") == date(2026, 10, 2)


# 5-14: do doręczeń od 1.10.2026, wzór z DU/2026/1275.
def test_do_doreczen_od_1_10_2026_ma_znany_wzor() -> None:
    o = _skutek(RodzajPelnomocnictwa.DO_DORECZEN, PostacPelnomocnictwa.ELEKTRONICZNA, "01.10.2026")
    assert _data(o, "skutek_od") == date(2026, 10, 1)
    assert o.ustalenie("wzor_nieznany").wartosc is False


# 5-06 (usługa), 5-11, 5-13 i 5-15: czynność do deklaracji liczy się w bazie, bo zależy od dnia i końca.
def test_do_deklaracji_liczy_sie_od_dnia_wplywu(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 5, 12, tzinfo=UTC))
    _dodaj(k, RodzajPelnomocnictwa.DO_DEKLARACJI, "05.10.2026")
    assert usluga.pelnomocnictwo_do_deklaracji(k, _d("04.10.2026")) is False
    assert usluga.pelnomocnictwo_do_deklaracji(k, _d("05.10.2026")) is True


def test_ogolne_nie_wystarcza_do_podpisywania_deklaracji(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 5, 12, tzinfo=UTC))
    _dodaj(k, RodzajPelnomocnictwa.OGOLNE, "01.10.2026")
    assert usluga.pelnomocnictwo_do_deklaracji(k, _d("05.10.2026")) is False


def test_odwolanie_do_deklaracji_konczy_czynnosc_we_wplywie(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 5, 12, tzinfo=UTC))
    id_ = _dodaj(k, RodzajPelnomocnictwa.DO_DEKLARACJI, "01.09.2026")
    usluga.zakoncz_pelnomocnictwo(
        k,
        ZakonczPelnomocnictwo(
            id=id_,
            zakonczenie=Zakonczenie.ODWOLANIE,
            oswiadczono=_d("01.10.2026"),
            wplynelo=_d("02.10.2026"),
            zwolniony=False,
        ),
    )
    assert usluga.pelnomocnictwo_do_deklaracji(k, _d("02.10.2026")) is True
    assert usluga.pelnomocnictwo_do_deklaracji(k, _d("03.10.2026")) is False


# 5-16: drugie zakończenie tego samego wpisu to odmowa.
def test_drugie_zakonczenie_to_odmowa(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "a.sqlite", datetime(2026, 10, 5, 12, tzinfo=UTC))
    id_ = _dodaj(k, RodzajPelnomocnictwa.SZCZEGOLNE, "01.09.2026")
    zakoncz = ZakonczPelnomocnictwo(
        id=id_,
        zakonczenie=Zakonczenie.ODWOLANIE,
        oswiadczono=_d("01.10.2026"),
        wplynelo=_d("02.10.2026"),
        zwolniony=False,
    )
    usluga.zakoncz_pelnomocnictwo(k, zakoncz)
    assert _kod(lambda: usluga.zakoncz_pelnomocnictwo(k, zakoncz)) == "ordynacja.pelnomocnictwo_zakonczone"
