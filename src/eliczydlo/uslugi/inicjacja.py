"""Procedura startu nowego podmiotu.

Do tej pory baza podmiotu powstawała PRZEZ SKUTEK UBOCZNY: `sqlite3.
connect` tworzy plik przy samym otwarciu, więc pierwsze uruchomienie
CLI albo okna zakładało bazę, migrowało ją i zapisywało właściciela — a
katalogu, `config.toml` i decyzji o tym, gdzie to wszystko ma stać, nie
robił nikt. Dla jednego podmiotu było to niewidoczne, bo stało się raz.
(„podpięcie zarejestrowanej spółki ma
być czynnością konfiguracyjną, nie projektem") czyni z tego rdzeń toru.

Co ta procedura robi, w kolejności: sprawdza, że wolno (NIP, wolny
katalog, brak configu NADRZĘDNEGO), zakłada katalog, pisze `config.toml`
z szablonu, otwiera i migruje świeżą bazę, zapisuje w niej właściciela,
zostawia w jej dzienniku zdarzeń ślad założenia i dopisuje podmiot do
rejestru (`uslugi.rejestr_podmiotow`).

Czego NIE robi i robić nie będzie: nie składa wniosku o certyfikat KSeF,
nie składa VAT-R, nie rejestruje zadania w Harmonogramie Windows, nie
zgaduje adresu siedziby ani kodu urzędu skarbowego. To są czynności
właściciela wobec urzędów i systemu — program je WYPISUJE
(`WynikZalozenia.czynnosci_wlasciciela`), z gotowymi ścieżkami i
poleceniami, i na tym kończy swoją rolę. Wypisanie listy, której nikt nie
wykonał, jest uczciwe; wykonanie połowy z nich po cichu nie jest.
"""

from __future__ import annotations

import os
import shutil
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from eliczydlo.bledy import InicjacjaError, KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.core import sekrety as core_sekrety
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi import harmonogram, podmiot as uslugi_podmiot, wejscie
from eliczydlo.uslugi import rejestr_podmiotow

__all__ = [
    "WynikZalozenia",
    "SZABLON_CONFIG",
    "braki_konfiguracji",
    "normalizuj_nip",
    "zaloz_podmiot",
    "zbuduj_config",
]


#: Szablon `config.toml` nowego podmiotu.
#:
#: Trzy rzeczy są tu decyzjami, nie kopią pliku właściciela:
# 1. `[sekrety] katalog` jest WZGLĘDNY. Po katalog sekretów jest
#:    rozwijany wobec katalogu z `config.toml`, więc ścieżka względna daje
#:    nowemu podmiotowi własne sekrety bez żadnej dodatkowej decyzji.
#:    Właściciel może wskazać katalog wspólny (`--sekrety`) — dostanie w
#:    nim podkatalog swojego NIP-u, też bez kolizji.
#: 2. Pola, których program nie ma prawa zgadnąć, są PUSTE i opisane jako
#:    DO UZUPEŁNIENIA — `core.config` odmawia je zwrócić, dopóki takie
#:    zostaną (pryncypium: brak danych to odmowa z instrukcją, nie zero).
#: 3. Backup jest NIEAKTYWNY. Cel w chmurze wymaga ręcznie założonego
#:    remote'u crypt (hasło crypt nie przechodzi przez ten program), więc
#:    „aktywny = true" w świeżym pliku obiecywałby kopie, których nie ma.
#: 4. Szablon ma DWIE GAŁĘZIE, sterowane `[firma] forma_prawna`. Osoba
#:    fizyczna ma cztery miejsca własne (`[podatnik]`, komentarz przy
#:    `[dzialalnosc] data_rozpoczecia`, `[podatki] nip_pracodawcow`, `[jpk]
#:    kwota_przychodu_<rok>`) — a spółka nie ma imienia, daty urodzenia,
#:    pozycji 1 KPiR ani danych autoryzujących osoby fizycznej. Miejsca,
#:    które się różnią, są tu PLACEHOLDERAMI `{{blok_*}}`, a nie `if`-ami
#:    rozsypanymi po funkcji zapisującej plik: dzięki temu widać w jednym
#:    miejscu, czym dokładnie różnią się dwa podmioty w chwili powstania.
SZABLON_CONFIG = """\
# Konfiguracja jawna podmiotu — wygenerowana przez `eliczydlo podmiot zaloz`.
# Nic tu nie jest sekretem: ścieżki i identyfikatory publiczne.
# Pola oznaczone DO UZUPEŁNIENIA są puste ŚWIADOMIE — program odmawia ich
# użycia (core.config), zamiast zgadywać wartość.

[firma]
nazwa = "{nazwa}"
nip = "{nip}"
# Forma prawna podmiotu — ustalona przy zakładaniu i
# NIEZMIENNA: nowa forma prawna to nowy podmiot, nowa baza, nowy wpis w
# rejestrze. Od niej zależy, czy podmiot prowadzi KPiR czy pełne księgi.
forma_prawna = "{forma_prawna}"
# Adres siedziby — używany w JPK_PKPiR (K_5B) dla wierszy księgi BEZ
# kontrahenta. DO UZUPEŁNIENIA.
adres = ""
# Siedziba w rozbiciu na pola AdresPol (JPK_KR_PD). Spółka uzupełnia wszystkie
# naraz; program nie zgaduje adresu. DO UZUPEŁNIENIA.
siedziba_wojewodztwo = ""
siedziba_powiat = ""
siedziba_gmina = ""
siedziba_miejscowosc = ""
siedziba_kod_pocztowy = ""
siedziba_nr_domu = ""
siedziba_ulica = ""
siedziba_nr_lokalu = ""
# Osoba dla dekretów bez własnej osoby (sprzed migracji 0182, JPK_KR_PD D_9). Nowe dekrety biorą osobę z `ksiegi osoba ustal`, więc pusta wartość nie blokuje zapisów.
osoba_odpowiedzialna = ""

{blok_tozsamosc}
[dzialalnosc]
{opis_daty_rozpoczecia}
data_rozpoczecia = {data_rozpoczecia}
pierwsza_sprzedaz_wystawiona = false
# Status VAT NA DZIŚ, nie docelowy. DO UZUPEŁNIENIA: program go nie zgaduje.
# Firma nowa wpisuje "niezarejestrowany" i zmienia na "czynny" dopiero PO
# przyjęciu VAT-R przez urząd; firma już czynna wpisuje "czynny" od razu.
status_vat = ""  # "niezarejestrowany" | "czynny"

{blok_rok_obrotowy}
[sciezki]
# Wszystkie ścieżki względne wobec katalogu z tym plikiem — dzięki temu
# drugi podmiot ma własne dane/, dane/eksport i 20_BIEZACE bez zmiany
# jednej linii kodu.
baza_danych = "dane/eliczydlo.db"
eksport = "dane/eksport"
biezace = "20_BIEZACE"

[baza]
# Czy okno i CLI migrują bazę przy otwarciu. `true` na komputerze
# właściciela; `false` na serwerze, gdzie migruje tylko
# `eliczydlo serwis migruj` (klucz wymagany, brak = odmowa).
migracja_przy_starcie = true

[harmonogram]
{blok_harmonogram}
[sekrety]
{blok_zrodlo_sekretow}# Certyfikat KSeF jest wydawany NA NIP, a token e-US należy do
# konkretnego podatnika. Ścieżka względna trzyma je w katalogu tego
# podmiotu; ścieżka bezwzględna (katalog wspólny) dostaje podkatalog NIP-u.
katalog = "{sekrety}"

[ksef]
srodowisko_domyslne = "test"

[ksef.srodowiska.test]
base_url = "https://api-test.ksef.mf.gov.pl/api/v2"

[ksef.srodowiska.prod]
base_url = "https://api.ksef.mf.gov.pl/api/v2"

[backup]
zrzuty_katalog_lokalny = "dane/backup"
rclone_exe = "rclone"
# Remote rclone typu `crypt` zakładany RĘCZNIE (`rclone config`) — hasło
# crypt nie przechodzi przez ten program. DO UZUPEŁNIENIA.
rclone_remote_crypt = ""

[[backup.cele]]
nazwa = "chmura"
typ = "cloud"
# Zrzuty i eksporty tego podmiotu trafiają pod segment jego NIP-u w tej
# ścieżce, więc jeden remote crypt obsługuje kilka firm bez mieszania.
sciezka = ""
szyfrowanie_wymagane = true
aktywny = false  # DO UZUPEŁNIENIA: włączyć po skonfigurowaniu remote'u crypt

{blok_podatki}
[jpk]
{blok_jpk_autoryzacja}
# Kod właściwego urzędu skarbowego (Naglowek/KodUrzedu) — zależy od adresu
# siedziby. DO UZUPEŁNIENIA (podatki.gov.pl/urzedy-skarbowe/).
kod_urzedu_skarbowego = ""
# Środowisko bramki e-Dokumenty MF: własne, nie dziedziczone z [ksef].
srodowisko_domyslne = "test"

[jpk.bramka]
# Hosty usługi e-Dokumenty MF (klient dopisuje ścieżki /api/Storage/...).
# Środowisko testowe potwierdzone swaggerem test-e-dokumenty.mf.gov.pl
# (5.8.0); produkcyjny host nazywa komunikat MF „Aktualizacja certyfikatu
# klucza publicznego do usługi e-dokumenty.mf.gov.pl (JPK, CUK, ALK)".
base_url_test = "https://test-e-dokumenty.mf.gov.pl"
base_url_prod = "https://e-dokumenty.mf.gov.pl"
"""


