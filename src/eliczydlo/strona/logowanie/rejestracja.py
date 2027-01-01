"""Rejestracja drugiego składnika: aplikacja TOTP albo klucz (passkey), potem kody zapasowe.

Składnik, kody i stan sesji zapisują się w jednym bloku transakcji. Gdy zapis
się przerwie, nie zostaje ani składnik, ani kod. Kody zapasowe pokazuje się
właścicielowi tylko raz: jawne kody wędrują w danych sesji do pierwszego
wyświetlenia i nie trafiają do bazy w jawnej postaci.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.strona.logowanie import kody, passkey, totp

if TYPE_CHECKING:
    from datetime import datetime

RODZAJ_TOTP = "totp"


def kody_jesli_brak(conn: konta.Polaczenie, konto_id: int) -> tuple[str, ...]:
    """Komplet kodów przy pierwszym składniku. Wołający ma otwarty blok `transakcja`.

    Gdy niezużyte kody już są, zwraca pusty wynik, więc kolejny składnik nie unieważnia kodów,
    które właściciel ma na papierze."""
    if konta.niezuzyte_kody_zapasowe(conn, konto_id):
        return ()
    nowe = kody.nowe_kody()
    konta.zapisz_kody_zapasowe(conn, konto_id, kody.skroty(nowe))
    return nowe


def _dane_z_kodami(dane: Mapping[str, object], nowe_kody: tuple[str, ...]) -> dict[str, object]:
    # Kody czekają w sesji do jednego pokazania, a zapisują się razem ze składnikiem
    if not nowe_kody:
        return dict(dane)
    return {**dane, "kody": list(nowe_kody)}


def dodaj_totp(
    conn: konta.Polaczenie,
    *,
    klucz_totp: bytes,
    konto_id: int,
    skrot_sesji: str,
    dane_sesji: Mapping[str, object],
    kod: str,
    teraz: datetime,
) -> tuple[str, ...]:
    """Potwierdza aplikację TOTP kodem z telefonu i zapisuje składnik.

    Zwraca kody zapasowe, gdy są nowe, albo pusty wynik. Zły kod to odmowa i
    nic nie zostaje zapisane. Brak sesji też wycofuje cały zapis."""
    oczekujacy = dane_sesji.get("totp")
    if not isinstance(oczekujacy, Mapping):
        raise Odmowa(
            kod="strona.rejestracja_bez_aplikacji",
            komunikat="Nie ma aplikacji do potwierdzenia.",
            co_dalej="Odśwież stronę rejestracji, żeby pokazać kod QR jeszcze raz.",
        )
    sekret = totp.odszyfruj(klucz_totp, konto_id, oczekujacy)
    krok = totp.krok(sekret, kod, teraz, ostatni_krok=0)
    if krok is None:
        raise Odmowa(
            kod="strona.totp_zly_kod",
            komunikat="Zły kod z aplikacji.",
            co_dalej="Wpisz kod z aplikacji jeszcze raz.",
        )
    bez_totp = {klucz: wartosc for klucz, wartosc in dane_sesji.items() if klucz != "totp"}
    with transakcja(conn):
        konta.dodaj_drugi_skladnik(conn, konto_id, RODZAJ_TOTP, {**oczekujacy, "ostatni_krok": krok}, teraz=teraz)
        nowe_kody = kody_jesli_brak(conn, konto_id)
        if not konta.zmien_dane_sesji(conn, skrot_sesji, _dane_z_kodami(bez_totp, nowe_kody)):
            # Bez sesji nie ma kogo poinformować o wyniku. Odmowa wycofuje składnik i kody.
            raise Odmowa(
                kod="strona.sesja_wygasla",
                komunikat="Sesja wygasła. Nic nie zapisano.",
                co_dalej="Zaloguj się w nowej karcie i wyślij formularz jeszcze raz.",
            )
    return nowe_kody


def dodaj_passkey(
    conn: konta.Polaczenie,
    *,
    konto_id: int,
    skrot_sesji: str,
    dane_sesji: Mapping[str, object],
    wyzwanie: str,
    odpowiedz: Mapping[str, object],
    rp_id: str,
    origin: str,
    teraz: datetime,
) -> tuple[str, ...]:
    """Rejestruje klucz passkey jako drugi składnik. Zły podpis to odmowa i nic nie zostaje zapisane."""
    skladnik = passkey.zweryfikuj_rejestracje(odpowiedz, wyzwanie=wyzwanie, rp_id=rp_id, origin=origin)
    with transakcja(conn):
        konta.dodaj_drugi_skladnik(conn, konto_id, passkey.RODZAJ, skladnik.dane(), teraz=teraz)
        nowe_kody = kody_jesli_brak(conn, konto_id)
        if not konta.zmien_dane_sesji(conn, skrot_sesji, _dane_z_kodami(dane_sesji, nowe_kody)):
            raise Odmowa(
                kod="strona.sesja_wygasla",
                komunikat="Sesja wygasła. Nic nie zapisano.",
                co_dalej="Zaloguj się w nowej karcie i wyślij formularz jeszcze raz.",
            )
    return nowe_kody


def zakoncz(conn: konta.Polaczenie, *, skrot_sesji: str, konto_id: int) -> None:
    """Kończy rejestrację. Bez choćby jednego składnika się nie da."""
    if not konta.drugie_skladniki(conn, konto_id):
        raise Odmowa(
            kod="strona.rejestracja_bez_skladnika",
            komunikat="Najpierw dodaj aplikację albo klucz.",
            co_dalej="Dodaj aplikację uwierzytelniającą albo klucz, a potem zakończ rejestrację.",
        )
    with transakcja(conn):
        konta.usun_sesje(conn, skrot_sesji)
