"""Testy `podatki.urzedy` —: odwzorowanie kodu urzędu skarbowego
(`TKodUS`) na nazwę. Trzy rzeczy sprawdzane wprost, bo trzy są treścią
zadania: (1) trafienie zwraca prawdziwą nazwę z oficjalnego źródła, (2)
kod spoza (celowo małego) wykazu nigdy nie milczy i nigdy nie zgaduje —
dostaje nazwany komunikat, nie pusty string ani wyjątek, (3) `adres`
zostaje `None` dla każdej pozycji, bo jedyne źródło tego modułu
(`KodyUrzedowSkarbowych_v8-0E.xsd`) nie niesie adresów — sprawdzone
wprost w pliku, nie zgadywane."""

from __future__ import annotations

from datetime import date

from eliczydlo.podatki import urzedy


def test_trafienie_zwraca_prawdziwa_nazwe_z_xsd():
    """`"0202"` i nazwa poniżej pochodzą wprost z `<xsd:enumeration
    value="0202"><xsd:documentation>` w `KodyUrzedowSkarbowych_v8-0E.xsd`
    — nie zgadywane, przepisane z pliku źródłowego."""
    wynik = urzedy.znajdz("0202")
    assert wynik.znaleziono is True
    assert wynik.nazwa == "URZĄD SKARBOWY W BOLESŁAWCU"
    assert wynik.komunikat == "URZĄD SKARBOWY W BOLESŁAWCU"


def test_drugi_kod_z_wykazu_uzywany_w_testach_profilu():
    """`"1435"` — kod, którego realnie używają fixture'y
    `tests/test_podatki_profil.py` i pochodne; to jest jeden z dwóch
    powodów, dla których ten kod w ogóle jest w (celowo małym) wykazie."""
    wynik = urzedy.znajdz("1435")
    assert wynik.znaleziono is True
    assert wynik.nazwa == "PIERWSZY URZĄD SKARBOWY WARSZAWA-ŚRÓDMIEŚCIE"


def test_kod_spoza_wykazu_nie_milczy_i_nie_zgaduje():
    """Kod prawidłowy strukturalnie (cztery cyfry), ale nieobecny w tym
    (celowo niepełnym) wykazie — MUSI dostać `znaleziono=False` i
    komunikat nazwany wprost, nie pusty string i nie wyjątek. Program
    nie ma prawa udawać, że wie, czego nie wie."""
    wynik = urzedy.znajdz("9999")
    assert wynik.znaleziono is False
    assert wynik.nazwa is None
    assert wynik.adres is None
    assert "9999" in wynik.komunikat
    assert "brak w wykazie" in wynik.komunikat
    # Data wykazu (nie data zapytania) — to ONA rozstrzyga, czy wykaz
    # mógł się zdążyć zdezaktualizować, nie dzień, w którym ktoś pyta.
    assert "26.08.2026" in wynik.komunikat


def test_adres_zostaje_none_bo_xsd_nie_niesie_adresow():
    """Odróżnienie od pustego stringa jest treścią wymagania: `None`
    znaczy „nikt tego nie sprawdził", pusty string wyglądałby jak
    potwierdzone „ten urząd nie ma adresu”."""
    wynik = urzedy.znajdz("0202")
    assert wynik.adres is None
    for wpis in urzedy.WYKAZ:
        assert wpis.adres is None


def test_kazdy_wpis_niesie_date_obowiazywania_i_zrodlo():
    """Dyscyplina `rejestr_regul.py` (i decyzja): wykaz bez daty i
    źródła za dwa lata skłamie i nikt się nie dowie, od kiedy."""
    for wpis in urzedy.WYKAZ:
        assert isinstance(wpis.obowiazuje_od, date)
        assert wpis.zrodlo.strip() != ""
        assert "KodyUrzedowSkarbowych" in wpis.zrodlo


def test_wpis_ktory_jeszcze_nie_obowiazywal_nie_jest_zwracany():
    """Okno dat działa — `na_dzien` sprzed `obowiazuje_od` wpisu nie
    trafia, tak samo jak przyszły wpis (np. następca po scaleniu urzędów)
    nie powinien podmienić nazwy wstecz."""
    wynik = urzedy.znajdz("0202", na_dzien=date(2020, 1, 1))
    assert wynik.znaleziono is False


def test_wpis_ktory_juz_wygasl_nie_jest_zwracany():
    """Symetryczny przypadek: wpis z ustawionym `obowiazuje_do` (np. po
    scaleniu urzędu) przestaje być zwracany po tej dacie."""
    wpis_wygasajacy = urzedy.WpisUrzedu(
        kod="0001",
        nazwa="URZĄD TESTOWY (WYGASŁY)",
        adres=None,
        obowiazuje_od=date(2020, 1, 1),
        obowiazuje_do=date(2020, 12, 31),
        zrodlo="fixture testowa",
    )
    assert wpis_wygasajacy.obowiazuje(date(2020, 6, 1)) is True
    assert wpis_wygasajacy.obowiazuje(date(2021, 1, 1)) is False
