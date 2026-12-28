"""Backup: zrzuty bazy bezpieczne do wysłania do chmury, przez rclone.

Projekt — trzy zasady:

1. Żywy `dane/eliczydlo.db` NIGDY nie jest synchronizowany bezpośrednio
   przez klienta chmury. Do celu idą wyłącznie zrzuty zrobione
   `VACUUM INTO` (bezpieczne przy otwartej bazie, SQLite ≥3.27) plus
   eksporty tekstowe z `dane/eksport/` i załączniki z `dane/zalaczniki/`.
2. Zrzut jest szyfrowany po stronie klienta PRZED wysłaniem — transport
   to rclone, szyfrowanie to remote rclone typu `crypt` nałożony na cel
   docelowy. Ten program NIE zakłada tego remote'u i NIE zna hasła
   crypt — użytkownik zakłada go raz, ręcznie, komendą `rclone config`
   opisaną w `src/eliczydlo/core/README.md`. Dopóki remote crypt z
   `[backup].rclone_remote_crypt` nie istnieje, `wyslij_do_celow`
   odmawia wysyłki z czytelnym komunikatem — nigdy nie wysyła
   niezaszyfrowanych danych finansowych do chmury po cichu.
3. Cele są listą w konfiguracji (`[[backup.cele]]`) — dodanie drugiego
   celu to zmiana config.toml, nie tego modułu.

Po każdej wysyłce wynik jest weryfikowany `rclone cryptcheck` — niezgodność
(albo błąd samego rclone) to `BackupError`, nie cichy sukces.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from eliczydlo.bledy import BackupError
from eliczydlo.core import db as core_db
from eliczydlo.core.config import Konfiguracja

# Wywołania rclone bijące w sieć (listremotes, copy, check) — hojny,
# ale skończony timeout, żeby awaria sieci/Drive nie zawiesiła programu.
_RCLONE_TIMEOUT_S = 300
#: Limit `copy` i `cryptcheck` całych katalogów: rosną latami, więc krótki limit przerywa działającą kopię.
_RCLONE_TIMEOUT_TRANSFERU_S = 3 * 3600

#: Kod wyjścia rclone „Temporary error (one that more retries might fix)"
#: — dokumentacja rclone, sekcja „Exit Code". To jedyny kod, który rclone
#: rezerwuje dla awarii PRZEJŚCIOWEJ (sieć, chwilowo niedostępny zdalny
#: nośnik, wyczerpane ponowienia), w odróżnieniu od 1 (błąd składni), 3/4
#: (nie ma katalogu/pliku) i 7 (błąd krytyczny), które opisują trwały błąd
#: po naszej stronie i mają zostać zwykłym `BackupError`.
_RCLONE_KOD_BLAD_PRZEJSCIOWY = 5


@dataclass(frozen=True)
class CelBackupu:
    nazwa: str
    typ: str
    sciezka: str
    szyfrowanie_wymagane: bool
    aktywny: bool


def cele_backupu(cfg: Konfiguracja) -> list[CelBackupu]:
    wpisy = cfg.dane_surowe.get("backup", {}).get("cele", [])
    return [
        CelBackupu(
            nazwa=w["nazwa"],
            typ=w["typ"],
            sciezka=w["sciezka"],
            szyfrowanie_wymagane=w["szyfrowanie_wymagane"],
            aktywny=w["aktywny"],
        )
        for w in wpisy
    ]


def katalog_zrzutow_lokalny(cfg: Konfiguracja) -> str:
    """`[backup].zrzuty_katalog_lokalny` — jedyne miejsce, które go czyta;
    `zrob_snapshot` (niżej) i `uslugi.backup.lista_zrzutow` wołają WYŁĄCZNIE
    to, żeby komunikat błędu nie rozjechał się między dwoma modułami. Rzuca
    `BackupError` zamiast pozwolić na goły `KeyError`, gdy
    sekcja `[backup]` (albo sam ten klucz w niej) nie istnieje — stan
    świeżej instalacji, ZANIM ktokolwiek skonfigurował lokalizację zrzutów
    (patrz docstring `BackupError` — dlaczego to NIE dostaje
    wartości domyślnej)."""
    sekcja = cfg.dane_surowe.get("backup")
    if not isinstance(sekcja, dict) or "zrzuty_katalog_lokalny" not in sekcja:
        raise BackupError(
            'Brak sekcji [backup] (albo klucza "zrzuty_katalog_lokalny" w '
            "niej) w config.toml. Dopisz przed pierwszą kopią zapasową, "
            "np.:\n\n[backup]\nzrzuty_katalog_lokalny = \"dane/backup\"\n\n"
            "Program NIE zgaduje tej ścieżki — kopia zapisana w miejscu, "
            "którego nikt nie wskazał, wyglądałaby na działający backup, "
            "a naprawdę nim nie jest.", kod="backup.konfiguracja"
        )
    wartosc: str = sekcja["zrzuty_katalog_lokalny"]
    return wartosc


#: Segment podmiotu w nazwie zrzutu: `eliczydlo-{NIP}-{znacznik}.db`.
#: Znacznik czasu to `%Y%m%dT%H%M%SZ`, czyli osiem cyfr i litera `T` —
#: nie da się go pomylić z dziesięciocyfrowym NIP-em przed myślnikiem,
#: więc stara nazwa `eliczydlo-{znacznik}.db` rozpoznaje się jako
#: „bez segmentu", a nie jako cudza.
_ZRZUT_Z_PODMIOTEM = re.compile(r"^eliczydlo-(\d{10})-")


def zrzut_nalezy_do(nazwa_pliku: str, nip: str) -> bool:
    """Czy zrzut o tej nazwie wolno pokazać podmiotowi `nip`.

    Zrzut BEZ segmentu podmiotu (stara nazwa, sprzed) należy do
    tego podmiotu — kopie leżące już w `dane/backup/` właściciela nie
    mogą zniknąć z listy przez zmianę konwencji nazw. Zrzut z segmentem
    CUDZYM nie należy: to jedyny przypadek, w którym odpowiedź brzmi
    „nie"."""
    trafienie = _ZRZUT_Z_PODMIOTEM.match(nazwa_pliku)
    return trafienie is None or trafienie.group(1) == nip


