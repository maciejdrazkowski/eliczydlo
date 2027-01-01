"""Klient bramki e-Deklaracji na atrapie transportu: przykłady 16a-01 do 16a-08 i błędy wysyłki."""

from __future__ import annotations

import base64
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

import httpx
import pytest
from lxml import etree

from eliczydlo.moduly.pit import bramka_edeklaracje as bramka
from eliczydlo.moduly.pit.bramka_edeklaracje import KlientBramkiEDeklaracji
from eliczydlo.moduly.pit.dane_wysylka import dane_autoryzujace
from eliczydlo.operacje.srodowisko import porty_z_configu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.porty import (
    CelKopii,
    DaneAutoryzujace,
    OdpowiedzEDeklaracji,
    Porty,
    PrzesylkaEDeklaracji,
    Srodowisko,
    StanEDeklaracji,
)

NIP = "5260250274"
PESEL = "44051401458"
_NS_DEKLARACJA = "urn:przyklad:deklaracja"
_NS_BRAMKA = "https://bramka.e-deklaracje.mf.gov.pl/xsd"
_NS_SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
_PODMIOT_NIP = (
    f"<NIP>{NIP}</NIP><ImiePierwsze>Jan</ImiePierwsze>"
    "<Nazwisko>Przykładowy</Nazwisko><DataUrodzenia>1980-05-14</DataUrodzenia>"
)
_PODMIOT_PESEL = (
    f"<PESEL>{PESEL}</PESEL><ImiePierwsze>Jan</ImiePierwsze>"
    "<Nazwisko>Przykładowy</Nazwisko><DataUrodzenia>1980-05-14</DataUrodzenia>"
)
_FAULT = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    f'<soapenv:Envelope xmlns:soapenv="{_NS_SOAP}"><soapenv:Body>'
    "<soapenv:Fault><faultcode>soapenv:Server</faultcode>"
    "<faultstring>Bramka jest chwilowo niedostępna</faultstring></soapenv:Fault>"
    "</soapenv:Body></soapenv:Envelope>"
).encode("utf-8")

Obsluga = Callable[[httpx.Request], httpx.Response]


def _lokalna(element: etree._Element) -> str:
    return str(element.tag).rpartition("}")[2]


def _zeznanie(podmiot: str = _PODMIOT_NIP) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Deklaracja xmlns="{_NS_DEKLARACJA}"><Podmiot1 rola="Podatnik">{podmiot}</Podmiot1></Deklaracja>'
    ).encode("utf-8")


def _dane(przychod: str = "123456.78") -> DaneAutoryzujace:
    return DaneAutoryzujace(
        typ_identyfikatora="NIP",
        identyfikator=NIP,
        imie="Jan",
        nazwisko="Przykładowy",
        data_urodzenia=date(1980, 5, 14),
        przychod=Decimal(przychod),
    )


def _przesylka(
    *,
    tresc: bytes | None = None,
    dane: DaneAutoryzujace | None = None,
    srodowisko: Srodowisko = Srodowisko.TEST,
) -> PrzesylkaEDeklaracji:
    return PrzesylkaEDeklaracji(
        plik=Plik(nazwa="zeznanie.xml", typ_mime="application/xml", tresc=_zeznanie() if tresc is None else tresc),
        dane=_dane() if dane is None else dane,
        srodowisko=srodowisko,
    )


def _xml_bramki(
    operacja: str,
    *,
    status: str | None = None,
    ref_id: str | None = None,
    upo: str | None = None,
) -> bytes:
    pola = ""
    if ref_id is not None:
        pola += f"<refId>{ref_id}</refId>"
    if status is not None:
        pola += f"<status>{status}</status><statusOpis>opis bramki</statusOpis>"
    if upo is not None:
        pola += f"<upo>{escape(upo)}</upo>"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<soapenv:Envelope xmlns:soapenv="{_NS_SOAP}"><soapenv:Header/><soapenv:Body>'
        f'<xsd:{operacja}Response xmlns:xsd="{_NS_BRAMKA}">{pola}</xsd:{operacja}Response>'
        "</soapenv:Body></soapenv:Envelope>"
    ).encode("utf-8")


