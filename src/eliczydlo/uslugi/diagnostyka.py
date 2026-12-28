"""Diagnostyka: ODCZYT stanu systemu, nie naprawa, dla
ekranu „Centrum systemu > Diagnostyka".

Ta warstwa CZYTA. Żadna funkcja tu nie mutuje bazy ani nie zmienia stanu
systemu — funkcja diagnostyczna, która przy okazji coś naprawia, jest
gorsza niż jej brak, bo nikt się nie spodziewa, że sprawdzenie stanu
zmienia stan. `stan_sekretow` jest w tym module
jedyną funkcją, której wolno dotknąć `core.sekrety` — nie dlatego, że
mutuje (nie mutuje), tylko dlatego, że materiał klucza prywatnego z
`core.sekrety.CertyfikatKSeF` nie ma prawa wyjść poza tę jedną funkcję
.

Pięć z sześciu obszarów agregowanych przez `stan_systemu` to dokładnie piątka z
sekcji „Rozstrzygnięcie: co Diagnostyka może pokazać z tego, co program
już wie": stan migracji, stan automatu KSeF, stan certyfikatu/tokenów,
wpisy dziennika zdarzeń, wersja reguł przepisowych — plus wolne miejsce
na dysku (jedyny sensowny odpowiednik kafla „Dysk"). Szósty, „Zaległe pliki”, pokazuje zapisy, których plik nie wyszedł na dysk (`plik_oczekujacy`). Rzeczy, których
program nie ma (PostgreSQL, kolejki DLQ, `correlation_id`, numeracja
incydentów, baza wiedzy naprawczej, eksport pakietu diagnostycznego bez
istniejącego redaktora danych wrażliwych) świadomie tu NIE powstają —
są poza zasięgiem tego, co program wie."""

from __future__ import annotations

import json
import shutil
import sqlite3
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from cryptography import x509

from eliczydlo.bledy import SekretyError
from eliczydlo.core import db, dziennik
from eliczydlo.core import sekrety as core_sekrety
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import eksport as uslugi_eksport
from eliczydlo.uslugi import harmonogram
from eliczydlo.uslugi.harmonogram import StanAutomatu

__all__ = [
    "PozycjaDiagnostyki",
    "StanSekretow",
    "StanSystemu",
    "stan_sekretow",
    "stan_systemu",
    "zdarzenia_od",
    "nieudane_operacje",
    "wersje_regul_zamknietych",
]


@dataclass(frozen=True)
class PozycjaDiagnostyki:
    """Jeden kafel/wiersz tabeli „Wyniki testów diagnostycznych"."""

    obszar: str  # "Migracje" | "Automat KSeF" | "Certyfikat" | "Reguły" | "Dysk" | "Zaległe pliki"
    status: str  # "ok" | "uwaga" | "brak"  — napis, nie kolor
    szczegoly: str  # jedno zdanie po polsku, gotowe do pokazania
    sprawdzono_tekst: str


@dataclass(frozen=True)
class StanSekretow:
    """UBOGI Z ZAŁOŻENIA: żadnego pola z wartością sekretu. To jest
    zasada, nie przeoczenie."""

    certyfikat_obecny: bool
    certyfikat_srodowisko: str
    certyfikat_wygasa_tekst: str  # "" gdy nie udało się odczytać
    certyfikat_dni_do_wygasniecia: int | None
    haslo_p12_zaszyfrowane: bool | None  # None = brak wpisu
    #: Format zapisu hasła do `.p12`, nigdy wartość: `FORMAT_HASLA_DPAPI`,
    #: `FORMAT_HASLA_JAWNY`, `FORMAT_HASLA_SYSTEMD` albo `""` (brak wpisu).
    #: `haslo_p12_zaszyfrowane` zostaje dla okna laptopa, ale na serwerze
    #: samo `True` nie mówi, CZYM zaszyfrowano.
    haslo_p12_format: str
    #: Komunikat, gdy certyfikat leży w starym, płaskim układzie katalogu sekretów
    #: i trzeba go przenieść do katalogu podmiotu; `None`, gdy nic do przeniesienia.
    przeniesienie_z_ukladu: str | None = None
    #: `True`, gdy certyfikat ma być w poświadczeniach systemd, a TEN proces ich nie dostaje (web nie dostaje
    #: `.p12`). Wtedy brak certyfikatu znaczy „nie sprawdzono tutaj”, a nie „nie ma go”.
    niesprawdzono_w_procesie: bool = False
    #: Koniec ważności certyfikatu offline (KOD II) w tym samym formacie co `certyfikat_wygasa_tekst`;
    #: "" gdy pliku nie ma. Skrzynka pilnuje go osobno: wygaśnięcie cicho psuje faktury offline.
    offline_wygasa_tekst: str = ""


