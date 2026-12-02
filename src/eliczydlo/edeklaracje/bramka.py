"""Klient bramki e-Deklaracji MF (SOAP 1.1): `sendUnsignDocument` z danymi
autoryzującymi i `requestUPO`. Wysyłka WYŁĄCZNIE na bramkę TESTOWĄ.

Źródło kontraktu: Specyfikacja We-Wy e-Deklaracje v2.4 (MF, 03.01.2019),
 (dane autoryzujące), 4.2 (`sendUnsignDocument`), 4.4
(`requestUPO`), oraz WSDL bramki testowej pobrany
Budowany i testowany na atrapie
transportu (`httpx.MockTransport`, `tests/test_edeklaracje_bramka.py`).

Produkcja jest ODMAWIANA (`sprawdz_czy_wolno_wyslac`): nie ma dokumentu MF
z datą, który potwierdza, że bramka SOAP przyjmuje PIT-36L(21) w wersji
schematu z 2025/2026 (specyfikacja z 2019 r. nie wylicza formularzy).
Dowodem technicznym będzie dopiero udana wysyłka testowa (UPO testowe), a
włączenie produkcji jest. Odmowa stoi PRZED kodem
wysyłki, nie zamiast niego. Klient nie przyjmuje adresu z zewnątrz: adres
bierze z mapy `ADRESY` według środowiska, a środowisko i adres wracają w
`WynikBramki`, żeby warstwa usług nie mogła zapisać testowego UPO jako
złożenia produkcyjnego. Adres produkcyjny w mapie jest pusty (`None`), więc
samo przestawienie `SRODOWISKO_DOZWOLONE` dalej kończy się odmową.

Dane autoryzujące (NIP/PESEL, imię, nazwisko, data urodzenia, kwota
przychodu) nigdy nie są zapisywane ani logowane: dołączane są do dokumentu
wyłącznie w pamięci, tuż przed wysyłką; `DaneAutoryzujace.__repr__` je
maskuje, a komunikaty błędów nazywają pole, nie wartość."""

from __future__ import annotations

import base64
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

import httpx
from lxml import etree

__all__ = [
    "ADRESY",
    "ADRES_PROD",
    "ADRES_TEST",
    "BramkaEDeklaracjiError",
    "DaneAutoryzujace",
    "DaneAutoryzujaceError",
    "OdpytywanieUPOError",
    "SRODOWISKO_DOZWOLONE",
    "WynikBramki",
    "WysylkaProdukcyjnaNiedostepnaError",
    "dolacz_dane_autoryzujace",
    "rok_kwoty_autoryzujacej",
    "sprawdz_czy_wolno_wyslac",
    "sprawdz_status",
    "wyslij",
]

Srodowisko = Literal["test", "prod"]

#: Adres usługi testowej (Specyfikacja We-Wy v2.4 dla środowiska testowego).
#: Zapisany bez końcowego `/`, tak jak adres, pod którym odpowiadał
# `?wsdl`. Treści WSDL (`soap:address`)
#: nie ma w repo, więc postać adresu z WSDL nie jest tu sprawdzona.
ADRES_TEST = "https://test-bramka.edeklaracje.gov.pl/uslugi/dokumenty"

#: Adres usługi produkcyjnej. Dziś tylko
#: do komunikatu odmowy: w `ADRESY` produkcja nie ma adresu.
ADRES_PROD = "https://bramka.e-deklaracje.mf.gov.pl/uslugi/dokumenty"

#: Adres według środowiska. `None` oznacza „nie wysyłać”: włączenie produkcji
#: wymaga dwóch świadomych zmian (tu i w `SRODOWISKO_DOZWOLONE`), a każda z
#: osobna kończy się odmową przed połączeniem.
ADRESY: dict[str, str | None] = {"test": ADRES_TEST, "prod": None}

#: Jedyne środowisko, na które ten moduł wolno dziś wypuścić.
SRODOWISKO_DOZWOLONE = "test"

