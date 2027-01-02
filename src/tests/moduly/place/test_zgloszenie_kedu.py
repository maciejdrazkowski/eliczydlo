from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.moduly.place import operacje_kedu_zgloszenia, reguly
from eliczydlo.moduly.place.dane_kedu_zgloszenia import (
    AdresZgloszenia,
    DaneZgloszeniaKedu,
    Inicjatywa,
    OsobaZgloszenia,
    PrzyczynaWyrejestrowania,
    RodzajZgloszenia,
    UstanieStosunkuPracy,
    ZakresUbezpieczen,
)
from eliczydlo.moduly.place.usluga_zgloszenia import PRZESTRZEN_NAZW, _pesel_zgodny, buduj_zgloszenie
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ADRES = AdresZgloszenia(
    kod_pocztowy="00001",
    miejscowosc="Testowo",
    gmina=None,
    ulica="Fikcyjna",
    numer_domu="1",
    numer_lokalu=None,
    telefon=None,
)
OSOBA = OsobaZgloszenia(
    pesel="80010212345",
    nazwisko="Testowa",
    imie="Anna",
    data_urodzenia=date(1980, 1, 2),
    nazwisko_rodowe="Testowa",
    obywatelstwo="polskie",
    plec="K",
    kod_zawodu="251201",
    kod_nfz="103",
    zameldowanie=ADRES,
    zamieszkanie=None,
    korespondencja=None,
)
ZAKRES_SPOLECZNY = ZakresUbezpieczen(
    emerytalne=True,
    rentowe=True,
    chorobowe=True,
    wypadkowe=False,
    zdrowotne=True,
    dobrowolne_chorobowe_od=None,
)
ZAKRES_ZDROWOTNY = ZakresUbezpieczen(
    emerytalne=False,
    rentowe=False,
    chorobowe=False,
    wypadkowe=False,
    zdrowotne=True,
    dobrowolne_chorobowe_od=None,
)
ZDARZENIE = date(2026, 6, 30)


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    polaczenie = baza_testowa(tmp_path / "zgloszenie_kedu.sqlite")
    yield replace(kontekst_testowy(polaczenie), przepisy=przepisy)
    polaczenie.close()


def _dane(**zmiany: object) -> DaneZgloszeniaKedu:
    bazowe = DaneZgloszeniaKedu(
        rodzaj=RodzajZgloszenia.ZUA,
        nip_platnika="1234567890",
        osoba=OSOBA,
        kod_tytulu="011000",
        zdarzenie=ZDARZENIE,
        zakres=ZAKRES_SPOLECZNY,
        przyczyna=None,
        ustanie=None,
    )
    return replace(bazowe, **zmiany)


def _ustanie(**zmiany: object) -> UstanieStosunkuPracy:
    bazowe = UstanieStosunkuPracy(
        ostatni_dzien=ZDARZENIE,
        kod_trybu="22R",
        kod_podstawy="400",
        podstawa_opis=None,
        inicjatywa=Inicjatywa.PRACODAWCA,
    )
    return replace(bazowe, **zmiany)


def _zwua(**zmiany: object) -> DaneZgloszeniaKedu:
    return _dane(
        rodzaj=RodzajZgloszenia.ZWUA,
        zakres=None,
        przyczyna=PrzyczynaWyrejestrowania.USTANIE_TYTULU,
        ustanie=_ustanie(),
        **zmiany,
    )


def _korzen(plik: bytes) -> etree._Element:
    return etree.fromstring(plik)


def _tekst(korzen: etree._Element, *sciezka: str) -> str | None:
    # Ścieżka podana bez przestrzeni nazw, np. ("ZUSZUA", "V", "p1", "p1").
    wezel = korzen.find("/".join(f"{{{PRZESTRZEN_NAZW}}}{czesc}" for czesc in sciezka))
    return None if wezel is None else wezel.text


def _odmowa(kod: str, wywolanie: Callable[[], object]) -> None:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    assert blad.value.kod == kod


# W2-003: plik do importu, art. 36 ust. 9. Program buduje plik i go nie wysyła.
def test_zua_plik_do_importu_przechodzi_walidacje_xsd(k: Kontekst) -> None:
    plik = buduj_zgloszenie(k, _dane())
    korzen = _korzen(plik)
    assert korzen.tag == f"{{{PRZESTRZEN_NAZW}}}KEDU"
    assert korzen.get("wersja_schematu") == "1"
    assert korzen.find(f"{{{PRZESTRZEN_NAZW}}}ZUSZUA").get("id_dokumentu") == "1"
    assert _tekst(korzen, "ZUSZUA", "I", "p1") == "true"