def _odpowiadaj(xml: bytes, kod_http: int = 200) -> Obsluga:
    def obsluga(_zadanie: httpx.Request) -> httpx.Response:
        return httpx.Response(kod_http, content=xml)

    return obsluga


def _blad(rodzaj: str, operacja: str) -> Obsluga:
    def obsluga(_zadanie: httpx.Request) -> httpx.Response:
        if rodzaj == "polaczenie":
            raise httpx.ConnectError("odmowa połączenia")
        if rodzaj == "czas":
            raise httpx.ReadTimeout("przekroczono czas odpowiedzi")
        if rodzaj == "fault":
            return httpx.Response(500, content=_FAULT)
        return httpx.Response(200, content=_xml_bramki(operacja, status="500"))

    return obsluga


def _klient(obsluga: Obsluga) -> tuple[KlientBramkiEDeklaracji, list[httpx.Request]]:
    zadania: list[httpx.Request] = []

    def zapisz(zadanie: httpx.Request) -> httpx.Response:
        zadania.append(zadanie)
        return obsluga(zadanie)

    return KlientBramkiEDeklaracji(httpx.Client(transport=httpx.MockTransport(zapisz))), zadania


def _dokument_z_zadania(zadanie: httpx.Request) -> etree._Element:
    # Dokument leci w base64 w elemencie `document`, więc trzeba go rozpakować przed sprawdzeniem.
    for element in etree.fromstring(zadanie.content).iter():
        if _lokalna(element) == "document":
            return etree.fromstring(base64.b64decode(element.text or ""))
    raise AssertionError("brak elementu document w żądaniu")


def _kwota_w_dokumencie(dokument: etree._Element) -> str:
    for element in dokument.iter():
        if _lokalna(element) == "Kwota":
            return str(element.text)
    raise AssertionError("brak elementu Kwota w dokumencie")


def test_16a_01_wysylka_301_z_numerem_i_danymi_autoryzujacymi_na_koncu_dokumentu() -> None:
    klient, zadania = _klient(_odpowiadaj(_xml_bramki("sendUnsignDocument", status="301", ref_id="REF-1")))

    odpowiedz = klient.wyslij(_przesylka())

    assert len(zadania) == 1
    zadanie = zadania[0]
    assert str(zadanie.url) == bramka.ADRES_TESTOWY
    assert zadanie.headers["SOAPAction"] == '"urn:sendUnsignDocument"'
    assert zadanie.headers["Content-Type"] == "text/xml; charset=UTF-8"
    dokument = _dokument_z_zadania(zadanie)
    ostatni = dokument[-1]
    assert _lokalna(ostatni) == "DaneAutoryzujace"
    assert {_lokalna(pole): pole.text for pole in ostatni} == {
        "NIP": NIP,
        "ImiePierwsze": "Jan",
        "Nazwisko": "Przykładowy",
        "DataUrodzenia": "1980-05-14",
        "Kwota": "123456.78",
    }
    assert odpowiedz == OdpowiedzEDeklaracji(
        stan=StanEDeklaracji.W_TOKU, numer="REF-1", kod=301, opis="opis bramki", upo=None
    )


def test_16a_01_zapisany_plik_nie_zmienia_sie_po_dolaczeniu_danych() -> None:
    przesylka = _przesylka()
    klient, _ = _klient(_odpowiadaj(_xml_bramki("sendUnsignDocument", status="301", ref_id="REF-1")))

    klient.wyslij(przesylka)

    assert przesylka.plik.tresc == _zeznanie()


def test_16a_02_stan_200_z_upo_daje_przyjete_z_plikiem() -> None:
    klient, zadania = _klient(_odpowiadaj(_xml_bramki("requestUPO", status="200", upo="<UPO>potwierdzenie</UPO>")))

    odpowiedz = klient.stan("REF-1", Srodowisko.TEST)

    assert odpowiedz.stan is StanEDeklaracji.PRZYJETE
    assert odpowiedz.upo == Plik(nazwa="upo.xml", typ_mime="application/xml", tresc=b"<UPO>potwierdzenie</UPO>")
    assert zadania[0].headers["SOAPAction"] == '"urn:requestUPO"'
    assert b"<xsd:refId>REF-1</xsd:refId>" in zadania[0].content


