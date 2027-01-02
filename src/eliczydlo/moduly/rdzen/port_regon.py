"""Prawdziwy port REGON: usługa BIR1 GUS przez SOAP 1.2 nad httpx. Jedyne miejsce, gdzie dane podmiotu idą do sieci.

Klucz prawdziwego rejestru czyta się z sekretów podmiotu, a źródło, katalog sekretów i NIP firmy bierze z configu.
Środowisko próbne ma klucz publiczny z dokumentacji GUS. Klucz nie trafia do wyniku, do odmowy ani do logu.
"""

from __future__ import annotations

import re
import tomllib
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape, unescape

import httpx

from eliczydlo import sekrety
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import OdpowiedzRegon, SrodowiskoRegon

_ADRESY: dict[SrodowiskoRegon, str] = {
    SrodowiskoRegon.PRAWDZIWE: "https://wyszukiwarkaregon.stat.gov.pl/wsBIR/UslugaBIRzewnPubl.svc",
    SrodowiskoRegon.PROBNE: "https://wyszukiwarkaregontest.stat.gov.pl/wsBIR/UslugaBIRzewnPubl.svc",
}

# Publiczny klucz środowiska próbnego z dokumentacji GUS. Każdy twórca go dostaje, więc nie jest sekretem.
_KLUCZ_PROBNY = "abcde12345abcde12345"
# Nazwa sekretu z kluczem prawdziwego rejestru: plik `klucz-gus.txt` w katalogu podmiotu.
_SEKRET_KLUCZA = "klucz-gus"

_NS = "http://CIS/BIR/PUBL/2014/07"
_NS_DANE = "http://CIS/BIR/PUBL/2014/07/DataContract"
_AKCJA_ZALOGUJ = f"{_NS}/IUslugaBIRzewnPubl/Zaloguj"
_AKCJA_SZUKAJ = f"{_NS}/IUslugaBIRzewnPubl/DaneSzukajPodmioty"
_AKCJA_WYLOGUJ = f"{_NS}/IUslugaBIRzewnPubl/Wyloguj"

# Bez limitu połączenie mogłoby wisieć w podglądzie, który ma odpowiadać od razu.
_LIMIT_S = 15.0
# Kod rejestru „nie znaleziono podmiotu”. Odpowiedź z tym kodem to brak podmiotu, a inny kod to błąd usługi.
_KOD_NIE_ZNALEZIONO = "4"

# Koperta SOAP w odpowiedzi, zwykła albo wewnątrz MTOM `multipart/related`.
_KOPERTA = re.compile(r"<(?:\w+:)?Envelope\b.*</(?:\w+:)?Envelope>", re.S)
# Identyfikator sesji z odpowiedzi na `Zaloguj`. Pusty wynik znaczy odrzucony klucz.
_SID = re.compile(r"<(?:\w+:)?ZalogujResult>([^<]*)</(?:\w+:)?ZalogujResult>")


def _brak_klucza() -> Odmowa:
    return Odmowa(
        kod="rdzen.gus_brak_klucza",
        komunikat="Brakuje klucza do rejestru REGON.",
        co_dalej="Dodaj klucz z GUS do haseł programu albo wpisz dane ręcznie.",
    )


def _zly_klucz() -> Odmowa:
    return Odmowa(
        kod="rdzen.gus_zly_klucz",
        komunikat="GUS odrzucił klucz.",
        co_dalej="Sprawdź klucz albo wpisz dane ręcznie.",
    )


def _brak_polaczenia() -> Odmowa:
    return Odmowa(
        kod="rdzen.gus_brak_polaczenia",
        komunikat="Nie udało się połączyć z rejestrem REGON.",
        co_dalej="Spróbuj później albo wpisz dane ręcznie.",
    )


def _zla_odpowiedz() -> Odmowa:
    return Odmowa(
        kod="rdzen.gus_zla_odpowiedz",
        komunikat="Rejestr REGON odpowiedział błędem.",
        co_dalej="Spróbuj później albo wpisz dane ręcznie.",
    )


class PortRegonBir:
    """Szuka podmiotu w BIR1 po NIP-ie. `transport` podmienia sieć w testach, a w programie zostaje domyślny."""

    __slots__ = ("_config", "_transport")

    def __init__(self, config: Path, transport: httpx.BaseTransport | None = None) -> None:
        self._config = config
        self._transport = transport

    def szukaj_po_nip(self, nip: str, srodowisko: SrodowiskoRegon) -> OdpowiedzRegon:
        klucz = _klucz(self._config, srodowisko)
        adres = _ADRESY[srodowisko]
        with httpx.Client(timeout=_LIMIT_S, transport=self._transport) as http:
            return _szukaj(http, adres, nip, klucz)