_NS_SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
_NS_BRAMKA = "https://bramka.e-deklaracje.mf.gov.pl/xsd"
_NS_PODPIS = "http://e-deklaracje.mf.gov.pl/Repozytorium/Definicje/Podpis/"

_HTTP_TIMEOUT_S = 30.0
_POLL_PROBY = 20
_POLL_ODSTEP_S = 3.0

_WZORZEC_NIP = re.compile(r"^[1-9]((\d[1-9])|([1-9]\d))\d{7}$")
_WZORZEC_PESEL = re.compile(r"^\d{11}$")
_MAX_IMIE = 30
_MAX_NAZWISKO = 81


class WysylkaProdukcyjnaNiedostepnaError(RuntimeError):
    """Program odmawia wysyłki na środowisko inne niż testowe. Własny typ
    pakietu: klient e-Deklaracji nie zależy od `jpk` dla jednego wyjątku.
    To nie awaria, tylko odmowa udawania, że wysyłka doszła."""


class BramkaEDeklaracjiError(RuntimeError):
    """Bramka e-Deklaracji odrzuciła żądanie SOAP, zwróciła odpowiedź spoza
    kontraktu albo dokument nie nadaje się do wysłania. Komunikat nie
    zawiera danych autoryzujących."""


class OdpytywanieUPOError(BramkaEDeklaracjiError):
    """Bramka przyjęła dokument do przetwarzania (jest numer referencyjny),
    ale odpytywanie `requestUPO` padło (sieć, SOAP Fault, nie-XML). Numer
    jest w `ref_id` i w komunikacie, żeby stan dało się sprawdzić później."""

    def __init__(self, ref_id: str, srodowisko: str, przyczyna: str) -> None:
        self.ref_id = ref_id
        self.srodowisko = srodowisko
        self.przyczyna = przyczyna
        super().__init__(
            f"Dokument wysłany, numer referencyjny: {ref_id}. Odpytywanie o UPO "
            f"przerwane: {przyczyna} Sprawdź stan później poleceniem "
            f"`edeklaracje status --plik <plik> --numer {ref_id} "
            f"--srodowisko {srodowisko}`."
        )


class DaneAutoryzujaceError(ValueError):
    """Dane autoryzujące łamią XSD `DaneAutoryzujace`. Komunikat nazywa
    pole, nigdy jego wartość (dane osobowe nie trafiają do wyjątków)."""


@dataclass(frozen=True)
class DaneAutoryzujace:
    """Element `DaneAutoryzujace`.

    `kwota` to przychód wykazany w zeznaniu albo rocznym obliczeniu podatku
    za rok `rok_kwoty_autoryzujacej(rok składania)`, albo 0, gdy za ten rok
    nic nie złożono. Program jej nie zgaduje: podaje ją wołający."""

    typ_identyfikatora: Literal["NIP", "PESEL"] = field(repr=False)
    identyfikator: str = field(repr=False)
    imie: str = field(repr=False)
    nazwisko: str = field(repr=False)
    data_urodzenia: date = field(repr=False)
    kwota: Decimal = field(repr=False)

    def __post_init__(self) -> None:
        wzorzec = _WZORZEC_NIP if self.typ_identyfikatora == "NIP" else _WZORZEC_PESEL
        if self.typ_identyfikatora not in ("NIP", "PESEL") or not wzorzec.match(
            self.identyfikator
        ):
            raise DaneAutoryzujaceError(
                f"Pole {self.typ_identyfikatora} danych autoryzujących ma "
                "niepoprawny format (XSD DaneAutoryzujace)."
            )
        if not 1 <= len(self.imie.strip()) <= _MAX_IMIE:
            raise DaneAutoryzujaceError(
                f"Pole ImiePierwsze musi mieć od 1 do {_MAX_IMIE} znaków."
            )
        if not 1 <= len(self.nazwisko.strip()) <= _MAX_NAZWISKO:
            raise DaneAutoryzujaceError(
                f"Pole Nazwisko musi mieć od 1 do {_MAX_NAZWISKO} znaków."
            )
        if self.data_urodzenia < date(1900, 1, 1):
            raise DaneAutoryzujaceError(
                "Pole DataUrodzenia nie może być wcześniejsze niż 1900-01-01."
            )
        # `quantize` dla liczby ponad precyzję kontekstu (np. 1e999) podnosi
        # InvalidOperation; ma to być ten sam błąd pola co dla NaN i Infinity.
        try:
            kwota_ok = (
                self.kwota.is_finite()
                and self.kwota >= 0
                and self.kwota == self.kwota.quantize(Decimal("0.01"))
                and len(self.kwota.quantize(Decimal("0.01")).as_tuple().digits) <= 16
            )
        except (AttributeError, InvalidOperation):
            kwota_ok = False
        if not kwota_ok:
            raise DaneAutoryzujaceError(
                "Pole Kwota musi być liczbą nieujemną z najwyżej dwoma miejscami "
                "po przecinku i najwyżej 16 cyframi."
            )

    def __repr__(self) -> str:
        return "DaneAutoryzujace(***)"

    def __str__(self) -> str:
        return "DaneAutoryzujace(***)"


