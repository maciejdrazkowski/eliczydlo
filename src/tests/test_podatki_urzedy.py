"""Testy `podatki.urzedy`: wykaz kodów urzędów skarbowych (`TKodUS`)
budowany z pliku XSD i odwzorowanie kodu na nazwę.

Kamień węgielny: pakowany wykaz jest RÓWY niezależnemu odczytowi pliku
XSD regexem po surowych bajtach (bez `ElementTree`, bez funkcji
produkcyjnej) co do pary kod → nazwa — bez kodów dodatkowych i bez
braków. Reszta: kod spoza wykazu nigdy nie milczy i nigdy nie zgaduje,
`adres` zostaje `None` (XSD niesie tylko nazwę), każdy wpis niesie skrót
`sha256` pliku policzony w teście, plik podstawiony przez `[sciezki] xsd`
zastępuje pakowany (z datą modyfikacji pliku zamiast daty pobrania),
zepsuty plik to odmowa `RuntimeError` z nazwą pliku, a `szukaj` i `znajdz`
szukają tam, gdzie im się każe."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE, Konfiguracja
from eliczydlo.podatki import urzedy

#: Pakowany plik MF — nazwa zapisana dosłownie, żeby test nie brał jej
#: z modułu, który sprawdza.
_NAZWA_PLIKU = "KodyUrzedowSkarbowych_v8-0E.xsd"
_PLIK_XSD = SCHEMATY_XSD_DOMYSLNE / _NAZWA_PLIKU

#: Wzór łapiący `<xsd:enumeration value="NNNN">` i pierwszy następujący
#: po nim `<xsd:documentation>NAZWA</xsd:documentation>` — po surowych
#: bajtach, żeby nie dzielić parsera z funkcją produkcyjną.
_WZORZEC = re.compile(
    rb'<xsd:enumeration value="([0-9]{4})">\s*<xsd:annotation>\s*'
    rb"<xsd:documentation>([^<]*)</xsd:documentation>"
)


def _odczyt_regexem() -> dict[str, str]:
    """Kod → nazwa z pliku XSD, bez żadnej funkcji programu. Liczba trafień
    wzorca musi być równa liczbie WSZYSTKICH `enumeration` w pliku —
    inaczej to test czyta mniej niż plik niesie."""
    dane = _PLIK_XSD.read_bytes()
    pary = _WZORZEC.findall(dane)
    assert len(pary) == dane.count(b"<xsd:enumeration value=")
    return {
        kod.decode("ascii"): nazwa.decode("utf-8").strip() for kod, nazwa in pary
    }


def _skrot(plik: Path) -> str:
    return hashlib.sha256(plik.read_bytes()).hexdigest()


#: Mały, ręcznie napisany XSD o tej samej strukturze elementów i przestrzeni
#: nazw co plik MF: fikcyjne kody i nazwy, drugi wpis w pliku pierwszy
#: (sortowanie ma zrobić program), nazwa z białymi znakami do `.strip()`.
_NS_KUS = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/KodyUrzedowSkarbowych/"
_NAGLOWEK_XSD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    f'<xsd:schema xmlns:kus="{_NS_KUS}" xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
    f'targetNamespace="{_NS_KUS}" elementFormDefault="qualified">\n'
    '\t<xsd:simpleType name="TKodUS">\n'
    '\t\t<xsd:restriction base="xsd:string">\n'
)
_STOPKA_XSD = "\t\t</xsd:restriction>\n\t</xsd:simpleType>\n</xsd:schema>\n"


def _wyliczenie(kod: str, nazwa: str) -> bytes:
    return (
        f'\t\t\t<xsd:enumeration value="{kod}">\n'
        "\t\t\t\t<xsd:annotation>\n"
        f"\t\t\t\t\t<xsd:documentation>{nazwa}</xsd:documentation>\n"
        "\t\t\t\t</xsd:annotation>\n"
        "\t\t\t</xsd:enumeration>\n"
    ).encode("utf-8")


_MALY_XSD = (
    _NAGLOWEK_XSD.encode("utf-8")
    + _wyliczenie("0001", "DRUGI URZĄD TESTOWY")
    + _wyliczenie("0000", "  URZĄD TESTOWY W TESTOWIE  ")
    + _STOPKA_XSD.encode("utf-8")
)

#: Zdalne od daty pobrania pakowanego pliku (26.08.2026) i od dzisiaj —
#: data modyfikacji podstawionego pliku ustawiana JAWNIE, żeby oczekiwana
#: `obowiazuje_od` była znana testowi bez pytania funkcji produkcyjnej.
_MTIME_NS = int(datetime(2021, 3, 4, 12, 0, tzinfo=timezone.utc).timestamp()) * 1_000_000_000


def _podstaw_xsd(katalog: Path, tresc: bytes = _MALY_XSD) -> Path:
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / _NAZWA_PLIKU
    plik.write_bytes(tresc)
    os.utime(plik, ns=(_MTIME_NS, _MTIME_NS))
    return plik


# --- pakowany wykaz ---


def test_wykaz_rowna_sie_niezaleznemu_odczytowi_pliku_xsd():
    """MUTACJA-DOWOD: pominięcie ostatniego wyliczenia w `wczytaj_wykaz`
    (albo dopisanie kodu ręcznie) czerwieni ten test — dict z modułu i dict
    z regexu różnią się wtedy jednym kodem."""
    slownik = _odczyt_regexem()
    assert len(slownik) > 300

    wykaz = {wpis.kod: wpis.nazwa for wpis in urzedy.WYKAZ}

    assert wykaz == slownik
    # Równość dictów ukryłaby duplikat w `WYKAZ`; liczebność i kolejność
    # sprawdzane osobno.
    assert len(urzedy.WYKAZ) == len(slownik)
    assert tuple(wpis.kod for wpis in urzedy.WYKAZ) == tuple(sorted(slownik))


def test_kazdy_zrodlo_niesie_skrot_sha256_pliku_policzony_w_tescie():
    """MUTACJA-DOWOD: usunięcie `sha256 {skrot}` z `zrodlo` (albo skrót
    z innego pliku) czerwieni ten test."""
    skrot = _skrot(_PLIK_XSD)
    assert urzedy.sha256_zrodla() == skrot
    for wpis in urzedy.WYKAZ:
        assert f"sha256 {skrot}" in wpis.zrodlo
        assert "KodyUrzedowSkarbowych" in wpis.zrodlo
        assert wpis.obowiazuje_od == date(2026, 8, 26)
        assert wpis.obowiazuje_do is None


def test_trafienie_zwraca_prawdziwa_nazwe_z_xsd():
    """`"0202"` i nazwa poniżej pochodzą wprost z `<xsd:enumeration
    value="0202"><xsd:documentation>` w `KodyUrzedowSkarbowych_v8-0E.xsd`
    — nie zgadywane, przepisane z pliku źródłowego."""
    wynik = urzedy.znajdz("0202")
    assert wynik.znaleziono is True
    assert wynik.nazwa == "URZĄD SKARBOWY W BOLESŁAWCU"
    assert wynik.komunikat == "URZĄD SKARBOWY W BOLESŁAWCU"


def test_kod_spoza_wykazu_nie_milczy_i_nie_zgaduje():
    """Kod prawidłowy strukturalnie (cztery cyfry), ale nieobecny w pliku
    MF — MUSI dostać `znaleziono=False` i komunikat nazwany wprost, nie
    pusty string i nie wyjątek. Program nie ma prawa udawać, że wie, czego
    nie wie."""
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
    znaczy „źródło tego nie niesie", pusty string wyglądałby jak
    potwierdzone „ten urząd nie ma adresu”."""
    assert urzedy.znajdz("0202").adres is None
    for wpis in urzedy.WYKAZ:
        assert wpis.adres is None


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


