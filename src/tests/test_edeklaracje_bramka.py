"""Klient bramki e-Deklaracji: `edeklaracje.bramka`,
`uslugi.edeklaracje`, polecenia `edeklaracje wyslij|status`.

Wszystko na atrapie transportu (`httpx.MockTransport`); odpowiedzi
odwzorowują Specyfikację We-Wy v2.4 (.4: statusy 301, 302,
200, 4xx). Jedyny test sieciowy (`siec_test`, domyślnie pomijany) robi GET
na `?wsdl` bramki testowej i niczego nie wysyła.

Kryteria: wysłanie -> referencja -> `requestUPO` 200 -> UPO
zapisane; 3xx/4xx obsłużone; `--srodowisko prod` -> odmowa przed
jakimkolwiek połączeniem; wysyłka testowa nie tworzy wiersza `zlozenie`."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from lxml import etree

from eliczydlo.bledy import (
    DeklaracjeError,
    KonfiguracjaError,
    NieprawidloweDaneError,
    OdpytywanieUPOError,
)
from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.core import pliki as core_pliki
from eliczydlo.core.config import Konfiguracja
from eliczydlo.edeklaracje import bramka
from eliczydlo.edeklaracje.bramka import DaneAutoryzujace
from eliczydlo.uslugi import edeklaracje as uslugi_edeklaracje
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_REF = "30bf81ef75d875aed1eaef91a00e38ab"
_NS_BRAMKA = "https://bramka.e-deklaracje.mf.gov.pl/xsd"
_NS_PODPIS = "http://e-deklaracje.mf.gov.pl/Repozytorium/Definicje/Podpis/"
_NS_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
_UPO = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    "<Potwierdzenie><Przyjeto>true</Przyjeto></Potwierdzenie>"
)

# Dane osobowe w testach mają wartości rozpoznawalne w tekście, żeby
# testy przecieku mogły ich szukać.
_IMIE = "Zdzisław"
_NAZWISKO = "Testowyński"
_URODZONY = date(1985, 3, 7)
_KWOTA = "12345.60"

_XML_ZEZNANIA = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    f'<Deklaracja xmlns="http://crd.gov.pl/wzor/2026/09/17/14379/" xmlns:etd="{_NS_ETD}">'
    '<Naglowek><KodFormularza kodPodatku="PIT">PIT-36L</KodFormularza></Naglowek>'
    f'<Podmiot1 rola="Podatnik"><etd:OsobaFizyczna><etd:NIP>{NIP_TESTOWY}</etd:NIP>'
    "</etd:OsobaFizyczna></Podmiot1>"
    "<PozycjeSzczegolowe><P_1>1</P_1></PozycjeSzczegolowe>"
    "<Pouczenia>1</Pouczenia></Deklaracja>"
).encode()


def _dane() -> DaneAutoryzujace:
    return DaneAutoryzujace(
        typ_identyfikatora="NIP",
        identyfikator=NIP_TESTOWY,
        imie=_IMIE,
        nazwisko=_NAZWISKO,
        data_urodzenia=_URODZONY,
        kwota=Decimal(_KWOTA),
    )


def _odpowiedz(operacja: str, status: int, opis: str, *, ref: str | None = _REF, upo: str | None = None) -> httpx.Response:
    elementy = ""
    if ref is not None:
        elementy += f"<ns:refId>{ref}</ns:refId>"
    if upo is not None:
        elementy += f"<ns:upo><![CDATA[{upo}]]></ns:upo>"
    elementy += f"<ns:status>{status}</ns:status><ns:statusOpis>{opis}</ns:statusOpis>"
    tresc = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
        f'<soapenv:Body><ns:{operacja}Response xmlns:ns="{_NS_BRAMKA}">{elementy}'
        f"</ns:{operacja}Response></soapenv:Body></soapenv:Envelope>"
    )
    return httpx.Response(200, content=tresc.encode(), headers={"Content-Type": "text/xml"})


class Atrapa:
    """Skrypt odpowiedzi bramki + zapis wszystkich żądań."""

    def __init__(self, wysylka: tuple[int, str], upo_kolejne: list[tuple[int, str, str | None]]):
        self.wysylka = wysylka
        self.upo_kolejne = list(upo_kolejne)
        self.zadania: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.zadania.append(request)
        if "sendUnsignDocument" in request.headers["SOAPAction"]:
            return _odpowiedz("sendUnsignDocument", *self.wysylka)
        assert "requestUPO" in request.headers["SOAPAction"]
        status, opis, upo = self.upo_kolejne.pop(0) if len(self.upo_kolejne) > 1 else self.upo_kolejne[0]
        return _odpowiedz("requestUPO", status, opis, ref=None, upo=upo)

    def klient(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def _przyjecie() -> Atrapa:
    return Atrapa(
        (301, "Dokument w trakcie przetwarzania"),
        [(301, "w trakcie", None), (200, "Przetwarzanie zakończone poprawnie, pobierz UPO", _UPO)],
    )


def _tresc_wyslana(atrapa: Atrapa) -> bytes:
    zadanie = next(z for z in atrapa.zadania if "sendUnsignDocument" in z.headers["SOAPAction"])
    korzen = etree.fromstring(zadanie.content)
    dokument = korzen.find(f".//{{{_NS_BRAMKA}}}document")
    assert dokument is not None and dokument.text
    return base64.b64decode(dokument.text)


# ---------------------------------------------------------------------------
# bramka: kontrakt SOAP
# ---------------------------------------------------------------------------


def test_wyslij_na_atrapie_sendunsign_potem_requestupo_zwraca_upo():
    atrapa = _przyjecie()
    numery: list[str | None] = []

    wynik = bramka.wyslij(
        _XML_ZEZNANIA,
        _dane(),
        srodowisko="test",
        client=atrapa.klient(),
        przy_numerze=lambda odp: numery.append(odp.ref_id),
        spij=lambda _s: None,
    )

    assert wynik.przyjete and wynik.status == 200 and wynik.ref_id == _REF
    assert wynik.upo_xml == _UPO.encode()
    assert numery == [_REF], "numer referencyjny musi być oddany zaraz po wysyłce"
    operacje = [z.headers["SOAPAction"] for z in atrapa.zadania]
    assert operacje == ['"urn:sendUnsignDocument"', '"urn:requestUPO"', '"urn:requestUPO"']
    assert all(str(z.url) == bramka.ADRES_TEST for z in atrapa.zadania)
    assert all(z.headers["Content-Type"].startswith("text/xml") for z in atrapa.zadania)
    zapytanie_upo = etree.fromstring(atrapa.zadania[1].content)
    assert zapytanie_upo.find(f".//{{{_NS_BRAMKA}}}refId").text == _REF  # type: ignore[union-attr]


def test_dokument_dostaje_dane_autoryzujace_jako_ostatni_element_w_kolejnosci_xsd():
    atrapa = _przyjecie()
    bramka.wyslij(
        _XML_ZEZNANIA, _dane(), srodowisko="test", client=atrapa.klient(), spij=lambda _s: None
    )

    korzen = etree.fromstring(_tresc_wyslana(atrapa))
    ostatni = korzen[-1]
    assert ostatni.tag == f"{{{_NS_PODPIS}}}DaneAutoryzujace"
    assert [(etree.QName(e).localname, e.text) for e in ostatni] == [
        ("NIP", NIP_TESTOWY),
        ("ImiePierwsze", _IMIE),
        ("Nazwisko", _NAZWISKO),
        ("DataUrodzenia", "1985-03-07"),
        ("Kwota", "12345.60"),
    ]
    assert etree.QName(korzen[-2]).localname == "Pouczenia", "reszta dokumentu bez zmian"


def test_kwota_zero_jest_wysylana_jawnie_jako_0_00():
    dane = DaneAutoryzujace("NIP", NIP_TESTOWY, _IMIE, _NAZWISKO, _URODZONY, Decimal("0"))
    wyslane = bramka.dolacz_dane_autoryzujace(_XML_ZEZNANIA, dane)
    assert b"<podp:Kwota>0.00</podp:Kwota>" in wyslane


@pytest.mark.parametrize("status", [302, 301, 303, 306])
def test_status_w_trakcie_po_wyczerpaniu_prob_zwraca_numer_a_nie_blad(status):
    atrapa = Atrapa((301, "w trakcie"), [(status, "w trakcie", None)])
    spania: list[float] = []

    wynik = bramka.wyslij(
        _XML_ZEZNANIA,
        _dane(),
        srodowisko="test",
        client=atrapa.klient(),
        spij=spania.append,
        proby=3,
        odstep_s=2.5,
    )

    assert wynik.w_trakcie and not wynik.przyjete and not wynik.odrzucone
    assert wynik.ref_id == _REF and wynik.status == status
    assert spania == [2.5, 2.5, 2.5], "czeka przed każdą próbą, także pierwszą"


def test_przed_pierwszym_requestupo_jest_jedno_czekanie():
    kolejnosc: list[str] = []
    atrapa = _przyjecie()

    def zapisuj(request: httpx.Request) -> httpx.Response:
        kolejnosc.append(request.headers["SOAPAction"])
        return atrapa(request)

    bramka.wyslij(
        _XML_ZEZNANIA,
        _dane(),
        srodowisko="test",
        client=httpx.Client(transport=httpx.MockTransport(zapisuj)),
        spij=lambda _s: kolejnosc.append("spij"),
    )
    assert kolejnosc == [
        '"urn:sendUnsignDocument"', "spij", '"urn:requestUPO"', "spij", '"urn:requestUPO"'
    ]


@pytest.mark.parametrize(
    ("status", "upo", "stan"),
    [
        (200, _UPO, "przyjete"),
        (200, None, "upo_niedostepne"),
        (301, None, "w_trakcie"),
        (399, None, "w_trakcie"),
        (401, None, "odrzucone"),
        (499, None, "odrzucone"),
        (100, None, "blad_zadania"),
        (101, None, "blad_zadania"),
        (102, None, "w_trakcie"),
        (300, None, None),
        (500, None, None),
    ],
)
def test_stany_wyniku_wedlug_specyfikacji_4_4_wykluczaja_sie(status, upo, stan):
    wynik = bramka.WynikBramki(
        _REF, status, "x", srodowisko="test", adres=bramka.ADRES_TEST,
        upo_xml=upo.encode() if upo else None,
    )
    stany = {
        n for n in ("przyjete", "upo_niedostepne", "w_trakcie", "odrzucone", "blad_zadania")
        if getattr(wynik, n)
    }
    assert stany == ({stan} if stan else set())


@pytest.mark.parametrize("status", [100, 101, 300])
def test_requestupo_1xx_i_300_koncza_odpytywanie_i_nie_sa_odrzuceniem(status):
    atrapa = Atrapa((301, "w trakcie"), [(status, "Błąd komunikatu", None)])
    wynik = bramka.wyslij(
        _XML_ZEZNANIA, _dane(), srodowisko="test", client=atrapa.klient(), spij=lambda _s: None
    )
    assert not wynik.odrzucone and not wynik.w_trakcie
    assert wynik.blad_zadania is (status < 200)
    assert len(atrapa.zadania) == 2, "jedno requestUPO, bez dalszego odpytywania"


def test_102_ponowne_zadanie_upo_odpytuje_dalej_az_upo_bedzie():
    """Spec 4.4.2: 102 = "Proszę o ponowne przesłanie żądania UPO", a nie błąd."""
    atrapa = Atrapa(
        (301, "w trakcie"),
        [(102, "Proszę o ponowne przesłanie żądania UPO", None), (200, "pobierz UPO", _UPO)],
    )
    wynik = bramka.wyslij(
        _XML_ZEZNANIA, _dane(), srodowisko="test", client=atrapa.klient(), spij=lambda _s: None
    )
    assert wynik.przyjete and len(atrapa.zadania) == 3


def test_200_bez_upo_odpytuje_dalej_az_upo_bedzie():
    atrapa = Atrapa(
        (301, "w trakcie"), [(200, "pobierz UPO", None), (200, "pobierz UPO", _UPO)]
    )
    wynik = bramka.wyslij(
        _XML_ZEZNANIA, _dane(), srodowisko="test", client=atrapa.klient(), spij=lambda _s: None
    )
    assert wynik.przyjete and len(atrapa.zadania) == 3


def test_blad_sieci_w_odpytywaniu_po_wysylce_oddaje_numer_referencyjny():
    atrapa = _przyjecie()

    def pada_przy_upo(request: httpx.Request) -> httpx.Response:
        if "requestUPO" in request.headers["SOAPAction"]:
            raise httpx.ReadTimeout("cisza")
        return atrapa(request)

    with pytest.raises(OdpytywanieUPOError) as blad:
        bramka.wyslij(
            _XML_ZEZNANIA,
            _dane(),
            srodowisko="test",
            client=httpx.Client(transport=httpx.MockTransport(pada_przy_upo)),
            spij=lambda _s: None,
        )
    assert blad.value.ref_id == _REF and blad.value.srodowisko == "test"
    assert _REF in str(blad.value) and "edeklaracje status" in str(blad.value)
    assert isinstance(blad.value, DeklaracjeError)


@pytest.mark.parametrize(
    ("status", "opis"),
    [
        (401, "Weryfikacja negatywna - dokument niezgodny ze schematem xsd"),
        (412, "niezgodność danych autoryzujących z danymi w dokumencie"),
        (414, "błąd w danych autoryzujących"),
        (400, "Przetwarzanie dokumentu zakończone błędem"),
    ],
)
def test_status_4xx_to_odrzucenie_z_kodem_i_opisem(status, opis):
    atrapa = Atrapa((301, "w trakcie"), [(status, opis, None)])

    wynik = bramka.wyslij(
        _XML_ZEZNANIA, _dane(), srodowisko="test", client=atrapa.klient(), spij=lambda _s: None
    )

    assert wynik.odrzucone and not wynik.przyjete and wynik.upo_xml is None
    assert (wynik.status, wynik.status_opis) == (status, opis)


@pytest.mark.parametrize("status", [100, 101, 400, 412])
def test_odrzucenie_samej_wysylki_to_blad_bramki(status):
    atrapa = Atrapa((status, "Błędny komunikat SOAP"), [(200, "x", _UPO)])
    with pytest.raises(DeklaracjeError, match=str(status)):
        bramka.wyslij(
            _XML_ZEZNANIA, _dane(), srodowisko="test", client=atrapa.klient(), spij=lambda _s: None
        )
    assert len(atrapa.zadania) == 1, "po odrzuconej wysyłce nie pyta o UPO"


def test_soap_fault_i_nie_xml_to_czytelny_blad_bez_tresci_dokumentu():
    def fault(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            content=(
                '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
                "<soapenv:Body><soapenv:Fault><faultcode>Server</faultcode>"
                "<faultstring>awaria bramki</faultstring></soapenv:Fault></soapenv:Body>"
                "</soapenv:Envelope>"
            ).encode(),
        )

    klient = httpx.Client(transport=httpx.MockTransport(fault))
    with pytest.raises(DeklaracjeError, match="awaria bramki"):
        bramka.wyslij(_XML_ZEZNANIA, _dane(), srodowisko="test", client=klient)

    smieci = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(502, content=b"<html>x"))
    )
    with pytest.raises(DeklaracjeError, match="nie jest XML"):
        bramka.wyslij(_XML_ZEZNANIA, _dane(), srodowisko="test", client=smieci)


def test_blad_polaczenia_nie_ujawnia_adresu_ani_danych():
    def pada(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("brak sieci")

    klient = httpx.Client(transport=httpx.MockTransport(pada))
    with pytest.raises(DeklaracjeError) as blad:
        bramka.wyslij(_XML_ZEZNANIA, _dane(), srodowisko="test", client=klient)
    assert "ConnectError" in str(blad.value)
    assert _NAZWISKO not in str(blad.value)


def test_sprawdz_status_jedno_zapytanie():
    atrapa = _przyjecie()
    wynik = bramka.sprawdz_status(_REF, srodowisko="test", client=atrapa.klient())
    assert wynik.status == 301 and wynik.ref_id == _REF and len(atrapa.zadania) == 1


# ---------------------------------------------------------------------------
# produkcja odmówiona (K: twarda odmowa w kodzie)
# ---------------------------------------------------------------------------


class _NigdyNieWolaj:
    """Transport, który po jakimkolwiek żądaniu przewraca test."""

    def __init__(self) -> None:
        self.wywolania = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.wywolania += 1
        raise AssertionError(f"połączenie mimo odmowy produkcji: {request.url}")


@pytest.mark.parametrize("srodowisko", ["prod", "produkcja", "", "TEST"])
def test_srodowisko_inne_niz_testowe_odmowa_przed_jakimkolwiek_polaczeniem(srodowisko):
    straznik = _NigdyNieWolaj()
    klient = httpx.Client(transport=httpx.MockTransport(straznik))

    with pytest.raises(DeklaracjeError, match="NIE wyśle"):
        bramka.wyslij(_XML_ZEZNANIA, _dane(), srodowisko=srodowisko, client=klient)
    with pytest.raises(DeklaracjeError):
        bramka.sprawdz_status(_REF, srodowisko=srodowisko, client=klient)

    assert straznik.wywolania == 0


def test_klient_nie_ma_jak_wyslac_pod_adres_produkcyjny():
    """Produkcja nie ma adresu w `ADRESY`; test idzie pod `ADRES_TEST`, a
    wynik mówi, dokąd poszło żądanie."""
    assert "test-bramka.edeklaracje.gov.pl" in bramka.ADRES_TEST
    assert bramka.ADRESY["prod"] is None
    atrapa = _przyjecie()
    wynik = bramka.wyslij(
        _XML_ZEZNANIA, _dane(), srodowisko="test", client=atrapa.klient(), spij=lambda _s: None
    )
    assert {z.url.host for z in atrapa.zadania} == {"test-bramka.edeklaracje.gov.pl"}
    assert (wynik.srodowisko, wynik.adres) == ("test", bramka.ADRES_TEST)


def test_samo_przestawienie_srodowiska_dozwolonego_na_prod_dalej_odmawia(
    tmp_path, conn, plik_xml, monkeypatch
):
    """Przed poprawką program wysłałby wtedy na test i zapisał
    testowe UPO jako złożenie produkcyjne."""
    monkeypatch.setattr(bramka, "SRODOWISKO_DOZWOLONE", "prod")
    straznik = _NigdyNieWolaj()
    klient = httpx.Client(transport=httpx.MockTransport(straznik))

    with pytest.raises(DeklaracjeError):
        bramka.wyslij(_XML_ZEZNANIA, _dane(), srodowisko="prod", client=klient)
    atrapa = _przyjecie()
    atrapa.klient = lambda: httpx.Client(transport=httpx.MockTransport(straznik))  # type: ignore[method-assign]
    with pytest.raises(DeklaracjeError):
        _wyslij(_cfg(tmp_path), conn, plik_xml, atrapa, srodowisko="prod", okres="2026")

    assert straznik.wywolania == 0
    assert _zdarzenia(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# dokument i dane autoryzujące
# ---------------------------------------------------------------------------


def test_dokument_juz_z_danymi_autoryzujacymi_odrzucony():
    z_danymi = bramka.dolacz_dane_autoryzujace(_XML_ZEZNANIA, _dane())
    with pytest.raises(DeklaracjeError, match="już element DaneAutoryzujace"):
        bramka.dolacz_dane_autoryzujace(z_danymi, _dane())


def test_zly_korzen_i_nie_xml_odrzucone():
    with pytest.raises(DeklaracjeError, match="Deklaracja"):
        bramka.dolacz_dane_autoryzujace(b"<Inny/>", _dane())
    with pytest.raises(DeklaracjeError, match="poprawnym XML"):
        bramka.dolacz_dane_autoryzujace(b"to nie xml", _dane())


def test_nip_dokumentu_rozny_od_autoryzujacego_odrzucony_przed_wyslaniem():
    inny = DaneAutoryzujace("NIP", "1234563218", _IMIE, _NAZWISKO, _URODZONY, Decimal("0"))
    with pytest.raises(DeklaracjeError, match="412"):
        bramka.dolacz_dane_autoryzujace(_XML_ZEZNANIA, inny)


def _xml_z_osoba(imie: str, nazwisko: str, urodzony: str) -> bytes:
    return _XML_ZEZNANIA.replace(
        f"<etd:NIP>{NIP_TESTOWY}</etd:NIP>".encode(),
        (
            f"<etd:NIP>{NIP_TESTOWY}</etd:NIP><etd:ImiePierwsze>{imie}</etd:ImiePierwsze>"
            f"<etd:Nazwisko>{nazwisko}</etd:Nazwisko><etd:DataUrodzenia>{urodzony}</etd:DataUrodzenia>"
        ).encode(),
    )


@pytest.mark.parametrize(
    ("xml_osoby", "pole"),
    [
        (("Inny", _NAZWISKO, "1985-03-07"), "ImiePierwsze"),
        ((_IMIE, "Innyński", "1985-03-07"), "Nazwisko"),
        ((_IMIE, _NAZWISKO, "1985-03-08"), "DataUrodzenia"),
    ],
)
def test_osoba_w_podmiot1_rozna_od_autoryzujacej_odmowa_z_nazwa_pola(xml_osoby, pole):
    with pytest.raises(DeklaracjeError, match=f"Pole {pole} w Podmiot1") as blad:
        bramka.dolacz_dane_autoryzujace(_xml_z_osoba(*xml_osoby), _dane())
    assert "Inny" not in str(blad.value) and "1985" not in str(blad.value)


def test_osoba_w_podmiot1_zgodna_z_autoryzujaca_przechodzi():
    wyslane = bramka.dolacz_dane_autoryzujace(
        _xml_z_osoba(_IMIE, _NAZWISKO, "1985-03-07"), _dane()
    )
    assert b"DaneAutoryzujace" in wyslane


def test_xxe_w_dokumencie_nie_czyta_plikow(tmp_path):
    sekret = tmp_path / "sekret.txt"
    sekret.write_text("TAJNE", encoding="utf-8")
    xml = (
        f'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "{sekret.as_uri()}">]>'
        "<Deklaracja><Naglowek>&x;</Naglowek></Deklaracja>"
    ).encode()
    wyslane = bramka.dolacz_dane_autoryzujace(xml, _dane())
    assert b"TAJNE" not in wyslane


@pytest.mark.parametrize(
    "zmiana",
    [
        {"identyfikator": "12345"},
        {"identyfikator": "0123456789"},
        {"imie": ""},
        {"imie": "x" * 31},
        {"nazwisko": "x" * 82},
        {"data_urodzenia": date(1899, 12, 31)},
        {"kwota": Decimal("-1")},
        {"kwota": Decimal("1.005")},
        {"kwota": Decimal("NaN")},
        {"kwota": Decimal("Infinity")},
        {"kwota": Decimal("-Infinity")},
        {"kwota": Decimal("1e999")},
        {"kwota": Decimal("123456789012345.67")},
    ],
)
def test_dane_autoryzujace_lamiace_xsd_odrzucone_bez_wartosci_w_komunikacie(zmiana):
    pola = dict(
        typ_identyfikatora="NIP",
        identyfikator=NIP_TESTOWY,
        imie=_IMIE,
        nazwisko=_NAZWISKO,
        data_urodzenia=_URODZONY,
        kwota=Decimal(_KWOTA),
    )
    pola.update(zmiana)
    with pytest.raises(NieprawidloweDaneError) as blad:
        DaneAutoryzujace(**pola)  # type: ignore[arg-type]
    for wartosc in zmiana.values():
        if isinstance(wartosc, str) and wartosc:
            assert wartosc not in str(blad.value)


def test_repr_i_str_danych_autoryzujacych_sa_zamaskowane():
    dane = _dane()
    for tekst in (repr(dane), str(dane), f"{dane}", f"{[dane]}"):
        for wartosc in (_IMIE, _NAZWISKO, _KWOTA, "1985", NIP_TESTOWY):
            assert wartosc not in tekst


def test_rok_kwoty_autoryzujacej_to_rok_skladania_minus_dwa():
    assert bramka.rok_kwoty_autoryzujacej(2027) == 2025
    assert bramka.rok_kwoty_autoryzujacej(2026) == 2024


# ---------------------------------------------------------------------------
# usługi: dziennik, UPO, rejestr złożeń
# ---------------------------------------------------------------------------


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": NIP_TESTOWY, "nazwa": "Testowa", "forma_prawna": "jdg"},
            "podatnik": {"imie": _IMIE, "nazwisko": _NAZWISKO, "data_urodzenia": _URODZONY},
            "sciezki": {"biezace": str(tmp_path / "biezace")},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def plik_xml(tmp_path) -> Path:
    katalog = tmp_path / "biezace" / "2027" / "deklaracje"
    katalog.mkdir(parents=True)
    plik = katalog / "PIT-36L_2026.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    return plik


def _wyslij(cfg, conn, plik, atrapa, **kw):
    return uslugi_edeklaracje.wyslij_zeznanie(
        cfg,
        conn,
        plik,
        kontekst=kontekst_testowy("test edeklaracje"),
        kwota_przychodu=kw.pop("kwota_przychodu", _KWOTA),
        client=atrapa.klient(),
        spij=lambda _s: None,
        teraz=datetime(2027, 4, 20, 10, 30),
        **kw,
    )


def _zdarzenia(conn) -> list[tuple[str, dict]]:
    wiersze = conn.execute(
        "SELECT operacja, dane_po FROM dziennik_zdarzen WHERE operacja LIKE 'edeklaracje_%' ORDER BY id"
    ).fetchall()
    return [(o, json.loads(d)) for o, d in wiersze]


def test_wysylka_testowa_zapisuje_upo_obok_xml_i_dziennik_ale_nie_zlozenie(tmp_path, conn, plik_xml):
    wynik = _wyslij(_cfg(tmp_path), conn, plik_xml, _przyjecie(), okres="2026")

    assert wynik.przyjete and not wynik.odnotowano_zlozenie
    assert wynik.sciezka_upo == plik_xml.with_name(f"PIT-36L_2026-UPO-test-{_REF}.xml")
    assert wynik.sciezka_upo.read_bytes() == _UPO.encode()
    assert [o for o, _ in _zdarzenia(conn)] == [
        "edeklaracje_wysylka_rozpoczeta",
        "edeklaracje_numer_referencyjny",
        "edeklaracje_wynik",
    ]
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM v_zlozenie").fetchone()[0] == 0


def test_dziennik_i_pliki_nie_zawieraja_danych_autoryzujacych(tmp_path, conn, plik_xml):
    _wyslij(_cfg(tmp_path), conn, plik_xml, _przyjecie())

    caly_dziennik = json.dumps(_zdarzenia(conn), ensure_ascii=False)
    caly_dziennik += " ".join(
        str(w) for w in conn.execute("SELECT * FROM dziennik_zdarzen").fetchall()
    )
    for wartosc in (_IMIE, _NAZWISKO, _KWOTA, "1985-03-07", "12345.6"):
        assert wartosc not in caly_dziennik
    assert plik_xml.read_bytes() == _XML_ZEZNANIA, "plik zeznania nie dostaje DaneAutoryzujace"
    for plik in plik_xml.parent.iterdir():
        assert b"DaneAutoryzujace" not in plik.read_bytes()


def test_zdarzenie_rozpoczecia_ma_sha256_wyslanego_pliku(tmp_path, conn, plik_xml):
    import hashlib

    _wyslij(_cfg(tmp_path), conn, plik_xml, _przyjecie())
    rozpoczeta = _zdarzenia(conn)[0][1]
    assert rozpoczeta["sha256_pliku"] == hashlib.sha256(_XML_ZEZNANIA).hexdigest()
    assert rozpoczeta["srodowisko"] == "test"


def test_odrzucenie_przez_bramke_nie_zapisuje_upo_i_zostawia_wynik_w_dzienniku(tmp_path, conn, plik_xml):
    atrapa = Atrapa((301, "w trakcie"), [(412, "niezgodność danych autoryzujących", None)])
    wynik = _wyslij(_cfg(tmp_path), conn, plik_xml, atrapa)

    assert wynik.odrzucone and wynik.sciezka_upo is None
    assert [p.name for p in plik_xml.parent.iterdir()] == ["PIT-36L_2026.xml"]
    o, dane = _zdarzenia(conn)[-1]
    assert o == "edeklaracje_wynik" and dane["status"] == 412 and dane["przyjete"] is False


def test_wysylka_w_trakcie_zostawia_numer_referencyjny_w_dzienniku(tmp_path, conn, plik_xml):
    atrapa = Atrapa((301, "w trakcie"), [(302, "wstępnie przetworzony", None)])
    uslugi_edeklaracje.wyslij_zeznanie(
        _cfg(tmp_path),
        conn,
        plik_xml,
        kontekst=kontekst_testowy(),
        kwota_przychodu="0",
        client=atrapa.klient(),
        spij=lambda _s: None,
    )
    numer = [d for o, d in _zdarzenia(conn) if o == "edeklaracje_numer_referencyjny"]
    assert numer == [{"srodowisko": "test", "ref_id": _REF, "status": 301}]


def test_status_zeznania_zapisuje_upo_gdy_bramka_juz_je_wydala(tmp_path, conn, plik_xml):
    atrapa = Atrapa((301, "x"), [(200, "pobierz UPO", _UPO)])
    wynik = uslugi_edeklaracje.sprawdz_status_zeznania(
        conn, _REF, plik_xml, kontekst=kontekst_testowy(), client=atrapa.klient()
    )
    assert wynik.przyjete and wynik.sciezka_upo is not None and wynik.sciezka_upo.exists()
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


def test_status_dla_innego_numeru_tego_samego_pliku_nie_nadpisuje_upo(tmp_path, conn, plik_xml):
    """Numer referencyjny jest w nazwie pliku UPO."""
    drugi_ref = "aa" * 16
    for ref, tresc in ((_REF, _UPO), (drugi_ref, _UPO.replace("true", "false"))):
        atrapa = Atrapa((301, "x"), [(200, "pobierz UPO", tresc)])
        uslugi_edeklaracje.sprawdz_status_zeznania(
            conn, ref, plik_xml, kontekst=kontekst_testowy(), client=atrapa.klient()
        )
    pierwszy = plik_xml.with_name(f"PIT-36L_2026-UPO-test-{_REF}.xml")
    drugi = plik_xml.with_name(f"PIT-36L_2026-UPO-test-{drugi_ref}.xml")
    assert pierwszy.read_bytes() == _UPO.encode()
    assert drugi.read_bytes() == _UPO.replace("true", "false").encode()


@pytest.mark.parametrize("numer", ["../x", "a/b", "a\\b", "", "x" * 65])
def test_numer_referencyjny_spoza_wzorca_odmowa_przed_siecia(tmp_path, conn, plik_xml, numer):
    straznik = _NigdyNieWolaj()
    with pytest.raises(DeklaracjeError, match="Numer referencyjny"):
        uslugi_edeklaracje.sprawdz_status_zeznania(
            conn, numer, plik_xml, kontekst=kontekst_testowy(),
            client=httpx.Client(transport=httpx.MockTransport(straznik)),
        )
    assert straznik.wywolania == 0


def test_blad_sieci_w_odpytywaniu_zostawia_numer_w_dzienniku(tmp_path, conn, plik_xml):
    atrapa = _przyjecie()

    def pada_przy_upo(request: httpx.Request) -> httpx.Response:
        if "requestUPO" in request.headers["SOAPAction"]:
            raise httpx.ConnectError("brak sieci")
        return atrapa(request)

    atrapa_klient = httpx.Client(transport=httpx.MockTransport(pada_przy_upo))
    with pytest.raises(uslugi_edeklaracje.OdpytywanieUPOError) as blad:
        uslugi_edeklaracje.wyslij_zeznanie(
            _cfg(tmp_path), conn, plik_xml, kontekst=kontekst_testowy(),
            kwota_przychodu="0", client=atrapa_klient, spij=lambda _s: None,
        )
    assert blad.value.ref_id == _REF
    o, dane = _zdarzenia(conn)[-1]
    assert o == "edeklaracje_odpytywanie_przerwane"
    assert dane["ref_id"] == _REF and dane["srodowisko"] == "test"
    assert "ConnectError" in dane["przyczyna"]


def test_blad_zapisu_upo_nie_zostawia_w_dzienniku_sciezki_do_nieistniejacego_pliku(
    tmp_path, conn, plik_xml, monkeypatch
):
    """UPO zapisuje `zapisz_atomowo` PRZED zdarzeniem w dzienniku. Pełny dysk w tym zapisie daje
    `sciezka_upo` = None i taki sam wpis w dzienniku, a wynik bramki zostaje.

    Przed zmianą test podmieniał `Path.write_bytes`, którego zapis UPO już nie używa: na tym kodzie
    UPO zapisuje się normalnie, `sciezka_upo` nie jest None i asercja `is None` pada."""

    def pelny_dysk(sciezka: Path, bajty: bytes, **_: object) -> None:
        if "-UPO-" in sciezka.name:
            raise OSError(28, "No space left on device")
        raise AssertionError(f"inny zapis niespodziewany: {sciezka}")

    monkeypatch.setattr(uslugi_edeklaracje, "zapisz_atomowo", pelny_dysk)
    wynik = _wyslij(_cfg(tmp_path), conn, plik_xml, _przyjecie())

    assert wynik.przyjete and wynik.sciezka_upo is None
    assert wynik.blad_zapisu_upo is not None and "No space" in wynik.blad_zapisu_upo
    o, dane = _zdarzenia(conn)[-1]
    assert o == "edeklaracje_wynik" and dane["sciezka_upo"] is None
    assert dane["przyjete"] is True and "No space" in dane["blad_zapisu_upo"]
    assert [p.name for p in plik_xml.parent.iterdir()] == ["PIT-36L_2026.xml"]


def test_kwota_autoryzujaca_domyslnie_z_konfiguracji_dla_roku_kwoty(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["jpk"] = {"kwota_przychodu_2024": "777.10", "kwota_przychodu_2025": "1234.50"}
    dane = uslugi_edeklaracje.dane_autoryzujace_z_konfiguracji(cfg, None, rok_skladania=2026)
    assert dane.kwota == Decimal("777.10")
    dane = uslugi_edeklaracje.dane_autoryzujace_z_konfiguracji(cfg, None, rok_skladania=2027)
    assert dane.kwota == Decimal("1234.50")
    argument = uslugi_edeklaracje.dane_autoryzujace_z_konfiguracji(cfg, "5", rok_skladania=2027)
    assert argument.kwota == Decimal("5")


def test_kwota_autoryzujaca_brak_klucza_roku_kwoty_nazywa_ten_klucz(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["jpk"] = {"kwota_przychodu_2024": "777.10"}
    with pytest.raises(KonfiguracjaError, match="kwota_przychodu_2025"):
        uslugi_edeklaracje.dane_autoryzujace_z_konfiguracji(cfg, None, rok_skladania=2027)


def test_kwota_autoryzujaca_brak_w_konfiguracji_to_blad_nie_zero(tmp_path):

    with pytest.raises(KonfiguracjaError, match="kwota_przychodu_2024"):
        uslugi_edeklaracje.dane_autoryzujace_z_konfiguracji(
            _cfg(tmp_path), None, rok_skladania=2026
        )


@pytest.mark.parametrize("kwota", ["NaN", "Infinity", "1e999", "-0.01"])
def test_kwota_z_tekstu_spoza_zakresu_to_wlasny_blad_walidacji(tmp_path, kwota):
    with pytest.raises(NieprawidloweDaneError, match="Pole Kwota"):
        uslugi_edeklaracje.dane_autoryzujace_z_konfiguracji(
            _cfg(tmp_path), kwota, rok_skladania=2027
        )


def test_walidacja_przed_zapisem_zly_dokument_i_dane_nie_zostawiaja_sladu(tmp_path, conn, plik_xml):
    cfg = _cfg(tmp_path)
    straznik = _NigdyNieWolaj()
    atrapa = Atrapa((301, "x"), [(200, "x", _UPO)])
    atrapa.klient = lambda: httpx.Client(transport=httpx.MockTransport(straznik))  # type: ignore[method-assign]

    plik_xml.write_bytes(b"<Inny/>")
    with pytest.raises(DeklaracjeError):
        _wyslij(cfg, conn, plik_xml, atrapa)
    plik_xml.write_bytes(_XML_ZEZNANIA)
    with pytest.raises(NieprawidloweDaneError):
        _wyslij(cfg, conn, plik_xml, atrapa, kwota_przychodu="abc")
    with pytest.raises(DeklaracjeError, match="odczytać"):
        _wyslij(cfg, conn, plik_xml.with_name("brak.xml"), atrapa)

    assert straznik.wywolania == 0
    assert _zdarzenia(conn) == []


def test_data_urodzenia_zacytowana_w_toml_jako_tekst_tez_dziala(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["podatnik"]["data_urodzenia"] = "1985-03-07"
    dane = uslugi_edeklaracje.dane_autoryzujace_z_konfiguracji(cfg, "12,5", rok_skladania=2027)
    assert dane.data_urodzenia == _URODZONY and dane.kwota == Decimal("12.5")


def test_odmowa_produkcji_w_uslugach_przed_dziennikiem_i_siecia(tmp_path, conn, plik_xml):
    straznik = _NigdyNieWolaj()
    atrapa = _przyjecie()
    atrapa.klient = lambda: httpx.Client(transport=httpx.MockTransport(straznik))  # type: ignore[method-assign]

    with pytest.raises(DeklaracjeError):
        _wyslij(_cfg(tmp_path), conn, plik_xml, atrapa, srodowisko="prod", okres="2026")
    with pytest.raises(DeklaracjeError):
        uslugi_edeklaracje.sprawdz_status_zeznania(
            conn, _REF, plik_xml, kontekst=kontekst_testowy(), srodowisko="prod", okres="2026"
        )

    assert straznik.wywolania == 0
    assert _zdarzenia(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


# --- gałąź produkcyjna: wyłączona w kodzie, sprawdzana
# --- przez tymczasowe zdjęcie odmowy w teście, na atrapie ----------------


@pytest.fixture
def produkcja_wlaczona_w_tescie(monkeypatch):
    """Obie zmiany, których wymaga włączenie produkcji (patrz `ADRESY`)."""
    monkeypatch.setattr(bramka, "SRODOWISKO_DOZWOLONE", "prod")
    monkeypatch.setitem(bramka.ADRESY, "prod", bramka.ADRES_PROD)


def test_galaz_produkcyjna_przyjete_tworzy_wpis_zlozenia_z_upo(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie
):
    atrapa = _przyjecie()
    wynik = _wyslij(_cfg(tmp_path), conn, plik_xml, atrapa, srodowisko="prod", okres="2026")

    assert {z.url.host for z in atrapa.zadania} == {"bramka.e-deklaracje.mf.gov.pl"}
    assert wynik.odnotowano_zlozenie and wynik.sciezka_upo is not None
    wiersz = conn.execute(
        "SELECT kanal, rodzaj, okres, identyfikator, zlozono, status, zrodlo, sciezka_potwierdzenia, uwagi "
        "FROM zlozenie"
    ).fetchall()
    assert wiersz == [
        (
            "edeklaracje",
            "PIT-36L",
            "2026",
            _REF,
            "2027-04-20 10:30",
            "przyjete",
            "program",
            str(wynik.sciezka_upo),
            None,
        )
    ]
    assert wynik.sciezka_upo.name == f"PIT-36L_2026-UPO-prod-{_REF}.xml"
    # Ścieżka D (migracja 0049): skrót pliku z dysku, bez danych autoryzujących.
    assert conn.execute("SELECT sha256_pliku FROM zlozenie").fetchone()[0] == (
        hashlib.sha256(plik_xml.read_bytes()).hexdigest()
    )


@pytest.mark.parametrize("co_z_plikiem", ["podmiana", "usuniecie"])
def test_skrot_w_rejestrze_z_wyslanych_bajtow_nie_z_dysku(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie, co_z_plikiem
):
    """Plik zmienia się albo znika w czasie odpytywania o UPO (`spij`):
    wiersz rejestru ma skrót bajtów, które poszły do bramki."""
    wyslane = hashlib.sha256(plik_xml.read_bytes()).hexdigest()

    def zmien_plik(_s):
        if co_z_plikiem == "podmiana":
            plik_xml.write_bytes(b"<inny/>")
        else:
            plik_xml.unlink(missing_ok=True)

    wynik = uslugi_edeklaracje.wyslij_zeznanie(
        _cfg(tmp_path),
        conn,
        plik_xml,
        kontekst=kontekst_testowy("test edeklaracje"),
        kwota_przychodu=_KWOTA,
        client=_przyjecie().klient(),
        spij=zmien_plik,
        teraz=datetime(2027, 4, 20, 10, 30),
        srodowisko="prod",
        okres="2026",
    )

    assert wynik.odnotowano_zlozenie
    assert conn.execute("SELECT sha256_pliku FROM zlozenie").fetchone()[0] == wyslane


def test_wpis_zlozenia_uzupelniony_przez_sprawdzenie_po_przerwaniu(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie, monkeypatch
):
    """Dokument przyjęty, zapis rejestru pada po odpowiedzi urzędu. Wysyłka kończy się błędem, a
    `sprawdz_status_zeznania` ma uzupełnić wiersz. Wiersz dostaje `zlozono` z wysyłki (2027-04-20 10:30),
    a nie z chwili sprawdzenia (2027-04-21 09:00), oraz skrót bajtów, które poszły do bramki.

    Przed poprawką wiersza nie ma po sprawdzeniu: `sprawdz_status_zeznania` nic nie dopisuje, więc lista
    wierszy zlozenie jest pusta, a nie jednoelementowa. Po poprawce: jeden wiersz `przyjete`."""
    with monkeypatch.context() as zlamany:

        def awaria_rejestru(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("zapis rejestru nie powiódł się")

        zlamany.setattr(uslugi_zlozenia, "odnotuj", awaria_rejestru)
        with pytest.raises(RuntimeError, match="zapis rejestru"):
            _wyslij(_cfg(tmp_path), conn, plik_xml, _przyjecie(), srodowisko="prod", okres="2026")

    wynik = uslugi_edeklaracje.sprawdz_status_zeznania(
        conn,
        _REF,
        plik_xml,
        kontekst=kontekst_testowy("test edeklaracje"),
        srodowisko="prod",
        okres="2026",
        teraz=datetime(2027, 4, 21, 9, 0),
        client=Atrapa((301, "w trakcie"), [(200, "Przetwarzanie zakończone poprawnie", _UPO)]).klient(),
    )

    assert wynik.odnotowano_zlozenie
    assert conn.execute(
        "SELECT rodzaj, okres, zlozono, status, sha256_pliku FROM zlozenie"
    ).fetchall() == [
        (
            "PIT-36L",
            "2026",
            "2027-04-20 10:30",
            "przyjete",
            hashlib.sha256(plik_xml.read_bytes()).hexdigest(),
        )
    ]


def _wiersz_zlozenia_bez_potwierdzenia(conn, status: str = "wyslane") -> None:
    """Wiersz rejestru dopisany przed UPO (np. przerwanie po wysyłce): bez ścieżki potwierdzenia."""
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo, identyfikator) "
        "VALUES ('edeklaracje', 'PIT-36L', '2026', '2027-04-20 10:30', ?, 'program', ?)",
        (status, _REF),
    )


def _sprawdz_status_prod(tmp_path, conn, plik_xml):
    return uslugi_edeklaracje.sprawdz_status_zeznania(
        conn,
        _REF,
        plik_xml,
        kontekst=kontekst_testowy("test edeklaracje"),
        srodowisko="prod",
        okres="2026",
        teraz=datetime(2027, 4, 21, 9, 0),
        client=Atrapa((301, "w trakcie"), [(200, "Przetwarzanie zakończone poprawnie", _UPO)]).klient(),
    )


def test_status_przyjete_uzupelnia_pusta_sciezke_potwierdzenia(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie
):
    """Wiersz `wyslane` bez ścieżki. Sprawdzenie statusu zmienia status na `przyjete` i wpisuje ścieżkę UPO
    z tego sprawdzenia; wierszy nadal jest jeden.

    Przed poprawką status się zmienia, a `sciezka_potwierdzenia` zostaje NULL: asercja na wierszu
    `[("przyjete", ścieżka)]` pada. Po poprawce ścieżka równa się `sciezka_upo` wyniku."""
    _wiersz_zlozenia_bez_potwierdzenia(conn)

    wynik = _sprawdz_status_prod(tmp_path, conn, plik_xml)

    assert wynik.sciezka_upo is not None and wynik.odnotowano_zlozenie
    assert conn.execute("SELECT status, sciezka_potwierdzenia FROM zlozenie").fetchall() == [
        ("przyjete", str(wynik.sciezka_upo))
    ]


def test_status_nie_nadpisuje_istniejacej_sciezki_potwierdzenia(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie
):
    """Wiersz już ma ścieżkę potwierdzenia: sprawdzenie statusu zmienia tylko status, ścieżki nie rusza.
    Test strzeże warunku „jeżeli wcześniej była pusta”; na starym kodzie przechodzi, bo stary kod nie
    dotykał ścieżki wcale."""
    _wiersz_zlozenia_bez_potwierdzenia(conn)
    conn.execute("UPDATE zlozenie SET sciezka_potwierdzenia = ?", ("/dane/stare-UPO.xml",))

    _sprawdz_status_prod(tmp_path, conn, plik_xml)

    assert conn.execute("SELECT sciezka_potwierdzenia FROM zlozenie").fetchone()[0] == "/dane/stare-UPO.xml"


def test_status_odrzucony_nie_wraca_na_przyjete(tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie):
    """Wiersz ustawiony ręcznie na `odrzucone` (korekta pomyłkowego wpisu) nie wraca na `przyjete` z UPO
    sprawdzenia. Status zmienia się tylko z `wyslane`. Przed poprawką status zmienia się na `przyjete`,
    więc asercja `== "odrzucone"` pada."""
    _wiersz_zlozenia_bez_potwierdzenia(conn, status="odrzucone")

    _sprawdz_status_prod(tmp_path, conn, plik_xml)

    assert conn.execute("SELECT status FROM zlozenie").fetchall() == [("odrzucone",)]


def test_niepelna_wysylka_w_dzienniku_odmawia_przed_zapisem_upo(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie
):
    """Wysyłka w dzienniku bez `zlozono` (dane sprzed poprawki albo uszkodzone) i bez wiersza rejestru.
    Sprawdzenie statusu ma odmówić zdaniem dla człowieka PRZED zapisem: nie ma pliku UPO, zdarzenia
    `edeklaracje_wynik` ani wiersza `zlozenie`. Przed poprawką nie ma odmowy: asercja `pytest.raises`
    pada, bo wynik i UPO zapisują się po cichu, a wiersz rejestru nie powstaje."""
    wynik = _wyslij(_cfg(tmp_path), conn, plik_xml, _przyjecie(), srodowisko="prod", okres="2026")
    upo = wynik.sciezka_upo
    assert upo is not None
    upo.unlink()
    conn.execute("DELETE FROM zlozenie")
    conn.execute(
        "UPDATE dziennik_zdarzen SET dane_po = json_remove(dane_po, '$.zlozono') "
        "WHERE operacja = 'edeklaracje_wysylka_rozpoczeta'"
    )
    conn.commit()
    wynikow_przed = conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'edeklaracje_wynik'"
    ).fetchone()[0]

    with pytest.raises(DeklaracjeError, match="pola: zlozono") as blad:
        _sprawdz_status_prod(tmp_path, conn, plik_xml)

    # Przed poprawką komunikat każe „uzupełnić dziennik”, a takiego polecenia nie ma. Po poprawce podaje
    # polecenie, które dopisuje wiersz rejestru; wtedy kolejne sprawdzenie przechodzi.
    assert f"zlozenia dodaj --kanal edeklaracje --identyfikator {_REF}" in str(blad.value)
    assert not upo.exists()
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'edeklaracje_wynik'"
    ).fetchone()[0] == wynikow_przed
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


def test_wynik_z_testu_nie_staje_sie_zlozeniem_nawet_przy_prod_w_argumencie(conn):
    """Zapis złożenia patrzy na środowisko z wyniku bramki."""
    testowy = bramka.WynikBramki(
        _REF, 200, "x", srodowisko="test", adres=bramka.ADRES_TEST, upo_xml=_UPO.encode()
    )
    with pytest.raises(DeklaracjeError, match="nie jest złożeniem"):
        uslugi_edeklaracje._odnotuj_zlozenie(
            conn, kontekst_testowy(), wynik=testowy, ref_id=_REF, sciezka_upo=None,
            sha256_pliku=None,
            rodzaj="PIT-36L", okres="2026", teraz=datetime(2027, 4, 20),
        )
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0


def test_galaz_produkcyjna_blad_zapisu_upo_dalej_tworzy_wpis_zlozenia(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie, monkeypatch
):
    prawdziwy = core_pliki.zapisz_atomowo

    def pelny_dysk(sciezka: Path, bajty: bytes, **kwargs: object) -> None:
        if "-UPO-" in sciezka.name:
            raise OSError(28, "No space left on device")
        prawdziwy(sciezka, bajty, **kwargs)

    monkeypatch.setattr(uslugi_edeklaracje, "zapisz_atomowo", pelny_dysk)
    wynik = _wyslij(_cfg(tmp_path), conn, plik_xml, _przyjecie(), srodowisko="prod", okres="2026")

    assert wynik.odnotowano_zlozenie and wynik.blad_zapisu_upo is not None
    wiersz = conn.execute("SELECT status, sciezka_potwierdzenia FROM zlozenie").fetchone()
    assert wiersz == ("przyjete", None)


@pytest.mark.parametrize(
    ("status_bramki", "oczekiwany"), [(412, "odrzucone"), (302, "wyslane")]
)
def test_galaz_produkcyjna_odrzucone_i_w_trakcie_zapisuja_kod_w_uwagach(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie, status_bramki, oczekiwany
):
    atrapa = Atrapa((301, "w trakcie"), [(status_bramki, "opis bramki", None)])
    _wyslij(_cfg(tmp_path), conn, plik_xml, atrapa, srodowisko="prod", okres="2026")

    wiersz = conn.execute("SELECT status, uwagi, sciezka_potwierdzenia FROM zlozenie").fetchone()
    assert wiersz == (oczekiwany, f"status {status_bramki}: opis bramki", None)


def test_galaz_produkcyjna_bez_okresu_odmowa_przed_wysylka(
    tmp_path, conn, plik_xml, produkcja_wlaczona_w_tescie
):
    straznik = _NigdyNieWolaj()
    atrapa = _przyjecie()
    atrapa.klient = lambda: httpx.Client(transport=httpx.MockTransport(straznik))  # type: ignore[method-assign]
    with pytest.raises(DeklaracjeError, match="okresu"):
        _wyslij(_cfg(tmp_path), conn, plik_xml, atrapa, srodowisko="prod")
    assert straznik.wywolania == 0


# ---------------------------------------------------------------------------
# CLI: edeklaracje wyslij / status
# ---------------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        "[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = \"schtasks\"\n\n"
        f'[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        f'imie = "{_IMIE}"\nnazwisko = "{_NAZWISKO}"\n'
        "data_urodzenia = 1985-03-07\nemail = \"test@example.com\"\n"
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _podstaw_klienta(monkeypatch, handler) -> None:
    prawdziwy = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **_kw: prawdziwy(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setattr("time.sleep", lambda _s: None)


def test_cli_prod_odmowa_przed_polaczeniem_i_bez_sladu(repo, capsys, monkeypatch):
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    straznik = _NigdyNieWolaj()
    _podstaw_klienta(monkeypatch, straznik)

    kod = _uruchom(
        repo, "edeklaracje", "wyslij", "--plik", str(plik), "--kwota-przychodu", "0",
        "--srodowisko", "prod", "--rok", "2026",
    )

    assert kod == 1
    assert "NIE wyśle" in capsys.readouterr().err
    assert straznik.wywolania == 0
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja LIKE 'edeklaracje_%'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_cli_wyslij_test_zapisuje_upo_i_nie_wypisuje_danych_autoryzujacych(repo, capsys, monkeypatch):
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    _podstaw_klienta(monkeypatch, _przyjecie())

    kod = _uruchom(
        repo, "edeklaracje", "wyslij", "--plik", str(plik), "--kwota-przychodu", _KWOTA
    )

    wyjscie = capsys.readouterr()
    assert kod == 0
    assert _REF in wyjscie.out and "UPO testowe" in wyjscie.out
    assert (repo / f"z-UPO-test-{_REF}.xml").exists()
    for wartosc in (_IMIE, _NAZWISKO, _KWOTA):
        assert wartosc not in wyjscie.out + wyjscie.err
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
        wiersze = conn.execute("SELECT * FROM dziennik_zdarzen").fetchall()
    finally:
        conn.close()
    assert wiersze, "wysyłka testowa zostawia ślad w dzienniku"
    for wiersz in wiersze:
        for pole in tuple(wiersz):
            for wartosc in (_IMIE, _NAZWISKO, _KWOTA):
                assert wartosc not in str(pole), (wartosc, tuple(wiersz))


def test_cli_odrzucenie_bramki_to_kod_1(repo, capsys, monkeypatch):
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    _podstaw_klienta(monkeypatch, Atrapa((301, "w trakcie"), [(412, "niezgodność", None)]))

    kod = _uruchom(repo, "edeklaracje", "wyslij", "--plik", str(plik), "--kwota-przychodu", "0")

    assert kod == 1
    assert "412" in capsys.readouterr().out


def test_cli_status_zapisuje_upo(repo, capsys, monkeypatch):
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    _podstaw_klienta(monkeypatch, Atrapa((301, "x"), [(200, "pobierz UPO", _UPO)]))

    kod = _uruchom(repo, "edeklaracje", "status", "--plik", str(plik), "--numer", _REF)

    assert kod == 0
    assert (repo / f"z-UPO-test-{_REF}.xml").read_bytes() == _UPO.encode()


def test_cli_status_200_bez_upo_mowi_ze_upo_jeszcze_niedostepne(repo, capsys, monkeypatch):
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    _podstaw_klienta(monkeypatch, Atrapa((301, "x"), [(200, "pobierz UPO", None)]))

    kod = _uruchom(repo, "edeklaracje", "status", "--plik", str(plik), "--numer", _REF)

    assert kod == 2
    assert "UPO jeszcze niedostępne" in capsys.readouterr().out


def test_cli_status_1xx_to_blad_zadania_a_nie_odrzucenie(repo, capsys, monkeypatch):
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    _podstaw_klienta(monkeypatch, Atrapa((301, "x"), [(101, "Błąd serwera", None)]))

    kod = _uruchom(repo, "edeklaracje", "status", "--plik", str(plik), "--numer", _REF)

    bledy = capsys.readouterr().err
    assert kod == 1
    assert "błąd komunikatu albo serwera" in bledy and "odrzuciła" not in bledy


def test_cli_blad_sieci_w_odpytywaniu_pokazuje_numer_i_polecenie_status(repo, capsys, monkeypatch):
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    atrapa = _przyjecie()

    def pada_przy_upo(request: httpx.Request) -> httpx.Response:
        if "requestUPO" in request.headers["SOAPAction"]:
            raise httpx.ReadTimeout("cisza")
        return atrapa(request)

    _podstaw_klienta(monkeypatch, pada_przy_upo)

    kod = _uruchom(repo, "edeklaracje", "wyslij", "--plik", str(plik), "--kwota-przychodu", "0")

    wyjscie = capsys.readouterr()
    assert kod == 2
    assert f"Numer referencyjny: {_REF}" in wyjscie.out
    assert f"edeklaracje status --plik {plik} --numer {_REF}" in wyjscie.out


def test_cli_bez_kwoty_przychodu_bierze_ja_z_konfiguracji(repo, capsys, monkeypatch):
    from eliczydlo.klienci import edeklaracje_cli

    class Rok2026(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return datetime(2026, 11, 5, 12, 0)

    monkeypatch.setattr(edeklaracje_cli, "datetime", Rok2026)
    konfiguracja = repo / "config.toml"
    konfiguracja.write_text(
        konfiguracja.read_text(encoding="utf-8").replace(
            '[jpk]\n', '[jpk]\nkwota_przychodu_2024 = "321.00"\n'
        ),
        encoding="utf-8",
    )
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    atrapa = _przyjecie()
    _podstaw_klienta(monkeypatch, atrapa)

    kod = _uruchom(repo, "edeklaracje", "wyslij", "--plik", str(plik))

    assert kod == 0, capsys.readouterr().err
    assert b"<podp:Kwota>321.00</podp:Kwota>" in _tresc_wyslana(atrapa)


def test_cli_w_2027_bierze_kwote_roku_kwoty_2025_z_konfiguracji(repo, capsys, monkeypatch):
    from eliczydlo.klienci import edeklaracje_cli

    class Rok2027(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return datetime(2027, 1, 5, 12, 0)

    monkeypatch.setattr(edeklaracje_cli, "datetime", Rok2027)
    konfiguracja = repo / "config.toml"
    konfiguracja.write_text(
        konfiguracja.read_text(encoding="utf-8").replace(
            '[jpk]\n', '[jpk]\nkwota_przychodu_2025 = "654.00"\n'
        ),
        encoding="utf-8",
    )
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    atrapa = _przyjecie()
    _podstaw_klienta(monkeypatch, atrapa)

    kod = _uruchom(repo, "edeklaracje", "wyslij", "--plik", str(plik))

    assert kod == 0, capsys.readouterr().err
    assert b"<podp:Kwota>654.00</podp:Kwota>" in _tresc_wyslana(atrapa)


def test_cli_brak_kwoty_przychodu_w_argumencie_i_konfiguracji_to_blad_nie_cichy_zero(
    repo, capsys, monkeypatch
):
    from eliczydlo.klienci import edeklaracje_cli

    class Rok2026(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return datetime(2026, 11, 5, 12, 0)

    monkeypatch.setattr(edeklaracje_cli, "datetime", Rok2026)
    plik = repo / "z.xml"
    plik.write_bytes(_XML_ZEZNANIA)
    straznik = _NigdyNieWolaj()
    _podstaw_klienta(monkeypatch, straznik)

    kod = _uruchom(repo, "edeklaracje", "wyslij", "--plik", str(plik))

    assert kod == 1
    assert "kwota_przychodu_2024" in capsys.readouterr().err
    assert straznik.wywolania == 0


def _wynik_wysylki(**pola) -> uslugi_edeklaracje.WynikWyslania:
    baza = dict(
        srodowisko="test", ref_id=_REF, status=0, status_opis="", przyjete=False,
        odrzucone=False, sciezka_upo=None, odnotowano_zlozenie=False,
    )
    baza.update(pola)
    return uslugi_edeklaracje.WynikWyslania(**baza)


@pytest.mark.parametrize(
    ("pola", "stan"),
    [
        ({"przyjete": True, "sciezka_upo": Path("upo.xml"), "status": 200}, "przyjete"),
        ({"przyjete": True, "blad_zapisu_upo": "No space", "status": 200}, "blad_zapisu_upo"),
        ({"odrzucone": True, "status": 412}, "odrzucone"),
        ({"blad_zadania": True, "status": 101}, "blad_zadania"),
        ({"blad_zadania": True, "status": 1}, "blad_zadania"),
        ({"upo_niedostepne": True, "status": 200}, "upo_niedostepne"),
        ({"w_trakcie": True, "status": 301}, "w_trakcie"),
        ({"w_trakcie": True, "status": 102}, "w_trakcie"),
        ({"status": 300}, "nieobslugiwany"),
        ({"status": 500}, "nieobslugiwany"),
    ],
)
def test_stan_wyniku_wybiera_jeden_stan_dla_kazdego_kodu_bramki(pola, stan):
    assert _wynik_wysylki(**pola).stan == stan


# ---------------------------------------------------------------------------
# jedyny test sieciowy: GET ?wsdl bramki testowej (nic nie wysyła)
# ---------------------------------------------------------------------------


@pytest.mark.siec_test
def test_realny_wsdl_bramki_testowej_ma_operacje_ze_specyfikacji():
    r = httpx.get(f"{bramka.ADRES_TEST}?wsdl", timeout=30.0)
    assert r.status_code == 200
    for operacja in ("sendUnsignDocument", "requestUPO"):
        assert f'name="{operacja}"' in r.text
    assert 'soapAction="urn:sendUnsignDocument"' in r.text