@dataclass(frozen=True)
class WynikBramki:
    """Odpowiedź bramki na `sendUnsignDocument` albo `requestUPO`.

    `status` jest liczbą ze specyfikacji (200 przyjęte, 3xx w
    trakcie, 4xx odrzucone, 1xx błąd komunikatu albo serwera). `upo_xml` jest
    tylko przy statusie 200. `srodowisko` i `adres` mówią, dokąd naprawdę
    poszło żądanie; zapis złożenia patrzy na nie, nie na stałe modułu.

    Stany wykluczają się: `przyjete`, `upo_niedostepne` (200 bez treści UPO),
    `w_trakcie`, `odrzucone`, `blad_zadania`. Status spoza nich (np. 300,
    5xx) nie ma żadnego stanu i jest pokazywany jako nieobsłużony."""

    ref_id: str | None
    status: int
    status_opis: str
    srodowisko: str
    adres: str
    upo_xml: bytes | None = None

    @property
    def przyjete(self) -> bool:
        return self.status == 200 and self.upo_xml is not None

    @property
    def upo_niedostepne(self) -> bool:
        return self.status == 200 and self.upo_xml is None

    @property
    def w_trakcie(self) -> bool:
        # 301-399, nie 300: w trakcie są kody z przykładów specyfikacji i
        # testów (301, 302, 303, 306). Kod 300 nie jest opisany tu jako
        # przetwarzanie, a nieznany kod nie może przedłużać odpytywania.
        # 102 ("Proszę o ponowne przesłanie żądania UPO", Specyfikacja We-Wy
        # v2.4.2) leży w grupie 1xx, ale jej treść każe powtórzyć
        # samo żądanie requestUPO: dokument nie został odrzucony, więc
        # odpytywanie trwa dalej, jak przy 3xx. Spec nie mówi, ile razy.
        return 301 <= self.status <= 399 or self.status == 102

    @property
    def odrzucone(self) -> bool:
        return 400 <= self.status <= 499

    @property
    def blad_zadania(self) -> bool:
        # Bez 102 (patrz `w_trakcie`): reszta 1xx to wadliwy SOAP albo
        # krytyczny błąd serwera.
        return 100 <= self.status <= 199 and self.status != 102


def rok_kwoty_autoryzujacej(rok_skladania: int) -> int:
    """Rok, z którego pochodzi kwota przychodu w danych autoryzujących:
    rok składania minus 2 (MF: Informacje podstawowe i FAQ; XSD `Kwota`:
    „za rok podatkowy o dwa lata wcześniejszy niż rok, w którym jest
    składany dokument"). Zeznanie za 2026 składane w 2027 -> kwota za 2025."""
    return rok_skladania - 2


