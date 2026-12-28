"""Menu programu: jedna tabela pozycji, zakładek i celów dla okna, strony i wiersza poleceń.

Okno (`gui.okno_glowne`) i strona (`web.ekrany`) biorą z tej tabeli, co pokazać w menu,
jaka zakładka jest pod którą pozycją i gdzie prowadzi cel z Skrzynki. Tabela nie liczy
kwot: warunki widoczności dostają połączenie z bazą i miesiąc, a same wyniki czyta
adapter `klienci.polecenia.pobierz_menu`.

Ekran (`ekran`) to klucz z `web.ekrany_gui.EKRANY`, czyli nazwa pliku w `gui/screens/`.
Zakładka (`klucz`) jest kluczem, którym menu ją wskazuje; dziś jest równy kluczowi ekranu.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace

from eliczydlo.bledy import BladProgramuError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import spolka_cywilna as uslugi_spolka
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

TOR_OBA = "oba"
TOR_KPIR = "kpir"
TOR_KSIEGI_HANDLOWE = "ksiegi_handlowe"
#: Ekran PIT-u osoby fizycznej: tylko JDG. Spółka cywilna prowadzi KPiR, ale PIT płacą wspólnicy.
TOR_JDG = "jdg"
#: Ekran wspólników: tylko spółka cywilna.
TOR_SPOLKA_CYWILNA = "sp_cywilna"


@dataclass(frozen=True)
class Zakladka:
    """Ekran pod pozycją menu. `tor` i `warunek` decydują, czy zakładka jest w menu podmiotu."""

    klucz: str
    etykieta: str
    ekran: str
    tor: str = TOR_OBA
    #: Klucz w `WARUNKI`; `None` znaczy zawsze widoczna dla toru.
    warunek: str | None = None


@dataclass(frozen=True)
class PozycjaMenu:
    """Pozycja menu bocznego. Jedno kliknięcie otwiera jej pierwszą widoczną zakładkę."""

    klucz: str
    etykieta: str
    zakladki: tuple[Zakladka, ...]
    warunek: str | None = None


@dataclass(frozen=True)
class Cel:
    """Miejsce, do którego prowadzi odsyłacz (Skrzynka, problem): pozycja, zakładka i opcjonalny okres i encja."""

    pozycja: str
    zakladka: str
    okres: str | None
    encja_id: int | None


#: Warunki widoczności: klucz → funkcja (cfg, połączenie, miesiąc z nagłówka). Pusto, dopóki żadna
#: zakładka nie wymaga danych. Błąd programu w warunku pokazuje zakładkę, nie chowa jej.
WARUNKI: dict[str, Callable[[Konfiguracja, sqlite3.Connection, str], bool]] = {}

MENU: tuple[PozycjaMenu, ...] = (
    PozycjaMenu(
        "miesiac",
        "Miesiąc",
        (
            Zakladka("pulpit", "Pulpit", "pulpit"),
            Zakladka("skrzynka", "Sprawy i terminy", "skrzynka"),
            Zakladka("kontrola_miesiaca", "Kontrola", "kontrola_miesiaca"),
            Zakladka("wyliczenia_miesiaca", "Wyliczenia", "wyliczenia_miesiaca"),
            Zakladka("wysylki_miesiaca", "Wysyłki", "wysylki_miesiaca"),
            Zakladka("podsumowanie_miesiaca", "Podsumowanie", "podsumowanie_miesiaca", TOR_JDG),
            Zakladka("zamkniecie_krok7", "Zamknięcie", "zamkniecie_krok7"),
        ),
    ),
    PozycjaMenu(
        "sprzedaz",
        "Sprzedaż",
        (
            Zakladka("faktury_sprzedaz", "Faktury sprzedaży", "faktury_sprzedaz"),
            Zakladka("faktury_zaliczkowe", "Faktura zaliczkowa i rozliczeniowa", "faktury_zaliczkowe"),
            Zakladka("faktury_korekty", "Korekta faktury", "faktury_korekty"),
            Zakladka("kontrahenci", "Kontrahenci", "kontrahenci"),
            Zakladka("import_historii", "Import historii", "import_historii"),
        ),
    ),
    PozycjaMenu("zakupy", "Zakupy", (Zakladka("faktury_zakup", "Faktury zakupu", "faktury_zakup"),)),
    PozycjaMenu(
        "bank",
        "Bank",
        (
            Zakladka("bank", "Wyciągi", "bank"),
            Zakladka("prognoza_gotowki", "Prognoza gotówki", "prognoza_gotowki"),
            Zakladka("ile_odlozyc", "Ile odłożyć", "ile_odlozyc"),
            Zakladka("rachunki_bankowe", "Konta firmy", "rachunki_bankowe"),
        ),
    ),
    PozycjaMenu("dokumenty", "Dokumenty", (Zakladka("dokumenty", "Dokumenty miesiąca", "dokumenty"),)),
    PozycjaMenu(
        "podatki",
        "Podatki",
        (
            Zakladka("platnosci_miesiaca", "Do zapłaty", "platnosci_miesiaca"),
            Zakladka("podatki", "Podatki", "podatki", TOR_JDG),
            Zakladka("ryczalt", "Ryczałt", "ryczalt", TOR_JDG),
            Zakladka("vat_jpk", "VAT i JPK", "vat_jpk"),
            Zakladka("cit", "Podatek CIT", "cit", TOR_KSIEGI_HANDLOWE),
            Zakladka("estonski", "Estoński CIT", "estonski", TOR_KSIEGI_HANDLOWE),
            Zakladka("vat_ue", "VAT-UE", "vat_ue"),
            Zakladka("oss", "OSS", "oss"),
            Zakladka("sme", "Zwolnienie SME", "sme"),
            Zakladka("rozliczenie_roczne", "Rozliczenie roczne", "rozliczenie_roczne", TOR_JDG),
            Zakladka("pit11_danina", "PIT-11 i danina", "pit11_danina", TOR_JDG),
            Zakladka("jpk_kr_pd", "JPK_KR_PD", "jpk_kr_pd", TOR_KSIEGI_HANDLOWE),
            Zakladka("wspolnicy_spolki", "Wspólnicy spółki cywilnej", "wspolnicy_spolki", TOR_SPOLKA_CYWILNA),
            Zakladka("czynnosci_cywilnoprawne", "Czynności cywilnoprawne (PCC)", "czynnosci_cywilnoprawne", TOR_KPIR),
            Zakladka("podatki_lokalne", "Podatki lokalne", "podatki_lokalne", TOR_KPIR),
        ),
    ),
    PozycjaMenu(
        "ksiega",
        "Księga",
        (
            Zakladka("ksiega", "KPiR", "ksiega", TOR_KPIR),
            Zakladka("remanenty", "Remanenty", "remanenty", TOR_KPIR),
            Zakladka("ksiegi_dziennik", "Dziennik", "ksiegi_dziennik", TOR_KSIEGI_HANDLOWE),
            Zakladka("ksiegi_plan_kont", "Plan kont", "ksiegi_plan_kont", TOR_KSIEGI_HANDLOWE),
            Zakladka("ksiegi_obroty_salda", "Obroty i salda", "ksiegi_obroty_salda", TOR_KSIEGI_HANDLOWE),
            Zakladka("sprawozdanie", "Sprawozdanie finansowe", "sprawozdanie", TOR_KSIEGI_HANDLOWE),
            Zakladka("ksiegi_polityka", "Polityka rachunkowości", "ksiegi_polityka", TOR_KSIEGI_HANDLOWE),
            Zakladka("zamkniecia", "Zamknięcia", "zamkniecia"),
        ),
    ),
    PozycjaMenu(
        "ludzie",
        "Ludzie",
        (
            Zakladka("kartoteka_placowa", "Osoby i umowy", "kartoteka_placowa"),
            Zakladka("lista_plac", "Lista płac", "lista_plac"),
            Zakladka("dra_rca_platnika", "DRA i RCA płatnika", "dra_rca_platnika"),
            Zakladka("deklaracje_place", "PIT-4R i PIT-11", "deklaracje_place"),
        ),
    ),
    PozycjaMenu("majatek", "Majątek", (Zakladka("srodki_trwale", "Środki trwałe", "srodki_trwale"),)),
    PozycjaMenu(
        "urzad",
        "Urząd i sprawy",
        (
            Zakladka("korespondencja_urzedu", "Korespondencja z urzędem", "korespondencja_urzedu"),
            Zakladka("postepowania_podatkowe", "Postępowania podatkowe", "postepowania_podatkowe"),
        ),
    ),
    PozycjaMenu(
        "firma",
        "Firma",
        (
            Zakladka("centrum_ustawienia_firmy", "Ustawienia firmy", "centrum_ustawienia_firmy"),
            Zakladka("profile_podatkowe", "Profile podatkowe", "profile_podatkowe", TOR_JDG),
            Zakladka("profile_ubezpieczeniowe", "Profile ubezpieczeniowe", "profile_ubezpieczeniowe", TOR_JDG),
            Zakladka("centrum_podmioty", "Podmioty", "centrum_podmioty"),
            Zakladka("ustawienia", "Ustawienia", "ustawienia"),
            Zakladka("centrum_backup", "Backup", "centrum_backup"),
            Zakladka("historia", "Historia", "historia"),
            Zakladka("centrum_diagnostyka", "Diagnostyka", "centrum_diagnostyka"),
        ),
    ),
)

#: Etykieta celu (`cel_nawigacji` z usług Skrzynki i problemów) → ekran. Nadpisania niżej
#: zmieniają cel dla ksiąg handlowych i spółki cywilnej; `None` w nadpisaniu znaczy „nigdzie”.
CELE: dict[str, str] = {
    "Bank": "bank",
    "Centrum systemu": "centrum_diagnostyka",
    "Dokumenty": "dokumenty",
    "DRA i RCA płatnika": "podatki",
    "Korespondencja z urzędem": "korespondencja_urzedu",
    "Księgi": "ksiega",
    "Rachunki bankowe": "rachunki_bankowe",
    "Faktury sprzedaży": "faktury_sprzedaz",
    "Faktury zakupu": "faktury_zakup",
    "Faktura zaliczkowa i rozliczeniowa": "faktury_zaliczkowe",
    "Historia": "historia",
    "Kartoteka płacowa": "kartoteka_placowa",
    "Osoby i umowy": "kartoteka_placowa",
    "Wypłaty wspólników i z umów": "deklaracje_place",
    "Podatki i deklaracje": "podatki",
    "Podatki lokalne": "podatki_lokalne",
    "Profile podatkowe": "profile_podatkowe",
    "Rozliczenie miesiąca": "zamkniecie_krok7",
    "VAT i JPK": "vat_jpk",
    "Rozliczenie roczne": "rozliczenie_roczne",
    "Księgi rachunkowe": "zamkniecia",
    "Środki trwałe": "srodki_trwale",
    "Ustawienia firmy": "centrum_ustawienia_firmy",
    "Wysyłki": "wysylki_miesiaca",
    "Zamknięcia": "zamkniecia",
}

#: Nadpisania `CELE` dla ksiąg handlowych. `None`: cel tej formy nie prowadzi nigdzie.
CELE_KSIEGI_HANDLOWE: dict[str, str | None] = {
    "Podatki i deklaracje": "vat_jpk",
    "Rozliczenie roczne": None,
    "Faktura zaliczkowa i rozliczeniowa": "faktury_zaliczkowe",
    "Dziennik": "ksiegi_dziennik",
    "Księgi": "ksiegi_obroty_salda",
    "Podatek CIT": "cit",
    "DRA i RCA płatnika": "dra_rca_platnika",
    "Podatki lokalne": None,
    "Profile podatkowe": None,
}

#: Nadpisania `CELE` dla spółki cywilnej. Prowadzi KPiR, więc `Podatki lokalne` zostaje, ale PIT-owe
#: ekrany są tylko dla JDG, a DRA i RCA płatnika spółki są na Płacach.
CELE_SPOLKA_CYWILNA: dict[str, str | None] = {
    "Podatki i deklaracje": "vat_jpk",
    "Rozliczenie roczne": None,
    "DRA i RCA płatnika": "dra_rca_platnika",
    "Profile podatkowe": None,
}


def dostepny(tor: str, cfg: Konfiguracja) -> bool:
    """Czy zakładka o danym torze istnieje dla podmiotu (jedyny predykat toru menu)."""
    if tor == TOR_OBA:
        return True
    if tor == TOR_JDG:
        return uslugi_kpir.placi_pit_osoby_fizycznej(cfg)
    if tor == TOR_SPOLKA_CYWILNA:
        return uslugi_spolka.jest_spolka_cywilna(cfg)
    handlowe = prowadzi_ksiegi_handlowe(cfg)
    return handlowe if tor == TOR_KSIEGI_HANDLOWE else not handlowe


def wszystkie_ekrany() -> frozenset[str]:
    return frozenset(z.ekran for p in MENU for z in p.zakladki)


def tor_ekranu(klucz: str) -> str:
    """Tor zakładki, na której stoi ekran. Ekranu spoza menu to błąd (`KeyError`)."""
    for pozycja in MENU:
        for zakladka in pozycja.zakladki:
            if zakladka.ekran == klucz:
                return zakladka.tor
    raise KeyError(f"Ekranu {klucz!r} nie ma w menu (nawigacja.MENU).")


def ekran_celu(cfg: Konfiguracja, etykieta: str) -> str | None:
    """Ekran, na który prowadzi cel o tej etykiecie dla formy podmiotu, bez sprawdzania toru.

    `None`: etykieta nie ma celu albo nadpisanie formy mówi, że cel nigdzie nie prowadzi.
    """
    if uslugi_spolka.jest_spolka_cywilna(cfg):
        nadpisania: dict[str, str | None] = CELE_SPOLKA_CYWILNA
    elif prowadzi_ksiegi_handlowe(cfg):
        nadpisania = CELE_KSIEGI_HANDLOWE
    else:
        nadpisania = {}
    if etykieta in nadpisania:
        return nadpisania[etykieta]
    return CELE.get(etykieta)


def _warunek_spelniony(nazwa: str | None, cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> bool:
    if nazwa is None:
        return True
    try:
        return WARUNKI[nazwa](cfg, conn, okres)
    except BladProgramuError:
        # Błąd danych przy liczeniu warunku nie chowa zakładki: użytkownik ma ją zobaczyć i sam sprawdzić.
        return True


def widoczne(cfg: Konfiguracja, conn: sqlite3.Connection, *, okres: str) -> tuple[PozycjaMenu, ...]:
    """Menu podmiotu w miesiącu `okres`: zakładki toru i spełnionych warunków, pozycje z co najmniej jedną zakładką."""
    wynik: list[PozycjaMenu] = []
    for pozycja in MENU:
        if not _warunek_spelniony(pozycja.warunek, cfg, conn, okres):
            continue
        zakladki = tuple(
            zakladka
            for zakladka in pozycja.zakladki
            if dostepny(zakladka.tor, cfg) and _warunek_spelniony(zakladka.warunek, cfg, conn, okres)
        )
        if zakladki:
            wynik.append(replace(pozycja, zakladki=zakladki))
    return tuple(wynik)


def cel(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    etykieta: str,
    *,
    okres: str | None = None,
    encja_id: int | None = None,
) -> Cel | None:
    """Miejsce celu o tej etykiecie dla podmiotu, albo `None`, gdy cel nie prowadzi do widocznej zakładki.

    `okres` niesie cel (np. miesiąc odsyłacza); warunki widoczności liczy się dla niego, a bez niego dla pustego miesiąca.
    """
    ekran = ekran_celu(cfg, etykieta)
    if ekran is None:
        return None
    for pozycja in widoczne(cfg, conn, okres=okres or ""):
        for zakladka in pozycja.zakladki:
            if zakladka.ekran == ekran:
                return Cel(pozycja=pozycja.klucz, zakladka=zakladka.klucz, okres=okres, encja_id=encja_id)
    return None