def _klucz(config: Path, srodowisko: SrodowiskoRegon) -> str:
    if srodowisko is SrodowiskoRegon.PROBNE:
        return _KLUCZ_PROBNY
    zrodlo, katalog, nip = _sekrety_z_configu(config)
    try:
        klucz = sekrety.odczytaj(zrodlo, katalog, nip, _SEKRET_KLUCZA).decode("utf-8").strip()
    except (Odmowa, UnicodeDecodeError) as blad:
        # Brak programu sekretów, zamknięty portfel i brak pliku są dla użytkownika tym samym: brak klucza.
        raise _brak_klucza() from blad
    if not klucz:
        raise _brak_klucza()
    return klucz


def _sekrety_z_configu(config: Path) -> tuple[str, Path, str]:
    """Źródło sekretów, wspólny katalog sekretów i NIP firmy z configu. Brak któregokolwiek to brak klucza."""
    try:
        with config.open("rb") as plik:
            dane: dict[str, object] = tomllib.load(plik)
    except (OSError, tomllib.TOMLDecodeError) as blad:
        raise _brak_klucza() from blad
    sekcja = dane.get("sekrety")
    firma = dane.get("firma")
    if not isinstance(sekcja, dict) or not isinstance(firma, dict):
        raise _brak_klucza()
    zrodlo = sekcja.get("zrodlo")
    katalog = sekcja.get("katalog")
    nip = firma.get("nip")
    if not isinstance(zrodlo, str) or not isinstance(katalog, str) or not isinstance(nip, str):
        raise _brak_klucza()
    sciezka = Path(katalog)
    if not sciezka.is_absolute():
        # Ścieżka względna idzie od katalogu configu, tak jak przy pozostałych ścieżkach firmy.
        sciezka = config.parent / sciezka
    return zrodlo, sciezka, nip


def _szukaj(http: httpx.Client, adres: str, nip: str, klucz: str) -> OdpowiedzRegon:
    koperta_sid = _wylij(
        http,
        adres,
        _koperta(adres, _AKCJA_ZALOGUJ, f"<ns:Zaloguj><ns:pKluczUzytkownika>{escape(klucz)}</ns:pKluczUzytkownika></ns:Zaloguj>"),
    )
    sid = _SID.search(koperta_sid)
    if sid is None or not sid.group(1):
        raise _zly_klucz()
    sesja = sid.group(1)
    # `pParametryWyszukiwania` to złożony typ, więc NIP idzie jako element `dat:Nip`. Napis usługa odrzuca błędem 500.
    raport = _wynik_z_koperty(
        _wylij(
            http,
            adres,
            _koperta(
                adres,
                _AKCJA_SZUKAJ,
                "<ns:DaneSzukajPodmioty>"
                f'<ns:pParametryWyszukiwania xmlns:dat="{_NS_DANE}">'
                f"<dat:Nip>{escape(nip)}</dat:Nip>"
                "</ns:pParametryWyszukiwania>"
                "</ns:DaneSzukajPodmioty>",
            ),
            sid=sesja,
        ),
        "DaneSzukajPodmioty",
    )
    _wyloguj(http, adres, sesja)
    if raport is None:
        raise _zla_odpowiedz()
    try:
        dane = _czytaj_dane(raport)
    except ET.ParseError as blad:
        raise _zla_odpowiedz() from blad
    if dane is None:
        return OdpowiedzRegon(znaleziony=False, nazwa=None, adres=None, regon=None, zakonczona=None)
    if "ErrorCode" in dane:
        if dane["ErrorCode"] == _KOD_NIE_ZNALEZIONO:
            return OdpowiedzRegon(znaleziony=False, nazwa=None, adres=None, regon=None, zakonczona=None)
        raise _zla_odpowiedz()
    return OdpowiedzRegon(
        znaleziony=True,
        nazwa=dane.get("Nazwa") or None,
        adres=_adres_z_danych(dane),
        regon=dane.get("Regon") or None,
        zakonczona=_data(dane.get("DataZakonczeniaDzialalnosci")),
    )


def _koperta(adres: str, akcja: str, cialo: str) -> str:
    return (
        '<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope" '
        f'xmlns:ns="{_NS}">'
        '<soap:Header xmlns:wsa="http://www.w3.org/2005/08/addressing">'
        f"<wsa:To>{escape(adres)}</wsa:To>"
        f"<wsa:Action>{akcja}</wsa:Action>"
        "</soap:Header>"
        f"<soap:Body>{cialo}</soap:Body>"
        "</soap:Envelope>"
    )