def sprawdz_czy_wolno_wyslac(srodowisko: str) -> None:
    """Przepuszcza wyłącznie środowisko testowe, i to tylko wtedy, gdy ma
    ono adres w `ADRESY`. Wołana na wejściu do `wyslij` i `sprawdz_status`
    oraz w warstwie usług, zanim cokolwiek zostanie zapisane."""
    if srodowisko == SRODOWISKO_DOZWOLONE and ADRESY.get(srodowisko):
        return
    raise WysylkaProdukcyjnaNiedostepnaError(
        f"Program NIE wyśle zeznania na środowisko '{srodowisko}' "
        f"({ADRES_PROD}).\n"
        "Brak dokumentu MF z datą, który potwierdza, że bramka SOAP "
        "e-Deklaracji przyjmuje PIT-36L(21) w schemacie z 2025/2026: "
        "Specyfikacja We-Wy v2.4 jest z 2019 r. i nie wylicza formularzy. "
        "To nie jest awaria programu, tylko odmowa udawania, że wysyłka "
        "doszła.\n"
        "CO ZROBIĆ: złóż zeznanie ręcznie, plikiem który już masz "
        "(e-Urząd Skarbowy albo formularz e-Deklaracji), a "
        "UPO wpisz poleceniem `zlozenia dodaj ... --potwierdzenie`. "
        f"Środowisko '{SRODOWISKO_DOZWOLONE}' działa dalej i służy do "
        "sprawdzenia ścieżki; włączenie produkcji wymaga decyzji "
        "właściciela po udanym teście."
    )


def _adres(srodowisko: str) -> str:
    sprawdz_czy_wolno_wyslac(srodowisko)
    adres = ADRESY[srodowisko]
    assert adres is not None
    return adres


def _bezpieczny_parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False
    )


def _lokalna(nazwa: object) -> str:
    return etree.QName(nazwa).localname if isinstance(nazwa, str) else ""


def dolacz_dane_autoryzujace(xml: bytes, dane: DaneAutoryzujace) -> bytes:
    """Dokłada `DaneAutoryzujace` jako OSTATNI element `Deklaracja`
    (specyfikacja 4.2.1) i zwraca bajty do wysłania. Wejście zostaje
    nietknięte: zwrócone bajty żyją tylko w pamięci.

    Odmawia, gdy: to nie jest XML, korzeń nie jest `Deklaracja`, dokument ma
    już `DaneAutoryzujace` albo identyfikator, imię, nazwisko lub data
    urodzenia w `Podmiot1` (`TIdentyfikatorOsobyFizycznej2`) różnią się od
    autoryzujących (bramka odpowiedziałaby statusem 412). Pole nieobecne w
    `Podmiot1` nie jest porównywane."""
    try:
        korzen = etree.fromstring(xml, parser=_bezpieczny_parser())
    except etree.XMLSyntaxError as blad:
        raise BramkaEDeklaracjiError(
            f"Dokument nie jest poprawnym XML-em ({blad.msg})."
        ) from None
    if _lokalna(korzen.tag) != "Deklaracja":
        raise BramkaEDeklaracjiError(
            "Korzeniem dokumentu e-Deklaracji musi być element Deklaracja "
            f"(jest: {_lokalna(korzen.tag) or '?'})."
        )
    if any(_lokalna(dziecko.tag) == "DaneAutoryzujace" for dziecko in korzen):
        raise BramkaEDeklaracjiError(
            "Dokument ma już element DaneAutoryzujace; program dokłada go "
            "sam, tuż przed wysyłką, i nie zapisuje go w pliku."
        )
    oczekiwane = {
        dane.typ_identyfikatora: dane.identyfikator,
        "ImiePierwsze": dane.imie.strip(),
        "Nazwisko": dane.nazwisko.strip(),
        "DataUrodzenia": dane.data_urodzenia.isoformat(),
    }
    for podmiot in korzen:
        if _lokalna(podmiot.tag) != "Podmiot1":
            continue
        for element in podmiot.iter():
            pole = _lokalna(element.tag)
            if pole in oczekiwane and (element.text or "").strip() != oczekiwane[pole]:
                raise BramkaEDeklaracjiError(
                    f"Pole {pole} w Podmiot1 dokumentu różni się od danych "
                    "autoryzujących; bramka odrzuciłaby dokument statusem 412."
                )

    # Nagłówek `nsmap` z prefiksem `podp`, jak w przykładzie specyfikacji 2.11.
    wezel = etree.SubElement(
        korzen, f"{{{_NS_PODPIS}}}DaneAutoryzujace", nsmap={"podp": _NS_PODPIS}
    )
    for nazwa, wartosc in (
        (dane.typ_identyfikatora, dane.identyfikator),
        ("ImiePierwsze", dane.imie.strip()),
        ("Nazwisko", dane.nazwisko.strip()),
        ("DataUrodzenia", dane.data_urodzenia.isoformat()),
        ("Kwota", f"{dane.kwota.quantize(Decimal('0.01')):.2f}"),
    ):
        etree.SubElement(wezel, f"{{{_NS_PODPIS}}}{nazwa}").text = wartosc
    return etree.tostring(korzen, xml_declaration=True, encoding="UTF-8")


