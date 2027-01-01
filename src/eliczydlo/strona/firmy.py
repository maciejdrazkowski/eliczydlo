"""Firma w sesji strony: rejestr podmiotów, zamiana sesji na config i bazę, straż przed bazą.

Rejestr `podmioty.toml` czyta i pisze ta sama funkcja, którą używa stary program, więc zapis
podmienia cały plik naraz. Identyfikator firmy to NIP (`entity_id`), a nie `podmiot.id`, bo
ten w każdej bazie jest równy 1.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from fastapi import FastAPI, Request
from starlette.responses import RedirectResponse, Response

from eliczydlo.okno_plik import PLIK_OKNA, BladOkna, zapisz_ostatnia
from eliczydlo.przeniesienie.blokada import uzupelnij_znacznik_otwarcia
from eliczydlo.silnik.rejestr_firm import WpisFirmy, wczytaj_rejestr
from eliczydlo.operacje.srodowisko import Srodowisko, stara_baza_firmy
from eliczydlo.silnik.baza import BladBazy
from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy
from eliczydlo.silnik.baza.stan_pliku import StanBazy, powod_bazy, stan_bazy
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, stan_firmy
from eliczydlo.strona.kopia import plik_ostatniej_kopii
from eliczydlo.strona.odmowy import status_odmowy, strona_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc, zmien_firme
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import Czynnosc, Komunikat, Pusto, Ton

if TYPE_CHECKING:
    from eliczydlo.strona.ekrany import Ekran

_LOG = logging.getLogger(__name__)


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

    Baza to ten sam plik, który otwiera sesja przez `sr.baza`: plik nowych ksiąg w każdym stanie.
    Straż firmy decyduje przed otwarciem, czy wolno tę bazę otworzyć. W trybie KOPIA baza to plik
    ostatniej kopii, a baza z configu nie jest w ogóle czytana.
    """
    wpis = _wpis_z_sesji(request)
    if _ustawienia(request).tryb is Tryb.KOPIA:
        return Dostep(
            config=wpis.config,
            baza=_kopia_do_odczytu(request, wpis.config),
            tylko_odczyt=True,
            powod="Kopia jest tylko do odczytu.",
        )
    baza = sciezka_nowej(stara_baza_firmy(wpis.config))
    return Dostep(config=wpis.config, baza=baza, tylko_odczyt=False, powod="")


def srodowisko_strony(ust: UstawieniaStrony, sr: Srodowisko) -> Srodowisko:
    """Środowisko operacji strony. W trybie KOPIA każda baza to plik ostatniej kopii, więc baza z configu się nie otwiera."""
    if ust.tryb is not Tryb.KOPIA:
        return sr
    plik_okna = ust.rejestr.parent / PLIK_OKNA
    return replace(sr, baza=lambda config: plik_ostatniej_kopii(plik_okna, config))


def _kopia_do_odczytu(request: Request, config: Path) -> Path:
    """Plik ostatniej kopii tej firmy z katalogu `[okno.kopia]`. Brak kopii to odmowa, nie pusta baza."""
    return plik_ostatniej_kopii(_ustawienia(request).rejestr.parent / PLIK_OKNA, config)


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


# Trasy, które otwierają bazę firmy z sesji: operacje, ekrany, wykonania i pliki. Przeniesienie bazy nie otwiera.
_OPERACJE = "/op/"
_PRZENIESIENIE = "/op/przeniesienie/"
_WYKONANIA = "/wykonania"
_PLIKI = "/pliki/"
# Kopia sprawdza plik znacznika, a nie bazę, więc przechodzi także przy zaginionej albo braku bazy.
_KOPIA_SPRAWDZ_PLIK = "/op/rdzen/kopia_sprawdz_plik"
# Aktualizacja stosuje migracje, więc jako jedyna działa przy bazie, która na nie czeka.
_BAZA_AKTUALIZUJ = "/op/rdzen/baza_aktualizuj"
_BEZ_BAZY = frozenset({StanFirmy.ZAGUBIONA, StanFirmy.BRAK})


def _otwiera_baze(request: Request) -> bool:
    sciezka = request.url.path
    if sciezka.startswith(_PRZENIESIENIE):
        return False
    if sciezka.startswith(_OPERACJE) or sciezka == _WYKONANIA or sciezka.startswith(_WYKONANIA + "/"):
        return True
    if sciezka.startswith(_PLIKI):
        return True
    # Ekrany czytają bazę firmy tak samo jak operacje, więc ich adresy są pod strażą.
    return any(ekran.adres == sciezka for ekran in _ekrany(request))


