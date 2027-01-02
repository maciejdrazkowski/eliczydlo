"""Pisma automatyczne w e-US, wpłaty i korekty bez odsetek, żądanie JPK i monitoring. Oczekiwane wartości są z przykładów 9-01 do 9-18 w N11-2-9, nie z kodu."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from eliczydlo.moduly.ordynacja import usluga_e_us as usluga
from eliczydlo.moduly.ordynacja.dane_e_us import (
    DaneKorektyOrganu,
    DanePismaAutomatycznego,
    DaneWplatyPoAkceptacji,
    DaneZadaniaJpk,
    DokumentZadany,
    PotwierdzMonitoring,
    PytanieBezOdsetek,
)
from eliczydlo.moduly.ordynacja.dane_odsetki import OkresBezOdsetek, PowodBezOdsetek
from eliczydlo.moduly.ordynacja.reguly_e_us import (
    KOREKTA_ORGANU,
    PISMO_AUTOMATYCZNE,
    WPLATA_PO_AKCEPTACJI,
    ZADANIE_JPK,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import ID_POLECENIA_TESTOWY, baza_testowa, firma_testowa
from tests.atrapy.porty import atrapy_portow

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
IDENTYFIKATOR = "monitoring:PUBL-TESTOWA-1:2027"


def _d(dzien: str) -> date:
    """Data z przykładów w postaci `dd.mm.rrrr`."""
    dd, mm, rrrr = dzien.split(".")
    return date(int(rrrr), int(mm), int(dd))


def _wartosc(o: Obliczenie, klucz: str) -> date | bool | str:
    return o.ustalenie(klucz).wartosc


def _data(o: Obliczenie, klucz: str) -> date:
    wartosc = _wartosc(o, klucz)
    assert isinstance(wartosc, date)
    return wartosc


def _flaga(o: Obliczenie, klucz: str) -> bool:
    wartosc = _wartosc(o, klucz)
    assert isinstance(wartosc, bool)
    return wartosc


def _brak(o: Obliczenie, klucz: str) -> bool:
    return all(ustalenie.klucz != klucz for ustalenie in o.ustalenia)


def _kod(wywolanie: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    return blad.value.kod


def _pismo(
    termin: date,
    *,
    pelne: bool = True,
    zatwierdzono: date | None = None,
    odrzucono: bool = False,
    inaczej: bool = False,
) -> Obliczenie:
    dane = DanePismaAutomatycznego(
        termin_zlozenia=termin,
        pelne_dane=pelne,
        zatwierdzono=zatwierdzono,
        odrzucono=odrzucono,
        zlozono_inaczej=inaczej,
    )
    return policz(PISMO_AUTOMATYCZNE, dane, cechy=JDG, na_dzien=termin, przepisy=PRZEPISY)


def _wplata_dane(
    termin: date, informacja: date | None, zaplacono: date | None, *, automatycznie: bool = True,
) -> DaneWplatyPoAkceptacji:
    return DaneWplatyPoAkceptacji(
        termin_platnosci=termin, zaakceptowane_automatycznie=automatycznie,
        doreczono_informacje=informacja, zaplacono=zaplacono,
    )


def _korekta_dane(
    termin: date, doreczono: date | None, wlasna: date | None, *, poprawia: bool = True,
) -> DaneKorektyOrganu:
    return DaneKorektyOrganu(
        termin_platnosci=termin, doreczono_korekte=doreczono, wlasna_korekta=wlasna,
        korekta_poprawia_blad_organu=poprawia,
    )


def _wplata(termin: date, informacja: date | None, zaplacono: date | None) -> Obliczenie:
    return policz(
        WPLATA_PO_AKCEPTACJI, _wplata_dane(termin, informacja, zaplacono), cechy=JDG, na_dzien=termin,
        przepisy=PRZEPISY,
    )


def _korekta(termin: date, doreczono: date | None, wlasna: date | None) -> Obliczenie:
    return policz(
        KOREKTA_ORGANU, _korekta_dane(termin, doreczono, wlasna), cechy=JDG, na_dzien=termin, przepisy=PRZEPISY,
    )


def _kontekst(sciezka: Path, dzis: datetime) -> Kontekst:
    """Kontekst z bazą w katalogu testu i zegarem ustawionym na `dzis`."""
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


# --- Pisma automatyczne (przykłady 9-01 do 9-04) ---


def test_przyklad_9_01_pelne_dane_zloz_w_dniu_terminu() -> None:
    o = _pismo(_d("30.04.2027"))
    assert _data(o, "zlozone_dnia") == _d("30.04.2027")
    assert _flaga(o, "zaakceptowane") is True


def test_przyklad_9_02_zatwierdzenie_daje_dzien_zatwierdzenia() -> None:
    o = _pismo(_d("30.04.2027"), zatwierdzono=_d("10.03.2027"))
    assert _data(o, "zlozone_dnia") == _d("10.03.2027")


@pytest.mark.parametrize(
    "kwargs",
    [{"pelne": False}, {"inaczej": True}],
    ids=["dane_niepelne", "zlozone_inaczej"],
)
def test_przyklad_9_03_niepelne_albo_inaczej_nie_sa_zaakceptowane(kwargs: dict[str, bool]) -> None:
    o = _pismo(_d("30.04.2027"), **kwargs)
    assert _flaga(o, "zaakceptowane") is False


def test_przyklad_9_03_samo_odrzucenie_nie_wstrzymuje_akceptacji() -> None:
    o = _pismo(_d("30.04.2027"), odrzucono=True)
    assert _data(o, "zlozone_dnia") == _d("30.04.2027")
    assert _flaga(o, "zaakceptowane") is True
    assert _wartosc(o, "uwaga") == "Odrzucenie bez złożenia pisma w inny sposób nie wstrzymuje akceptacji."


def test_pismo_termin_na_dzien_wolny_przechodzi_na_nastepny_roboczy() -> None:
    # 1.01.2027 to piątek i dzień wolny, 2-3.01 to weekend, więc termin kończy się w poniedziałek 4.01.2027 (art. 12 § 5 Ordynacji).
    o = _pismo(_d("1.01.2027"))
    assert _data(o, "zlozone_dnia") == _d("4.01.2027")
    assert _flaga(o, "zaakceptowane") is True


def test_przyklad_9_03_bez_pelnych_danych_uwaga_zloz_samodzielnie() -> None:
    o = _pismo(_d("30.04.2027"), pelne=False)
    assert _wartosc(o, "uwaga") == "Złóż to pismo samodzielnie."


def test_przyklad_9_04_przed_1_stycznia_2027_brak_reguly_a_od_niego_dziala() -> None:
    assert _kod(lambda: _pismo(_d("31.12.2026"))) == "przepisy.brak_reguly"
    assert _flaga(_pismo(_d("1.01.2027")), "zaakceptowane") is True


# --- Wpłaty po akceptacji (przykłady 9-05 do 9-07) ---


@pytest.mark.parametrize(
    ("zaplacono", "bez_odsetek"),
    [(_d("23.05.2027"), True), (_d("24.05.2027"), True), (_d("25.05.2027"), False)],
    ids=["23.05", "24.05", "25.05"],
)
def test_przyklad_9_05_zaplata_do_7_dni_po_informacji_jest_bez_odsetek(zaplacono: date, bez_odsetek: bool) -> None:
    o = _wplata(_d("30.04.2027"), _d("17.05.2027"), zaplacono)
    # Miesiąc po 30.04 to 30.05.2027 (niedziela), więc art. 12 § 5 Ordynacji przesuwa informację na 31.05.2027.
    assert _data(o, "informacja_do") == _d("31.05.2027")
    assert _data(o, "zaplac_do") == _d("24.05.2027")
    assert _flaga(o, "bez_odsetek") is bez_odsetek


def test_termin_platnosci_na_sobote_przechodzi_na_poniedzialek() -> None:
    # 8.05.2027 to sobota, więc termin płatności kończy się w poniedziałek 10.05.2027 (art. 12 § 5 Ordynacji).
    # Zapłata 11.05 jest po terminie, więc okres bez odsetek zaczyna się 11.05, a nie w niedzielę 9.05.
    o = _wplata(_d("8.05.2027"), None, _d("11.05.2027"))
    assert _data(o, "termin_platnosci") == _d("10.05.2027")
    assert _data(o, "bez_odsetek_od") == _d("11.05.2027")
    assert _data(o, "bez_odsetek_do") == _d("11.05.2027")


def test_przyklad_9_06_zaplac_do_przesuwa_sie_z_dnia_wolnego() -> None:
    # Informacja 20.05.2027, siedem dni to 27.05 (Boże Ciało), więc termin przechodzi na 28.05.
    o = _wplata(_d("30.04.2027"), _d("20.05.2027"), None)
    assert _data(o, "zaplac_do") == _d("28.05.2027")


def test_przyklad_9_07_bez_doreczenia_i_zaplaty_jest_tylko_informacja() -> None:
    o = _wplata(_d("30.04.2027"), None, None)
    assert _data(o, "informacja_do") == _d("31.05.2027")
    assert ("DU/1997/926", "art. 12 § 5") in {(p.eli, p.jednostka) for p in o.ustalenie("informacja_do").przepisy}
    assert _brak(o, "zaplac_do")
    assert _flaga(o, "bez_odsetek") is False


# --- Korekta organu (przykłady 9-08 do 9-10, 9-18) ---


def test_przyklad_9_08_korekta_organu_daje_okres_do_konca_sprzeciwu() -> None:
    o = _korekta(_d("30.04.2027"), _d("10.05.2027"), None)
    assert _data(o, "sprzeciw") == _d("24.05.2027")
    assert _data(o, "bez_odsetek_od") == _d("1.05.2027")
    assert _data(o, "bez_odsetek_do") == _d("24.05.2027")


def test_termin_platnosci_na_sobote_przesuwa_poczatek_okresu_korekty() -> None:
    # Termin 8.05.2027 (sobota) przechodzi na 10.05.2027, więc okres bez odsetek zaczyna się 11.05, a nie 9.05.
    o = _korekta(_d("8.05.2027"), _d("20.05.2027"), None)
    assert _data(o, "sprzeciw") == _d("3.06.2027")
    assert _data(o, "bez_odsetek_od") == _d("11.05.2027")
    assert _data(o, "bez_odsetek_do") == _d("3.06.2027")


def test_przyklad_9_09_sama_wlasna_korekta_konczy_okres_w_dniu_korekty() -> None:
    o = _korekta(_d("30.04.2027"), None, _d("12.05.2027"))
    assert _data(o, "bez_odsetek_od") == _d("1.05.2027")
    assert _data(o, "bez_odsetek_do") == _d("12.05.2027")


def test_przyklad_9_10_bez_obu_dat_odmowa_brak_doreczenia_korekty() -> None:
    with pytest.raises(Odmowa) as blad:
        _korekta(_d("30.04.2027"), None, None)
    assert blad.value.kod == "ordynacja.brak_doreczenia_korekty"
    assert blad.value.pole == "doreczono_korekte"
    assert blad.value.komunikat == "Podaj dzień doręczenia informacji o korekcie albo dzień własnej korekty."
    assert blad.value.co_dalej == "Dzień jest w poświadczeniu doręczenia."


@pytest.mark.parametrize(
    ("wlasna", "do"),
    [(_d("9.05.2027"), _d("9.05.2027")), (_d("10.05.2027"), _d("24.05.2027"))],
    ids=["przed_doreczeniem", "w_dniu_doreczenia"],
)
def test_przyklad_9_18_wlasna_korekta_liczy_sie_tylko_przed_doreczeniem(wlasna: date, do: date) -> None:
    o = _korekta(_d("30.04.2027"), _d("10.05.2027"), wlasna)
    assert _data(o, "bez_odsetek_do") == do


# --- Żądanie JPK (przykłady 9-11 i 9-12) ---


@pytest.mark.parametrize(
    ("dokument", "prowadzone", "oczekiwane"),
    [
        (DokumentZadany.KSIEGA, True, True),
        (DokumentZadany.FAKTURA_KSEF, True, False),
        (DokumentZadany.FAKTURA_POZA_KSEF, True, True),
        (DokumentZadany.DOKUMENT_MAGAZYNOWY, True, True),
        (DokumentZadany.KSIEGA, False, False),
    ],
    ids=["ksiega", "faktura_ksef", "faktura_poza_ksef", "dokument_magazynowy", "ksiega_na_papierze"],
)
def test_przyklad_9_11_i_9_12_zadanie_jpk_tylko_dla_dokumentow_z_programu(
    dokument: DokumentZadany, prowadzone: bool, oczekiwane: bool
) -> None:
    dane = DaneZadaniaJpk(dzien=_d("20.05.2027"), dokument=dokument, prowadzone_programem=prowadzone)
    o = policz(ZADANIE_JPK, dane, cechy=JDG, na_dzien=dane.dzien, przepisy=PRZEPISY)
    assert _flaga(o, "moze_zadac") is oczekiwane


# --- Usługa: okresy bez odsetek (przykłady 9-13 do 9-16) ---


def test_przyklad_9_13_korekta_organu_daje_okres_korekty(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "baza.sqlite", datetime(2027, 5, 24, 12, tzinfo=UTC))
    korekta = _korekta_dane(_d("30.04.2027"), _d("10.05.2027"), None)
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=korekta, wplata=None)) == OkresBezOdsetek(
        Okres(_d("1.05.2027"), _d("24.05.2027")), PowodBezOdsetek.KOREKTA_ORGANU
    )


def test_przyklad_9_14_wplata_po_akceptacji_daje_okres_do_zaplaty(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "baza.sqlite", datetime(2027, 5, 25, 12, tzinfo=UTC))
    wplata_do_24 = _wplata_dane(_d("30.04.2027"), _d("17.05.2027"), _d("24.05.2027"))
    wplata_do_25 = _wplata_dane(_d("30.04.2027"), _d("17.05.2027"), _d("25.05.2027"))
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=None, wplata=wplata_do_24)) == OkresBezOdsetek(
        Okres(_d("1.05.2027"), _d("24.05.2027")), PowodBezOdsetek.WPLATA_PO_AKCEPTACJI
    )
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=None, wplata=wplata_do_25)) is None


@pytest.mark.parametrize(
    ("dzien", "podstawa"),
    [(_d("31.01.2026"), "art. 193a § 1a"), (_d("1.02.2026"), "art. 193a § 1a pkt 1")],
    ids=["przed_1_lutego_2026", "od_1_lutego_2026"],
)
def test_zadanie_jpk_podaje_jednostke_wylaczenia_z_dnia(dzien: date, podstawa: str) -> None:
    dane = DaneZadaniaJpk(dzien=dzien, dokument=DokumentZadany.FAKTURA_KSEF, prowadzone_programem=True)
    o = policz(ZADANIE_JPK, dane, cechy=JDG, na_dzien=dzien, przepisy=PRZEPISY)
    assert _flaga(o, "moze_zadac") is False
    assert ("DU/1997/926", podstawa) in {(p.eli, p.jednostka) for p in o.ustalenie("moze_zadac").przepisy}


def test_przyklad_9_15_wplata_w_terminie_platnosci_nie_ma_okresu(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "baza.sqlite", datetime(2027, 5, 1, 12, tzinfo=UTC))
    wplata = _wplata_dane(_d("30.04.2027"), None, _d("30.04.2027"))
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=None, wplata=wplata)) is None


def test_przyklad_9_16_korekta_i_wplata_naraz_to_odmowa_jedno_zdarzenie(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "baza.sqlite", datetime(2027, 5, 25, 12, tzinfo=UTC))
    korekta = _korekta_dane(_d("30.04.2027"), _d("10.05.2027"), None)
    wplata = _wplata_dane(_d("30.04.2027"), None, _d("24.05.2027"))
    with pytest.raises(Odmowa) as blad:
        usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=korekta, wplata=wplata))
    assert blad.value.kod == "ordynacja.jedno_zdarzenie"
    assert blad.value.pole == "korekta"
    assert blad.value.komunikat == "Podaj korektę albo wpłatę, nie oba zdarzenia naraz."


def test_przyklad_9_18_usluga_bierze_wlasna_korekte_przed_doreczeniem(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "baza.sqlite", datetime(2027, 5, 25, 12, tzinfo=UTC))
    korekta = _korekta_dane(_d("30.04.2027"), _d("10.05.2027"), _d("9.05.2027"))
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=korekta, wplata=None)) == OkresBezOdsetek(
        Okres(_d("1.05.2027"), _d("9.05.2027")), PowodBezOdsetek.KOREKTA_ORGANU
    )


# Przykład z recenzji r020 W3: podatnik sam zatwierdził pismo, więc art. 35cc ust. 1 i 3 nie dotyczą go.
# Termin 30.04.2027, zapłata 15.06.2027: okres bez odsetek nie powstaje.
def test_wplata_po_zatwierdzeniu_przez_podatnika_nie_ma_okresu_bez_odsetek(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "zatw.sqlite", datetime(2027, 6, 16, 12, tzinfo=UTC))
    wplata = _wplata_dane(_d("30.04.2027"), None, _d("15.06.2027"), automatycznie=False)
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=None, wplata=wplata)) is None


# Przykład z recenzji r020 W4: własna korekta pominiętego przychodu podatnika (16.08.2027) nie poprawia błędu urzędu,
# więc nie zwalnia z odsetek. Ten sam wpis z poprawia=True daje okres do dnia korekty.
def test_wlasna_korekta_bez_bledu_urzedu_nie_daje_okresu(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "wlasna.sqlite", datetime(2027, 8, 17, 12, tzinfo=UTC))
    bez_bledu = _korekta_dane(_d("30.04.2027"), None, _d("16.08.2027"), poprawia=False)
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=bez_bledu, wplata=None)) is None
    z_bledem = _korekta_dane(_d("30.04.2027"), None, _d("16.08.2027"), poprawia=True)
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=z_bledem, wplata=None)) == OkresBezOdsetek(
        Okres(_d("1.05.2027"), _d("16.08.2027")), PowodBezOdsetek.KOREKTA_ORGANU
    )


# Korekta organu doręczona 10.05.2027 daje okres do końca sprzeciwu, nawet gdy własna korekta bez błędu urzędu jest wcześniej.
def test_korekta_organu_przy_wlasnej_bez_bledu_urzedu_liczy_sie_sprzeciw(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "sprzeciw.sqlite", datetime(2027, 5, 25, 12, tzinfo=UTC))
    korekta = _korekta_dane(_d("30.04.2027"), _d("10.05.2027"), _d("9.05.2027"), poprawia=False)
    assert usluga.okres_bez_odsetek(k, PytanieBezOdsetek(korekta=korekta, wplata=None)) == OkresBezOdsetek(
        Okres(_d("1.05.2027"), _d("24.05.2027")), PowodBezOdsetek.KOREKTA_ORGANU
    )


# --- Potwierdzenia monitoringu (przykład 9-17) ---


def test_przyklad_9_17_dwa_potwierdzenia_tej_samej_publikacji_daja_jeden_wpis(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "baza.sqlite", datetime(2027, 6, 1, 12, tzinfo=UTC))
    pierwsze = usluga.potwierdz_monitoring(k, PotwierdzMonitoring(identyfikator=IDENTYFIKATOR, rok=2027))
    drugie = usluga.potwierdz_monitoring(k, PotwierdzMonitoring(identyfikator=IDENTYFIKATOR, rok=2027))
    assert drugie.id == pierwsze.id
    assert usluga.potwierdzone(k, 2027) == (IDENTYFIKATOR,)


def test_potwierdzenie_innego_roku_nie_wchodzi_do_potwierdzonych(tmp_path: Path) -> None:
    k = _kontekst(tmp_path / "baza.sqlite", datetime(2027, 6, 1, 12, tzinfo=UTC))
    usluga.potwierdz_monitoring(k, PotwierdzMonitoring(identyfikator=IDENTYFIKATOR, rok=2027))
    assert usluga.potwierdzone(k, 2028) == ()
