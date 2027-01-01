"""Klient bramki e-Deklaracji MF: SOAP 1.1 dla `sendUnsignDocument` i `requestUPO`.

Format wiadomości opisuje Specyfikacja We-Wy e-Deklaracje v2.4 (MF, 3.01.2019). Jedno wywołanie to jeden POST.
Pętlę odpytywania prowadzi usługa, a klient tylko czeka przez `czekaj`. Dane autoryzujące dokłada w pamięci,
tuż przed wysyłką, więc plik zapisany przez program się nie zmienia.
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass

import httpx
from lxml import etree

from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.porty import (
    DaneAutoryzujace,
    OdpowiedzEDeklaracji,
    PrzesylkaEDeklaracji,
    Srodowisko,
    StanEDeklaracji,
)

# Limit czasu jednego połączenia. Dłuższe czekanie na bramkę zawiesza wysyłkę, więc kończy się błędem połączenia.
LIMIT_HTTP_S = 30.0
ADRES_TESTOWY = "https://test-bramka.edeklaracje.gov.pl/uslugi/dokumenty"
# Tylko w tekście odmowy: program nie wysyła na produkcję, dopóki właściciel jej nie włączy.
ADRES_PRODUKCYJNY = "https://bramka.e-deklaracje.mf.gov.pl/uslugi/dokumenty"
# Produkcja ma pusty adres, więc nawet po włączeniu flagi nie ma dokąd wysłać zeznania.
ADRESY: dict[Srodowisko, str | None] = {Srodowisko.TEST: ADRES_TESTOWY, Srodowisko.PRODUKCJA: None}
# Włączenie produkcji wymaga dwóch zmian: tej flagi i adresu w ADRESY. Każda z osobna kończy się odmową.
PRODUKCJA_WLACZONA = False
# Bramka nie ma UPO od razu po przyjęciu, więc odpytanie czeka przed każdym requestUPO, także pierwszym.
ODPYTYWANIE_PROBY = 20
ODPYTYWANIE_ODSTEP_S = 3.0

_NS_SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
_NS_XSD = "https://bramka.e-deklaracje.mf.gov.pl/xsd"
_NS_PODPIS = "http://e-deklaracje.mf.gov.pl/Repozytorium/Definicje/Podpis/"
# Tekst z SOAP Fault trafia do opisu błędu, więc jest ucinany, żeby nie nieść długiej odpowiedzi serwera.
_LIMIT_OPISU = 200


def bezpieczny_parser() -> etree.XMLParser:
    # Dokument przychodzi z pliku i z sieci, więc encje zewnętrzne, DTD i bardzo duże drzewa są odrzucane.
    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)


def nazwa_lokalna(znacznik: object) -> str:
    # Komentarze i instrukcje przetwarzania nie mają nazwy, bo ich `tag` to funkcja, a nie napis.
    if not isinstance(znacznik, str):
        return ""
    return znacznik.rpartition("}")[2]


def korzen_deklaracji(tresc: bytes) -> etree._Element:
    """Korzeń zeznania, który nie ma jeszcze danych autoryzujących. Inny dokument to błąd programu."""
    try:
        korzen = etree.fromstring(tresc, parser=bezpieczny_parser())
    except etree.XMLSyntaxError as blad:
        raise ValueError("Dokument e-Deklaracji nie jest XML-em; to błąd programu.") from blad
    if nazwa_lokalna(korzen.tag) != "Deklaracja":
        raise ValueError("Korzeń dokumentu e-Deklaracji musi być elementem Deklaracja; to błąd programu.")
    if any(nazwa_lokalna(dziecko.tag) == "DaneAutoryzujace" for dziecko in korzen):
        raise ValueError("Dokument ma już DaneAutoryzujace; program dokłada je tuż przed wysyłką; to błąd programu.")
    return korzen


def _dolacz_dane(tresc: bytes, dane: DaneAutoryzujace) -> bytes:
    # Element idzie na koniec korzenia, jak wymaga bramka. Zapisany plik zostaje bez zmian, bo to kopia w pamięci.
    korzen = korzen_deklaracji(tresc)
    wezel = etree.SubElement(korzen, f"{{{_NS_PODPIS}}}DaneAutoryzujace", nsmap={"podp": _NS_PODPIS})
    pola = (
        (dane.typ_identyfikatora, dane.identyfikator),
        ("ImiePierwsze", dane.imie),
        ("Nazwisko", dane.nazwisko),
        ("DataUrodzenia", dane.data_urodzenia.isoformat()),
        ("Kwota", f"{dane.przychod:.2f}"),
    )
    for nazwa, wartosc in pola:
        etree.SubElement(wezel, f"{{{_NS_PODPIS}}}{nazwa}").text = wartosc
    wynik: bytes = etree.tostring(korzen, xml_declaration=True, encoding="UTF-8")
    return wynik


def _koperta(operacja: str, pola: tuple[tuple[str, str], ...]) -> bytes:
    koperta = etree.Element(f"{{{_NS_SOAP}}}Envelope", nsmap={"soapenv": _NS_SOAP, "xsd": _NS_XSD})
    etree.SubElement(koperta, f"{{{_NS_SOAP}}}Header")
    cialo = etree.SubElement(koperta, f"{{{_NS_SOAP}}}Body")
    operacja_el = etree.SubElement(cialo, f"{{{_NS_XSD}}}{operacja}")
    for nazwa, wartosc in pola:
        etree.SubElement(operacja_el, f"{{{_NS_XSD}}}{nazwa}").text = wartosc
    wynik: bytes = etree.tostring(koperta, xml_declaration=True, encoding="UTF-8")
    return wynik


def _adres(srodowisko: Srodowisko) -> str:
    # Odmowa stoi przed połączeniem, bo produkcja bez włączenia nie może zostawić żadnego śladu w bramce.
    adres = ADRESY[srodowisko]
    if srodowisko is Srodowisko.PRODUKCJA and (not PRODUKCJA_WLACZONA or adres is None):
        raise Odmowa(
            kod="pit.wysylka_produkcja_wylaczona",
            komunikat=f"Wysyłka na produkcję ({ADRES_PRODUKCYJNY}) jest wyłączona. Nic nie wysłano.",
            co_dalej="Wyślij zeznanie na środowisko testowe. Produkcję włącza właściciel po udanej wysyłce testowej.",
        )
    if adres is None:
        raise ValueError(f"Brak adresu bramki dla środowiska {srodowisko.name}; to błąd programu.")
    return adres


@dataclass(frozen=True, slots=True)
class _Wynik:
    """Odczytana odpowiedź bramki. `status` to liczba z elementu `status`, `None` gdy jej nie ma."""

    status: int | None
    numer: str | None
    opis: str
    upo: str | None


def _znajdz(korzen: etree._Element, nazwa: str) -> etree._Element | None:
    for element in korzen.iter():
        if nazwa_lokalna(element.tag) == nazwa:
            return element
    return None


def _liczba(tekst: str | None) -> int | None:
    if tekst is None:
        return None
    try:
        return int(tekst)
    except ValueError:
        return None


def _opis_bez_odpowiedzi(korzen: etree._Element, operacja: str, kod_http: int) -> str:
    fault = _znajdz(korzen, "Fault")
    if fault is None:
        return f"brak elementu {operacja}Response (HTTP {kod_http})"
    faultstring = _znajdz(fault, "faultstring")
    tekst = "" if faultstring is None else str(faultstring.text or "").strip()
    return f"SOAP Fault (HTTP {kod_http}): {tekst[:_LIMIT_OPISU]}"


def _odczytaj(tresc: bytes, operacja: str, kod_http: int) -> _Wynik:
    try:
        korzen = etree.fromstring(tresc, parser=bezpieczny_parser())
    except etree.XMLSyntaxError:
        return _Wynik(status=None, numer=None, opis=f"odpowiedź nie jest XML-em (HTTP {kod_http})", upo=None)
    odpowiedz = _znajdz(korzen, f"{operacja}Response")
    if odpowiedz is None:
        return _Wynik(status=None, numer=None, opis=_opis_bez_odpowiedzi(korzen, operacja, kod_http), upo=None)
    pola: dict[str, str] = {}
    for dziecko in odpowiedz:
        pola[nazwa_lokalna(dziecko.tag)] = str(dziecko.text or "").strip()
    numer = pola.get("refId") or None
    upo = pola.get("upo") or None
    status = _liczba(pola.get("status"))
    if status is None:
        return _Wynik(status=None, numer=numer, opis=f"brak liczbowego statusu w odpowiedzi (HTTP {kod_http})", upo=upo)
    return _Wynik(status=status, numer=numer, opis=pola.get("statusOpis") or f"status {status}", upo=upo)


def _plik_upo(upo: str | None) -> Plik | None:
    if upo is None:
        return None
    return Plik(nazwa="upo.xml", typ_mime="application/xml", tresc=upo.encode("utf-8"))


def _stan_wysylki(status: int, ma_upo: bool) -> tuple[StanEDeklaracji, bool]:
    """Stan po wysyłce i to, czy ten stan wymaga numeru referencyjnego.

    Bez numeru nie wiadomo, który dokument bramka przyjęła, więc taki stan jest nieznany. Kody spoza tabeli,
    jak 300 albo 5xx, są w toku tylko wtedy, gdy numer jest.
    """
    if status == 200:
        return (StanEDeklaracji.PRZYJETE if ma_upo else StanEDeklaracji.W_TOKU), True
    if 400 <= status <= 499 or (100 <= status <= 199 and status != 102):
        return StanEDeklaracji.ODRZUCONE, False
    return StanEDeklaracji.W_TOKU, True


def _z_wysylki(w: _Wynik) -> OdpowiedzEDeklaracji:
    if w.status is None:
        return OdpowiedzEDeklaracji(stan=StanEDeklaracji.NIEZNANE, numer=w.numer, kod=None, opis=w.opis, upo=None)
    stan, wymaga_numeru = _stan_wysylki(w.status, ma_upo=w.upo is not None)
    if wymaga_numeru and w.numer is None:
        return OdpowiedzEDeklaracji(
            stan=StanEDeklaracji.NIEZNANE,
            numer=None,
            kod=w.status,
            opis=f"brak numeru referencyjnego przy statusie {w.status}",
            upo=None,
        )
    upo = _plik_upo(w.upo) if stan is StanEDeklaracji.PRZYJETE else None
    return OdpowiedzEDeklaracji(stan=stan, numer=w.numer, kod=w.status, opis=w.opis, upo=upo)


def _z_odpytania(w: _Wynik, numer: str) -> OdpowiedzEDeklaracji:
    # Przy odpytaniu numer już jest znany, więc brak numeru w odpowiedzi nie zmienia stanu.
    if w.status == 200 and w.upo is not None:
        return OdpowiedzEDeklaracji(
            stan=StanEDeklaracji.PRZYJETE, numer=numer, kod=w.status, opis=w.opis, upo=_plik_upo(w.upo)
        )
    if w.status is not None and 400 <= w.status <= 499:
        return OdpowiedzEDeklaracji(stan=StanEDeklaracji.ODRZUCONE, numer=numer, kod=w.status, opis=w.opis, upo=None)
    return OdpowiedzEDeklaracji(stan=StanEDeklaracji.W_TOKU, numer=numer, kod=w.status, opis=w.opis, upo=None)


class KlientBramkiEDeklaracji:
    """Port `BramkaEDeklaracji` przez SOAP 1.1. Adres bierze z `ADRESY`, nigdy z zewnątrz."""

    def __init__(self, http: httpx.Client) -> None:
        self._http = http

    def wyslij(self, p: PrzesylkaEDeklaracji) -> OdpowiedzEDeklaracji:
        adres = _adres(p.srodowisko)
        dokument = base64.b64encode(_dolacz_dane(p.plik.tresc, p.dane)).decode("ascii")
        try:
            odpowiedz = self._post(adres, "sendUnsignDocument", (("document", dokument),))
        except (httpx.ConnectError, httpx.ConnectTimeout) as blad:
            # Bez połączenia dokument na pewno nie dotarł do bramki.
            return OdpowiedzEDeklaracji(
                stan=StanEDeklaracji.NIEDOSZLA, numer=None, kod=None, opis=type(blad).__name__, upo=None
            )
        except httpx.HTTPError as blad:
            # Zerwanie albo limit czasu po wysłaniu: bramka mogła przyjąć dokument, więc stanu nie wolno zgadywać.
            return OdpowiedzEDeklaracji(
                stan=StanEDeklaracji.NIEZNANE, numer=None, kod=None, opis=type(blad).__name__, upo=None
            )
        return _z_wysylki(_odczytaj(odpowiedz.content, "sendUnsignDocument", odpowiedz.status_code))

    def stan(self, numer: str, srodowisko: Srodowisko) -> OdpowiedzEDeklaracji:
        adres = _adres(srodowisko)
        try:
            odpowiedz = self._post(adres, "requestUPO", (("refId", numer),))
        except httpx.HTTPError as blad:
            # Dokument jest już w bramce, więc błąd odpytania nie zmienia jego stanu na odrzucony.
            return OdpowiedzEDeklaracji(
                stan=StanEDeklaracji.W_TOKU, numer=numer, kod=None, opis=type(blad).__name__, upo=None
            )
        return _z_odpytania(_odczytaj(odpowiedz.content, "requestUPO", odpowiedz.status_code), numer)

    def czekaj(self, sekundy: float) -> None:
        time.sleep(sekundy)

    def _post(self, adres: str, operacja: str, pola: tuple[tuple[str, str], ...]) -> httpx.Response:
        return self._http.post(
            adres,
            content=_koperta(operacja, pola),
            headers={"Content-Type": "text/xml; charset=UTF-8", "SOAPAction": f'"urn:{operacja}"'},
        )
