"""Testy `jpk.metadane` — dokumenty InitUpload i DaneAutoryzujace.

Kryterium: oba dokumenty przechodzą schemy wydane przez MF (walidacja
`WalidatorXSD` na schemach z `tests/golden/`, bez sieci), a kształt
InitUpload jest element po elemencie zgodny z OFICJALNYM przykładem MF
(`tests/golden/initupload_przyklad-mf.xml`). Sumy i rozmiary w testach
liczone są niezależnie (`hashlib`, `len`), nie wzorcem z kodu."""

from __future__ import annotations

import base64
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from eliczydlo.bledy import KonfiguracjaError, VatJpkError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import metadane, szyfrowanie
from datetime import date

_GOLDEN = Path(__file__).resolve().parent / "golden"
_PRZYKLAD_INIT = _GOLDEN / "initupload_przyklad-mf.xml"
_XSD_INITUPLOAD = _GOLDEN / "initupload.xsd"
_XSD_SIG = _GOLDEN / "SIG-2008_v2-0.xsd"


def _cfg(tmp_path: Path, **zmiany) -> Konfiguracja:
    dane: dict = {
        "firma": {"nip": "1122003017", "nazwa": "Testowa Firma", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": "1990-01-01"},
        "sciezki": {},
        "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety")},
        "jpk": {"kwota_przychodu_2024": "24500.00"},
    }
    dane.update(zmiany)
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _dane_autoryzujace() -> metadane.DaneAutoryzujace:
    return metadane.DaneAutoryzujace(
        nip="1122003017",
        imie_pierwsze="Jan",
        nazwisko="Testowy",
        data_urodzenia=date(1990, 1, 1),
        kwota="24500.00",
    )


def _ksztalt(element: ET.Element):
    """(tag, atrybuty, dzieci) — kształt dokumentu bez wartości tekstowych."""
    return (
        element.tag,
        tuple(sorted(element.attrib.items())),
        [_ksztalt(dziecko) for dziecko in element],
    )


# --- walidacja wobec schem MF ------------------------------------------------


def test_oficjalny_przyklad_initupload_mf_przechodzi_schemat_initupload():
    walidacja = WalidatorXSD(_XSD_INITUPLOAD).waliduj(_PRZYKLAD_INIT.read_bytes())
    assert walidacja.ok, walidacja.bledy[:3]


def test_dokument_dane_autoryzujace_przechodzi_schemat_sig_2008():
    walidacja = WalidatorXSD(_XSD_SIG).waliduj(_dane_autoryzujace().xml())
    assert walidacja.ok, walidacja.bledy[:3]


def test_initupload_z_paczki_przechodzi_schemat_initupload():
    xml = (_GOLDEN / "jpk_v7m3_przyklad-mf.xml").read_bytes()
    paczka = szyfrowanie.szyfruj_paczke(xml, "test", "jpk.xml")
    init = metadane.init_upload_z_paczki(xml, paczka, _dane_autoryzujace())

    walidacja = WalidatorXSD(_XSD_INITUPLOAD).waliduj(init)
    assert walidacja.ok, walidacja.bledy[:3]


# --- kształt InitUpload wobec oficjalnego przykładu MF -----------------------