def segment_podmiotu(cfg: Konfiguracja) -> str:
    """NIP podmiotu — segment nazwy zrzutu i ścieżki zdalnej.

    Katalog zrzutów LOKALNYCH jest względny wobec `config.toml`, więc już
    dziś rozdziela podmioty. Cel w chmurze nie: `[[backup.cele]] sciezka`
    kopiuje się razem z resztą pliku, a `{root}/db` nie ma segmentu
    podmiotu i nazwa zrzutu to sam czas UTC. Dwa podmioty wskazujące ten
    sam remote crypt mieszały tam swoje zrzuty i eksporty,
    nierozróżnialne po nazwie — a `rclone cryptcheck` pokazywał drugiemu
    niezgodność, której nie spowodował.

    Brak NIP-u to odmowa z instrukcją, nie zrzut bez segmentu: kopia,
    o której nie wiadomo, czyjej księgi dotyczy, jest gorsza niż jej brak
    — daje spokój bez pokrycia (ten sam powód, dla którego katalog
    zrzutów nie ma wartości domyślnej, patrz `BackupError`)."""
    try:
        return cfg.firma_nip
    except KeyError as blad:
        raise BackupError(
            "config.toml [firma] nip nie jest ustawiony — backup nie ma czym "
            "oznaczyć kopii. Bez segmentu podmiotu dwa podmioty wskazujące ten "
            "sam cel w chmurze nadpisują sobie zrzuty, a nazwa pliku nie mówi, "
            "czyjej księgi dotyczy. Uzupełnij NIP przed pierwszą kopią zapasową.", kod="backup.konfiguracja"
        ) from blad


#: Plik roboczy starszy niż ta granica nie może należeć do zrzutu w toku: zrzut kończy się w minutach.
_WIEK_OSIEROCONEGO_ROBOCZEGO_S = 24 * 60 * 60


def _usun_osierocone_robocze(katalog_zrzutow: Path, nip: str) -> None:
    """Zabity proces nie wykona `except` z `zrob_snapshot`, więc jego plik roboczy (pełna kopia ksiąg) zostaje
    na dysku. Sprzątanie przy kolejnym zrzucie, po progu wieku, nie rusza zrzutu, który właśnie trwa."""
    granica = time.time() - _WIEK_OSIEROCONEGO_ROBOCZEGO_S
    for plik in katalog_zrzutow.glob(f".eliczydlo-{nip}-*.tmp"):
        try:
            wiek_ok = plik.stat().st_mtime < granica
        except FileNotFoundError:
            # Równoległy zrzut właśnie zamienił lub usunął ten plik: nie jest już osierocony, więc go pomijamy.
            continue
        if wiek_ok:
            plik.unlink(missing_ok=True)