def _koperta(operacja: str, pola: list[tuple[str, str]]) -> bytes:
    """Koperta SOAP 1.1 jak w przykładach specyfikacji 4.2.3 i 4.4.3."""
    envelope = etree.Element(
        f"{{{_NS_SOAP}}}Envelope", nsmap={"soapenv": _NS_SOAP, "xsd": _NS_BRAMKA}
    )
    etree.SubElement(envelope, f"{{{_NS_SOAP}}}Header")
    cialo = etree.SubElement(envelope, f"{{{_NS_SOAP}}}Body")
    operacja_el = etree.SubElement(cialo, f"{{{_NS_BRAMKA}}}{operacja}")
    for nazwa, wartosc in pola:
        etree.SubElement(operacja_el, f"{{{_NS_BRAMKA}}}{nazwa}").text = wartosc
    return etree.tostring(envelope, xml_declaration=True, encoding="UTF-8")


def _wywolaj(
    http: httpx.Client, adres: str, operacja: str, pola: list[tuple[str, str]]
) -> etree._Element:
    """POST koperty pod `adres` (z `_adres`); zwraca element odpowiedzi operacji."""
    try:
        r = http.post(
            adres,
            content=_koperta(operacja, pola),
            headers={
                "Content-Type": "text/xml; charset=UTF-8",
                "SOAPAction": f'"urn:{operacja}"',
            },
        )
    except httpx.HTTPError as blad:
        raise BramkaEDeklaracjiError(
            f"Błąd połączenia z bramką e-Deklaracji ({type(blad).__name__})."
        ) from None
    try:
        korzen = etree.fromstring(r.content, parser=_bezpieczny_parser())
    except etree.XMLSyntaxError:
        raise BramkaEDeklaracjiError(
            f"Bramka zwróciła odpowiedź, która nie jest XML-em (HTTP {r.status_code})."
        ) from None
    for element in korzen.iter():
        if _lokalna(element.tag) == f"{operacja}Response":
            return element
    for element in korzen.iter():
        if _lokalna(element.tag) in ("faultstring", "Text"):
            raise BramkaEDeklaracjiError(
                f"SOAP Fault z bramki (HTTP {r.status_code}): "
                f"{(element.text or '').strip()[:200]}"
            )
    raise BramkaEDeklaracjiError(
        f"Odpowiedź bramki bez elementu {operacja}Response (HTTP {r.status_code})."
    )


