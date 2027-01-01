"""Kopia ksiąg do odczytu bez sieci.

Okno pobiera kopię bazy firmy z serwera (operacja `rdzen.kopia`) i zapisuje ją
w katalogu kopii na tym komputerze. Plik kopii podmienia się dopiero po sprawdzeniu
schematu. Dzięki temu przerwane albo wadliwe pobranie nie zastępuje dobrej kopii.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import tomllib
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.operacje.zdalny_klient import BladPoWyslaniu, BladZdalny, ZadanieZdalne, wywolaj
from eliczydlo.silnik.baza import oczekujace_migracje, otworz
from eliczydlo.silnik.baza.kopia import sprawdz_kopie
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.zegar import Zegar

OPERACJA_KOPII = "rdzen.kopia"
NAZWA_KOPII = "kopia.sqlite"
NAZWA_METADANYCH = "kopia.json"
# Pliki robocze mają inne nazwy, więc przerwany zapis nie wygląda jak gotowa kopia.
PRZYROSTEK_ROBOCZEGO = ".robocza"
_ROZMIAR_PORCJI = 1 << 20


@dataclass(frozen=True, slots=True)
class UstawieniaKopii:
    """Sekcja `[okno.kopia]` z `okno.toml` oraz config firmy z ustawień okna."""

    ssh: str  # program ssh, ścieżka jak w `okno.toml`
    host: str  # host z configu ssh
    polecenie: str  # polecenie zdalne, np. `eliczydlo zdalnie`
    katalog: Path  # katalog kopii na tym komputerze, ścieżka bezwzględna
    config: Path  # config firmy; NIP firmy czyta się z jego `[firma]`


@dataclass(frozen=True, slots=True)
class StanKopii:
    """Kopia leżąca na dysku, gotowa do otwarcia tylko do odczytu."""

    plik: Path
    pobrano: datetime
    sha256: str
    rozmiar: int


def pobierz_kopie(u: UstawieniaKopii) -> StanKopii:
    """Pobiera kopię z serwera i podmienia nią poprzednią, gdy jest zgodna i czytelna.

    Każdy błąd przed podmianą zostawia poprzednią kopię nietkniętą.
    """
    nip = nip_z_configu(u.config)
    u.katalog.mkdir(parents=True, exist_ok=True)
    zadanie = ZadanieZdalne(
        operacja=OPERACJA_KOPII,
        # Każde pobranie ma nowy id, bo serwer oddaje zapisany wynik starego id zamiast nowej kopii.
        id_polecenia=secrets.token_hex(16),
    )
    try:
        odpowiedz = wywolaj((u.ssh, u.host, *u.polecenie.split()), zadanie)
    except BladPoWyslaniu as blad:
        # Pobranie to odczyt i ponowienie bierze nowy identyfikator, więc rada o tym samym id by tu była błędna
        raise _nieudana("Serwer nie odpowiedział, połączenie zerwano.") from blad
    except BladZdalny as blad:
        raise _nieudana(str(blad)) from blad
    if odpowiedz.odmowa:
        opis = odpowiedz.odmowa[0]
        raise Odmowa(opis.kod, opis.komunikat, opis.co_dalej, opis.pole, opis.przepisy)
    if odpowiedz.stan != StanWykonania.WYKONANE.name.lower() or odpowiedz.plik is None:
        raise _nieudana("Serwer nie przysłał kopii.")
    plik = odpowiedz.plik
    # Serwer nazywa kopię NIP-em firmy, którą otworzył. Kopia innej firmy nie zastąpi tej.
    if plik.nazwa != f"eliczydlo-kopia-{nip}.sqlite":
        raise _nieudana("Serwer przysłał kopię innej firmy.")
    bajty = plik.tresc

    robocza = u.katalog / (NAZWA_KOPII + PRZYROSTEK_ROBOCZEGO)
    try:
        _zapisz_plik(robocza, bajty)
        _sprawdz_schemat(robocza)
        os.replace(robocza, u.katalog / NAZWA_KOPII)
    except BaseException:
        robocza.unlink(missing_ok=True)
        raise

    stan = StanKopii(
        plik=u.katalog / NAZWA_KOPII,
        pobrano=Zegar().teraz(),
        sha256=hashlib.sha256(bajty).hexdigest(),
        rozmiar=len(bajty),
    )
    # Plik i metadane zmieniają się osobno. Niezgodna para to brak kopii, nie zgadywanie.
    _zapisz_metadane(u.katalog, stan, nip)
    return stan


def ostatnia_kopia(katalog: Path, nip: str) -> StanKopii | None:
    """Ostatnia zapisana kopia firmy o tym NIP-ie albo `None`.

    Brak czytelnej pary plików, brak NIP-u w `kopia.json` i inny NIP to brak kopii.
    """
    plik = katalog / NAZWA_KOPII
    metadane = katalog / NAZWA_METADANYCH
    if not plik.is_file() or not metadane.is_file():
        return None
    try:
        dane: object = json.loads(metadane.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    # Kopia innej firmy, a także kopia zapisana bez NIP-u, nie jest kopią tej firmy.
    if not isinstance(dane, dict) or dane.get("nip") != nip:
        return None
    try:
        pobrano = datetime.fromisoformat(str(dane["pobrano"]))
        sha256 = str(dane["sha256"])
        rozmiar = int(dane["rozmiar"])
    except (KeyError, TypeError, ValueError):
        return None
    if _rozmiar_i_skrot(plik) != (rozmiar, sha256):
        return None
    return StanKopii(plik=plik, pobrano=pobrano, sha256=sha256, rozmiar=rozmiar)


def ostatnia_kopia_firmy(u: UstawieniaKopii) -> StanKopii | None:
    """Ostatnia kopia firmy z configu z ustawień okna. Config bez NIP-u nie ma kopii."""
    try:
        nip = nip_z_configu(u.config)
    except Odmowa:
        return None
    return ostatnia_kopia(u.katalog, nip)


def katalog_kopii(plik_okna: Path) -> Path:
    """Katalog kopii z `[okno.kopia]` w `okno.toml`. Bez tej sekcji nie ma skąd wziąć kopii, więc to odmowa."""
    try:
        with plik_okna.open("rb") as plik:
            dane: dict[str, object] = tomllib.load(plik)
    except FileNotFoundError:
        dane = {}
    except (OSError, tomllib.TOMLDecodeError) as blad:
        raise Odmowa(
            kod="strona.okno_nieczytelne",
            komunikat=f"Nie da się odczytać ustawień okna {plik_okna}: {blad}",
            co_dalej="Popraw albo usuń plik okno.toml.",
        ) from None
    okno = dane.get("okno")
    sekcja = okno.get("kopia") if isinstance(okno, dict) else None
    katalog = sekcja.get("katalog") if isinstance(sekcja, dict) else None
    if not isinstance(katalog, str) or not katalog:
        raise brak_kopii()
    return Path(katalog)


def brak_kopii() -> Odmowa:
    """Odmowa dla trybu KOPIA, gdy na tym komputerze nie ma kopii do odczytu."""
    return Odmowa(
        kod="strona.brak_kopii",
        komunikat="Na tym komputerze nie ma kopii tej firmy do odczytu.",
        co_dalej="Połącz program z serwerem i pobierz kopię, potem otwórz ją tylko do odczytu.",
    )


def plik_ostatniej_kopii(plik_okna: Path, config: Path) -> Path:
    """Plik ostatniej kopii firmy z tego komputera. W trybie KOPIA to jedyna baza, jaką strona czyta.

    Kopia innej firmy albo bez NIP-u to brak kopii, a nie baza z configu.
    """
    katalog = katalog_kopii(plik_okna)
    ostatnia = ostatnia_kopia(katalog, nip_z_configu(config))
    if ostatnia is None:
        raise brak_kopii()
    return ostatnia.plik



def nip_z_configu(config: Path) -> str:
    """NIP z `[firma]` configu firmy. Bez NIP-u kopia nie ma właściciela, więc to odmowa."""
    # Config nie jest polem formularza, więc odmowa idzie bez pola: komunikat ze statusem 409, a nie błąd pola 422.
    try:
        with config.open("rb") as plik:
            dane: dict[str, object] = tomllib.load(plik)
    except (OSError, tomllib.TOMLDecodeError):
        raise Odmowa(
            kod="strona.config_nieczytelny",
            komunikat=f"Plik {config} nie jest poprawnym config.toml.",
            co_dalej="Wskaż config.toml firmy, który da się odczytać.",
        ) from None
    firma = dane.get("firma")
    nip = firma.get("nip") if isinstance(firma, dict) else None
    if not isinstance(nip, str) or len(nip) != 10 or not nip.isdigit():
        raise Odmowa(
            kod="strona.config_bez_firmy",
            komunikat=f"W pliku {config} brakuje sekcji [firma] z dziesięciocyfrowym NIP-em.",
            co_dalej="Wskaż config.toml firmy, w którym [firma] ma NIP.",
        )
    return nip


def _sprawdz_schemat(plik: Path) -> None:
    """Odmawia kopii uszkodzonej albo z innego schematu. Plik otwiera tylko do odczytu."""
    sprawdz_kopie(plik)
    try:
        with closing(otworz(plik, tylko_odczyt=True)) as conn:
            oczekujace = oczekujace_migracje(conn)
    except Odmowa:
        # Migracja spoza tego programu: baza nowsza albo zmieniony plik migracji.
        raise _innego_schematu(
            "Zainstaluj na tym komputerze wersję programu, która zna tę kopię, "
            "potem pobierz kopię jeszcze raz."
        ) from None
    if oczekujace:
        raise _innego_schematu(
            "Na serwerze uruchom aktualizację ksiąg, potem pobierz kopię jeszcze raz."
        )


def _innego_schematu(co_dalej: str) -> Odmowa:
    return Odmowa(
        kod="strona.kopia_innego_schematu",
        komunikat="Kopia ma inny układ niż ta wersja programu. Poprzednia kopia została zachowana.",
        co_dalej=co_dalej,
    )


def _nieudana(powod: str) -> Odmowa:
    return Odmowa(
        kod="strona.kopia_nieudana",
        komunikat=f"Kopii nie udało się pobrać: {powod} Poprzednia kopia została zachowana.",
        co_dalej="Sprawdź połączenie z serwerem i spróbuj ponownie. Do odczytu można otworzyć ostatnią kopię.",
    )


def _zapisz_metadane(katalog: Path, stan: StanKopii, nip: str) -> None:
    dane = {
        "pobrano": stan.pobrano.isoformat(timespec="seconds"),
        "sha256": stan.sha256,
        "rozmiar": stan.rozmiar,
        "nip": nip,
    }
    robocza = katalog / (NAZWA_METADANYCH + PRZYROSTEK_ROBOCZEGO)
    _zapisz_plik(robocza, json.dumps(dane).encode("utf-8"))
    os.replace(robocza, katalog / NAZWA_METADANYCH)


def _zapisz_plik(sciezka: Path, bajty: bytes) -> None:
    # Fsync przed zmianą nazwy, żeby po awarii prądu nie został pusty plik pod nazwą kopii.
    with sciezka.open("wb") as cel:
        cel.write(bajty)
        cel.flush()
        os.fsync(cel.fileno())


def _rozmiar_i_skrot(plik: Path) -> tuple[int, str]:
    skrot = hashlib.sha256()
    rozmiar = 0
    with plik.open("rb") as zrodlo:
        for porcja in iter(lambda: zrodlo.read(_ROZMIAR_PORCJI), b""):
            skrot.update(porcja)
            rozmiar += len(porcja)
    return rozmiar, skrot.hexdigest()
