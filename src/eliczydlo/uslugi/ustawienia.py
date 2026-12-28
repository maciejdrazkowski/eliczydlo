"""Ustawienia: odczyt danych firmy z `config.toml` i zapis zmienionych pól
dla ekranu „Centrum systemu > Ustawienia firmy", strony i CLI.

## Jak zapisywany jest `config.toml`

`zapisz_dane_firmy` zapisuje pola z białej listy `core.config_zapis.POLA_EDYTOWALNE`
do pliku konfiguracji tego procesu (tomlkit: komentarze i układ zostają). Zapis idzie
w jednej transakcji z wpisem w dzienniku zdarzeń: gdy zatwierdzenie transakcji się
nie uda, poprzednia treść pliku wraca (`transakcja.po_wycofaniu`). Plik, który zmienił
się po otwarciu ekranu, nie zostaje nadpisany: ekran podaje skrót pliku, z którym
pracował, i zapis odmawia przy innym skrócie.

Wzorzec ze `core.sekrety` (program nie zapisuje `secrets.toml`) dotyczy innego pliku:
sekrety zostają do ręcznej edycji, a pola firmy zapisuje sam program."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import UstawieniaError
from eliczydlo.core import config_zapis, dziennik, zegar
from eliczydlo.core import transakcja as tx
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.pliki import zapisz_atomowo
from eliczydlo.uslugi.zamkniecie_okresu import czy_miesiac_zamkniety
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "DaneFirmy",
    "ZmianaUstawienia",
    "WynikZapisu",
    "dane_firmy",
    "zapisz_dane_firmy",
    "zapisz_pola_configu",
    "ostrzezenie_zmiany_srodowiska",
    "zmien_srodowisko_ksef",
    "zapisz_srodowisko_jednorazowe",
]


#: Środowiska KSeF, które wolno zapisać w śladzie przełączenia.
_SRODOWISKA_KSEF = ("test", "prod")


@dataclass(frozen=True)
class DaneFirmy:
    """Dane rejestrowe firmy z `config.toml`, sformatowane w jednym
    miejscu („Brakujące funkcje warstwy usług": „żeby
    ekran nie sięgał do `dane_surowe[...]` po kluczach — dziś robią to
    trzy miejsca w kodzie, każde osobno").

    Pole puste w `config.toml` wraca jako `""`, NIGDY jako wartość
    zastępcza — ekran ma z tego złożyć „Nie ustawiono w config.toml".

    `skrot_configu` to skrót pliku w chwili odczytu. Zapis z tym skrótem
    odmawia, gdy plik zmienił się od tej chwili."""

    nazwa: str
    nip: str
    regon: str
    adres: str
    status_vat: str
    kod_urzedu_skarbowego: str
    email: str
    data_rozpoczecia_tekst: str
    pkd: str
    skrot_configu: str


def _tekst(wartosc: object) -> str:
    """Pole z config.toml jako napis: TOML bez cudzysłowu daje liczbę (np. REGON), a ekran pokazuje tekst."""
    return "" if wartosc is None else str(wartosc)


#: Sekcja `config.toml` z e-mailem kontaktowym podmiotu składającego: JDG `[podatnik]`, spółki `[spolka]`.
#: To samo rozgałęzienie co `jpk.v7m.budowniczy_xml`; forma spoza tej mapy nie ma e-maila do pokazania.
_SEKCJA_EMAILA: dict[str, str] = {"jdg": "podatnik", "sp_zoo": "spolka", "sp_cywilna": "spolka"}


def klucz_emaila(cfg: Konfiguracja) -> str:
    """Klucz `sekcja.pole` e-maila kontaktowego do zapisu z okna, strony i CLI.

    Bez formy prawnej w configu odmawia (`cfg.forma_prawna`): zapis nie zgaduje, do której sekcji
    wpisać adres urzędowy."""
    return "podatnik.email" if cfg.forma_prawna == "jdg" else "spolka.email"


def _email_kontaktowy(cfg: Konfiguracja, firma: dict[str, str]) -> object:
    """E-mail z sekcji zależnej od formy (odczyt, bez odmowy): brak formy albo formy spoza mapy to pusty napis."""
    sekcja = _SEKCJA_EMAILA.get(firma.get("forma_prawna", ""))
    return "" if sekcja is None else cfg.dane_surowe.get(sekcja, {}).get("email", "")


def dane_firmy(cfg: Konfiguracja) -> DaneFirmy:
    """Odczyt `config.toml` i jego skrótu — nie potrzebuje `conn` ani
    `kontekst`, bo nic nie mutuje i nic nie czyta z bazy. Czyta z
    `dane_surowe` wprost (nie przez właściwości `Konfiguracja`, które dla
    pól obowiązkowych w innych miejscach programu — np.
    `kod_urzedu_skarbowego`, `podatnik_email` — CELOWO rzucają
    `KonfiguracjaError` na pustej wartości: to zachowanie jest właściwe
    tam, gdzie brak ma zablokować konkretną operację, a niewłaściwe tu,
    gdzie ekran ma pokazać pole jako puste, nie wywrócić się)."""
    firma = cfg.dane_surowe.get("firma", {})
    dzialalnosc = cfg.dane_surowe.get("dzialalnosc", {})
    jpk = cfg.dane_surowe.get("jpk", {})

    # `Konfiguracja.data_rozpoczecia` przyjmuje też napis RRRR-MM-DD (np. w cudzysłowie w TOML); ekran ma przyjąć tę samą
    # wartość, a nie pokazywać pustego pola. Niepoprawna wartość nadal daje pusty tekst, bo to odczyt, nie odmowa.
    data_rozpoczecia = dzialalnosc.get("data_rozpoczecia")
    if isinstance(data_rozpoczecia, str):
        try:
            data_rozpoczecia = date.fromisoformat(data_rozpoczecia.strip())
        except ValueError:
            data_rozpoczecia = None
    data_rozpoczecia_tekst = (
        data_rozpoczecia.isoformat() if isinstance(data_rozpoczecia, date) else ""
    )

    return DaneFirmy(
        nazwa=_tekst(firma.get("nazwa", "")),
        nip=_tekst(firma.get("nip", "")),
        regon=_tekst(firma.get("regon", "")),
        adres=_tekst(firma.get("adres", "")),
        #: klucz nieobecny w `config.toml` to NIEWIEDZA, nie
        # "niezarejestrowany" — te dwa fakty są różne (jeden mówi "nie
        # wiem", drugi mówi "wiem, że nie"), a wartość zastępcza tu
        # przez rok cicho zamieniała pierwsze w drugie, wbrew
        # docstringowi tej funkcji ("NIGDY jako wartość zastępcza").
        status_vat=_tekst(dzialalnosc.get("status_vat", "")),
        kod_urzedu_skarbowego=_tekst(jpk.get("kod_urzedu_skarbowego", "")),
        email=_tekst(_email_kontaktowy(cfg, firma)),
        data_rozpoczecia_tekst=data_rozpoczecia_tekst,
        pkd=_tekst(firma.get("pkd", "")),
        skrot_configu=config_zapis.skrot_configu(cfg.plik_config),
    )


@dataclass(frozen=True)
class ZmianaUstawienia:
    """Jedna zmiana z panelu „Niezapisane zmiany" — `klucz` w notacji
    `sekcja.pole` (np. `"firma.nazwa"`,
    `"dzialalnosc.status_vat"`), zgodnej z układem sekcji `config.toml`."""

    klucz: str
    z_wartosci: str
    na_wartosc: str
    obowiazuje_od: str  # tekst ISO 'YYYY-MM-DD', parsowany w tej warstwie


@dataclass(frozen=True)
class WynikZapisu:
    """Wynik `zapisz_dane_firmy`: zastosowane zmiany, plik, który zapisano,
    i skrót jego nowej treści (następny zapis z ekranu podaje właśnie ten skrót)."""

    zastosowane: tuple[ZmianaUstawienia, ...]
    sciezka_pliku: str
    nowy_skrot: str


def _sprawdz_zmiany(zmiany: tuple[ZmianaUstawienia, ...]) -> None:
    """Odmawia zmiany, której wartość mogłaby wpisać do `config.toml` coś
    więcej, niż właściciel zamierzał, albo której klucz nie ma postaci
    `sekcja.pole`. Pusta wartość jest dozwolona tylko dla kodu urzędu
    skarbowego: to wyczyszczenie pola, a odmowę pustego kodu zgłasza miejsce,
    które kod używa (`Konfiguracja.kod_urzedu_skarbowego`).

    Odmowa nazywa pole (reguła 5)."""
    for zmiana in zmiany:
        czesci = zmiana.klucz.split(".")
        if not (1 <= len(czesci) <= 2) or not all(
            c and c.isascii() and c.replace("_", "").isalnum() for c in czesci
        ):
            raise UstawieniaError(
                f"Klucz {zmiana.klucz!r} nie ma postaci `sekcja.pole` (litery, cyfry, podkreślenie).", kod="ustawienia.klucz"
            )
        if zmiana.na_wartosc == "" and zmiana.klucz != _KLUCZ_KODU_URZEDU:
            raise UstawieniaError(
                f"Pole {zmiana.klucz} nie może być puste. Program nie zapisuje pustej wartości.",
                kod="ustawienia.pusta_wartosc",
            )
        niedozwolone = [
            znak
            for znak in zmiana.na_wartosc
            if znak in ('"', chr(92)) or ord(znak) < 32 or ord(znak) == 127
        ]
        if niedozwolone:
            raise UstawieniaError(
                f"Pole {zmiana.klucz}: nowa wartość zawiera niedozwolony znak (cudzysłów, ukośnik "
                "odwrotny albo znak sterujący, np. nową linię). Wartość pola nie może go zawierać, popraw ją.",
                kod="ustawienia.znak_niedozwolony",
            )


#: Klucz (w notacji `sekcja.pole`) kodu urzędu skarbowego — jedyny, którego
#: nowa wartość jest sprawdzana wobec wykazu urzędów skarbowych.
_KLUCZ_KODU_URZEDU = "jpk.kod_urzedu_skarbowego"


def _sprawdz_kody_urzedow(cfg: Konfiguracja, zmiany: tuple[ZmianaUstawienia, ...]) -> None:
    """Odmawia zmiany kodu urzędu skarbowego na kod spoza wykazu
    (`podatki.urzedy`, z katalogu `[sciezki] xsd` tej konfiguracji).

    Kod spoza wykazu trafiłby do `config.toml` i zatrzymałby pierwszy JPK
    albo pierwszy przelew dopiero u celu, kiedy już nie ma drogi odwrotu.
    Sprawdzana jest DOKŁADNIE ta wartość, która trafi do pliku (bez
    `strip`), bo to ją program potem odczyta. Pusta wartość jest wolna:
    to wyczyszczenie pola, a odmowa pustego kodu należy do miejsca, które
    kodu używa (`Konfiguracja.kod_urzedu_skarbowego`)."""
    do_sprawdzenia = tuple(
        zmiana
        for zmiana in zmiany
        if zmiana.klucz == _KLUCZ_KODU_URZEDU and zmiana.na_wartosc != ""
    )
    if not do_sprawdzenia:
        return
    wykaz = podatki_urzedy.wykaz_dla(cfg)
    for zmiana in do_sprawdzenia:
        wynik = podatki_urzedy.znajdz(zmiana.na_wartosc, wykaz=wykaz)
        if wynik.znaleziono:
            continue
        raise UstawieniaError(
            f"Pole {zmiana.klucz}: kod \"{zmiana.na_wartosc}\" nie jest w wykazie urzędów "
            f"skarbowych ({wynik.komunikat}). Sprawdź kod na podatki.gov.pl/"
            "urzedy-skarbowe/ albo wyszukaj urząd poleceniem "
            "podatki urzady --szukaj <miasto>."
        )


def zapisz_pola_configu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zmiany: Mapping[str, str | date],
    *,
    oczekiwany_skrot: str,
) -> str:
    """Zapisuje pola z białej listy do `config.toml` tego procesu i zwraca skrót nowej treści.

    Wołać w bloku transakcji, jako ostatnią czynność: po zapisie pliku nie ma już czego wycofać w bazie.
    Gdy transakcja się nie uda, stara treść wraca, ale tylko wtedy, gdy plik nadal ma skrót nowej treści
    (nikt go w międzyczasie nie zmienił)."""
    tx.wymagaj_aktywnej(conn, "zapisz_pola_configu")
    plik = cfg.plik_config
    try:
        stare_bajty = plik.read_bytes()
    except OSError as blad:
        raise UstawieniaError(
            f"Nie da się odczytać {plik}: {blad.strerror or blad}.", kod="ustawienia.plik_config"
        ) from blad
    nowy_skrot = config_zapis.zapisz_pola(plik, zmiany, oczekiwany_skrot=oczekiwany_skrot)

    def przywroc_stara_tresc(_blad: BaseException) -> None:
        if config_zapis.skrot_configu(plik) == nowy_skrot:
            zapisz_atomowo(plik, stare_bajty)

    tx.po_wycofaniu(conn, przywroc_stara_tresc)
    return nowy_skrot


def zapisz_dane_firmy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zmiany: tuple[ZmianaUstawienia, ...],
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
    oczekiwany_skrot: str,
) -> WynikZapisu:
    """`Zapisz zmiany`. Odmawia, gdy `obowiazuje_od_tekst` wypada w
    przyszłości albo w zamkniętym miesiącu (stan 8 ekranu: odmowa z podaniem
    miesiąca, nie przemilczenie) oraz gdy kod urzędu skarbowego ma być
    zmieniony na kod spoza wykazu (patrz `_sprawdz_kody_urzedow`). Zapisuje
    pola `config.toml` i wpis w dzienniku zdarzeń w jednej transakcji. Każda
    odmowa pada PRZED zapisem i PRZED wpisem do dziennika."""
    _sprawdz_zmiany(zmiany)
    _sprawdz_kody_urzedow(cfg, zmiany)
    try:
        obowiazuje_od = date.fromisoformat(obowiazuje_od_tekst)
    except ValueError as blad:
        raise UstawieniaError(
            f"Data obowiązywania {obowiazuje_od_tekst!r} nie jest poprawną "
            "datą ISO (RRRR-MM-DD).", kod="ustawienia.data_obowiazywania"
        ) from blad
    if obowiazuje_od > zegar.teraz().date():
        raise UstawieniaError(
            "Dzień zmiany nie może być z przyszłości.", kod="ustawienia.data_z_przyszlosci"
        )

    okres = obowiazuje_od.strftime("%Y-%m")
    if czy_miesiac_zamkniety(cfg, conn, okres):
        raise UstawieniaError(
            f"Miesiąc {okres} jest już zamknięty — zmiana ustawień "
            f"obowiązująca od {obowiazuje_od.isoformat()} nie może cofać "
            "zamkniętego okresu rozliczeniowego.", kod="ustawienia.miesiac_zamkniety"
        )

    with operacja(conn, kontekst):
        with transakcja(conn):
            dziennik.zapisz(
                conn,
                "ustawienia_zapisz_dane_firmy",
                "ustawienia",
                dane_po={
                    "zmiany": [
                        {
                            "klucz": z.klucz,
                            "z_wartosci": z.z_wartosci,
                            "na_wartosc": z.na_wartosc,
                            "obowiazuje_od": z.obowiazuje_od,
                        }
                        for z in zmiany
                    ],
                    "obowiazuje_od": obowiazuje_od.isoformat(),
                },
            )
            nowy_skrot = zapisz_pola_configu(
                cfg,
                conn,
                {z.klucz: z.na_wartosc for z in zmiany},
                oczekiwany_skrot=oczekiwany_skrot,
            )

    return WynikZapisu(
        zastosowane=zmiany,
        sciezka_pliku=str(cfg.plik_config),
        nowy_skrot=nowy_skrot,
    )


def ostrzezenie_zmiany_srodowiska(stare: str, nowe: str) -> str | None:
    """Czysty predykat/opis ostrzeżenia dla przełączenia środowiska KSeF
    (`test`/`prod`) — jedno źródło prawdy dla okna (`gui.dialogi_ksef
    .PotwierdzenieZmianySrodowiskaDialog`) i dla wiersza poleceń (`ksef
    pull`, `ksef dosylka`, `faktury wystaw`), żeby reguła 4
    ("okno nie liczy niczego samo, każdy przycisk woła tę samą funkcję
    co polecenie CLI") obowiązywała także dla decyzji, a nie tylko dla
    śladu w dzienniku.

    `None`, gdy `stare == nowe` — nie ma żadnej zmiany do potwierdzenia,
    program nie ma prawa straszyć czymś, co się nie dzieje. W przeciwnym
    razie zdanie nazywa WPROST, dokąd pójdzie następna faktura: `prod` —
    do produkcyjnego KSeF, z mocą dokumentu obiegowego; `test` — do
    środowiska bez mocy dokumentu.

    Świadomie NIE importuje `gui.stan_aplikacji.SRODOWISKA` (reguła 2
    testu architektury: żaden moduł domenowy nie importuje `gui`) — po
    prostu rozróżnia `nowe == "prod"` od reszty."""
    if stare == nowe:
        return None
    if nowe == "prod":
        return (
            "Następna faktura pójdzie do PRODUKCYJNEGO środowiska KSeF "
            "i będzie dokumentem obiegowym."
        )
    return (
        f"Środowisko {nowe.upper()} KSeF — kolejne faktury NIE będą miały "
        "mocy dokumentu."
    )


def zmien_srodowisko_ksef(
    conn: sqlite3.Connection,
    stare: str,
    nowe: str,
    *,
    kontekst: Kontekst,
) -> int:
    """Ślad przełączenia środowiska KSeF (`ksef_zmiana_srodowiska`) —
    wzorem `zapisz_dane_firmy` powyżej (dziennik-only): środowisko KSeF
    jest stanem `QSettings` w oknie (`gui.stan_aplikacji.StanAplikacji
    .ksef_srodowisko`), nie kolumną w bazie, więc ta funkcja NIE zmienia
    go sama — przyjmuje starą i nową wartość i odpowiada wyłącznie za
    zapisanie ich obu w `dziennik_zdarzen`, żeby decyzja przeżyła poza
    plikiem `QSettings`, którego program nie audytuje.

    Wołający (slot okna Ustawienia) decyduje, KIEDY wolno tu wejść —
    dopiero po jawnym potwierdzeniu operatora. Zwraca `id` wpisu
    dziennika, tak jak `dziennik.zapisz`.

    Ta funkcja jest dla przełączenia TRWAŁEGO (okno zmienia
    `StanAplikacji.ksef_srodowisko` w `QSettings` i tak zostaje).
    Jednorazowe nadpisanie środowiska na jeden bieg polecenia CLI
    (`--srodowisko`, `config.toml` nietknięty) ma WŁASNĄ nazwę operacji —
    patrz `zapisz_srodowisko_jednorazowe` niżej.

    `stare` i `nowe` to `test` albo `prod`: inny napis w śladzie audytu
    nie ma sensu i jest odmową (`UstawieniaError`), zanim cokolwiek powstanie."""
    for wartosc in (stare, nowe):
        if wartosc not in _SRODOWISKA_KSEF:
            raise UstawieniaError(
                f"Środowisko KSeF: dozwolone {', '.join(_SRODOWISKA_KSEF)}, a jest {wartosc!r}.", kod="ustawienia.srodowisko_ksef"
            )
    with operacja(conn, kontekst):
        with transakcja(conn):
            return dziennik.zapisz(
                conn,
                "ksef_zmiana_srodowiska",
                "ustawienia",
                dane_przed={"srodowisko": stare},
                dane_po={"srodowisko": nowe},
            )


def zapisz_srodowisko_jednorazowe(
    conn: sqlite3.Connection,
    domyslne: str,
    uzyte: str,
    *,
    kontekst: Kontekst,
    nazwa_operacji: str = "ksef_srodowisko_jednorazowe",
) -> int:
    """Ślad JEDNORAZOWEGO nadpisania środowiska KSeF na czas jednego
    biegu polecenia (`ksef pull`, `ksef dosylka`, `faktury wystaw`, `jpk
    wyslij` z jawnym `--srodowisko` odbiegającym od `config.toml`
    [ksef].srodowisko_domyslne) — operacja `ksef_srodowisko_jednorazowe`,
    osobna od `ksef_zmiana_srodowiska` wyżej.

    Rozdzielenie nazw jest tu faktem, nie kosmetyką: po `ksef pull
    --srodowisko prod` `config.toml` zostaje NIETKNIĘTY i następne
    polecenie bez flagi wraca na `srodowisko_domyslne`, a po przełączeniu
    z okna nowa wartość zostaje. Jedna etykieta na oba zdarzenia kazałaby
    czytającemu dziennik zgadywać, czy program dalej stoi na `prod` —
    a program nie zgaduje i nie każe zgadywać.

    Wołający zapisuje ten wiersz DOPIERO po udanym poleceniu (patrz
    `__main__._zapisz_slad_srodowiska_cli`): wpis PRZED wysyłką
    zostawałby w dzienniku także wtedy, gdy polecenie padło i do
    środowiska produkcyjnego nic nie poszło. Zwraca `id` wpisu
    dziennika, tak jak `dziennik.zapisz`.

    `nazwa_operacji` to `jpk_srodowisko_jednorazowe` dla wysyłki JPK: bramka e-Dokumenty
    MF ma własny ślad, a `domyslne` jest wtedy `[jpk].srodowisko_domyslne`."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            return dziennik.zapisz(
                conn,
                nazwa_operacji,
                "ustawienia",
                dane_przed={"srodowisko": domyslne},
                dane_po={"srodowisko": uzyte},
            )