@dataclass(frozen=True)
class StanSystemu:
    pozycje: tuple[PozycjaDiagnostyki, ...]
    sekrety: StanSekretow
    automat: StanAutomatu
    zdarzenia_24h: int
    nieudane_operacje: tuple[str, ...]  # operacje "*.nieudana" z dziennika
    #: "" gdy `stan_sekretow` się powiodło. Niepusty napis znaczy: `sekrety`
    #: NIESIE `_sekrety_puste` — same puste/False pola, nieodróżnialne od
    #: prawdziwego „nic nie znaleziono" bez tego pola osobno (ekran
    #: Diagnostyka, ). Bez niego `_kafel_certyfikat` w
    #: `centrum_diagnostyka.py` czytałby wyłącznie `sekrety.certyfikat_
    #: obecny=False` i pokazywałby „nie znaleziono" RÓWNIEŻ wtedy, gdy
    #: certyfikat naprawdę istnieje, ale jest uszkodzony (`SekretyError`
    #: z `core.sekrety.wczytaj_certyfikat_ksef`) — dwa różne fakty pod
    #: jednym zdaniem, a tego właśnie diagnostyka robić nie może.
    sekrety_blad: str = ""
    #: To samo co `sekrety_blad`, dla `harmonogram.stan_automatu` — bez
    #: tego pola kafel automatu w `centrum_diagnostyka.py` czytałby
    #: WYŁĄCZNIE `automat.komunikat` z pustego zastępczego `StanAutomatu`
    #: (patrz `stan_systemu` niżej) i pokazałby gotowy, ale ZMYŚLONY
    #: komunikat „Udane pobranie: NIGDY — zarejestruj zadanie…", podczas
    #: gdy prawdziwy problem jest zupełnie inny (np. `dziennik_zdarzen`
    #: nieczytelny) — ten sam błąd co `sekrety_blad`, inny obszar.
    automat_blad: str = ""
    #: To samo co `sekrety_blad`/`automat_blad`, dla `zdarzenia_od`.
    #: `dziennik_zdarzen` jest zapytaniem SQL na tym samym `conn`, którego
    #: awaria jest tej samej klasy co awaria „Migracje" (też `conn.execute`
    #: na jednej konkretnej tabeli) — nie jest to wyłącznie „baza w ogóle
    #: zniknęła": zła migracja dotykająca tylko tej tabeli, zablokowany
    #: wiersz albo uszkodzenie B-drzewa jednej tabeli wystarczą. Bez tego
    #: pola `zdarzenia_24h=0` po awarii wyglądałoby jak prawdziwe „zero
    #: zdarzeń", nie jak „nie udało się policzyć".
    zdarzenia_blad: str = ""
    #: To samo co `zdarzenia_blad`, dla `nieudane_operacje` — inne
    #: zapytanie na tej samej tabeli, licząc się osobno, bo jedno może
    #: paść bez drugiego (np. formatowanie wiersza z uszkodzonym `reason`
    #: psuje tylko listę incydentów, nie licznik zdarzeń doby).
    nieudane_operacje_blad: str = ""


FORMAT_HASLA_DPAPI = "dpapi"
FORMAT_HASLA_JAWNY = "jawny"
FORMAT_HASLA_SYSTEMD = "systemd-credentials"


def _format_hasla_p12(cfg: Konfiguracja, srodowisko: str) -> str:
    """Sam FAKT formatu zapisu hasła do `.p12` — nigdy wartość.

    Źródło `dpapi`: `FORMAT_HASLA_DPAPI` (szyfrogram), `FORMAT_HASLA_JAWNY`
    (jawny tekst do zaszyfrowania poleceniem `eliczydlo sekrety
    zaszyfruj-haslo-p12`) albo `""` (brak wpisu). Czyta WYŁĄCZNIE nazwy
    kluczy `secrets.toml`, nigdy ich wartości.

    Źródło `systemd-credentials`: `FORMAT_HASLA_SYSTEMD`, gdy istnieje
    poświadczenie `<NIP>.haslo_p12_{srodowisko}`, inaczej `""`. Sprawdza
    tylko istnienie pliku, treści nie otwiera."""
    if core_sekrety.zrodlo_sekretow(cfg) == core_sekrety.ZRODLO_SYSTEMD:
        poswiadczenie = core_sekrety.sciezka_sekretu(cfg, f"haslo_p12_{srodowisko}")
        return FORMAT_HASLA_SYSTEMD if poswiadczenie.is_file() else ""
    plik = core_sekrety.sciezka_sekretu(cfg, "secrets.toml")
    if not plik.is_file():
        return ""
    with plik.open("rb") as f:
        dane = tomllib.load(f)
    sekcja = dane.get("ksef", {})
    if sekcja.get(f"haslo_p12_{srodowisko}_dpapi"):
        return FORMAT_HASLA_DPAPI
    if sekcja.get(f"haslo_p12_{srodowisko}"):
        return FORMAT_HASLA_JAWNY
    return ""


def _haslo_p12_zaszyfrowane(format_hasla: str) -> bool | None:
    """`True` szyfrogram (DPAPI albo systemd-creds), `False` jawny tekst,
    `None` brak wpisu — pole okna laptopa, liczone z `_format_hasla_p12`."""
    if not format_hasla:
        return None
    return format_hasla != FORMAT_HASLA_JAWNY