#: Cztery miejsca, w których `config.toml` osoby fizycznej i spółki mówią o
#: czym innym — jedno obok drugiego, żeby różnicę dało się przeczytać, a nie
#: wyśledzić. Klucze odpowiadają placeholderom w `SZABLON_CONFIG`.
#:
#: Spółka NIE DOSTAJE sekcji, których nie ma czym wypełnić: `[podatnik]`
#: (nie ma imienia ani daty urodzenia), `[podatki] nip_pracodawcow` (art. 9a
#: ust. 3 ustawy o PIT — dla spółki pojęcie bez desygnatu) i `[jpk]
#: kwota_przychodu_<rok>` (dane autoryzujące osoby fizycznej). Pusta sekcja
#: byłaby gorsza niż jej brak: wyglądałaby na pole do uzupełnienia.
#:
#: JDG nie dostaje `[spolka]` ani `[rok_obrotowy]` z tego samego powodu.
_BLOKI_SZABLONU: dict[str, dict[str, str]] = {
    "jdg": {
        "blok_tozsamosc": (
            "[podatnik]\n"
            "# Dane osoby fizycznej prowadzącej działalność — wymagane w Podmiot1/\n"
            "# OsobaFizyczna JPK_V7M. DO UZUPEŁNIENIA.\n"
            'imie = ""\n'
            'nazwisko = ""\n'
            'data_urodzenia = ""  # format YYYY-MM-DD\n'
            'email = ""\n'
        ),
        "opis_daty_rozpoczecia": (
            "# Data rozpoczęcia działalności — podana przy zakładaniu podmiotu.\n"
            "# Wyznacza datę remanentu początkowego (pozycja 1 KPIR) i początek\n"
            "# okresu pobierania faktur zakupowych z KSeF."
        ),
        "blok_rok_obrotowy": "",
        "blok_podatki": (
            "[podatki]\n"
            "# NIP-y obecnego i byłych pracodawców — art. 9a ust. 3 ustawy o PIT.\n"
            '# Pusta lista znaczy "żaden NIP nie jest jeszcze rozpoznany", nie "stop\n'
            '# wyłączony".\n'
            '# Każdy wpis to NIP w cudzysłowie, 10 cyfr, np. "1234563218". Inny zapis (napis zamiast listy, liczba) program odrzuca.\n'
            "nip_pracodawcow = []\n"
        ),
        "blok_jpk_autoryzacja": (
            "# Kwota przychodu z zeznania PIT za rok składania minus 2 — dane\n"
            "# autoryzujące do bramki JPK_V7M. Dla składania w {rok_skladania} r. to rok {rok_kwoty}.\n"
            "# DO UZUPEŁNIENIA (e-Urząd Skarbowy).\n"
            'kwota_przychodu_{rok_kwoty} = ""'
        ),
    },
    "sp_zoo": {
        "blok_tozsamosc": (
            "[spolka]\n"
            "# Numer KRS z postanowienia sądu rejestrowego. DO UZUPEŁNIENIA.\n"
            'krs = ""\n'
            "# Kapitał zakładowy z umowy spółki — pierwsza pozycja bilansu\n"
            "# otwarcia. DO UZUPEŁNIENIA.\n"
            'kapital_zakladowy = ""\n'
            "# Organ zatwierdzający sprawozdanie finansowe (zgromadzenie\n"
            "# wspólników). Program odnotowuje uchwałę, nie zastępuje jej.\n"
            'organ_zatwierdzajacy = "zgromadzenie wspólników"\n'
            "# Adres kontaktowy SPÓŁKI — wymagany w JPK_V7M (Podmiot1/\n"
            "# OsobaNiefizyczna/Email). Odpowiednik [podatnik] email z gałęzi\n"
            "# JDG: to on trafia do urzędu razem z deklaracją, więc nie wpisuj\n"
            "# tu prywatnego adresu wspólnika. DO UZUPEŁNIENIA.\n"
            'email = ""\n'
        ),
        "opis_daty_rozpoczecia": (
            "# Data rozpoczęcia działalności — podana przy zakładaniu podmiotu.\n"
            "# Wyznacza początek okresu pobierania faktur zakupowych z KSeF.\n"
            "# NIE wyznacza remanentu początkowego: spółka nie ma pozycji 1 KPIR,\n"
            "# tylko bilans otwarcia (sekcja [rok_obrotowy] niżej)."
        ),
        "blok_rok_obrotowy": (
            "[rok_obrotowy]\n"
            "# Rok obrotowy jako PARA DAT, nie liczba: pierwszy rok\n"
            "# obrotowy spółki zarejestrowanej w drugiej połowie roku wolno\n"
            "# połączyć z następnym, więc bywa dłuższy niż dwanaście miesięcy.\n"
            "# Program nie podejmuje tego wyboru za właściciela.\n"
            "poczatek = {data_rozpoczecia}\n"
            '# Koniec PIERWSZEGO roku obrotowego. DO UZUPEŁNIENIA — decyzja\n'
            "# właściciela, nie wyliczenie.\n"
            'koniec = ""  # format YYYY-MM-DD\n'
        ),
        "blok_podatki": (
            "# [podatki] nip_pracodawcow celowo NIE MA: art. 9a ust. 3 ustawy o PIT\n"
            "# dotyczy osoby fizycznej. Spółka rozlicza CIT — jego ewidencja\n"
            "# powstaje osobno, nie w tym pliku.\n"
        ),
        "blok_jpk_autoryzacja": (
            "# [jpk] kwota_przychodu_<rok> celowo NIE MA: to są dane autoryzujące\n"
            "# OSOBY FIZYCZNEJ do bramki JPK_V7M. Spółka autoryzuje się podpisem\n"
            "# kwalifikowanym albo pieczęcią, nie kwotą przychodu z PIT."
        ),
    },
    "sp_cywilna": {
        "blok_tozsamosc": (
            "# Spółka cywilna nie ma KRS ani kapitału zakładowego. Jej wspólnicy i udziały\n"
            "# wpisuje się poleceniem `spolka wspolnik dodaj` (albo w oknie i na stronie).\n"
            "# PIT płacą wspólnicy od swojej części dochodu, nie spółka.\n"
            "[spolka]\n"
            "# Adres kontaktowy SPÓŁKI cywilnej — wymagany w JPK_V7M (Podmiot1/\n"
            "# OsobaNiefizyczna/Email). Nie wpisuj tu prywatnego adresu wspólnika.\n"
            "# DO UZUPEŁNIENIA.\n"
            'email = ""\n'
        ),
        "opis_daty_rozpoczecia": (
            "# Data rozpoczęcia działalności — podana przy zakładaniu podmiotu.\n"
            "# Wyznacza datę remanentu początkowego (pozycja 1 KPIR) i początek\n"
            "# okresu pobierania faktur zakupowych z KSeF."
        ),
        "blok_rok_obrotowy": "",
        "blok_podatki": (
            "# [podatki] nip_pracodawcow celowo NIE MA: art. 9a ust. 3 ustawy o PIT dotyczy\n"
            "# osoby fizycznej, a PIT płacą wspólnicy.\n"
        ),
        "blok_jpk_autoryzacja": (
            "# [podatnik] i [jpk] kwota_przychodu_<rok> celowo NIE MA: JPK_PKPiR spółki\n"
            "# idzie pod NIP spółki (Podmiot1/OsobaNiefizyczna), bez danych osoby fizycznej."
        ),
    },
}


