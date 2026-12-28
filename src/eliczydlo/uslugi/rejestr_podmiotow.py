"""Rejestr podmiotów — trwały spis firm, które program zna (
i punkt 1).

Topologia jest jedna baza na podmiot (migracja 0016, `CHECK (id = 1)`),
więc spisu podmiotów NIE DA SIĘ trzymać w bazie: każda z nich wie
wyłącznie o sobie i odmawia otwarcia, gdy trafi na cudzy NIP
(`uslugi.podmiot.zapewnij_podmiot`). Rejestr musi więc leżeć POZA
bazami i poza katalogami podmiotów — inaczej odpowiedź na pytanie
„jakie podmioty w ogóle istnieją" wymagałaby znajomości tej odpowiedzi.

Trzyma trzy rzeczy na podmiot: NIP (`entity_id` — ten sam, którym
stemplowane są wiersze), nazwę do pokazania człowiekowi i BEZWZGLĘDNĄ
ścieżkę do jego `config.toml`. Wszystko inne — gdzie leży baza, eksport,
katalog sekretów, jak nazywa się zadanie Harmonogramu — wynika już z
tego configu (`core.config`, `core.sekrety`, `uslugi.harmonogram`) i
powielone tutaj zaczęłoby się rozjeżdżać z prawdą po pierwszej zmianie
w pliku podmiotu.

Konsekwencja projektowa warta nazwania wprost: rejestr NIE narzuca
konwencji katalogów. Decyzja macierzy („gdzie stoją katalogi
podmiotów i jak nazywa się plik bazy") jest otwarta i ten moduł jej nie
przesądza — zapisuje ścieżkę, którą użytkownik wskazał, jakakolwiek by
była. Gdyby rejestr wyliczał ją z NIP-u wedle wzoru, zostałaby
rozstrzygnięta tutaj, po cichu i bez użytkownika.
"""

from __future__ import annotations

import os
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eliczydlo.bledy import RejestrError
from eliczydlo.core.config import ucieczka_toml
from eliczydlo.core.db import ZMIENNA_DOPUSC_PRODUKCJE_W_TESTACH

__all__ = [
    "ZMIENNA_REJESTR",
    "WpisRejestru",
    "sciezka_rejestru",
    "wczytaj",
    "dopisz",
    "wpis_dla_configu",
]

#: Zmienna środowiskowa ze ścieżką DO PLIKU rejestru — jedyny sposób,
#: żeby wskazać inny rejestr niż domyślny (testy, druga instalacja na
#: tej samej maszynie). Ten sam wzorzec co `ELICZYDLO_CONFIG`.
ZMIENNA_REJESTR = "ELICZYDLO_REJESTR"

_NAGLOWEK = """\
# Rejestr podmiotów znanych programowi eliczydlo.
#
# Plik generowany przez `eliczydlo podmiot zaloz` i `eliczydlo podmiot
# zarejestruj` (uslugi/rejestr_podmiotow.py). Wolno go edytować ręcznie —
# jest zwykłym TOML-em i nie trzyma niczego, czego nie dałoby się odtworzyć
# z samych plików config.toml wymienionych niżej.
#
# `config` to ścieżka do config.toml podmiotu. Wszystko pozostałe (baza,
# eksport, katalog sekretów, nazwa zadania Harmonogramu) wynika z TAMTEGO
# pliku, nie stąd.
"""


@dataclass(frozen=True)
class WpisRejestru:
    """Jeden podmiot w spisie.

    `plik_config` jest BEZWZGLĘDNY. Ścieżka względna byłaby względem
    czegoś — a rejestr jest czytany z katalogu roboczego, którego nie
    kontroluje."""

    entity_id: str
    nazwa: str
    plik_config: Path


def sciezka_rejestru() -> Path:
    """Gdzie leży rejestr.

    Pierwszeństwo, wzorem `core.config.wczytaj`: jawna zmienna
    środowiskowa `ELICZYDLO_REJESTR` przebija wartość domyślną. Wartość
    domyślna to katalog danych aplikacji użytkownika (`%APPDATA%\\
    eliczydlo\\podmioty.toml` na Windows, `~/.eliczydlo/podmioty.toml`
    poza nim) — celowo NIE katalog żadnego podmiotu ani repo: spis, który
    leży w katalogu jednej z firm, znika razem z nią i zakłada, że ta
    firma jest w jakimś sensie pierwsza."""
    jawna = os.environ.get(ZMIENNA_REJESTR)
    if jawna:
        return Path(jawna)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "eliczydlo" / "podmioty.toml"
    return Path.home() / ".eliczydlo" / "podmioty.toml"