def test_16a_02b_stan_200_bez_upo_daje_w_toku() -> None:
    klient, _ = _klient(_odpowiadaj(_xml_bramki("requestUPO", status="200")))

    odpowiedz = klient.stan("REF-1", Srodowisko.TEST)

    assert odpowiedz.stan is StanEDeklaracji.W_TOKU
    assert odpowiedz.upo is None


@pytest.mark.parametrize(
    ("status", "oczekiwany"),
    [
        ("102", StanEDeklaracji.W_TOKU),
        ("302", StanEDeklaracji.W_TOKU),
        ("401", StanEDeklaracji.ODRZUCONE),
        ("101", StanEDeklaracji.ODRZUCONE),
    ],
)
def test_16a_03_statusy_przy_wysylce(status: str, oczekiwany: StanEDeklaracji) -> None:
    klient, _ = _klient(_odpowiadaj(_xml_bramki("sendUnsignDocument", status=status, ref_id="REF-1")))

    assert klient.wyslij(_przesylka()).stan is oczekiwany


@pytest.mark.parametrize(
    ("rodzaj", "oczekiwany"),
    [
        ("polaczenie", StanEDeklaracji.NIEDOSZLA),
        ("czas", StanEDeklaracji.NIEZNANE),
        ("fault", StanEDeklaracji.NIEZNANE),
        ("status500", StanEDeklaracji.NIEZNANE),
    ],
)
def test_16a_04_bledy_przy_wysylce(rodzaj: str, oczekiwany: StanEDeklaracji) -> None:
    klient, _ = _klient(_blad(rodzaj, "sendUnsignDocument"))

    assert klient.wyslij(_przesylka()).stan is oczekiwany


@pytest.mark.parametrize("rodzaj", ["polaczenie", "czas", "fault", "status500"])
def test_16a_05_te_same_bledy_przy_requestupo_daja_w_toku_z_opisem(rodzaj: str) -> None:
    klient, _ = _klient(_blad(rodzaj, "requestUPO"))

    odpowiedz = klient.stan("REF-1", Srodowisko.TEST)

    assert odpowiedz.stan is StanEDeklaracji.W_TOKU
    assert odpowiedz.opis != ""


def test_16a_05_opis_bledu_niesie_typ_wyjatku_a_nie_tresc_zadania() -> None:
    klient, _ = _klient(_blad("czas", "sendUnsignDocument"))

    odpowiedz = klient.wyslij(_przesylka())

    assert odpowiedz.opis == "ReadTimeout"
    assert NIP not in odpowiedz.opis


def test_16a_06_dane_z_nip_daja_typ_nip() -> None:
    dane = dane_autoryzujace(_zeznanie(_PODMIOT_NIP), Decimal("123456.78"))

    assert dane.typ_identyfikatora == "NIP"
    assert dane.identyfikator == NIP
    assert (dane.imie, dane.nazwisko, dane.data_urodzenia) == ("Jan", "Przykładowy", date(1980, 5, 14))


def test_16a_06b_dane_z_pesel_daja_typ_pesel() -> None:
    dane = dane_autoryzujace(_zeznanie(_PODMIOT_PESEL), Decimal("1"))

    assert dane.typ_identyfikatora == "PESEL"
    assert dane.identyfikator == PESEL


def test_16a_06c_brak_daty_urodzenia_to_odmowa_danych_podatnika() -> None:
    podmiot = f"<NIP>{NIP}</NIP><ImiePierwsze>Jan</ImiePierwsze><Nazwisko>Przykładowy</Nazwisko>"

    with pytest.raises(Odmowa) as blad:
        dane_autoryzujace(_zeznanie(podmiot), Decimal("1"))

    assert blad.value.kod == "pit.wysylka_dane_podatnika"
    assert blad.value.pole == "DataUrodzenia"