#: Wpisy zależne od platformy, na której zakłada się podmiot. Windows ma
#: Harmonogram zadań i DPAPI; pozostałe systemy (Linux) mają timery systemd
#: i poświadczenia systemd. Wartości idą ze stałych `harmonogram` i
#: `core.sekrety`, nie z napisów wpisanych tu ręcznie, więc zmiana stałej
#: zmienia też szablon.
_BLOKI_PLATFORMY: dict[str, dict[str, str]] = {
    "win32": {
        "blok_harmonogram": (
            "# Zakładany na Windows: zadania w tle (pobieranie faktur z KSeF,\n"
            "# kopie zapasowe) rejestruje Harmonogram zadań Windows.\n"
            f'system = "{harmonogram.SYSTEM_SCHTASKS}"\n'
        ),
        "blok_zrodlo_sekretow": (
            "# Zakładany na Windows: hasło do pliku .p12 szyfruje DPAPI konta\n"
            "# Windows, na którym podmiot założono. Odczyta je tylko to konto.\n"
            f'zrodlo = "{core_sekrety.ZRODLO_DPAPI}"\n'
        ),
    },
    "systemd": {
        "blok_harmonogram": (
            "# Zakładany poza Windows (Linux): zadania w tle to timery systemd\n"
            "# (eliczydlo-ksef-pull-<NIP>.timer, eliczydlo-backup-<NIP>.timer),\n"
            "# a nie Harmonogram zadań Windows.\n"
            f'system = "{harmonogram.SYSTEM_SYSTEMD}"\n'
        ),
        "blok_zrodlo_sekretow": (
            "# Zakładany poza Windows (Linux): sekrety czyta z poświadczeń systemd\n"
            "# ($CREDENTIALS_DIRECTORY, LoadCredentialEncrypted=), bo DPAPI na Linuksie\n"
            "# nie ma. Poświadczenia dostaje tylko jednostka systemd: okno uruchomione\n"
            "# z menu nie ma tego katalogu, więc lokalny certyfikat KSeF się w nim\n"
            "# nie wczyta. Praca z serwerem przez [zdalny] sekretów lokalnych nie\n"
            "# potrzebuje.\n"
            f'zrodlo = "{core_sekrety.ZRODLO_SYSTEMD}"\n'
        ),
    },
}


def _rok_skladania_biezacy() -> int:
    """Rok, w którym podmiot składa dokumenty. Stąd klucz kwoty przychodu:
    `[jpk] kwota_przychodu_<rok - 2>`, bo to przychód z zeznania za rok składania
    minus 2 (`jpk.metadane`). Osobna funkcja, jak `_platforma_biezaca`, żeby test
    mógł podać inny rok."""
    return date.today().year


def _dzisiaj() -> date:
    """Dzień, w którym układana jest lista czynności. Osobna funkcja, jak
    `_rok_skladania_biezacy`, żeby test mogł podać inny dzień."""
    return date.today()


def _platforma_biezaca() -> str:
    """Platforma procesu, z której `zbuduj_config` bierze domyślny wybór.

    Osobna funkcja, a nie `sys.platform` w domyślniku: testy zakładają
    podmiot laptopowy na każdym runnerze przez jej podmianę, a test
    szablonu podaje platformę wprost."""
    return sys.platform


def zbuduj_config(
    *,
    forma_prawna: str,
    nazwa: str,
    nip: str,
    data_rozpoczecia: date,
    sekrety_katalog: str,
    platforma: str | None = None,
) -> str:
    """Treść `config.toml` nowego podmiotu — gałąź wybrana formą prawną.

    `platforma` wybiera harmonogram i źródło sekretów: `win32` daje
    `schtasks` i `dpapi`, każda inna wartość `systemd` i
    `systemd-credentials`. Domyślnie platforma procesu, czyli system, na
    którym podmiot zakłada się teraz; test może podać inną wprost.

    Odmowa przy nieznanej formie pada TUTAJ, a nie przy pierwszym odczycie
    gotowego pliku: plik z `forma_prawna = "spzoo"` byłby poprawnym TOML-em
    i niepoprawnym podmiotem, a stan pośredni „katalog jest, config jest,
    program go nie przyjmuje" jest dokładnie tym, czego procedura startu ma
    nie produkować."""
    if forma_prawna not in _BLOKI_SZABLONU:
        raise InicjacjaError(
            f"Forma prawna {forma_prawna!r} nieznana — dozwolone: "
            f"{', '.join(repr(f) for f in core_config.FORMY_PRAWNE)}.\n"
            '"jdg" to jednoosobowa działalność gospodarcza (KPiR), "sp_zoo" '
            "to spółka z ograniczoną odpowiedzialnością (pełne księgi "
            "rachunkowe), \"sp_cywilna\" to spółka cywilna (KPiR, PIT płacą wspólnicy).", kod="inicjacja.forma_prawna_nieznana"
        )
    rok = _rok_skladania_biezacy()
    bloki = {
        klucz: wartosc.format(
            data_rozpoczecia=data_rozpoczecia.isoformat(),
            rok_skladania=rok,
            rok_kwoty=rok - 2,
        )
        for klucz, wartosc in _BLOKI_SZABLONU[forma_prawna].items()
    }
    if platforma is None:
        platforma = _platforma_biezaca()
    tekst = SZABLON_CONFIG.format(
        nazwa=core_config.ucieczka_toml(nazwa),
        nip=nip,
        forma_prawna=forma_prawna,
        data_rozpoczecia=data_rozpoczecia.isoformat(),
        sekrety=core_config.ucieczka_toml(sekrety_katalog),
        **bloki,
        **_BLOKI_PLATFORMY["win32" if platforma == "win32" else "systemd"],
    )
    # Blok pusty w jednej z gałęzi (np. `[rok_obrotowy]` dla JDG) zostawia po
    # sobie potrójny odstęp. Zwinięcie go tutaj jest tańsze niż utrzymywanie
    # odstępów w każdym bloku z osobna — i sprawia, że oba pliki wyglądają na
    # napisane ręcznie, a nie złożone z kawałków.
    while "\n\n\n" in tekst:
        tekst = tekst.replace("\n\n\n", "\n\n")
    try:
        tomllib.loads(tekst)
    except tomllib.TOMLDecodeError as blad:
        raise InicjacjaError(
            f"Nie da się zapisać config.toml z tymi danymi: {blad}.\n"
            "ZAŁOŻENIE ODMÓWIONE, zanim cokolwiek powstało na dysku. "
            "Nazwa i katalog sekretów mogą mieć cudzysłów i ukośnik, nie mogą "
            "mieć znaku nowej linii ani innych znaków sterujących.\n"
            "CO ZROBIĆ: popraw nazwę podmiotu albo katalog sekretów.",
            kod="inicjacja.config_nieczytelny",
        ) from blad
    return tekst