def stan_sekretow(cfg: Konfiguracja, srodowisko: str) -> StanSekretow:
    """Jedyna funkcja tej warstwy, której wolno dotknąć `core.sekrety` na
    potrzeby GUI. Wczytuje
    certyfikat, odczytuje `not_valid_after`, po czym ODRZUCA `cert_pem` i
    `klucz` — żaden z nich nie wychodzi poza tę funkcję. Klucz prywatny
    w szczególności nie wolno przekazać dalej sygnałem do wątku
    interfejsu, nawet „tylko po to, żeby ekran odczytał datę"."""
    certyfikat = core_sekrety.wczytaj_certyfikat_ksef(cfg, srodowisko)

    wygasa_tekst = ""
    dni_do_wygasniecia: int | None = None
    if certyfikat is not None:
        cert_x509 = x509.load_pem_x509_certificate(certyfikat.cert_pem.encode("ascii"))
        wygasa = cert_x509.not_valid_after_utc
        wygasa_tekst = wygasa.strftime("%Y-%m-%d")
        dni_do_wygasniecia = (wygasa.date() - date.today()).days
    # `certyfikat` (niesie klucz prywatny — `core.sekrety.CertyfikatKSeF.klucz`)
    # kończy życie tutaj: celowo NIE jest zwracany ani przypisany dalej.
    format_hasla = _format_hasla_p12(cfg, srodowisko)

    przeniesienie = (
        core_sekrety.komunikat_ukladu_plaskiego(cfg, f"ksef-{srodowisko}.p12")
        if certyfikat is None
        else None
    )
    # Przy systemd-credentials certyfikat dostaje worker (`LoadCredentialEncrypted` w jednostce web go nie ma).
    # Brak pliku w tym procesie to więc brak dostępu, nie brak certyfikatu.
    niesprawdzono = certyfikat is None and core_sekrety.zrodlo_sekretow(cfg) == core_sekrety.ZRODLO_SYSTEMD
    wazne_do_offline = core_sekrety.wazne_do_offline_ksef(cfg, srodowisko)
    return StanSekretow(
        certyfikat_obecny=certyfikat is not None,
        certyfikat_srodowisko=srodowisko,
        certyfikat_wygasa_tekst=wygasa_tekst,
        certyfikat_dni_do_wygasniecia=dni_do_wygasniecia,
        haslo_p12_zaszyfrowane=_haslo_p12_zaszyfrowane(format_hasla),
        haslo_p12_format=format_hasla,
        przeniesienie_z_ukladu=przeniesienie,
        niesprawdzono_w_procesie=niesprawdzono,
        offline_wygasa_tekst="" if wazne_do_offline is None else wazne_do_offline.strftime("%Y-%m-%d"),
    )


#: Wpis dziennika z datami ważności certyfikatów KSeF, zapisywany przez pobranie z plikami .p12.
OPERACJA_CERTYFIKAT_WAZNY = "ksef_certyfikat_wazny"
ENCJA_CERTYFIKAT_KSEF = "ksef_certyfikat"


@dataclass(frozen=True)
class ZapisCertyfikatu:
    """Daty ważności certyfikatów środowiska z ostatniego wpisu dziennika. `""` znaczy brak pliku w chwili zapisu."""

    wygasa: str
    offline_wygasa: str


def zapisz_certyfikat_do_dziennika(conn: sqlite3.Connection, cfg: Konfiguracja, srodowisko: str) -> str | None:
    """Dopisuje do dziennika daty ważności certyfikatów środowiska, gdy zmieniły się względem ostatniego wpisu.
    Wołający trzyma transakcję. Zwraca ostrzeżenie z przyczyną, gdy pliku nie da się odczytać, inaczej `None`.

    Nieczytelny plik nie przerywa pobrania: skrzynka pokaże stary wpis albo brak daty, a wynik pobrania niesie
    ostrzeżenie. Proces web nie ma plików .p12, więc wpis w dzienniku jest jedynym śladem daty, jaki widzi web.
    """
    try:
        stan = stan_sekretow(cfg, srodowisko)
    except SekretyError as blad:
        return (
            f"Nie udało się odczytać daty certyfikatu KSeF (środowisko {srodowisko}): {blad}. "
            "Pobranie poszło dalej; data wróci po następnym poprawnym odczycie."
        )
    nowy = ZapisCertyfikatu(wygasa=stan.certyfikat_wygasa_tekst, offline_wygasa=stan.offline_wygasa_tekst)
    if ostatni_zapis_certyfikatu(conn, srodowisko) == nowy:
        return None
    dziennik.zapisz(
        conn,
        operacja=OPERACJA_CERTYFIKAT_WAZNY,
        encja=ENCJA_CERTYFIKAT_KSEF,
        dane_po={
            "srodowisko": srodowisko,
            "wygasa": nowy.wygasa,
            "offline_wygasa": nowy.offline_wygasa,
        },
    )
    return None


