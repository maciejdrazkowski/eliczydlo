"""Ustawienia: odczyt danych firmy z `config.toml` i przygotowanie ich
zmiany dla ekranu „Centrum systemu > Ustawienia firmy".

## Dlaczego `zapisz_dane_firmy` NIE zapisuje `config.toml`

Jest na to istniejący precedens w tym repo:
`core.sekrety.zaszyfruj_haslo_p12` CELOWO nie zapisuje
`secrets.toml` — plik należy do właściciela, bywa edytowany ręcznie i
zawiera kilkadziesiąt linii komentarzy będących dokumentacją decyzji;
nadpisanie go automatycznie znaczyłoby, że awaria w połowie zapisu kasuje
cudze wpisy. `config.toml` jest tym samym rodzajem pliku z tego samego
powodu (ten sam brak `os.replace` + zachowania komentarzy w
`core.config`, które dziś ma wyłącznie `wczytaj`). Ta funkcja stosuje
więc dokładnie ten sam wzorzec: waliduje zmianę (m.in. przeciw
zamkniętemu miesiącowi), zostawia ślad w dzienniku zdarzeń i zwraca
gotowy tekst do ręcznego wklejenia — nigdy nie dotyka pliku na dysku.

Rozszerzenie tego wzorca o bezpieczną podmianę pliku (zapis obok +
`os.replace`, z zachowaniem komentarzy) jest w kontrakcie jawnie nazwane
ogram nie
nadpisuje `config.toml` samodzielnie."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import UstawieniaError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.zamkniecie_okresu import czy_miesiac_zamkniety
from eliczydlo.podatki import urzedy as podatki_urzedy
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "DaneFirmy",
    "ZmianaUstawienia",
    "WynikZapisu",
    "dane_firmy",
    "zapisz_dane_firmy",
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
    zastępcza — ekran ma z tego złożyć „Nie ustawiono w config.toml"
   ."""

    nazwa: str
    nip: str
    regon: str
    adres: str
    status_vat: str
    kod_urzedu_skarbowego: str
    email: str
    data_rozpoczecia_tekst: str
    pkd: str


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
    """Czysty odczyt `config.toml` — nie potrzebuje `conn` ani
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
    """Wynik `zapisz_dane_firmy`. Program
    NIGDY nie zapisuje `config.toml` sam (patrz docstring modułu), więc
    `do_recznego_wklejenia` jest zawsze wypełnione, a plik na
    `sciezka_pliku` zostaje nietknięty."""

    zastosowane: tuple[ZmianaUstawienia, ...]
    sciezka_pliku: str
    do_recznego_wklejenia: str


def _wpis_do_wklejenia(zmiany: tuple[ZmianaUstawienia, ...]) -> str:
    """Buduje tekst gotowy do wklejenia do `config.toml`, pogrupowany wg
    sekcji z `klucz` (`"sekcja.pole"`) — ten sam kształt co ręczny wpis
    `core.sekrety.zaszyfruj_haslo_p12` do `secrets.toml`, tylko dla
    wielu pól naraz."""
    _sprawdz_zmiany_do_wklejenia(zmiany)
    sekcje: dict[str, list[str]] = {}
    for zmiana in zmiany:
        if "." in zmiana.klucz:
            sekcja, pole = zmiana.klucz.split(".", 1)
        else:
            sekcja, pole = "", zmiana.klucz
        sekcje.setdefault(sekcja, []).append(f'{pole} = "{zmiana.na_wartosc}"')

    linie: list[str] = []
    for sekcja, wpisy in sekcje.items():
        if sekcja:
            linie.append(f"[{sekcja}]")
        linie.extend(wpisy)
    return "\n".join(linie)


def _sprawdz_zmiany_do_wklejenia(zmiany: tuple[ZmianaUstawienia, ...]) -> None:
    """Odmawia zmiany, której tekst do wklejenia mógłby dopisać do
    `config.toml` coś więcej, niż właściciel zamierzał.

    Wynik `zapisz_dane_firmy` właściciel wkleja do pliku RĘCZNIE i bez
    czytania linijka po linijce. Wartość z cudzysłowem albo nową linią
    (obcy klucz `[backup] rclone_exe` dopisany za wartością) skończyłaby
    się wklejonym obcym kluczem (np. programem, który uruchomi worker z
    poświadczeniami KSeF).
    Odmowa jest lepsza niż ucieczka: tekst ma być wklejany bez namysłu, więc
    nie może zawierać niczego, co wymagałoby ucieczki. Odmowa nazywa pole
    (reguła 5)."""
    for zmiana in zmiany:
        czesci = zmiana.klucz.split(".")
        if not (1 <= len(czesci) <= 2) or not all(
            c and c.isascii() and c.replace("_", "").isalnum() for c in czesci
        ):
            raise UstawieniaError(
                f"Klucz {zmiana.klucz!r} nie ma postaci `sekcja.pole` (litery, cyfry, podkreślenie).", kod="ustawienia.klucz"
            )
        niedozwolone = [
            znak
            for znak in zmiana.na_wartosc
            if znak in ('"', chr(92)) or ord(znak) < 32 or ord(znak) == 127
        ]
        if niedozwolone:
            raise UstawieniaError(
                f"Pole {zmiana.klucz}: nowa wartość zawiera niedozwolony znak (cudzysłów, ukośnik "
                "odwrotny albo znak sterujący, np. nową linię). Tekst do wklejenia do config.toml nie "
                "może go zawierać — popraw wartość.", kod="ustawienia.znak_niedozwolony"
            )


#: Klucz (w notacji `sekcja.pole`) kodu urzędu skarbowego — jedyny, którego
#: nowa wartość jest sprawdzana wobec wykazu urzędów skarbowych.
_KLUCZ_KODU_URZEDU = "jpk.kod_urzedu_skarbowego"


def _sprawdz_kody_urzedow(cfg: Konfiguracja, zmiany: tuple[ZmianaUstawienia, ...]) -> None:
    """Odmawia zmiany kodu urzędu skarbowego na kod spoza wykazu
    (`podatki.urzedy`, z katalogu `[sciezki] xsd` tej konfiguracji).

    Tekst do wklejenia właściciel wkleja ręcznie, bez czytania — kod spoza
    wykazu trafiłby do `config.toml` i zatrzymałby pierwszy JPK albo
    pierwszy przelew dopiero u celu, kiedy już nie ma drogi odwrotu.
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


