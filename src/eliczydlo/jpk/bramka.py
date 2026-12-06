"""Klient e-bramki JPK_VAT.

Wysyłka JPK_V7M tokenem z e-Urzędu Skarbowego (wariant podstawowy) albo
danymi autoryzującymi (wariant zapasowy: NIP + kwota przychodu z zeznania
za 2024 r.). Budowany i testowany WYŁĄCZNIE na atrapie transportu
(`httpx.MockTransport`, `tests/test_jpk_bramka.py`).

Wysyłka na środowisko inne niż testowe jest ODMAWIANA
(`sprawdz_czy_wolno_wyslac` -> `WysylkaProdukcyjnaNiedostepnaError`), bo
kontrakt REST bramki nie jest potwierdzony dokumentacją MF. Odmowa stoi
PRZED kodem wysyłki, nie zamiast niego — kod zostaje gotowy do włączenia.

Blokada, którą ten moduł jawnie egzekwuje:
ani token e-US, ani kwota przychodu za 2024 nie są znane na dziś. Obie
wartości podnoszą `KonfiguracjaError` z instrukcją, skąd je wziąć —
NIGDY cichego zera ani domyślnej wartości (błędna kwota autoryzująca =
deklaracja odrzucona i traktowana jak niezłożona).

Druga blokada, dołożona przy wariant zapasowy `dane_autoryzujace`
jest ODMAWIANY podmiotowi niebędącemu osobą fizyczną
(`sprawdz_tryb_autoryzacji`). Tryb domyślny — token e-US — przechodzi dla
obu form prawnych, bo token należy do podmiotu, nie do człowieka."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import sekrety
from eliczydlo.core.config import Konfiguracja

TrybAutoryzacji = Literal["token_eus", "dane_autoryzujace"]

_HTTP_TIMEOUT_S = 30.0
_POLL_PROBY = 20
_POLL_ODSTEP_S = 3.0

#: Jedyne środowisko, na które ten moduł wolno dziś wypuścić. Wszystko inne
#: (w tym 'prod') przechodzi przez `sprawdz_czy_wolno_wyslac` i jest
#: odmawiane — patrz uzasadnienie tam.
SRODOWISKO_DOZWOLONE = "test"


class BramkaJPKError(RuntimeError):
    """Wysyłka JPK do e-bramki nieudana — API odrzuciło żądanie albo
    przetwarzanie zakończyło się błędem po stronie bramki."""


class WysylkaProdukcyjnaNiedostepnaError(RuntimeError):
    """Program odmawia wysyłki deklaracji na środowisko inne niż testowe,
    bo nie ma potwierdzonej specyfikacji bramki e-US.

    To NIE jest awaria: kod klienta istnieje i przechodzi testy na atrapie
    transportu, ale kontrakt REST (ścieżki, pola JSON, nagłówki) został
    zaprojektowany przez analogię do KSeF, a nie odczytany z dokumentacji
    MF. Wysyłka „udana" wobec zgadniętego kontraktu wygląda po stronie
    programu tak samo jak wysyłka realna — i to jest właśnie ta wersja
    błędu, która kosztuje najwięcej: właściciel uwierzyłby, że deklaracja
    poszła."""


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


def sprawdz_tryb_autoryzacji(cfg: Konfiguracja, tryb: TrybAutoryzacji) -> None:
    """Bramka na TRYB autoryzacji: `dane_autoryzujace` istnieją wyłącznie
    dla podatnika będącego osobą fizyczną.

    Kwota przychodu z zeznania jest daną z PIT-u konkretnego człowieka —
    spółka nie ma czym jej wypełnić, bo nie składa PIT-u. Autoryzuje się
    tokenem e-US (tryb domyślny tego modułu, `wyslij`) albo podpisem
    kwalifikowanym / pieczęcią elektroniczną poza programem.

    Dlaczego to jest ODDZIELNA odmowa, a nie „i tak by się nie udało":
    bez niej spółka dostaje komunikat z `Konfiguracja.kwota_przychodu_2024`
    — „pole nie jest ustawione, sprawdź przychód w e-Urzędzie Skarbowym" —
    czyli polecenie uzupełnienia pola, którego w jej `config.toml` nie ma i
    nie będzie (`uslugi.inicjacja`, gałąź `sp_zoo` szablonu). Komunikat,
    który każe zrobić rzecz niewykonalną, jest gorszy niż brak komunikatu:
    właściciel wpisałby TAM JAKĄŚ KWOTĘ, a błędna kwota autoryzująca
    oznacza deklarację odrzuconą i traktowaną jak niezłożoną