def _bezpieczna_pod_pytest(sciezka: Path) -> bool:
    """Bezpiecznik bliźniaczy do `core.db._czy_bezpiecznie_pod_pytest`
    — powielony zamiast zaimportowany, bo tamten jest
    prywatny dla `core.db` i pilnuje innego pliku.

    Powód jest ten sam: test, który zapomni wskazać `ELICZYDLO_REJESTR`,
    dopisałby podmiot do PRAWDZIWEGO rejestru właściciela — i zrobiłby to
    po cichu, bo zapis się uda."""
    if "PYTEST_CURRENT_TEST" not in os.environ:
        return True
    if os.environ.get(ZMIENNA_DOPUSC_PRODUKCJE_W_TESTACH) == "1":
        return True
    katalog_tmp = Path(tempfile.gettempdir()).resolve()
    try:
        absolutna = sciezka.resolve()
    except OSError:
        return False
    return katalog_tmp in absolutna.parents


def _tekst_toml(wartosc: str) -> str:
    """Literał tekstowy TOML. Ścieżki na Windows są pełne odwrotnych
    ukośników, więc ucieczka nie jest tu ozdobą: `C:\\firma\\config.toml`
    zapisane dosłownie w cudzysłowie daje `\\f` — poprawny escape TOML-a
    o zupełnie innym znaczeniu."""
    if "\n" in wartosc or "\r" in wartosc:
        raise RejestrError(
            f"Wartość {wartosc!r} zawiera znak nowej linii — rejestr trzyma "
            "jednolinijkowe napisy (NIP, nazwa, ścieżka).", kod="rejestr.znak_nowej_linii"
        )
    return '"' + ucieczka_toml(wartosc) + '"'


def _sciezka_rejestru_lub(sciezka: Path | None) -> Path:
    return sciezka if sciezka is not None else sciezka_rejestru()


def wczytaj(sciezka: Path | None = None) -> tuple[WpisRejestru, ...]:
    """Spis podmiotów. Nieistniejący plik to PUSTY spis, nie błąd —
    instalacja sprzed rejestru jest stanem normalnym, nie awarią.

    Uszkodzony plik to co innego: podnosi `RejestrError`. Cicha pusta
    lista w tym miejscu znaczyłaby „nie masz podmiotów" tam, gdzie prawdą
    jest „nie umiem odczytać, jakie masz" — a to jest różnica między
    instrukcją a przemilczeniem."""
    plik = _sciezka_rejestru_lub(sciezka)
    if not plik.is_file():
        return ()

    try:
        with plik.open("rb") as f:
            dane: dict[str, Any] = tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as e:
        raise RejestrError(
            f"Nie udało się odczytać rejestru podmiotów {plik}: {e}\n"
            "Rejestr jest zwykłym plikiem TOML — popraw go w edytorze albo "
            "usuń i odbuduj poleceniem `eliczydlo podmiot zarejestruj "
            "--config <ścieżka do config.toml>` dla każdego podmiotu.", kod="rejestr.nieczytelny"
        ) from e

    wpisy: list[WpisRejestru] = []
    for surowy in dane.get("podmiot", []):
        brakujace = [k for k in ("entity_id", "nazwa", "config") if k not in surowy]
        if brakujace:
            raise RejestrError(
                f"Wpis w rejestrze {plik} nie ma pól: {', '.join(brakujace)}.\n"
                "Każdy [[podmiot]] musi mieć entity_id (NIP), nazwa i config "
                "(ścieżka do config.toml).", kod="rejestr.wpis_bez_pol"
            )
        wpisy.append(
            WpisRejestru(
                entity_id=str(surowy["entity_id"]),
                nazwa=str(surowy["nazwa"]),
                plik_config=Path(str(surowy["config"])),
            )
        )

    nipy = [w.entity_id for w in wpisy]
    powtorzone = {nip for nip in nipy if nipy.count(nip) > 1}
    if powtorzone:
        raise RejestrError(
            f"Rejestr {plik} ma po kilka wpisów na ten sam NIP: "
            f"{', '.join(sorted(powtorzone))}.\n"
            "Jeden podmiot to jedna baza i jeden config.toml — zostaw jeden "
            "wpis na NIP i usuń pozostałe.", kod="rejestr.powtorzony_nip"
        )
    return tuple(wpisy)