def _wynik(odpowiedz: etree._Element, *, srodowisko: str, adres: str) -> WynikBramki:
    tresci: dict[str, str] = {}
    upo_xml: bytes | None = None
    for dziecko in odpowiedz:
        nazwa = _lokalna(dziecko.tag)
        tekst = dziecko.text or ""
        if nazwa == "upo":
            if tekst.strip():
                upo_xml = tekst.strip().encode("utf-8")
        else:
            tresci[nazwa] = tekst.strip()
    try:
        status = int(tresci["status"])
    except (KeyError, ValueError):
        raise BramkaEDeklaracjiError(
            "Odpowiedź bramki nie zawiera liczbowego statusu."
        ) from None
    return WynikBramki(
        ref_id=tresci.get("refId") or None,
        status=status,
        status_opis=tresci.get("statusOpis", ""),
        srodowisko=srodowisko,
        adres=adres,
        upo_xml=upo_xml,
    )


def sprawdz_status(
    ref_id: str,
    *,
    srodowisko: str,
    client: httpx.Client | None = None,
) -> WynikBramki:
    """Jedno `requestUPO` dla numeru referencyjnego."""
    adres = _adres(srodowisko)
    wlasny = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        wynik = _wynik(
            _wywolaj(http, adres, "requestUPO", [("refId", ref_id)]),
            srodowisko=srodowisko,
            adres=adres,
        )
    finally:
        if wlasny:
            http.close()
    return WynikBramki(
        ref_id=ref_id,
        status=wynik.status,
        status_opis=wynik.status_opis,
        srodowisko=wynik.srodowisko,
        adres=wynik.adres,
        upo_xml=wynik.upo_xml,
    )


def wyslij(
    xml: bytes,
    dane: DaneAutoryzujace,
    *,
    srodowisko: str,
    client: httpx.Client | None = None,
    przy_numerze: Callable[[WynikBramki], None] | None = None,
    spij: Callable[[float], None] = time.sleep,
    proby: int = _POLL_PROBY,
    odstep_s: float = _POLL_ODSTEP_S,
) -> WynikBramki:
    """`sendUnsignDocument`, potem `requestUPO` aż do rozstrzygnięcia.

    `przy_numerze` jest wołane od razu po odpowiedzi na wysyłkę, zanim
    ruszy polling: numer referencyjny nie może zginąć, jeśli proces padnie
    w trakcie czekania na UPO. Przed każdym `requestUPO`, także pierwszym,
    czeka `odstep_s` (bramka i tak nie ma UPO od razu po przyjęciu).
    Zwraca ostatnią odpowiedź bramki: 200 z UPO (przyjęte), 4xx
    (odrzucone), 1xx (błąd żądania) albo 3xx / 200 bez UPO po wyczerpaniu
    prób (numer referencyjny pozwala sprawdzić stan później).
    Odpowiedź 1xx na wysyłkę (błędny SOAP, prośba o ponowne przesłanie)
    to `BramkaEDeklaracjiError`; awaria w trakcie odpytywania to
    `OdpytywanieUPOError` z numerem referencyjnym."""
    adres = _adres(srodowisko)
    tresc = dolacz_dane_autoryzujace(xml, dane)

    wlasny = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        wysylka = _wynik(
            _wywolaj(
                http,
                adres,
                "sendUnsignDocument",
                [("document", base64.b64encode(tresc).decode("ascii"))],
            ),
            srodowisko=srodowisko,
            adres=adres,
        )
        if wysylka.ref_id is None or 100 <= wysylka.status <= 199 or wysylka.status >= 400:
            raise BramkaEDeklaracjiError(
                f"Bramka nie przyjęła dokumentu do przetwarzania "
                f"(status {wysylka.status}: {wysylka.status_opis})."
            )
        if przy_numerze is not None:
            przy_numerze(wysylka)

        ostatni = wysylka
        for _ in range(proby):
            spij(odstep_s)
            try:
                ostatni = sprawdz_status(
                    wysylka.ref_id, srodowisko=srodowisko, client=http
                )
            except BramkaEDeklaracjiError as blad:
                raise OdpytywanieUPOError(wysylka.ref_id, srodowisko, str(blad)) from None
            if not (ostatni.w_trakcie or ostatni.upo_niedostepne):
                return ostatni
        return ostatni
    finally:
        if wlasny:
            http.close()
