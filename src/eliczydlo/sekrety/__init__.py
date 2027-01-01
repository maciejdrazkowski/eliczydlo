"""Sekrety podmiotu: hasła, plik `.p12` z certyfikatem KSeF i klucz GUS.

Jedyna droga odczytu to `odczytaj`, jedyna droga zapisu pliku `.p12` to `zapisz_plik`.
Źródło podaje wywołujący z `[sekrety] zrodlo`. Program nie wybiera źródła sam, bo domyślne
źródło na złej maszynie zgubiłoby certyfikat albo pokazało fałszywy brak sekretu.
Wartości sekretów nie trafiają do komunikatów odmów ani do logu.
"""

from __future__ import annotations

import os
from pathlib import Path

from eliczydlo.sekrety import dpapi, secret_service, systemd
from eliczydlo.silnik.odmowa import Odmowa

SECRET_SERVICE = "secret-service"
DPAPI = "dpapi"
SYSTEMD_CREDENTIALS = "systemd-credentials"
ZRODLA = (SECRET_SERVICE, DPAPI, SYSTEMD_CREDENTIALS)

#: Sekrety, które są plikami, a nie hasłami. Wartość to nazwa pliku w katalogu podmiotu.
PLIKI_SEKRETOW = {"klucz-gus": "klucz-gus.txt"}

#: Wpisy haseł DPAPI leżą w tym pliku w katalogu podmiotu.
SECRETS_TOML = "secrets.toml"


def odczytaj(zrodlo: str, katalog: Path, nip: str, nazwa: str) -> bytes:
    """Treść sekretu `nazwa` podmiotu `nip`. Hasło to bajty UTF-8, plik to jego zawartość bez zmian."""
    _sprawdz_zrodlo(zrodlo)
    _sprawdz_segment(nip)
    _sprawdz_segment(nazwa)
    plik = _nazwa_pliku(nazwa)
    if zrodlo == SYSTEMD_CREDENTIALS:
        # Poświadczenia systemd nazywa się `<NIP>.<nazwa>`, także dla plików, np. `<NIP>.klucz-gus.txt`.
        return systemd.odczytaj(nip, plik or nazwa, haslo=plik is None)
    if plik is not None:
        return _plik_podmiotu(katalog, nip, plik).read_bytes()
    if zrodlo == SECRET_SERVICE:
        return secret_service.odczytaj(nip, nazwa).encode("utf-8")
    return dpapi.odczytaj(_plik_podmiotu(katalog, nip, SECRETS_TOML), nazwa)


def zapisz_plik(zrodlo: str, katalog: Path, nip: str, nazwa: str, tresc: bytes) -> None:
    """Zapisuje plik `.p12` podmiotu. Źródło `systemd-credentials` jest tylko do odczytu."""
    _sprawdz_zrodlo(zrodlo)
    _sprawdz_segment(nip)
    _sprawdz_segment(nazwa)
    if zrodlo == SYSTEMD_CREDENTIALS:
        raise Odmowa(
            kod="sekrety.zapis_systemd",
            komunikat="Źródło systemd-credentials nie zapisuje plików. Katalog $CREDENTIALS_DIRECTORY uzupełnia systemd przy starcie jednostki.",
            co_dalej="Zapisz certyfikat na komputerze, na którym powstał, i zainstaluj go na serwerze przez systemd-creds.",
        )
    if not nazwa.endswith(".p12"):
        raise Odmowa(
            kod="sekrety.zapis_nie_p12",
            komunikat=f"Zapisać można tylko plik .p12, a podano {nazwa}.",
            co_dalej="Podaj nazwę pliku z rozszerzeniem .p12.",
        )
    _zapisz_atomowo(katalog / nip / nazwa, tresc)


def _sprawdz_zrodlo(zrodlo: str) -> None:
    if zrodlo not in ZRODLA:
        raise Odmowa(
            kod="sekrety.zrodlo_nieznane",
            komunikat=f"Nieznane źródło sekretów: {zrodlo!r}. Dozwolone: {', '.join(ZRODLA)}.",
            co_dalej="Ustaw [sekrety] zrodlo w config.toml na jedno z dozwolonych źródeł.",
        )


def _sprawdz_segment(segment: str) -> None:
    # NIP i nazwa trafiają do ścieżki, więc `..` albo separator wyprowadziłby odczyt poza katalog podmiotu.
    if segment in ("", ".", "..") or Path(segment).name != segment:
        raise Odmowa(
            kod="sekrety.zla_nazwa",
            komunikat=f"Nazwa {segment!r} nie jest jednym segmentem ścieżki.",
            co_dalej="Podaj nazwę bez ukośników i bez samych kropek.",
        )


def _nazwa_pliku(nazwa: str) -> str | None:
    """Nazwa pliku w katalogu podmiotu albo `None`, gdy sekret jest hasłem."""
    if nazwa in PLIKI_SEKRETOW:
        return PLIKI_SEKRETOW[nazwa]
    if nazwa.endswith(".p12"):
        return nazwa
    return None


def _plik_podmiotu(katalog: Path, nip: str, plik: str) -> Path:
    sciezka = katalog / nip / plik
    if sciezka.is_file():
        return sciezka
    if (katalog / plik).is_file():
        # Płaski plik nie ma jednoznacznego właściciela, więc nie wolno go czytać po cichu.
        raise Odmowa(
            kod="sekrety.uklad_plaski",
            komunikat=(
                f"Plik {katalog / plik} leży w starym, wspólnym katalogu sekretów. "
                f"Program czyta sekrety podmiotu NIP {nip} tylko z katalogu {katalog / nip}."
            ),
            co_dalej=f"Przenieś plik do {sciezka}. Sprawdź przy tym, czy należy do tego podmiotu.",
        )
    raise Odmowa(
        kod="sekrety.brak_wpisu",
        komunikat=f"Brak pliku {plik} w katalogu podmiotu NIP {nip}.",
        co_dalej=f"Umieść plik w {sciezka}.",
    )


def _zapisz_atomowo(sciezka: Path, tresc: bytes) -> None:
    # Plik roboczy powstaje z prawami 0600 od chwili utworzenia, a zmiana nazwy jest ostatnim krokiem:
    # przerwany zapis zostawia poprzedni plik nietknięty.
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    roboczy = sciezka.with_name(sciezka.name + ".tmp")
    roboczy.unlink(missing_ok=True)
    try:
        deskryptor = os.open(roboczy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(deskryptor, "wb") as plik:
            plik.write(tresc)
            plik.flush()
            os.fsync(plik.fileno())
        os.replace(roboczy, sciezka)
    except BaseException:
        roboczy.unlink(missing_ok=True)
        raise
