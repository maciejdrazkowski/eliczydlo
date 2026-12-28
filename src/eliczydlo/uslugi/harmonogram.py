
"""Automat pobierania faktur z KSeF — polecenie do zarejestrowania i
sprawdzenie, czy on naprawdę chodzi.

Program NIE tworzy zaplanowanego zadania sam. Rejestracja zadania to
zmiana ustawień systemu i robi ją właściciel świadomie, jedną komendą,
którą tu dostaje gotową — z prawdziwymi ścieżkami tej instalacji, a nie
z przykładu w dokumentacji, który po przeniesieniu katalogu przestaje
pasować.

Druga połowa jest ważniejsza od pierwszej. Zarejestrowane zadanie, które
codziennie wywala się na wygasłym tokenie, wygląda w Harmonogramie
Windows dokładnie tak samo jak zadanie działające: jest, ma wyzwalacz,
ma ostatni czas uruchomienia. Milczy tylko `dziennik_zdarzen`. Dlatego
`stan_automatu` pyta o dwie rzeczy naraz i nie myli ich ze sobą: czy
zadanie ISTNIEJE (system) i kiedy pull ostatnio SIĘ UDAŁ (baza).
Rozstrzyga druga odpowiedź — faktury kosztowe nie pobierają się z faktu
istnienia zadania.

System harmonogramu wybiera wymagany klucz `[harmonogram] system`
: `schtasks` na laptopie, `systemd` (timer +
`systemctl show`) na serwerze. Brak klucza to odmowa."""

from __future__ import annotations

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import backup as core_backup

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    import sqlite3

    from eliczydlo.core.config import Konfiguracja

#: Wspólny początek nazwy zadania w Harmonogramie Windows. Pełna nazwa
#: niesie NIP podmiotu (`nazwa_zadania` niżej) — po prefiksie właściciel
#: znajduje wszystkie swoje zadania obok siebie na liście Harmonogramu.
PREFIKS_ZADANIA = "EliczydloKsefPull"

#: Nazwa, pod którą zadanie było rejestrowane, DOPÓKI podmiot był jeden
#: Nie używać do pytania systemu o stan automatu —
#: od tej zmiany każdy podmiot ma własną nazwę z `nazwa_zadania(cfg)`, a
#: ta stała służy wyłącznie do powiedzenia właścicielowi, co ma
#: wyrejestrować przy przejściu na nowy układ.
NAZWA_ZADANIA_SPRZED_PODZIALU = PREFIKS_ZADANIA

#: Dopuszczalne wartości `[harmonogram] system`.
#: `schtasks` to Harmonogram zadań Windows na laptopie, `systemd` to timer
#: systemd na serwerze.
SYSTEM_SCHTASKS = "schtasks"
SYSTEM_SYSTEMD = "systemd"
SYSTEMY_HARMONOGRAMU = (SYSTEM_SCHTASKS, SYSTEM_SYSTEMD)

#: Początki nazw jednostek systemd (`<prefiks>-<NIP>.timer` +
#: `<prefiks>-<NIP>.service`). NIP w nazwie z tego samego powodu co w
#: `nazwa_zadania`: drugi podmiot nie może nadpisać ani „pożyczyć”
#: zielonego timera pierwszego.
PREFIKS_JEDNOSTKI = "eliczydlo-ksef-pull"
PREFIKS_JEDNOSTKI_BACKUP = "eliczydlo-backup"


def system_harmonogramu(cfg: Konfiguracja) -> str:
    """System harmonogramu z `config.toml [harmonogram] system`.

    Klucz jest WYMAGANY, bez wartości domyślnej (reguła 5). Domyślne
    `schtasks` na serwerze dawałoby wieczne „nie udało się zapytać
    systemu”, a domyślne `systemd` na laptopie wypisałoby właścicielowi
    unity zamiast polecenia PowerShell."""
    system = cfg.dane_surowe.get("harmonogram", {}).get("system")
    if system is None:
        raise KonfiguracjaError(
            f"{cfg.plik_config}: brak klucza [harmonogram] system. Wpisz "
            f'system = "{SYSTEM_SCHTASKS}" (laptop z Windows) albo '
            f'system = "{SYSTEM_SYSTEMD}" (serwer). Program nie wybiera '
            "systemu harmonogramu sam.", kod="konfiguracja.harmonogram_system_brak"
        )
    if system not in SYSTEMY_HARMONOGRAMU:
        raise KonfiguracjaError(
            f"{cfg.plik_config}: [harmonogram] system={system!r} nieznany — "
            f"dozwolone: {', '.join(repr(s) for s in SYSTEMY_HARMONOGRAMU)}.", kod="konfiguracja.harmonogram_system_nieznany"
        )
    return str(system)


def nazwa_zadania(cfg: Konfiguracja) -> str:
    """Nazwa zadania Harmonogramu Windows dla podmiotu z `cfg`.

    Jedna stała nazwa dla wszystkich podmiotów dawała trzy skutki naraz
    rejestracja dla drugiego podmiotu
    NADPISYWAŁA zadanie pierwszego (`Register-ScheduledTask` z tą samą
    `-TaskName`), a `stan_automatu` pytał o tę jedną nazwę, więc drugi
    podmiot ZAWSZE widział „automat zarejestrowany" — cichy fałszywy
    zielony na ekranie, który ma ostrzegać przed brakiem pobrań.

    Myślnik, nie ukośnik: `\\` w `-TaskName` zakłada w Harmonogramie
    Windows FOLDER, więc `schtasks /Query /TN` musiałby znać całą
    ścieżkę.

    Przy `[harmonogram] system = "systemd"` to nazwa jednostki bez
    przyrostka (`eliczydlo-ksef-pull-<NIP>`, z niej `.timer` i
    `.service`)."""
    if system_harmonogramu(cfg) == SYSTEM_SYSTEMD:
        return f"{PREFIKS_JEDNOSTKI}-{cfg.firma_nip}"
    return f"{PREFIKS_ZADANIA}-{cfg.firma_nip}"


#: Wspólny początek nazwy DRUGIEGO zadania — nocnej kopii zapasowej.
#: Osobny prefiks, nie przyrostek do `PREFIKS_ZADANIA`: nazwa zadania jest
#: kluczem, po którym `schtasks` odnajduje zadanie, a `Register-
#: ScheduledTask` z nazwą już istniejącą NADPISUJE zadanie bez pytania.
#: Dwa zadania tego samego podmiotu muszą się różnić, zanim ktokolwiek
#: wklei drugą komendę.
PREFIKS_ZADANIA_BACKUP = "EliczydloBackup"


