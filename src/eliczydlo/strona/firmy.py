"""Firma w sesji strony: rejestr podmiotów, zamiana sesji na config i bazę, straż przed bazą.

Rejestr `podmioty.toml` czyta i pisze ta sama funkcja, którą używa stary program, więc zapis
podmienia cały plik naraz. Identyfikator firmy to NIP (`entity_id`), a nie `podmiot.id`, bo
ten w każdej bazie jest równy 1.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.responses import RedirectResponse, Response

from eliczydlo.okno_plik import PLIK_OKNA, BladOkna, zapisz_ostatnia
from eliczydlo.silnik.rejestr_firm import WpisFirmy, wczytaj_rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, stara_baza_firmy
from eliczydlo.silnik.baza import oczekujace_migracje, otworz
from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy
from eliczydlo.silnik.baza.stan_pliku import StanBazy, stan_bazy
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, stan_firmy
from eliczydlo.strona.kopia import plik_ostatniej_kopii
from eliczydlo.strona.odmowy import status_odmowy, strona_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc, zmien_firme
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Czynnosc, Komunikat, PozycjaWyboru, Pusto


@dataclass(frozen=True, slots=True)
class Dostep:
    config: Path; baza: Path; tylko_odczyt: bool; powod: str


class PrzekierowanieFirmy(Exception):
    """Straż firmy odsyła operację na adres firmy, zanim jej baza zostanie otwarta."""

    def __init__(self, adres: str) -> None:
        super().__init__(adres)
        self.adres = adres


def firmy(ust: UstawieniaStrony) -> tuple[WpisFirmy, ...]:
    """Wpisy rejestru. Nie otwiera żadnej bazy, więc lista nie robi kontroli spójności."""
    return wczytaj_rejestr(ust.rejestr)


def config_zadania(request: Request) -> Path:
    """Jedyna zamiana firmy z sesji na config. Działa także dla firmy STARA."""
    return _wpis_z_sesji(request).config


def dostep(request: Request) -> Dostep:
    """Config, baza i powód odczytu firmy z sesji.

    Baza to plik nowy tylko dla firmy NOWA, w pozostałych stanach plik stary. Straż firmy
    decyduje przed otwarciem, czy wolno tę bazę otworzyć. W trybie KOPIA baza to plik ostatniej
    kopii, a baza z configu nie jest w ogóle czytana.
    """
    wpis = _wpis_z_sesji(request)
    if _ustawienia(request).tryb is Tryb.KOPIA:
        return Dostep(
            config=wpis.config,
            baza=_kopia_do_odczytu(request),
            tylko_odczyt=True,
            powod="Kopia jest tylko do odczytu.",
        )
    stara = stara_baza_firmy(wpis.config)
    baza = sciezka_nowej(stara) if stan_firmy(stara) is StanFirmy.NOWA else stara
    return Dostep(config=wpis.config, baza=baza, tylko_odczyt=False, powod="")


def srodowisko_strony(ust: UstawieniaStrony, sr: Srodowisko) -> Srodowisko:
    """Środowisko operacji strony. W trybie KOPIA każda baza to plik ostatniej kopii, więc baza z configu się nie otwiera."""
    if ust.tryb is not Tryb.KOPIA:
        return sr
    plik_okna = ust.rejestr.parent / PLIK_OKNA
    return replace(sr, baza=lambda _config: plik_ostatniej_kopii(plik_okna))


def _kopia_do_odczytu(request: Request) -> Path:
    """Plik ostatniej kopii z katalogu `[okno.kopia]`. Brak kopii to odmowa, nie pusta baza."""
    return plik_ostatniej_kopii(_ustawienia(request).rejestr.parent / PLIK_OKNA)


def configi_do_zadan(ust: UstawieniaStrony) -> tuple[Path, ...]:
    """Configi firm NOWA. Czyta się je przy każdym obiegu zadań, więc nowa firma nie wymaga startu.

    Config bez bazy nie wchodzi do kolejki: firma nie ma czego obsługiwać, a lista firm pokazuje przyczynę.
    """
    configi: list[Path] = []
    for wpis in wczytaj_rejestr(ust.rejestr):
        try:
            if _stan(wpis) is StanFirmy.NOWA:
                configi.append(wpis.config)
        except Odmowa:
            continue
    return tuple(configi)


def przekierowanie_firmy(wpis: WpisFirmy) -> str | None:
    """Dokąd straż odsyła firmę przed otwarciem jej bazy, albo `None`, gdy można pracować.

    Stan czyta się z plików, bez `PRAGMA quick_check`. Bazę otwiera się tylko do odczytu
    i tylko dla firmy NOWA, żeby sprawdzić, czy nie czeka na aktualizację.
    """
    stara = stara_baza_firmy(wpis.config)
    stan = stan_firmy(stara)
    if stan is StanFirmy.STARA:
        return f"/firmy/{wpis.id}/nowe-ksiegi"
    if stan is not StanFirmy.NOWA:
        return f"/firmy/{wpis.id}/awaria"
    return _przekierowanie_bazy(wpis.id, sciezka_nowej(stara))


# Trasy `/op/przeniesienie/...` nie otwierają bazy firmy z sesji, więc straż ich nie pilnuje.
_OPERACJE = "/op/"
_PRZENIESIENIE = "/op/przeniesienie/"
# Kopia sprawdza plik znacznika, a nie bazę, więc przechodzi także przy zaginionej albo braku bazy.
_KOPIA_SPRAWDZ_PLIK = "/op/rdzen/kopia_sprawdz_plik"
_BEZ_BAZY = frozenset({StanFirmy.ZAGUBIONA, StanFirmy.BRAK})


def straz_firmy(request: Request) -> None:
    """Operacja na bazie firmy idzie tylko przy firmie z sesji, której baza jest gotowa do pracy."""
    sciezka = request.url.path
    if not sciezka.startswith(_OPERACJE) or sciezka.startswith(_PRZENIESIENIE):
        return
    if not tozsamosc(request).firma_id:
        raise PrzekierowanieFirmy("/firmy")
    wpis = _wpis_z_sesji(request)
    if sciezka == _KOPIA_SPRAWDZ_PLIK and _stan(wpis) in _BEZ_BAZY:
        return
    if _ustawienia(request).tryb is Tryb.KOPIA:
        # Stan bazy z configu nie dotyczy kopii, więc straż pilnuje tylko, że kopia jest do otwarcia
        dostep(request)
        return
    adres = przekierowanie_firmy(wpis)
    if adres is not None:
        raise PrzekierowanieFirmy(adres)


@dataclass(frozen=True, slots=True)
class EkranFirm:
    komunikat: Komunikat | None  # szablon bazowy czyta `e.komunikat`
    wiersze: tuple[PozycjaWyboru, ...]
    pusto: Pusto
    # Odnośnik „Nowa firma”; None, gdy trasa pierwszego uruchomienia na tym trybie nie istnieje
    nowa: Czynnosc | None = None


# Opis stanu na liście. Pokazuje tylko to, co mówi stan z plików, bez zgadywania.
_OPIS_STANU: Mapping[StanFirmy, str] = {
    StanFirmy.NOWA: "Księgi w nowym programie.",
    StanFirmy.STARA: "Księgi w starym programie.",
    StanFirmy.ZAGUBIONA: "Brak pliku ksiąg po przełączeniu.",
    StanFirmy.BRAK: "Brak pliku ksiąg.",
}
_OPIS_BEZ_CONFIGU = "Nie udało się odczytać configu firmy."
_OPIS_BRAK_CONFIGU = "Ta firma jest w rejestrze, ale jej configu nie znaleziono."


def podlacz_firmy(aplikacja: FastAPI) -> None:
    aplikacja.add_api_route("/firmy", _lista_firm, methods=["GET"], name="firmy")
    aplikacja.add_api_route("/firmy/{id}/otworz", wybierz_firme, methods=["POST"], name="firmy-otworz")
    # Ekrany, na które wskazują przekierowania. Dopóki ich nie ma, pokazują przyczynę i radę zamiast 404.
    aplikacja.add_api_route("/firmy/{id}/awaria", _ekran_awarii, methods=["GET"], name="firmy-awaria")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi", _ekran_nowych_ksiag, methods=["GET"], name="firmy-nowe-ksiegi")


def _ekran_awarii(request: Request, id: str) -> Response:
    # Ekran awarii firmy: porcja 16 (FG-21) zastąpi to ciało, adres zostaje.
    return _stan_firmy_strona(request, id)


def _ekran_nowych_ksiag(request: Request, id: str) -> Response:
    # Ekran przełączenia na nowe księgi: porcja 16 (FG-10a, FG-10b) zastąpi to ciało, adres zostaje.
    return _stan_firmy_strona(request, id)


def _stan_firmy_strona(request: Request, id: str) -> Response:
    """Odmowa z przyczyną i radą dla firmy z adresu, a gdy firma jest gotowa, powrót na start."""
    ust = _ustawienia(request)
    wpis = next((w for w in wczytaj_rejestr(ust.rejestr) if w.id == id), None)
    opis = _odmowa_spoza_rejestru().opis() if wpis is None else _powod_zatrzymania(wpis)
    if opis is None:
        return RedirectResponse("/", status_code=303)
    return strona_odmowy(request, opis, status_odmowy(opis))


def _lista_firm(request: Request) -> Response:
    """Lista firm ze stanem z plików. Nie otwiera żadnej bazy, więc nie robi kontroli spójności."""
    ust = _ustawienia(request)
    wiersze = tuple(
        PozycjaWyboru(etykieta=w.nazwa, adres=f"/firmy/{w.id}/otworz", opis=f"NIP {w.id}. {_opis_stanu(w)}")
        for w in wczytaj_rejestr(ust.rejestr)
    )
    ekran = EkranFirm(
        komunikat=None,
        wiersze=wiersze,
        pusto=Pusto("Brak firm w rejestrze."),
        nowa=_czynnosc_nowej_firmy(ust),
    )
    return renderuj("firmy.html", 200, zbuduj_rame(request, ust, None), csrf_tokenu(request), ekran)


def _adres_nowej_firmy(ust: UstawieniaStrony) -> str:
    # Trasa `/pierwsze-uruchomienie` działa tylko lokalnie (`podlacz_start`), więc na serwerze i w kopii odnośnika nie ma
    return "/pierwsze-uruchomienie#droga-nowa" if ust.tryb is Tryb.LOKALNY else ""


def _czynnosc_nowej_firmy(ust: UstawieniaStrony) -> Czynnosc | None:
    adres = _adres_nowej_firmy(ust)
    return Czynnosc("Nowa firma", adres) if adres else None


def _opis_stanu(wpis: WpisFirmy) -> str:
    # Config usunięty albo nieczytelny nie może przewrócić listy, bo firma dalej jest w rejestrze
    if not wpis.config.is_file():
        return _OPIS_BRAK_CONFIGU
    try:
        stan = _stan(wpis)
    except (OSError, Odmowa):
        return _OPIS_BEZ_CONFIGU
    return _OPIS_STANU[stan]


async def wybierz_firme(request: Request, id: str) -> Response:
    """Wiąże sesję z firmą i odsyła tam, dokąd kieruje straż. Firma spoza rejestru to 409."""
    ust = _ustawienia(request)
    wpis = next((w for w in wczytaj_rejestr(ust.rejestr) if w.id == id), None)
    if wpis is None:
        opis = _odmowa_spoza_rejestru().opis()
        return strona_odmowy(request, opis, 409)
    # Ostatnia firma idzie do okno.toml przed zmianą sesji, więc przy błędzie pliku sesja zostaje bez zmian
    try:
        zapisz_ostatnia(ust.rejestr.parent / PLIK_OKNA, wpis.id)
    except BladOkna as blad:
        raise Odmowa(
            kod="strona.okno_nieczytelne",
            komunikat=f"Nie da się zapisać ostatniej firmy w okno.toml: {blad}",
            co_dalej="Popraw albo usuń plik okno.toml.",
        ) from None
    zmien_firme(request, wpis.id)
    if _ustawienia(request).tryb is Tryb.KOPIA:
        return RedirectResponse("/", status_code=303)
    return RedirectResponse(przekierowanie_firmy(wpis) or "/", status_code=303)


def _ustawienia(request: Request) -> UstawieniaStrony:
    ust: object = request.app.state.ustawienia
    if not isinstance(ust, UstawieniaStrony):
        raise ValueError("Fabryka strony nie zapisała UstawieniaStrony w app.state.ustawienia.")
    return ust


def _wpis_z_sesji(request: Request) -> WpisFirmy:
    firma_id = tozsamosc(request).firma_id
    for wpis in wczytaj_rejestr(_ustawienia(request).rejestr):
        if wpis.id == firma_id:
            return wpis
    raise _odmowa_spoza_rejestru()


def _stan(wpis: WpisFirmy) -> StanFirmy:
    return stan_firmy(stara_baza_firmy(wpis.config))


def _przekierowanie_bazy(firma_id: str, baza: Path) -> str | None:
    awaria = f"/firmy/{firma_id}/awaria"
    if not baza.is_file():
        return awaria
    stan = stan_bazy(baza)
    if stan is StanBazy.AWARIA:
        return awaria
    return f"/firmy/{firma_id}/nowe-ksiegi" if stan is StanBazy.DO_AKTUALIZACJI else None


_USZKODZONA_SQLITE = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})


def _powod_zatrzymania(wpis: WpisFirmy) -> OpisOdmowy | None:
    """Dlaczego firma nie pracuje na nowych księgach, albo `None`, gdy pracuje. Stan czyta się z plików, jak w straży."""
    try:
        stara = stara_baza_firmy(wpis.config)
        stan = stan_firmy(stara)
        if stan is StanFirmy.STARA:
            return Odmowa(
                kod="firma.w_starym_programie",
                komunikat="Firma prowadzi księgi w starym programie. Nowe księgi jej jeszcze nie obejmują.",
                co_dalej=(
                    f"Sprawdź gotowość poleceniem `eliczydlo przeniesienie sprawdz --config {wpis.config}`. "
                    "Przełączenie zrób poleceniem `eliczydlo przeniesienie wykonaj`, gdy sprawdzenie przejdzie."
                ),
            ).opis()
        if stan is StanFirmy.ZAGUBIONA:
            return Odmowa(
                kod="przeniesienie.zagubiona",
                komunikat="Firma przeszła do nowych ksiąg, a plik tych ksiąg zniknął.",
                co_dalej=(
                    f"Odtwórz kopię nowych ksiąg z katalogu {katalog_kopii_firmy(wpis.config)} "
                    "albo zwróć plik na miejsce."
                ),
            ).opis()
        if stan is StanFirmy.BRAK:
            return Odmowa(
                kod="firma.brak_pliku",
                komunikat="Firma nie ma pliku ksiąg.",
                co_dalej="Sprawdź, czy katalog firmy jest na miejscu, albo załóż firmę od nowa.",
            ).opis()
        return _powod_bazy(sciezka_nowej(stara), wpis.config)
    except Odmowa as blad:
        return blad.opis()


def _powod_bazy(baza: Path, config: Path) -> OpisOdmowy | None:
    """Stan pliku nowych księg: `None`, gdy można pracować, inaczej przyczyna i rada."""
    if not baza.is_file():
        return Odmowa(
            kod="firma.brak_pliku",
            komunikat="Firma nie ma pliku ksiąg.",
            co_dalej="Sprawdź, czy katalog firmy jest na miejscu, albo załóż firmę od nowa.",
        ).opis()
    try:
        conn = otworz(baza, tylko_odczyt=True)
    except sqlite3.Error as blad:
        return _opis_nieotwieralnej(blad, config)
    try:
        oczekuje = oczekujace_migracje(conn)
    except Odmowa as blad:
        # Nowsza baza albo za stara biblioteka SQLite: program nie może jej dotykać
        return blad.opis()
    except sqlite3.Error as blad:
        return _opis_nieotwieralnej(blad, config)
    finally:
        conn.close()
    if oczekuje:
        return Odmowa(
            kod="baza.do_aktualizacji",
            komunikat="Księgi czekają na aktualizację bazy. Nic nie wykonano.",
            co_dalej=f"Zrób kopię i zaktualizuj bazę poleceniem `eliczydlo --config {config} rdzen baza-aktualizuj`.",
        ).opis()
    return None


def _opis_nieotwieralnej(blad: sqlite3.Error, config: Path) -> OpisOdmowy:
    if blad.sqlite_errorcode & 0xFF in _USZKODZONA_SQLITE:
        return Odmowa(
            kod="baza.uszkodzona",
            komunikat="Baza firmy jest uszkodzona. Nic nie wykonano.",
            co_dalej=(
                f"Przywróć bazę z najnowszej kopii z katalogu {katalog_kopii_firmy(config)}. "
                "Uszkodzony plik zostaw do wglądu."
            ),
        ).opis()
    return Odmowa(
        kod="baza.nieotwieralna",
        komunikat="Nie da się otworzyć bazy firmy. Nic nie wykonano.",
        co_dalej="Poczekaj, aż inny proces skończy, i odśwież stronę. Jeśli problem wraca, sprawdź prawa do pliku firmy.",
    ).opis()


def _odmowa_spoza_rejestru() -> Odmowa:
    return Odmowa(
        kod="strona.firma_spoza_rejestru",
        komunikat="Firma z sesji nie jest w rejestrze firm.",
        co_dalej="Wybierz firmę z listy firm.",
    )