def test_initupload_ma_dokladnie_ksztalt_oficjalnego_przykladu_mf():
    """Elementy, atrybuty i ich kolejność są schemą MF — porównanie
    strukturalne z przykładem wydanym przez urząd, element po elemencie.
    Oficjalny przykład nie ma AuthData (droga podpisu), więc porównanie
    idzie przez `init_upload_xml(auth_data_b64=None)` — ta sama funkcja,
    co przy pełnej paczce."""
    xml = (_GOLDEN / "jpk_v7m3_przyklad-mf.xml").read_bytes()
    paczka = szyfrowanie.szyfruj_paczke(xml, "test", "jpk.xml")
    meta = metadane.MetadaneDokumentu(
        treść_form_code="JPK_VAT",
        kod_systemowy="JPK_V7M (3)",
        wersja_schemy="1-0E",
        nazwa_pliku=paczka.nazwa_wpisu,
        rozmiar_xml=len(xml),
        hash_sha256=szyfrowanie.sha256_b64(xml),
    )
    init = metadane.init_upload_xml(
        metadane=meta,
        klucz_aes_zaszyfrowany_b64=base64.b64encode(paczka.klucz_aes_zaszyfrowany).decode("ascii"),
        iv_b64=base64.b64encode(paczka.iv).decode("ascii"),
        czesci=[
            (szyfrowanie.nazwa_czesci(paczka.nazwa_wpisu, 1), len(paczka.zaszyfrowane), szyfrowanie.md5_b64(paczka.zaszyfrowane))
        ],
        auth_data_b64=None,
    )

    nasz = ET.fromstring(init)
    wzor = ET.fromstring(_PRZYKLAD_INIT.read_bytes())

    assert _ksztalt(nasz) == _ksztalt(wzor)
    assert nasz.findtext(f"{{{metadane.INIT_NS}}}DocumentType") == "JPK"
    assert nasz.findtext(f"{{{metadane.INIT_NS}}}Version") == metadane.WERSJA_INIT_UPLOAD


def test_initupload_nosi_liczone_niezaleznie_rozmiary_i_sumy():
    xml = (_GOLDEN / "jpk_v7m3_przyklad-mf.xml").read_bytes()
    paczka = szyfrowanie.szyfruj_paczke(xml, "test", "jpk.xml")
    init = metadane.init_upload_z_paczki(xml, paczka, _dane_autoryzujace())

    korzen = ET.fromstring(init)
    ns = f"{{{metadane.INIT_NS}}}"
    dokument = korzen.find(f"{ns}DocumentList/{ns}Document")
    czesc = dokument.find(f"{ns}FileSignatureList/{ns}FileSignature")

    assert dokument.findtext(f"{ns}FileName") == "jpk.xml"
    assert dokument.findtext(f"{ns}ContentLength") == str(len(xml))
    assert dokument.findtext(f"{ns}HashValue") == szyfrowanie.sha256_b64(xml)
    assert czesc.findtext(f"{ns}FileName") == "jpk1.zip"
    assert czesc.findtext(f"{ns}ContentLength") == str(len(paczka.zaszyfrowane))
    assert czesc.findtext(f"{ns}HashValue") == szyfrowanie.md5_b64(paczka.zaszyfrowane)
    assert korzen.findtext(f"{ns}EncryptionKey") == base64.b64encode(
        paczka.klucz_aes_zaszyfrowany
    ).decode("ascii")


def test_authdata_szyfrowany_tym_samym_kluczem_i_iv_co_czesc_jpk():
    """Wymóg dokumentacji schemy: AuthData idzie tym samym kluczem AES,
    którym szyfrowane jest archiwum — inaczej urząd nie odszyfruje
    danych autoryzujących i sesja padnie po stronie MF."""
    xml = (_GOLDEN / "jpk_v7m3_przyklad-mf.xml").read_bytes()
    paczka = szyfrowanie.szyfruj_paczke(xml, "test", "jpk.xml")
    init = metadane.init_upload_z_paczki(xml, paczka, _dane_autoryzujace())

    korzen = ET.fromstring(init)
    auth_b64 = korzen.findtext(f"{{{metadane.INIT_NS}}}AuthData")
    assert auth_b64 is not None
    assert [el.tag.split("}")[1] for el in korzen][-1] == "AuthData"  # koniec sekwencji schemy
    auth = szyfrowanie.aes_odszyfruj(base64.b64decode(auth_b64), paczka.klucz_aes, paczka.iv)

    assert auth == _dane_autoryzujace().xml()


# --- kod formularza z nagłówka pliku -----------------------------------------

_OKRES_MF = (_GOLDEN / "jpk_v7m3_przyklad-mf.xml").read_bytes()