def nazwa_zadania_backupu(cfg: Konfiguracja) -> str:
    """Nazwa zadania Harmonogramu Windows dla nocnej kopii zapasowej
    podmiotu z `cfg`. Ten sam kształt i ten sam powód co
    `nazwa_zadania` — myślnik, nie ukośnik, i NIP w nazwie."""
    if system_harmonogramu(cfg) == SYSTEM_SYSTEMD:
        return f"{PREFIKS_JEDNOSTKI_BACKUP}-{cfg.firma_nip}"
    return f"{PREFIKS_ZADANIA_BACKUP}-{cfg.firma_nip}"

#: Ile dni bez udanego pobrania znaczy „automat nie działa". KSeF
#: wystawia faktury kosztowe w dni robocze, więc pojedynczy dzień
#: przerwy (weekend, wyłączony komputer) jest normalny; trzy dni to już
#: cisza, która nie tłumaczy się kalendarzem.
PROG_MILCZENIA_DNI = 3

#: Ile dni bez udanego zrzutu znaczy „backup nie działa". Ten sam próg co
#: dla pulla — nocny backup
#: chodzi codziennie, więc trzy dni ciszy nie tłumaczą się ani weekendem,
#: ani jednym wyłączonym komputerem.
PROG_MILCZENIA_BACKUPU_DNI = 3

#: Otwarty start młodszy niż to znaczy, że pobieranie właśnie trwa. Starszy to ślad
#: procesu, który padł w trakcie rozmowy z KSeF.
PULL_TRWA_DO = timedelta(minutes=30)

#: Domyślna pora nocnego backupu — dwie godziny przed `ksef pull` o 07:00,
#: żeby kopia była sprzed pobrania nowych faktur, a nie w jego trakcie.
GODZINA_BACKUPU_DOMYSLNA = "03:00"

#: Nazwa operacji dziennika, po której poznaje się udany zrzut. Ta sama
#: nazwa, którą pisze `uslugi.backup.zrob_kopie` — i po przebudowie
#: `_polecenie_backup_zrzut` także zrzut z wiersza poleceń, czyli
#: ten, który robi zadanie nocne. Bez tamtej przebudowy to pole
#: milczałoby przy działającym backupie.
OPERACJA_ZRZUTU = "backup_zrzut"


#: Kody „Last Result”, przy których zadanie nie zawiodło: czeka na pierwszy bieg albo właśnie trwa.
_KODY_NIE_BLAD = (267009, 267011)


def _opis_wyniku(kod: int) -> str:
    """Opis kodu z pola „Last Result" Harmonogramu. 267009 i 267011 znaczą, że
    zadanie dopiero czeka albo właśnie trwa, a nie że się nie udało."""
    if kod == 0:
        return "(sukces)"
    if kod == 267009:
        return "(zadanie właśnie trwa)"
    if kod == 267011:
        return "(jeszcze nie było uruchomione)"
    return "(BŁĄD)"