def test_zza_bez_skladek_spolecznych_przechodzi_walidacje_xsd(k: Kontekst) -> None:
    plik = buduj_zgloszenie(k, _dane(rodzaj=RodzajZgloszenia.ZZA, zakres=ZAKRES_ZDROWOTNY))
    korzen = _korzen(plik)
    assert korzen.find(f"{{{PRZESTRZEN_NAZW}}}ZUSZZA") is not None
    assert _tekst(korzen, "ZUSZZA", "VI", "p2") == "103"


# W2-004: zakres danych i sześciocyfrowy kod tytułu.
def test_zakres_i_kod_tytulu_ida_do_pliku_zua(k: Kontekst) -> None:
    korzen = _korzen(buduj_zgloszenie(k, _dane()))
    assert _tekst(korzen, "ZUSZUA", "V", "p1", "p1") == "0110"
    assert _tekst(korzen, "ZUSZUA", "V", "p1", "p2") == "0"
    assert _tekst(korzen, "ZUSZUA", "V", "p1", "p3") == "0"
    assert _tekst(korzen, "ZUSZUA", "VI", "p2") == "true"
    assert _tekst(korzen, "ZUSZUA", "VI", "p3") == "true"
    assert _tekst(korzen, "ZUSZUA", "VI", "p4") == "true"
    # Wypadkowe są wyłączone, więc element nie powstaje.
    assert _tekst(korzen, "ZUSZUA", "VI", "p5") is None
    assert _tekst(korzen, "ZUSZUA", "VII", "p2") == "103"


def test_zua_bez_skladek_spolecznych_to_odmowa(k: Kontekst) -> None:
    _odmowa("place.zgloszenie_zua_bez_spolecznych", lambda: buduj_zgloszenie(k, _dane(zakres=ZAKRES_ZDROWOTNY)))


def test_zza_ze_skladkami_spolecznymi_to_odmowa(k: Kontekst) -> None:
    _odmowa(
        "place.zgloszenie_zza_ze_spolecznymi",
        lambda: buduj_zgloszenie(k, _dane(rodzaj=RodzajZgloszenia.ZZA, zakres=ZAKRES_SPOLECZNY)),
    )


# W2-011: ZUA, ZZA i ZWUA. ZWUA przy wygaśnięciu umowy to odmowa.
def test_zwua_pracownika_z_ustaniem_ma_blok_v(k: Kontekst) -> None:
    korzen = _korzen(buduj_zgloszenie(k, _zwua()))
    assert _tekst(korzen, "ZUSZWUA", "IV", "p2") == "01072026"
    assert _tekst(korzen, "ZUSZWUA", "IV", "p3") == "100"
    assert _tekst(korzen, "ZUSZWUA", "V", "p1") == "30062026"
    assert _tekst(korzen, "ZUSZWUA", "V", "p2") == "22R"
    assert _tekst(korzen, "ZUSZWUA", "V", "p3") == "400"
    assert _tekst(korzen, "ZUSZWUA", "V", "p5") == "2"
    assert _tekst(korzen, "ZUSZWUA", "V", "p4") is None


def test_zwua_przy_podstawie_550_wymaga_opisu(k: Kontekst) -> None:
    dane = _zwua(ustanie=_ustanie(kod_podstawy="550", podstawa_opis=None))
    _odmowa("place.zgloszenie_brak_opisu_podstawy", lambda: buduj_zgloszenie(k, dane))


def test_zwua_przy_podstawie_550_z_opisem_zapisuje_p4(k: Kontekst) -> None:
    opis = "art. 10 ustawy o przykładzie"
    korzen = _korzen(buduj_zgloszenie(k, _zwua(ustanie=_ustanie(kod_podstawy="550", podstawa_opis=opis))))
    assert _tekst(korzen, "ZUSZWUA", "V", "p4") == opis


def test_zwua_wygasniecia_to_odmowa_z_odeslaniem_do_ezus(k: Kontekst) -> None:
    dane = _zwua(ustanie=_ustanie(kod_trybu="47W"))
    _odmowa("place.zwua_wygasniecie_nieobslugiwane", lambda: buduj_zgloszenie(k, dane))


def test_zwua_bez_przyczyny_to_odmowa(k: Kontekst) -> None:
    dane = _zwua(przyczyna=None)
    _odmowa("place.zgloszenie_brak_przyczyny", lambda: buduj_zgloszenie(k, dane))