def _ekrany(request: Request) -> tuple[Ekran, ...]:
    ekrany: object = request.app.state.ekrany
    if not isinstance(ekrany, tuple):
        raise ValueError("Fabryka strony nie zapisała ekranów w app.state.ekrany.")
    return cast("tuple[Ekran, ...]", ekrany)


def straz_firmy(request: Request) -> None:
    """Trasa otwierająca bazę firmy idzie tylko przy firmie z sesji, której baza jest gotowa do pracy.

    Wyjątek to aktualizacja bazy czekającej na migrację, bo bez niej taka firma nie ruszy.
    """
    if not _otwiera_baze(request):
        return
    sciezka = request.url.path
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
    if adres is None or _aktualizacja_bazy(sciezka, wpis, adres):
        return
    raise PrzekierowanieFirmy(adres)


def firma_otwieralna(request: Request) -> bool:
    """Czy firma z sesji ma bazę, którą wolno otworzyć. Ta sama zgoda co straż, ale bez wyjątku na aktualizację.

    Strona Więcej pyta o to przed liczeniem ramy, więc firma STARA, ZAGUBIONA, BRAK, uszkodzona albo bez kopii
    daje stronę bez grup firmy, a nie błąd.
    """
    if not tozsamosc(request).firma_id:
        return False
    try:
        wpis = _wpis_z_sesji(request)
        if _ustawienia(request).tryb is Tryb.KOPIA:
            dostep(request)
            return True
        return przekierowanie_firmy(wpis) is None
    except (Odmowa, OSError, BladBazy):
        return False


def _aktualizacja_bazy(sciezka: str, wpis: WpisFirmy, adres: str) -> bool:
    # Adres „nowe księgi” wraca też dla firmy STARA, więc o wyjątku decyduje stan NOWA, czyli baza do migracji.
    return sciezka == _BAZA_AKTUALIZUJ and adres == f"/firmy/{wpis.id}/nowe-ksiegi" and _stan(wpis) is StanFirmy.NOWA


# Od tylu firm w rejestrze lista pokazuje pole szukania. Krótsza lista mieści się na ekranie cała.
OD_ILU_FIRM_SZUKANIE = 6


@dataclass(frozen=True, slots=True)
class WierszFirmy:
    etykieta: str  # nazwa firmy, na przycisku wyboru
    nip: str
    stan: str  # opis stanu z plików; forma firmy i liczba spraw nie są znane bez otwarcia bazy
    adres: str  # POST wyboru firmy
    otwarta: bool  # firma jest otwarta w tej sesji


@dataclass(frozen=True, slots=True)
class EkranFirm:
    komunikat: Komunikat | None  # szablon bazowy czyta `e.komunikat`
    wiersze: tuple[WierszFirmy, ...]
    pusto: Pusto
    # Odnośnik „Nowa firma”; None, gdy trasa pierwszego uruchomienia na tym trybie nie istnieje
    nowa: Czynnosc | None = None
    # Pole szukania stoi od OD_ILU_FIRM_SZUKANIE firm; `szukane` to tekst z adresu, który pole pokazuje z powrotem
    szukaj_widoczne: bool = False
    szukane: str = ""


# Opis stanu na liście. Pokazuje tylko to, co mówi stan z plików, bez zgadywania.
_OPIS_STANU: Mapping[StanFirmy, str] = {
    StanFirmy.NOWA: "Księgi w nowym programie.",
    StanFirmy.STARA: "Księgi w starym programie.",
    StanFirmy.ZAGUBIONA: "Brak pliku ksiąg po przełączeniu.",
    StanFirmy.BRAK: "Brak pliku ksiąg.",
}
_OPIS_BEZ_CONFIGU = "Nie udało się odczytać configu firmy."
_OPIS_BRAK_CONFIGU = "Ta firma jest w rejestrze, ale jej configu nie znaleziono."