@dataclass(frozen=True)
class WynikZalozenia:
    """Co powstało i co zostało do zrobienia człowiekowi.

    Osobne pola na nazwę zadania Harmonogramu i katalog sekretów nie są
    ozdobą raportu: to są dokładnie te trzy przestrzenie nazw, które
    leżą POZA katalogiem podmiotu i po..
    rozdzielają się same. Wypisanie ich tutaj jest dowodem, że nowy
    podmiot dostał je rozdzielone od pierwszej sekundy, a nie dopiero
    przy pierwszym użyciu."""

    entity_id: str
    nazwa: str
    #: `"jdg"` albo `"sp_zoo"` — i `rodzaj_ksiegi` wyprowadzony z niej przez
    #: `core.config.RODZAJ_KSIEGI`. Oba są tu po to, żeby polecenie mogło
    #: powiedzieć wprost, jaki podmiot właśnie powstał: procedura, która
    #: milczy o tym, którą księgę założyła, zostawia właścicielowi
    #: sprawdzanie tego w pliku.
    forma_prawna: str
    rodzaj_ksiegi: str
    katalog: Path
    plik_config: Path
    sciezka_bazy: Path
    sekrety_katalog: Path
    nazwa_zadania_harmonogramu: str
    segment_backupu: str
    migracje: tuple[str, ...]
    braki_konfiguracji: tuple[str, ...]
    czynnosci_wlasciciela: tuple[str, ...]


#: Pola, których `core.config` odmawia zwrócić, dopóki są puste — razem z
#: nazwą, pod jaką występują w `config.toml`. Lista jest sprawdzana
#: WYWOŁANIEM właściwości, nie porównaniem napisów: pytamy tym samym
#: mechanizmem, którym zapyta potem generator JPK, więc pole, które
#: przestanie być wymagane, wypada stąd samo.
#: Sprawdzenie pola na konfiguracji dla roku składania. Odmowa `KonfiguracjaError`
#: znaczy brak pola.
_Sprawdzenie = Callable[[Konfiguracja, int], object]


def _wlasnosc(nazwa: str) -> _Sprawdzenie:
    """Sprawdzenie przez właściwość `Konfiguracja` o tej nazwie."""

    def sprawdz(cfg: Konfiguracja, _rok: int) -> object:
        wartosc: object = getattr(cfg, nazwa)
        return wartosc

    return sprawdz


def _niepusta_wlasnosc(nazwa: str) -> _Sprawdzenie:
    """Sprawdzenie pola, które właściwość `Konfiguracja` zwraca także jako pusty
    napis. `core.config` zostawia pusty napis celowo (kolejność odmów w JPK),
    więc o tym, że pole jest brakiem, decyduje tutaj pustość, a nie wyjątek."""

    def sprawdz(cfg: Konfiguracja, _rok: int) -> object:
        wartosc: str = getattr(cfg, nazwa)
        if not wartosc.strip():
            raise KonfiguracjaError(
                f"config.toml [podatnik] {nazwa.removeprefix('podatnik_')} jest puste.",
                kod=f"konfiguracja.{nazwa}",
            )
        return wartosc

    return sprawdz


_POLA_WYMAGANE: tuple[tuple[str, _Sprawdzenie], ...] = (
    ("[firma] adres", _wlasnosc("firma_adres")),
    ("[jpk] kod_urzedu_skarbowego", _wlasnosc("kod_urzedu_skarbowego")),
    # Status VAT na dziś nie ma wartości domyślnej: wpisuje go właściciel, bo od niego
    # zależy, czy wysyłka JPK jest dozwolona.
    ("[dzialalnosc] status_vat", _wlasnosc("status_vat")),
)

#: Pola wymagane TYLKO od podmiotu danej formy prawnej. Rozdzielenie ich od
#: `_POLA_WYMAGANE` nie jest kosmetyką: `[podatnik] data_urodzenia` w liście
#: braków spółki byłoby poleceniem uzupełnienia pola, którego spółka nie ma
#: czym wypełnić — czyli listą czynności właściciela, której nie da się
#: wykonać. Lista, która każe zrobić rzecz niemożliwą, uczy ignorować całą
#: listę.
_POLA_WYMAGANE_FORMY: dict[str, tuple[tuple[str, _Sprawdzenie], ...]] = {
    "jdg": (
        # Imię i nazwisko są w szablonie PUSTE; pusty napis przechodził listę braków
        # i trafiał do XML JPK_V7M, który odrzucał go walidacją bez nazwy pola.
        ("[podatnik] imie", _niepusta_wlasnosc("podatnik_imie")),
        ("[podatnik] nazwisko", _niepusta_wlasnosc("podatnik_nazwisko")),
        ("[podatnik] data_urodzenia", _wlasnosc("podatnik_data_urodzenia")),
        ("[podatnik] email", _wlasnosc("podatnik_email")),
        # Klucz zależy od roku składania: dla składania w 2027 r. to kwota_przychodu_2025.
        ("[jpk] kwota_przychodu_{rok_kwoty}", lambda cfg, rok: cfg.kwota_przychodu_za_rok(rok - 2)),
    ),
    "sp_zoo": (
        ("[spolka] krs", _wlasnosc("spolka_krs")),
        ("[spolka] kapital_zakladowy", _wlasnosc("spolka_kapital_zakladowy")),
        # Odpowiednik `[podatnik] email` z gałęzi JDG: bez niego
        # `Podmiot1/OsobaNiefizyczna` nie ma obowiązkowego elementu `Email`,
        # czyli JPK_V7M spółki nie powstanie. `[firma] nazwa` NIE jest tu
        # wypisana, bo `zaloz_podmiot` odmawia pustej nazwy — jest wypełniona
        # od pierwszej sekundy życia pliku, więc brakiem być nie może.
        ("[spolka] email", _wlasnosc("spolka_email")),
        # JPK_KR_PD (sp_zoo) bierze adres siedziby i osobę odpowiedzialną za
        # zapisy. Bez nich generator odmawia, więc lista braków musi je pokazać
        # właścicielowi już przy zakładaniu, a nie dopiero przy pierwszym pliku.
        ("[firma] siedziba_* (wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, nr_domu)", _wlasnosc("firma_siedziba")),
    ),
    # Spółka cywilna nie ma danych osoby fizycznej ani KRS. Jej JPK idzie pod NIP spółki
    # (Podmiot1/OsobaNiefizyczna), a ten element wymaga adresu e-mail spółki z [spolka].
    "sp_cywilna": (
        ("[spolka] email", _wlasnosc("spolka_email")),
    ),
}


def braki_konfiguracji(cfg: Konfiguracja) -> tuple[str, ...]:
    """Które pola `config.toml` są jeszcze puste.

    Wołane przy zakładaniu podmiotu (żeby lista czynności właściciela
    była prawdziwa dla TEGO pliku, a nie przepisana z szablonu) i
    nadające się do wywołania w dowolnej chwili później — po uzupełnieniu
    połowy pól odpowiedź ma się zmienić.

    Forma prawna jest tu pytana PIERWSZA i sama jest brakiem, kiedy jej
    nie ma. Konfiguracja sprzed decyzji (albo napisana ręcznie) nie
    dostaje wtedy zgadniętej gałęzi JDG — dostaje odpowiedź „nie wiem, dla
    kogo jest ten plik", i to jest jedyny brak, który ma sens wypisać,
    dopóki nie zostanie uzupełniony."""
    braki: list[str] = []
    try:
        wlasciwe_dla_formy = _POLA_WYMAGANE_FORMY[cfg.forma_prawna]
    except KonfiguracjaError:
        return ("[firma] forma_prawna",)
    rok = _rok_skladania_biezacy()
    for etykieta, sprawdz in (*_POLA_WYMAGANE, *wlasciwe_dla_formy):
        try:
            sprawdz(cfg, rok)
        except KonfiguracjaError:
            braki.append(etykieta.format(rok_kwoty=rok - 2))
    return tuple(braki)


#: Wagi cyfry kontrolnej NIP-u dla dziewięciu pierwszych cyfr. Reszta z sumy
#: iloczynów przez 11 to cyfra dziesiąta; reszta 10 oznacza, że takiego NIP-u nie ma.
_WAGI_NIP = (6, 5, 7, 2, 3, 4, 5, 6, 7)
_CYFRY = "0123456789"