def zrob_snapshot(cfg: Konfiguracja, sciezka_bazy: Path | None = None) -> Path:
    """Robi bezpieczny zrzut bazy `VACUUM INTO` — działa nawet przy
    otwartym połączeniu, nie blokuje programu. Zwraca ścieżkę zrzutu.

    Zrzut ląduje w katalogu lokalnym z config.toml (`dane/backup/`,
    poza gitem i — świadomie — poza katalogiem synchronizowanym przez
    klienta chmury), NIGDY bezpośrednio w katalogu celu backupu.

    `katalog_zrzutow_lokalny(cfg)` woła się PIERWSZA instrukcją funkcji,
    PRZED `cfg.sciezka("baza_danych")` i przed jakimkolwiek dotknięciem
    dysku (`mkdir`) czy bazy (`sqlite3.connect`) — odmowa musi paść zanim
    cokolwiek spróbuje się zapisać, nie w trakcie."""
    podkatalog = katalog_zrzutow_lokalny(cfg)
    zrodlo = sciezka_bazy or cfg.sciezka("baza_danych")
    katalog_zrzutow = cfg.katalog_glowny / podkatalog
    katalog_zrzutow.mkdir(parents=True, exist_ok=True)

    nip = segment_podmiotu(cfg)
    _usun_osierocone_robocze(katalog_zrzutow, nip)
    znacznik = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cel = katalog_zrzutow / f"eliczydlo-{nip}-{znacznik}.db"
    # Znacznik ma rozdzielczość sekundy, a `VACUUM INTO` ODMAWIA zapisu do
    # istniejącego pliku. Dwa zrzuty w tej samej sekundzie to nie teoria:
    # dokładnie tak wychodzi `backup zrzut` wywołany tuż przed `backup
    # sprawdz`. Zmierzone — pierwsza wersja tej ścieżki wywracała się na
    # `output file already exists`.
    numer = 2
    while cel.exists():
        cel = katalog_zrzutow / f"eliczydlo-{nip}-{znacznik}-{numer}.db"
        numer += 1

    # Zrzut powstaje pod nazwą roboczą spoza wzorca `eliczydlo-*.db` i dopiero po pełnym
    # zapisie dostaje nazwę właściwą. Przerwany VACUUM (brak miejsca, zabicie procesu) zostawia
    # więc tylko plik roboczy, który sprząta poniższy `except`. Nazwa roboczego jest losowa, bo dwa
    # zrzuty w tej samej sekundzie dzieliłyby ją i jeden kasowałby plik drugiego w trakcie zapisu.
    roboczy = katalog_zrzutow / f".{cel.name}.{uuid.uuid4().hex}.tmp"
    try:
        try:
            conn = sqlite3.connect(zrodlo)
            try:
                conn.execute("VACUUM INTO ?", (str(roboczy),))
            finally:
                conn.close()
        except sqlite3.Error as blad:
            raise BackupError(
                f"Zrzut bazy nie powiódł się: {blad}", kod="backup.zrzut_nieudany"
            ) from blad
        os.replace(roboczy, cel)
    except BaseException:
        roboczy.unlink(missing_ok=True)
        raise
    return cel


def _rclone_exe(cfg: Konfiguracja) -> str:
    exe: str = cfg.dane_surowe.get("backup", {}).get("rclone_exe", "rclone")
    return exe


def _rclone_remote_crypt(cfg: Konfiguracja) -> str | None:
    remote: str | None = cfg.dane_surowe.get("backup", {}).get("rclone_remote_crypt")
    return remote