def _wylij(http: httpx.Client, adres: str, koperta: str, sid: str | None = None) -> str:
    """Wysyła kopertę SOAP 1.2 i zwraca pierwszą kopertę z odpowiedzi.

    Brak połączenia i odpowiedź 5xx to niedostępna usługa. Inny błąd HTTP i odpowiedź bez koperty to zła odpowiedź.
    """
    naglowki = {"Content-Type": "application/soap+xml"}
    if sid:
        naglowki["sid"] = sid
    try:
        odpowiedz = http.post(adres, content=koperta.encode("utf-8"), headers=naglowki)
    except httpx.TransportError as blad:
        raise _brak_polaczenia() from blad
    if odpowiedz.status_code >= 500:
        raise _brak_polaczenia()
    if not 200 <= odpowiedz.status_code < 300:
        raise _zla_odpowiedz()
    dopasowanie = _KOPERTA.search(odpowiedz.text)
    if dopasowanie is None:
        raise _zla_odpowiedz()
    return dopasowanie.group(0)


def _wyloguj(http: httpx.Client, adres: str, sesja: str) -> None:
    try:
        http.post(
            adres,
            content=_koperta(
                adres,
                _AKCJA_WYLOGUJ,
                f"<ns:Wyloguj><ns:pIdSesji>{escape(sesja)}</ns:pIdSesji></ns:Wyloguj>",
            ).encode("utf-8"),
            headers={"Content-Type": "application/soap+xml", "sid": sesja},
        )
    except httpx.HTTPError:
        # Zamknięcie sesji to grzeczność wobec usługi. Jego błąd nie zmienia wyniku szukania.
        return


def _wynik_z_koperty(koperta: str, element: str) -> str | None:
    """Treść `<{element}Result>` z koperty. Węzeł samozamykający się to wynik pusty, a brak węzła to brak odpowiedzi."""
    dopasowanie = re.search(rf"<(?:\w+:)?{element}Result>(.*?)</(?:\w+:)?{element}Result>", koperta, re.S)
    if dopasowanie is None:
        if re.search(rf"<(?:\w+:)?{element}Result\s*/>", koperta):
            return ""
        return None
    # Wynik jest XML-em zapisanym jako tekst węzła, więc zniekształcenie trzeba odwrócić przed czytaniem.
    return unescape(dopasowanie.group(1))


def _czytaj_dane(raport: str) -> dict[str, str] | None:
    """Wiersz `<dane>` z raportu wyszukiwania. Pusta treść znaczy brak podmiotu.

    Rejestr zwraca kilka wpisów na NIP. Wybór: pierwszy wpis bez daty zakończenia, a gdy każdy ją ma, pierwszy z listy.
    """
    if not raport.strip():
        return None
    korzen = ET.fromstring(raport)
    wiersze = [{element.tag: (element.text or "").strip() for element in wiersz} for wiersz in korzen.iter("dane")]
    if not wiersze:
        return None
    czynne = [wiersz for wiersz in wiersze if not wiersz.get("DataZakonczeniaDzialalnosci")]
    return (czynne or wiersze)[0]


def _data(tekst: str | None) -> date | None:
    if not tekst:
        return None
    try:
        return date.fromisoformat(tekst)
    except ValueError as blad:
        raise _zla_odpowiedz() from blad


def _adres_z_danych(dane: dict[str, str]) -> str | None:
    """Adres działalności w formacie `ul. Przemysłowa 14, 05-500 Piaseczno`.

    Podmioty bez ulicy mają numer przy miejscowości, a część nie ma kodu pocztowego. Adres składa się
    z tego, co rejestr podaje, bez treści zastępczej za puste pola.
    """
    ulica = dane.get("Ulica", "")
    numer = dane.get("NrNieruchomosci", "")
    lokal = dane.get("NrLokalu", "")
    if lokal:
        numer = f"{numer}/{lokal}" if numer else lokal
    miejscowosc = dane.get("Miejscowosc", "")
    kod = dane.get("KodPocztowy", "")
    if ulica:
        linia = " ".join(czesc for czesc in (ulica, numer) if czesc)
        reszta = " ".join(czesc for czesc in (kod, miejscowosc) if czesc)
        return f"{linia}, {reszta}" if reszta else linia or None
    reszta = " ".join(czesc for czesc in (kod, miejscowosc, numer) if czesc)
    return reszta or None