def ostatni_zapis_certyfikatu(conn: sqlite3.Connection, srodowisko: str) -> ZapisCertyfikatu | None:
    """Ostatni wpis dziennika o certyfikacie tego środowiska albo `None`, gdy żaden nie istnieje."""
    for wiersz in reversed(dziennik.wpisy(conn, encja=ENCJA_CERTYFIKAT_KSEF)):
        dane = json.loads(wiersz["dane_po"] or "{}")
        if dane.get("srodowisko") == srodowisko:
            return ZapisCertyfikatu(wygasa=dane.get("wygasa", ""), offline_wygasa=dane.get("offline_wygasa", ""))
    return None


def zdarzenia_od(conn: sqlite3.Connection, *, od: datetime) -> int:
    """Liczba wpisów `dziennik_zdarzen` od `od` (włącznie) do teraz —
    kafel „Audyt — Zdarzenia (24h)". `core.dziennik.wpisy` zwraca
    wszystko bez filtru czasu, stąd osobna funkcja.

    Porównanie robi SQLite (`strftime`), żeby dokładnie odtworzyć format
    zapisywany przy INSERT (DEFAULT w migracji 0001) i uniknąć rozjazdu
    precyzji ułamka sekundy między Pythonem a SQLite.

    `od` ze strefą: dziennik trzyma UTC, więc granica idzie w UTC. Czas
    lokalny bez strefy dawał tu przesunięcie o różnicę stref (2 h latem)."""
    if od.tzinfo is None:
        raise ValueError("zdarzenia_od: `od` musi mieć strefę czasową")
    granica = conn.execute(
        "SELECT strftime('%Y-%m-%dT%H:%M:%fZ', ?)",
        (od.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),),
    ).fetchone()[0]
    wynik = conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE ts >= ?", (granica,)
    ).fetchone()[0]
    return int(wynik)


def _komunikat_bledu(dane_po: str | None) -> str:
    """Pole `komunikat` z `dane_po` wpisu `*.nieudana`. `core.dziennik` zapisuje tam JSON z treścią
    wyjątku. Brak pola albo zły zapis daje pusty napis, a lista pokazuje samą operację."""
    if not dane_po:
        return ""
    try:
        dane = json.loads(dane_po)
    except json.JSONDecodeError:
        return ""
    komunikat = dane.get("komunikat") if isinstance(dane, dict) else None
    return komunikat.strip() if isinstance(komunikat, str) else ""


def _opis_incydentu(wiersz: sqlite3.Row) -> str:
    """Jedna pozycja listy incydentów: kiedy i co padło, a po myślniku treść błędu. `reason` to
    powód uruchomienia polecenia, nie błąd, więc go tu nie ma."""
    opis = f"{wiersz['ts']} {wiersz['operacja']} ({wiersz['encja']})"
    komunikat = _komunikat_bledu(wiersz["dane_po"])
    return f"{opis} — {komunikat}" if komunikat else opis


#: Udany bieg, który zamyka porażkę operacji (`operacja` bez sufiksu `.nieudana`). Brak wpisu to ta sama
#: operacja. Dokończenie księgowania i dekretacji zapisują sukces pod własną nazwą, a nie pod nazwą porażki.
_ZAMYKAJACE_SUKCES: dict[str, tuple[str, ...]] = {
    "faktura_zaksiegowanie": ("faktura_zaksiegowanie", "faktura_dokonczenie_ksiegowania"),
    "faktura_korygujaca_zaksiegowanie": (
        "faktura_korygujaca_zaksiegowana",
        "faktura_dokonczenie_ksiegowania",
        "faktura_dokonczenie_dekretacji",
    ),
    "faktura_dekretacja": ("faktura_dekretacja", "faktura_dokonczenie_dekretacji"),
}


def nieudane_operacje(conn: sqlite3.Connection, *, limit: int = 50) -> tuple[sqlite3.Row, ...]:
    """Wpisy `*.nieudana` z dziennika — treść panelu „Incydenty”. Wpis zostaje otwarty, dopóki
    później nie ma udanego biegu zamykającej operacji na tym samym obiekcie (ta sama `encja` i `encja_id`).
    Bez tego odfiltrowania martwe wpisy zapełniałyby listę na zawsze. Odczyt, nic nie mutuje. Zwracanie
    `sqlite3.Row` do GUI ma precedens: `uslugi.ksef.otwarte_proby`."""
    conn.row_factory = sqlite3.Row
    porazki = conn.execute(
        "SELECT * FROM dziennik_zdarzen WHERE operacja LIKE '%.nieudana' ORDER BY id DESC"
    ).fetchall()
    otwarte: list[sqlite3.Row] = []
    for porazka in porazki:
        baza = str(porazka["operacja"])[: -len(".nieudana")]
        zamykajace = _ZAMYKAJACE_SUKCES.get(baza, (baza,))
        znaki = ", ".join("?" for _ in zamykajace)
        zamknieta = conn.execute(
            f"SELECT 1 FROM dziennik_zdarzen WHERE id > ? AND operacja IN ({znaki}) "
            "AND encja = ? AND encja_id IS ? LIMIT 1",
            (porazka["id"], *zamykajace, porazka["encja"], porazka["encja_id"]),
        ).fetchone()
        if zamknieta is None:
            otwarte.append(porazka)
            if len(otwarte) >= limit:
                break
    return tuple(otwarte)