@dataclass(frozen=True)
class StanAutomatu:
    """Co wiadomo o automatycznym pobieraniu faktur."""

    #: Nazwa zadania, O KTÓRE PYTANO — nie „nazwa zadania w ogóle".
    #: Niesie NIP podmiotu (`nazwa_zadania(cfg)`), więc komunikat mówi,
    #: czyjego automatu dotyczy. `""` znaczy „systemu nie pytano"
    #: (`ostrzezenie_dla_pulpitu`), i wtedy `komunikat` nie jest czytany.
    nazwa_zadania: str
    #: Czy zadanie jest zarejestrowane w systemie. `None` znaczy „nie
    #: udało się zapytać" (nie-Windows, brak `schtasks`) — osobno od
    #: „nie ma go", bo pierwsze wymaga sprawdzenia ręcznego, a drugie
    #: rejestracji.
    zadanie_w_systemie: bool | None
    ostatni_udany_pull: datetime | None
    ostatni_start_pulla: datetime | None
    dni_bez_pobrania: int | None
    #: Pull, który się zaczął i nigdy nie skończył — proces padł w
    #: trakcie rozmowy z KSeF albo komputer został uśpiony.
    przerwany: bool
    #: Pobranie zaczęło się przed chwilą i jeszcze nie minęło `PULL_TRWA_DO`.
    trwa: bool = False

    # --- drugie zadanie: nocna kopia zapasowa -------------------------
    #
    # OSOBNE POLA, nie parametryzacja całej struktury rodzajem zadania
    # Gdyby `stan_automatu`
    # przyjmowało rodzaj zadania i wpisywało ciszę backupu w te same pola
    # co ciszę pulla, `ostrzezenie_dla_pulpitu` — który czyta
    # `dni_bez_pobrania` — mówiłby o KSeF zdanie policzone z backupu.
    # Pulpit skłamałby o pobieraniu faktur.
    #
    # Wartości domyślne są konieczne, nie kosmetyczne: `uslugi.
    # diagnostyka.stan_systemu` konstruuje zastępczy `StanAutomatu` z
    # sześcioma polami po awarii odczytu i ma dalej działać.
    #: `""` znaczy „o zadanie backupu nie pytano".
    nazwa_zadania_backupu: str = ""
    zadanie_backupu_w_systemie: bool | None = None
    ostatni_udany_backup: datetime | None = None
    dni_bez_backupu: int | None = None
    #: Ostatnia próba wysyłki kopii do celu poza komputerem skończyła się błędem.
    wysylka_kopii_nieudana: bool = False
    #: Kod z pola „Last Result"/„Ostatni wynik" Harmonogramu Windows.
    #: `None` znaczy „nie odczytano" (nie pytano systemu, brak
    #: `schtasks`, nieznany układ wyjścia) — osobno od `0`, czyli
    #: „ostatnie uruchomienie skończyło się sukcesem".
    ostatni_wynik_pulla: int | None = None
    ostatni_wynik_backupu: int | None = None
    #: Który system odpowiadał o zadanie pulla (`WynikZadaniaSystemu.
    #: system`). Wyłącznie etykieta komunikatu: `SYSTEM_SYSTEMD` daje
    #: „timer systemd”, każda inna wartość (także `""` z wstrzykniętych
    #: odpowiedzi testów i pulpitu) — dotychczasowy „Harmonogram Windows”.
    system_zadania: str = ""
    #: Timer pobrania zainstalowany i włączony (`WynikZadaniaSystemu.wlaczony`).
    #: `False` znaczy: jest jednostka, ale nie uruchomi się sama. `None`: nie dotyczy.
    zadanie_wlaczone: bool | None = None
    zadanie_backupu_wlaczone: bool | None = None
    #: Są cele poza komputerem (`[[backup.cele]]` aktywne), więc kopia ma z niego wyjść.
    wysylka_kopii_wymagana: bool = False
    #: Najnowszy zrzut nie ma po sobie udanej wysyłki: leży tylko na tym dysku.
    wysylka_kopii_zalegla: bool = False

    @property
    def _gdzie(self) -> str:
        if self.system_zadania == SYSTEM_SYSTEMD:
            return "w timerach systemd"
        return "w Harmonogramie Windows"

    @property
    def _sprawdz_recznie(self) -> str:
        if self.system_zadania == SYSTEM_SYSTEMD:
            return "sprawdź ręcznie: systemctl list-timers"
        return "sprawdź ręcznie w Harmonogramie zadań"

    @property
    def w_porzadku(self) -> bool:
        """Rozstrzyga wyłącznie to, czy faktury się pobierają.

        Backup CELOWO tu nie wchodzi: to pole czyta
        `ostrzezenie_dla_pulpitu` i ekran Diagnostyki jako odpowiedź o
        KSeF. Stan backupu ma własne `backup_w_porzadku`.

        Timer zainstalowany, ale nie włączony, nie pobierze faktur po restarcie,
        więc `False` go dyskwalifikuje. `None` (nie pytano systemu) tego nie zmienia."""
        return (
            self.dni_bez_pobrania is not None
            and self.dni_bez_pobrania <= PROG_MILCZENIA_DNI
            and not self.przerwany
            and self.zadanie_w_systemie is not False
            and self.zadanie_wlaczone is not False
        )

    @property
    def backup_w_porzadku(self) -> bool:
        """Rozstrzyga wyłącznie to, czy kopia zapasowa naprawdę powstaje.

        Tak samo jak przy pullu rozstrzyga DZIENNIK, nie obecność zadania
        w Harmonogramie: zadanie, które codziennie kończy się błędem,
        wygląda na liście dokładnie tak samo jak działające. Zrzut, którego nie udało się wysłać do
        ustawionego celu, zostaje na tym samym dysku co baza, więc też nie jest sprawną kopią.
        Zadanie zainstalowane, ale nie włączone, też nie wykona kopii sam, więc `False` go dyskwalifikuje."""
        return (
            not self.wysylka_kopii_nieudana
            and not self.wysylka_kopii_zalegla
            and self.dni_bez_backupu is not None
            and self.dni_bez_backupu <= PROG_MILCZENIA_BACKUPU_DNI
            and self.zadanie_backupu_w_systemie is not False
            and self.zadanie_backupu_wlaczone is not False
        )

    @property
    def komunikat_backupu(self) -> str:
        """Osobny akapit o nocnej kopii — nie doklejany do `komunikat`,
        bo tamten jest odpowiedzią o KSeF i jest tak czytany przez ekran
        Diagnostyki i `harmonogram sprawdz`."""
        linie: list[str] = []
        if self.zadanie_backupu_w_systemie is True and self.zadanie_backupu_wlaczone is False:
            linie.append(_niewlaczony(self.nazwa_zadania_backupu, "kopii zapasowej"))
        elif self.zadanie_backupu_w_systemie is True:
            linie.append(
                f"Zadanie {self.nazwa_zadania_backupu}: zarejestrowane w systemie."
            )
        elif self.zadanie_backupu_w_systemie is False:
            linie.append(
                f"Zadanie {self.nazwa_zadania_backupu}: NIE MA GO "
                f"{self._gdzie}."
            )
        else:
            linie.append(
                f"Zadanie {self.nazwa_zadania_backupu}: nie udało się zapytać "
                f"systemu ({self._sprawdz_recznie})."
            )

        if self.ostatni_wynik_backupu is not None:
            linie.append(
                f"Ostatni wynik zadania wg Harmonogramu: "
                f"{self.ostatni_wynik_backupu} {_opis_wyniku(self.ostatni_wynik_backupu)}."
            )

        if self.ostatni_udany_backup is None:
            linie.append("Udany zrzut kopii zapasowej: NIGDY.")
        else:
            linie.append(
                f"Ostatni udany zrzut: "
                f"{self.ostatni_udany_backup:%Y-%m-%d %H:%M} UTC "
                f"({self.dni_bez_backupu} dni temu)."
            )

        if self.backup_w_porzadku:
            linie.append(
                "Kopia zapasowa powstaje — sprawdzone w dzienniku, nie założone."
            )
        elif self.wysylka_kopii_nieudana:
            linie.append(
                "Ostatnia wysyłka kopii poza ten komputer się nie udała: kopia leży tylko na tym samym dysku "
                "co baza. Uruchom `backup zrzut --wyslij` i przeczytaj powód."
            )
        elif self.wysylka_kopii_zalegla:
            linie.append(
                "Najnowszy zrzut nie został wysłany do celu poza ten komputer: po nim "
                "nie ma udanej wysyłki. Uruchom `backup zrzut --wyslij` i przeczytaj powód."
            )
        elif self.zadanie_backupu_w_systemie is not True:
            linie.append(
                "Zarejestruj zadanie backupu poleceniem z `harmonogram pokaz`, "
                "a potem uruchom je raz ręcznie."
            )
            if self.dni_bez_backupu is not None and self.dni_bez_backupu <= PROG_MILCZENIA_BACKUPU_DNI:
                linie.append("Kopie są, ale same się nie powtórzą.")
        elif self.zadanie_backupu_wlaczone is not False and self.ostatni_wynik_backupu not in _KODY_NIE_BLAD:
            linie.append(
                "Zadanie backupu istnieje, ale kopia się nie robi. To NIE jest "
                "to samo — zadanie może codziennie kończyć się błędem (np. "
                "wysyłka do chmury bez remote'u crypt). Uruchom `backup zrzut` "
                "ręcznie i przeczytaj, na czym staje."
            )
        return "\n".join(linie)

    @property
    def komunikat(self) -> str:
        linie: list[str] = []
        if self.zadanie_w_systemie is True and self.zadanie_wlaczone is False:
            linie.append(_niewlaczony(self.nazwa_zadania, "pobrania"))
        elif self.zadanie_w_systemie is True:
            linie.append(f"Zadanie {self.nazwa_zadania}: zarejestrowane w systemie.")
        elif self.zadanie_w_systemie is False:
            linie.append(
                f"Zadanie {self.nazwa_zadania}: NIE MA GO {self._gdzie}."
            )
        else:
            linie.append(
                f"Zadanie {self.nazwa_zadania}: nie udało się zapytać systemu "
                f"({self._sprawdz_recznie})."
            )

        if self.ostatni_wynik_pulla is not None:
            linie.append(
                f"Ostatni wynik zadania wg Harmonogramu: "
                f"{self.ostatni_wynik_pulla} {_opis_wyniku(self.ostatni_wynik_pulla)}."
            )

        if self.ostatni_udany_pull is None:
            linie.append("Udane pobranie z KSeF: NIGDY.")
        else:
            linie.append(
                f"Ostatnie udane pobranie z KSeF: "
                f"{self.ostatni_udany_pull:%Y-%m-%d %H:%M} UTC "
                f"({self.dni_bez_pobrania} dni temu)."
            )

        if self.trwa:
            linie.append(f"Pobieranie trwa od {self.ostatni_start_pulla:%H:%M} UTC.")
        if self.przerwany:
            linie.append(
                "OSTATNI PULL SIĘ NIE DOKOŃCZYŁ — zaczął się "
                f"{self.ostatni_start_pulla:%Y-%m-%d %H:%M} UTC i nie ma "
                "wpisu o zakończeniu. Uruchom `ksef pull` ręcznie i "
                "sprawdź, na czym staje."
            )

        if self.w_porzadku:
            linie.append("Automat działa — sprawdzone w dzienniku, nie założone.")
        elif self.zadanie_w_systemie is not True:
            linie.append(
                "Zarejestruj zadanie poleceniem z `harmonogram pokaz`, "
                "a potem uruchom je raz ręcznie."
            )
            if (
                self.zadanie_w_systemie is False
                and self.dni_bez_pobrania is not None
                and self.dni_bez_pobrania <= PROG_MILCZENIA_DNI
            ):
                linie.append("Pobrania są, ale same się nie powtórzą.")
        elif (
            not self.przerwany
            and self.zadanie_wlaczone is not False
            and not self.trwa
            and self.ostatni_wynik_pulla not in _KODY_NIE_BLAD
        ):
            linie.append(
                "Zadanie istnieje, ale faktury się nie pobierają. To NIE "
                "jest to samo — zadanie może codziennie kończyć się "
                "błędem. Uruchom `ksef pull` ręcznie i przeczytaj, co "
                "odpowiada KSeF."
            )
        return "\n".join(linie)


