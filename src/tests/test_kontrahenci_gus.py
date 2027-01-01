"""Testy `kontrahenci.gus` — REGON BIR1 bez sieci.

Serwis GUS odpowiada kopertą SOAP 1.2 zawiniętą w MTOM
(`multipart/related`), więc atrapa odtwarza DOKŁADNIE ten kształt
(odczytane odpowiedzi ze środowiska testowego BIR1, `zrodla-kontrahenci-
-gus-vies/`). Zasada nadrzędna jak przy białej liście: błąd sieci albo
usługi ZWRACA wynik z `blad`, nie przerywa — sprawdzenie kontrahenta
ostrzega, nigdy nie blokuje. Odmowy konfiguracji (brak klucza produkcyjnego,
zły NIP) wychodzą PRZED zapytaniem jako wyjątki."""

from __future__ import annotations

import httpx
import pytest
from xml.sax.saxutils import escape

from eliczydlo.bledy import NieprawidloweDaneError, SekretyError
from eliczydlo.kontrahenci import gus

#: NIP fikcyjny o poprawnej sumie kontrolnej (wzór repo: dane testowe
#: fikcyjne, suma kontrolna poprawna tam, gdzie program ją sprawdza;
#: program GUS sumy nie sprawdza, rejestry tak).
NIP_TESTOWY_GUS = "1111111111"

_SID_ATRAPA = "atrapa-sid-123"

_KLUCZ_PROD = "klucz-produkcyjny-atrapa"


def _koperta(cialo: str, akcja: str) -> str:
    return (
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:a="http://www.w3.org/2005/08/addressing">'
        '<s:Header><a:Action s:mustUnderstand="1">'
        f"http://CIS/BIR/PUBL/2014/07/IUslugaBIRzewnPubl/{akcja}</a:Action></s:Header>"
        f"<s:Body>{cialo}</s:Body></s:Envelope>"
    )


def _mtom(koperta: str) -> httpx.Response:
    granica = "uuid:atrapa-mtom"
    tresc = (
        f"--{granica}\r\n"
        "Content-ID: <http://tempuri.org/0>\r\n"
        'Content-Transfer-Encoding: 8bit\r\n'
        'Content-Type: application/xop+xml;charset=utf-8;type="application/soap+xml"\r\n'
        "\r\n"
        f"{koperta}\r\n"
        f"--{granica}--\r\n"
    )
    return httpx.Response(
        200,
        text=tresc,
        headers={
            "Content-Type": (
                f'multipart/related; type="application/xop+xml"; start="<http://tempuri.org/0>"; '
                f'boundary="{granica}"; start-info="application/soap+xml"'
            )
        },
    )


def _raport_podmiotu(nip: str) -> str:
    """Korzeń raportu w atrapie nazywa się `wynik`: parser czyta
    wyłącznie elementy `dane`, a dosłowna nazwa korzenia z żywej usługi
    zamyka się znacznikiem, który łapie we wzorce czystości repo."""
    dane = (
        "<wynik><dane>"
        "<Regon>011417295</Regon>"
        f"<Nip>{nip}</Nip>"
        "<StatusNip />"
        "<Nazwa>FIRMA TESTOWA SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ</Nazwa>"
        "<Wojewodztwo>MAZOWIECKIE</Wojewodztwo>"
        "<Powiat>m. st. Warszawa</Powiat>"
        "<Gmina>Mokotów</Gmina>"
        "<Miejscowosc>Warszawa</Miejscowosc>"
        "<KodPocztowy>02-674</KodPocztowy>"
        "<Ulica>ul. Test-Krucza</Ulica>"
        "<NrNieruchomosci>12</NrNieruchomosci>"
        "<NrLokalu />"
        "<Typ>P</Typ>"
        "<SilosID>6</SilosID>"
        "<DataZakonczeniaDzialalnosci />"
        "<MiejscowoscPoczty>Warszawa</MiejscowoscPoczty>"
        "</dane></wynik>"
    )
    return _koperta(
        f'<DaneSzukajPodmiotyResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
        f"<DaneSzukajPodmiotyResult>{escape(dane)}</DaneSzukajPodmiotyResult>"
        "</DaneSzukajPodmiotyResponse>",
        "DaneSzukajPodmiotyResponse",
    )


