"""Pośrednik wyjścia sieciowego: składa `HTTPS_PROXY` z hasła w poświadczeniu systemd.

Hasła nie wolno wpisać do jednostki, bo `systemctl show` pokazuje środowisko. Proces składa więc
zmienną sam, przy starcie polecenia, a podprocesy (rclone) i klienci HTTP dziedziczą ją z procesu.
Bez hasła proces nie ma sieci i dowiedziałby się o tym dopiero przy pierwszej wysyłce, stąd odmowa.

Moduł nie importuje starego pakietu `klienci`: adres i nazwa poświadczenia są tu zapisane drugi raz,
bo nowy kod nie może sięgać po stary.
"""

from __future__ import annotations

from collections.abc import MutableMapping
from pathlib import Path
from urllib.parse import quote

from eliczydlo.sekrety import SYSTEMD_CREDENTIALS
from eliczydlo.silnik.odmowa import Odmowa

#: Lokalny most do proxy, ten sam adres, który wystawia przestrzeń sieciowa workera.
PROXY_HOST_PORT = "127.0.0.1:3129"
PROXY_UZYTKOWNIK = "eliczydlo"
#: Nazwa poświadczenia systemd z hasłem proxy (`LoadCredentialEncrypted`).
POSWIADCZENIE_PROXY = "proxy_haslo"


def ustaw_posrednika(zrodlo_sekretow: str, srodowisko: MutableMapping[str, str], *, wymagany: bool) -> str | None:
    """Ustawia `HTTPS_PROXY` w `srodowisko` z hasła w `$CREDENTIALS_DIRECTORY`.

    Zwraca adres proxy bez hasła albo `None`, gdy nie ma czego ustawiać. Źródło inne niż
    `systemd-credentials` nic nie zmienia, bo laptop trzyma hasła gdzie indziej i łączy się bez pośrednika.
    Brak pliku to odmowa tylko przy `wymagany`: lokalne polecenie sieci nie potrzebuje.
    Pusty plik to odmowa zawsze, bo proces z pustym hasłem wyglądałby na połączonego.
    """
    if zrodlo_sekretow != SYSTEMD_CREDENTIALS:
        return None
    katalog = srodowisko.get("CREDENTIALS_DIRECTORY", "")
    plik = Path(katalog) / POSWIADCZENIE_PROXY if katalog else None
    if plik is None or not plik.is_file():
        if wymagany:
            raise Odmowa(
                kod="operacje.posrednik_brak",
                komunikat="Serwer nie dostał hasła pośrednika.",
                co_dalej="Sprawdź poświadczenie proxy_haslo usługi.",
            )
        return None
    haslo = plik.read_bytes().decode("utf-8").rstrip("\r\n")
    if not haslo:
        raise Odmowa(
            kod="operacje.posrednik_pusty",
            komunikat="Hasło pośrednika jest puste.",
            co_dalej="Zapisz poświadczenie ponownie.",
        )
    # Kodowanie hasła chroni adres: znaki `/`, `@` i `:` w haśle nie mogą przesunąć hosta.
    srodowisko["HTTPS_PROXY"] = f"http://{PROXY_UZYTKOWNIK}:{quote(haslo, safe='')}@{PROXY_HOST_PORT}"
    return f"http://{PROXY_HOST_PORT}"
