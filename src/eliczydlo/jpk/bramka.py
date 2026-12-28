"""Klient usługi e-Dokumenty MF (JPK): InitUpload, upload, FinishUpload,
Status, UPO.

Przepływ wysyłki JPK_V7M na bramkę (specyfikacja usługi e-Dokumenty;
endpointy potwierdzone swaggerem środowiska testowego MF 5.8.0 i biegami
integratorów):

1. ``POST {base_url}/api/Storage/InitUploadSigned`` z dokumentem
   InitUpload (``jpk.metadane``) w treści ``application/xml``. Przy drodze
   z danymi autoryzującymi (osoba fizyczna) metadane są niepodpisane, ale
   niosą element ``AuthData``; przy drodze z podpisem kwalifikowanym ten
   sam dokument jest wcześniej podpisywany XAdES-BES (poza programem).
2. ``PUT`` zaszyfrowanej części na adres z odpowiedzi
   (``RequestToUploadFileList``) z nagłówkami zwróconymi przez bramkę
   (``x-ms-blob-type``, ``Content-MD5``). Piszemy raz, bez ponawiania:
   wysyłka do urzędu nie jest idempotentna.
3. ``POST {base_url}/api/Storage/FinishUpload`` — JSON z numerem
   referencyjnym sesji; bez tego bramka traktuje sesję jako porzuconą.
4. ``GET {base_url}/api/Storage/Status/{numer}`` w pętli do wyniku
   ostatecznego: kody 100-199 to przetwarzanie w toku, 200 oznacza
   przyjęcie i UPO w polu ``Upo``, 300 to nieprawidłowy numer referencyjny (dotyczy zapytania, nie deklaracji, więc
   wynik pozostaje nierozstrzygnięty), 4xx to odmowa.
   Status potrafi przyjść z HTTP 400 (kody w JSON), więc JSON jest
   czytany niezależnie od kodu HTTP; odpowiedzi 5xx trafiają w ten sam
   budżet prób co przetwarzanie w toku.

Autoryzacja: wyłącznie dane autoryzujące osoby fizycznej (NIP + imię +
nazwisko + data urodzenia + kwota przychodu z zeznania za rok N-2,
zaszyfrowane w ``AuthData``). Token e-Urzędu Skarbowego, który stary
zgadnięty kontrakt obsługiwał, nie istnieje w tej usłudze: bramka
e-Dokumenty przyjmuje dokument autoryzujący albo podpis, nie token.
Spółka z o.o. (brak danych osobowych do autoryzacji) dostaje odmowę w
``sprawdz_tryb_autoryzacji`` z drogą wyjścia na podpis zewnętrzny.

Odmowa proxy wyjścia (CONNECT odrzucony, httpx rzuca ``ProxyError``) jest rozstrzygana
krok po kroku. Do FinishUpload włącznie deklaracja nie została zgłoszona (bramka nie dostała
FinishUpload, sesja nie została domknięta),
więc zwracany jest ``VatJpkError`` z kodem ``jpk.proxy_odmowa`` (próba zamyka się jako
odrzucona). W odpytywaniu o status deklaracja mogła już dojść do urzędu, więc to samo
zdarzenie daje ``jpk.proxy_nierozstrzygniete`` i próba zostaje otwarta.

Testy: przepływ biegnie na atrapie transportu (``httpx.MockTransport``);
bieg na środowisku testowym MF jest osobnym testem ``siec_test``.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from eliczydlo.bledy import KonfiguracjaError, VatJpkError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk import metadane, szyfrowanie

#: Jedyne tryby autoryzacji wysyłki. Na dziś jeden: dane autoryzujące.
#: Podpis zewnętrzny (XAdES-BES nad InitUpload) jest planowaną drugą
#: drogą i nie ma tu jeszcze swojej wartości.
TrybAutoryzacji = Literal["dane_autoryzujace"]

#: Środowiska bramki znane programowi (``config.toml [jpk.bramka]``
#: base_url_test / base_url_prod). Inna wartość to odmowa konfiguracji
#: zanim cokolwiek opuści proces — nigdy żaden host ułożony z reszty.
SRODOWISKA = ("test", "prod")

_HTTP_TIMEOUT_S = 60.0

#: Pytanie o Status jest małe, więc ma krótszy limit odpowiedzi niż wysyłka pliku.
_TIMEOUT_STATUS_S = 15.0

#: Łączny czas oczekiwania na wynik liczony zegarem, niezależnie od liczby prób: zerwane
#: pytania o Status nie mogą przeciągnąć czekania ponad ten limit.
_BUDZET_CZEKANIA_S = 120.0

#: Budżet oczekiwania na wynik: 40 prób co 3 s = 2 min. JPK_V7M za
#: pojedynczy miesiąc wraca z UPO zwykle w kilkadziesiąt sekund;
#: wyczerpanie budżetu NIE jest odmową urzędu — próba zostaje
#: nierozstrzygnięta (``TimeoutError``).
_PROBY_POLLINGU = 40
_ODSTEP_POLLINGU_S = 3.0

#: Kody statusu w toku przetwarzania (100 przyjęto, 101 czeka, 120
#: weryfikacja).
_PRZETWARZANE_OD = 100
_PRZETWARZANE_DO = 199

#: Kody ostateczne odpowiedzi Status.
_KOD_PRZYJETO = 200
_KOD_NIEZNANY_NUMER = 300

#: Odmowa proxy przed FinishUpload: deklaracja nie została zgłoszona (FinishUpload nie
#: doszedł). `uslugi.jpk` zamyka po niej próbę jako odrzuconą.
KOD_PROXY_ODMOWA = "jpk.proxy_odmowa"
#: Ta sama odmowa podczas odpytywania o status, czyli po FinishUpload: bramka mogła
#: już przyjąć deklarację, więc próba zostaje nierozstrzygnięta.
KOD_PROXY_NIEROZSTRZYGNIETE = "jpk.proxy_nierozstrzygniete"
#: Jawne odrzucenie deklaracji przez bramkę: werdykt w Status (kod 4xx)
#: albo odpowiedź 4xx z kodem bramki na InitUpload/FinishUpload. Bramka odpowiedziała
#: decyzją, więc `uslugi.jpk` zamyka próbę jako odrzuconą i zapisuje treść odpowiedzi.
KOD_ODRZUCENIE = "jpk.bramka.odrzucenie"
#: Błąd po stronie bramki, który nie jest decyzją ani odmową przed siecią, po FinishUpload
#: (Status bez kodu, odpowiedź bez JSON-a na FinishUpload, 5xx): nie wiadomo, czy deklaracja
#: doszła, więc próba zostaje otwarta. Przed FinishUpload ten sam błąd dostaje `KOD_NIE_ZGLOSZONO`.
KOD_BRAMKA = "jpk.bramka"
#: Błąd InitUpload albo Put Blob przed FinishUpload (5xx, odpowiedź bez oczekiwanej treści,
#: zerwane połączenie, rozjazd adresów uploadu): FinishUpload nie doszedł, więc deklaracja
#: nie została zgłoszona. `uslugi.jpk` zamyka próbę sama, bez wiersza rejestru złożeń.
KOD_NIE_ZGLOSZONO = "jpk.bramka.nie_zgloszono"
#: Duplikat dokumentu, który urząd już przetworzył (InitUpload 170, Status 407 i 411).
#: Identyczny plik jest w urzędzie, więc to NIE jest odrzucenie deklaracji: próba zostaje
#: nierozstrzygnięta, a treść urzędu (numer referencyjny oryginału, jeśli podany) idzie do `szczegoly`.
KOD_DUPLIKAT = "jpk.bramka.duplikat"
_KODY_DUPLIKATU = frozenset({"170", "407", "411"})
_WSKAZOWKA_DUPLIKATU = (
    "Deklaracja jest już w urzędzie, więc próba nie jest zamykana jako odrzucona. "
    "CO ZROBIĆ: sprawdź w e-Urzędzie Skarbowym, czy deklaracja za ten okres jest złożona, "
    "i nie wysyłaj jej ponownie na ślepo."
)


@dataclass(frozen=True)
class InstrukcjaUploadu:
    """Jedna część do wysłania na magazyn Azure (Put Blob)."""

    nazwa_bloba: str
    nazwa_pliku: str
    url: str
    metoda: str
    nagłówki: dict[str, str]
@dataclass(frozen=True)
class WynikWysylkiJPK:
    numer_referencyjny: str
    status_kod: int | None
    status_opis: str | None
    upo_ref: str | None
    upo_xml: bytes | None

    @property
    def przetworzone(self) -> bool:
        return self.upo_xml is not None


def wysylka_z_programu(cfg: Konfiguracja) -> bool:
    """Czy program wysyła JPK sam, bramką MF. Dane autoryzujące istnieją tylko dla JDG (osoba fizyczna), więc
    spółka wysyła plikiem podpisanym zewnętrznie. Ten warunek czyta bramka i skrzynka, bo tylko one wiedzą,
    czy certyfikat MF do bramki w ogóle dotyczy podmiotu."""
    return cfg.forma_prawna == "jdg"


def sprawdz_tryb_autoryzacji(cfg: Konfiguracja, tryb: TrybAutoryzacji) -> None:
    """Dane autoryzujące istnieją wyłącznie dla podatnika będącego osobą
    fizyczną.

    Kwota przychodu z zeznania, imię, nazwisko i data urodzenia są
    danymi z PIT-u konkretnego człowieka — spółka nie ma czym ich
    wypełnić, bo PIT-u nie składa. Autoryzacja spółki to podpis
    kwalifikowany albo pieczęć elektroniczna nad dokumentem InitUpload
    (usługa przyjmuje ``InitUploadSigned`` z parametrem
    ``enableValidateQualifiedSignature``) — tej drogi program jeszcze nie
    ma, więc odmawia zanim cokolwiek opuści proces, a nie po
    potwierdzeniu wysyłki.

    Forma prawna jest czytana BEZ wartości domyślnej razem z resztą
    konfiguracji: podmiot bez ustalonej formy nie ma rozpoznawalnej
    drogi autoryzacji i dostaje odmowę konfiguracji, nie przypisanie."""
    if wysylka_z_programu(cfg):
        return
    raise KonfiguracjaError(
        f"Tryb autoryzacji 'dane_autoryzujace' nie istnieje dla podmiotu o "
        f"forma_prawna = {cfg.forma_prawna!r}. Dane autoryzujące to NIP plus "
        "imię, nazwisko, data urodzenia i kwota przychodu z zeznania PIT — "
        "dane osoby fizycznej, której spółka nie ma i nie może mieć.\n"
        "CO ZROBIĆ: złóż deklarację plikiem podpisanym podpisem "
        "kwalifikowanym albo pieczęcią elektroniczną spółki (e-Urząd "
        "Skarbowy, Płatności i deklaracje -> e-bramka JPK_VAT; aplikacja "
        "Klient JPK 2.0). Wysyłka z programu za pomocą podpisu "
        "zewnętrznego jest planowaną drugą drogą tej samej bramki.",
        kod="konfiguracja.jpk_tryb_autoryzacji_nieobslugiwany",
    )


def sprawdz_srodowisko(srodowisko: str) -> None:
    """Odmowa środowiska spoza ``SRODOWISKA`` — przed jakimkolwiek
    żądaniem sieciowym. Wołana w ``uslugi.jpk`` przed wierszem próby
    (odmowa nie zostawia śladu wysyłki) i tutaj, na wejściu do ``wyslij``,
    żeby żadna inna droga do bramki nie omijała odmowy."""
    if srodowisko not in SRODOWISKA:
        raise KonfiguracjaError(
            f"Środowisko bramki {srodowisko!r} nie istnieje — dozwolone: "
            f"{', '.join(SRODOWISKA)}. Adresy są w config.toml "
            "[jpk.bramka] (base_url_test, base_url_prod).",
            kod="konfiguracja.jpk_srodowisko_nieznane",
        )


def _przygotuj(
    xml_bytes: bytes,
    *,
    cfg: Konfiguracja,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji,
    sciezka_xml: Path | None,
    rok_skladania: int | None,
) -> tuple[szyfrowanie.PaczkaZaszyfrowana, bytes]:
    """Wszystko, co bramka może odmówić przed InitUpload, bez sieci: środowisko, tryb
    autoryzacji, kwota przychodu i dane autoryzujące, szyfrowanie paczki, nazwa pliku
    oraz treść InitUpload. Zwraca paczkę i treść InitUpload."""
    sprawdz_srodowisko(srodowisko)
    sprawdz_tryb_autoryzacji(cfg, tryb_autoryzacji)
    rok = rok_skladania if rok_skladania is not None else date.today().year
    dane_autoryzujace = metadane.dane_autoryzujace_z_konfiguracji(cfg, rok)
    # Walidacja dokumentu autoryzującego PRZED utworzeniem sesji: odmowa
    # kwoty, imienia czy daty po InitUpload zostawiłaby sesję bez wyniku.
    dane_autoryzujace.xml()

    nazwa_pliku = sciezka_xml.name if sciezka_xml is not None else "JPK_V7M.xml"
    paczka = szyfrowanie.szyfruj_paczke(xml_bytes, srodowisko, nazwa_pliku)
    init_upload = metadane.init_upload_z_paczki(xml_bytes, paczka, dane_autoryzujace)
    return paczka, init_upload


def sprawdz_przed_sesja(
    xml_bytes: bytes,
    *,
    cfg: Konfiguracja,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji = "dane_autoryzujace",
    sciezka_xml: Path | None = None,
    rok_skladania: int | None = None,
) -> None:
    """Odmowy bramki przed InitUpload, bez sieci. `uslugi.jpk` woła to PRZED wierszem
    próby, bo odmowa nie jest nierozstrzygniętą wysyłką: po uzupełnieniu configu taki
    wiersz blokowałby kolejne podejście. `wyslij` przechodzi przez tę samą `_przygotuj`,
    więc reguła jest jedna; szyfrowanie jednej paczki powtarza się tanio."""
    _przygotuj(
        xml_bytes,
        cfg=cfg,
        srodowisko=srodowisko,
        tryb_autoryzacji=tryb_autoryzacji,
        sciezka_xml=sciezka_xml,
        rok_skladania=rok_skladania,
    )


def wyslij(
    base_url: str,
    xml_bytes: bytes,
    *,
    cfg: Konfiguracja,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji = "dane_autoryzujace",
    client: httpx.Client | None = None,
    sciezka_xml: Path | None = None,
    rok_skladania: int | None = None,
    proby_pollingu: int = _PROBY_POLLINGU,
    odstep_pollingu_s: float = _ODSTEP_POLLINGU_S,
    po_init_upload: Callable[[str], None] | None = None,
) -> WynikWysylkiJPK:
    """Wysyła wygenerowany plik JPK na bramkę e-Dokumenty MF.

    `base_url` to adres środowiska z ``config.toml [jpk.bramka]`` — host
    usługi bez ścieżki ``/api``. `srodowisko` wybiera certyfikat MF do
    zaszyfrowania klucza AES (każde środowisko ma własny klucz publiczny)
    i jest sprawdzane przed pierwszym żądaniem. Wszystkie odmowy (forma
    prawna, dane autoryzujące, nazwa pliku, certyfikat) stają PRZED
    ``InitUpload`` — sesja wysyłki nie powstaje dla dokumentu, który nie
    jest gotowy.

    `rok_skladania` domyślnie rok bieżący; decyduje, z którego zeznania
    brana jest kwota autoryzująca (N-2). Parametry pollingu są tu dla
    testów; program biegnie na domyślnych.

    `po_init_upload` dostaje numer referencyjny zaraz po InitUpload, zanim
    cokolwiek pójdzie dalej: wołający zapisuje go w wierszu próby, więc
    błąd transportu później nie gubi numeru, pod którym urząd przyjął dokument."""
    paczka, init_upload = _przygotuj(
        xml_bytes,
        cfg=cfg,
        srodowisko=srodowisko,
        tryb_autoryzacji=tryb_autoryzacji,
        sciezka_xml=sciezka_xml,
        rok_skladania=rok_skladania,
    )

    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        try:
            numer_referencyjny, instrukcje = _init_upload(http, base_url, init_upload)
        except VatJpkError as blad:
            raise _przed_zgloszeniem(blad) from blad
        except httpx.TransportError as blad:
            raise _zerwanie_przed_zgloszeniem(blad) from blad
        if po_init_upload is not None:
            po_init_upload(numer_referencyjny)
        try:
            _wyslij_czesci(http, paczka, instrukcje)
        except VatJpkError as blad:
            raise _przed_zgloszeniem(blad) from blad
        except httpx.TransportError as blad:
            raise _zerwanie_przed_zgloszeniem(blad) from blad
        _zakoncz(http, base_url, numer_referencyjny, instrukcje)

        kod, opis, details, upo = _czekaj_na_status(
            http, base_url, numer_referencyjny, proby_pollingu, odstep_pollingu_s
        )
        return WynikWysylkiJPK(
            numer_referencyjny=numer_referencyjny,
            status_kod=kod,
            status_opis=opis,
            # Ta usługa nie daje osobnego numeru UPO: potwierdzenie
            # przychodzi w polu Upo odpowiedzi Status.
            upo_ref=None,
            upo_xml=_upo_bajty(upo) if upo else None,
        )
    finally:
        if wlasny_klient:
            http.close()


def _przed_zgloszeniem(blad: VatJpkError) -> VatJpkError:
    """Błąd InitUpload albo Put Blob, zanim sesja została domknięta FinishUpload: deklaracja na pewno
    nie jest zgłoszona, więc to nie jest niepewny wynik. Decyzja bramki (`KOD_ODRZUCENIE`,
    `KOD_DUPLIKAT`) i odmowa proxy zostają ze swoim kodem; każdy inny błąd kroku dostaje
    `KOD_NIE_ZGLOSZONO`."""
    if blad.kod != KOD_BRAMKA:
        return blad
    return VatJpkError(str(blad), kod=KOD_NIE_ZGLOSZONO)


def _zerwanie_przed_zgloszeniem(blad: httpx.TransportError) -> VatJpkError:
    """Zerwane połączenie przy InitUpload albo Put Blob (laptop bez sieci): FinishUpload nie doszedł."""
    return VatJpkError(
        f"Połączenie z bramką zerwało się przed domknięciem sesji ({type(blad).__name__}: {blad}). "
        "Deklaracja nie została zgłoszona: FinishUpload nie doszedł.",
        kod=KOD_NIE_ZGLOSZONO,
    )


def _init_upload(
    http: httpx.Client,
    base_url: str,
    init_upload: bytes,
) -> tuple[str, list[InstrukcjaUploadu]]:
    """Krok 1: otwarcie sesji wysyłki metadanymi InitUpload."""
    odpowiedz = _zadanie(
        http,
        "POST",
        f"{base_url}/api/Storage/InitUploadSigned",
        kod_proxy=KOD_PROXY_ODMOWA,
        content=init_upload,
        headers={"Content-Type": "application/xml"},
    )
    if odpowiedz.status_code >= 400:
        raise _blad_odpowiedzi(odpowiedz, "InitUpload", decyzja=True)
    # 2xx bez obiektu JSON (np. strona z proxy) to odpowiedź spoza kontraktu, a nie wyjątek dekodowania:
    # `_przed_zgloszeniem` zamienia ją na `KOD_NIE_ZGLOSZONO`, bo FinishUpload nie doszedł.
    try:
        dane = odpowiedz.json()
    except ValueError:
        dane = None
    if not isinstance(dane, dict):
        raise _nieoczekiwana_odpowiedz("InitUpload", "treści JSON (obiektu)", odpowiedz)
    numer = dane.get("ReferenceNumber")
    if not isinstance(numer, str) or not numer.strip():
        raise _nieoczekiwana_odpowiedz("InitUpload", "ReferenceNumber", odpowiedz)
    instrukcje: list[InstrukcjaUploadu] = []
    for element in dane.get("RequestToUploadFileList") or []:
        if not isinstance(element, dict):
            continue
        nagłówki = {
            str(para["Key"]): str(para["Value"])
            for para in element.get("HeaderList") or []
            if isinstance(para, dict) and "Key" in para
        }
        url = element.get("Url")
        if not isinstance(url, str) or not url:
            raise _nieoczekiwana_odpowiedz(
                "InitUpload", "RequestToUploadFileList/Url", odpowiedz
            )
        instrukcje.append(
            InstrukcjaUploadu(
                nazwa_bloba=str(element.get("BlobName", "")),
                nazwa_pliku=str(element.get("FileName", "")),
                url=url,
                metoda=str(element.get("Method", "PUT")).upper() or "PUT",
                nagłówki=nagłówki,
            )
        )
    if not instrukcje:
        raise _nieoczekiwana_odpowiedz("InitUpload", "RequestToUploadFileList", odpowiedz)
    return numer, instrukcje


def _wyslij_czesci(
    http: httpx.Client,
    paczka: szyfrowanie.PaczkaZaszyfrowana,
    instrukcje: list[InstrukcjaUploadu],
) -> None:
    """Krok 2: Put Blob zaszyfrowanej części, nagłówkami z bramki.

    Program deklaruje w metadanych dokładnie jedną część (limit w
    ``szyfrowanie.szyfruj_paczke``); inna liczba adresów oznacza rozjazd
    kontraktu i odmowę, bo wysłanie części pod zły adres pozostawiałoby
    sesję, której bramka nie skompletuje."""
    if len(instrukcje) != 1:
        raise VatJpkError(
            f"Bramka zwróciła {len(instrukcje)} adresów uploadu, a metadane "
            "deklarują 1 część — rozjazd między InitUpload a odpowiedzią "
            "bramki.",
            kod=KOD_BRAMKA,
        )
    instrukcja = instrukcje[0]
    odpowiedz = _zadanie(
        http,
        instrukcja.metoda,
        instrukcja.url,
        kod_proxy=KOD_PROXY_ODMOWA,
        content=paczka.zaszyfrowane,
        headers=instrukcja.nagłówki,
    )
    if odpowiedz.status_code >= 400:
        raise _blad_odpowiedzi(odpowiedz, "Put Blob", decyzja=False)


def _zakoncz(
    http: httpx.Client,
    base_url: str,
    numer_referencyjny: str,
    instrukcje: list[InstrukcjaUploadu],
) -> None:
    """Krok 3: domknięcie sesji listą nazw blobów (FinishUpload)."""
    odpowiedz = _zadanie(
        http,
        "POST",
        f"{base_url}/api/Storage/FinishUpload",
        kod_proxy=KOD_PROXY_ODMOWA,
        json={
            "ReferenceNumber": numer_referencyjny,
            "AzureBlobNameList": [i.nazwa_bloba for i in instrukcje],
        },
    )
    if odpowiedz.status_code >= 400:
        raise _blad_odpowiedzi(odpowiedz, "FinishUpload", decyzja=True)


def _status(
    http: httpx.Client, base_url: str, numer_referencyjny: str
) -> tuple[int, str, str, str | None] | None:
    """Jedno pytanie o status.

    Zwraca (kod, opis, details, upo), gdy odpowiedź jest czytelnym
    statusem — kod siedzi w JSON niezależnie od HTTP 200/400. Zwraca
    ``None`` dla odpowiedzi 5xx i bez JSON-a (serwer, nie decyzja o
    dokumencie) oraz dla błędu transportu (zerwane połączenie, timeout):
    takie pytanie nie rozstrzyga i trafia w budżet prób. Odpowiedź 4xx bez
    czytelnego statusu jest natomiast ostateczna — adres albo kontrakt nie
    działa i odpytywanie nic nie zmieni."""
    try:
        odpowiedz = _zadanie(
            http,
            "GET",
            f"{base_url}/api/Storage/Status/{numer_referencyjny}",
            kod_proxy=KOD_PROXY_NIEROZSTRZYGNIETE,
            numer=numer_referencyjny,
            headers={"Accept": "application/json"},
            timeout=_TIMEOUT_STATUS_S,
        )
    except httpx.TransportError:
        # Zerwanie po stronie klienta nie mówi, co bramka zdecydowała o dokumencie.
        # Liczy się w budżet prób, a numer jest już zapisany w wierszu próby.
        return None
    try:
        dane = odpowiedz.json()
    except ValueError:
        dane = None
    kod = dane.get("Code") if isinstance(dane, dict) else None
    if isinstance(kod, int):
        return (
            kod,
            str(dane.get("Description", "")),
            str(dane.get("Details", "")),
            str(dane["Upo"]) if dane.get("Upo") else None,
        )
    # Odmowa ostateczna to wyłącznie 4xx bez kodu w JSON (adres albo
    # kontrakt nie działa — odpytywanie nic nie zmieni). 5xx bez kodu to
    # awaria serwera, nie decyzja o dokumencie: zwraca ``None`` i trafia
    # w budżet prób, dokładnie jak odpowiedź bez JSON-a.
    if 400 <= odpowiedz.status_code < 500:
        raise _blad_odpowiedzi(odpowiedz, "Status", decyzja=False)
    return None


def _ocen_status(kod: int, opis: str, details: str) -> bool:
    """Werdykt jednej odpowiedzi Status, wspólny dla pollingu (`_czekaj_na_status`) i dopytania
    (`sprawdz_status`): True, gdy bramka przyjęła deklarację (200); False, gdy nadal przetwarza;
    wyjątek, gdy wynik jest ostateczny: duplikat (`KOD_DUPLIKAT`) albo odmowa (`KOD_ODRZUCENIE`)."""
    if kod == _KOD_PRZYJETO:
        return True
    if str(kod) in _KODY_DUPLIKATU:
        raise VatJpkError(
            f"Bramka e-Dokumenty uznała deklarację za duplikat (Status {kod}: {opis})."
            + (f" Szczegóły urzędu: {details}" if details else "")
            + f" {_WSKAZOWKA_DUPLIKATU}",
            kod=KOD_DUPLIKAT,
        )
    if kod == _KOD_NIEZNANY_NUMER:
        # 300 dotyczy numeru w zapytaniu, nie decyzji o deklaracji: próba zostaje otwarta.
        return False
    if 400 <= kod < 500:
        raise VatJpkError(
            f"Bramka e-Dokumenty zakończyła przetwarzanie "
            f"deklaracji odmownie (Status {kod}: {opis})."
            + (f" Szczegóły urzędu: {details}" if details else ""),
            kod=KOD_ODRZUCENIE,
        )
    return False


def _nierozstrzygniete(numer: str, kod: int, opis: str, *, budzet: str = "") -> TimeoutError:
    """Wynik nierozstrzygnięty: bramka nie przyjęła ani nie odrzuciła deklaracji (1xx w toku, 300).
    To `TimeoutError`, nie `VatJpkError`, więc `uslugi.jpk` zostawia próbę otwartą."""
    stan = (
        "wciąż przetwarza deklarację"
        if _PRZETWARZANE_OD <= kod <= _PRZETWARZANE_DO
        else "nie rozstrzygnęła deklaracji"
    )
    return TimeoutError(
        f"Bramka {stan} (numer {numer}, Status {kod}: {opis}){budzet} — wynik pozostaje "
        "nierozstrzygnięty. Dopytanie o status tym samym numerem referencyjnym: "
        "`jpk dopytaj-status` (albo przycisk w oknie VAT i JPK)."
    )


def sprawdz_status(
    base_url: str,
    numer_referencyjny: str,
    *,
    client: httpx.Client | None = None,
) -> WynikWysylkiJPK:
    """Jedno pytanie o status po numerze referencyjnym sesji, bez pollingu. Służy do dopytania
    o próbę, której wyniku program nie zapisał (zerwane połączenie, wyczerpany budżet).

    Kody interpretuje `_ocen_status`, tak jak `wyslij`: przyjęcie (200) daje wynik z UPO,
    duplikat i odmowa to wyjątki z kodami `KOD_DUPLIKAT` i `KOD_ODRZUCENIE`. Kod w toku, 300, odpowiedź
    bez czytelnego statusu i błąd transportu to `TimeoutError`: wynik nadal jest nierozstrzygnięty."""
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        wynik = _status(http, base_url, numer_referencyjny)
    finally:
        if wlasny_klient:
            http.close()
    if wynik is None:
        raise TimeoutError(
            f"Bramka nie zwróciła czytelnego statusu deklaracji ({numer_referencyjny}) — wynik "
            "pozostaje nierozstrzygnięty. Dopytaj ponownie tym samym numerem."
        )
    kod, opis, details, upo = wynik
    if not _ocen_status(kod, opis, details):
        raise _nierozstrzygniete(numer_referencyjny, kod, opis)
    return WynikWysylkiJPK(
        numer_referencyjny=numer_referencyjny,
        status_kod=kod,
        status_opis=opis,
        upo_ref=None,
        upo_xml=_upo_bajty(upo) if upo else None,
    )


def _czekaj_na_status(
    http: httpx.Client,
    base_url: str,
    numer_referencyjny: str,
    proby: int,
    odstep_s: float,
) -> tuple[int, str, str, str | None]:
    """Krok 4: polling do wyniku ostatecznego albo wyczerpania budżetu.

    Odmowa urzędu (kod 4xx) to `VatJpkError` (kod `jpk.bramka.odrzucenie`)
    z opisem i szczegółami urzędu. Duplikat (Status 407 i 411) to `KOD_DUPLIKAT`, nie odmowa.
    Wyczerpany budżet to `TimeoutError`: wynik
    pozostaje NIEZNANY (deklaracja może być wciąż przetwarzana albo
    przyjęta), więc próba po stronie programu zostaje nierozstrzygnięta
    zamiast udawać odmowę — numer referencyjny pozwala dopytać ponownie. Budżet to liczba
    prób albo łączny czas `_BUDZET_CZEKANIA_S`, zależnie od tego, co pierwsze."""
    ostatni: tuple[int, str] | None = None
    start = time.monotonic()
    wykonane = 0
    for próba in range(max(1, proby)):
        wynik = _status(http, base_url, numer_referencyjny)
        wykonane += 1
        if wynik is not None:
            kod, opis, details, _upo = wynik
            if _ocen_status(kod, opis, details):
                return wynik
            ostatni = (kod, opis)
        if time.monotonic() - start >= _BUDZET_CZEKANIA_S:
            break
        if próba < proby - 1 and odstep_s > 0:
            time.sleep(odstep_s)
    if ostatni is not None:
        kod, opis = ostatni
        raise _nierozstrzygniete(
            numer_referencyjny,
            kod,
            opis,
            budzet=f" po {wykonane} odpytaniach co {odstep_s:g} s, budżet oczekiwania wyczerpany",
        )
    raise TimeoutError(
        f"Bramka nie zwróciła czytelnego statusu deklaracji "
        f"({numer_referencyjny}) po {wykonane} próbach — wynik pozostaje "
        "nierozstrzygnięty."
    )


def _zadanie(
    http: httpx.Client,
    metoda: str,
    url: str,
    *,
    kod_proxy: str,
    numer: str | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """Jedno żądanie do bramki albo magazynu. Odmowa proxy zamienia się w
    `VatJpkError` z nazwą hosta, treścią błędu z httpcore i wskazówką; pozostałe
    błędy transportu lecą bez zmian, bo one nie rozstrzygają, czy żądanie doszło."""
    try:
        return http.request(metoda, url, **kwargs)
    except httpx.ProxyError as blad:
        host = urlsplit(url).hostname or url
        raise VatJpkError(
            _komunikat_proxy(host, kod_proxy, str(blad), numer=numer), kod=kod_proxy
        ) from blad


def _komunikat_proxy(host: str, kod: str, szczegol: str, *, numer: str | None = None) -> str:
    """Czytelna odmowa proxy. `szczegol` to treść wyjątku (np. `407 Proxy Authentication
    Required` albo `403 Forbidden`), bo od niej zależy wskazówka: 403 to lista domen, 407 to
    poswiadczenia proxy, a odmowa bez kodu zostaje ogoólna."""
    przyczyna = _przyczyna_proxy(szczegol)
    if kod == KOD_PROXY_ODMOWA:
        return (
            f"Proxy wyjścia odmówiło połączenia z {host} ({szczegol}). Deklaracja "
            "JPK_V7M nie została zgłoszona: sesja w bramce MF nie została domknięta "
            "(FinishUpload nie doszedł), więc bramka nie dostała sygnału zakończenia. "
            f"CO ZROBIĆ: {przyczyna}"
        )
    zdanie_numeru = f" (numer referencyjny {numer})" if numer else ""
    return (
        f"Proxy wyjścia odmówiło połączenia z {host} ({szczegol}) podczas odpytywania o status "
        f"deklaracji{zdanie_numeru}. Bramka MF mogła już przyjąć deklarację, więc próba zostaje "
        "nierozstrzygnięta: nie wysyłaj deklaracji ponownie. CO ZROBIĆ: sprawdź w "
        "e-Urzędzie Skarbowym, czy deklaracja za ten okres jest zarejestrowana."
    )


def _przyczyna_proxy(szczegol: str) -> str:
    """Wskazówka dla operatora zależna od kodu, który proxy zwróciło w CONNECT."""
    if "407" in szczegol:
        return (
            "proxy wymaga uwierzytelnienia (407): sprawdź hasło proxy w "
            "secrets.toml i restart eliczydlo-proxy, a nie listy domen"
        )
    if "403" in szczegol:
        return (
            "proxy odrzuciło host (403): sprawdź, czy host jest na liście "
            "/etc/eliczydlo/proxy-domeny.txt; hosty usługi e-Dokumenty wpisz dokładnie, "
            "a magazyny Azure Blob MF wzorcem: wzorzec:mf-magazyn-jpk (produkcja) albo "
            "wzorzec:mf-magazyn-jpk-tst (test). Po zmianie listy zrestartuj eliczydlo-proxy "
            "i ponów wysyłkę"
        )
    return (
        "sprawdź, czy host jest na liście /etc/eliczydlo/proxy-domeny.txt i czy proxy "
        "działa; po zmianie zrestartuj eliczydlo-proxy i ponów wysyłkę"
    )


def _upo_bajty(upo: str) -> bytes:
    """Pole Upo odpowiedzi Status: XML potwierdzenia albo Base64 jego
    bajtów (obie formy widzieli integratorzy w różnych wersjach usługi)."""
    if upo.lstrip().startswith("<"):
        return upo.encode("utf-8")
    czyste = "".join(upo.split())
    return base64.b64decode(czyste.encode("ascii"))


def _blad_odpowiedzi(odpowiedz: httpx.Response, krok: str, *, decyzja: bool) -> VatJpkError:
    """Odmowa z odpowiedzi HTTP: JSON bramki (Code/Message/RequestId) albo surowe
    ciało (Azure Blob zwraca XML błędu).

    `decyzja=True` to odpowiedź bramki z kodem i treścią 4xx (jawna odmowa, np.
    złe metadane): kod `KOD_ODRZUCENIE`, próba zamyka się jako odrzucona. 5xx i odpowiedź
    bez JSON-a to nie decyzja: `KOD_BRAMKA`, a przed FinishUpload `_przed_zgloszeniem` zamienia go
    na `KOD_NIE_ZGLOSZONO`."""
    try:
        dane = odpowiedz.json()
    except ValueError:
        dane = None
    jawne_odrzucenie = decyzja and 400 <= odpowiedz.status_code < 500
    if isinstance(dane, dict) and dane.get("Code") is not None:
        komunikat = dane.get("Message") or dane.get("Description") or ""
        zlecenie = dane.get("RequestId", "")
        if str(dane.get("Code")) in _KODY_DUPLIKATU:
            return VatJpkError(
                f"{krok}: bramka e-Dokumenty odpowiedziała HTTP "
                f"{odpowiedz.status_code} (Code={dane.get('Code')}): {komunikat}. "
                f"{_WSKAZOWKA_DUPLIKATU}",
                kod=KOD_DUPLIKAT,
            )
        return VatJpkError(
            f"{krok}: bramka e-Dokumenty odpowiedziała HTTP "
            f"{odpowiedz.status_code} (Code={dane.get('Code')}): {komunikat}"
            + (f", RequestId={zlecenie}" if zlecenie else ""),
            kod=KOD_ODRZUCENIE if jawne_odrzucenie else KOD_BRAMKA,
        )
    treść = odpowiedz.text.strip().replace("\n", " ")[:200]
    return VatJpkError(
        f"{krok}: serwer odpowiedział HTTP {odpowiedz.status_code}: {treść}",
        kod=KOD_BRAMKA,
    )


def _nieoczekiwana_odpowiedz(
    krok: str, pole: str, odpowiedz: httpx.Response
) -> VatJpkError:
    return VatJpkError(
        f"{krok}: bramka e-Dokumenty nie zwróciła pola {pole} (HTTP "
        f"{odpowiedz.status_code}) — odpowiedź nie pasuje do kontraktu "
        "usługi.",
        kod=KOD_BRAMKA,
    )
