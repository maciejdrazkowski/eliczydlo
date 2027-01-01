"""Polecenia konta strony: `eliczydlo strona konto-zaloz|konto-odblokuj|konto-resetuj-2fa|konto-zmien-haslo LOGIN --config PLIK`.

Czytają `[strona]` z configu serwera i działają na bazie kont. Hasło wpisuje się
przez `czytaj_haslo` (na serwerze `getpass`) i nigdy nie wypisuje. Kod zapasowy
ani skrót hasła też nie trafiają na wyjście.
"""

from __future__ import annotations

import argparse
import getpass
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from eliczydlo.silnik.baza import konta
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar
from eliczydlo.strona.logowanie import konto
from eliczydlo.strona.logowanie.ustawienia import SekcjaStrona, czytaj_sekcje_strona

if TYPE_CHECKING:
    from datetime import datetime


def _haslo_dwa_razy(czytaj_haslo: Callable[[str], str], login: str) -> str:
    haslo = czytaj_haslo(f"Hasło konta {login}: ")
    if czytaj_haslo("Powtórz hasło: ") != haslo:
        raise Odmowa(
            kod="konto.powtorka",
            komunikat="Hasła się różnią.",
            co_dalej="Wpisz hasło jeszcze raz. Nic nie zmieniono.",
        )
    return haslo


def _wypisz_link(origin: str, link: konto.Link) -> None:
    # Link idzie tylko na ekran osoby, która wydała polecenie: do logu ani dziennika nie trafia
    print(f"Jednorazowy link rejestracji, ważny do {link.wygasa.astimezone():%Y-%m-%d %H:%M}:")
    print(konto.adres_linku(origin, link.token))


def _wykonaj(
    polecenie: str,
    login: str,
    ust: SekcjaStrona,
    czytaj_haslo: Callable[[str], str],
    teraz: datetime,
) -> None:
    conn = konta.otworz(ust.baza_kont)
    try:
        if polecenie == "konto-zaloz":
            konto.sprawdz_login(login)
            haslo = _haslo_dwa_razy(czytaj_haslo, login)
            link = konto.zaloz(conn, login, haslo, teraz=teraz)
            print(f"Założono konto {login!r} bez drugiego składnika. Samo hasło nie loguje.")
            _wypisz_link(ust.origin, link)
        elif polecenie == "konto-odblokuj":
            bylo_do = konto.odblokuj(conn, login, teraz=teraz)
            if bylo_do is None:
                print(f"Odblokowano konto {login!r} (nie było zablokowane; licznik błędów od zera).")
            else:
                print(
                    f"Odblokowano konto {login!r} (blokada trwała do "
                    f"{bylo_do.astimezone():%Y-%m-%d %H:%M})."
                )
        elif polecenie == "konto-resetuj-2fa":
            wynik = konto.resetuj_2fa(conn, login, teraz=teraz)
            print(
                f"Usunięto drugie składniki konta {login!r}: {wynik.usuniete_skladniki} "
                "(oraz kody zapasowe i sesje)."
            )
            _wypisz_link(ust.origin, wynik.link)
        elif polecenie == "konto-zmien-haslo":
            haslo = _haslo_dwa_razy(czytaj_haslo, login)
            usuniete = konto.zmien_haslo(conn, login, haslo, teraz=teraz)
            print(
                f"Zmieniono hasło konta {login!r}: usunięto sesji {usuniete}. "
                "Drugie składniki zostają."
            )
        else:
            raise Odmowa(
                kod="konto.polecenie",
                komunikat=f"Nie ma polecenia {polecenie!r}.",
                co_dalej="Wybierz konto-zaloz, konto-odblokuj, konto-resetuj-2fa albo konto-zmien-haslo.",
            )
    finally:
        conn.close()


def main(
    argv: Sequence[str],
    *,
    czytaj_haslo: Callable[[str], str] = getpass.getpass,
    zegar: Zegar | None = None,
) -> int:
    """Wykonuje polecenie konta. `argv` to argumenty po słowie `strona`.

    Zwraca kod wyjścia: 0 po powodzeniu, 1 po odmowie. Odmowa wypisuje komunikat
    i to, co dalej, bez żadnego sekretu."""
    parser = argparse.ArgumentParser(prog="strona", description="Konta strony na serwerze.")
    polecenia = parser.add_subparsers(dest="polecenie", required=True)
    for nazwa in ("konto-zaloz", "konto-odblokuj", "konto-resetuj-2fa", "konto-zmien-haslo"):
        podpolecenie = polecenia.add_parser(nazwa)
        podpolecenie.add_argument("login")
        podpolecenie.add_argument("--config", type=Path, required=True)
    args = parser.parse_args(list(argv))
    zegar = zegar if zegar is not None else Zegar()
    try:
        ust = czytaj_sekcje_strona(args.config)
        _wykonaj(args.polecenie, args.login, ust, czytaj_haslo, zegar.teraz())
    except Odmowa as blad:
        print(f"BŁĄD: {blad}")
        print(blad.co_dalej)
        return 1
    return 0