def wersje_regul_zamknietych(conn: sqlite3.Connection, rok: int) -> tuple[tuple[str, str], ...]:
    """Pary (miesiąc, wersja reguł) dla zamkniętych miesięcy danego roku.
    `"nie zapisano"` dla miesięcy zamkniętych PRZED migracją 0021, gdzie
    `zamkniecie_miesiaca.wersja_regul` jest `NULL` — zmyślenie im wersji
    byłoby wpisaniem do księgi czegoś, czego w chwili zamknięcia nie
    było. Odczyt, nic
    nie mutuje."""
    wiersze = conn.execute(
        "SELECT okres, wersja_regul FROM zamkniecie_miesiaca "
        "WHERE okres LIKE ? ORDER BY okres",
        (f"{rok}-%",),
    ).fetchall()
    return tuple(
        (str(okres), "nie zapisano" if wersja is None else str(wersja))
        for okres, wersja in wiersze
    )


def _policz_pozycja_migracje(conn: sqlite3.Connection, *, sprawdzono_tekst: str) -> PozycjaDiagnostyki:
    zastosowane = db.zastosowane_migracje(conn)
    dostepne = db.dostepne_migracje()
    zalegle = [plik.stem for plik in dostepne if plik.stem not in zastosowane]
    ostatnia = conn.execute(
        "SELECT wersja, zastosowano FROM schema_migrations ORDER BY zastosowano DESC LIMIT 1"
    ).fetchone()

    if ostatnia is None:
        szczegoly = "Brak zastosowanych migracji."
    else:
        szczegoly = f"Ostatnia zastosowana migracja: {ostatnia[0]} ({ostatnia[1]})."
    if zalegle:
        szczegoly += f" Zaległe migracje: {len(zalegle)} ({', '.join(zalegle)})."

    return PozycjaDiagnostyki(
        obszar="Migracje",
        status="uwaga" if zalegle else "ok",
        szczegoly=szczegoly,
        sprawdzono_tekst=sprawdzono_tekst,
    )


def _policz_pozycja_automat(automat: StanAutomatu, *, sprawdzono_tekst: str) -> PozycjaDiagnostyki:
    if automat.ostatni_udany_pull is None:
        status = "brak"
    elif automat.w_porzadku:
        status = "ok"
    else:
        status = "uwaga"
    return PozycjaDiagnostyki(
        obszar="Automat KSeF",
        status=status,
        szczegoly=automat.komunikat,
        sprawdzono_tekst=sprawdzono_tekst,
    )


#: Od ilu dni przed końcem ważności certyfikatu KSeF pozycja jest „uwaga”. Ten sam próg
#: wpisuje skrzynka: nowy certyfikat wymaga wniosku i czasu na obsługę, a po wygaśnięciu
#: uwierzytelnienie się nie uda.
DNI_OSTRZEZENIA_CERTYFIKATU_KSEF = 30


#: Dla prod program nie składa wniosku o certyfikat (`ksef.certyfikaty.SRODOWISKA_WNIOSKU` to test i demo),
#: więc zdanie wskazuje aplikację KSeF zamiast polecenia, które dla prod zawsze odmawia.
CERTYFIKAT_PROD_CO_ZROBIC = (
    "Program nie składa wniosku o certyfikat dla prod. Nowy certyfikat złóż w aplikacji KSeF i wgraj go do "
    "sekretów tego podmiotu jako ksef-prod.p12 (na serwerze poświadczenie systemd z NIP-em w nazwie). "
    "Jeżeli aplikacja da osobno klucz (.key) i certyfikat (.crt), złóż je w jeden plik .p12: openssl pkcs12 -export "
    "-inkey plik.key -in plik.crt -out ksef-prod.p12. Hasło pliku .p12 zapisz w sekretach jako haslo_p12_prod."
)


def certyfikat_waznosc_tekst(sekrety_stan: StanSekretow) -> str:
    """Fraza o ważności certyfikatu KSeF dla okna, strony i pozycji: "wygasa 2026-12-01 (za 10 dni)",
    a po terminie "wygasł 2026-11-01 (30 dni temu)". Dni liczy ta funkcja, nie wołający."""
    dni = sekrety_stan.certyfikat_dni_do_wygasniecia
    if dni is None:
        return "jest, ale termin jego ważności nie został odczytany"
    if dni < 0:
        return f"wygasł {sekrety_stan.certyfikat_wygasa_tekst} ({-dni} dni temu)"
    return f"wygasa {sekrety_stan.certyfikat_wygasa_tekst} (za {dni} dni)"