def _rclone_uruchom(
    cfg: Konfiguracja, argumenty: list[str], *, limit_s: int = _RCLONE_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    exe = _rclone_exe(cfg)
    try:
        return subprocess.run(
            [exe, *argumenty],
            capture_output=True,
            text=True,
            timeout=limit_s,
        )
    except FileNotFoundError as exc:
        raise BackupError(
            f"Nie znaleziono programu rclone ('{exe}') — sprawdź "
            "'rclone_exe' w config.toml [backup] albo czy rclone jest w PATH.", kod="backup.brak_rclone"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        # Do dziś ten wyjątek szedł SUROWY, obok `BackupError` — czyli
        # awaria łącza wychodziła z modułu backupu jako wyjątek
        # `subprocess`, którego żaden wołający nie spodziewa się łapać.
        # Na ekranie kończyło się to oknem błędu z nazwą klasy z biblioteki
        # standardowej: komunikatem o programie, nie o sieci.
        raise BackupError(
            f"rclone nie odpowiedział w ciągu {limit_s} s "
            f"(polecenie: {' '.join(argumenty[:1])}) — zdalny cel backupu jest "
            "nieosiągalny albo łącze jest zerwane.", kod="backup.cel_niedostepny"
        ) from exc


def _blad_rclone(kod: int, komunikat: str) -> BackupError:
    """Wybiera kod powodu po kodzie wyjścia rclone; treść komunikatu zostaje ta sama.
    Kod 5 to awaria przejściowa, więc dostaje `backup.cel_niedostepny` jak timeout."""
    if kod == _RCLONE_KOD_BLAD_PRZEJSCIOWY:
        return BackupError(komunikat, kod="backup.cel_niedostepny")
    return BackupError(komunikat)


def _rclone_remotes(cfg: Konfiguracja) -> dict[str, str]:
    """Remote'y z rclone.conf: nazwa (bez końcowego ':') i typ, np. `{"gdrive-crypt": "crypt"}`."""
    wynik = _rclone_uruchom(cfg, ["listremotes", "--long"])
    if wynik.returncode != 0:
        raise _blad_rclone(
            wynik.returncode,
            f"rclone listremotes nie powiodło się (kod {wynik.returncode}): "
            f"{wynik.stderr.strip()}",
        )
    remotes: dict[str, str] = {}
    for linia in wynik.stdout.splitlines():
        nazwa, _, reszta = linia.strip().partition(":")
        if nazwa:
            # Po typie rclone może podać opis remote'u, więc typ to pierwsze słowo.
            remotes[nazwa] = (reszta.split() or [""])[0]
    return remotes


def _upewnij_remote_crypt_gotowy(cfg: Konfiguracja) -> str:
    """Sprawdza, że remote rclone typu crypt istnieje. Rzuca `BackupError`
    z instrukcją, jeśli nie — wysyłka niezaszyfrowanych danych finansowych
    do chmury nigdy nie jest opcją domyślną (zasada 2 modułu)."""
    remote = _rclone_remote_crypt(cfg)
    if not remote:
        raise BackupError(
            "Brak 'rclone_remote_crypt' w config.toml [backup] — backup "
            "wymaga szyfrowania po stronie klienta i nie "
            "wiadomo, jakiego remote'u crypt użyć.", kod="backup.brak_remote_crypt"
        )
    remotes = _rclone_remotes(cfg)
    if remote not in remotes:
        raise BackupError(
            f"Remote rclone '{remote}' (typ crypt) nie jest skonfigurowany — "
            "wysyłka wstrzymana, bo backup MUSI być szyfrowany po stronie "
            "klienta przed wysłaniem do chmury (zasada 2). "
            "Uruchom JEDNORAZOWO, ręcznie, w terminalu na tej maszynie "
            "polecenie „rclone config” i utwórz nim nowy remote typu crypt — "
            "krok po kroku opisuje to dokumentacja backupu, rozdział "
            "„Konfiguracja crypt”. Hasło crypt wpisujesz tam interaktywnie — "
            "nigdy w pliku, nigdy w tym programie, nigdy w transkrypcie.", kod="backup.remote_crypt_nieskonfigurowany"
        )
    if remotes[remote] != "crypt":
        raise BackupError(
            f"Remote rclone '{remote}' ma typ '{remotes[remote]}', a nie crypt, więc nie szyfruje plików. "
            "Wysyłka odmówiona. CO ZROBIĆ: w config.toml [backup] wpisz w rclone_remote_crypt nazwę "
            "remote'u typu crypt (`rclone listremotes --long` pokazuje typy).",
            kod="backup.remote_nie_szyfruje",
        )
    return remote


def odmowa_celu(cfg: Konfiguracja, cel: CelBackupu) -> BackupError | None:
    """Odmowa dla aktywnego celu, sprawdzana z configu, bez uruchamiania rclone.

    Cel bez `szyfrowanie_wymagane` odpada od razu. Cel, którego `sciezka` nie leży
    w remote crypt z `rclone_remote_crypt`, też: sam `_upewnij_remote_crypt_gotowy`
    sprawdza tylko, że remote istnieje, więc bez tej reguły zwykły remote w `sciezka`
    dostałby niezaszyfrowaną kopię. Brak `rclone_remote_crypt` zostawia `None`,
    bo wtedy odmawia `_upewnij_remote_crypt_gotowy` z własnym komunikatem."""
    if not cel.szyfrowanie_wymagane:
        return BackupError(
            f"Cel '{cel.nazwa}' nie wymaga szyfrowania — zrzut i pliki z danymi osobowymi "
            "i finansowymi jadą wyłącznie do celu z szyfrowaniem po stronie klienta "
            "(remote crypt).",
            kod="backup.cel_bez_szyfrowania",
        )
    remote = _rclone_remote_crypt(cfg)
    if remote and not cel.sciezka.startswith(f"{remote}:"):
        return BackupError(
            f"Cel '{cel.nazwa}' ma sciezka '{cel.sciezka}', a nie zaczyna się od "
            f"'{remote}:' (rclone_remote_crypt z config.toml [backup]). Wysyłka odmówiona, "
            "bo kopia poszłaby poza szyfrowany remote. CO ZROBIĆ: ustaw sciezka celu na "
            f"'{remote}:' albo zmień rclone_remote_crypt, tak żeby wskazywały ten sam remote.",
            kod="backup.cel_poza_remote_crypt",
        )
    return None


def _rclone_wyslij_i_zweryfikuj(
    cfg: Konfiguracja,
    lokalny_katalog: Path,
    zdalna_sciezka: str,
    include: str | None = None,
) -> None:
    """Kopiuje `lokalny_katalog` (opcjonalnie tylko plik `include`) do
    `zdalna_sciezka` przez `rclone copy`, po czym weryfikuje wynik
    `rclone cryptcheck`. Niezgodność albo błąd rclone = `BackupError` — cicha
    "wysyłka" bez weryfikacji nie jest backupem."""
    filtr = ["--include", include] if include else []

    kopiuj = _rclone_uruchom(
        cfg, ["copy", str(lokalny_katalog), zdalna_sciezka, *filtr], limit_s=_RCLONE_TIMEOUT_TRANSFERU_S
    )
    if kopiuj.returncode != 0:
        raise _blad_rclone(
            kopiuj.returncode,
            f"rclone copy do '{zdalna_sciezka}' nie powiodło się "
            f"(kod {kopiuj.returncode}): {kopiuj.stderr.strip()}",
        )

    # `--one-way`: sprawdza, że każdy plik lokalny jest w celu i się
    # zgadza, ale NIE zgłasza plików, które są tylko w celu. Kopia
    # zapasowa ma zatrzymać plik usunięty lokalnie;
    # bez tej flagi jeden skasowany
    # skan w 20_BIEZACE czerwieniłby każdy kolejny `backup pliki`.
    # Zwykły `check` na remote crypt nie ma skąd wziąć sum (crypt ich nie zwraca), więc
    # porównuje tylko rozmiary. `cryptcheck` odszyfrowuje nonce i sprawdza sumy podkładu.
    sprawdz = _rclone_uruchom(
        cfg,
        ["cryptcheck", "--one-way", str(lokalny_katalog), zdalna_sciezka, *filtr],
        limit_s=_RCLONE_TIMEOUT_TRANSFERU_S,
    )
    if sprawdz.returncode == _RCLONE_KOD_BLAD_PRZEJSCIOWY:
        # Osobne zdanie, nie tylko osobna klasa: kod 5 znaczy, że
        # weryfikacja NIE DOSZŁA DO SKUTKU, a nie że wykryła różnicę
        # (różnicę rclone zgłasza kodem 1). Powiedzenie właścicielowi
        # „wykrył niezgodność", gdy prawdą jest „nie dało się sprawdzić",
        # kazałoby mu podejrzewać kopię, która może być całkiem dobra —
        # i odwrotnie: uspokojenie go byłoby policzeniem warunku
        # niepotwierdzonego jako spełniony. Oba wnioski są fałszywe, więc
        # zdanie mówi dokładnie tyle, ile wiadomo.
        raise BackupError(
            f"rclone cryptcheck dla '{zdalna_sciezka}' nie doszło do skutku "
            f"(kod {sprawdz.returncode}, błąd przejściowy) — kopia mogła zostać "
            "wysłana, ale NIE jest zweryfikowana: "
            f"{sprawdz.stderr.strip() or sprawdz.stdout.strip()}", kod="backup.cel_niedostepny"
        )
    if sprawdz.returncode != 0:
        raise BackupError(
            f"rclone cryptcheck dla '{zdalna_sciezka}' wykrył niezgodność "
            f"(kod {sprawdz.returncode}) — backup NIE jest zweryfikowany: "
            f"{sprawdz.stderr.strip() or sprawdz.stdout.strip()}", kod="backup.rclone_check_niezgodnosc"
        )


def wyslij_do_celow(
    cfg: Konfiguracja,
    zrzut: Path,
    katalog_eksportu: Path | None = None,
) -> list[str]:
    """Wysyła zrzut bazy (`zrzut`), eksporty tekstowe (`dane/eksport/`
    domyślnie) i kopie załączników (`dane/zalaczniki/`, gdy są) do aktywnych celów z config.toml przez rclone, z
    weryfikacją `rclone cryptcheck` po każdej wysyłce.

    Cel z `szyfrowanie_wymagane = true` (domyślne i jedyne obsługiwane
    ustawienie na razie) odmawia wysyłki, dopóki remote rclone typu
    crypt nie jest skonfigurowany — patrz `_upewnij_remote_crypt_gotowy`.
    Aktywny cel bez szyfrowania albo z `sciezka` spoza remote crypt odmawia
    jeszcze przed pierwszym wywołaniem rclone (`odmowa_celu`).

    Ścieżka zdalna niesie segment podmiotu: `{cel}/{NIP}/db` i
    `{cel}/{NIP}/eksport`. Wariant „osobny remote crypt
    na podmiot" został odrzucony: hasło crypt nie przechodzi przez ten
    program (zasada 2 modułu), więc kosztowałby właściciela drugie ręczne
    `rclone config` przy każdym nowym podmiocie, a segment daje tę samą
    rozłączność katalogów przy jednej konfiguracji rclone.

    Zwraca listę zdalnych ścieżek, do których faktycznie coś wysłano.
    """
    eksport = katalog_eksportu or cfg.sciezka("eksport")
    wyslane: list[str] = []

    aktywne = [cel for cel in cele_backupu(cfg) if cel.aktywny]
    # Pusta lista znaczyłaby „nic nie wysłano”, a wołający zapisałby to jako
    # udaną wysyłkę. Brak aktywnego celu to odmowa, nie wynik.
    if not aktywne:
        raise BackupError(
            "Brak aktywnych celów backupu w config.toml, więc nie ma dokąd wysłać kopii.",
            kod="backup.brak_aktywnego_celu",
        )
    # rclone z `--include <nazwa>` przy nieistniejącym pliku kończy się kodem 0 i pustym zbiorem, więc bez tego
    # sprawdzenia wysyłka wyglądałaby na udaną. Zrzut usunięty przez retencję albo nieaktualny wiersz listy to odmowa.
    if not zrzut.is_file():
        raise BackupError(
            f"Zrzutu {zrzut.name} nie ma na dysku: retencja mogła go usunąć albo lista kopii jest nieaktualna. "
            "Odśwież listę kopii i wybierz zrzut ponownie.",
            kod="backup.brak_zrzutu",
        )
    # Wszystkie aktywne cele sprawdzone PRZED pierwszą wysyłką: odmowa dla drugiego
    # celu nie może zostawić kopii w pierwszym.
    for cel in aktywne:
        odmowa = odmowa_celu(cfg, cel)
        if odmowa is not None:
            raise odmowa

    for cel in aktywne:
        if cel.szyfrowanie_wymagane:
            _upewnij_remote_crypt_gotowy(cfg)

        root = cel.sciezka.rstrip("/")
        # Segment podmiotu MIĘDZY korzeniem celu a `db`/`eksport`:
        # `[[backup.cele]] sciezka` kopiuje się razem z resztą config.toml,
        # więc bez tego dwa podmioty piszą w jeden katalog. `rclone cryptcheck`
        # niżej dostaje tę samą ścieżkę, więc weryfikacja też jest per
        # podmiot — inaczej drugi podmiot zbierałby niezgodności, których
        # nie spowodował.
        gniazdo = f"{root}/{segment_podmiotu(cfg)}"

        _rclone_wyslij_i_zweryfikuj(
            cfg, zrzut.parent, f"{gniazdo}/db", include=zrzut.name
        )
        wyslane.append(f"{gniazdo}/db/{zrzut.name}")

        if eksport.is_dir() and any(eksport.iterdir()):
            _rclone_wyslij_i_zweryfikuj(cfg, eksport, f"{gniazdo}/eksport")
            wyslane.append(f"{gniazdo}/eksport")

        # Pliki, na które wskazują wiersze zrzutu (potwierdzenia przelewów,
        # skany umów i polis): zrzut bez nich odtworzyłby bazę wskazującą
        # dokumenty, których nie ma. Katalog nie istnieje, dopóki nikt nie
        # przyjął pliku — wtedy nie ma czego wysyłać.
        zalaczniki = cfg.katalog_zalacznikow
        if zalaczniki.is_dir() and any(zalaczniki.iterdir()):
            _rclone_wyslij_i_zweryfikuj(cfg, zalaczniki, f"{gniazdo}/zalaczniki")
            wyslane.append(f"{gniazdo}/zalaczniki")

    return wyslane


@dataclass(frozen=True)
class WynikProbnegoOdtworzenia:
    """Co wyszło z próbnego odtworzenia zrzutu na czystym katalogu."""

    sciezka_zrzutu: Path
    katalog_probny: Path
    integralnosc: str
    migracje: int
    liczby_wierszy: dict[str, int]
    rozbieznosci: tuple[str, ...]
    #: Migracje ZASTOSOWANE w zrzucie, których TA instalacja programu nie
    #: zna (— patrz `probne_odtworzenie` niżej). Puste = zrzut nie
    #: wyprzedza tej instalacji. Niepuste = zrzut jest NOWSZY niż program,
    #: który go właśnie sprawdził — dokładnie ten sygnał, który `db.
    #: zapewnij_baze_nie_wyprzedzila_programu` rzuciłby po
    #: odtworzeniu, tyle że ZANIM ktokolwiek zdążył `copy` na żywą bazę,
    #: nie po.
    migracje_nieznane_tej_instalacji: tuple[str, ...] = ()
    #: Błąd odczytu bazy źródłowej (żywej). Niepusty = porównania z nią nie było, a kopia i tak
    #: przeszła swoje sprawdzenia; nie wlicza się do `udane`, bo wadliwa jest baza, nie kopia.
    zrodlo_nieczytelne: str = ""

    @property
    def udane(self) -> bool:
        return self.integralnosc == "ok" and not self.rozbieznosci

    @property
    def zrzut_nowszy_niz_program(self) -> bool:
        """Ten zrzut niesie migracje, których plików nie ma w `core/
        migrations/` TEJ instalacji — otwarcie go tą wersją programu (nie
        próbne odtworzenie do osobnego katalogu, tylko podmiana żywej
        bazy) skończyłoby się odmową. Niezależne od `udane`: zrzut
        potrafi być jednocześnie w pełni odtwarzalny (integralny, z
        kompletem wierszy) I nowszy niż ta instalacja — to dwa różne
        fakty, nie jeden."""
        return bool(self.migracje_nieznane_tej_instalacji)

    @property
    def komunikat(self) -> str:
        ostrzezenie_wersji = ""
        if self.zrzut_nowszy_niz_program:
            ostrzezenie_wersji = (
                "\nUWAGA — TEN ZRZUT JEST NOWSZY NIŻ TA INSTALACJA PROGRAMU: "
                f"{len(self.migracje_nieznane_tej_instalacji)} zastosowanych "
                "migracji nie ma wśród migracji, które zna ta wersja:\n"
                + "".join(f"  * {m}\n" for m in self.migracje_nieznane_tej_instalacji)
                + "Odtworzenie GO NA ŻYWO (podmiana żywej bazy tym plikiem) tą "
                "instalacją zakończy się odmową otwarcia — zainstaluj najpierw "
                "wersję programu zawierającą migracje wypisane wyżej. To "
                "sprawdzenie mówi to PRZED odtworzeniem, właśnie po to, żeby "
                "nie trzeba było się tego dowiadywać PO, na podmienionej już "
                "bazie.\n"
            )
        if self.udane:
            return (
                f"Zrzut {self.sciezka_zrzutu.name} odtworzony poprawnie.\n"
                f"  integralność SQLite: {self.integralnosc}\n"
                f"  zastosowanych migracji: {self.migracje}\n"
                + "".join(
                    f"  {tabela}: {ile} wierszy\n"
                    for tabela, ile in sorted(self.liczby_wierszy.items())
                )
                + "Backup jest odtwarzalny — sprawdzone, nie założone."
                + self._uwaga_o_zrodle()
                + ostrzezenie_wersji
            )
        return (
            f"PRÓBNE ODTWORZENIE NIEUDANE dla zrzutu {self.sciezka_zrzutu.name}.\n"
            f"  integralność SQLite: {self.integralnosc}\n"
            + "".join(f"  ROZBIEŻNOŚĆ: {r}\n" for r in self.rozbieznosci)
            + "Ten zrzut NIE nadaje się do odtworzenia księgi. Zrób nowy "
            "(`backup zrzut`) i powtórz sprawdzenie; jeżeli powtórzy się na "
            "nowym zrzucie, problem jest w bazie źródłowej, nie w kopii."
            + self._uwaga_o_zrodle()
            + ostrzezenie_wersji
        )

    def _uwaga_o_zrodle(self) -> str:
        if not self.zrodlo_nieczytelne:
            return ""
        return (
            "\nUWAGA — bazy źródłowej nie dało się odczytać, więc porównania liczby wierszy z bazą nie było: "
            f"{self.zrodlo_nieczytelne}\n"
        )


#: Tabele porównywane po liczbie wierszy między bazą źródłową a
#: odtworzonym zrzutem. Nie wszystkie — te, których pusty stan po
#: odtworzeniu znaczyłby utratę księgi, a nie utratę danych roboczych.
_TABELE_KONTROLNE = (
    "kpir_wpis",
    "ryczalt_przychod",
    "okres_obrotowy",
    "konto",
    "dekret",
    "zapis",
    "zamkniecie_okresu",
    "faktura_sprzedazy",
    "faktura_zakupu",
    "rejestr_vat_sprzedaz",
    "rejestr_vat_zakup",
    "srodek_trwaly",
    "odpis_amortyzacyjny",
    "wplata",
    "zamkniecie_miesiaca",
    "zamkniecie_roku",
)


def _podmiot_zrzutu(conn: sqlite3.Connection) -> str:
    """`entity_id` właściciela zapisany w zrzucie (migracja 0016), albo
    `""`, gdy zrzut jest sprzed tabeli `podmiot` lub sprzed pierwszego
    `zapewnij_podmiot`.

    Osobne zapytanie o `sqlite_master` zamiast `try/except
    OperationalError`, bo `probne_odtworzenie` wyżej łapie
    `sqlite3.DatabaseError` (nadklasa `OperationalError`) jako „plik nie
    otwiera się jako baza" — brak jednej tabeli zameldowałby się wtedy
    jako uszkodzony zrzut, czyli fakt zupełnie inny od prawdziwego."""
    istnieje = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'podmiot'"
    ).fetchone()
    if not istnieje:
        return ""
    wiersz = conn.execute("SELECT entity_id FROM podmiot WHERE id = 1").fetchone()
    return "" if wiersz is None else str(wiersz[0])


def _policz_wiersze(conn: sqlite3.Connection) -> dict[str, int]:
    istniejace = {
        w[0]
        for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {
        tabela: conn.execute(f"SELECT count(*) FROM {tabela}").fetchone()[0]
        for tabela in _TABELE_KONTROLNE
        if tabela in istniejace
    }


def probne_odtworzenie(
    cfg: Konfiguracja,
    sciezka_zrzutu: Path,
    katalog_probny: Path,
    sciezka_bazy: Path | None = None,
    *,
    katalog_migracji_znanych: Path = core_db.MIGRACJE_DIR,
) -> WynikProbnegoOdtworzenia:
    """Odtwarza zrzut na CZYSTYM katalogu i sprawdza, czy da się z niego
    czytać księgę.

    Powód istnienia jest jeden: backup, którego nikt nigdy nie odtworzył,
    nie jest backupem, tylko plikiem o uspokajającej nazwie. `rclone
    check` po wysyłce dowodzi, że bajty doszły — nie dowodzi, że plik da
    się otworzyć jako baza i że są w nim wpisy księgi.

    Katalog próbny musi być pusty albo nie istnieć. Odtwarzanie do
    katalogu z danymi byłoby operacją nieodwracalną, a to jest ćwiczenie,
    nie awaria.

    Porównanie z bazą źródłową jest po liczbie wierszy, ale rozstrzyga
    wyłącznie ZERO: tabela pusta w zrzucie, gdy w bazie coś jest, znaczy
    księgę nie do odtworzenia. Mniejsza liczba wierszy nie jest błędem —
    zrzut powstaje na żywej bazie i od tego czasu mogły dojść nowe wpisy.
    Próba pilnowania równości kończyłaby się alarmem przy każdej
    pracującej firmie, czyli alarmem, który się wyłącza.

: obok integralności i wierszy, wynik niesie też `migracje_
    nieznane_tej_instalacji` — migracje zastosowane w zrzucie, których
    plików nie ma w `core.db.MIGRACJE_DIR` TEJ instalacji programu.
    Niepusty zbiór znaczy: ten zrzut jest NOWSZY niż program, który go
    sprawdza — dokładnie ten sam sygnał, na którym stoi (`db.
    zapewnij_baze_nie_wyprzedzila_programu`), tylko przeczytany TU,
    PRZED odtworzeniem na żywo, zamiast PO nim, kiedy poprzedniej bazy
    może już nie być. Ten check nie podmienia niczego i nie woła —
    to wciąż ta sama, próbna operacja na osobnym pliku.

    `katalog_migracji_znanych` (domyślnie `core.db.MIGRACJE_DIR`, czyli
    naprawdę zainstalowane migracje TEJ instalacji) jest wstrzykiwany
    parametrem z tego samego powodu co `sprawdz_crypt` w `uslugi.backup
    .stan_kopii` i `zapytaj_system` w `uslugi.harmonogram.stan_automatu`:
    testy mają móc symulować „starszą instalację" katalogiem z podzbiorem
    plików, bez dotykania prawdziwego `core/migrations/`."""
    if katalog_probny.exists() and any(katalog_probny.iterdir()):
        raise BackupError(
            f"Katalog próbny {katalog_probny} nie jest pusty. Odtworzenie do "
            "katalogu z danymi mogłoby je nadpisać — wskaż pusty katalog.", kod="backup.katalog_probny_niepusty"
        )
    katalog_probny.mkdir(parents=True, exist_ok=True)

    cel = katalog_probny / "eliczydlo-odtworzona.db"
    shutil.copy2(sciezka_zrzutu, cel)

    # Zrzut ucięty w pół albo z uszkodzonym nagłówkiem nie zwraca złego
    # wyniku `integrity_check` — SQLite podnosi wtedy wyjątek już przy
    # odczycie. To jest DOKŁADNIE przypadek, dla którego ten mechanizm
    # istnieje, więc ma się kończyć raportem, a nie wywróceniem programu
    # sprawdzającego backup.
    odtworzona = sqlite3.connect(cel)
    try:
        integralnosc = odtworzona.execute("PRAGMA integrity_check").fetchone()[0]
        zastosowane_w_zrzucie = {
            r[0] for r in odtworzona.execute("SELECT wersja FROM schema_migrations")
        }
        migracje = len(zastosowane_w_zrzucie)
        liczby = _policz_wiersze(odtworzona)
        podmiot_zrzutu = _podmiot_zrzutu(odtworzona)
    except sqlite3.DatabaseError as blad:
        integralnosc = f"plik nie otwiera się jako baza SQLite: {blad}"
        zastosowane_w_zrzucie = set()
        migracje = 0
        liczby = {}
        podmiot_zrzutu = ""
    finally:
        odtworzona.close()

    #: te same nazwy migracji, ten sam katalog (`core.db.MIGRACJE_DIR`),
    # które (`db.zapewnij_baze_nie_wyprzedzila_programu`) już uznał za
    # jedyny wiarygodny znacznik „czym to jest policzone" — `__version__`
    # (`eliczydlo/__init__.py`) NIE nadaje się do tego porównania: to
    # ręcznie wpisany napis, podbijany przy wydaniu, a nie przy każdej
    # migracji, więc rozjeżdża się z bazą między wydaniami. Migracje na dysku
    # tej instalacji, nie ta stała, są prawdą o tym, co program NAPRAWDĘ zna.
    znane_tej_instalacji = {
        plik.stem for plik in core_db.dostepne_migracje(katalog_migracji_znanych)
    }
    migracje_nieznane_tej_instalacji = tuple(
        sorted(zastosowane_w_zrzucie - znane_tej_instalacji)
    )

    zrodlo = sciezka_bazy or cfg.sciezka("baza_danych")
    rozbieznosci: list[str] = []

    # Zrzut CUDZEGO podmiotu: przy wspólnym celu w chmurze i przy
    # wspólnym katalogu zrzutów pomyłka o jeden plik jest tania do
    # popełnienia, a jej skutkiem byłoby odtworzenie księgi innej firmy.
    # `podmiot` w zrzucie to ten sam znacznik, na którym stoi odmowa
    # otwarcia cudzej bazy (`core.podmiot.wymagaj_zgodny`) — tu czytany
    # PRZED odtworzeniem na żywo, nie po. Zrzut bez wiersza `podmiot`
    # (baza sprzed pierwszego `zapewnij_podmiot`) nie jest rozbieżnością:
    # nie ma z czym porównywać, a to inny fakt niż „należy do kogoś innego".
    moj_podmiot = segment_podmiotu(cfg)
    if podmiot_zrzutu and podmiot_zrzutu != moj_podmiot:
        rozbieznosci.append(
            f"ten zrzut należy do podmiotu {podmiot_zrzutu}, a config.toml "
            f"opisuje podmiot {moj_podmiot} — to kopia CUDZEJ księgi"
        )

    zrodlo_nieczytelne = ""
    if Path(zrodlo).exists():
        polaczenie_zrodla = sqlite3.connect(zrodlo)
        try:
            liczby_zrodla = _policz_wiersze(polaczenie_zrodla)
        except sqlite3.DatabaseError as blad:
            # Uszkodzona ŻYWA baza nie może wywrócić sprawdzenia kopii: porównania nie ma, ale kopia jest oceniona.
            zrodlo_nieczytelne = str(blad)
            liczby_zrodla = {}
        finally:
            polaczenie_zrodla.close()
        for tabela, ile_zrodlo in liczby_zrodla.items():
            ile_kopia = liczby.get(tabela, 0)
            if ile_zrodlo > 0 and ile_kopia == 0:
                rozbieznosci.append(
                    f"{tabela}: w bazie {ile_zrodlo} wierszy, w odtworzonym "
                    f"zrzucie ANI JEDNEGO"
                )

    return WynikProbnegoOdtworzenia(
        sciezka_zrzutu=sciezka_zrzutu,
        katalog_probny=katalog_probny,
        integralnosc=integralnosc,
        migracje=migracje,
        liczby_wierszy=liczby,
        rozbieznosci=tuple(rozbieznosci),
        migracje_nieznane_tej_instalacji=migracje_nieznane_tej_instalacji,
        zrodlo_nieczytelne=zrodlo_nieczytelne,
    )
