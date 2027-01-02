"""Rama strony: składanie odpowiedzi z szablonów, nagłówek i stan trybu.

Szablony czyta jedna instancja środowiska. Token CSRF zależy od żądania, więc wchodzi do kontekstu,
który przesłania globalną funkcję `csrf()` z tej instancji.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, cast

from fastapi import Request
from starlette.responses import HTMLResponse

from eliczydlo.okno_plik import PLIK_OKNA, BladOkna, wczytaj_motyw, wczytaj_skroty
from eliczydlo.operacje.rejestr import Rejestr
from eliczydlo.operacje.srodowisko import stara_baza_firmy
from eliczydlo.przeniesienie.alarm import BladStarejBazy, zmienione_tabele
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.rejestr_firm import wczytaj_rejestr
from eliczydlo.stan_firmy import StanFirmy, stan_firmy
from eliczydlo.strona.kopia import katalog_kopii, nip_z_configu, ostatnia_kopia
from eliczydlo.strona.menu import menu
from eliczydlo.strona.srodowisko import zbuduj_srodowisko
from eliczydlo.strona.straze import tozsamosc_lub_brak
from eliczydlo.strona.stany import pasek_aktualizacji, srodowisko_testowe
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
# Pusty pasek znaczy „brak zmian”, więc nieudane sprawdzenie musi mieć własny tekst
_TEKST_NIE_SPRAWDZONO = "Nie udało się sprawdzić, czy stary program dopisał dane. Brak paska nie oznacza braku zmian."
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
    config = k.config if k is not None else _config_z_sesji(request, ust)
    tylko_odczyt = _napis_kopii(ust, config)
    zakoncz = _zakoncz(ust)
    motyw = _motyw(ust)
    testowe = srodowisko_testowe(config)
    # Aplikacja bez sprawdzenia przy starcie, np. ramka w testach, nie ma wyniku, więc pasek się nie pokazuje
    aktualizacja = pasek_aktualizacji(getattr(request.app.state, "aktualizacja", None))
    # Odsyłacz Więcej jest tylko przy pełnej sesji, więc strony logowania go nie rysują
    zalogowana = tozsamosc_lub_brak(request) is not None
    if k is None:
        return Rama(
            tylko_odczyt=tylko_odczyt,
            zakoncz=zakoncz,
            skroty=skroty_strony(ust),
            motyw=motyw,
            zalogowana=zalogowana,
            srodowisko_testowe=testowe,
            aktualizacja=aktualizacja,
        )
    # Miesiąc ramy to ten sam, który dostają operacje na tej stronie, więc menu liczy się za ten okres
    miesiac = miesiac_adresu(tuple(request.query_params.multi_items()), k.zegar.dzis())
    rejestr, ekrany = _rejestr_i_ekrany(request)
    # Na serwerze menu nie pokazuje operacji, które da się wykonać tylko na komputerze z programem
    nawigacja = menu(k, miesiac, request.url.path, rejestr, ekrany, tylko_lokalnie=ust.tryb is Tryb.SERWER)
    return Rama(
        firma=k.firma.nazwa,
        nip=_nip(k),
        adres_firm="/firmy",
        okres=_napis_miesiaca(miesiac),
        dzialy=nawigacja.dzialy,
        w_dziale=nawigacja.w_dziale,
        wiecej=nawigacja.wiecej,
        motyw=motyw,
        tylko_odczyt=tylko_odczyt,
        zakoncz=zakoncz,
        skroty=skroty_strony(ust),
        alarm=_alarm_starej(ust, k),
        zalogowana=zalogowana,
        srodowisko_testowe=testowe,
        aktualizacja=aktualizacja,
    )


def _motyw(ust: UstawieniaStrony) -> str:
    # Motyw czyta się z tego samego pliku co skróty. Uszkodzony plik nie może przewrócić strony odmowy,
    # więc przyjmujemy to samo co przy braku klucza: motyw według systemu.
    try:
        return wczytaj_motyw(ust.rejestr.parent / PLIK_OKNA)
    except BladOkna:
        return "systemowy"


def _nip(k: Kontekst) -> str:
    # Bez NIP-u w configu pasek pokazuje sam napis firmy
    try:
        return nip_z_configu(k.config)
    except Odmowa:
        return ""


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


def _config_z_sesji(request: Request, ust: UstawieniaStrony) -> Path | None:
    """Config firmy z sesji dla stron bez kontekstu firmy, czyli listy firm i odmowy.

    Tylko tryb KOPIA czyta stąd datę paska, więc w innych trybach rejestru nie otwiera się. Uszkodzony rejestr
    nie przewraca strony odmowy: pasek zostaje bez daty.
    """
    if ust.tryb is not Tryb.KOPIA:
        return None
    wynik = tozsamosc_lub_brak(request)
    if wynik is None or not wynik.firma_id:
        return None
    try:
        wpisy = wczytaj_rejestr(ust.rejestr)
    except Odmowa:
        return None
    return next((wpis.config for wpis in wpisy if wpis.id == wynik.firma_id), None)


def _alarm_starej(ust: UstawieniaStrony, k: Kontekst) -> str:
    """Pasek o zmianie starego pliku firmy NOWA. Błąd starej bazy nie może przewrócić strony, ale nie może też
    wyglądać jak brak zmian: nieudane sprawdzenie ma własny tekst."""
    # Kopia nie czyta starej bazy firmy, bo jej plik leży w katalogu kopii
    if ust.tryb is Tryb.KOPIA:
        return ""
    try:
        stara = stara_baza_firmy(k.config)
    except Odmowa as blad:
        # Odmowa ma komunikat i wskazówkę dla osoby, więc idzie na pasek razem z tekstem o braku sprawdzenia
        return f"{_TEKST_NIE_SPRAWDZONO} {blad.komunikat} {blad.co_dalej}"
    if stan_firmy(stara) is not StanFirmy.NOWA:
        return ""
    try:
        tabele = zmienione_tabele(k.conn, stara)
    except BladStarejBazy as blad:
        return _alarm_bazy(blad)
    except (OSError, ValueError):
        # Odczyt pliku albo zapisanych skrótów nie wyszedł: strona działa dalej, a przyczyna idzie do dziennika
        _LOG.warning("Nie udało się sprawdzić starego pliku firmy", exc_info=True)
        return _TEKST_NIE_SPRAWDZONO
    if not tabele:
        return ""
    return (
        f"Stary program dopisał zmiany w tabelach: {', '.join(tabele)}. "
        "Tych zmian nie ma w nowych księgach, a cofnięcie przeniesienia jest zablokowane. "
        "Odinstaluj stary program."
    )


def _alarm_bazy(blad: BladStarejBazy) -> str:
    # Flagi liczy przeniesienie, bo ono zna błędy SQLite. Tu zostaje tylko tekst dla strony
    if blad.zajeta:
        return _TEKST_ZAJETEJ
    if blad.uszkodzona:
        return _TEKST_USZKODZONEJ
    _LOG.warning("Nie udało się sprawdzić starego pliku firmy", exc_info=blad)
    return _TEKST_NIE_SPRAWDZONO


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
    if dopasowanie is None or int(dopasowanie.group(1)) < 1 or not 1 <= int(dopasowanie.group(2)) <= 12:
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
