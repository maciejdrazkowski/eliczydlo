"""Sesje po stronie serwera i tokeny CSRF.

Ciasteczko `__Host-sesja` niesie losowy token (256 bitów); w `web.db`
leży wyłącznie jego HMAC kluczem `sesja_klucz`, więc ani wyciek pliku
`web.db`, ani kopia zapasowa nie dają działającej sesji. Wylogowanie i
wygaśnięcie usuwają wiersz — ciasteczko, które ktoś zachował, przestaje
działać od razu (wylogowanie po stronie serwera).

CSRF: zalogowana sesja ma własny token w wierszu sesji (pole formularza
`csrf` albo nagłówek `X-CSRF-Token` z HTMX i passkey.js). Strony
logowania (przed sesją) używają ciasteczka `__Host-csrf` z podpisem HMAC
i tej samej wartości w formularzu (double submit). Oba ciasteczka mają
`Secure; HttpOnly; SameSite=Strict`.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from eliczydlo.konta import magazyn
from eliczydlo.web.auth import polityka

if TYPE_CHECKING:
    import sqlite3

CIASTKO_SESJI = "__Host-sesja"
CIASTKO_CSRF = "__Host-csrf"
POLE_CSRF = "csrf"
NAGLOWEK_CSRF = "x-csrf-token"


def nowy_token() -> str:
    return secrets.token_urlsafe(32)


def nowy_csrf() -> str:
    return secrets.token_urlsafe(32)


def skrot_tokenu(klucz_sesji: bytes, token: str) -> str:
    return hmac.new(klucz_sesji, b"sesja:" + token.encode("utf-8"), hashlib.sha256).hexdigest()


def zgodne(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def csrf_formularza(csrf: str, entity_id: str) -> str:
    """Token renderowany do formularzy: surowy token sesji z podmiotem, na który formularz
    narysowano (`<csrf>.<entity_id>`). Po przełączeniu podmiotu formularz z poprzedniego
    podmiotu nie przechodzi, bo sesja już wskazuje inny podmiot."""
    return f"{csrf}.{entity_id}"


def csrf_formularza_zgodny(podany: str, csrf: str, entity_id: str) -> bool:
    """Token z podmiotem musi pasować do sesji: surowy token i podmiot z tokenu. Token bez
    podmiotu (strona narysowana przed wdrożeniem tej zasady) sprawdza się samym tokenem sesji."""
    surowy, kropka, podmiot = podany.partition(".")
    if not zgodne(surowy, csrf):
        return False
    return not kropka or zgodne(podmiot, entity_id)


def csrf_logowania(klucz_sesji: bytes) -> str:
    losowe = secrets.token_urlsafe(24)
    return f"{losowe}.{_podpis(klucz_sesji, losowe)}"


def csrf_logowania_poprawny(klucz_sesji: bytes, wartosc: str) -> bool:
    losowe, _, podpis = wartosc.partition(".")
    return bool(losowe) and zgodne(podpis, _podpis(klucz_sesji, losowe))


def _podpis(klucz_sesji: bytes, losowe: str) -> str:
    return hmac.new(klucz_sesji, b"csrf-logowania:" + losowe.encode("utf-8"), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class NowaSesja:
    token: str
    csrf: str
    wygasa: datetime


def zaloz(
    conn: sqlite3.Connection,
    klucz_sesji: bytes,
    *,
    konto_id: int,
    stan: magazyn.StanSesji,
    entity_id: str,
    teraz: datetime,
    wygasa: datetime,
) -> NowaSesja:
    token = nowy_token()
    csrf = nowy_csrf()
    magazyn.zapisz_sesje(
        conn,
        skrot_tokenu=skrot_tokenu(klucz_sesji, token),
        konto_id=konto_id,
        stan=stan,
        entity_id=entity_id,
        csrf=csrf,
        teraz=teraz,
        wygasa=wygasa,
    )
    return NowaSesja(token=token, csrf=csrf, wygasa=wygasa)


def powod_niewaznosci(sesja: magazyn.Sesja, teraz: datetime) -> str | None:
    """`None`, gdy sesja jest ważna; inaczej powód (czas bezwzględny albo
    bezczynność)."""
    if teraz >= sesja.wygasa:
        return "wygasla"
    if sesja.stan == "zalogowana" and teraz - sesja.ostatnia_aktywnosc >= polityka.BEZCZYNNOSC:
        return "bezczynnosc"
    return None


def wczytaj(
    conn: sqlite3.Connection, klucz_sesji: bytes, token: str | None, *, teraz: datetime
) -> magazyn.Sesja | None:
    """Ważna sesja dla tokenu z ciasteczka albo `None`. Sesja nieważna
    (wygasła, bezczynna) jest od razu usuwana z bazy."""
    if not token:
        return None
    skrot = skrot_tokenu(klucz_sesji, token)
    sesja = magazyn.sesja_po_skrocie(conn, skrot)
    if sesja is None:
        return None
    if powod_niewaznosci(sesja, teraz) is not None:
        magazyn.usun_sesje(conn, skrot)
        return None
    return sesja