def zapisz_dane_firmy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    zmiany: tuple[ZmianaUstawienia, ...],
    *,
    kontekst: Kontekst,
    obowiazuje_od_tekst: str,
) -> WynikZapisu:
    """`Zapisz zmiany`. Odmawia, gdy `obowiazuje_od_tekst` wypada w
    zamkniętym miesiącu (stan 8 ekranu: odmowa z podaniem miesiąca, nie
    przemilczenie) oraz gdy kod urzędu skarbowego ma być zmieniony na kod
    spoza wykazu (patrz `_sprawdz_kody_urzedow`). NIE zapisuje
    `config.toml` (patrz docstring modułu) — mutuje wyłącznie
    `dziennik_zdarzen`, żeby żądanie zmiany zostało w audycie, nawet gdy
    plik trzeba wkleić ręcznie. Każda odmowa pada PRZED wpisem do
    dziennika."""
    _sprawdz_zmiany_do_wklejenia(zmiany)
    _sprawdz_kody_urzedow(cfg, zmiany)
    try:
        obowiazuje_od = date.fromisoformat(obowiazuje_od_tekst)
    except ValueError as blad:
        raise UstawieniaError(
            f"Data obowiązywania {obowiazuje_od_tekst!r} nie jest poprawną "
            "datą ISO (RRRR-MM-DD).", kod="ustawienia.data_obowiazywania"
        ) from blad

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

    return WynikZapisu(
        zastosowane=zmiany,
        sciezka_pliku=str(cfg.katalog_glowny / "config.toml"),
        do_recznego_wklejenia=_wpis_do_wklejenia(zmiany),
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
    wyslij` z jawnym `--srodowisko` odbiegającym od `config.toml
    [ksef].srodowisko_domyslne`) — operacja `ksef_srodowisko_jednorazowe`,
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