def normalizuj_nip(nip: str) -> str:
    """NIP bez separatorów, ze sprawdzeniem cyfry kontrolnej.

    Dopuszczone są spacje, myślniki i przedrostek `PL`. Każdy inny znak
    odmawia — także litera, która wcześniej była wyrzucana po cichu i
    zamieniała napisany NIP w inny numer. NIP jest tu identyfikatorem
    podmiotu w `entity_id`, segmentem katalogu sekretów, segmentem ścieżki
    backupu i częścią nazwy zadania Harmonogramu. Literówka w nim rozjeżdża
    wszystkie cztery naraz, a cyfra kontrolna wyłapuje ją przed mkdir."""
    oczyszczony = nip.strip()
    if oczyszczony[:2].upper() == "PL":
        oczyszczony = oczyszczony[2:]
    oczyszczony = oczyszczony.replace(" ", "").replace("-", "")
    if len(oczyszczony) != 10 or any(znak not in _CYFRY for znak in oczyszczony):
        raise InicjacjaError(
            f"NIP {nip!r} nie ma dziesięciu cyfr. Dopuszczone są spacje, "
            "myślniki i przedrostek PL; każdy inny znak (także litera) jest "
            "odmową, a nie pomijaniem. Podaj NIP podmiotu — to on jest "
            "identyfikatorem bazy (entity_id), segmentem katalogu sekretów, "
            "segmentem ścieżki kopii zapasowych i częścią nazwy zadania w "
            "Harmonogramie Windows.", kod="inicjacja.nip"
        )
    reszta = sum(int(znak) * waga for znak, waga in zip(oczyszczony, _WAGI_NIP)) % 11
    if reszta == 10:
        raise InicjacjaError(
            f"NIP {nip!r} nie istnieje: z jego dziewięciu pierwszych cyfr "
            "nie da się wyliczyć cyfry kontrolnej. Sprawdź NIP w dokumencie "
            "rejestrowym (KRS, CEIDG, zgłoszenie VAT-R).", kod="inicjacja.nip_cyfra_kontrolna"
        )
    if reszta != int(oczyszczony[9]):
        raise InicjacjaError(
            f"NIP {nip!r} nie przechodzi sprawdzenia cyfry kontrolnej: ostatnia "
            f"cyfra to {oczyszczony[9]}, a z pozostałych wynika cyfra {reszta}. "
            "Literówka w NIP-zie rozjechałaby bazę, katalog sekretów i zadanie "
            "na stałe, więc program odmawia przed założeniem czegokolwiek. "
            "Sprawdź NIP w dokumencie rejestrowym.", kod="inicjacja.nip_cyfra_kontrolna"
        )
    return oczyszczony


def _jest_sladem_logu_okna(sciezka: Path) -> bool:
    """`dane/logi` i nic poza nim w `dane`: tyle zostawia po sobie okno, które
    wystartowało bez configu (log powstaje przed wczytaniem configu, obok
    miejsca wskazanego zmienną `ELICZYDLO_CONFIG`). To nie jest kopia
    istniejącej firmy: nie ma w nim `dane/eksport` ani bazy, więc nie daje
    wrażenia utraty bazy, o którym mówi docstring poniżej."""
    if sciezka.name != "dane" or not sciezka.is_dir():
        return False
    return [p.name for p in sciezka.iterdir()] == ["logi"]


#: Katalog roboczy zakładania, gdy cel już istnieje. Resztka po przerwanym zakładaniu leży w nim i nie blokuje
#: ponowienia, bo to nazwa, którą sam program zakłada.
_ZAKLADANIE_W_CELU = ".zakladanie"


def _zapewnij_wolny_katalog(katalog: Path) -> None:
    """Katalog nowego podmiotu ma być pusty albo nie istnieć.

    Odruchowa droga na skróty — skopiuj katalog istniejącej firmy, zmień
    `config.toml`, skasuj bazę — kończy się ekranem awaryjnym
    `BazaError`: plik bazy nie istnieje, a
    `dane/eksport` przyszedł razem z kopią, więc program słusznie widzi
    UTRATĘ bazy, nie pierwsze uruchomienie. Odmowa TUTAJ mówi o tym
    zawczasu, zamiast zostawiać właścicielowi ekran awaryjny na dzień
    dobry i furtkę `ELICZYDLO_ZALOZ_NOWA_BAZE_MIMO_SLADOW`, o której
    nikt mu nie powiedział."""
    if not katalog.exists():
        return
    if not katalog.is_dir():
        raise InicjacjaError(
            f"{katalog} istnieje i nie jest katalogiem. Wskaż katalog, w "
            "którym ma zamieszkać nowy podmiot.", kod="inicjacja.katalog_zajety"
        )
    zawartosc = sorted(
        p.name for p in katalog.iterdir() if not _jest_sladem_logu_okna(p) and p.name != _ZAKLADANIE_W_CELU
    )
    if zawartosc:
        raise InicjacjaError(
            f"Katalog {katalog} nie jest pusty (jest w nim m.in. "
            f"{', '.join(zawartosc[:3])}).\n"
            "Nowy podmiot zakłada się w PUSTYM katalogu, nie na kopii "
            "istniejącej firmy. Skopiowany katalog przynosi ze sobą "
            "dane/eksport, a wtedy brak pliku bazy wygląda dla programu jak "
            "jej UTRATA (ekran awaryjny) — i słusznie, bo tak samo wygląda "
            "awaria dysku.\n"
            "CO ZROBIĆ: wskaż nowy, pusty katalog.", kod="inicjacja.katalog_niepusty"
        )


def _zapewnij_brak_configu_nadrzednego(katalog: Path) -> None:
    """Odmowa założenia podmiotu WEWNĄTRZ katalogu, który ma już własny
    `config.toml` — łącznie z tym repozytorium.

    `core.config.znajdz_katalog_glowny` idzie w GÓRĘ od lokalizacji
    pakietu i zatrzymuje się na pierwszym `config.toml`. Podmiot
    postawiony pod cudzym configiem daje układ, w którym uruchomienie bez
    `--config` i bez `ELICZYDLO_CONFIG` trafia w NIE TEN podmiot —
    dokładnie ta pomyłka zdarzyła się (`core.config.wczytaj`,
    docstring): izolowany katalog testowy i tak trafił w prawdziwe repo.

    To NIE jest rozstrzygnięcie decyzji (gdzie katalogi
    podmiotów mają stać) — to wykluczenie jednego, zmierzonego miejsca, w
    którym stać nie mogą."""
    try:
        nadrzedny = core_config.znajdz_katalog_glowny(start=katalog)
    except KonfiguracjaError:
        return
    raise InicjacjaError(
        f"{katalog} leży wewnątrz katalogu, który ma już własny config.toml "
        f"({nadrzedny / 'config.toml'}).\n"
        "ZAŁOŻENIE ODMÓWIONE — program szuka config.toml IDĄC W GÓRĘ, więc "
        "uruchomienie bez `--config` i bez zmiennej ELICZYDLO_CONFIG "
        "trafiłoby w tamten podmiot, nie w nowy.\n"
        "CO ZROBIĆ: wskaż katalog poza tamtym drzewem.", kod="inicjacja.config_nadrzedny"
    )


