"""Klient dostępu zdalnego: jedno żądanie i jedna odpowiedź przez ssh.

Żądanie idzie na wejście zdalnego procesu jako linia JSON, za którą są bajty plików
w kolejności z pola `pliki`. Odpowiedź ma tę samą budowę: linia JSON w formacie `--json`
i bajty pliku wyniku. Wiersze na wyjściu błędów to dziennik ssh i serwera, nie protokół.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import subprocess
from dataclasses import dataclass
from typing import Final

from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.pliki import Plik

# Serwer z inną wersją odmawia, zamiast zgadywać, co znaczą pola.
WERSJA_ZDALNE: Final = 1
# Żądanie i odpowiedź są małe, bajty plików idą poza linią, więc limit dotyczy samej linii.
LIMIT_NAGLOWKA: Final = 1024 * 1024
# Bez tej opcji ssh nie kompresuje łącza, a kopia bazy jest duża.
OPCJA_KOMPRESJI: Final = "-C"
# Bez tych opcji zawieszone łącze albo pytanie ssh o hasło blokuje wywołanie bez końca. Tak jak w klienci/zdalny_klient.py.
OPCJE_SSH: Final = (
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=15",
    "-o",
    "ServerAliveInterval=15",
    "-o",
    "ServerAliveCountMax=3",
)
# Limit całego wywołania. Zapas ponad najdłuższą operację po stronie serwera, np. pobranie kopii bazy.
LIMIT_WYWOLANIA_S: Final = 900


class BladZdalny(Exception):
    """Odpowiedź nie doszła w całości albo nie zgadza się z protokołem. Wołający niczego na jej podstawie nie zapisuje."""


# Ten sam identyfikator wraca z zapisanym wynikiem, a nie wykonuje polecenia drugi raz. Powtarzaj z tymi samymi danymi.
_NIEPEWNY_STAN: Final = (
    "Nie wiadomo, czy serwer wykonał polecenie. Sprawdź stan firmy w programie albo ponów polecenie "
    "z tymi samymi danymi i TYM SAMYM identyfikatorem."
)
# ssh kończy się tym kodem przy własnych błędach, np. kluczu albo hoście. Wtedy serwer nie odpowiedział.
_KOD_SSH_BLAD: Final = 255


class BladPoWyslaniu(BladZdalny):
    """Polecenie wyszło do serwera, a odpowiedzi nie ma.

    Serwer może je wykonać, więc wołający nie może zakładać, że nic się nie zapisało.
    `przyczyna` to same fakty, a tekst wyjątku dodaje radę o stanie niepewnym.
    """

    def __init__(self, przyczyna: str) -> None:
        super().__init__(f"{przyczyna} {_NIEPEWNY_STAN}")
        self.przyczyna = przyczyna


@dataclass(frozen=True, slots=True)
class ZadanieZdalne:
    operacja: str
    id_polecenia: str
    # Tekst JSON z polami tekstowymi, taki sam jak w `--dane`. Operacja z wieloma dokumentami
    # przyjmuje listę obiektów, po jednym na dokument, a przepisz to liczba dokumentów
    dane: str = "{}"
    potwierdzam: str | None = None
    przepisz: str | None = None
    pliki: tuple[tuple[str, Plik], ...] = ()


@dataclass(frozen=True, slots=True)
class OdpowiedzDokumentu:
    """Wynik jednego dokumentu operacji z wieloma dokumentami. Serwer go pisze, klient czyta, kształt jest ten sam."""

    id_polecenia: str | None
    stan: str | None
    wynik: object
    odmowa: tuple[OpisOdmowy, ...]
    uwagi: tuple[str, ...]


def koduj_dokument(dokument: OdpowiedzDokumentu) -> dict[str, object]:
    # Słownik powstaje dopiero tu, przy kodowaniu JSON; czyta go `_czytaj_dokument`
    return {
        "id_polecenia": dokument.id_polecenia,
        "stan": dokument.stan,
        "wynik": _na_json(dokument.wynik),
        "odmowa": [_na_json(opis) for opis in dokument.odmowa],
        "uwagi": list(dokument.uwagi),
    }


def _na_json(obiekt: object) -> object:
    # Plik ma bajty, których JSON nie zapisze, więc jego treść idzie osobno, jak w odpowiedzi programu
    if obiekt is None or isinstance(obiekt, Plik):
        return None
    zakodowany: object = json.loads(do_json(obiekt))
    return zakodowany


@dataclass(frozen=True, slots=True)
class OdpowiedzZdalna:
    stan: str | None
    id_polecenia: str | None
    wynik: object
    odmowa: tuple[OpisOdmowy, ...]
    podglad: object
    skrot: str | None
    uwagi: tuple[str, ...]
    plik: Plik | None
    # Wynik każdego dokumentu operacji z wieloma dokumentami, w kolejności listy z żądania
    dokumenty: tuple[OdpowiedzDokumentu, ...] = ()


def z_kompresja(polecenie_ssh: tuple[str, ...]) -> tuple[str, ...]:
    """Wstawia `-C` po programie ssh, chyba że polecenie już je ma."""
    if not polecenie_ssh:
        raise ValueError("Pusty początek polecenia ssh to błąd programu.")
    if OPCJA_KOMPRESJI in polecenie_ssh:
        return polecenie_ssh
    return (polecenie_ssh[0], OPCJA_KOMPRESJI, *polecenie_ssh[1:])


def argv_ssh(polecenie_ssh: tuple[str, ...]) -> tuple[str, ...]:
    """Pełny argv ssh: opcje połączenia i kompresja po programie ssh, reszta polecenia bez zmian."""
    bazowy = z_kompresja(polecenie_ssh)
    return (bazowy[0], *OPCJE_SSH, *bazowy[1:])


def wywolaj(polecenie_ssh: tuple[str, ...], zadanie: ZadanieZdalne) -> OdpowiedzZdalna:
    argv = argv_ssh(polecenie_ssh)
    try:
        proces = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as blad:
        raise BladZdalny(f"Nie można uruchomić {argv[0]}: {blad}. Nic nie zostało wysłane.") from blad
    try:
        wyjscie, bledy = proces.communicate(koduj_zadanie(zadanie), timeout=LIMIT_WYWOLANIA_S)
    except subprocess.TimeoutExpired as blad:
        # Proces nie może wisieć dalej, bo nic nie przeczyta jego wyjścia. Ubijamy go i zbieramy wyjście.
        with contextlib.suppress(OSError):
            proces.kill()
        proces.communicate()
        raise BladPoWyslaniu(
            f"Serwer nie odpowiedział w ciągu {LIMIT_WYWOLANIA_S} s po wysłaniu polecenia, połączenie zerwano."
        ) from blad
    # ssh kończy się tym kodem przy własnych błędach. Bez odpowiedzi serwera wyjście błędów mówi, co powiedział ssh.
    if not wyjscie and proces.returncode == _KOD_SSH_BLAD:
        raise BladZdalny(f"ssh zakończył się kodem {_KOD_SSH_BLAD} bez odpowiedzi serwera.{_ogon_bledow(bledy)}")
    return _czytaj_odpowiedz(wyjscie, bledy)


def koduj_zadanie(zadanie: ZadanieZdalne) -> bytes:
    naglowek: dict[str, object] = {
        "wersja": WERSJA_ZDALNE,
        "operacja": zadanie.operacja,
        "id_polecenia": zadanie.id_polecenia,
        "dane": zadanie.dane,
        "potwierdzam": zadanie.potwierdzam,
        "przepisz": zadanie.przepisz,
        "pliki": [_opis_pliku(pole, plik) for pole, plik in zadanie.pliki],
    }
    linia = json.dumps(naglowek, ensure_ascii=False).encode("utf-8") + b"\n"
    return linia + b"".join(plik.tresc for _, plik in zadanie.pliki)


def _opis_pliku(pole: str, plik: Plik) -> dict[str, object]:
    return {
        "pole": pole,
        "nazwa": plik.nazwa,
        "typ_mime": plik.typ_mime,
        "bajty": len(plik.tresc),
        "sha256": hashlib.sha256(plik.tresc).hexdigest(),
    }


def _czytaj_odpowiedz(wyjscie: bytes, bledy: bytes) -> OdpowiedzZdalna:
    bufor = io.BytesIO(wyjscie)
    linia = bufor.readline(LIMIT_NAGLOWKA + 1)
    if not linia.endswith(b"\n"):
        raise BladPoWyslaniu(f"Brak odpowiedzi serwera po wysłaniu polecenia.{_ogon_bledow(bledy)}")
    koperta = _slownik(_wczytaj_json(linia))
    pliki = _lista(koperta, "pliki")
    plik: Plik | None = None
    if pliki:
        if len(pliki) != 1:
            raise BladZdalny("Odpowiedź ma więcej niż jeden plik.")
        plik = _czytaj_plik(bufor, _slownik(pliki[0]))
    if bufor.read(1):
        raise BladZdalny("Za odpowiedzią są nadmiarowe bajty.")
    return OdpowiedzZdalna(
        stan=_napis(koperta, "stan"),
        id_polecenia=_napis(koperta, "id_polecenia"),
        wynik=koperta.get("wynik"),
        odmowa=_odmowy(_lista(koperta, "odmowa")),
        podglad=koperta.get("podglad"),
        skrot=_napis(koperta, "skrot"),
        uwagi=tuple(_tekst(uwaga) for uwaga in _lista(koperta, "uwagi")),
        plik=plik,
        dokumenty=tuple(_czytaj_dokument(_slownik(dokument)) for dokument in _lista(koperta, "dokumenty")),
    )


def _czytaj_dokument(koperta: dict[str, object]) -> OdpowiedzDokumentu:
    return OdpowiedzDokumentu(
        id_polecenia=_napis(koperta, "id_polecenia"),
        stan=_napis(koperta, "stan"),
        wynik=koperta.get("wynik"),
        odmowa=_odmowy(_lista(koperta, "odmowa")),
        uwagi=tuple(_tekst(uwaga) for uwaga in _lista(koperta, "uwagi")),
    )


def _odmowy(wartosci: list[object]) -> tuple[OpisOdmowy, ...]:
    try:
        return tuple(z_json(OpisOdmowy, json.dumps(wartosc, ensure_ascii=False)) for wartosc in wartosci)
    except (TypeError, ValueError) as blad:
        raise BladZdalny(f"Odmowa w odpowiedzi nie ma kształtu protokołu: {blad}.") from blad


def _czytaj_plik(bufor: io.BytesIO, opis: dict[str, object]) -> Plik:
    bajty = _liczba(opis, "bajty")
    tresc = bufor.read(bajty)
    nazwa = _napis_wymagany(opis, "nazwa")
    if len(tresc) != bajty:
        raise BladZdalny(f"Odpowiedź przerwana w połowie pliku „{nazwa}”.")
    if hashlib.sha256(tresc).hexdigest() != _napis_wymagany(opis, "sha256"):
        raise BladZdalny(f"Plik „{nazwa}” ma inny skrót sha256 niż podano w odpowiedzi.")
    return Plik(nazwa=nazwa, typ_mime=_napis_wymagany(opis, "typ_mime"), tresc=tresc)


def _ogon_bledow(bledy: bytes) -> str:
    ostatnie = bledy.decode("utf-8", errors="replace").strip().splitlines()[-3:]
    return "" if not ostatnie else " Wyjście błędów: " + " | ".join(ostatnie)


def _wczytaj_json(linia: bytes) -> object:
    try:
        wartosc: object = json.loads(linia)
    except json.JSONDecodeError as blad:
        raise BladZdalny(f"Odpowiedź nie jest JSON-em: {blad.msg}.") from blad
    return wartosc


def _slownik(wartosc: object) -> dict[str, object]:
    if not isinstance(wartosc, dict):
        raise BladZdalny("Odpowiedź nie jest obiektem JSON.")
    return {str(klucz): pole for klucz, pole in wartosc.items()}


def _lista(koperta: dict[str, object], klucz: str) -> list[object]:
    wartosc = koperta.get(klucz, [])
    if not isinstance(wartosc, list):
        raise BladZdalny(f"Pole {klucz} odpowiedzi nie jest listą.")
    return list(wartosc)


def _napis(koperta: dict[str, object], klucz: str) -> str | None:
    wartosc = koperta.get(klucz)
    if wartosc is None or isinstance(wartosc, str):
        return wartosc
    raise BladZdalny(f"Pole {klucz} odpowiedzi nie jest napisem.")


def _napis_wymagany(opis: dict[str, object], klucz: str) -> str:
    wartosc = opis.get(klucz)
    if not isinstance(wartosc, str):
        raise BladZdalny(f"Opis pliku nie ma napisu {klucz}.")
    return wartosc


def _liczba(opis: dict[str, object], klucz: str) -> int:
    wartosc = opis.get(klucz)
    if not isinstance(wartosc, int) or isinstance(wartosc, bool) or wartosc < 0:
        raise BladZdalny(f"Opis pliku nie ma liczby {klucz}.")
    return wartosc


def _tekst(wartosc: object) -> str:
    if not isinstance(wartosc, str):
        raise BladZdalny("Uwaga odpowiedzi nie jest napisem.")
    return wartosc