def _zdanie_o_terminie_certyfikatu(sekrety_stan: StanSekretow) -> str:
    """Zdanie pozycji diagnostyki: termin, a w oknie `DNI_OSTRZEZENIA_CERTYFIKATU_KSEF` i po nim także co zrobić."""
    srodowisko = sekrety_stan.certyfikat_srodowisko
    dni = sekrety_stan.certyfikat_dni_do_wygasniecia
    zdanie = f"Certyfikat KSeF ({srodowisko}) {certyfikat_waznosc_tekst(sekrety_stan)}."
    if dni is None or dni > DNI_OSTRZEZENIA_CERTYFIKATU_KSEF:
        return zdanie
    if dni < 0:
        zdanie += " Wysyłki i pobrania KSeF nie przejdą, dopóki nie będzie nowego certyfikatu"
        if srodowisko == "prod":
            return f"{zdanie}. {CERTYFIKAT_PROD_CO_ZROBIC}"
        return f"{zdanie}: python -m eliczydlo ksef certyfikat-wniosek."
    if srodowisko == "prod":
        return (
            f"{zdanie} Nowy certyfikat dla prod trzeba złożyć w aplikacji KSeF przed tym dniem. "
            f"{CERTYFIKAT_PROD_CO_ZROBIC}"
        )
    return f"{zdanie} Wniosek o nowy certyfikat trzeba złożyć przed tym dniem."


def _policz_pozycja_certyfikat(
    sekrety_stan: StanSekretow, *, sprawdzono_tekst: str
) -> PozycjaDiagnostyki:
    if not sekrety_stan.certyfikat_obecny and sekrety_stan.niesprawdzono_w_procesie:
        return PozycjaDiagnostyki(
            obszar="Certyfikat",
            status="uwaga",
            szczegoly=(
                "Nie sprawdzono w tym procesie: źródłem sekretów są poświadczenia systemd, a certyfikatu KSeF "
                f"({sekrety_stan.certyfikat_srodowisko}) tu nie widać. Termin ważności nie jest tu odczytywany."
            ),
            sprawdzono_tekst=sprawdzono_tekst,
        )
    if not sekrety_stan.certyfikat_obecny:
        return PozycjaDiagnostyki(
            obszar="Certyfikat",
            status="brak",
            szczegoly=(
                "Nie znaleziono certyfikatu KSeF dla środowiska "
                f"{sekrety_stan.certyfikat_srodowisko}."
                + (f" {sekrety_stan.przeniesienie_z_ukladu}" if sekrety_stan.przeniesienie_z_ukladu else "")
            ),
            sprawdzono_tekst=sprawdzono_tekst,
        )
    dni = sekrety_stan.certyfikat_dni_do_wygasniecia
    return PozycjaDiagnostyki(
        obszar="Certyfikat",
        status="uwaga" if dni is None or dni <= DNI_OSTRZEZENIA_CERTYFIKATU_KSEF else "ok",
        szczegoly=_zdanie_o_terminie_certyfikatu(sekrety_stan),
        sprawdzono_tekst=sprawdzono_tekst,
    )


def _policz_pozycja_reguly(na_dzien: date, *, sprawdzono_tekst: str) -> PozycjaDiagnostyki:
    wersja = rejestr_regul.wersja_regul(na_dzien)
    niepelna = rejestr_regul.czy_stempel_niepelny(wersja)
    return PozycjaDiagnostyki(
        obszar="Reguły",
        status="uwaga" if niepelna else "ok",
        szczegoly=f"Wersja reguł obowiązująca {na_dzien.isoformat()}: {wersja}.",
        sprawdzono_tekst=sprawdzono_tekst,
    )


def _policz_pozycja_dysk(cfg: Konfiguracja, *, sprawdzono_tekst: str) -> PozycjaDiagnostyki:
    sciezka_bazy = cfg.sciezka("baza_danych")
    uzycie = shutil.disk_usage(sciezka_bazy.parent)
    wolne_gb = uzycie.free / (1024**3)
    razem_gb = uzycie.total / (1024**3)
    procent_wolne = 100.0 * uzycie.free / uzycie.total if uzycie.total else 0.0
    # Zapas na zapis i kopię: co najmniej 1 GiB, a przy dużej bazie dwa jej rozmiary.
    prog = 1024**3
    if sciezka_bazy.exists():
        prog = max(prog, 2 * sciezka_bazy.stat().st_size)
    szczegoly = f"Wolne: {wolne_gb:.1f} GB z {razem_gb:.1f} GB ({procent_wolne:.0f}%)."
    malo_miejsca = uzycie.free < prog
    if malo_miejsca:
        szczegoly += " Zwolnij miejsce: zapis i kopia mogą się nie udać."
    return PozycjaDiagnostyki(
        obszar="Dysk",
        status="uwaga" if malo_miejsca else "ok",
        szczegoly=szczegoly,
        sprawdzono_tekst=sprawdzono_tekst,
    )


def _policz_pozycja_zalegle(conn: sqlite3.Connection, *, sprawdzono_tekst: str) -> PozycjaDiagnostyki:
    """Pliki, których zapis nie wyszedł na dysk po commicie wpisu (`plik_oczekujacy`). Pusta kolejka to `ok`.
    Naprawa jest w Centrum systemu > Diagnostyka: przycisk „Zapisz zaległe pliki” (albo `eliczydlo plik ponow`)."""
    sciezki = uslugi_eksport.zalegle_pliki(conn)
    if not sciezki:
        return PozycjaDiagnostyki(
            obszar="Zaległe pliki",
            status="ok",
            szczegoly="Nie ma plików czekających na zapis.",
            sprawdzono_tekst=sprawdzono_tekst,
        )
    lista = ", ".join(str(sciezka) for sciezka in sciezki)
    return PozycjaDiagnostyki(
        obszar="Zaległe pliki",
        status="uwaga",
        szczegoly=(
            f"Pliki niezapisane na dysku ({len(sciezki)}): {lista}. Centrum systemu > Diagnostyka, "
            "przycisk „Zapisz zaległe pliki”."
        ),
        sprawdzono_tekst=sprawdzono_tekst,
    )