def test_kod_formularza_czyta_trzy_wartosci_z_naglowka_przykladu_mf():
    assert metadane.kod_formularza(_OKRES_MF) == ("JPK_VAT", "JPK_V7M (3)", "1-0E")


def test_kod_formularza_odmawia_pliku_bez_kod_formularza():
    with pytest.raises(VatJpkError, match="KodFormularza"):
        metadane.kod_formularza(b"<JPK/>")


def test_kod_formularza_odmawia_niekompletnych_atrybutow():
    niepelny = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<JPK><KodFormularza kodSystemowy=\"JPK_V7M (3)\">JPK_VAT</KodFormularza></JPK>"
    )

    with pytest.raises(VatJpkError, match="niekompletny"):
        metadane.kod_formularza(niepelny)


# --- dane autoryzujące: treść i odmowy ---------------------------------------


def test_dane_autoryzujace_xml_ma_kolejnosc_elementow_schemy():
    korzen = ET.fromstring(_dane_autoryzujace().xml())

    assert korzen.tag == f"{{{metadane.SIG_NS}}}DaneAutoryzujace"
    assert [el.tag.split("}")[1] for el in korzen] == [
        "NIP",
        "ImiePierwsze",
        "Nazwisko",
        "DataUrodzenia",
        "Kwota",
    ]
    assert korzen.findtext(f"{{{metadane.SIG_NS}}}Kwota") == "24500.00"


def test_kwota_do_xml_doprowadza_do_zapisu_dwufrakcyjnego():
    assert metadane._kwota_do_xml("24500") == "24500.00"
    assert metadane._kwota_do_xml(" 0 ") == "0.00"
    assert metadane._kwota_do_xml("1234.5") == "1234.50"


@pytest.mark.parametrize(
    "kwota",
    ["abc", "", "-1.00", "1.999", "12345678901234567.00"],
)
def test_kwota_poza_formatem_schemy_to_odmowa(kwota):
    with pytest.raises(KonfiguracjaError):
        metadane._kwota_do_xml(kwota)


def test_odmowy_danych_autoryzujacych_nazwaja_pole_konfiguracji():
    baza = {
        "nip": "1122003017",
        "imie_pierwsze": "Jan",
        "nazwisko": "Testowy",
        "data_urodzenia": date(1990, 1, 1),
        "kwota": "24500.00",
    }
    zle = [
        ({"nip": "   "}, "NIP"),
        ({"imie_pierwsze": "a" * 31}, "ImiePierwsze"),
        ({"nazwisko": "n" * 82}, "Nazwisko"),
        ({"data_urodzenia": date(1899, 12, 31)}, "1900-01-01"),
    ]
    for zmiany, fragment in zle:
        dane = metadane.DaneAutoryzujace(**{**baza, **zmiany})
        with pytest.raises(KonfiguracjaError, match=fragment):
            dane.xml()


def test_repr_i_str_nie_ujawniaja_danych_osobowych():
    dane = _dane_autoryzujace()

    assert repr(dane) == "DaneAutoryzujace(***)"
    assert str(dane) == "DaneAutoryzujace(***)"
    assert "1122003017" not in repr(dane) and "Jan" not in str(dane)


# --- dane autoryzujące z konfiguracji ----------------------------------------


def test_dane_z_konfiguracji_czyta_kwote_za_rok_o_dwa_lata_wczesniejszy(tmp_path):
    cfg = _cfg(tmp_path)

    dane = metadane.dane_autoryzujace_z_konfiguracji(cfg, 2026)

    assert dane.kwota == "24500.00"
    assert dane.nip == "1122003017"
    assert dane.imie_pierwsze == "Jan"
    assert dane.nazwisko == "Testowy"


def test_brak_kwoty_za_rok_skladania_to_odmowa_z_nazwa_klucza(tmp_path):
    cfg = _cfg(tmp_path)  # config ma tylko kwota_przychodu_2024

    with pytest.raises(KonfiguracjaError, match="kwota_przychodu_2025"):
        metadane.dane_autoryzujace_z_konfiguracji(cfg, 2027)
