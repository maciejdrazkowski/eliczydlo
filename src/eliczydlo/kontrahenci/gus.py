"""GUS REGON BIR1 (`stat.gov.pl`, usługa UslugaBIRzewnPubl).

Biała lista VAT (`kontrahenci.bialalista`) odpowiada tylko o podatników
VAT. GUS odpowiada też o podmioty poza VAT: zwolnionych, niezarejestrowanych
i rolników ryczałtowców, i podaje REGON. Sprawdzenie uzupełnia cache
kontrahentów o nazwę i adres, nigdy o status VAT — ten wie tylko MF.

Klucz użytkownika: środowisko testowe ma klucz publiczny, wydawany w
dokumentacji BIR1; środowisko produkcyjne czyta go z sekretów
(`core.sekrety.wczytaj_klucz_gus`) — nigdy z configu ani z argumentu
wiersza poleceń. Brak klucza produkcyjnego to odmowa przed zapytaniem,
nie puste wyniki (`SekretyError`).

Protokół: SOAP 1.2 z WS-Addressing nad `httpx`, bez biblioteki SOAP.
Serwer odpowiada korpusem MTOM (`multipart/related` z kopertą w pierwszej
części), więc z odpowiedzi wyjmuje się pierwszą kopertę SOAP niezależnie
od opakowania — ta sama funkcja czyta i zwykłą odpowiedź XML.
Błąd sieci NIE przerywa sprawdzania: `sprawdz` zwraca wynik z `blad`, tak
jak biała lista. Sprawdzenie kontrahenta ostrzega, nie blokuje.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.sax.saxutils import escape, unescape

import httpx

from eliczydlo.bledy import NieprawidloweDaneError, SekretyError

#: Środowiska BIR1. `test` = środowisko testowe GUS z kluczem publicznym;
#: `prod` = rejestr REGON, wymaga klucza z sekretów.
SRODOWISKO_TEST = "test"
SRODOWISKO_PROD = "prod"
SRODOWISKA = (SRODOWISKO_TEST, SRODOWISKO_PROD)

_ADRESY = {
    SRODOWISKO_TEST: "https://wyszukiwarkaregontest.stat.gov.pl/wsBIR/UslugaBIRzewnPubl.svc",
    SRODOWISKO_PROD: "https://wyszukiwarkaregon.stat.gov.pl/wsBIR/UslugaBIRzewnPubl.svc",
}

#: Publiczny klucz środowiska testowego BIR1, wydany w dokumentacji GUS
#: dla wszystkich twórców. To nie jest sekret — sekretem jest klucz
#: produkcyjny.
_KLUCZ_TESTOWY = "abcde12345abcde12345"

_NS = "http://CIS/BIR/PUBL/2014/07"
_NS_DANE = "http://CIS/BIR/PUBL/2014/07/DataContract"

_AKCJA_ZALOGUJ = f"{_NS}/IUslugaBIRzewnPubl/Zaloguj"
_AKCJA_SZUKAJ = f"{_NS}/IUslugaBIRzewnPubl/DaneSzukajPodmioty"
_AKCJA_WYLOGUJ = f"{_NS}/IUslugaBIRzewnPubl/Wyloguj"

_HTTP_TIMEOUT_S = 15.0

#: Koperta SOAP w odpowiedzi, niezależnie od tego, czy przyszła jako
#: zwykły XML, czy wewnątrz MTOM `multipart/related`.
_KOPERTA = re.compile(r"<(?:\w+:)?Envelope\b.*</(?:\w+:)?Envelope>", re.S)
#: Identyfikator sesji z odpowiedzi na `Zaloguj` (wynik „” = odmowa logowania).
_SID = re.compile(r"<(?:\w+:)?ZalogujResult>([^<]*)</(?:\w+:)?ZalogujResult>")


@dataclass(frozen=True)
class WynikGus:
    """Odpowiedź BIR1 na pytanie o podmiot po NIP-ie.

    `znaleziony` mówi o podmiocie w REGON; `blad` wyłącznie o nieudanym
    zapytaniu (sieć, logowanie, zła odpowiedź) — obu nie wolno mylić,
    bo brak podmiotu jest odpowiedzią, a błąd nie jest odpowiedzią."""

    nip: str
    #: Środowisko, z którego pochodzi wynik: `test` to dane testowe, nie rejestr.
    srodowisko: str
    znaleziony: bool
    nazwa: str | None = None
    adres: str | None = None
    regon: str | None = None
    blad: str | None = None
    #: Data zakończenia działalności z rejestru (RRRR-MM-DD). Podmiot zostaje `znaleziony`,
    #: ale z taką datą nie idzie do cache kontrahentów: adres i nazwa są już historyczne.
    zakonczona_dnia: str | None = None


def znormalizuj_nip(nip: str) -> str:
    """Cyfry z `nip`; NIP poza US ma wyłącznie cyfry."""
    return "".join(znak for znak in nip if znak.isdigit())


def klucz_dla_srodowiska(srodowisko: str, klucz: str | None) -> str:
    """Klucz użytkownika GUS dla środowiska: podany wprost wygrywa (atrypa
    i testy), testowy ma klucz publiczny, produkcyjny bez klucza z sekretów
    to odmowa z instrukcją — program nie zgaduje i nie pyta bez klucza."""
    if srodowisko not in SRODOWISKA:
        raise NieprawidloweDaneError(
            f"Nieznane środowisko GUS {srodowisko!r} — dozwolone: {', '.join(SRODOWISKA)}.",
            kod="kontrahenci.gus_srodowisko_nieznane",
        )
    if klucz:
        return klucz
    if srodowisko == SRODOWISKO_TEST:
        return _KLUCZ_TESTOWY
    raise SekretyError(
        "Brak klucza użytkownika GUS dla środowiska produkcyjnego. Umieść klucz "
        "wydany przez GUS w sekretach (plik klucz-gus.txt w katalogu sekretów albo "
        "poświadczenie systemd <NIP>.klucz-gus.txt) i sprawdź ponownie.",
        kod="sekrety.klucz_gus_brak",
    )


def _koperta_zaloz(adres: str, akcja: str, cialo: str) -> str:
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
    """Wysyła kopertę SOAP 1.2 i zwraca pierwszą kopertę z odpowiedzi
    (treść MTOM zawiera kopertę w pierwszej części; zwykła odpowiedź
    jest nią w całości). Odpowiedź bez koperty to błąd usługi."""
    naglowki = {"Content-Type": "application/soap+xml"}
    if sid:
        naglowki["sid"] = sid
    odpowiedz = http.post(adres, content=koperta.encode("utf-8"), headers=naglowki)
    odpowiedz.raise_for_status()
    dopasowanie = _KOPERTA.search(odpowiedz.text)
    if dopasowanie is None:
        raise ValueError("odpowiedź usługi GUS bez koperty SOAP")
    return dopasowanie.group(0)


def _wynik_z_koperty(koperta: str, element: str) -> str | None:
    """Treść `<{element}Result>` z koperty — wyniki BIR1 są zniekształconym
    XML-em wewnątrz jednego węzła, więc nie ma parsowania SOAP z
    zależnościami, tylko wyjęcie i odwrócenie zniekształcenia. Węzeł
    samozamykający się (`<Result/>`) to wynik pusty, nie brak odpowiedzi."""
    dopasowanie = re.search(
        rf"<(?:\w+:)?{element}Result>(.*?)</(?:\w+:)?{element}Result>", koperta, re.S
    )
    if dopasowanie is None:
        if re.search(rf"<(?:\w+:)?{element}Result\s*/>", koperta):
            return ""
        return None
    return unescape(dopasowanie.group(1))


def _adres_z_danych(dane: dict[str, str]) -> str | None:
    """Adres działalności w formacie cache (`ul. Przemysłowa 14, 05-500
    Piaseczno`). Podmioty bez ulicy (urzędy, gminy) mają numer przy
    miejscowości, a część nie ma ani kodu pocztowego — adres składa się
    z tego, co rejestr naprawdę podaje, nigdy z zamiany pustych pól na
    treść zastępczą."""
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

def sprawdz(
    nip: str,
    *,
    srodowisko: str = SRODOWISKO_TEST,
    klucz: str | None = None,
    client: httpx.Client | None = None,
) -> WynikGus:
    """Szuka podmiotu po NIP-ie w BIR1 i zwraca nazwę, adres i REGON.

    Nigdy nie rzuca wyjątku z powodu błędu sieci albo usługi — zwraca
    wynik z `blad`, jak biała lista. Odmowa klucza produkcyjnego
    (`SekretyError`) i zły format NIPu (`NieprawidloweDaneError`) to
    jedne wyjątki: oba wychodzą PRZED zapytaniem, bo to odmowa
    konfiguracji, nie odpowiedź rejestru."""
    klucz_uzytkownika = klucz_dla_srodowiska(srodowisko, klucz)
    czyste = znormalizuj_nip(nip)
    if len(czyste) != 10:
        raise NieprawidloweDaneError(
            f"NIP {nip!r} nie ma dziesięciu cyfr — GUS szuka po pełnym numerze.",
            kod="kontrahenci.gus_zly_nip",
        )
    adres = _ADRESY[srodowisko]

    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        sid = _SID.search(
            _wylij(
                http,
                adres,
                _koperta_zaloz(
                    adres,
                    _AKCJA_ZALOGUJ,
                    f"<ns:Zaloguj><ns:pKluczUzytkownika>{escape(klucz_uzytkownika)}"
                    "</ns:pKluczUzytkownika></ns:Zaloguj>",
                ),
            )
        )
        if sid is None or not sid.group(1):
            return WynikGus(
                nip=czyste,
                srodowisko=srodowisko,
                znaleziony=False,
                blad="GUS nie otworzył sesji (odrzucony klucz?)",
            )
        sesja = sid.group(1)

        # `pParametryWyszukiwania` jest złożonym typem DataContract:
        # kryteria szukania idą jako elementy potomne (`dat:Nip`), nie jako
        # napis XML — napis z encjami usługa przyjmuje błędem 500.
        raport = _wynik_z_koperty(
            _wylij(
                http,
                adres,
                _koperta_zaloz(
                    adres,
                    _AKCJA_SZUKAJ,
                    "<ns:DaneSzukajPodmioty>"
                    f'<ns:pParametryWyszukiwania xmlns:dat="{_NS_DANE}">'
                    f"<dat:Nip>{czyste}</dat:Nip>"
                    "</ns:pParametryWyszukiwania>"
                    "</ns:DaneSzukajPodmioty>",
                ),
                sid=sesja,
            ),
            "DaneSzukajPodmioty",
        )
        try:
            http.post(
                adres,
                content=_koperta_zaloz(
                    adres,
                    _AKCJA_WYLOGUJ,
                    f"<ns:Wyloguj><ns:pIdSesji>{escape(sesja)}</ns:pIdSesji></ns:Wyloguj>",
                ).encode("utf-8"),
                headers={"Content-Type": "application/soap+xml", "sid": sesja},
                timeout=_HTTP_TIMEOUT_S,
            )
        except httpx.HTTPError:
            # Zamknięcie sesji jest grzecznością wobec usługi GUS; brak
            # odpowiedzi nie zmienia wyniku sprawdzenia.
            pass

        if raport is None:
            return WynikGus(
                nip=czyste,
                srodowisko=srodowisko,
                znaleziony=False,
                blad="odpowiedź GUS bez wyniku wyszukiwania",
            )
        dane = _czytaj_dane(raport)
    except (httpx.HTTPError, ValueError, ET.ParseError) as exc:
        return WynikGus(
            nip=znormalizuj_nip(nip), srodowisko=srodowisko, znaleziony=False, blad=str(exc)
        )
    finally:
        if wlasny_klient:
            http.close()

    if dane is None:
        return WynikGus(nip=czyste, srodowisko=srodowisko, znaleziony=False)
    if "ErrorCode" in dane:
        # Kod 4 to ODPOWIEDŹ rejestru („nie znaleziono podmiotu"), nie
        # awaria; pozostałe kody to nieudane zapytanie i idą do `blad`.
        if dane["ErrorCode"] == "4":
            return WynikGus(nip=czyste, srodowisko=srodowisko, znaleziony=False)
        return WynikGus(
            nip=czyste,
            srodowisko=srodowisko,
            znaleziony=False,
            blad=dane.get("ErrorMessagePl") or f"błąd GUS {dane['ErrorCode']}",
        )
    return WynikGus(
        nip=czyste,
        srodowisko=srodowisko,
        znaleziony=True,
        nazwa=dane.get("Nazwa") or None,
        adres=_adres_z_danych(dane),
        regon=dane.get("Regon") or None,
        zakonczona_dnia=dane.get("DataZakonczeniaDzialalnosci") or None,
    )


def _czytaj_dane(raport: str) -> dict[str, str] | None:
    """Wiersz `<dane>` z raportu wyszukiwania. Pusta treść
    (`DaneSzukajPodmiotyResult` bez `<root>`) znaczy „nie ma podmiotu”.
    Rejestr potrafi zwrócić kilka wpisów na NIP (silosy: CEIDG, rolnicy,
    pozostałe). Wybieramy pierwszy wpis z działalnością czynną (bez daty
    zakończenia), a gdy wszystkie mają datę zakończenia, pierwszy z nich: wynik
    niesie wtedy `DataZakonczeniaDzialalnosci`, więc nie trafia do cache."""
    if not raport.strip():
        return None
    korzen = ET.fromstring(raport)
    wiersze = [{element.tag: (element.text or "").strip() for element in wiersz} for wiersz in korzen.iter("dane")]
    if not wiersze:
        return None
    czynne = [wiersz for wiersz in wiersze if not wiersz.get("DataZakonczeniaDzialalnosci")]
    return (czynne or wiersze)[0]