def _zapisz(wpisy: tuple[WpisRejestru, ...], plik: Path) -> None:
    """Zapis podmieniający plik w całości (`os.replace`), nie dopisujący
    do niego. Rejestr przerwany w połowie zapisu byłby spisem, który
    zgubił podmiot — a zgubiony podmiot to firma, o której program
    przestał wiedzieć."""
    linie = [_NAGLOWEK]
    for wpis in wpisy:
        linie.append(
            "\n[[podmiot]]\n"
            f"entity_id = {_tekst_toml(wpis.entity_id)}\n"
            f"nazwa = {_tekst_toml(wpis.nazwa)}\n"
            f"config = {_tekst_toml(str(wpis.plik_config))}\n"
        )
    plik.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = plik.with_name(plik.name + ".tmp")
    tymczasowy.write_text("".join(linie), encoding="utf-8", newline="\n")
    os.replace(tymczasowy, plik)


def dopisz(
    entity_id: str,
    nazwa: str,
    plik_config: Path,
    *,
    sciezka: Path | None = None,
) -> tuple[WpisRejestru, ...]:
    """Dokłada podmiot do spisu i zwraca spis po dopisaniu.

    Odmawia, gdy NIP już jest w rejestrze albo gdy ten sam `config.toml`
    jest już zapisany pod innym NIP-em. Oba przypadki są tym samym
    błędem widzianym z dwóch stron: dwa wpisy wskazujące jedną bazę
    znaczą, że przełącznik podmiotu miałby dwa razy tę samą
    firmę pod dwiema nazwami."""
    plik = _sciezka_rejestru_lub(sciezka)
    if not _bezpieczna_pod_pytest(plik):
        raise RejestrError(
            f"Test próbuje zapisać rejestr podmiotów POZA katalogiem "
            f"tymczasowym systemu: {plik}\n"
            f"Ustaw {ZMIENNA_REJESTR} na ścieżkę pod `tmp_path` albo przekaż "
            "`sciezka=` wprost — inaczej test dopisałby podmiot do "
            "prawdziwego rejestru właściciela.", kod="rejestr.zapis_poza_tmp"
        )

    absolutny = Path(plik_config).resolve()
    istniejace = wczytaj(plik)

    for wpis in istniejace:
        if wpis.entity_id == entity_id:
            raise RejestrError(
                f"Podmiot {entity_id} jest już w rejestrze {plik} — jego "
                f"config.toml to {wpis.plik_config}.\n"
                "Jeden NIP to jeden podmiot i jedna baza. Jeżeli podmiot "
                "przeprowadził się do innego katalogu, popraw ścieżkę w "
                "rejestrze zamiast dopisywać drugi wpis.", kod="rejestr.podmiot_juz_w_rejestrze"
            )
        if wpis.plik_config == absolutny:
            raise RejestrError(
                f"Config {absolutny} jest już w rejestrze {plik} jako podmiot "
                f"{wpis.entity_id} ({wpis.nazwa}).\n"
                "Jeden config.toml opisuje dokładnie jeden podmiot.", kod="rejestr.config_juz_w_rejestrze"
            )

    wszystkie = (*istniejace, WpisRejestru(entity_id, nazwa, absolutny))
    _zapisz(wszystkie, plik)
    return wszystkie


def wpis_dla_configu(
    plik_config: Path, *, sciezka: Path | None = None
) -> WpisRejestru | None:
    """Wpis opisujący TEN config, albo `None`. Pozwala poleceniu i (w
    oknu powiedzieć, który z wypisanych podmiotów jest tym
    aktualnie otwartym, bez porównywania napisów po stronie widoku."""
    absolutny = Path(plik_config).resolve()
    for wpis in wczytaj(sciezka):
        if wpis.plik_config == absolutny:
            return wpis
    return None