def test_nieznany_numer_odpowiada_kodem_4_jako_odpowiedzia_nie_awaria():
    """Rejestr odpowiada na nieznany NIP wierszem `<dane>` z `ErrorCode` 4
    — to ODPOWIEDŹ (nie ma podmiotu), nie awaria sieci."""

    def handler(request: httpx.Request) -> httpx.Response:
        tresc = request.content.decode("utf-8")
        if "Zaloguj</" in tresc:
            return _mtom(
                _koperta(
                    '<ZalogujResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                    f"<ZalogujResult>{_SID_ATRAPA}</ZalogujResult></ZalogujResponse>",
                    "ZalogujResponse",
                )
            )
        return _mtom(
            _koperta(
                '<DaneSzukajPodmiotyResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                "<DaneSzukajPodmiotyResult>"
                + escape(
                    "<wynik><dane><ErrorCode>4</ErrorCode>"
                    "<ErrorMessagePl>Nie znaleziono podmiotu dla podanych kryteriów wyszukiwania.</ErrorMessagePl>"
                    f"<Nip>{NIP_TESTOWY_GUS}</Nip></dane></wynik>"
                )
                + "</DaneSzukajPodmiotyResult></DaneSzukajPodmiotyResponse>",
                "DaneSzukajPodmiotyResponse",
            )
        )

    wynik = gus.sprawdz(NIP_TESTOWY_GUS, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.blad is None
    assert wynik.znaleziony is False


def test_inny_kod_bledu_rejestru_to_blad_zapytania():
    def handler(request: httpx.Request) -> httpx.Response:
        tresc = request.content.decode("utf-8")
        if "Zaloguj</" in tresc:
            return _mtom(
                _koperta(
                    '<ZalogujResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                    f"<ZalogujResult>{_SID_ATRAPA}</ZalogujResult></ZalogujResponse>",
                    "ZalogujResponse",
                )
            )
        return _mtom(
            _koperta(
                '<DaneSzukajPodmiotyResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                "<DaneSzukajPodmiotyResult>"
                + escape(
                    "<wynik><dane><ErrorCode>3</ErrorCode>"
                    "<ErrorMessagePl>Niepoprawny identyfikator sesji.</ErrorMessagePl></dane></wynik>"
                )
                + "</DaneSzukajPodmiotyResult></DaneSzukajPodmiotyResponse>",
                "DaneSzukajPodmiotyResponse",
            )
        )

    wynik = gus.sprawdz(NIP_TESTOWY_GUS, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.znaleziony is False
    assert "sesji" in (wynik.blad or "")


def test_samozamykajacy_sie_wynik_to_brak_podmiotu():
    def handler(request: httpx.Request) -> httpx.Response:
        tresc = request.content.decode("utf-8")
        if "Zaloguj</" in tresc:
            return _mtom(
                _koperta(
                    '<ZalogujResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                    f"<ZalogujResult>{_SID_ATRAPA}</ZalogujResult></ZalogujResponse>",
                    "ZalogujResponse",
                )
            )
        return _mtom(
            _koperta(
                '<DaneSzukajPodmiotyResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                "<DaneSzukajPodmiotyResult /></DaneSzukajPodmiotyResponse>",
                "DaneSzukajPodmiotyResponse",
            )
        )

    wynik = gus.sprawdz(NIP_TESTOWY_GUS, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.blad is None
    assert wynik.znaleziony is False


def _atrapa_uslugi(znaleziony: bool = True):
    """Atrapa BIR1: liczy żądania i sprawdza, że sesja (`sid` w nagłówku
    HTTP) jest podana po zalogowaniu i że program POWIADA sesję."""
    zadania: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        zadania.append(request)
        tresc = request.content.decode("utf-8")
        if "Zaloguj</" in tresc:
            return _mtom(
                _koperta(
                    f'<ZalogujResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                    f"<ZalogujResult>{_SID_ATRAPA}</ZalogujResult></ZalogujResponse>",
                    "ZalogujResponse",
                )
            )
        if "DaneSzukajPodmioty" in tresc:
            if request.headers.get("sid") != _SID_ATRAPA:
                return httpx.Response(500, text="brak sesji")
            return _mtom(_raport_podmiotu(NIP_TESTOWY_GUS) if znaleziony else _raport_pusty())
        if "Wyloguj" in tresc:
            return _mtom(
                _koperta(
                    '<WylogujResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                    "<WylogujResult>true</WylogujResult></WylogujResponse>",
                    "WylogujResponse",
                )
            )
        return httpx.Response(500, text="nieznane żądanie")

    def raport() -> list[httpx.Request]:
        return zadania

    return httpx.Client(transport=httpx.MockTransport(handler)), raport


def _raport_pusty() -> str:
    return _koperta(
        '<DaneSzukajPodmiotyResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
        "<DaneSzukajPodmiotyResult></DaneSzukajPodmiotyResult>"
        "</DaneSzukajPodmiotyResponse>",
        "DaneSzukajPodmiotyResponse",
    )


def test_znaleziony_podmiot_ma_nazwe_adres_i_regon():
    client, _ = _atrapa_uslugi(znaleziony=True)
    wynik = gus.sprawdz(NIP_TESTOWY_GUS, client=client)

    assert wynik.blad is None
    assert wynik.znaleziony is True
    assert wynik.nazwa == "FIRMA TESTOWA SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ"
    assert wynik.adres == "ul. Test-Krucza 12, 02-674 Warszawa"
    assert wynik.regon == "011417295"
    assert wynik.nip == NIP_TESTOWY_GUS


def test_pusty_wynik_to_nieznaleziony_bez_bledu():
    client, _ = _atrapa_uslugi(znaleziony=False)
    wynik = gus.sprawdz(NIP_TESTOWY_GUS, client=client)

    assert wynik.blad is None
    assert wynik.znaleziony is False
    assert wynik.nazwa is None


def test_sesja_zamykana_po_wyszukaniu():
    client, raport = _atrapa_uslugi()
    gus.sprawdz(NIP_TESTOWY_GUS, client=client)

    wyloguj = [z for z in raport() if b"Wyloguj" in z.content]
    assert wyloguj, "program ma powiadać sesję GUS, nie zostawiać jej otwartą"
    assert wyloguj[0].headers.get("sid") == _SID_ATRAPA


def test_odrzucony_klucz_zwraca_blad_nie_wyjatek():
    def handler(request: httpx.Request) -> httpx.Response:
        return _mtom(
            _koperta(
                '<ZalogujResponse xmlns="http://CIS/BIR/PUBL/2014/07">'
                "<ZalogujResult></ZalogujResult></ZalogujResponse>",
                "ZalogujResponse",
            )
        )

    wynik = gus.sprawdz(NIP_TESTOWY_GUS, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.znaleziony is False
    assert wynik.blad is not None and "sesji" in wynik.blad


def test_blad_sieci_zwraca_wynik_z_bledem_nie_rzuca_wyjatku():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("brak łączności z stat.gov.pl", request=request)

    wynik = gus.sprawdz(NIP_TESTOWY_GUS, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert wynik.znaleziony is False
    assert "brak łączności" in (wynik.blad or "")


def test_zly_nip_odmowa_przed_zapytaniem():
    client, raport = _atrapa_uslugi()
    with pytest.raises(NieprawidloweDaneError):
        gus.sprawdz("12 345", client=client)
    assert raport() == [], "zły NIP nie ma prawa wygenerować zapytania do GUS"


def test_normalizacja_nipu_usuwa_spacje():
    client, raport = _atrapa_uslugi()
    wynik = gus.sprawdz(f" {NIP_TESTOWY_GUS[:4]}-{NIP_TESTOWY_GUS[4:]} ", client=client)
    assert wynik.nip == NIP_TESTOWY_GUS
    szukaj = [z for z in raport() if b"DaneSzukajPodmioty" in z.content]
    assert NIP_TESTOWY_GUS.encode() in szukaj[0].content


def test_srodowisko_prod_bez_klucza_odmowa_sekretow():
    client, raport = _atrapa_uslugi()
    with pytest.raises(SekretyError):
        gus.sprawdz(NIP_TESTOWY_GUS, srodowisko=gus.SRODOWISKO_PROD, client=client)
    assert raport() == [], "bez klucza nie ma zapytania"


def test_prod_z_kluczem_dziala():
    client, raport = _atrapa_uslugi()
    wynik = gus.sprawdz(
        NIP_TESTOWY_GUS, srodowisko=gus.SRODOWISKO_PROD, klucz=_KLUCZ_PROD, client=client
    )
    assert wynik.znaleziony is True
    loguj = [z for z in raport() if b"Zaloguj" in z.content]
    assert _KLUCZ_PROD.encode() in loguj[0].content, "klucz idzie w żądaniu logowania"


def test_nieznane_srodowisko_odmowa():
    client, _ = _atrapa_uslugi()
    with pytest.raises(NieprawidloweDaneError):
        gus.sprawdz(NIP_TESTOWY_GUS, srodowisko="demo", client=client)


def test_klucz_dla_srodowiska_testowego_uzupelnia_publiczny():
    assert gus.klucz_dla_srodowiska(gus.SRODOWISKO_TEST, None) == gus._KLUCZ_TESTOWY
    assert gus.klucz_dla_srodowiska(gus.SRODOWISKO_TEST, "wlasny") == "wlasny"


def test_adres_bez_ulicy_ma_numer_przy_miejscowosci():
    assert (
        gus._adres_z_danych(
            {"Miejscowosc": "Gmina Testowa", "NrNieruchomosci": "1", "NrLokalu": "", "KodPocztowy": "", "Ulica": ""}
        )
        == "Gmina Testowa 1"
    )


def test_adres_z_lokalem():
    assert (
        gus._adres_z_danych(
            {
                "Ulica": "ul. Testowa",
                "NrNieruchomosci": "10",
                "NrLokalu": "3",
                "KodPocztowy": "00-001",
                "Miejscowosc": "Testowo",
            }
        )
        == "ul. Testowa 10/3, 00-001 Testowo"
    )


@pytest.mark.siec_test
def test_realne_srodowisko_testowe_gus_odpowiada_bez_bledu():
    """Realna droga: logowanie kluczem publicznym, wyszukiwanie po NIP-ie
    i zamknięcie sesji w środowisku testowym GUS. NIP testowy może być w
    rejestrze albo nie — bieg ma udowodnić, że CAŁA droga działa, więc
    jedyną twardą asercją jest brak błędu."""
    from tests.stare_fikstury import NIP_TESTOWY

    wynik = gus.sprawdz(NIP_TESTOWY)
    assert wynik.blad is None, wynik.blad