# Powód z `/firmy?powod=...`, który strona lokalna daje przy starcie z `--config`. Adres niesie tylko kod z tej listy,
# bo tekst z adresu pokazałby cudzy komunikat. Nieznany kod nie pokazuje nic.
POWOD_CONFIG_NIECZYTELNY = "config_nieczytelny"
POWOD_NIP_W_INNYM_CONFIGU = "nip_w_innym_configu"
POWOD_CONFIG_POZA_REJESTREM = "config_poza_rejestrem"
_KOMUNIKATY_POWODU: Mapping[str, Komunikat] = {
    POWOD_CONFIG_NIECZYTELNY: Komunikat(
        ton=Ton.UWAGA,
        co_sie_stalo="Config wskazany przy uruchomieniu nie da się odczytać jako config firmy.",
        co_dalej="Wskaż config.toml z sekcją [firma], z NIP-em i nazwą. Firmy z listy nie zmieniły się.",
    ),
    POWOD_NIP_W_INNYM_CONFIGU: Komunikat(
        ton=Ton.UWAGA,
        co_sie_stalo="Firma o tym NIP jest już w rejestrze, ale z innym configiem.",
        co_dalej="Otwórz firmę z listy. Drugi wpis dla tego samego NIP nie powstaje.",
    ),
    POWOD_CONFIG_POZA_REJESTREM: Komunikat(
        ton=Ton.UWAGA,
        co_sie_stalo="Tego configu nie ma w rejestrze firm, a w tym trybie programu firm do rejestru się nie dopisuje.",
        co_dalej="Otwórz firmę z listy albo uruchom program w trybie lokalnym.",
    ),
}


def podlacz_firmy(aplikacja: FastAPI) -> None:
    aplikacja.add_api_route("/firmy", _lista_firm, methods=["GET"], name="firmy")
    aplikacja.add_api_route("/firmy/{id}/otworz", wybierz_firme, methods=["POST"], name="firmy-otworz")
    # Ekrany, na które wskazują przekierowania. Dopóki ich nie ma, pokazują przyczynę i radę zamiast 404.
    aplikacja.add_api_route("/firmy/{id}/awaria", _ekran_awarii, methods=["GET"], name="firmy-awaria")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi", _ekran_nowych_ksiag, methods=["GET"], name="firmy-nowe-ksiegi")


def _ekran_awarii(request: Request, id: str) -> Response:
    # Ekran awarii firmy: na razie sam komunikat, adres zostaje.
    return _stan_firmy_strona(request, id)


def _ekran_nowych_ksiag(request: Request, id: str) -> Response:
    # Ekran przełączenia na nowe księgi: na razie sam komunikat, adres zostaje.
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
    wpisy = firmy(ust)
    szukaj_widoczne = len(wpisy) >= OD_ILU_FIRM_SZUKANIE
    # Bez pola szukania lista nie filtruje, nawet gdy adres z parametrem wpisano ręcznie
    szukane = request.query_params.get("szukaj", "").strip() if szukaj_widoczne else ""
    otwarta = tozsamosc(request).firma_id
    pasujace = _pasujace(wpisy, szukane)
    ekran = EkranFirm(
        komunikat=_KOMUNIKATY_POWODU.get(request.query_params.get("powod", "")),
        wiersze=tuple(_wiersz(w, otwarta) for w in pasujace),
        pusto=_pusto(wpisy, szukane),
        nowa=_czynnosc_nowej_firmy(ust),
        szukaj_widoczne=szukaj_widoczne,
        szukane=szukane,
    )
    return renderuj("firmy.html", 200, zbuduj_rame(request, ust, None), csrf_tokenu(request), ekran)


def _pasujace(wpisy: tuple[WpisFirmy, ...], szukane: str) -> tuple[WpisFirmy, ...]:
    # Nazwa bez wielkości liter. NIP dopasowuje się tylko wtedy, gdy wpisano same cyfry, spacje i myślniki,
    # bo ludzie wpisują go z odstępami; inny tekst (np. „abc 12”) szuka tylko po nazwie
    if not szukane:
        return wpisy
    tekst = szukane.casefold()
    nip = re.sub(r"[ -]", "", szukane) if re.fullmatch(r"[0-9 -]+", szukane) else ""
    return tuple(w for w in wpisy if tekst in w.nazwa.casefold() or (nip and nip in w.id))


