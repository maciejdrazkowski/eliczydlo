"""Sesja bazy poza Qt.

Wcześniej otwarcie bazy żyło w dwóch kopiach: w wątku okna
(`gui/watek_bazy.py`) i w wierszu poleceń (`__main__._otworz_baze`).
Strona i proces kolejki byłyby trzecią i czwartą, każda z własną
kolejnością sprawdzeń. Tu jest jedna, wspólna dla wszystkich klientów:

1. `[tryb] przeniesiono_na` — baza pracuje na serwerze, laptop odmawia
zanim cokolwiek dotknie pliku;
2. `[baza] migracja_przy_starcie` — WYMAGANY klucz (reguła 5: brak to
   odmowa, nie wartość domyślna). `true` to dzisiejsze zachowanie okna i
   CLI na laptopie. `false` (serwer) znaczy: nie zakładaj bazy i nie
   migruj; brak pliku albo migracje oczekujące kończą się odmową, a
   migruje wyłącznie `eliczydlo serwis migruj`
   (`tryb_migracji="migruj"`);
3. `db.zapewnij_baze_nie_zniknela` — PRZED `db.polacz`, bo
   `sqlite3.connect` tworzy plik przy samym otwarciu;
4. `db.polacz` → `db.migruj` (albo sprawdzenie, że nie ma czego);
5. `db.zapewnij_baze_nie_wyprzedzila_programu` — PO migracji;
6. `uslugi.podmiot.zapewnij_podmiot` — cudza baza to odmowa, zanim
   ktokolwiek zobaczy nieswoje księgi.

Przy każdej awarii po `db.polacz` połączenie jest zamykane tutaj: na
Windows otwarty uchwyt blokuje plik, a ekran awaryjny okna proponuje
właśnie podmianę pliku bazy."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja, KonfiguracjaError
from eliczydlo.core.kontekst import Kontekst, ZrodloPolecenia
from eliczydlo.core.sekrety import ZRODLO_SYSTEMD
from eliczydlo.uslugi import podmiot as uslugi_podmiot

#: `wedlug_configu` — o migracji decyduje `[baza] migracja_przy_starcie`
#: (każdy zwykły klient). `migruj` — migruj niezależnie od klucza; wolno
#: tego użyć wyłącznie podpoleceniu `serwis migruj`, które robi zrzut bazy
#: przed migracją.
TrybMigracji = Literal["wedlug_configu", "migruj"]

# Adres lokalnego proxy workera.
PROXY_HOST_PORT = "127.0.0.1:3129"
PROXY_UZYTKOWNIK = "eliczydlo"
#: Nazwa poświadczenia systemd z hasłem proxy (`LoadCredentialEncrypted`).
POSWIADCZENIE_PROXY = "proxy_haslo"


class KonfiguracjaSesjiError(KonfiguracjaError):
    """Brak albo zła wartość klucza, bez którego klient nie otworzy bazy
    (`[baza] migracja_przy_starcie`, `[tryb] przeniesiono_na`) albo nie
    zbuduje proxy. Osobna klasa, żeby `__main__.main` zamieniała na
    komunikat dokładnie te odmowy, a nie każdą `KonfiguracjaError`."""


class BazaPrzeniesionaError(RuntimeError):
    """`[tryb] przeniesiono_na` jest ustawione: księga pracuje na serwerze,
    a ta kopia programu nie ma prawa jej otworzyć."""


class BazaNieprzygotowanaError(RuntimeError):
    """`[baza] migracja_przy_starcie = false`, a bazy nie ma albo czeka na
    migracje. Klient bez prawa migracji odmawia zamiast ją wykonać."""


def migracja_przy_starcie(cfg: Konfiguracja) -> bool:
    """Wartość wymaganego klucza `[baza] migracja_przy_starcie`.

    Brak klucza i wartość inna niż `true`/`false` to odmowa: od tej
    decyzji zależy, czy otwarcie bazy może zmienić jej schemat, więc
    program jej nie zgaduje."""
    sekcja = cfg.dane_surowe.get("baza", {})
    if not isinstance(sekcja, dict) or "migracja_przy_starcie" not in sekcja:
        raise KonfiguracjaSesjiError(
            "config.toml nie ma klucza [baza] migracja_przy_starcie. Program "
            "nie zgaduje, czy wolno mu migrować bazę przy otwarciu.\n"
            "CO ZROBIĆ: dopisz do config.toml\n"
            "  [baza]\n"
            "  migracja_przy_starcie = true   # laptop: okno i CLI migrują same\n"
            "albo `false` na serwerze (migruje tylko `eliczydlo serwis migruj`)."
        )
    wartosc = sekcja["migracja_przy_starcie"]
    if not isinstance(wartosc, bool):
        raise KonfiguracjaSesjiError(
            f"config.toml [baza] migracja_przy_starcie = {wartosc!r} — dozwolone "
            "są tylko `true` albo `false` (bez cudzysłowu)."
        )
    return wartosc


def przeniesiono_na(cfg: Konfiguracja) -> str | None:
    """Adres z `[tryb] przeniesiono_na` albo `None`, gdy klucza nie ma.

    Klucz obecny, ale pusty albo nie-napisowy, jest odmową: pusty adres
    nie mówi ani „baza jest tutaj", ani „baza jest tam"."""
    sekcja = cfg.dane_surowe.get("tryb", {})
    if not isinstance(sekcja, dict) or "przeniesiono_na" not in sekcja:
        return None
    adres = sekcja["przeniesiono_na"]
    if not isinstance(adres, str) or not adres.strip():
        raise KonfiguracjaSesjiError(
            f"config.toml [tryb] przeniesiono_na = {adres!r} — oczekiwany adres "
            "serwera, na którym pracuje baza (np. \"https://eliczydlo.kowalski.example\"). "
            "Jeśli baza pracuje na tym komputerze, usuń ten klucz."
        )
    return adres.strip()


def otworz_baze(
    cfg: Konfiguracja,
    *,
    zrodlo: ZrodloPolecenia,
    tryb_migracji: TrybMigracji,
    sciezka_bazy: Path | None = None,
    check_same_thread: bool = True,
) -> sqlite3.Connection:
    """Otwiera bazę podmiotu w jednej kolejności dla każdego klienta
    (patrz nagłówek modułu). Zwraca połączenie; wywołujący je zamyka.

    `sciezka_bazy` — gdy wywołujący trzyma bazę gdzie indziej niż
    `[sciezki] baza_danych` (okno dostaje ścieżkę osobno, testy wskazują
    plik pod `tmp_path`). `check_same_thread=False` przekazuje wątek okna,
    który jest wyłącznym właścicielem połączenia."""
    adres = przeniesiono_na(cfg)
    if adres is not None:
        raise BazaPrzeniesionaError(
            f"Baza pracuje na serwerze {adres}. Ta kopia programu ({zrodlo}) "
            "jej nie otwiera, żeby nie powstały dwie rozjeżdżające się księgi.\n"
            f"CO ZROBIĆ: pracuj przez {adres}."
        )

    migruj_teraz = migracja_przy_starcie(cfg) or tryb_migracji == "migruj"
    sciezka = sciezka_bazy if sciezka_bazy is not None else cfg.sciezka("baza_danych")

    if not migruj_teraz and not sciezka.is_file():
        # Bez `db.polacz`: tam `mkdir` katalogu i `sqlite3.connect`
        # założyłyby pustą bazę, której ten klient nie ma prawa zakładać.
        raise BazaNieprzygotowanaError(
            f"Pliku bazy nie ma: {sciezka}. Przy [baza] migracja_przy_starcie "
            f"= false klient {zrodlo!r} nie zakłada nowej bazy.\n"
            "CO ZROBIĆ: sprawdź ścieżkę [sciezki] baza_danych albo przenieś bazę "
            "na miejsce; nową bazę zakłada `eliczydlo serwis migruj`."
        )

    db.zapewnij_baze_nie_zniknela(cfg, sciezka)
    conn = db.polacz(sciezka, check_same_thread=check_same_thread)
    try:
        if migruj_teraz:
            db.migruj(conn)
        else:
            oczekujace = db.oczekujace_migracje(conn)
            if oczekujace:
                raise BazaNieprzygotowanaError(
                    f"Baza {sciezka} czeka na {len(oczekujace)} migracji "
                    f"({', '.join(oczekujace)}). Przy [baza] migracja_przy_starcie "
                    f"= false klient {zrodlo!r} jej nie migruje.\n"
                    "CO ZROBIĆ: `eliczydlo serwis migruj` (robi zrzut przed migracją)."
                )
        db.zapewnij_baze_nie_wyprzedzila_programu(conn)
        uslugi_podmiot.zapewnij_podmiot(cfg, conn)
    except BaseException:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 — nie przykrywaj przyczyny
            pass
        raise
    return conn


def migruj_z_zrzutem(
    cfg: Konfiguracja, *, zrodlo: ZrodloPolecenia
) -> tuple[sqlite3.Connection, list[str], Path | None]:
    """Jedyna droga migracji bazy tam, gdzie `[baza] migracja_przy_starcie
    = false` (serwer): `eliczydlo serwis migruj`.

    Kolejność: odmowa przy `[tryb] przeniesiono_na` → lista migracji
    oczekujących (połączenie TYLKO DO ODCZYTU, samo pytanie nie zmienia
    bazy) → zrzut `VACUUM INTO`, gdy jest co migrować → `otworz_baze`
    z `tryb_migracji="migruj"` (te same straże / i podmiotu).
    Brak pliku bazy = zakładanie nowej: oczekujące są wszystkie, zrzutu
    nie ma z czego zrobić, a straż sama odmówi, gdy obok leżą
    ślady pracy (baza zniknęła, a nie jest nowa).

    Zwraca (połączenie, zastosowane migracje, ścieżka zrzutu albo None);
    wywołujący zamyka połączenie."""
    from eliczydlo.core import backup

    adres = przeniesiono_na(cfg)
    if adres is not None:
        raise BazaPrzeniesionaError(
            f"Baza pracuje na serwerze {adres}. Migrację robi się tam.\n"
            f"CO ZROBIĆ: `eliczydlo serwis migruj` na {adres}."
        )
    sciezka = cfg.sciezka("baza_danych")
    zrzut: Path | None = None
    if sciezka.is_file():
        tylko_odczyt = sqlite3.connect(f"{sciezka.as_uri()}?mode=ro", uri=True)
        try:
            oczekujace = db.oczekujace_migracje(tylko_odczyt)
        finally:
            tylko_odczyt.close()
        if oczekujace:
            zrzut = backup.zrob_snapshot(cfg)
    else:
        oczekujace = [p.stem for p in db.dostepne_migracje()]
    conn = otworz_baze(cfg, zrodlo=zrodlo, tryb_migracji="migruj")
    return conn, oczekujace, zrzut


def nowy_kontekst(
    entity_id: str, *, zrodlo: ZrodloPolecenia, powod: str = ""
) -> Kontekst:
    """Koperta JEDNEGO polecenia użytkownika: świeży `command_id`,
    podmiot i źródło. `entity_id` podaje klient, bo tylko on wie, w czyim
    imieniu działa (okno: nagłówek, strona: sesja, CLI: `config.toml`)."""
    return Kontekst.nowy(entity_id=entity_id, source=zrodlo, reason=powod)


def ustaw_proxy_z_poswiadczen() -> str:
    """Składa `HTTPS_PROXY` z hasła w poświadczeniu systemd i ustawia je w
    `os.environ` procesu. Zwraca adres proxy BEZ hasła.

    Hasło nie może stać w unicie (`systemctl show` pokazuje środowisko),
    więc worker i wrapper CLI składają zmienną przy starcie. Ustawiona w
    `os.environ` przechodzi do każdego `httpx.Client` w procesie i do
    podprocesu `rclone`. Brak `$CREDENTIALS_DIRECTORY`, brak pliku albo
    puste hasło to odmowa (reguła 5): proces bez proxy nie ma sieci i
    dowiedziałby się o tym dopiero przy pierwszej wysyłce."""
    katalog = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if not katalog:
        raise KonfiguracjaSesjiError(
            "Brak zmiennej CREDENTIALS_DIRECTORY — proces nie dostał poświadczeń "
            f"systemd, więc nie zna hasła proxy ({POSWIADCZENIE_PROXY}).\n"
            "CO ZROBIĆ: uruchom przez unit z `LoadCredentialEncrypted="
            f"{POSWIADCZENIE_PROXY}:...` albo przez wrapper `eliczydlo`."
        )
    plik = Path(katalog) / POSWIADCZENIE_PROXY
    if not plik.is_file():
        raise KonfiguracjaSesjiError(
            f"Brak poświadczenia {plik}. Unit musi ładować "
            f"`{POSWIADCZENIE_PROXY}` (LoadCredentialEncrypted)."
        )
    haslo = plik.read_bytes().decode("utf-8").rstrip("\r\n")
    if not haslo:
        raise KonfiguracjaSesjiError(f"Poświadczenie {plik} jest puste.")
    os.environ["HTTPS_PROXY"] = (
        f"http://{PROXY_UZYTKOWNIK}:{quote(haslo, safe='')}@{PROXY_HOST_PORT}"
    )
    return f"http://{PROXY_HOST_PORT}"


def ustaw_proxy_jesli_jest_poswiadczenie(cfg: Konfiguracja) -> str | None:
    """Wariant `ustaw_proxy_z_poswiadczen` dla wiersza poleceń:
    timery `eliczydlo-ksef-pull-<NIP>` / `eliczydlo-backup-<NIP>` i wrapper
    `/usr/local/bin/eliczydlo` mają w unicie `IPAddressDeny=any`, więc bez
    `HTTPS_PROXY` nie dojdą do KSeF ani do Drive. Zwraca adres proxy bez
    hasła albo `None`, gdy nie ma czego ustawiać:

    - `[sekrety] zrodlo` inne niż `systemd-credentials` (laptop z DPAPI,
      także config bez tego klucza — odmowę zgłasza dopiero polecenie,
      które sekretów potrzebuje, `core.sekrety.zrodlo_sekretow`);
    - proces bez `$CREDENTIALS_DIRECTORY/proxy_haslo` — polecenie lokalne
      (np. `serwis migruj`) sieci nie potrzebuje, a sieciowe skończy się
      błędem połączenia, jak dziś.

    Plik jest, ale pusty: odmowa z `ustaw_proxy_z_poswiadczen` (reguła 5)."""
    sekcja = cfg.dane_surowe.get("sekrety")
    zrodlo = sekcja.get("zrodlo") if isinstance(sekcja, dict) else None
    if zrodlo != ZRODLO_SYSTEMD:
        return None
    katalog = os.environ.get("CREDENTIALS_DIRECTORY", "")
    if not katalog or not (Path(katalog) / POSWIADCZENIE_PROXY).is_file():
        return None
    return ustaw_proxy_z_poswiadczen()
