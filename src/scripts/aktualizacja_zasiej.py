"""Zasiew bazy STARĄ wersją programu przed aktualizacją (krok `aktualizacja.yml`).

Uruchamiany interpreterem z venv STAREJ wersji, z tego pliku z drzewa NOWEJ wersji:
    python src/scripts/aktualizacja_zasiej.py <jdg|spolka> <katalog> \
        --wariant <podstawowe|graniczne> --stare-drzewo <stare drzewo>

Katalog musi być nowy, pusty i leżeć poza repozytorium. Skrypt:
- ładuje `_zrzuty_dane.py` ZE STAREGO drzewa po ścieżce, a nie przez `import`: `sys.path[0]`
  to katalog tego skryptu, czyli nowe drzewo, i zwykły `import` wziąłby nowy plik;
- zakłada config i bazę: JDG przez `config_piaskownicy` i `zasiej` starego drzewa, spółkę
  przez `inicjacja.zaloz_podmiot`, plan kont i dekrety jak w `zrzuty_gui_spolka.py` starej
  wersji (tamten plik importuje PySide6, więc nie jest importowany);
- w wariancie `graniczne` dokłada przypadki danych drogą programu starej wersji (opis poniżej);
- zapisuje `dane/przed.json` (zastosowane migracje, sekwencje, tabele, stan ksiąg z CLI starej
  wersji) i `zasiew.json` w katalogu głównym, z którego czyta krok sprawdzenia.

Kwoty ksiąg są liczone CLI starej wersji. Odmowa CLI na świeżym zasiewie przerywa krok.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import sqlite3
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import _aktualizacja_wspolne as wspolne

import _aktualizacja_przeniesienia as przeniesienia

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import kontekst as core_kontekst
from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi

KORZEN_REPO = Path(__file__).resolve().parents[2]
ROK = wspolne.ROK
#: Osoba odpowiedzialna za księgi spółki na zasiewie (dane fikcyjne).
OSOBA_ODPOWIEDZIALNA = "Anna Testowa"

#: Dekrety spółki z `zrzuty_gui_spolka.py` starej wersji (konta wzorcowe, kwoty zmyślone).
DEKRETY: tuple[tuple[date, str, list[tuple[str, Literal["Wn", "Ma"], str]]], ...] = (
    (date(ROK, 1, 2), "Wniesienie kapitału zakładowego", [
        ("130", "Wn", "50000.00"), ("800", "Ma", "50000.00"),
    ]),
    (date(ROK, 1, 31), "FS 1/2026 projekt identyfikacji wizualnej", [
        ("200", "Wn", "14760.00"), ("700", "Ma", "12000.00"), ("221", "Ma", "2760.00"),
    ]),
    (date(ROK, 2, 5), "FZ 118/2026 najem biura, luty", [
        ("402", "Wn", "2800.00"), ("222", "Wn", "644.00"), ("210", "Ma", "3444.00"),
    ]),
    (date(ROK, 2, 20), "Zapłata za FS 1/2026", [
        ("130", "Wn", "14760.00"), ("200", "Ma", "14760.00"),
    ]),
    (date(ROK, 3, 10), "FZ 77/2026 licencje oprogramowania graficznego", [
        ("402", "Wn", "1450.00"), ("222", "Wn", "333.50"), ("210", "Ma", "1783.50"),
    ]),
    (date(ROK, 3, 31), "Lista płac, marzec", [
        ("404", "Wn", "9200.00"), ("230", "Ma", "9200.00"),
    ]),
    (date(ROK, 4, 15), "FS 2/2026 kampania reklamowa, kwiecień", [
        ("200", "Wn", "22140.00"), ("700", "Ma", "18000.00"), ("221", "Ma", "4140.00"),
    ]),
    (date(ROK, 4, 30), "Zakup materiałów biurowych za gotówkę", [
        ("401", "Wn", "310.00"), ("100", "Ma", "310.00"),
    ]),
)


def _kontekst(powod: str, entity_id: str) -> core_kontekst.Kontekst:
    # `source="test"`: zasiew uruchamia narzędzie testowe, nie okno ani CLI użytkownika.
    return core_kontekst.Kontekst.nowy(entity_id=entity_id, source="test", reason=powod)


def _zaladuj_zrzuty_dane(stare: Path) -> ModuleType:
    """`_zrzuty_dane.py` starej wersji, po ścieżce. Zwykły import wziąłby plik z nowego drzewa."""
    sciezka = stare / "src" / "scripts" / "_zrzuty_dane.py"
    if not sciezka.is_file():
        raise SystemExit(f"Brak {sciezka}: stare drzewo nie ma _zrzuty_dane.py.")
    spec = importlib.util.spec_from_file_location("_zrzuty_dane_stare", sciezka)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Nie da się wczytać {sciezka}.")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def _kod_wlasciciela_05_10_02(zr: ModuleType) -> None:
    """Wariant graniczny JDG: właściciel ma w kartotece kod tytułu 05 10 02 (niepełnosprawność
    w końcówce) zamiast 05 10 00 z `zasiej`.

    Zasiew nadal zapisuje okres przez `polecenia.zapisz_okres_ubezpieczenia` starej wersji, czyli
    przez funkcję programu, a nie przez UPDATE w bazie. Podmieniamy tylko argument `kod_tytulu`:
    program sam go normalizuje do postaci z bazy (`051002`, bez spacji, bo CHECK migracji 0026
    przyjmuje wyłącznie sześć cyfr). Każde inne wywołanie przerywa zasiew."""
    oryginal = zr.polecenia.zapisz_okres_ubezpieczenia

    def z_kodem_05_10_02(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("kod_tytulu") != "05 10 00":
            raise SystemExit(f"Zasiew oczekiwał okresu 05 10 00, jest {kwargs.get('kod_tytulu')!r}.")
        kwargs["kod_tytulu"] = "05 10 02"
        return oryginal(*args, **kwargs)

    zr.polecenia.zapisz_okres_ubezpieczenia = z_kodem_05_10_02


def _zaloz_jdg(zr: ModuleType, katalog: Path, wariant: str) -> tuple[Path, Path, None]:
    (katalog / "dane").mkdir(parents=True, exist_ok=True)
    konfiguracja = katalog / "config.toml"
    konfiguracja.write_text(zr.config_piaskownicy(katalog), encoding="utf-8")
    cfg = core_config.wczytaj(sciezka_config=konfiguracja)
    baza = cfg.sciezka("baza_danych")
    if wariant == "graniczne":
        _kod_wlasciciela_05_10_02(zr)
    zr.zasiej(cfg, baza)
    return konfiguracja, baza, None


def _wariant_graniczny_spolka(conn: Any, okres: int, kontekst: core_kontekst.Kontekst) -> None:
    """Przypadki z migracji, które mogą przerwać aktualizację albo zmienić własne konto.

    1. Dwie różnice NKUP z tym samym okresem DRA w opisie. Migracja 0087 wstawia do
       `nkup_dra` okres DRA z opisu, a `nkup_dra.dra_okres` ma UNIQUE, więc drugi wiersz
       przerywa migrację. Stara wersja pozwala na to drogą `cit roznica dodaj`
       (`uslugi.cit.zapisz_roznice`): opis to wolny tekst i nic nie sprawdza powtórki okresu DRA.
    2. Własne konta 138, 201, 802 (`uslugi.ksiegi.dodaj_konto`). Migracje 0092 i 0434 dopisują
       te numery tylko `WHERE NOT EXISTS`, więc własne konto ma przetrwać nietknięte. Konto,
       które plan wzorcowy już ma (201 w wersji 0434), zostaje wzorcowe: tej drogi programu nie
       ma, więc taki stan nie powstanie i tego wariantu nie da się zasiać."""
    for numer, nazwa in (
        ("138", "Własny kredyt krótkoterminowy"),
        ("201", "Własne zaliczki od odbiorców"),
        ("802", "Własny kapitał rezerwowy"),
    ):
        if conn.execute("SELECT 1 FROM konto WHERE numer = ?", (numer,)).fetchone() is not None:
            continue
        uslugi_ksiegi.dodaj_konto(
            conn,
            kontekst=kontekst,
            numer=numer,
            nazwa=nazwa,
            rodzaj="bilansowe",  # type: ignore[arg-type]
            typ_salda="Ma",  # type: ignore[arg-type]
            obowiazuje_od=date(ROK, 1, 1),
        )
    opis = "nkup: składki płatnika za 03/2026 (DRA 2026-03) nieopłacone w terminie 20.04.2026"
    for dopisek in ("", " (druga pozycja)"):
        uslugi_cit.zapisz_roznice(
            conn,
            kontekst=kontekst,
            okres_id=okres,
            data_ujecia=date(ROK, 3, 31),
            rodzaj="nkup",
            kwota=Decimal("500.00"),
            opis=opis + dopisek,
            podstawa_prawna="dane testowe: art. 16 ust. 1 ustawy o CIT",
            dekret_id=None,
        )


def _zaloz_spolke(zr: ModuleType, katalog: Path, wariant: str) -> tuple[Path, Path, int]:
    nip = zr.NIP_SPOLKI
    wynik = inicjacja.zaloz_podmiot(
        katalog / "firma-spzoo",
        kontekst=_kontekst("aktualizacja: zasiew spółki", nip),
        nip=nip,
        nazwa=zr.NAZWA_SPOLKI,
        data_rozpoczecia=date(ROK, 1, 1),
        rejestr=katalog / "podmioty.toml",
        forma_prawna="sp_zoo",
    )
    kontekst = _kontekst("aktualizacja: zasiew ksiąg", nip)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        okres = uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst,
            nazwa=f"Rok obrotowy {ROK}",
            data_od=date(ROK, 1, 1),
            data_do=date(ROK, 12, 31),
        )
        if not isinstance(okres, int):
            raise SystemExit(f"otworz_okres_obrotowy zwrócił {okres!r}, oczekiwano id okresu.")
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
        # Dekret bez osoby odpowiedzialnej za księgi jest odmawiany (UoR art. 14 ust. 4). Wersja bez
        # modułu `ksiegi.osoba` (v0.1.0) takiej reguły nie zna, więc warunek to obecność modułu.
        # Osobę wskazuje usługa, z której korzysta CLI `ksiegi osoba ustal`.
        if importlib.util.find_spec("eliczydlo.ksiegi.osoba") is not None:
            uslugi_ksiegi.ustal_osobe_ksiag(
                conn, kontekst=kontekst, nazwa=OSOBA_ODPOWIEDZIALNA, od=date(ROK, 1, 1)
            )
        for dzien, opis, pozycje in DEKRETY:
            uslugi_ksiegi.zaksieguj_dekret(
                conn,
                kontekst=kontekst,
                data_operacji=dzien,
                data_zaksiegowania=dzien,
                opis=opis,
                pozycje=[
                    PozycjaDekretu(konto, strona, Decimal(kwota))
                    for konto, strona, kwota in pozycje
                ],
            )
        if wariant == "graniczne":
            _wariant_graniczny_spolka(conn, okres, kontekst)
    finally:
        conn.close()
    return wynik.plik_config, wynik.sciezka_bazy, okres


#: Numer KSeF w kształcie z `_zrzuty_dane` (NIP, data, 12 + 2 znaki szesnastkowe). Wyliczony z numeru faktury.
PESEL_WLASCICIELA = "90010100016"
#: Fikcyjny PESEL małżonka z poprawną sumą kontrolną (urodzony 1944-05-14).
PESEL_MALZONKA = "44051401458"
#: Fikcyjny NIP małżonka (pula testowa, poprawna suma kontrolna).
NIP_MALZONKA = "1122003046"
IBAN_TESTOWY = "PL27114020040000300201355387"


def _tabela(conn: sqlite3.Connection, nazwa: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (nazwa,)
    ).fetchone() is not None


def _kolumna(conn: sqlite3.Connection, tabela: str, kolumna: str) -> bool:
    return any(r[1] == kolumna for r in conn.execute(f"PRAGMA table_info({tabela})"))


def _nr_ksef(nip: str, dzien: date, numer: str) -> str:
    skrot = hashlib.sha256(numer.encode("utf-8")).hexdigest().upper()
    return f"{nip}-{dzien:%Y%m%d}-{skrot[:12]}-{skrot[12:14]}"


def _seed_bank(conn: sqlite3.Connection) -> None:
    """0422: decyzja z wpłatą utworzoną przez zatwierdzenie (flaga 1), decyzja z wpłatą wpisaną wcześniej
    ręcznie (flaga 0) i odrzucona bez wpłaty. Wpłaty idą drogą programu (`wplaty.zapisz`); pozycje
    wyciągu wpisuje SQL, bo import wyciągu wymaga pliku MT940/CSV."""
    if not _tabela(conn, "bank_propozycja_decyzja"):
        return
    dane = (
        ("PRZELEW US VAT 03/2026", "-88.10", "zatwierdzona", "podatek", wplaty.RODZAJ_VAT, 1),
        ("PRZELEW ZUS DRA 03/2026", "-123.45", "zatwierdzona", "zus", wplaty.RODZAJ_SKLADKA_ZDROWOTNA, 0),
        ("OPLATA ZA KONTO", "-40.00", "odrzucona", None, None, 0),
    )
    for i, (opis, kwota, decyzja, rodzaj, rodzaj_wplaty, utworzona) in enumerate(dane, start=1):
        conn.execute(
            "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji) "
            "VALUES (?, '2026-04-20', ?, ?, 'dane-testowe.csv', 'csv', ?)",
            (IBAN_TESTOWY, kwota, opis, f"aktualizacja-bank-{i}"),
        )
        pozycja = conn.execute("SELECT MAX(id) FROM wyciag_pozycja").fetchone()[0]
        if rodzaj_wplaty is None:
            conn.execute(
                "INSERT INTO bank_propozycja_decyzja (pozycja_id, decyzja, wplata_utworzona) VALUES (?, ?, 0)",
                (pozycja, decyzja),
            )
            continue
        wplaty.zapisz(
            conn,
            rodzaj=rodzaj_wplaty,
            data_wplaty=date(ROK, 4, 20),
            okres=f"{ROK}-03",
            kwota=Decimal(kwota.lstrip("-")),
            uwagi="dane testowe aktualizacji",
        )
        wplata = conn.execute("SELECT MAX(id) FROM wplata").fetchone()[0]
        conn.execute(
            "INSERT INTO bank_propozycja_decyzja (pozycja_id, decyzja, rodzaj, rodzaj_wplaty, okres, data_wplaty, "
            "wplata_id, wplata_utworzona) VALUES (?, ?, ?, ?, ?, '2026-04-20', ?, ?)",
            (pozycja, decyzja, rodzaj, rodzaj_wplaty, f"{ROK}-03", wplata, utworzona),
        )


def _seed_lista(conn: sqlite3.Connection, ubezpieczony: int) -> None:
    """0267, 0227: listy płac. Osoba ma jedną umowę; luty ma jedną kwotę podstawy z etatu (okno powstaje),
    marzec ma dwie różne kwoty (program nie zgaduje, okna nie ma). Ekwiwalent liczy się z pierwszej listy."""
    if not _tabela(conn, "umowa_placowa"):
        return
    conn.execute(
        "INSERT INTO umowa_placowa (ubezpieczony_id, rodzaj, obowiazuje_od, kod_tytulu, kup) "
        "VALUES (?, 'umowa_o_prace', ?, '011000', 'podstawowe')",
        (ubezpieczony, f"{ROK}-01-01"),
    )
    umowa = conn.execute("SELECT MAX(id) FROM umowa_placowa").fetchone()[0]
    listy: list[int] = []
    # 0227 jest już w 2a640eb5b, więc tam pozycja listy nie ma `podstawa_etatu`.
    z_podstawa_etatu = _kolumna(conn, "pozycja_listy_plac", "podstawa_etatu")
    for numer, miesiac, dzien, podstawa in (
        ("LP/2026/02", f"{ROK}-02", f"{ROK}-02-28", "3000.00"),
        ("LP/2026/03", f"{ROK}-03", f"{ROK}-03-31", "3100.00"),
        ("LP/2026/03/B", f"{ROK}-03", f"{ROK}-03-31", "3200.00"),
    ):
        conn.execute(
            "INSERT INTO lista_plac (miesiac_naleznosci, data_wyplaty, numer, status, nieobecnosci) "
            "VALUES (?, ?, ?, 'roboczy', 'brak')",
            (miesiac, dzien, numer),
        )
        lista = conn.execute("SELECT MAX(id) FROM lista_plac").fetchone()[0]
        listy.append(lista)
        conn.execute(
            "INSERT INTO pozycja_listy_plac (lista_plac_id, umowa_placowa_id, brutto, podstawa_spoeczna, "
            "emerytalne_ubezpieczonego, rentowe_ubezpieczonego, chorobowe_ubezpieczonego, podstawa_zdrowotnej, "
            "zdrowotna, kup, podstawa_pit, zaliczka, netto, emerytalne_platnika, rentowe_platnika, "
            "wypadkowe_platnika, fp_fs, fgsp, koszt_pracodawcy) "
            "VALUES (?, ?, '5000.00', '5000.00', '0.00', '0.00', '0.00', '5000.00', '0.00', '0.00', '4000.00', "
            "'0.00', '4000.00', '0.00', '0.00', '0.00', '0.00', '0.00', '5000.00')",
            (lista, umowa),
        )
        if z_podstawa_etatu:
            conn.execute(
                "UPDATE pozycja_listy_plac SET podstawa_etatu = ? WHERE lista_plac_id = ?", (podstawa, lista)
            )
    if _tabela(conn, "ekwiwalent_urlopu_listy"):
        conn.execute(
            "INSERT INTO ekwiwalent_urlopu_listy (lista_plac_id, umowa_placowa_id, dni, suma_wynagrodzen, "
            "wspolczynnik, kwota) VALUES (?, ?, 10, '36000.00', '0.0384615385', '1384.62')",
            (listy[0], umowa),
        )


def _seed_estonski(conn: sqlite3.Connection) -> None:
    """0254: dwa zawiadomienia w jednym roku z tym samym statusem (rok 2025 -> jeden wiersz stawki) i z różnymi
    (rok 2026 -> brak wiersza, program pyta). Różne `okres_od` wymagane przez UNIQUE w tabeli."""
    if not _tabela(conn, "estonski_zawiadomienie"):
        return
    for okres_od, zlozono, status in (
        ("2025-01-01", "2025-02-10", "maly"),
        ("2025-07-01", "2025-07-15", "maly"),
        ("2026-01-01", "2026-02-10", "maly"),
        ("2026-07-01", "2026-07-15", "pozostaly"),
    ):
        conn.execute(
            "INSERT INTO estonski_zawiadomienie (okres_od, data_zlozenia, status_stawki) VALUES (?, ?, ?)",
            (okres_od, zlozono, status),
        )


def _seed_okres(conn: sqlite3.Connection, ubezpieczony: int) -> None:
    """0360: okres wspólnika z tytułem składek (przechodzi do tabeli od miesiąca)."""
    if not (_tabela(conn, "okres_wspolnika") and _kolumna(conn, "okres_wspolnika", "tytul_skladek")):
        return
    conn.execute(
        "INSERT INTO okres_wspolnika (ubezpieczony_id, obowiazuje_od, tytul_skladek) VALUES (?, ?, 'jdg')",
        (ubezpieczony, f"{ROK}-01-15"),
    )


def _seed_stawka(conn: sqlite3.Connection, nip: str) -> None:
    """0285: faktura WDT z dwiema pozycjami wywozu (flaga do potwierdzenia) i faktura EX z jedną pozycją
    wywozu i jedną pozycją 23 % (bez stawki krajowej). Numery 901 i 902 poza zakresem zasiewu."""
    if not _tabela(conn, "stawka_krajowa_wywozu"):
        return
    faktury = (
        (901, date(ROK, 10, 20), "WDT", (
            ("0 WDT", "6000.00", "0.00"), ("0 WDT", "4000.00", "0.00"),
        ), "23"),
        (902, date(ROK, 10, 21), "EX", (
            ("0 EX", "2500.00", "0.00"), ("23", "1000.00", "230.00"),
        ), "8"),
    )
    for nr, dzien, _rodzaj, pozycje, stawka_krajowa in faktury:
        netto = sum(Decimal(n) for _s, n, _v in pozycje)
        vat = sum(Decimal(v) for _s, _n, v in pozycje)
        numer = f"FV/{ROK}/{nr}"
        conn.execute(
            "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy, "
            "sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres, tryb_vat, netto, vat, brutto, "
            "status, tryb_wystawienia, nr_ksef) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'vat', ?, ?, ?, "
            "'przyjeta', 'online', ?)",
            (
                nr, numer, ROK, nr, dzien.isoformat(), dzien.isoformat(), nip, "1122003046",
                "Modrzewiowa Logistyka sp. z o.o.", "ul. Portowa 8, 81-341 Gdynia",
                str(netto), str(vat), str(netto + vat), _nr_ksef(nip, dzien, numer),
            ),
        )
        for lp, (stawka_vat, n, v) in enumerate(pozycje, start=1):
            conn.execute(
                "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
                "stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15) VALUES (?, ?, ?, '1', 'usł.', ?, ?, ?, ?, ?, 0)",
                (nr, lp, f"Dostawa towaru, pozycja {lp}", n, n, stawka_vat, v, str(Decimal(n) + Decimal(v))),
            )
        conn.execute(
            "INSERT INTO stawka_krajowa_wywozu (faktura_sprzedazy_id, stawka_vat) VALUES (?, ?)",
            (nr, stawka_krajowa),
        )


def _seed_pit36(conn: sqlite3.Connection) -> None:
    """0275: małżonek z NIP-em (rok 2026) i z PESEL-em (rok 2025): rodzaj identyfikatora wynika z długości."""
    if not _tabela(conn, "zeznanie_pit36_dane"):
        return
    for rok, identyfikator, imie, data in (
        (ROK - 1, PESEL_MALZONKA, "Ewa", "1944-05-14"),
        (ROK, NIP_MALZONKA, "Ewa", "1985-05-14"),
    ):
        conn.execute(
            "INSERT INTO zeznanie_pit36_dane (rok, wojewodztwo, powiat, gmina, miejscowosc, kod_pocztowy, ulica, "
            "nr_domu, nr_lokalu, malzonek_nip, malzonek_imie, malzonek_nazwisko, malzonek_data_urodzenia, "
            "malzonek_przychod_grosze, malzonek_koszty_grosze, malzonek_zaliczka_zl) "
            "VALUES (?, 'mazowieckie', 'Warszawa', 'Warszawa', 'Warszawa', '00-001', 'ul. Testowa', '1', '2', "
            "?, ?, 'Testowa', ?, 4500000, 1000000, 4000)",
            (rok, identyfikator, imie, data),
        )


def _ubezpieczony(cfg: core_config.Konfiguracja, conn: sqlite3.Connection, kontekst: core_kontekst.Kontekst) -> int:
    """Osoba z kartoteki: JDG ma właściciela z `zasiej`, spółka dostaje właściciela tutaj."""
    wiersz = conn.execute("SELECT id FROM ubezpieczony ORDER BY id LIMIT 1").fetchone()
    if wiersz is not None:
        return int(wiersz[0])
    return polecenia.zapisz_profil_ubezpieczonego(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Jan",
        nazwisko="Testowy",
        pesel=PESEL_WLASCICIELA,
        rola="wlasciciel",
    )


def _przypadki_przeniesien(baza: Path, konfiguracja: Path) -> None:
    """Wariant graniczny: dane, które migracje z listy przenoszą (przeniesienia.PRZENIESIENIA).
    Każdy seed działa tylko, gdy tabela jest w tej wersji, więc ta sama funkcja obsługuje v0.1.0 i 0434a7cd."""
    cfg = core_config.wczytaj(sciezka_config=konfiguracja)
    kontekst = _kontekst("aktualizacja: przypadki graniczne przeniesień", cfg.firma_nip)
    conn = db.polacz(baza)
    try:
        _seed_bank(conn)
        ubezpieczony = _ubezpieczony(cfg, conn, kontekst)
        _seed_lista(conn, ubezpieczony)
        _seed_estonski(conn)
        _seed_okres(conn, ubezpieczony)
        _seed_stawka(conn, cfg.firma_nip)
        _seed_pit36(conn)
        conn.commit()
    finally:
        conn.close()


def _brak_danych_zrodlowych(baza: Path) -> list[str]:
    """Tabela z listy przeniesień, która w tej wersji istnieje, a zasiew graniczny zostawił ją pustą,
    to błąd przygotowania: porownanie nie miałoby czego sprawdzić."""
    brak: list[str] = []
    conn = db.polacz(baza)
    try:
        for p in przeniesienia.PRZENIESIENIA:
            if not _tabela(conn, p.tabela):
                continue
            if p.kolumna is not None and not _kolumna(conn, p.tabela, p.kolumna):
                continue  # tej kolumny w tej wersji jeszcze nie ma albo już ją przeniosła
            n = conn.execute(p.zrodlo_sql).fetchone()[0]
            if n < 1:
                brak.append(f"{p.nazwa} (migracja {p.migracja}): zasiew graniczny zostawił źródło puste")
    finally:
        conn.close()
    return brak


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zasiew bazy starą wersją programu.")
    parser.add_argument("podmiot", choices=["jdg", "spolka"])
    parser.add_argument("katalog", type=Path)
    parser.add_argument("--wariant", choices=["podstawowe", "graniczne"], required=True)
    parser.add_argument("--stare-drzewo", type=Path, required=True)
    args = parser.parse_args(argv)

    katalog = args.katalog.resolve()
    if katalog == KORZEN_REPO or KORZEN_REPO in katalog.parents:
        print(f"ODMOWA: katalog {katalog} leży w repozytorium.", file=sys.stderr)
        return 2
    katalog.mkdir(parents=True, exist_ok=True)
    if any(katalog.iterdir()):
        print(f"ODMOWA: katalog {katalog} nie jest pusty.", file=sys.stderr)
        return 2

    # Rejestr podmiotów piaskownicy, nie użytkownika (jak w `zrzuty_gui.py`).
    os.environ["ELICZYDLO_REJESTR"] = str(katalog / "podmioty.toml")
    zr = _zaladuj_zrzuty_dane(args.stare_drzewo.resolve())

    if args.podmiot == "jdg":
        konfiguracja, baza, okres = _zaloz_jdg(zr, katalog, args.wariant)
    else:
        konfiguracja, baza, okres = _zaloz_spolke(zr, katalog, args.wariant)
    if args.wariant == "graniczne":
        _przypadki_przeniesien(baza, konfiguracja)
        brak = _brak_danych_zrodlowych(baza)
        if brak:
            for linia in brak:
                print(f"BLAD PRZYGOTOWANIA: {linia}", file=sys.stderr)
            return 1

    conn = db.polacz(baza)
    try:
        tabele = wspolne.zrzut_tabel(conn)
        sekwencje = wspolne.zrzut_sekwencji(conn)
        zastosowane = wspolne.zrzut_zastosowanych(conn)
    finally:
        conn.close()

    ksiegi = wspolne.stan_ksiag_cli(sys.executable, konfiguracja, katalog, args.podmiot, okres)
    if ksiegi["blad"] is not None:
        print(f"ODMOWA: stara wersja nie daje odczytu ksiąg na świeżym zasiewie: {ksiegi['blad']}", file=sys.stderr)
        return 1
    # Zasiew bez ani jednego miesiąca KPiR albo ani jednego konta zestawienia nie sprawdza
    # niczego; pusty stan po obu stronach dałby zielony wynik bez dowodu.
    dane = ksiegi["dane"]
    pusty = not dane["miesiace"] if args.podmiot == "jdg" else not dane["wiersze"]
    if pusty:
        print("ODMOWA: zasiew nie ma żadnego wpisu ksiąg, porównanie nie miałoby dowodu.", file=sys.stderr)
        return 1

    przed = baza.parent / "przed.json"
    wspolne.zapisz_json(
        przed,
        {
            "podmiot": args.podmiot,
            "wariant": args.wariant,
            "zastosowane": zastosowane,
            "sekwencje": sekwencje,
            "tabele": tabele,
            "ksiegi": ksiegi,
        },
    )
    wspolne.zapisz_json(
        katalog / "zasiew.json",
        {
            "podmiot": args.podmiot,
            "wariant": args.wariant,
            "konfiguracja": str(konfiguracja),
            "baza": str(baza),
            "przed": str(przed),
            "okres": okres,
        },
    )
    print(
        f"Zasiew {args.podmiot}/{args.wariant}: {len(zastosowane)} migracji, "
        f"{len(tabele)} tabel, zapisano {przed.name}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