def _pozycja_bezpiecznie(
    obszar: str, licz: Callable[[], PozycjaDiagnostyki], *, sprawdzono_tekst: str
) -> PozycjaDiagnostyki:
    """Woła `licz`; awaria NIE gasi pozostałych pozycji (diagnostyka,
    która gaśnie w całości przy jednej awarii, jest bezużyteczna
    dokładnie wtedy, gdy jest potrzebna) — wraca jako pozycja o statusie
    `"brak"` z treścią
    wyjątku zamiast propagować go dalej i zgasić resztę."""
    try:
        return licz()
    except Exception as blad:  # noqa: BLE001 — patrz docstring: izolacja awarii per obszar
        return PozycjaDiagnostyki(
            obszar=obszar,
            status="brak",
            szczegoly=f"Nie udało się sprawdzić: {blad}",
            sprawdzono_tekst=sprawdzono_tekst,
        )


def _sekrety_puste(srodowisko: str) -> StanSekretow:
    """Stan „nie udało się sprawdzić" — używany, gdy `stan_sekretow` sama
    rzuci wyjątek (np. `core.sekrety.SekretyError` na uszkodzonym pliku
    `.p12`); `_policz_pozycja_certyfikat` i tak nie jest wtedy wołana —
    patrz `blad_sekretow` w `stan_systemu`."""
    return StanSekretow(
        certyfikat_obecny=False,
        certyfikat_srodowisko=srodowisko,
        certyfikat_wygasa_tekst="",
        certyfikat_dni_do_wygasniecia=None,
        haslo_p12_zaszyfrowane=None,
        haslo_p12_format="",
    )


