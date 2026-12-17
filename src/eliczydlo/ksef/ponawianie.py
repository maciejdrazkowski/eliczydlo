"""Ponawianie wywołań KSeF po HTTP 429 (Too Many Requests), wg `Retry-After`.

KSeF nalicza limity żądań w przesuwnym oknie dla pary kontekst i adres IP,
a po przekroczeniu blokuje dostęp na czas podany w nagłówku `Retry-After`
(`limity/limity-api.md` w CIRFMF/ksef-api: liczba sekund; RFC 9110 dopuszcza
też datę HTTP). Blokada wydłuża się przy każdym kolejnym przekroczeniu, więc
pytanie „za wcześnie" niczego nie przyspiesza, a kosztuje dłuższą przerwę.
Bezpieczne wywołania czekają więc tyle, ile mówi KSeF, i ponawiają.

Wywołanie bezpieczne to takie, którego powtórka nie zostawia po stronie
KSeF drugiego śladu: uwierzytelnienie, otwarcie i zamknięcie sesji, pytania
o status i o faktury, pobieranie. Wysłanie faktury (POST na faktury sesji)
NIE jest na liście i nie może być: przy 429 wysyłka kończy się jak każde
inne odrzucenie, czyli otwartą próbą i rozstrzygnięciem stanu przez
`ksef.proba` i `ksef.rozstrzygnij`. To jedyna droga i nic jej tu nie zastępuje.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from eliczydlo.core import dziennik
from eliczydlo.core.transakcja import transakcja

#: Wywołania, które wolno powtórzyć po 429. Metoda i ścieżka jak w OpenAPI
#: KSeF 2.0 (bez `/api/v2`). Wywołanie spoza tej listy przechodzi przez
#: `wywolaj_z_ponowieniem` bez ponowienia, nawet gdy ktoś je nim owinie:
#: lista jest jedyną bramą do czekania, a na liście nie ma POST-a faktury.
BEZPIECZNE_WYWOLANIA: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/auth/challenge"),
        ("POST", "/auth/xades-signature"),
        ("GET", "/auth/{referenceNumber}"),
        ("POST", "/auth/token/redeem"),
        ("POST", "/auth/token/refresh"),
        ("GET", "/security/public-key-certificates"),
        ("POST", "/sessions/online"),
        ("POST", "/sessions/online/{referenceNumber}/close"),
        ("GET", "/sessions/{referenceNumber}"),
        ("GET", "/sessions/{referenceNumber}/invoices"),
        ("GET", "/sessions/{referenceNumber}/upo/{upoReferenceNumber}"),
        ("POST", "/invoices/query/metadata"),
        ("GET", "/invoices/ksef/{ksefNumber}"),
        ("GET", "/collective-identifiers/ksef/{ksefNumber}"),
        ("POST", "/collective-identifiers/invoices"),
        ("GET", "/certificates/limits"),
        ("GET", "/certificates/enrollments/data"),
        ("GET", "/certificates/enrollments/{referenceNumber}"),
        ("POST", "/certificates/retrieve"),
    }
)

#: Górny limit ponowień jednego wywołania po pierwszej odpowiedzi 429.
MAKS_PROB = 5

#: Górny limit łącznego czekania na jedno wywołanie. Dwa razy więcej niż
#: typowa blokada z dokumentacji (30 s) i na tyle mało, że polecenie z
#: wiersza, okno i zadanie w kolejce nie wiszą na jednym żądaniu minutami.
LIMIT_CZASU_S = 120.0

#: Odstęp, gdy KSeF odpowie 429 bez czytelnego `Retry-After`. Bez nagłówka
#: nie wiadomo ile czekać; krótki stały odstęp z limitem wyżej jest
#: bezpieczny, bo wywołanie na liście można powtórzyć bez skutków.
ODSTEP_DOMYSLNY_S = 5.0

FabrykaWyjatku = Callable[[httpx.Response, str], Exception]

_CYFRY = re.compile(r"\d+")


def _spij(sekundy: float) -> None:
    time.sleep(sekundy)


def _teraz() -> datetime:
    return datetime.now(timezone.utc)


def czas_retry_after(naglowek: str | None, teraz: datetime) -> float | None:
    """Sekundy do odczekania wg nagłówka `Retry-After`: liczba sekund albo
    data HTTP (RFC 9110, 10.2.3). `None`, gdy nagłówka brak albo nie da się
    go odczytać; data z przeszłości daje 0."""
    if not naglowek:
        return None
    wartosc = naglowek.strip()
    if _CYFRY.fullmatch(wartosc):
        return float(int(wartosc))
    try:
        data = parsedate_to_datetime(wartosc)
    except (ValueError, TypeError):
        return None
    if data.tzinfo is None:
        data = data.replace(tzinfo=timezone.utc)
    return max(0.0, (data - teraz).total_seconds())


def _komunikat_odmowy(
    metoda: str,
    sciezka: str,
    r: httpx.Response,
    proba: int,
    laczne_czekanie_s: float,
) -> str:
    return (
        f"KSeF przeciążony: {metoda} {sciezka} odpowiada HTTP 429 po "
        f"{proba} ponowieniach ({laczne_czekanie_s:.0f} s czekania łącznie; "
        f"limit {MAKS_PROB} ponowień i {LIMIT_CZASU_S:.0f} s). "
        f"Retry-After: {r.headers.get('Retry-After')!r}. "
        f"Odpowiedź KSeF: {r.text[:500]}"
    )


def wywolaj_z_ponowieniem(
    wywolaj: Callable[[], httpx.Response],
    *,
    metoda: str,
    sciezka: str,
    wyjatek: FabrykaWyjatku | None = None,
    conn: sqlite3.Connection | None = None,
) -> httpx.Response:
    """Wykonuje `wywolaj`; na 429 czeka tyle, ile mówi `Retry-After`, i ponawia.

    Tylko wywołania z `BEZPIECZNE_WYWOLANIA`; każde inne wraca z pierwszą
    odpowiedzią, także gdy jest to 429.

    Po wyczerpaniu `MAKS_PROB` albo `LIMIT_CZASU_S` ostatnia odpowiedź 429
    nie przechodzi dalej po cichu: z `wyjatek` leci wyjątek domenowy
    wołającego z komunikatem o limicie, bez niego wraca odpowiedź, żeby
    wołający obsłużył ją jak każde inne odrzucenie.

    `conn` (gdy podany) dostaje wpis `ksef_ponowienie` do dziennika zdarzeń
    przed każdym czekaniem: ślad o czekaniu istnieje także wtedy, gdy proces
    padnie w jego trakcie.
    """
    r = wywolaj()
    if (metoda, sciezka) not in BEZPIECZNE_WYWOLANIA:
        return r
    proba = 0
    laczne_czekanie_s = 0.0
    while r.status_code == httpx.codes.TOO_MANY_REQUESTS:
        retry_after = r.headers.get("Retry-After")
        czekanie_s = czas_retry_after(retry_after, _teraz())
        zrodlo_czasu = "Retry-After"
        if czekanie_s is None:
            czekanie_s = ODSTEP_DOMYSLNY_S
            zrodlo_czasu = "domyslny"
        if proba >= MAKS_PROB or laczne_czekanie_s + czekanie_s > LIMIT_CZASU_S:
            break
        if conn is not None:
            dane_po: dict[str, Any] = {
                "metoda": metoda,
                "sciezka": sciezka,
                "proba": proba + 1,
                "czekanie_s": czekanie_s,
                "zrodlo_czasu": zrodlo_czasu,
                "retry_after": retry_after,
            }
            with transakcja(conn):
                dziennik.zapisz(
                    conn, operacja="ksef_ponowienie", encja="ksef", dane_po=dane_po
                )
        _spij(czekanie_s)
        laczne_czekanie_s += czekanie_s
        proba += 1
        r = wywolaj()
    if r.status_code != httpx.codes.TOO_MANY_REQUESTS or wyjatek is None:
        return r
    raise wyjatek(r, _komunikat_odmowy(metoda, sciezka, r, proba, laczne_czekanie_s))