def _czynnosci_sekretow(cfg: Konfiguracja, plik: Path) -> tuple[str, ...]:
    """Czynności o certyfikacie KSeF i o hasłe do .p12, w formie, którą przyjmuje
    `[sekrety] zrodlo` tego podmiotu. DPAPI (Windows) dostaje plik w katalogu
    sekretów i polecenie programu. `systemd-credentials` (serwer) dostaje
    polecenia `systemd-creds`: program nie czyta sekretów z katalogu sekretów
    na tym źródle (`core.sekrety.sciezka_sekretu`) i odmawia wpisu DPAPI
    (`core.sekrety.wymagaj_zrodla_dpapi`), więc układ Windowsa byłby listą
    rzeczy, których ten podmiot nie przyjmie."""
    nip = cfg.firma_nip
    if core_sekrety.zrodlo_sekretow(cfg) == core_sekrety.ZRODLO_SYSTEMD:
        prod = core_sekrety.nazwa_poswiadczenia(cfg, "ksef-prod.p12")
        test = core_sekrety.nazwa_poswiadczenia(cfg, "ksef-test.p12")
        haslo = core_sekrety.nazwa_poswiadczenia(cfg, "haslo_p12_prod")
        certyfikat = (
            f"Złóż wniosek o certyfikat KSeF na NIP {nip}. Na serwerze zaszyfruj plik "
            f".p12 jako poświadczenie systemd: systemd-creds encrypt --with-key=host "
            f"--name={prod} PLIK.p12 /etc/eliczydlo/creds/{prod}.cred (środowisko "
            f"testowe: --name={test}, ksef-test.p12). Jednostka czyta je przez "
            f"LoadCredentialEncrypted={prod}:/etc/eliczydlo/creds/{prod}.cred. Nazwa "
            "niesie NIP, więc certyfikat tego podmiotu nie przykryje certyfikatu "
            "żadnego innego."
        )
        wpis_hasla = (
            "Zaszyfruj hasło do p12 (środowisko prod) jako poświadczenie: "
            f"printf '%s' 'HASLO' | systemd-creds encrypt --with-key=host --name={haslo} - "
            f"/etc/eliczydlo/creds/{haslo}.cred. Ta droga nie używa `sekrety "
            "zaszyfruj-haslo-p12`: na tym źródle program odmawia wpisu DPAPI."
        )
        # Zaszyfrowany plik nie jest widoczny dla jednostki, dopóki drop-in z LoadCredentialEncrypted nie powstanie.
        # Drop-in powstaje dopiero przy wgraniu poświadczeń, a restart workera ładuje go do jednostki.
        wgranie = (
            "Po zaszyfrowaniu certyfikatu i hasła wgraj poświadczenia do usługi: "
            "bash /usr/local/src/eliczydlo/deploy/instaluj.sh poswiadczenia, a potem "
            "systemctl restart eliczydlo-worker. Bez tego żadna linia LoadCredentialEncrypted dla tego NIP-u "
            "nie powstaje i wysyłka do KSeF nie znajdzie certyfikatu."
        )
        return certyfikat, wpis_hasla, wgranie
    certyfikat = (
        f"Złóż wniosek o certyfikat KSeF na NIP {nip} i połóż plik "
        f"jako {cfg.sekrety_katalog / 'ksef-prod.p12'} "
        f"(środowisko testowe: {cfg.sekrety_katalog / 'ksef-test.p12'}). "
        "Katalog niesie segment NIP-u, więc certyfikat tego podmiotu nie "
        "przykryje certyfikatu żadnego innego."
    )
    wpis_hasla = (
        f'Zaszyfruj hasło do p12: eliczydlo --config "{plik}" sekrety '
        "zaszyfruj-haslo-p12 --srodowisko prod"
    )
    return certyfikat, wpis_hasla


def _czynnosci_wlasciciela(
    cfg: Konfiguracja,
    *,
    braki: tuple[str, ...],
    sciezka_bazy: Path,
) -> tuple[str, ...]:
    """Czynności, których program nie wykona za właściciela — z gotowymi
    ścieżkami i poleceniami.

    Każda pozycja jest albo wnioskiem do urzędu, albo decyzją, albo
    czynnością wymagającą hasła, które przez ten program nie przechodzi.
    Kolejność jest kolejnością wykonania, nie ważności."""
    plik = cfg.plik_config
    czynnosci: list[str] = []

    if braki:
        czynnosci.append(
            f"Uzupełnij w {plik} pola: {', '.join(braki)}. "
            "Program odmawia ich użycia, dopóki są puste — JPK i faktury "
            "zatrzymają się na komunikacie, nie na domyślnej wartości."
        )

    czynnosci.extend(_czynnosci_sekretow(cfg, plik))
    czynnosci.append(
        "Złóż VAT-R, jeżeli podmiot ma być czynnym podatnikiem VAT. Po "
        f"przyjęciu zgłoszenia przez urząd zmień w {plik} "
        '[dzialalnosc] status_vat na "czynny" — nie wcześniej.'
    )
    czynnosci.append(
        "Zarejestruj automatyczne pobieranie faktur z KSeF. Zadanie tego "
        f"podmiotu nazywa się {harmonogram.nazwa_zadania(cfg)}; gotowe "
        f'polecenie wypisze: eliczydlo --config "{plik}" harmonogram pokaz'
    )
    czynnosci.append(
        f"Skonfiguruj kopie zapasowe: w {plik} sekcja [backup] czeka na "
        "nazwę ręcznie założonego remote'u crypt (rclone config — hasło "
        "crypt nie przechodzi przez program) i na ścieżkę celu. Zrzuty tego "
        f"podmiotu niosą segment {cfg.firma_nip} w nazwie i w ścieżce "
        "zdalnej, więc jeden cel obsłuży kilka firm bez mieszania."
    )
    if cfg.forma_prawna == "sp_cywilna":
        czynnosci.append(
            f'Wpisz wspólników i ich udziały: eliczydlo --config "{plik}" '
            'spolka wspolnik dodaj --nazwa "<nazwa>" --udzial L/M --forma liniowy albo skala '
            "--od-dnia RRRR-MM-DD (pierwszy dzień udziału). PIT płaci każdy wspólnik od swojego udziału, "
            "więc zaliczki liczy `spolka zaliczki policz` dopiero z listą wspólników."
        )
    if cfg.rodzaj_ksiegi == "kpir":
        if cfg.data_rozpoczecia.year < _dzisiaj().year:
            # Rok startu działalności nie jest rokiem pierwszej księgi w programie,
            # więc rok i datę księgi wpisuje właściciel.
            rok, data = "<rok>", "<RRRR-MM-DD>"
            o_miejscach = (
                " `<rok>` to rok pierwszej księgi prowadzonej w programie, "
                "`<RRRR-MM-DD>` to jej pierwszy dzień."
            )
        else:
            rok, data = str(cfg.data_rozpoczecia.year), cfg.data_rozpoczecia.isoformat()
            o_miejscach = ""
        czynnosci.append(
            "Wprowadź spis z natury na dzień otwarcia (remanent początkowy, "
            f'pozycja 1 KPIR). Bez towarów: eliczydlo --config "{plik}" kpir remanent '
            f"--rok {rok} --data {data} --wartosc 0 --spis-pusty. "
            f'Z towarami: eliczydlo --config "{plik}" kpir remanent '
            f"--rok {rok} --data {data} --wartosc <kwota> --pozycja NAZWA:ILOSC:JM:CENA. "
            "Każdy towar to osobne --pozycja, a wartość musi być ich sumą."
            + o_miejscach
            + " Remanent zerowy też jest remanentem — ma być wpisany świadomie."
        )
        czynnosci.append(
            f'Otwórz podmiot: eliczydlo --config "{plik}" kpir status. '
            f"Baza: {sciezka_bazy}. Okno programu: ustaw zmienną "
            f"ELICZYDLO_CONFIG na tę ścieżkę."
        )
    else:
        czynnosci.append(
            f"Ustal koniec pierwszego roku obrotowego i wpisz go w {plik}, "
            "sekcja [rok_obrotowy] koniec. Rok obrotowy spółki "
            f"zarejestrowanej {cfg.data_rozpoczecia.isoformat()} wolno "
            "połączyć z rokiem następnym — program tego wyboru nie "
            "podejmuje, bo to decyzja właściciela, nie wyliczenie."
        )
        czynnosci.append(
            f'Załóż pierwszy okres obrotowy: eliczydlo --config "{plik}" ksiegi okres otworz '
            f'--nazwa "<nazwa>" --od {cfg.data_rozpoczecia.isoformat()} --do <koniec>. '
            "Koniec to ta sama data, którą wpisujesz w [rok_obrotowy] koniec."
        )
        czynnosci.append(
            f'Wskaż osobę odpowiedzialną za zapisy: eliczydlo --config "{plik}" ksiegi osoba ustal '
            f'--nazwa "<imię i nazwisko>" --od {cfg.data_rozpoczecia.isoformat()}. '
            "Program nie zgaduje tej osoby; bez niej dziennik nie przyjmuje zapisów."
        )
        czynnosci.append(
            f'Załóż plan kont: eliczydlo --config "{plik}" ksiegi konto zasiej '
            f"--od {cfg.data_rozpoczecia.isoformat()}. Wzorzec programu wolno przed tym poprawić (--plik)."
        )
        czynnosci.append(
            "Wprowadź bilans otwarcia jako pierwszy dekret spółki (kapitał "
            f'zakładowy po stronie Ma): eliczydlo --config "{plik}" ksiegi '
            "bilans-otwarcia --okres <id> --pozycja 130:Wn:<kwota> "
            "--pozycja 800:Ma:<kwota>. <id> to numer okresu z `ksiegi okres lista`. Spółka nie ma remanentu początkowego "
            "ani pozycji 1 KPIR — otwiera się bilansem, nie spisem z natury. "
            "Osobne polecenie, bo bilans otwarcia stoi w zestawieniu obrotów "
            "i sald w kolumnie bilansu otwarcia, a nie w obrotach okresu."
        )
        czynnosci.append(
            f'Otwórz podmiot: eliczydlo --config "{plik}" ksiegi konto lista. '
            f"Baza: {sciezka_bazy}. Okno programu: ustaw zmienną "
            f"ELICZYDLO_CONFIG na tę ścieżkę."
        )
    czynnosci.append(_zdanie_o_granicy(cfg))
    return tuple(czynnosci)