.

    Tryb `token_eus` NIE jest tu sprawdzany i to jest świadome: token
    e-Urzędu Skarbowego należy do podmiotu, nie do osoby fizycznej, więc
    przechodzi dla obu form prawnych bez pytania o `forma_prawna`.
    Dokładnie dlatego ta funkcja nie odczytuje formy prawnej dla ścieżki
    tokenowej — konfiguracja sprzed decyzji ma dalej działać na trybie
    domyślnym."""
    if tryb == "token_eus":
        return
    if cfg.forma_prawna == "jdg":
        return
    raise KonfiguracjaError(
        f"Tryb autoryzacji 'dane_autoryzujace' nie istnieje dla podmiotu o "
        f"forma_prawna = {cfg.forma_prawna!r}. Dane autoryzujące to NIP plus "
        "kwota przychodu z zeznania PIT — dana osoby fizycznej, której "
        "spółka nie ma i nie może mieć.\n"
        "CO ZROBIĆ: wyślij deklarację tokenem e-Urzędu Skarbowego "
        "(tryb_autoryzacji='token_eus', tryb domyślny — token wygenerujesz w "
        "e-US: Płatności i deklaracje -> e-bramka JPK_VAT) albo podpisz plik "
        "podpisem kwalifikowanym / pieczęcią elektroniczną spółki poza "
        "programem.", kod="konfiguracja.jpk_tryb_autoryzacji_nieobslugiwany"
    )


def _naglowki_autoryzacji(cfg: Konfiguracja, tryb: TrybAutoryzacji) -> dict[str, str]:
    sprawdz_tryb_autoryzacji(cfg, tryb)
    if tryb == "token_eus":
        token = sekrety.wczytaj_token_eus(cfg)
        if token is None:
            raise KonfiguracjaError(
                "Brak tokenu e-US do e-bramki JPK_VAT — oczekiwano "
                f"{sekrety.sciezka_sekretu(cfg, 'secrets.toml')} [jpk] token_eus + "
                "token_eus_wygenerowano. Wygeneruj token w e-Urzędzie "
                "Skarbowym (Płatności i deklaracje -> e-bramka JPK_VAT) i "
                "zapisz oba pola w secrets.toml, albo wywołaj z "
                "tryb_autoryzacji='dane_autoryzujace'.", kod="konfiguracja.jpk_brak_tokenu_eus"
            )
        return {"Authorization": f"Bearer {token.token}"}

    # 'dane_autoryzujace': NIP + kwota przychodu za 2024 r.
    # Konfiguracja.kwota_przychodu_2024 SAMA podnosi KonfiguracjaError,
    # dopóki pole jest puste (core/config.py) — nigdy ciche 0.
    kwota = cfg.kwota_przychodu_2024
    return {"X-Auth-NIP": cfg.firma_nip, "X-Auth-KwotaPrzychodu2024": kwota}


def sprawdz_czy_wolno_wyslac(srodowisko: str, *, sciezka_xml: Path | None = None) -> None:
    """Bramka przed wysyłką: przepuszcza wyłącznie środowisko testowe.

    Wołana w dwóch miejscach świadomie — w `uslugi.jpk.wyslij_v7m_i_zapisz`
    (zanim powstanie wiersz próby, bo odmowa NIE jest nierozstrzygniętą
    wysyłką: nic nie wyszło) i tutaj, na wejściu do `wyslij`, żeby żadna
    inna droga do bramki nie omijała odmowy."""
    if srodowisko == SRODOWISKO_DOZWOLONE:
        return

    gdzie_plik = (
        f"Plik XML deklaracji jest wygenerowany i zwalidowany wobec schematu "
        f"JPK_V7M(3) — leży tutaj:\n    {sciezka_xml}\n"
        if sciezka_xml is not None
        else "Plik XML deklaracji jest wygenerowany i zwalidowany wobec schematu "
        "JPK_V7M(3) — ścieżkę pokazuje polecenie generujące (`jpk v7m --okres ...`) "
        "oraz kolumna `sciezka_xml` w tabeli `jpk_v7m_deklaracja`.\n"
    )
    raise WysylkaProdukcyjnaNiedostepnaError(
        f"Program NIE wyśle deklaracji na środowisko '{srodowisko}'. Nie ma "
        "potwierdzonej specyfikacji bramki e-US: kontrakt REST użyty w "
        "`eliczydlo/jpk/bramka.py` jest zaprojektowany przez analogię do KSeF, "
        "a nie odczytany z dokumentacji Ministerstwa Finansów (otwarty punkt "
        ").\n"
        "To nie jest awaria programu — to odmowa udawania, że wysyłka doszła.\n"
        f"{gdzie_plik}"
        "CO ZROBIĆ: złóż deklarację ręcznie, plikiem który już masz — e-Urząd "
        "Skarbowy (Płatności i deklaracje -> e-bramka JPK_VAT) albo aplikacja "
        "Klient JPK 2.0 Ministerstwa Finansów. Tam plik zostaje podpisany "
        "(profil zaufany / podpis kwalifikowany / dane autoryzujące) i to tam "
        "powstaje UPO.\n"
        "Wysyłka z programu zostanie włączona dopiero po potwierdzeniu "
        f"specyfikacji bramki; środowisko '{SRODOWISKO_DOZWOLONE}' działa dalej "
        "i służy do sprawdzania ścieżki."
    )


def wyslij(
    base_url: str,
    xml_bytes: bytes,
    *,
    cfg: Konfiguracja,
    srodowisko: str,
    tryb_autoryzacji: TrybAutoryzacji = "token_eus",
    client: httpx.Client | None = None,
    sciezka_xml: Path | None = None,
) -> WynikWysylkiJPK:
    """Wysyła JPK_V7M do e-bramki: uwierzytelnienie -> wysyłka -> polling
    statusu -> pobranie UPO.

    `srodowisko` jest parametrem obowiązkowym, mimo że sam adres bramki
    siedzi już w `base_url` — bez niego ten moduł nie miałby czym odróżnić
    biegu na atrapie od biegu na urzędzie, a to jest jedyna różnica, która
    tu naprawdę waży.

    ZASTRZEŻENIE (powód odmowy w `sprawdz_czy_wolno_wyslac`): dokładny
    kształt REST API e-bramki JPK_VAT (ścieżki, pola JSON) NIE jest w tym
    repo zweryfikowany wprost z dokumentacją MF — kontrakt niżej jest
    zaprojektowany analogicznie do już zweryfikowanego `ksef.wyslij` (ten
    sam kształt: wyślij -> numer referencyjny -> polling statusu -> UPO).
    Kod zostaje gotowy do włączenia; włącza go potwierdzenie specyfikacji,
    nie usunięcie bramki."""
    sprawdz_czy_wolno_wyslac(srodowisko, sciezka_xml=sciezka_xml)
    naglowki = _naglowki_autoryzacji(cfg, tryb_autoryzacji)

    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = http.post(
            f"{base_url}/deklaracje",
            content=xml_bytes,
            headers={**naglowki, "Content-Type": "application/xml"},
        )
        if r.status_code >= 400:
            raise BramkaJPKError(f"Wysyłka JPK odrzucona przez e-bramkę ({r.status_code}): {r.text}")
        numer_referencyjny = r.json()["referenceNumber"]

        status_kod: int | None = None
        status_opis: str | None = None
        for _ in range(_POLL_PROBY):
            r = http.get(f"{base_url}/deklaracje/{numer_referencyjny}/status", headers=naglowki)
            if r.status_code < 400:
                dane = r.json()
                status_kod = dane.get("status", {}).get("code")
                status_opis = dane.get("status", {}).get("description")
                if status_kod == 200:
                    break
                if isinstance(status_kod, int) and status_kod >= 400:
                    raise BramkaJPKError(f"Przetwarzanie JPK zakończone błędem: {dane}")
            time.sleep(_POLL_ODSTEP_S)
        else:
            raise BramkaJPKError(
                f"Przekroczono limit czasu pollingu statusu e-bramki "
                f"({_POLL_PROBY} prób co {_POLL_ODSTEP_S}s)."
            )

        upo_ref: str | None = None
        upo_xml: bytes | None = None
        r = http.get(f"{base_url}/deklaracje/{numer_referencyjny}/upo", headers=naglowki)
        if r.status_code < 400:
            upo_xml = r.content
            upo_ref = r.headers.get("X-UPO-Reference")

        return WynikWysylkiJPK(
            numer_referencyjny=numer_referencyjny,
            status_kod=status_kod,
            status_opis=status_opis,
            upo_ref=upo_ref,
            upo_xml=upo_xml,
        )
    finally:
        if wlasny_klient:
            http.close()