def stan_systemu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    teraz: datetime,
    pytaj_system: bool = True,
) -> StanSystemu:
    """Agregat sześciu obszarów diagnostyki (tylko to, co program już
    wie) + zdarzenia doby + nieudane operacje. Czysty odczyt — żadna z
    sześciu pozycji nic nie mutuje.

    `pytaj_system=False` pomija `schtasks` (wzorzec:
    `uslugi.harmonogram.ostrzezenie_dla_pulpitu`) — wywołanie procesu
    zewnętrznego zamraża wątek na czas zapytania (do 20 s, timeout w
    `harmonogram.zapytaj_schtasks`). Ekran Diagnostyki wchodzi się
    rzadko, stąd domyślne
    `True`; testy i podglądy szybkie ustawiają `False`.

    Awaria pojedynczego obszaru NIE gasi pozostałych — sześć pozycji przez
    `_pozycja_bezpiecznie`, „Automat KSeF"/"Certyfikat" własnym try/except
    (bo ich wynik jest też osobnym polem `StanSystemu`), `zdarzenia_24h`/
    `nieudane_operacje` tak samo, tym samym wzorcem.

    `teraz` ze strefą (wołający podają `datetime.now(UTC)`): dziennik
    zdarzeń zapisuje UTC z `Z`, a odejmowanie czasu bez strefy od czasu ze
    strefą wywracało „Automat KSeF” (`can't subtract offset-naive and
    offset-aware datetimes`). Godzina sprawdzenia i dzień
    reguł idą w czasie lokalnym maszyny, bo tak czyta je właściciel."""
    if teraz.tzinfo is None:
        raise ValueError("stan_systemu: `teraz` musi mieć strefę czasową (datetime.now(UTC))")
    lokalnie = teraz.astimezone()
    sprawdzono_tekst = lokalnie.strftime("%Y-%m-%d %H:%M")

    # Nazwa zadania TEGO podmiotu: bez niej ekran pytał o
    # jedną, wspólną nazwę i drugi podmiot zawsze widział zielony automat
    # pierwszego, także gdy własnego nie miał.
    #
    # Nazwa i system harmonogramu zależą od `[harmonogram] system`; brak
    # klucza (odmowa, reguła 5) ląduje w `automat_blad` jak każda inna
    # awaria tego obszaru, zamiast wywracać cały ekran Diagnostyki.
    zadanie_podmiotu = ""

    try:
        zadanie_podmiotu = harmonogram.nazwa_zadania(cfg)
        if not pytaj_system:
            automat = harmonogram.stan_automatu(
                conn,
                teraz=teraz,
                nazwa_zadania_podmiotu=zadanie_podmiotu,
                zapytaj_system=lambda: None,
                wysylka_wymagana=harmonogram.wysylka_kopii_wymagana(cfg),
            )
        elif harmonogram.system_harmonogramu(cfg) == harmonogram.SYSTEM_SYSTEMD:
            automat = harmonogram.stan_automatu(
                conn,
                teraz=teraz,
                nazwa_zadania_podmiotu=zadanie_podmiotu,
                zapytaj_szczegoly=harmonogram.zapytaj_systemd_szczegoly,
                wysylka_wymagana=harmonogram.wysylka_kopii_wymagana(cfg),
            )
        else:
            automat = harmonogram.stan_automatu(
                conn,
                teraz=teraz,
                nazwa_zadania_podmiotu=zadanie_podmiotu,
                zapytaj_system=None,
                wysylka_wymagana=harmonogram.wysylka_kopii_wymagana(cfg),
            )
        blad_automatu: str | None = None
    except Exception as blad:  # noqa: BLE001 — izolacja awarii per obszar, patrz niżej
        automat = StanAutomatu(
            nazwa_zadania=zadanie_podmiotu,
            zadanie_w_systemie=None,
            ostatni_udany_pull=None,
            ostatni_start_pulla=None,
            dni_bez_pobrania=None,
            przerwany=False,
        )
        blad_automatu = str(blad)

    try:
        sekrety_stan = stan_sekretow(cfg, cfg.ksef_srodowisko_domyslne)
        blad_sekretow: str | None = None
    except Exception as blad:  # noqa: BLE001 — izolacja awarii per obszar, patrz niżej
        sekrety_stan = _sekrety_puste(cfg.ksef_srodowisko_domyslne)
        blad_sekretow = str(blad)

    pozycja_automat = (
        _policz_pozycja_automat(automat, sprawdzono_tekst=sprawdzono_tekst)
        if blad_automatu is None
        else PozycjaDiagnostyki(
            obszar="Automat KSeF",
            status="brak",
            szczegoly=f"Nie udało się sprawdzić: {blad_automatu}",
            sprawdzono_tekst=sprawdzono_tekst,
        )
    )
    pozycja_certyfikat = (
        _policz_pozycja_certyfikat(sekrety_stan, sprawdzono_tekst=sprawdzono_tekst)
        if blad_sekretow is None
        else PozycjaDiagnostyki(
            obszar="Certyfikat",
            status="brak",
            szczegoly=f"Nie udało się sprawdzić: {blad_sekretow}",
            sprawdzono_tekst=sprawdzono_tekst,
        )
    )

    pozycje = (
        _pozycja_bezpiecznie(
            "Migracje",
            lambda: _policz_pozycja_migracje(conn, sprawdzono_tekst=sprawdzono_tekst),
            sprawdzono_tekst=sprawdzono_tekst,
        ),
        pozycja_automat,
        pozycja_certyfikat,
        _pozycja_bezpiecznie(
            "Reguły",
            lambda: _policz_pozycja_reguly(lokalnie.date(), sprawdzono_tekst=sprawdzono_tekst),
            sprawdzono_tekst=sprawdzono_tekst,
        ),
        _pozycja_bezpiecznie(
            "Dysk",
            lambda: _policz_pozycja_dysk(cfg, sprawdzono_tekst=sprawdzono_tekst),
            sprawdzono_tekst=sprawdzono_tekst,
        ),
        _pozycja_bezpiecznie(
            "Zaległe pliki",
            lambda: _policz_pozycja_zalegle(conn, sprawdzono_tekst=sprawdzono_tekst),
            sprawdzono_tekst=sprawdzono_tekst,
        ),
    )

    #: `zdarzenia_od`/`nieudane_operacje` czytają tę samą tabelę
    # `dziennik_zdarzen` co „Migracje" czyta `schema_migrations` przez ten
    # sam `conn` — tej samej klasy ryzyko (jedna tabela, jedno zapytanie),
    # więc izolowane osobno, żeby wynik jednej awarii nie kasował już
    # policzonych `pozycje` powyżej (patrz `zdarzenia_blad`/`nieudane_
    # operacje_blad` w `StanSystemu`).
    try:
        zdarzenia_24h = zdarzenia_od(conn, od=teraz - timedelta(hours=24))
        blad_zdarzen: str | None = None
    except Exception as blad:  # noqa: BLE001 — izolacja awarii per obszar, patrz niżej
        zdarzenia_24h = 0
        blad_zdarzen = str(blad)

    try:
        nieudane = nieudane_operacje(conn)
        nieudane_teksty = tuple(_opis_incydentu(w) for w in nieudane)
        blad_nieudanych: str | None = None
    except Exception as blad:  # noqa: BLE001 — izolacja awarii per obszar, patrz niżej
        nieudane_teksty = ()
        blad_nieudanych = str(blad)

    return StanSystemu(
        pozycje=pozycje,
        sekrety=sekrety_stan,
        automat=automat,
        zdarzenia_24h=zdarzenia_24h,
        nieudane_operacje=nieudane_teksty,
        sekrety_blad="" if blad_sekretow is None else blad_sekretow,
        automat_blad="" if blad_automatu is None else blad_automatu,
        zdarzenia_blad="" if blad_zdarzen is None else blad_zdarzen,
        nieudane_operacje_blad="" if blad_nieudanych is None else blad_nieudanych,
    )