#: Zdanie o granicy programu — jedno na formę prawną, nie na rodzaj księgi:
#: spółka cywilna prowadzi KPiR, ale KPiR spółki, a nie osoby fizycznej.
#:
#: Granica biegnie przy dokumentach, które program zapisuje do złożenia w urzędzie:
#: CIT-8, e-Sprawozdanie w XML i JPK_KR_PD są plikami do wysłania przez
#: właściciela. Program ich nie wysyła. Opis ma nazywać polecenia, które te pliki robią.
_GRANICE: dict[str, str] = {
    "jdg": (
        "GRANICA: program prowadzi KPiR osoby fizycznej — to jest księga "
        "tego podmiotu i jest kompletna. Pełne księgi rachunkowe program "
        "też umie, ale zakłada się je jako ODDZIELNY podmiot "
        "(`podmiot zaloz --forma sp_zoo`), nie przełącznikiem tutaj."
    ),
    "sp_cywilna": (
        "GRANICA: program prowadzi KPiR spółki cywilnej, nie KPiR osoby "
        "fizycznej. Dochód spółki rozliczają wspólnicy według udziałów w "
        "swoich zeznaniach; ten plik nie zawiera ich danych osobowych."
    ),
    "sp_zoo": (
        "GRANICA: ten podmiot prowadzi pełne księgi rachunkowe. Program ma "
        "plan kont, dziennik i zapis dwustronny z kontrolą Wn = Ma, "
        "dekretację faktur, rozrachunki, amortyzację bilansową, zamknięcie "
        "okresu, bilans i rachunek zysków i strat, ewidencję różnic do CIT-8 "
        "oraz odliczenie straty z lat ubiegłych (`cit cit8`). Program zapisuje "
        "też pliki do złożenia w urzędzie: zeznanie CIT-8 (`cit cit8 eksport "
        "--rok R`, XML z walidacją XSD), e-Sprawozdanie roku w XML (`ksiegi "
        "sprawozdanie xml --rok R`) i plik JPK_KR_PD (`jpk kr-pd generuj`). "
        "Program ich nie wysyła; złożenie w urzędzie robi właściciel."
    ),
}


def _zdanie_o_granicy(cfg: Konfiguracja) -> str:
    """Co program o tym podmiocie UMIE, a czego jeszcze nie."""
    return _GRANICE[cfg.forma_prawna]


