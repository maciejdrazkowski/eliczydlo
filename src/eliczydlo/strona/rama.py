"""Rama strony: składanie odpowiedzi z szablonów, nagłówek i stan trybu.

Szablony czyta jedna instancja środowiska. Token CSRF zależy od żądania, więc wchodzi do kontekstu,
który przesłania globalną funkcję `csrf()` z tej instancji.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from typing import TYPE_CHECKING, cast

from fastapi import Request
from starlette.responses import HTMLResponse

from eliczydlo.okno_plik import PLIK_OKNA, BladOkna, wczytaj_skroty
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import stara_baza_firmy
from eliczydlo.przeniesienie.alarm import zmienione_tabele
from eliczydlo.silnik.baza import czy_uszkodzenie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.stan_firmy import StanFirmy, stan_firmy
from eliczydlo.strona.kopia import katalog_kopii, nip_z_configu, ostatnia_kopia
from eliczydlo.strona.menu import menu
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Czynnosc, Rama

if TYPE_CHECKING:
    from datetime import date
    from pathlib import Path

    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import Ekran

_LOG = logging.getLogger(__name__)
_SRODOWISKO = zbuduj_srodowisko(lambda: "")
# Zdania i rady jak na ekranie awaryjnym, żeby ta sama przyczyna miała ten sam tekst w obu miejscach
_TEKST_ZAJETEJ = "Bazę trzyma inny program. Dane są całe. Zamknij drugie okno programu."
_TEKST_USZKODZONEJ = "Plik bazy jest uszkodzony. Odtwórz kopię."
_MIESIAC = re.compile(r"(\d{4})-(\d{2})")
_NAZWY_MIESIECY = (
    "Styczeń",
    "Luty",
    "Marzec",
    "Kwiecień",
    "Maj",
    "Czerwiec",
    "Lipiec",
    "Sierpień",
    "Wrzesień",
    "Październik",
    "Listopad",
    "Grudzień",
)


def zbuduj_rame(request: Request, ust: UstawieniaStrony, k: Kontekst | None) -> Rama:
    # Rama tylko pokazuje to, co już wiadomo: nazwę firmy z kontekstu i tryb kopii
    tylko_odczyt = _napis_kopii(ust, k.config if k is not None else None)
    zakoncz = _zakoncz(ust)
    if k is None:
        return Rama(tylko_odczyt=tylko_odczyt, zakoncz=zakoncz, skroty=skroty_strony(ust))
    # Miesiąc ramy to ten sam, który dostają operacje na tej stronie, więc menu liczy się za ten okres
    miesiac = miesiac_adresu(tuple(request.query_params.multi_items()), k.zegar.dzis())
    rejestr, ekrany = _rejestr_i_ekrany(request)
    return Rama(
        firma=k.firma.nazwa,
        adres_firm="/firmy",
        okres=_napis_miesiaca(miesiac),
        menu=menu(k, miesiac, request.url.path, rejestr, ekrany),
        tylko_odczyt=tylko_odczyt,
        zakoncz=zakoncz,
        skroty=skroty_strony(ust),
        alarm=_alarm_starej(ust, k),
    )


def _napis_kopii(ust: UstawieniaStrony, config: Path | None) -> str:
    """Pasek kopii: tryb tylko do odczytu z datą kopii tej firmy. Bez firmy w sesji data się nie pokazuje."""
    if ust.tryb is not Tryb.KOPIA:
        return ""
    try:
        ostatnia = None
        if config is not None:
            ostatnia = ostatnia_kopia(katalog_kopii(ust.rejestr.parent / PLIK_OKNA), nip_z_configu(config))
    except Odmowa:
        ostatnia = None
    if ostatnia is None:
        return "Tylko do odczytu."
    return f"Tylko do odczytu. Kopia z {ostatnia.pobrano:%d.%m.%Y %H:%M}."


def _alarm_starej(ust: UstawieniaStrony, k: Kontekst) -> str:
    """Pasek o zmianie starego pliku firmy NOWA. Błąd starej bazy nie może przewrócić strony."""
    # Kopia nie czyta starej bazy firmy, bo jej plik leży w katalogu kopii
    if ust.tryb is Tryb.KOPIA:
        return ""
    try:
        stara = stara_baza_firmy(k.config)
    except Odmowa:
        return ""
    if stan_firmy(stara) is not StanFirmy.NOWA:
        return ""
    try:
        tabele = zmienione_tabele(k.conn, stara)
    except sqlite3.Error as blad:
        return _alarm_bazy(blad)
    except (OSError, ValueError):
        # Odczyt pliku albo zapisanych skrótów nie wyszedł: strona działa dalej bez paska, a przyczyna idzie do dziennika
        _LOG.warning("Nie udało się sprawdzić starego pliku firmy", exc_info=True)
        return ""
    if not tabele:
        return ""
    return (
        f"Stary program dopisał zmiany w tabelach: {', '.join(tabele)}. "
        "Tych zmian nie ma w nowych księgach, a cofnięcie przeniesienia jest zablokowane. "
        "Odinstaluj stary program."
    )


def _alarm_bazy(blad: sqlite3.Error) -> str:
    # Zajęta baza zgłasza BUSY albo LOCKED. Maska zdejmuje rozszerzenie kodu, tak jak w `czy_uszkodzenie`
    if getattr(blad, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return _TEKST_ZAJETEJ
    if isinstance(blad, sqlite3.DatabaseError) and czy_uszkodzenie(blad):
        return _TEKST_USZKODZONEJ
    _LOG.warning("Nie udało się sprawdzić starego pliku firmy", exc_info=blad)
    return ""


def _zakoncz(ust: UstawieniaStrony) -> Czynnosc | None:
    # Przycisk zamykania istnieje tylko tam, gdzie program stoi na tym komputerze
    if ust.tryb is Tryb.SERWER:
        return None
    return Czynnosc(etykieta="Zakończ program", adres="/zakoncz")


def skroty_strony(ust: UstawieniaStrony) -> bool:
    # Skróty czyta się z tego samego pliku, do którego zapisuje `rdzen.skroty_ustaw`: obok danych programu
    try:
        return wczytaj_skroty(ust.rejestr.parent / PLIK_OKNA)
    except BladOkna:
        # Ramka występuje też na stronie odmowy, więc uszkodzony plik nie może jej przewrócić. Zapis czyta
        # plik ponownie i zgłasza swój błąd. Tu przyjmujemy to samo co przy braku klucza: skróty włączone.
        return True


def _rejestr_i_ekrany(request: Request) -> tuple[Rejestr, tuple[Ekran, ...]]:
    # Rama, menu i trasy czytają ten sam rejestr i te same ekrany z app.state, więc nie ma drugiego źródła
    rejestr: object = request.app.state.rejestr
    ekrany: object = request.app.state.ekrany
    if not isinstance(rejestr, Rejestr) or not isinstance(ekrany, tuple):
        raise ValueError("Fabryka strony nie zapisała rejestru i ekranów w app.state.")
    return rejestr, cast("tuple[Ekran, ...]", ekrany)


def miesiac_z_tekstu(tekst: str) -> Okres:
    dopasowanie = _MIESIAC.fullmatch(tekst)
    if dopasowanie is None or not 1 <= int(dopasowanie.group(2)) <= 12:
        raise Odmowa(
            kod="strona.zly_miesiac",
            komunikat=f"„{tekst}” nie jest miesiącem.",
            co_dalej="Wpisz miesiąc w formie RRRR-MM, np. 2026-11.",
        )
    return Okres.miesiac(int(dopasowanie.group(1)), int(dopasowanie.group(2)))


def miesiac_adresu(parametry: tuple[tuple[str, str], ...], dzis: date) -> Okres:
    # Ten jeden wybór miesiąca jest wspólny dla ramy i operacji, więc strona nie ma dwóch domyślnych miesięcy
    tekst = dict(parametry).get("miesiac", "")
    if tekst:
        return miesiac_z_tekstu(tekst)
    # Bez wyboru pokazuje się poprzedni miesiąc, bo bieżący nie jest jeszcze zamknięty
    rok, miesiac = (dzis.year, dzis.month - 1) if dzis.month > 1 else (dzis.year - 1, 12)
    return Okres.miesiac(rok, miesiac)


def _napis_miesiaca(miesiac: Okres) -> str:
    return f"{_NAZWY_MIESIECY[miesiac.od.month - 1]} {miesiac.od.year}"


def renderuj(szablon: str, status: int, rama: Rama, token: str, e: object) -> HTMLResponse:
    html = _SRODOWISKO.get_template(szablon).render(rama=rama, e=e, csrf=lambda: token)
    return HTMLResponse(html, status_code=status)