# --- plik podstawiony przez `[sciezki] xsd` ---


def test_wczytaj_wykaz_z_podstawionego_pliku_zwraca_wpisy_posortowane(tmp_path):
    """MUTACJA-DOWOD: sortowanie usunięte z `wczytaj_wykaz` (kolejność
    z pliku: `0001` przed `0000`) czerwieni ten test; stała
    `_DATA_WYKAZU` zamiast daty modyfikacji też (2021-03-04 to nie
    26.08.2026)."""
    plik = _podstaw_xsd(tmp_path / "xsd-podstawione")

    wpisy = urzedy.wczytaj_wykaz(tmp_path / "xsd-podstawione")

    assert tuple((wpis.kod, wpis.nazwa) for wpis in wpisy) == (
        ("0000", "URZĄD TESTOWY W TESTOWIE"),
        ("0001", "DRUGI URZĄD TESTOWY"),
    )
    for wpis in wpisy:
        assert wpis.adres is None
        assert wpis.obowiazuje_do is None
        # Plik podstawiony nie ma zapisanej daty pobrania — program bierze
        # datę modyfikacji pliku (UTC), ustawioną tu jawnie na 2021-03-04.
        assert wpis.obowiazuje_od == date(2021, 3, 4)
        assert f"sha256 {_skrot(plik)}" in wpis.zrodlo
        assert "KodyUrzedowSkarbowych" in wpis.zrodlo
    assert urzedy.sha256_zrodla(tmp_path / "xsd-podstawione") == _skrot(plik)