def _niewlaczony(nazwa: str, czego: str) -> str:
    """Timer jest w systemie, ale nie włączony: bez `enable` nie odpali się po restarcie.

    `czego` nazywa to, co timer ma robić (pobieranie albo kopia), bo ten sam komunikat
    idzie dla obu timerów."""
    return (
        f"Zadanie {nazwa}: zainstalowane, ale NIE WŁĄCZONE — timer nie uruchomi "
        f"{czego} sam. Włącz: systemctl enable --now {nazwa}.timer"
    )


def _czas(wartosc: str | None) -> datetime | None:
    """Znacznik z `dziennik_zdarzen` jest w UTC (SQLite `now`), z
    literalnym `Z` na końcu."""
    if not wartosc:
        return None
    try:
        return datetime.fromisoformat(wartosc)
    except ValueError:
        return None


def _ostatnie(conn: sqlite3.Connection, operacja: str) -> datetime | None:
    wiersz = conn.execute(
        "SELECT max(ts) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)
    ).fetchone()
    return _czas(wiersz[0] if wiersz else None)


@dataclass(frozen=True)
class WynikZadaniaSystemu:
    """Co Harmonogram Windows mówi o JEDNYM zadaniu."""

    #: `None` znaczy „nie udało się zapytać", nie „nie ma".
    istnieje: bool | None
    #: Kod z pola „Last Result"/„Ostatni wynik". `None` znaczy „nie
    #: odczytano" — bo nie pytano, bo `schtasks` nie ma, albo bo w
    #: wyjściu nie było takiego pola (zadanie nigdy nie uruchomione na
    #: części wersji Windows).
    ostatni_wynik: int | None = None
    #: Który system odpowiadał: `SYSTEM_SCHTASKS`, `SYSTEM_SYSTEMD` albo
    #: `""` (odpowiedź wstrzyknięta, systemu nie pytano).
    system: str = ""
    #: Timer włączony (`UnitFileState=enabled` i `ActiveState=active`). `None`
    #: dla Harmonogramu Windows i dla odpowiedzi bez pytania systemu.
    wlaczony: bool | None = None


#: Etykiety pola „ostatni wynik" w `schtasks /FO LIST /V`. Wyjście
#: `schtasks` jest tłumaczone na język systemu, a na części maszyn
#: nagłówki wychodzą po ANGIELSKU — `Last Result: 0` — mimo że komunikaty
#: błędów idą po polsku w cp852. Wariant polski jest tu z rozpędu tej
#: samej niepewności: skoro język wyjścia nie jest przewidywalny, obie
#: etykiety muszą być rozpoznawane, a nieznana trzecia ma dać `None`
#: („nie wiem"), nie `0` („sukces").
_ETYKIETY_OSTATNIEGO_WYNIKU = ("last result", "ostatni wynik", "ostatni_wynik")


def _ostatni_wynik_z_listy(wyjscie: bytes) -> int | None:
    """Kod ostatniego uruchomienia z wyjścia `schtasks /FO LIST /V`.

    Bajty, nie `text=True` — z tego samego powodu co w `zapytaj_schtasks`:
    `schtasks` na polskim Windowsie pisze w cp852, a `text=True` przewraca
    się na tym cicho. Dekodowanie idzie z `errors="replace"`, bo szukamy
    wyłącznie ASCII-owej etykiety i cyfr; żaden polski znak w innym
    wierszu nie ma prawa zepsuć odczytu.

    Nieznany układ wyjścia daje `None`, nigdy `0`. `0` znaczy „ostatnie
    uruchomienie się udało" i zmyślone byłoby dokładnie tym fałszywym
    zielonym, który cały ten moduł ma likwidować."""
    tekst = wyjscie.decode("cp852", errors="replace")
    for linia in tekst.splitlines():
        etykieta, rozdzielnik, wartosc = linia.partition(":")
        if not rozdzielnik:
            continue
        if not any(e in etykieta.strip().lower() for e in _ETYKIETY_OSTATNIEGO_WYNIKU):
            continue
        try:
            return int(wartosc.strip())
        except ValueError:
            return None
    return None


