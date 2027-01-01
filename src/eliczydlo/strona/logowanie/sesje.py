"""Sesje po stronie serwera i tokeny CSRF.

Ciasteczko `__Host-sesja` niesie losowy token. W `web.db` leży tylko jego HMAC kluczem
`klucz_sesji`, więc wyciek pliku nie daje działającej sesji. Wygasła sesja zostaje w bazie
do najbliższego logowania: dzięki temu żądanie po wygaśnięciu dostaje 401, a nie 403, i nic
nie zapisuje. Wylogowanie usuwa wiersz, więc stary formularz dostaje `strona.zly_csrf`.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime

from eliczydlo.silnik.baza import konta
from eliczydlo.strona.logowanie import polityka

CIASTKO_SESJI = "__Host-sesja"
CIASTKO_CSRF = "__Host-csrf"


def nowy_token() -> str:
    return secrets.token_urlsafe(32)


def nowy_csrf() -> str:
    return secrets.token_urlsafe(32)


def skrot_tokenu(klucz_sesji: bytes, token: str) -> str:
    return hmac.new(klucz_sesji, b"sesja:" + token.encode("utf-8"), hashlib.sha256).hexdigest()


def zgodne(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def csrf_logowania(klucz_sesji: bytes) -> str:
    """Token formularza przed sesją: losowa część i podpis HMAC, więc nie da się go zgadnąć."""
    losowe = secrets.token_urlsafe(24)
    return f"{losowe}.{_podpis(klucz_sesji, losowe)}"


def csrf_logowania_poprawny(klucz_sesji: bytes, wartosc: str) -> bool:
    losowe, _, podpis = wartosc.partition(".")
    return bool(losowe) and zgodne(podpis, _podpis(klucz_sesji, losowe))


def csrf_formularza_poprawny(klucz_sesji: bytes, ciastko: str, podany: str) -> bool:
    """Token formularza przed sesją musi być równy ciasteczku `__Host-csrf` i mieć poprawny podpis.
    Ciasteczko i pole formularza oba przychodzą od przeglądarki, więc sama zgodność nie wystarcza."""
    return bool(ciastko) and zgodne(ciastko, podany) and csrf_logowania_poprawny(klucz_sesji, podany)


def _podpis(klucz_sesji: bytes, losowe: str) -> str:
    return hmac.new(klucz_sesji, b"csrf-logowania:" + losowe.encode("utf-8"), hashlib.sha256).hexdigest()


def zaloz(
    conn: konta.Polaczenie,
    klucz_sesji: bytes,
    *,
    konto_id: int,
    stan: str,
    entity_id: str,
    csrf: str,
    teraz: datetime,
    wygasa: datetime,
) -> str:
    """Zakłada sesję i zwraca token do ciasteczka. W bazie zostaje tylko jego skrót."""
    token = nowy_token()
    konta.zapisz_sesje(
        conn,
        skrot=skrot_tokenu(klucz_sesji, token),
        konto_id=konto_id,
        stan=stan,
        entity_id=entity_id,
        csrf=csrf,
        teraz=teraz,
        wygasa=wygasa,
    )
    return token


def powod_niewaznosci(sesja: konta.Sesja, teraz: datetime) -> str | None:
    """`None`, gdy sesja jest ważna; inaczej powód: czas bezwzględny albo bezczynność."""
    if teraz >= datetime.fromisoformat(sesja.wygasa_ts):
        return "wygasla"
    if sesja.stan == "zalogowana":
        ostatnia = datetime.fromisoformat(sesja.ostatnia_aktywnosc_ts)
        if teraz - ostatnia >= polityka.BEZCZYNNOSC:
            return "bezczynnosc"
    return None


def wiersz_z_ciasteczka(conn: konta.Polaczenie, klucz_sesji: bytes, token: str | None) -> konta.Sesja | None:
    """Wiersz sesji z ciasteczka bez sprawdzania wygaśnięcia, do przeniesienia tożsamości."""
    if not token:
        return None
    return konta.sesja_po_skrocie(conn, skrot_tokenu(klucz_sesji, token))


def znajdz(
    conn: konta.Polaczenie,
    klucz_sesji: bytes,
    token: str | None,
    *,
    teraz: datetime,
    stan: str,
) -> tuple[konta.Sesja | None, str]:
    """Sesja ważna w danym stanie albo powód: `brak` (brak wiersza albo innego stanu) lub `wygasla`.

    Nie usuwa wygasłych wierszy: czytanie nie zapisuje.
    """
    sesja = wiersz_z_ciasteczka(conn, klucz_sesji, token)
    if sesja is None or sesja.stan != stan:
        return None, "brak"
    if powod_niewaznosci(sesja, teraz) is not None:
        return None, "wygasla"
    return sesja, ""


def zgodny_csrf(sesja: konta.Sesja, podany: str) -> bool:
    """Token z chwili założenia sesji. Sesja bez firmy też ma token, bo formularz wyboru firmy go potrzebuje."""
    return zgodne(podany, sesja.csrf)


def przedluz(conn: konta.Polaczenie, klucz_sesji: bytes, token: str, *, teraz: datetime) -> None:
    """Przedłuża bezczynność. Limit bezwzględny (12 h od logowania) się nie zmienia."""
    konta.przedluz_sesje(conn, skrot_tokenu(klucz_sesji, token), teraz=teraz)


def ustaw_firme(conn: konta.Polaczenie, klucz_sesji: bytes, token: str, firma_id: str) -> str:
    """Wiąże sesję z firmą i daje nowy token CSRF (wołane przez wybór firmy). Zwraca nowy token.
    Brak sesji to błąd programu."""
    csrf = nowy_csrf()
    if not konta.ustaw_firme_sesji(conn, skrot_tokenu(klucz_sesji, token), firma_id, csrf):
        raise ValueError("Brak sesji do przypisania firmy.")
    return csrf