def _wiersz(wpis: WpisFirmy, otwarta: str) -> WierszFirmy:
    return WierszFirmy(
        etykieta=wpis.nazwa,
        nip=wpis.id,
        stan=_opis_stanu(wpis),
        adres=f"/firmy/{wpis.id}/otworz",
        otwarta=wpis.id == otwarta,
    )


def _pusto(wpisy: tuple[WpisFirmy, ...], szukane: str) -> Pusto:
    # Dwa różne zdania: brak firm w rejestrze i brak trafienia, bo każde z nich ma inną radę
    if not wpisy:
        return Pusto("Brak firm w rejestrze.")
    return Pusto(f"Żaden wpis nie pasuje do „{szukane}”.", Czynnosc("Pokaż wszystkie", "/firmy"))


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
    # Tryb KOPIA nic nie zapisuje: okno.toml leży obok danych tego komputera, a kopia jest tylko do odczytu.
    # Ostatnia firma idzie do okno.toml przed zmianą sesji, więc przy błędzie pliku sesja zostaje bez zmian
    if ust.tryb is not Tryb.KOPIA:
        try:
            zapisz_ostatnia(ust.rejestr.parent / PLIK_OKNA, wpis.id)
        except BladOkna as blad:
            raise Odmowa(
                kod="strona.okno_nieczytelne",
                komunikat=f"Nie da się zapisać ostatniej firmy w okno.toml: {blad}",
                co_dalej="Popraw albo usuń plik okno.toml.",
            ) from None
    zmien_firme(request, wpis.id)
    if ust.tryb is Tryb.KOPIA:
        return RedirectResponse("/", status_code=303)
    _uzupelnij_znacznik(wpis)
    return RedirectResponse(przekierowanie_firmy(wpis) or "/", status_code=303)


def _uzupelnij_znacznik(wpis: WpisFirmy) -> None:
    # Otwarcie firmy dopisuje znacznik, którego brakuje, ale błąd zapisu to tylko ostrzeżenie w logu.
    # Tryb KOPIA tego nie robi, bo jego config może wskazywać cudzy dysk, a kopia jest tylko do odczytu.
    try:
        stara = stara_baza_firmy(wpis.config)
        if stan_firmy(stara) is StanFirmy.NOWA:
            uzupelnij_znacznik_otwarcia(stara)
    except (OSError, Odmowa) as blad:
        _LOG.warning("Nie udało się uzupełnić znacznika firmy %s: %s", wpis.id, blad)


def _ustawienia(request: Request) -> UstawieniaStrony:
    ust: object = request.app.state.ustawienia
    if not isinstance(ust, UstawieniaStrony):
        raise ValueError("Fabryka strony nie zapisała UstawieniaStrony w app.state.ustawienia.")
    return ust


def _wpis_z_sesji(request: Request) -> WpisFirmy:
    firma_id = tozsamosc(request).firma_id
    if not firma_id:
        raise _odmowa_nieotwartej()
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
                    f'Sprawdź gotowość poleceniem `eliczydlo przeniesienie sprawdz --config "{wpis.config}"`. '
                    f'Zgodę zapisz poleceniem `eliczydlo przeniesienie zatwierdz --config "{wpis.config}" '
                    "--skrot SKROT`, "
                    "gdzie SKROT to skrót z wyniku sprawdzenia. "
                    f'Przełączenie zrób poleceniem `eliczydlo przeniesienie wykonaj --config "{wpis.config}"`, '
                    "gdy sprawdzenie przejdzie i zgoda będzie zapisana."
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
        return powod_bazy(sciezka_nowej(stara), wpis.config)
    except Odmowa as blad:
        return blad.opis()


def _odmowa_nieotwartej() -> Odmowa:
    # Sesja nie wskazuje żadnej firmy: firmy mogą być w rejestrze, ale żadna nie jest otwarta
    return Odmowa(
        kod="strona.firma_nieotwarta",
        komunikat="Żadna firma nie jest otwarta w tej sesji.",
        co_dalej="Otwórz firmę z listy firm.",
    )


def _odmowa_spoza_rejestru() -> Odmowa:
    # Numer, którego nie ma w rejestrze firm: firmy takiej programowi nie ma
    return Odmowa(
        kod="strona.firma_spoza_rejestru",
        komunikat="Firma o tym numerze nie jest w rejestrze firm.",
        co_dalej="Wybierz firmę z listy firm albo dodaj ją do rejestru.",
    )