@pytest.mark.parametrize("przychod", ["-1", "1.005"])
def test_16a_07_zly_przychod_to_odmowa(przychod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        dane_autoryzujace(_zeznanie(), Decimal(przychod))

    assert blad.value.kod == "pit.przychod_autoryzacji_zly"


def test_16a_07c_zero_daje_kwote_0_00_w_dokumencie() -> None:
    dane = dane_autoryzujace(_zeznanie(), Decimal("0"))
    klient, zadania = _klient(_odpowiadaj(_xml_bramki("sendUnsignDocument", status="301", ref_id="REF-1")))

    klient.wyslij(_przesylka(dane=dane))

    assert dane.przychod == Decimal("0")
    assert _kwota_w_dokumencie(_dokument_z_zadania(zadania[0])) == "0.00"


def test_16a_08_repr_maskuje_dane_autoryzujace() -> None:
    assert repr(_dane()) == "DaneAutoryzujace(***)"
    assert str(_dane()) == "DaneAutoryzujace(***)"


def test_16a_08_produkcja_bez_adresu_odmawia_przed_polaczeniem() -> None:
    klient, zadania = _klient(_odpowiadaj(_xml_bramki("sendUnsignDocument", status="301", ref_id="REF-1")))

    with pytest.raises(Odmowa) as wysylka:
        klient.wyslij(_przesylka(srodowisko=Srodowisko.PRODUKCJA))
    with pytest.raises(Odmowa) as odpytanie:
        klient.stan("REF-1", Srodowisko.PRODUKCJA)

    assert wysylka.value.kod == "pit.wysylka_produkcja_wylaczona"
    assert odpytanie.value.kod == "pit.wysylka_produkcja_wylaczona"
    assert zadania == []


def test_produkcja_z_wlaczona_flaga_bez_adresu_dalej_odmawia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bramka, "PRODUKCJA_WLACZONA", True)
    klient, zadania = _klient(_odpowiadaj(_xml_bramki("sendUnsignDocument", status="301", ref_id="REF-1")))

    with pytest.raises(Odmowa):
        klient.wyslij(_przesylka(srodowisko=Srodowisko.PRODUKCJA))

    assert zadania == []


def test_produkcja_z_adresem_bez_wlaczonej_flagi_dalej_odmawia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(bramka.ADRESY, Srodowisko.PRODUKCJA, "https://produkcja.przyklad.invalid/uslugi/dokumenty")
    klient, zadania = _klient(_odpowiadaj(_xml_bramki("sendUnsignDocument", status="301", ref_id="REF-1")))

    with pytest.raises(Odmowa):
        klient.wyslij(_przesylka(srodowisko=Srodowisko.PRODUKCJA))

    assert zadania == []


@pytest.mark.parametrize(
    "tresc",
    [
        b"to nie jest xml",
        b'<Inny xmlns="urn:przyklad:deklaracja"/>',
        f'<Deklaracja xmlns="{_NS_DEKLARACJA}"><DaneAutoryzujace/></Deklaracja>'.encode("utf-8"),
    ],
)
def test_dokument_bez_zeznania_albo_z_danymi_to_blad_programu(tresc: bytes) -> None:
    klient, zadania = _klient(_odpowiadaj(_xml_bramki("sendUnsignDocument", status="301", ref_id="REF-1")))

    with pytest.raises(ValueError):
        klient.wyslij(_przesylka(tresc=tresc))

    assert zadania == []


def test_zabronione_bramka_przy_uzyciu_zglasza_blad_programu() -> None:
    with pytest.raises(ValueError, match="bramka_edeklaracje"):
        Porty.zabronione().bramka_edeklaracje.wyslij(_przesylka())


def test_porty_z_configu_bez_celow_daja_klienta_bramki_i_zabronione_kopie(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[firma]\nnip = "1234567890"\n', encoding="utf-8")

    porty = porty_z_configu(config)

    assert isinstance(porty.bramka_edeklaracje, KlientBramkiEDeklaracji)
    cel = CelKopii(nazwa="testowy", sciezka="kopia", szyfrowanie_wymagane=True)
    with pytest.raises(ValueError, match="kopia_zdalna"):
        porty.kopia_zdalna.wyslij_katalog(cel, tmp_path, "x", limit_s=1)