def zapytaj_schtasks_szczegoly(nazwa: str) -> WynikZadaniaSystemu:
    """Istnienie zadania ORAZ kod jego ostatniego uruchomienia.

    Drugie pytanie jest tu dlatego, że pierwsze nie wystarcza: zadanie
    zarejestrowane, które co noc kończy się błędem, odpowiada na `/Query`
    kodem 0 tak samo jak zadanie działające. Dziennik zdarzeń rozstrzyga
    lepiej (bo mówi o SKUTKU, nie o uruchomieniu), ale milczy też wtedy,
    gdy program w ogóle nie wystartował — i wtedy „Last Result" jest
    jedynym śladem, że system próbował.

    Wyłącznie odczyt (`/Query`) — program nie zakłada, nie zmienia i nie
    kasuje zadań systemowych."""
    try:
        wynik = subprocess.run(
            ["schtasks", "/Query", "/TN", nazwa, "/FO", "LIST", "/V"],
            capture_output=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return WynikZadaniaSystemu(istnieje=None, system=SYSTEM_SCHTASKS)
    if wynik.returncode != 0:
        return WynikZadaniaSystemu(istnieje=False, system=SYSTEM_SCHTASKS)
    return WynikZadaniaSystemu(
        istnieje=True,
        ostatni_wynik=_ostatni_wynik_z_listy(wynik.stdout),
        system=SYSTEM_SCHTASKS,
    )


def zapytaj_schtasks(nazwa: str) -> bool | None:
    """Czy zadanie o nazwie `nazwa` istnieje w Harmonogramie Windows.

    Nazwa jest parametrem WYMAGANYM, bez wartości domyślnej: domyślna
    znaczyłaby pytanie o zadanie jakiegoś podmiotu przy pracy w imieniu
    innego, czyli dokładnie ten cichy fałszywy zielony, który ta zmiana
    likwiduje.

    Wyłącznie odczyt (`/Query`) — program nie zakłada, nie zmienia i nie
    kasuje zadań systemowych. Brak `schtasks` (inny system, okrojony
    obraz Windows) daje `None`, a nie `False`: „nie wiem" i „nie ma"
    prowadzą do dwóch różnych działań właściciela.

    Wyjście czytane jest jako BAJTY, bez dekodowania. `schtasks` na
    polskim Windowsie pisze w cp852 (`Nie można odnaleźć określonego
    pliku.`), a `text=True` przewraca się na tym cicho — zmierzone tutaj,
    nie założone.

    Rozstrzyga wyłącznie kod wyjścia. Treść komunikatu jest
    przetłumaczona na język systemu, więc dopasowanie po słowach działa
    tylko na maszynie, na której się je pisało. Kosztem jest to, że
    odmowa dostępu wygląda tu tak samo jak brak zadania — i tak, i tak
    właściciel musi zajrzeć do Harmonogramu."""
    try:
        wynik = subprocess.run(
            ["schtasks", "/Query", "/TN", nazwa],
            capture_output=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return wynik.returncode == 0


def _wlasciwosci_systemctl(wyjscie: bytes) -> list[dict[str, str]]:
    """Bloki `KLUCZ=wartość` z `systemctl show` dla kilku jednostek, w
    kolejności jednostek z wiersza poleceń (bloki rozdziela pusta linia).

    Bajty dekodowane jako UTF-8 z `errors="replace"`: szukamy wyłącznie
    ASCII-owych nazw właściwości i wartości."""
    bloki: list[dict[str, str]] = []
    biezacy: dict[str, str] = {}
    for linia in wyjscie.decode("utf-8", errors="replace").splitlines():
        if not linia.strip():
            if biezacy:
                bloki.append(biezacy)
                biezacy = {}
            continue
        klucz, rozdzielnik, wartosc = linia.partition("=")
        if rozdzielnik:
            biezacy[klucz.strip()] = wartosc.strip()
    if biezacy:
        bloki.append(biezacy)
    return bloki


def _wynik_systemd(timer: dict[str, str], usluga: dict[str, str]) -> WynikZadaniaSystemu:
    """Rozstrzygnięcie z właściwości timera i jego usługi.

    Istnienie: `LoadState=loaded` timera to „jest”, `not-found` to „nie
    ma”, każdy inny stan (`masked`, `error`, brak pola) to „nie wiem”.

    Ostatni wynik: `None`, dopóki timer nigdy nie wystartował
    (`LastTriggerUSec` puste albo `n/a`). Potem `0` wyłącznie przy
    `Result=success` usługi, która biegła od startu systemu (`ExecMainStartTimestamp`).
    Po restarcie `Result` i `ExecMainStatus` wracają do wartości domyślnych, więc
    usługa, która nie biegła w tym uruchomieniu, daje `None`, nie `0`; niezerowy `ExecMainStatus` idzie wprost, a
    porażka bez kodu (np. `Result=timeout`, sygnał) daje `None`, bo `0`
    byłoby zmyślonym sukcesem — ta sama zasada co przy `schtasks`."""
    stan = timer.get("LoadState", "")
    if stan == "not-found":
        return WynikZadaniaSystemu(istnieje=False, system=SYSTEM_SYSTEMD)
    if stan != "loaded":
        return WynikZadaniaSystemu(istnieje=None, system=SYSTEM_SYSTEMD)
    wlaczony = timer.get("UnitFileState") == "enabled" and timer.get("ActiveState") == "active"
    if timer.get("LastTriggerUSec", "") in ("", "n/a", "0"):
        return WynikZadaniaSystemu(istnieje=True, system=SYSTEM_SYSTEMD, wlaczony=wlaczony)
    ostatni: int | None = None
    biegla = usluga.get("ExecMainStartTimestamp", "") not in ("", "n/a")
    if not biegla:
        ostatni = None
    elif usluga.get("Result") == "success":
        ostatni = 0
    else:
        try:
            kod = int(usluga.get("ExecMainStatus", ""))
        except ValueError:
            kod = 0
        ostatni = kod if kod != 0 else None
    return WynikZadaniaSystemu(
        istnieje=True, ostatni_wynik=ostatni, system=SYSTEM_SYSTEMD, wlaczony=wlaczony
    )


def zapytaj_systemd_szczegoly(nazwa: str) -> WynikZadaniaSystemu:
    """Istnienie timera `<nazwa>.timer` i wynik ostatniego biegu jego
    usługi `<nazwa>.service` — odpowiednik `zapytaj_schtasks_szczegoly`
    dla `[harmonogram] system = "systemd"`.

    Wyłącznie odczyt (`systemctl show`), wyjście jako BAJTY. Brak
    `systemctl` albo kod wyjścia różny od zera to „nie udało się
    zapytać” (`None`), nie „nie ma”: `systemctl show` dla nieznanej
    jednostki kończy się zerem i mówi `LoadState=not-found`."""
    try:
        wynik = subprocess.run(
            [
                "systemctl",
                "show",
                f"{nazwa}.timer",
                f"{nazwa}.service",
                "-p",
                "LoadState,UnitFileState,ActiveState,LastTriggerUSec,NextElapseUSec,"
                "Result,ExecMainStatus,ExecMainStartTimestamp",
            ],
            capture_output=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return WynikZadaniaSystemu(istnieje=None, system=SYSTEM_SYSTEMD)
    if wynik.returncode != 0:
        return WynikZadaniaSystemu(istnieje=None, system=SYSTEM_SYSTEMD)
    bloki = _wlasciwosci_systemctl(wynik.stdout)
    if len(bloki) != 2:
        return WynikZadaniaSystemu(istnieje=None, system=SYSTEM_SYSTEMD)
    return _wynik_systemd(bloki[0], bloki[1])


def zapytaj_szczegoly_zadania(cfg: Konfiguracja, nazwa: str) -> WynikZadaniaSystemu:
    """`zapytaj_schtasks_szczegoly` albo `zapytaj_systemd_szczegoly` —
    według `[harmonogram] system` (brak klucza to odmowa)."""
    if system_harmonogramu(cfg) == SYSTEM_SYSTEMD:
        return zapytaj_systemd_szczegoly(nazwa)
    return zapytaj_schtasks_szczegoly(nazwa)


def wysylka_kopii_wymagana(cfg: Konfiguracja) -> bool:
    """Czy podmiot ma aktywny cel kopii poza komputerem. Bez takiego celu brak
    wysyłki nie jest zaległością, tylko konfiguracją."""
    return any(cel.aktywny for cel in core_backup.cele_backupu(cfg))


def _pole_dziennika(tekst: str | None, klucz: str) -> str | None:
    """Tekst `klucz` z `dane_po` wpisu dziennika, albo `None`, gdy go nie ma lub ma zły kształt."""
    dane = json.loads(tekst) if tekst else None
    wartosc = dane.get(klucz) if isinstance(dane, dict) else None
    return wartosc if isinstance(wartosc, str) else None


def _nazwa_ostatniego_zrzutu(conn: sqlite3.Connection) -> str | None:
    """Plik najnowszego zrzutu z `backup_zrzut` (`dane_po.plik`). Wpisy bez nazwy pliku są pomijane."""
    wiersze = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ? ORDER BY id DESC",
        (OPERACJA_ZRZUTU,),
    ).fetchall()
    for (tekst,) in wiersze:
        plik = _pole_dziennika(tekst, "plik")
        if plik is not None:
            return plik
    return None


def _nazwy_wyslanych_zrzutow(conn: sqlite3.Connection) -> set[str]:
    """Nazwy zrzutów z wpisów `backup_wyslij` (`dane_po.zrzut`). Wpisy bez nazwy są pomijane."""
    wiersze = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = ?", ("backup_wyslij",)
    ).fetchall()
    nazwy: set[str] = set()
    for (tekst,) in wiersze:
        zrzut = _pole_dziennika(tekst, "zrzut")
        if zrzut is not None:
            nazwy.add(zrzut)
    return nazwy


def stan_automatu(
    conn: sqlite3.Connection,
    *,
    teraz: datetime,
    nazwa_zadania_podmiotu: str,
    zapytaj_system: Callable[[], bool | None] | None = None,
    nazwa_zadania_backupu_podmiotu: str = "",
    zapytaj_szczegoly: Callable[[str], WynikZadaniaSystemu] | None = None,
    wysylka_wymagana: bool = False,
) -> StanAutomatu:
    """Stan obu automatów: system + dziennik zdarzeń.

    `nazwa_zadania_podmiotu` (z `nazwa_zadania(cfg)`) jest wymagana i
    idzie do `schtasks` — bez niej ekran drugiego podmiotu pokazywałby
    zielony automat pierwszego.

    `nazwa_zadania_backupu_podmiotu` jest OPCJONALNA i puste znaczy „o
    backup systemu nie pytamy" — pola backupu wracają wtedy jako `None`,
    a dziennik i tak jest czytany, bo czytanie dziennika nie kosztuje
    procesu. Domyślnie puste, żeby wołający, którzy pytają wyłącznie o
    KSeF (`ostrzezenie_dla_pulpitu`, `uslugi.diagnostyka`), nie zaczęli
    nagle uruchamiać drugiego `schtasks` na każdym odświeżeniu ekranu.

    `zapytaj_szczegoly` (wstrzykiwane w testach) dostaje NAZWĘ zadania i
    zwraca `WynikZadaniaSystemu`; użyte, gdy podano — także dla pulla,
    żeby `ostatni_wynik_pulla` w ogóle miał skąd się wziąć. `zapytaj_
    system` zostaje dla wołających, którzy pytają tylko o istnienie."""
    if zapytaj_szczegoly is not None:
        szczegoly_pulla = zapytaj_szczegoly(nazwa_zadania_podmiotu)
    elif zapytaj_system is not None:
        szczegoly_pulla = WynikZadaniaSystemu(istnieje=zapytaj_system())
    else:
        szczegoly_pulla = WynikZadaniaSystemu(
            istnieje=zapytaj_schtasks(nazwa_zadania_podmiotu), system=SYSTEM_SCHTASKS
        )

    if not nazwa_zadania_backupu_podmiotu:
        szczegoly_backupu = WynikZadaniaSystemu(istnieje=None)
    elif zapytaj_szczegoly is not None:
        szczegoly_backupu = zapytaj_szczegoly(nazwa_zadania_backupu_podmiotu)
    else:
        szczegoly_backupu = zapytaj_schtasks_szczegoly(nazwa_zadania_backupu_podmiotu)

    ostatni_koniec = _ostatnie(conn, "ksef_pull_koniec")
    ostatni_start = _ostatnie(conn, "ksef_pull_start")
    ostatni_backup = _ostatnie(conn, OPERACJA_ZRZUTU)

    ostatnia_wysylka = _ostatnie(conn, "backup_wyslij")
    nieudana_wysylka = _ostatnie(conn, "backup_wyslij.nieudana")

    # Zaległość po NAZWIE najnowszego zrzutu, nie po czasie: wysyłka STARSZEGO zrzutu,
    # zrobiona po nowszym, nie wysyła nowszego. Wpis bez nazwy pliku (starszy format)
    # nie wchodzi do porównania.
    ostatni_zrzut = _nazwa_ostatniego_zrzutu(conn)
    zalegla = (
        wysylka_wymagana
        and ostatni_zrzut is not None
        and ostatni_zrzut not in _nazwy_wyslanych_zrzutow(conn)
    )
    dni = None if ostatni_koniec is None else (teraz - ostatni_koniec).days
    dni_backupu = None if ostatni_backup is None else (teraz - ostatni_backup).days
    trwa = False
    przerwany = False
    if ostatni_start is not None and (ostatni_koniec is None or ostatni_start > ostatni_koniec):
        if teraz - ostatni_start < PULL_TRWA_DO:
            trwa = True
        else:
            przerwany = True

    return StanAutomatu(
        nazwa_zadania=nazwa_zadania_podmiotu,
        zadanie_w_systemie=szczegoly_pulla.istnieje,
        ostatni_udany_pull=ostatni_koniec,
        ostatni_start_pulla=ostatni_start,
        dni_bez_pobrania=dni,
        przerwany=przerwany,
        trwa=trwa,
        nazwa_zadania_backupu=nazwa_zadania_backupu_podmiotu,
        zadanie_backupu_w_systemie=szczegoly_backupu.istnieje,
        ostatni_udany_backup=ostatni_backup,
        dni_bez_backupu=dni_backupu,
        wysylka_kopii_nieudana=nieudana_wysylka is not None
        and (ostatnia_wysylka is None or nieudana_wysylka > ostatnia_wysylka),
        ostatni_wynik_pulla=szczegoly_pulla.ostatni_wynik,
        ostatni_wynik_backupu=szczegoly_backupu.ostatni_wynik,
        system_zadania=szczegoly_pulla.system,
        zadanie_wlaczone=szczegoly_pulla.wlaczony,
        zadanie_backupu_wlaczone=szczegoly_backupu.wlaczony,
        wysylka_kopii_wymagana=wysylka_wymagana,
        wysylka_kopii_zalegla=zalegla,
    )


def ostrzezenie_dla_pulpitu(
    conn: sqlite3.Connection, *, teraz: datetime
) -> str | None:
    """Jedno zdanie na pulpit, albo `None`, gdy automat chodzi.

    Systemu tu się NIE pyta. Pulpit odświeża się przy każdym wejściu na
    ekran, a `schtasks` to uruchomienie procesu — okno zamarłoby na
    ułamek sekundy przy każdym kliknięciu. Milczenie dziennika i tak
    rozstrzyga samo: zadanie może istnieć i codziennie się wywalać."""
    # Nazwa zadania jest tu pusta ŚWIADOMIE: systemu się nie pyta i
    # `StanAutomatu.komunikat` (jedyne miejsce, które ją renderuje) nie
    # jest tu czytany. Puste znaczy „nie pytano", nie „nie wiadomo, czyje".
    stan = stan_automatu(
        conn, teraz=teraz, nazwa_zadania_podmiotu="", zapytaj_system=lambda: None
    )
    if stan.przerwany:
        return (
            "Pobieranie faktur z KSeF przerwało się w trakcie — uruchom "
            "`ksef pull` i sprawdź, na czym staje."
        )
    if stan.trwa and stan.ostatni_udany_pull is None:
        return f"Pobieranie trwa od {stan.ostatni_start_pulla:%H:%M} UTC."
    if stan.ostatni_udany_pull is None:
        return (
            "Faktury kosztowe NIGDY nie były pobrane z KSeF. Niepobrana "
            "faktura to nieodliczony VAT i niezaksięgowany koszt."
        )
    if not stan.w_porzadku:
        return (
            f"Faktury kosztowe nie pobrały się od {stan.dni_bez_pobrania} dni "
            f"(ostatnio {stan.ostatni_udany_pull:%Y-%m-%d})."
        )
    return None


#: Nazwa konsolowego EXE w pakiecie Windows; to samo co domyślne `PAKIET_CLI` w
#: `packaging/windows/eliczydlo.spec`.
NAZWA_EXE_CLI = "eliczydlo.exe"


def _program_zadania(python: Path | None) -> tuple[Path, str]:
    """Interpreter zadania i to, co w `argumenty` stoi przed poleceniem CLI.

    Zwykle interpreter to `sys.executable` (albo jawny `python`), a argumenty zaczynają się od
    `-m eliczydlo`. Pod PyInstallerem `sys.executable` to sam program CLI (albo okno), więc
    `-m eliczydlo` dałby argparse kod 2 i zadanie nigdy nie pobrałoby faktur ani nie zrobiło kopii.
    Wtedy zadanie wskazuje konsolowy `eliczydlo.exe` obok: `eliczydlo-okno.exe` nie ma konsoli,
    więc zadanie otworzyłoby okno zamiast wykonać polecenie. Jawny `python` idzie zawsze jako
    interpreter."""
    if python is None and getattr(sys, "frozen", False):
        return Path(sys.executable).with_name(NAZWA_EXE_CLI), ""
    return python or Path(sys.executable), "-m eliczydlo "


def polecenie_rejestracji(
    cfg: Konfiguracja,
    *,
    godzina: str = "07:00",
    srodowisko: str | None = None,
    python: Path | None = None,
) -> str:
    """Gotowe polecenie PowerShell rejestrujące dzienny `ksef pull`.

    Ścieżki są brane z TEJ instalacji (`sys.executable`, plik config.toml
    i katalog TEGO podmiotu), nie z przykładu — komenda przepisana z
    dokumentacji po przeniesieniu katalogu wskazuje nieistniejący
    interpreter i zadanie codziennie kończy się błędem, którego nikt nie
    ogląda.

    Trzy rzeczy niosą tu podmiot:

    1. `-TaskName` z NIP-em, więc rejestracja dla drugiego podmiotu nie
       nadpisuje zadania pierwszego;
    2. `--config` z jawną ścieżką do `config.toml` TEGO podmiotu.
       Poprzednia wersja polecenia nie niosła ani `--config`, ani
       `ELICZYDLO_CONFIG`, więc obie rejestracje pobierałyby faktury do
       tej samej bazy — czwartym szczeblem pierwszeństwa `core.config.
       wczytaj`, czyli szukaniem w górę od katalogu pakietu;
    3. `-WorkingDirectory` katalogu podmiotu, nie katalogu pakietu.

    Ścieżka configu idzie w podwójnym cudzysłowie WEWNĄTRZ
    pojedynczo cytowanego `-Argument`: katalog podmiotu potrafi mieć
    spację w nazwie (ma ją instalacja właściciela), a bez cudzysłowu
    argparse zobaczyłby dwa argumenty i zadanie codziennie kończyłoby się
    błędem parsera.

    **Decyzja (los starego zadania).** Program NIE przemianowuje
    istniejącego `EliczydloKsefPull` — ta sama zasada, dla której cały
    ten moduł czyta system wyłącznie `/Query`: program nie zakłada, nie
    zmienia i nie kasuje zadań systemowych. Automatyczne przemianowanie
    znaczyłoby cichą zmianę czegoś, co działa, i to spoza programu.
    Zamiast tego polecenie niesie komentarz z gotową komendą
    wyrejestrowania, żeby ryzykiem nie było „właściciel o tym nie wie",
    tylko świadoma decyzja.

    Przy `[harmonogram] system = "systemd"` zamiast PowerShella wychodzi
    wskazówka do `deploy/instaluj.sh` i polecenie włączenia timera
    (`_blok_systemd`); jednostek nie wypisujemy."""
    interpreter, prefiks = _program_zadania(python)
    argumenty = f'{prefiks}--config "{cfg.plik_config}" ksef pull --raport'
    if srodowisko:
        argumenty += f" --srodowisko {srodowisko}"

    if system_harmonogramu(cfg) == SYSTEM_SYSTEMD:
        return _blok_systemd(nazwa_zadania(cfg))
    return (
        f"# Stare, jednopodmiotowe zadanie {NAZWA_ZADANIA_SPRZED_PODZIALU} (jeśli je masz)\n"
        f"# wyrejestruj sam — program nie rusza zadań systemowych:\n"
        f"#   Unregister-ScheduledTask -TaskName '{NAZWA_ZADANIA_SPRZED_PODZIALU}'\n"
        + _blok_powershell(
            cfg,
            nazwa=nazwa_zadania(cfg),
            argumenty=argumenty,
            godzina=godzina,
            opis=(
                "Codzienne pobranie faktur zakupowych z KSeF "
                f"({cfg.firma_nip})"
            ),
            interpreter=interpreter,
        )
    )


def _blok_powershell(
    cfg: Konfiguracja,
    *,
    nazwa: str,
    argumenty: str,
    godzina: str,
    opis: str,
    interpreter: Path,
) -> str:
    """Linijki PowerShella wspólne dla obu zadań.

    Wydzielone, bo od tej zmiany zadania są dwa, a rozjazd między nimi
    byłby niewidoczny: zadanie zarejestrowane bez `-WorkingDirectory`
    albo bez cudzysłowu wokół ścieżki configu wygląda na liście
    Harmonogramu dokładnie tak samo jak poprawne i dopiero codziennie
    kończy się błędem, którego nikt nie ogląda.

    Ścieżka configu idzie w podwójnym cudzysłowie WEWNĄTRZ pojedynczo
    cytowanego `-Argument`: katalog podmiotu potrafi mieć spację w nazwie
    (ma ją instalacja właściciela), a bez cudzysłowu argparse zobaczyłby
    dwa argumenty.

    Ustawienia zadania są potrzebne, bo domyślne wartości Harmonogramu gubią
    bieg: bez `-StartWhenAvailable` bieg z godziny, kiedy komputer był
    wyłączony, nie jest nadrabiany, a bez `-AllowStartIfOnBatteries` zadanie
    na baterii nie startuje wcale (laptop z kopią nocną)."""
    return (
        f"$akcja = New-ScheduledTaskAction -Execute '{interpreter}' `\n"
        f"    -Argument '{argumenty}' `\n"
        f"    -WorkingDirectory '{cfg.katalog_glowny}'\n"
        f"$wyzwalacz = New-ScheduledTaskTrigger -Daily -At {godzina}\n"
        "$ustawienia = New-ScheduledTaskSettingsSet -StartWhenAvailable "
        "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries\n"
        f"Register-ScheduledTask -TaskName '{nazwa}' "
        f"-Action $akcja -Trigger $wyzwalacz -Settings $ustawienia `\n"
        f"    -Description '{opis}'"
    )


def _blok_systemd(nazwa: str) -> str:
    """Wskazówka zamiast treści jednostek dla `[harmonogram] system = "systemd"`.

    Jednostki `<nazwa>.service` i `<nazwa>.timer` tworzy `deploy/instaluj.sh`
    z `deploy/systemd/`, z utwardzeniem: sieć tylko przez proxy, `IPAddressDeny`,
    poświadczenia. Program ich nie wypisuje, bo wydruk zamiennika bez tego
    utwardzenia nadpisałby je w `/etc/systemd/system`. Godzinę i środowisko
    ustawia deploy, a nie flagi tego polecenia."""
    return (
        f"# Jednostki {nazwa}.service i {nazwa}.timer tworzy deploy/instaluj.sh z deploy/systemd/\n"
        "# (utwardzone: sieć tylko przez proxy, IPAddressDeny, poświadczenia). Zamiennika nie\n"
        "# wypisujemy: nadpisałby te jednostki bez utwardzenia.\n"
        "# Ta wskazówka dotyczy SERWERA: instaluj.sh to instalator serwera. Na stanowisku z Linuksem\n"
        "# automat nie jest obsługiwany, więc jednostki i timer zakładasz i włączasz ręcznie.\n"
        "# Godzinę i środowisko ustawia deploy; --godzina, --srodowisko, --godzina-backup i\n"
        "# --backup-bez-wysylki przy systemd nie działają.\n"
        "# Gdy `harmonogram sprawdz` pisze, że zadania nie ma, uruchom deploy/instaluj.sh\n"
        "# (po założeniu configu podmiotu). Potem włącz timer:\n"
        f"systemctl daemon-reload && systemctl enable --now {nazwa}.timer"
    )


def polecenie_rejestracji_backupu(
    cfg: Konfiguracja,
    *,
    godzina: str = GODZINA_BACKUPU_DOMYSLNA,
    wyslij: bool = True,
    python: Path | None = None,
) -> str:
    """Gotowe polecenie PowerShell rejestrujące nocny `backup zrzut`.

    Ta sama zasada co przy pullu: program NIE rejestruje
    zadania sam — drukuje komendę, a rejestruje właściciel. Zmiana
    ustawień systemu nie jest skutkiem ubocznym polecenia księgowego.

    `--wyslij` jest domyślnie WŁĄCZONE, bo kopia leżąca na tym samym
    dysku co oryginał nie chroni przed awarią dysku. Ale zadanie z
    `--wyslij` zarejestrowane PRZED założeniem remote'u `gdrive-crypt`
    kończy się błędem co noc, a codzienny błąd uczy ignorowania błędów —
    stąd `wyslij=False` dla instalacji, w której remote'u jeszcze nie ma.
    Sprawdzić: `rclone listremotes` musi pokazać `gdrive-crypt:`.

    Godzina domyślna 03:00, czyli dwie godziny przed `ksef pull` — kopia
    ma być sprzed pobrania nowych faktur, a nie w jego trakcie."""
    interpreter, prefiks = _program_zadania(python)
    argumenty = f'{prefiks}--config "{cfg.plik_config}" backup zrzut'
    if wyslij:
        argumenty += " --wyslij"
    if system_harmonogramu(cfg) == SYSTEM_SYSTEMD:
        return _blok_systemd(nazwa_zadania_backupu(cfg))
    return _blok_powershell(
        cfg,
        nazwa=nazwa_zadania_backupu(cfg),
        argumenty=argumenty,
        godzina=godzina,
        opis=f"Nocna kopia zapasowa księgi ({cfg.firma_nip})",
        interpreter=interpreter,
    )