def _zbuduj_w_zakladaniu(
    zakladanie: Path,
    *,
    tekst_configu: str,
    katalog: Path,
    kontekst: Kontekst,
    nip: str,
    nazwa: str,
    forma_prawna: str,
) -> tuple[str, ...]:
    """Config, zmigrowana baza i ślad w dzienniku powstają w katalogu roboczym: obok docelowego albo, gdy cel już
    istnieje, w jego środku.

    Ścieżki w configu są względne do jego katalogu, więc po przeniesieniu nadal wskazują właściwe pliki.
    W dzienniku zapisuje się katalog docelowy, bo to tam podmiot będzie działał."""
    plik_config = zakladanie / "config.toml"
    plik_config.write_text(tekst_configu, encoding="utf-8", newline="\n")

    cfg = core_config.wczytaj(sciezka_config=plik_config)
    sciezka_bazy = cfg.sciezka("baza_danych")
    db.zapewnij_baze_nie_zniknela(cfg, sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        migracje = tuple(db.migruj(conn))
        uslugi_podmiot.zapewnij_podmiot(cfg, conn)
        # Ślad założenia idzie do dziennika NOWEJ bazy, przez tę samą
        # bramę co każda inna mutacja (`uslugi.wejscie.operacja` woła
        # `wymagaj_zgodny`) — czyli od pierwszego otwarcia ta baza jest
        # już pod strażnikiem tożsamości, a nie dopiero od pierwszego
        # księgowania.
        with wejscie.operacja(conn, kontekst), transakcja(conn):
            dziennik.zapisz(
                conn,
                "podmiot.zalozony",
                "podmiot",
                dane_po={
                    "entity_id": nip,
                    "nazwa": nazwa,
                    # Forma prawna w ŚLADZIE, nie tylko w pliku: `config.toml`
                    # da się później podmienić, dziennik zdarzeń nie — a
                    # pytanie „jaką księgę ta baza miała prowadzić od
                    # pierwszej sekundy" musi mieć odpowiedź w bazie.
                    "forma_prawna": forma_prawna,
                    "config": str(katalog / "config.toml"),
                    "migracje": len(migracje),
                },
            )
    finally:
        conn.close()
    return migracje


def _przenies_zakladanie(zakladanie: Path, katalog: Path) -> None:
    """Przenosi gotowy katalog podmiotu na miejsce docelowe.

    Gdy katalog docelowy nie istnieje, idzie cały jednym `os.replace`. Gdy istnieje, przenoszą się same
    pliki, a `config.toml` na końcu. Przenoszenie nie jest atomowe: przerwane w połowie zostawia część
    plików w katalogu docelowym. Ponowienie wtedy odmówi (katalog nie jest pusty), chyba że zostały same
    logi okna, więc resztki trzeba usunąć ręcznie."""
    if not katalog.exists():
        os.replace(zakladanie, katalog)
        return
    config = zakladanie / "config.toml"
    for podkatalog in sorted(p for p in zakladanie.rglob("*") if p.is_dir()):
        (katalog / podkatalog.relative_to(zakladanie)).mkdir(parents=True, exist_ok=True)
    for plik in sorted(p for p in zakladanie.rglob("*") if p.is_file() and p != config):
        os.replace(plik, katalog / plik.relative_to(zakladanie))
    os.replace(config, katalog / "config.toml")
    shutil.rmtree(zakladanie)


def zaloz_podmiot(
    katalog: Path,
    *,
    kontekst: Kontekst,
    nip: str,
    nazwa: str,
    data_rozpoczecia: date,
    sekrety_katalog: str = "sekrety",
    rejestr: Path | None = None,
    forma_prawna: str | None = None,
) -> WynikZalozenia:
    """Zakłada nowy podmiot: katalog, `config.toml`, świeża zmigrowana
    baza z zapisanym właścicielem, ślad w dzienniku zdarzeń, wpis w
    rejestrze.

    `kontekst` jest tu z tego samego powodu, co w każdej innej mutującej
    funkcji `uslugi/`: operacja zostawia ślad w dzienniku zdarzeń nowej
    bazy, a ślad bez `command_id`/`source`/`reason` nie mówi, kto i po co
    założył podmiot. Koperta musi mówić w imieniu ZAKŁADANEGO podmiotu —
    kontekst z cudzym `entity_id` jest odmawiany, zanim cokolwiek
    powstanie. To jest odpowiednik `wymagaj_zgodny` dla chwili, w której
    bazy jeszcze nie ma i nie ma czego z czym porównać.

    `forma_prawna` ma domyślnik `None` wyłącznie po to, żeby wywołanie bez
    niej dało ODMOWĘ Z INSTRUKCJĄ zamiast `TypeError` — nie po to, żeby
    jakaś forma była domyślna.
    Wywołanie bez formy jest błędem, a błąd, który mówi „podaj --forma jdg
    albo --forma sp_zoo", jest wart więcej niż ślad stosu o brakującym
    argumencie.

    Wszystkie odmowy padają PRZED pierwszym zapisem na dysk. Kolejność
    sprawdzeń jest częścią kontraktu: forma prawna, NIP, koperta, rejestr,
    katalog, config nadrzędny — dopiero potem budowa. Podmiot powstaje w katalogu roboczym (obok docelowego, a gdy
    cel istnieje, w jego środku) i trafia na miejsce dopiero gotowy, więc przerwane zakładanie nie zostawia
    `config.toml` w katalogu docelowym. Forma stoi na
    początku, bo od niej zależy CAŁA reszta pliku: procedura, która
    odmówiłaby jej dopiero po zapisaniu configu, zostawiłaby na dysku
    podmiot bez rozpoznawalnej księgi."""
    if forma_prawna is None:
        raise InicjacjaError(
            "Forma prawna podmiotu nie została podana.\n"
            "ZAŁOŻENIE ODMÓWIONE — program nie zgaduje, czy zakłada "
            "jednoosobową działalność (KPiR) czy spółkę (pełne księgi "
            "rachunkowe). To nie jest ustawienie, które da się poprawić "
            "później: forma prawna jest tożsamością podmiotu, a jej zmiana "
            "znaczy nowy podmiot, nową bazę i nowy wpis w rejestrze.\n"
            "CO ZROBIĆ: dodaj --forma jdg, --forma sp_zoo albo --forma sp_cywilna.", kod="inicjacja.forma_prawna_brak"
        )
    # Nieznana forma odrzucona TU, a nie dopiero w `zbuduj_config` niżej:
    # tamto wołanie jest już po `mkdir`, a odmowa po utworzeniu katalogu
    # łamie kontrakt „wszystkie odmowy przed pierwszym zapisem".
    if forma_prawna not in _BLOKI_SZABLONU:
        raise InicjacjaError(
            f"Forma prawna {forma_prawna!r} nieznana — dozwolone: "
            f"{', '.join(repr(f) for f in core_config.FORMY_PRAWNE)}.\n"
            "ZAŁOŻENIE ODMÓWIONE, zanim cokolwiek powstało na dysku.", kod="inicjacja.forma_prawna_nieznana"
        )
    nip_znormalizowany = normalizuj_nip(nip)

    if kontekst.entity_id != nip_znormalizowany:
        raise InicjacjaError(
            f"Koperta operacji mówi w imieniu podmiotu {kontekst.entity_id}, "
            f"a zakładany podmiot to {nip_znormalizowany}.\n"
            "ZAŁOŻENIE ODMÓWIONE — ślad w dzienniku zdarzeń nowej bazy "
            "wskazywałby na cudzy podmiot.", kod="inicjacja.koperta_inny_podmiot"
        )

    if not nazwa.strip():
        raise InicjacjaError(
            "Nazwa podmiotu jest pusta. Nazwa trafia do tabeli `podmiot` i "
            "to ona pojawia się w komunikacie odmowy przy pomyłce o bazę — "
            "sam NIP nie mówi człowiekowi, którą firmę właśnie otworzył.", kod="inicjacja.nazwa_pusta"
        )

    katalog = Path(katalog)
    plik_config_nowy = (katalog / "config.toml").resolve()
    plik_rejestru = rejestr if rejestr is not None else rejestr_podmiotow.sciezka_rejestru()
    for wpis in rejestr_podmiotow.wczytaj(plik_rejestru):
        if wpis.entity_id == nip_znormalizowany:
            raise InicjacjaError(
                f"Podmiot {nip_znormalizowany} jest już w rejestrze — jego "
                f"config.toml to {wpis.plik_config}.\n"
                "ZAŁOŻENIE ODMÓWIONE, zanim cokolwiek powstało na dysku. "
                "Jeden NIP to jedna baza.", kod="inicjacja.podmiot_juz_w_rejestrze"
            )
        # Config na dysku to żywy podmiot, a nie ślad po usuniętym katalogu: wpisu nie wolno radzić usunąć.
        if wpis.plik_config == plik_config_nowy and plik_config_nowy.is_file():
            raise InicjacjaError(
                f"Katalog {katalog} ma już config.toml podmiotu {wpis.entity_id} ({wpis.nazwa}) zapisany "
                f"w rejestrze {plik_rejestru}. Ten katalog należy do tego podmiotu.\n"
                "ZAŁOŻENIE ODMÓWIONE, zanim cokolwiek powstało na dysku. Wskaż inny, pusty katalog; "
                "wpis tego podmiotu zostaje w rejestrze.",
                kod="inicjacja.config_juz_w_rejestrze",
            )
        if wpis.plik_config == plik_config_nowy:
            raise InicjacjaError(
                f"W rejestrze {plik_rejestru} jest już podmiot {wpis.entity_id} "
                f"({wpis.nazwa}) z config.toml w tym samym miejscu: {wpis.plik_config}.\n"
                "ZAŁOŻENIE ODMÓWIONE, zanim cokolwiek powstało na dysku. Wpis został "
                "po usunięciu katalogu poprzedniego podmiotu, a rejestr nie ma polecenia "
                "usunięcia. CO ZROBĆ: jeśli to pomyłka w NIP-ie, usuń ten wpis [[podmiot]] "
                "z pliku rejestru (zwykły TOML) albo wskaż inny katalog.",
                kod="inicjacja.config_juz_w_rejestrze",
            )

    _zapewnij_wolny_katalog(katalog)
    _zapewnij_brak_configu_nadrzednego(katalog)

    # Tekst składa się i sprawdza parserem (`zbuduj_config`) PRZED `mkdir`: odmowa
    # szablonu ma paść zanim powstanie katalog.
    tekst_configu = zbuduj_config(
        forma_prawna=forma_prawna,
        nazwa=nazwa,
        nip=nip_znormalizowany,
        data_rozpoczecia=data_rozpoczecia,
        sekrety_katalog=sekrety_katalog,
    )
    katalog.parent.mkdir(parents=True, exist_ok=True)
    if katalog.exists():
        # Cel istnieje (pusty katalog, dowiązanie, punkt montowania): budowa idzie w jego środku. Obok mogłaby
        # wypaść na innym systemie plików, a wtedy przenoszenie plików zawiodłoby.
        zakladanie = katalog / _ZAKLADANIE_W_CELU
    else:
        zakladanie = katalog.parent / f".{katalog.name}.zakladanie"
    if zakladanie.exists():
        shutil.rmtree(zakladanie)
    zakladanie.mkdir()
    try:
        migracje = _zbuduj_w_zakladaniu(
            zakladanie,
            tekst_configu=tekst_configu,
            katalog=katalog,
            kontekst=kontekst,
            nip=nip_znormalizowany,
            nazwa=nazwa,
            forma_prawna=forma_prawna,
        )
    except BaseException:
        shutil.rmtree(zakladanie, ignore_errors=True)
        raise
    _przenies_zakladanie(zakladanie, katalog)

    # Od przeniesienia config czyta się z katalogu docelowego: wynik i rejestr wskazują właściwe pliki.
    plik_config = katalog / "config.toml"
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    sciezka_bazy = cfg.sciezka("baza_danych")
    rejestr_podmiotow.dopisz(
        nip_znormalizowany, nazwa, plik_config, sciezka=rejestr
    )

    braki = braki_konfiguracji(cfg)
    return WynikZalozenia(
        entity_id=nip_znormalizowany,
        nazwa=nazwa,
        forma_prawna=cfg.forma_prawna,
        rodzaj_ksiegi=cfg.rodzaj_ksiegi,
        katalog=katalog,
        plik_config=plik_config,
        sciezka_bazy=sciezka_bazy,
        sekrety_katalog=cfg.sekrety_katalog,
        nazwa_zadania_harmonogramu=harmonogram.nazwa_zadania(cfg),
        segment_backupu=cfg.firma_nip,
        migracje=migracje,
        braki_konfiguracji=braki,
        czynnosci_wlasciciela=_czynnosci_wlasciciela(
            cfg, braki=braki, sciezka_bazy=sciezka_bazy
        ),
    )