def test_wykaz_dla_uzywa_katalogu_z_configa_zamiast_pakowanego(tmp_path):
    """MUTACJA-DOWOD: `wykaz_dla` zwracające pakowany `WYKAZ` niezależnie
    od `cfg` czerwieni ten test."""
    _podstaw_xsd(tmp_path / "xsd-podstawione")
    cfg = Konfiguracja(
        katalog_glowny=tmp_path, dane_surowe={"sciezki": {"xsd": "xsd-podstawione"}}
    )

    wykaz = urzedy.wykaz_dla(cfg)

    assert tuple(wpis.kod for wpis in wykaz) == ("0000", "0001")
    assert urzedy.znajdz("0000", wykaz=wykaz).nazwa == "URZĄD TESTOWY W TESTOWIE"
    # Kod pakowanego pliku NIE jest znany w podstawionym — to inne źródło,
    # nie pakowane plus dopisek.
    assert urzedy.znajdz("0202", wykaz=wykaz).znaleziono is False
    assert any(wpis.kod == "0202" for wpis in urzedy.WYKAZ)
    # Bez wpisu `xsd` w configu wraca pakowany wykaz — ta sama funkcja.
    cfg_bez_xsd = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})
    assert urzedy.wykaz_dla(cfg_bez_xsd) == urzedy.WYKAZ


def test_wczytaj_wykaz_widzi_podmieniony_plik_bez_restartu(tmp_path):
    """MUTACJA-DOWOD: pamięć podręczna kluczowana samą ścieżką (bez
    `st_mtime_ns`/`st_size`) zwraca starą dwuwyliczeniową wersję pliku."""
    katalog = tmp_path / "xsd-podstawione"
    plik = _podstaw_xsd(katalog)
    assert tuple(wpis.kod for wpis in urzedy.wczytaj_wykaz(katalog)) == ("0000", "0001")

    trzeci = _wyliczenie("0002", "TRZECI URZĄD TESTOWY")
    plik.write_bytes(
        _MALY_XSD.replace(b"\t\t</xsd:restriction>", trzeci + b"\t\t</xsd:restriction>")
    )
    # Jawna zmiana `mtime` o całą dobę: klucz pamięci ma dwie składowe
    # (czas i rozmiar), a test ma być czerwony także przy mutacji, która
    # odrzuca tylko jedną z nich.
    os.utime(plik, ns=(_MTIME_NS + 86_400_000_000_000, _MTIME_NS + 86_400_000_000_000))

    assert tuple(wpis.kod for wpis in urzedy.wczytaj_wykaz(katalog)) == (
        "0000",
        "0001",
        "0002",
    )
    assert urzedy.sha256_zrodla(katalog) == _skrot(plik)
    assert urzedy.wczytaj_wykaz(katalog)[2].obowiazuje_od == date(2021, 3, 5)


# --- zepsuty plik to odmowa z nazwą pliku ---


def test_wczytaj_wykaz_odmawia_gdy_pliku_nie_ma(tmp_path):
    """MUTACJA-DOWOD: pusty wykaz `()` zamiast odmowy przy braku pliku."""
    pusty = tmp_path / "pusty-katalog"
    pusty.mkdir()

    with pytest.raises(RuntimeError, match=re.escape(_NAZWA_PLIKU)) as blad:
        urzedy.wczytaj_wykaz(pusty)

    assert str((pusty / _NAZWA_PLIKU).resolve()) in str(blad.value)


