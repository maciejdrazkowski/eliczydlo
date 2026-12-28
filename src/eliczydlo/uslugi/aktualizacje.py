"""Sprawdzanie nowej wersji programu i kopia bazy przed aktualizacją.

Program nie aktualizuje się sam: instalator Windows podmienia pliki, a
ten moduł robi dwie rzeczy wokół tego kroku. Po pierwsze pyta GitHub
Releases (JEDNO zapytanie `GET /releases/latest` do
`maciejdrazkowski/eliczydlo`) czy jest wydanie nowsze niż biegający
program. Po drugie robi zrzut bazy z etykietą „przed aktualizacją",
żeby migracja schematu uruchamiana przez nowszą wersję nie ruszyła bazy
bez kopii.

Połączenie powstaje WYŁĄCZNIE na polecenie użytkownika (`aktualizacja
sprawdz` z konsoli, przycisk w oknie i na stronie) albo przy starcie
okna, gdy użytkownik włączył `[aktualizacja] sprawdzaj_przy_starcie` w
config.toml. Nigdy z automatu w tle: zadania Harmonogramu uruchamiają
polecenia tego programu nocą, więc każde polecenie odpytujące GitHub przy
każdym starcie byłoby połączeniem, którego nikt nie zlecił.

Sprawdzenie NICZEGO nie zmienia w księdze, więc każda porażka (sieć,
status HTTP, odpowiedź bez czytelnego numeru wersji) jest ZWYKŁYM
wynikiem z polem `blad`, nie wyjątkiem — dokładnie jak sprawdzenie na
białej liście VAT (`kontrahenci.bialalista`). Gdy odpowiedź nie da się
porównać, `jest_nowa` zostaje `False` z wpisem `blad`: brak wiedzy ma
zostać nazwany, nigdy zamieniony na zgadnięty spokój. Dowodem
sprawdzenia jest wiersz `aktualizacja_sprawdz` w `dziennik_zdarzen`, nie
napis na ekranie (reguła 3).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

import httpx

from eliczydlo import __version__
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.backup import ZrzutLokalny, zrob_kopie
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "REPOZYTORIUM",
    "WynikSprawdzenia",
    "czy_lokalna_ostatnia",
    "kopia_przed_aktualizacja",
    "porownaj_wersje",
    "sprawdz_i_odnotuj",
    "sprawdz_wersje",
]

#: Repozytorium wydań. Jest jedną stałą, nie kluczem configu: adres nie
#: jest decyzją użytkownika, a wyciągnięcie go do config.toml stworzyłoby
#: pole, które nic nie ustawia i które zgadnięte mogłoby skierować
#: sprawdzenie do cudzego repozytorium.
REPOZYTORIUM = "maciejdrazkowski/eliczydlo"

#: Jedno zapytanie: ostatnie pełne wydanie (bez szkiców i przedwydań).
_URL_NAJNOWSZE_WYDANIE = f"https://api.github.com/repos/{REPOZYTORIUM}/releases/latest"

#: GitHub odrzuca żądania bez nagłówka User-Agent (403), a `Accept`
#: przypina wersję API. Timeout krótki: sprawdzenie nie może przytrzymać
#: wątku bazy okna dłużej niż potrzebna chwila.
_HTTP_TIMEOUT_S = 10.0
_NAGLOWKI = {
    "Accept": "application/vnd.github+json",
    "User-Agent": f"eliczydlo/{__version__}",
}


@dataclass(frozen=True)
class WynikSprawdzenia:
    """Wynik jednego sprawdzenia — niosą go okno, strona i konsola.

    `najnowsza` jest ustawiona tylko wtedy, gdy numer dało się odczytać;
    `jest_nowa` jest prawdą wyłącznie przy porównaniu dwóch czytelnych
    numerów. Awaria sieci i nieczytelna odpowiedź mają to samo pole
    `blad` — dla decyzji „czy aktualizować" obie oznaczają „nie wiadomo",
    a różnicowanie ich jest tu kosmetyką."""

    lokalna: str
    najnowsza: str | None
    nazwa_wydania: str | None
    adres: str | None
    opublikowana: str | None
    jest_nowa: bool
    blad: str | None


def _numer_wersji(tekst: str, skad: str) -> tuple[int, ...]:
    """Numer wersji jako krotka liczb — `v0.2.0` i `0.2.0` znaczą to samo.

    Odmowa zamiast zgadywania: napis bez co najmniej dwóch oddzielonych
    kropkami grup cyfr (tag wydania to zawsze `v` plus numer z
    `pyproject.toml`, więc trzyczłonowy) nie opisuje żadnej wersji, którą
    program umiałby porównać. `isascii()` jest obok `isdigit()`, bo ten
    drugi przyjmuje też cyfry spoza ASCII (na przykład arabskie), a int()
    z takiego napisu dałoby liczbę, której nikt nie wpisał."""
    ladny = tekst.strip()
    if ladny[:1] in ("v", "V"):
        ladny = ladny[1:]
    czlony = ladny.split(".")
    if len(czlony) < 2 or not all(c.isascii() and c.isdigit() for c in czlony):
        raise NieprawidloweDaneError(
            f"{skad}: {tekst!r} nie jest numerem wersji "
            "(oczekiwane N.N albo N.N.N, na przykład v0.2.0).",
            kod="aktualizacja.format_wersji",
        )
    return tuple(int(c) for c in czlony)


def porownaj_wersje(lokalna: str, zdalna: str) -> int:
    """Porównanie numerów wersji: ujemne, gdy `lokalna` jest starsza.

    Krótszy numer porównuje się jak dopełniony zerami (`0.1` to to samo
    co `0.1.0`) — to konwencja arytmetyczna przy odczytywaniu wersji, nie
    zgadywanie danych."""
    a = _numer_wersji(lokalna, "wersja programu")
    b = _numer_wersji(zdalna, "wersja wydania")
    dlugosc = max(len(a), len(b))
    a = a + (0,) * (dlugosc - len(a))
    b = b + (0,) * (dlugosc - len(b))
    return (a > b) - (a < b)


def czy_lokalna_ostatnia(lokalna: str, zdalna: str) -> bool:
    """Prawda, gdy biegający program nie jest starszy od wydania."""
    return porownaj_wersje(lokalna, zdalna) >= 0


def sprawdz_wersje(
    lokalna: str, *, client: httpx.Client | None = None
) -> WynikSprawdzenia:
    """Jedno zapytanie do GitHub Releases i porównanie numerów.

    Klient httpx jest wstrzykiwany dla testów (atrapa transportu), jak
    w `kontrahenci.bialalista`. Zapytanie jest anonimowe: repozytorium
    jest publiczne, a token w sekcji sekretów byłby sekretem do
    przechowywania bez potrzeby."""
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S, headers=_NAGLOWKI)
    try:
        try:
            odpowiedz = http.get(_URL_NAJNOWSZE_WYDANIE)
            odpowiedz.raise_for_status()
            dane = odpowiedz.json()
        except (httpx.HTTPError, ValueError) as blad:
            return WynikSprawdzenia(
                lokalna=lokalna,
                najnowsza=None,
                nazwa_wydania=None,
                adres=None,
                opublikowana=None,
                jest_nowa=False,
                blad=str(blad) or type(blad).__name__,
            )
    finally:
        if wlasny_klient:
            http.close()

    if not isinstance(dane, dict):
        return _wynik_nieczytelny(lokalna, "odpowiedź nie jest obiektem JSON")
    tag = dane.get("tag_name")
    if not isinstance(tag, str) or not tag.strip():
        return _wynik_nieczytelny(lokalna, "brak pola tag_name")

    try:
        porownanie = porownaj_wersje(lokalna, tag)
    except NieprawidloweDaneError as blad:
        return _wynik_nieczytelny(lokalna, str(blad))

    nazwa = dane.get("name")
    adres = dane.get("html_url")
    opublikowana = dane.get("published_at")
    return WynikSprawdzenia(
        lokalna=lokalna,
        najnowsza=tag,
        nazwa_wydania=nazwa if isinstance(nazwa, str) else None,
        adres=adres if isinstance(adres, str) else None,
        opublikowana=opublikowana if isinstance(opublikowana, str) else None,
        jest_nowa=porownanie < 0,
        blad=None,
    )


def _wynik_nieczytelny(lokalna: str, powod: str) -> WynikSprawdzenia:
    """Wynik dla odpowiedzi, której program nie umie zinterpretować.

    `najnowsza` zostaje `None`: ekran ma pokazać albo numer, którego
    program rozumie, albo przyznanie, że nie wie — nigdy surowy napis z
    sieci udający wiedzę."""
    return WynikSprawdzenia(
        lokalna=lokalna,
        najnowsza=None,
        nazwa_wydania=None,
        adres=None,
        opublikowana=None,
        jest_nowa=False,
        blad=powod,
    )


def sprawdz_i_odnotuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    lokalna: str = __version__,
    client: httpx.Client | None = None,
) -> WynikSprawdzenia:
    """Sprawdzenie z wpisem w dzienniku — ta jedna funkcja służy konsoli,
    oknu i stronie (reguła 4).

    `lokalna` to wersja, z którą porównuje się wydanie. Okno w trybie zdalnym
    podaje własną wersję: zapytanie wykonuje serwer, a jego proces może mieć inny
    numer, więc wersja procesu serwera nie mówi nic o programie na laptopie.

    Wpis powstaje ZAWSZE, także przy nieudanym zapytaniu: historia ma
    pokazywać, kiedy program naprawdę sprawdzał, a nie tylko wygodne
    przypadki — ta sama reguła co przy historii weryfikacji rachunku."""
    with operacja(conn, kontekst):
        wynik = sprawdz_wersje(lokalna, client=client)
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                "aktualizacja_sprawdz",
                "aktualizacja",
                dane_po={
                    "lokalna": wynik.lokalna,
                    "najnowsza": wynik.najnowsza,
                    "jest_nowa": wynik.jest_nowa,
                    "adres": wynik.adres,
                    "blad": wynik.blad,
                },
            )
        return wynik


def kopia_przed_aktualizacja(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wersja_docelowa: str,
) -> ZrzutLokalny:
    """Zrzut bazy oznaczony jako kopia PRZED instalacją nowej wersji.

    Idzie przez `uslugi.backup.zrob_kopie`, więc dostaje wszystko, co
    zwykła kopia: `VACUUM INTO`, wpis `backup_zrzut`, retencję starych
    zrzutów. Dodatkowy wiersz `aktualizacja_kopia` wiąże ten zrzut z
    wersją, do której właściciel zamierza się przenieść — po roku z
    dziennika da się odtworzyć, która kopia była zabezpieczeniem której
    aktualizacji. `wersja_docelowa` pochodzi od wołającego z wyniku
    `sprawdz_i_odnotuj`, nigdy z sieci: kopia jest robiona dla decyzji,
    którą podjął człowiek."""
    cel = wersja_docelowa.strip()
    if not cel:
        raise NieprawidloweDaneError(
            "Brak numeru wersji docelowej. Przekaż tag z wyniku "
            "`aktualizacja sprawdz` (na przykład v0.2.0) — kopia przed "
            "aktualizacją ma w dzienniku wskazywać, DO CZEGO się przenosisz.",
            kod="aktualizacja.brak_wersji_docelowej",
        )
    def _wpis_kopii(zrzut: ZrzutLokalny) -> None:
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                "aktualizacja_kopia",
                "aktualizacja",
                dane_po={"zrzut": zrzut.nazwa_pliku, "wersja_docelowa": cel},
            )

    with operacja(conn, kontekst):
        return zrob_kopie(cfg, conn, kontekst=kontekst, po_zrzucie=_wpis_kopii)