def test_zwua_kod_trybu_spoza_wykazu_to_odmowa(k: Kontekst) -> None:
    dane = _zwua(ustanie=_ustanie(kod_trybu="54W"))
    _odmowa("place.zgloszenie_kod_nieznany", lambda: buduj_zgloszenie(k, dane))


def test_zwua_kod_podstawy_spoza_zakresu_to_odmowa(k: Kontekst) -> None:
    dane = _zwua(ustanie=_ustanie(kod_podstawy="399"))
    _odmowa("place.zgloszenie_kod_nieznany", lambda: buduj_zgloszenie(k, dane))


def test_rodzaje_zgloszen_to_tylko_zua_zza_zwua() -> None:
    # RUD i ZIUA nie mają typu w schemacie, więc program ich nie buduje.
    assert {rodzaj.name for rodzaj in RodzajZgloszenia} == {"ZUA", "ZZA", "ZWUA"}


# Wartość przepisana z opisu kroku: PESEL 44051401458 to 14 maja 1944 r., z poprawną cyfrą kontrolną.
def test_pesel_zgodny_z_data_urodzenia() -> None:
    assert _pesel_zgodny("44051401458", date(1944, 5, 14))
    assert not _pesel_zgodny("44051401458", date(1944, 5, 15))
    assert not _pesel_zgodny("44051401459", date(1944, 5, 14))


def test_operacje_kedu_maja_klucze_z_planu() -> None:
    klucze = {operacja.klucz for operacja in operacje_kedu_zgloszenia.OPERACJE_KEDU_ZGLOSZENIA}
    assert klucze == {"place.przygotuj_zgloszenie", "place.osoba_dane_zus"}


def test_kody_odmow_kedu_sa_w_rejestrze() -> None:
    wymagane = {
        "place.zgloszenie_brak_danych",
        "place.zgloszenie_pesel",
        "place.zgloszenie_zua_bez_spolecznych",
        "place.zgloszenie_zza_ze_spolecznymi",
        "place.zgloszenie_bez_tytulu",
        "place.zgloszenie_brak_przyczyny",
        "place.zgloszenie_brak_ustania",
        "place.zgloszenie_brak_opisu_podstawy",
        "place.zgloszenie_kod_nieznany",
        "place.zwua_wygasniecie_nieobslugiwane",
        "place.zgloszenie_niezgodne",
        "place.zgloszenie_bez_konca_umowy",
    }
    assert wymagane <= set(reguly.KODY_ODMOW)


def test_kod_nfz_dluzszy_niz_schemat_to_odmowa_niezgodne(k: Kontekst) -> None:
    # Kod NFZ ma najwyżej 3 znaki w schemacie, więc dłuższy kod nie przechodzi kontroli.
    osoba = replace(OSOBA, kod_nfz="1034")
    _odmowa("place.zgloszenie_niezgodne", lambda: buduj_zgloszenie(k, _dane(osoba=osoba)))


def test_wyrejestrowanie_pracownika_bez_pelnych_danych_ustania_to_odmowa() -> None:
    forma = operacje_kedu_zgloszenia.FormaPrzygotuj(
        umowa_id=1,
        rodzaj=RodzajZgloszenia.ZWUA,
        przyczyna=PrzyczynaWyrejestrowania.USTANIE_TYTULU,
        ustanie_ostatni_dzien=ZDARZENIE,
        ustanie_kod_trybu="22R",
        ustanie_kod_podstawy=None,
        ustanie_podstawa_opis=None,
        ustanie_inicjatywa=None,
    )
    _odmowa("place.zgloszenie_brak_ustania", lambda: operacje_kedu_zgloszenia._ustanie(forma))


def test_korespondencja_bez_miejscowosci_to_odmowa_brak_danych() -> None:
    forma = operacje_kedu_zgloszenia.FormaZapisuDanychZus(
        osoba_id=1,
        nazwisko_rodowe="Testowa",
        obywatelstwo="polskie",
        kod_zawodu="251201",
        kod_nfz="103",
        zameldowanie_kod_pocztowy="00001",
        zameldowanie_miejscowosc="Testowo",
        zameldowanie_gmina=None,
        zameldowanie_ulica=None,
        zameldowanie_numer_domu="1",
        zameldowanie_numer_lokalu=None,
        zameldowanie_telefon=None,
        korespondencja_kod_pocztowy="00002",
        korespondencja_miejscowosc=None,
        korespondencja_ulica=None,
        korespondencja_numer_domu="2",
        korespondencja_numer_lokalu=None,
        korespondencja_telefon=None,
    )
    _odmowa(
        "place.zgloszenie_brak_danych",
        lambda: operacje_kedu_zgloszenia._adres_korespondencji(forma),
    )