_BEZ_WYLICZEN = re.sub(
    rb"<xsd:enumeration.*?</xsd:enumeration>\n", b"", _MALY_XSD, flags=re.S
)
_POWTORZONY_KOD = _MALY_XSD.replace(b'value="0001"', b'value="0000"')
_KOD_NIE_CZTERY_CYFRY = _MALY_XSD.replace(b'value="0001"', b'value="1A"')
_PUSTA_NAZWA = _MALY_XSD.replace("DRUGI URZĄD TESTOWY".encode("utf-8"), b"   ")


@pytest.mark.parametrize(
    ("tresc", "powod"),
    [
        (_BEZ_WYLICZEN, "ani jednego wyliczenia"),
        (_POWTORZONY_KOD, "występuje więcej niż raz"),
        (_KOD_NIE_CZTERY_CYFRY, "nie jest czterema cyframi"),
        (_PUSTA_NAZWA, "nie ma nazwy"),
    ],
)
def test_wczytaj_wykaz_odmawia_zepsutego_pliku(tmp_path, tresc, powod):
    """Każdy z czterech przypadków to inna kontrola w `wczytaj_wykaz`;
    MUTACJA-DOWOD: usunięcie kontroli powtórzonego kodu czerwieni przypadek
    `_POWTORZONY_KOD`, kontroli czterech cyfr — `_KOD_NIE_CZTERY_CYFRY`,
    kontroli pustej nazwy albo pominięcie `.strip()` — `_PUSTA_NAZWA`, a
    zwracanie `()` bez odmowy — `_BEZ_WYLICZEN`. Komunikat nazywa plik i
    przyczynę."""
    plik = _podstaw_xsd(tmp_path / "xsd", tresc)

    with pytest.raises(RuntimeError) as blad:
        urzedy.wczytaj_wykaz(tmp_path / "xsd")

    assert str(plik.resolve()) in str(blad.value)
    assert powod in str(blad.value)


# --- szukaj i znajdz we wskazanym wykazie ---


def test_szukaj_znajduje_po_nazwie_i_po_kodzie_bez_wzgledu_na_wielkosc_liter():
    """MUTACJA-DOWOD: `szukaj` bez `casefold` (zwykłe `in`) nie znajduje
    „boles” w „URZĄD SKARBOWY W BOLESŁAWCU” i zwraca pustą krotkę."""
    po_nazwie = urzedy.szukaj("boles")
    po_kodzie = urzedy.szukaj("0202")

    assert po_nazwie == po_kodzie
    assert tuple(wpis.kod for wpis in po_nazwie) == ("0202",)
    assert po_nazwie[0].nazwa == "URZĄD SKARBOWY W BOLESŁAWCU"
    assert urzedy.szukaj("UrZąD sKarBowY w BoLesławCu") == po_nazwie


def test_szukaj_pusty_tekst_daje_caly_wykaz_a_brak_trafen_pusta_krotke():
    assert urzedy.szukaj("") == urzedy.WYKAZ
    assert urzedy.szukaj("nie-ma-takiego") == ()


def test_znajdz_z_wykazem_szuka_we_wskazanym_wykazie_nie_w_domyslnym():
    """MUTACJA-DOWOD: `znajdz` ignorujący argument `wykaz` (zawsze w
    pakowanym `WYKAZ`) czerwieni `7777` (jest tylko w wykazie testowym)
    i `0202` (jest tylko w pakowanym)."""
    obcy = (
        urzedy.WpisUrzedu(
            kod="7777",
            nazwa="URZĄD TYLKO W TEŚCIE",
            adres=None,
            obowiazuje_od=date(2020, 2, 2),
            obowiazuje_do=None,
            zrodlo="fixture testowa",
        ),
    )

    assert urzedy.znajdz("7777", wykaz=obcy).nazwa == "URZĄD TYLKO W TEŚCIE"
    assert urzedy.znajdz("7777").znaleziono is False
    assert urzedy.znajdz("0202", wykaz=obcy).znaleziono is False
    # Data w komunikacie pochodzi z wykazu, w którym szukano.
    komunikat = urzedy.znajdz("9999", wykaz=obcy).komunikat
    assert "02.02.2020" in komunikat
    assert "26.08.2026" not in komunikat
