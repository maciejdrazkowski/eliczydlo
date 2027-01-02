"""Przeniesienie modułu bank na fikcyjnej starej bazie w `tmp_path`.

Stara baza to zwykły plik SQLite z kolumnami z `stary_schemat.tsv`, a nowa powstaje obok. Wartości oczekiwane
są wpisane ręcznie, nie liczone funkcjami testowanego modułu. Dane są fikcyjne, IBAN-y też.
"""

import hashlib
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from eliczydlo.moduly.bank.skrot import skrot_pozycji
from eliczydlo.przeniesienie import opis
from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, WyborSprawy, id_sprawy
from eliczydlo.przeniesienie.moduly import bank
from eliczydlo.przeniesienie.zaplaty import KOD_BEZ_ZLOTYCH
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza import migruj, otworz
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))
CZAS = "2026-10-01T08:00:00.000Z"
IBAN = "PL61 1090 1014 0000 0712 1981 2874"
# Ten sam rachunek po `znormalizuj`: bez spacji i bez prefiksu PL.
NUMER_NORM = "61109010140000071219812874"
IBAN_EUR = "DE89 3704 0044 0532 0130 00"
# Kolejne rachunki fikcyjne: numer po normalizacji jest unikatowy w nowej bazie.
IBAN_2 = "PL61 1090 1014 0000 0712 1981 2875"
IBAN_3 = "PL61 1090 1014 0000 0712 1981 2876"
IBAN_4 = "PL61 1090 1014 0000 0712 1981 2877"
IBAN_5 = "PL61 1090 1014 0000 0712 1981 2878"
NIP = "1234563218"

# Kolumny starych tabel modułu bank, w kolejności z `stary_schemat.tsv`. Tabele bez wierszy zostają puste.
STARE: dict[str, tuple[str, ...]] = {
    "rachunek_bankowy": (
        "id", "wlasciciel_typ", "wlasciciel_nip", "wlasciciel_nazwa", "iban", "nazwa_banku", "waluta", "zrodlo",
        "aktywny", "powod_dezaktywacji", "domyslny", "utworzono_ts", "entity_id",
    ),
    "bank_regula": ("id", "wzorzec", "rodzaj", "etykieta", "aktywna", "utworzono_ts", "entity_id"),
    "bank_wyciag": (
        "id", "rachunek_wlasny", "numer", "saldo_otwarcia", "saldo_zamkniecia", "data_otwarcia", "data_zamkniecia",
        "zrodlo_pliku", "hash_wyciagu", "utworzono_ts", "entity_id",
    ),
    "wyciag_pozycja": (
        "id", "rachunek_wlasny", "data_waluty", "data_ksiegowania", "kwota", "saldo_po", "opis", "kontrahent_nazwa",
        "kontrahent_rachunek", "nr_referencyjny_banku", "zrodlo_pliku", "typ_zrodla", "hash_pozycji",
        "faktura_sprzedazy_id", "faktura_zakupu_id", "pewnosc_dopasowania", "utworzono_ts", "entity_id",
        "zaplata_mpp", "data_zlecenia",
    ),
    "wyciag_pozycja_przypisanie": ("id", "pozycja_id", "faktura_sprzedazy_id", "kwota_grosze", "entity_id"),
    "wyciag_pozycja_przypisanie_zakup": (
        "id", "pozycja_id", "faktura_zakupu_id", "kwota_grosze", "zaplata_mpp", "entity_id",
    ),
    "zaplata_bez_rachunku": ("id", "faktura_zakupu_id", "data", "kwota", "utworzono_ts", "entity_id"),
    "vat_kasowy_zaplata": ("id", "faktura_sprzedazy_id", "data_zaplaty", "kwota_brutto", "utworzono_ts", "entity_id"),
    "vat_kasowy_zaplata_zakup": ("id", "faktura_zakupu_id", "data_zaplaty", "kwota_brutto", "utworzono_ts", "entity_id"),
    "weryfikacja_rachunku": (
        "id", "nip", "rachunek", "rachunek_znormalizowany", "data_sprawdzenia", "przypisany", "request_id",
        "request_datetime", "blad", "faktura_zakupu_id", "kwota_transakcji", "utworzono_ts", "entity_id",
    ),
    "status_vat_dostawcy_na_dzien": (
        "id", "nip", "dzien", "status_vat", "request_id", "utworzono_ts", "entity_id",
    ),
    "kontrahenci_cache": ("nip", "nazwa", "adres", "data_zapisu", "status_vat", "entity_id"),
    "zawiadomienie_zaw_nr": (
        "id", "nip", "rachunek_znormalizowany", "data_zlozenia", "utworzono_ts", "entity_id",
    ),
    "bank_propozycja_decyzja": (
        "id", "pozycja_id", "decyzja", "rodzaj", "okres", "data_wplaty", "rozstrzygnieto_ts", "entity_id",
    ),
    "bank_propozycja_wplata": ("id", "pozycja_id", "wplata_id", "wplata_utworzona", "entity_id"),
    "wyciag_pozycja_bez_dopasowania": ("id", "pozycja_id", "rozstrzygnieto_ts", "entity_id"),
    "wyciag_pozycja_cofnieta_para": ("id", "pozycja_id", "typ", "faktura_id", "cofnieto_ts", "entity_id"),
    "bank_rozjazd_decyzja": (
        "id", "wyciag_id", "poprzedni_wyciag_id", "uzasadnienie", "rozstrzygnieto_ts", "entity_id",
    ),
    "faktura_sprzedazy": ("id", "brutto", "waluta"),
    "faktura_zakupu": ("id", "brutto", "waluta"),
}

# Wiersze starej bazy w testach podaje się jako słowniki: brak klucza to NULL w SQLite.
Stare = Mapping[str, list[dict[str, object]]]


def _stara(tmp_path: Path, wiersze: Stare) -> Zrodlo:
    conn = sqlite3.connect(tmp_path / "stara.sqlite")
    for tabela, kolumny in STARE.items():
        conn.execute(f'CREATE TABLE "{tabela}" ({", ".join(kolumny)})')
        for w in wiersze.get(tabela, []):
            nazwy = list(w)
            znaki = ", ".join("?" for _ in nazwy)
            conn.execute(f'INSERT INTO "{tabela}" ({", ".join(nazwy)}) VALUES ({znaki})', [w[k] for k in nazwy])
    return Zrodlo(polaczenie=conn, konfiguracja={})


def _srodowisko(
    tmp_path: Path, wiersze: Stare, wybory: tuple[WyborSprawy, ...] = ()
) -> tuple[Zrodlo, sqlite3.Connection, Cel]:
    z = _stara(tmp_path, wiersze)
    # Nowa baza to prawdziwy schemat z migracji, a nie uproszczona kopia tabel banku.
    nowa = otworz(tmp_path / "nowa.sqlite")
    migruj(nowa, teraz=ZEGAR.teraz())
    return z, nowa, Cel(nowa, wybory, ZEGAR)


def _rachunek(iban: str = IBAN, waluta: str | None = "PLN", aktywny: int = 1, **reszta: object) -> dict[str, object]:
    wiersz: dict[str, object] = {
        "id": 1,
        "wlasciciel_typ": "wlasny",
        "wlasciciel_nip": NIP,
        "wlasciciel_nazwa": "Firma Próbna",
        "iban": iban,
        "nazwa_banku": "Bank Przykładowy",
        "waluta": waluta,
        "zrodlo": "import_z_banku",
        "aktywny": aktywny,
        "powod_dezaktywacji": None,
        "domyslny": 1,
        "utworzono_ts": CZAS,
        "entity_id": None,
    }
    wiersz.update(reszta)
    return wiersz


def _pozycja(id: int, kwota: str, **reszta: object) -> dict[str, object]:
    wiersz: dict[str, object] = {
        "id": id,
        "rachunek_wlasny": IBAN,
        "data_waluty": "2026-10-10",
        "data_ksiegowania": "2026-10-10",
        "kwota": kwota,
        "saldo_po": "5000.00",
        "opis": "Przelew przykładowy",
        "kontrahent_nazwa": "Klient Próbny",
        "kontrahent_rachunek": None,
        "nr_referencyjny_banku": None,
        "zrodlo_pliku": "wyciag.mt940",
        "typ_zrodla": "mt940",
        "hash_pozycji": None,
        "faktura_sprzedazy_id": None,
        "faktura_zakupu_id": None,
        "pewnosc_dopasowania": "pewne",
        "utworzono_ts": CZAS,
        "entity_id": None,
        "zaplata_mpp": None,
        "data_zlecenia": None,
    }
    wiersz.update(reszta)
    return wiersz


def _faktury_nowe(c: Cel, sprzedaz: tuple[int, ...] = (), zakup: tuple[int, ...] = ()) -> None:
    """Wstawia szkice faktur do nowej bazy tak, jak zrobi to moduł rachunku faktur przed modułem bank.

    Szkic ma tylko kolumny NOT NULL, bez numeru i zatwierdzenia, więc wiersz z migracji przyjmuje go bez reszty plól.
    """
    for nr in sprzedaz:
        c.wstaw(
            "faktura_sprzedazy",
            {
                "seria": "FV", "rodzaj": "VAT", "sprzedawca_nip": NIP, "nabywca_rodzaj_id": "brak_id",
                "nabywca_kraj": "PL", "waluta": "PLN", "tryb_vat": "vat", "usluga_budowlana": 0,
                "usluga_okresowa": 0, "faktura_do_paragonu": 0, "posrednik": 0, "potwierdzenie_wywozu": 0,
                "potwierdzono_9a": 0, "sumy_z_pozycji": 0, "utworzono": CZAS,
            },
            zrodla=(Pochodzenie("faktura_sprzedazy", str(nr)),),
            id=nr,
        )
    for nr in zakup:
        c.wstaw(
            "faktura_zakupu",
            {
                "zrodlo": "poza_ksef", "numer": f"FZ/{nr}", "sprzedawca_kraj": "PL",
                "data_wystawienia": "2026-09-30", "waluta": "PLN", "srodek_trwaly_bez_rejestru": 0,
                "utworzono": CZAS,
            },
            zrodla=(Pochodzenie("faktura_zakupu", str(nr)),),
            id=nr,
        )


def _wiersze(conn: sqlite3.Connection, zapytanie: str) -> list[tuple[object, ...]]:
    return [tuple(w) for w in conn.execute(zapytanie).fetchall()]


def test_rachunek_aktywny_przenosi_kartoteke(tmp_path: Path) -> None:
    z, nowa, c = _srodowisko(tmp_path, {"rachunek_bankowy": [_rachunek()]})
    bank.kartoteki(z, c)
    assert _wiersze(nowa, "SELECT czyj, numer, numer_norm, waluta, rodzaj, zrodlo, wycofano, powod_wycofania, utworzono "
                    "FROM rachunek_bankowy") == [
        ("wlasny", IBAN, NUMER_NORM, "PLN", None, "wyciag", None, None, CZAS),
    ]


def test_rachunek_wycofany_bez_powodu_dostaje_tekst_z_poprzedniego_programu(tmp_path: Path) -> None:
    # Puste i białe powody traktuje się jak brak powodu, bo wiersz z pustym powodem byłby bez treści.
    # Numer rachunku jest unikatowy w nowej bazie, a wycofany rachunek nie może być domyślny.
    wiersze = [
        _rachunek(id=1, iban=IBAN_2, aktywny=0, domyslny=0, powod_dezaktywacji=None),
        _rachunek(id=2, iban=IBAN_3, aktywny=0, domyslny=0, powod_dezaktywacji="   "),
        _rachunek(id=3, iban=IBAN_4, aktywny=0, domyslny=0, powod_dezaktywacji="Zamknięte"),
    ]
    z, nowa, c = _srodowisko(tmp_path, {"rachunek_bankowy": wiersze})
    bank.kartoteki(z, c)
    assert _wiersze(nowa, "SELECT id, wycofano, powod_wycofania FROM rachunek_bankowy ORDER BY id") == [
        (1, CZAS, "Wycofany w poprzednim programie"),
        (2, CZAS, "Wycofany w poprzednim programie"),
        (3, CZAS, "Zamknięte"),
    ]


def test_rachunek_zrodlo_ze_starych_nazw_i_odmowa_nieznanej(tmp_path: Path) -> None:
    wiersze = [
        _rachunek(id=1, iban=IBAN_2, zrodlo="import_z_banku", domyslny=0),
        _rachunek(id=2, iban=IBAN_3, zrodlo="biala_lista", domyslny=0),
        _rachunek(id=3, iban=IBAN_4, zrodlo="recznie", domyslny=0),
        _rachunek(id=4, iban=IBAN_5, zrodlo="nieznane", domyslny=0),
    ]
    z, nowa, c = _srodowisko(tmp_path, {"rachunek_bankowy": wiersze})
    bank.kartoteki(z, c)
    assert _wiersze(nowa, "SELECT id, zrodlo FROM rachunek_bankowy ORDER BY id") == [
        (1, "wyciag"), (2, "wykaz"), (3, "recznie"),
    ]
    assert [o.kod for o in c.odmowy] == [odczyt.KOD_ZLA_WARTOSC]


def test_regula_aktywna_0_ma_wycofano_a_aktywna_1_nie(tmp_path: Path) -> None:
    reguly = [
        {"id": 1, "wzorzec": "PODATEK", "rodzaj": "podatek", "etykieta": "Podatek", "aktywna": 1,
         "utworzono_ts": CZAS, "entity_id": None},
        {"id": 2, "wzorzec": "ZUS", "rodzaj": "zus", "etykieta": "ZUS", "aktywna": 0,
         "utworzono_ts": CZAS, "entity_id": None},
    ]
    z, nowa, c = _srodowisko(tmp_path, {"bank_regula": reguly})
    bank.kartoteki(z, c)
    assert _wiersze(nowa, "SELECT wzorzec, wycofano, z_pozycji_id, utworzono FROM bank_regula ORDER BY id") == [
        ("PODATEK", None, None, CZAS),
        ("ZUS", CZAS, None, CZAS),
    ]


def test_wyciag_mt940_ma_format_skrot_i_hash_poprzedni(tmp_path: Path) -> None:
    wyciagi = [
        {"id": 1, "rachunek_wlasny": IBAN, "numer": "00001", "saldo_otwarcia": "1000.00",
         "saldo_zamkniecia": "1230.00", "data_otwarcia": "2026-10-01", "data_zamkniecia": "2026-10-31",
         "zrodlo_pliku": "pazdziernik.mt940", "hash_wyciagu": "HASH1", "utworzono_ts": CZAS, "entity_id": None},
        # Brak salda zamknięcia i brak poprzedniego skrótu: skrót liczy się bez końcowego pola.
        {"id": 2, "rachunek_wlasny": IBAN, "numer": "00002", "saldo_otwarcia": "1000.00",
         "saldo_zamkniecia": None, "data_otwarcia": "2026-10-01", "data_zamkniecia": "2026-10-31",
         "zrodlo_pliku": "pazdziernik2.mt940", "hash_wyciagu": None, "utworzono_ts": CZAS, "entity_id": None},
    ]
    z, nowa, c = _srodowisko(tmp_path, {"bank_wyciag": wyciagi})
    bank.wyciagi(z, c)
    wiersze = _wiersze(
        nowa,
        "SELECT id, rachunek, format, numer, saldo_otwarcia_wal, saldo_zamkniecia_wal, nazwa_pliku, skrot, "
        "skrot_poprzedni FROM wyciag ORDER BY id",
    )
    skrot1 = hashlib.sha256(f"mt940|{NUMER_NORM}|00001|2026-10-01|1000.00|2026-10-31|1230.00".encode()).hexdigest()
    skrot2 = hashlib.sha256(f"mt940|{NUMER_NORM}|00002|2026-10-01|1000.00|2026-10-31|".encode()).hexdigest()
    assert wiersze == [
        (1, NUMER_NORM, "mt940", "00001", "1000.00", "1230.00", "pazdziernik.mt940", skrot1, "HASH1"),
        (2, NUMER_NORM, "mt940", "00002", "1000.00", None, "pazdziernik2.mt940", skrot2, None),
    ]


def test_wyciag_bez_salda_otwarcia_odmawia_zamiast_zgadywac_skrot(tmp_path: Path) -> None:
    wyciagi = [
        {"id": 1, "rachunek_wlasny": IBAN, "numer": "00001", "saldo_otwarcia": None,
         "saldo_zamkniecia": "1230.00", "data_otwarcia": None, "data_zamkniecia": "2026-10-31",
         "zrodlo_pliku": "csv.csv", "hash_wyciagu": None, "utworzono_ts": CZAS, "entity_id": None},
    ]
    z, nowa, c = _srodowisko(tmp_path, {"bank_wyciag": wyciagi})
    bank.wyciagi(z, c)
    assert _wiersze(nowa, "SELECT id FROM wyciag") == []
    assert [o.kod for o in c.odmowy] == [odczyt.KOD_ZLA_WARTOSC]


def test_pozycja_powtorka_dostaje_przyrostek_skrotu_i_hash_poprzedni(tmp_path: Path) -> None:
    pozycje = [
        _pozycja(1, "-40.00", opis="Zwrot", hash_pozycji="HASHA"),
        _pozycja(2, "-40.00", opis="Zwrot"),
    ]
    z, nowa, c = _srodowisko(tmp_path, {"wyciag_pozycja": pozycje})
    bank.wyciagi(z, c)
    wiersze = _wiersze(nowa, "SELECT id, skrot, skrot_poprzedni, kwota_wal, rachunek FROM wyciag_pozycja ORDER BY id")
    from datetime import date
    from decimal import Decimal

    skrot_pierwszej = skrot_pozycji(
        rachunek=NUMER_NORM, data_waluty=date(2026, 10, 10), data_ksiegowania=date(2026, 10, 10),
        kwota=Decimal("-40.00"), saldo_po=Decimal("5000.00"), opis="Zwrot", kontrahent_rachunek=None,
        referencja=None, numer=1,
    )
    skrot_drugiej = skrot_pozycji(
        rachunek=NUMER_NORM, data_waluty=date(2026, 10, 10), data_ksiegowania=date(2026, 10, 10),
        kwota=Decimal("-40.00"), saldo_po=Decimal("5000.00"), opis="Zwrot", kontrahent_rachunek=None,
        referencja=None, numer=2,
    )
    assert skrot_pierwszej != skrot_drugiej
    assert wiersze == [
        (1, skrot_pierwszej, "HASHA", "-40.00", NUMER_NORM),
        (2, skrot_drugiej, None, "-40.00", NUMER_NORM),
    ]


def test_weryfikacja_bez_wyniku_i_bez_bledu_dostaje_tekst_braku(tmp_path: Path) -> None:
    wiersze = [
        {"id": 1, "nip": NIP, "rachunek": IBAN, "rachunek_znormalizowany": NUMER_NORM, "data_sprawdzenia": "2026-10-02",
         "przypisany": None, "request_id": None, "request_datetime": CZAS, "blad": None, "faktura_zakupu_id": None,
         "kwota_transakcji": None, "utworzono_ts": CZAS, "entity_id": None},
        {"id": 2, "nip": NIP, "rachunek": IBAN, "rachunek_znormalizowany": NUMER_NORM, "data_sprawdzenia": "2026-10-02",
         "przypisany": 0, "request_id": "R-2", "request_datetime": CZAS, "blad": None, "faktura_zakupu_id": None,
         "kwota_transakcji": "10.00", "utworzono_ts": CZAS, "entity_id": None},
        {"id": 3, "nip": NIP, "rachunek": None, "rachunek_znormalizowany": NUMER_NORM, "data_sprawdzenia": "2026-10-02",
         "przypisany": 1, "request_id": None, "request_datetime": CZAS, "blad": "Timeout", "faktura_zakupu_id": None,
         "kwota_transakcji": None, "utworzono_ts": CZAS, "entity_id": None},
    ]
    z, nowa, c = _srodowisko(tmp_path, {"weryfikacja_rachunku": wiersze})
    bank.sprawdzenia(z, c)
    assert _wiersze(nowa, "SELECT id, rodzaj, wynik, blad, kwota_transakcji_gr FROM kontrahent_sprawdzenie ORDER BY id") == [
        (1, "rachunek", None, "Brak odpowiedzi w poprzednim programie", None),
        (2, "rachunek", 0, None, 1000),
        (3, "rachunek", 1, "Timeout", None),
    ]


def test_status_vat_czynny_daje_jedynke_inne_zero_i_brak_statusu_nie_wchodzi(tmp_path: Path) -> None:
    dostawcy = [
        {"id": 1, "nip": NIP, "dzien": "2026-09-30", "status_vat": "Czynny", "request_id": None,
         "utworzono_ts": CZAS, "entity_id": None},
        # Wielkość liter ma znaczenie: „czynny” to inny status niż „Czynny”.
        {"id": 2, "nip": "1112223334", "dzien": "2026-09-30", "status_vat": "czynny", "request_id": None,
         "utworzono_ts": CZAS, "entity_id": None},
    ]
    kartoteka = [
        {"nip": NIP, "nazwa": "Dostawca", "adres": None, "data_zapisu": "2026-09-30 23:59:59",
         "status_vat": "Czynny", "entity_id": None},
        {"nip": "5556667778", "nazwa": "Bez statusu", "adres": None, "data_zapisu": "2026-09-30 23:59:59",
         "status_vat": None, "entity_id": None},
    ]
    z, nowa, c = _srodowisko(tmp_path, {"status_vat_dostawcy_na_dzien": dostawcy, "kontrahenci_cache": kartoteka})
    bank.sprawdzenia(z, c)
    assert _wiersze(nowa, "SELECT rodzaj, nip, na_dzien, wynik FROM kontrahent_sprawdzenie ORDER BY id") == [
        ("status_vat", NIP, "2026-09-30", 1),
        ("status_vat", "1112223334", "2026-09-30", 0),
        ("status_vat", NIP, "2026-09-30", 1),
    ]


def test_zawiadomienie_bez_pierwszego_przelewu_jest_zatwierdzone(tmp_path: Path) -> None:
    zawiadomienia = [
        {"id": 1, "nip": NIP, "rachunek_znormalizowany": NUMER_NORM, "data_zlozenia": "2026-10-05",
         "utworzono_ts": CZAS, "entity_id": None},
    ]
    z, nowa, c = _srodowisko(tmp_path, {"zawiadomienie_zaw_nr": zawiadomienia})
    bank.sprawdzenia(z, c)
    assert _wiersze(nowa, "SELECT id, nip, rachunek, pierwszy_przelew, data_zlozenia, zatwierdzono, utworzono "
                    "FROM zawiadomienie_zaw_nr") == [
        (1, NIP, NUMER_NORM, None, "2026-10-05", CZAS, CZAS),
    ]


def test_zaplata_z_dopasowania_pewnego_ma_sposob_wyciag_i_kwote_wal_dodatnia(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "wyciag_pozycja": [_pozycja(1, "1230.00", faktura_sprzedazy_id=1)],
        "faktura_sprzedazy": [{"id": 1, "brutto": "1230.00", "waluta": "PLN"}],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _faktury_nowe(c, sprzedaz=(1,))
    bank.zaplaty(z, c)
    assert _wiersze(nowa, "SELECT data, kwota_gr, waluta, kwota_wal, sposob, podzielona, rodzaj_zapisu, "
                    "wyciag_pozycja_id, wyciag_kwota_wal, faktura_sprzedazy_id, faktura_zakupu_id FROM zaplata") == [
        ("2026-10-10", 123000, "PLN", None, "wyciag", None, "pierwotny", 1, "1230.00", 1, None),
    ]


def test_zwrot_od_dostawcy_daje_zaplate_ujemna_i_kwote_wal_dodatnia(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "wyciag_pozycja": [_pozycja(2, "100.00", faktura_zakupu_id=2)],
        "faktura_zakupu": [{"id": 2, "brutto": "100.00", "waluta": "PLN"}],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _faktury_nowe(c, zakup=(2,))
    bank.zaplaty(z, c)
    assert _wiersze(nowa, "SELECT kwota_gr, sposob, wyciag_kwota_wal, faktura_zakupu_id FROM zaplata") == [
        (-10000, "wyciag", "100.00", 2),
    ]


def test_przelew_niepewny_nie_jest_zaplata(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "wyciag_pozycja": [_pozycja(1, "1230.00", faktura_sprzedazy_id=1, pewnosc_dopasowania="niepewne")],
        "faktura_sprzedazy": [{"id": 1, "brutto": "1230.00", "waluta": "PLN"}],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _faktury_nowe(c, sprzedaz=(1,))
    bank.zaplaty(z, c)
    assert _wiersze(nowa, "SELECT id FROM zaplata") == []
    assert _wiersze(nowa, "SELECT id FROM wyciag_pozycja") == [(1,)]


def test_zaplata_bez_rachunku_ma_sposob_poza_rachunkiem(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "zaplata_bez_rachunku": [
            {"id": 5, "faktura_zakupu_id": 3, "data": "2026-10-12", "kwota": "50.00", "utworzono_ts": CZAS,
             "entity_id": None},
        ],
        "faktura_zakupu": [{"id": 3, "brutto": "50.00", "waluta": "PLN"}],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _faktury_nowe(c, zakup=(3,))
    bank.zaplaty(z, c)
    assert _wiersze(nowa, "SELECT data, kwota_gr, sposob, wyciag_pozycja_id, wyciag_kwota_wal, faktura_zakupu_id "
                    "FROM zaplata") == [
        ("2026-10-12", 5000, "poza_rachunkiem", None, None, 3),
    ]


def test_przydzial_sprzedazy_i_zakupu_ustawia_podzielona_z_przydzialu(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "wyciag_pozycja": [
            _pozycja(3, "1000.00"),
            _pozycja(4, "-200.00"),
        ],
        "wyciag_pozycja_przypisanie": [
            {"id": 7, "pozycja_id": 3, "faktura_sprzedazy_id": 4, "kwota_grosze": 50000, "entity_id": None},
        ],
        "wyciag_pozycja_przypisanie_zakup": [
            {"id": 8, "pozycja_id": 4, "faktura_zakupu_id": 5, "kwota_grosze": 20000, "zaplata_mpp": 1,
             "entity_id": None},
        ],
        "faktura_sprzedazy": [{"id": 4, "brutto": "500.00", "waluta": "PLN"}],
        "faktura_zakupu": [{"id": 5, "brutto": "200.00", "waluta": "PLN"}],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _faktury_nowe(c, sprzedaz=(4,), zakup=(5,))
    bank.zaplaty(z, c)
    assert _wiersze(nowa, "SELECT kwota_gr, sposob, podzielona, wyciag_kwota_wal, faktura_sprzedazy_id, "
                    "faktura_zakupu_id FROM zaplata ORDER BY id") == [
        (50000, "wyciag", None, "500.00", 4, None),
        (20000, "wyciag", 1, "200.00", None, 5),
    ]


def test_zaplata_w_walucie_bez_zlotych_ma_kwote_null_i_ostrzezenie(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek(iban=IBAN_EUR, waluta="EUR")],
        "wyciag_pozycja": [_pozycja(1, "300.00", rachunek_wlasny=IBAN_EUR, faktura_sprzedazy_id=6)],
        "faktura_sprzedazy": [{"id": 6, "brutto": "1290.00", "waluta": "PLN"}],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _faktury_nowe(c, sprzedaz=(6,))
    bank.zaplaty(z, c)
    assert _wiersze(nowa, "SELECT kwota_gr, waluta, kwota_wal, wyciag_kwota_wal FROM zaplata") == [
        (None, "EUR", "300.00", "300.00"),
    ]
    assert [o.kod for o in c.ostrzezenia] == [KOD_BEZ_ZLOTYCH]


def test_rachunek_bez_waluty_otwiera_sprawe_i_bez_odpowiedzi_nie_ma_zapłaty(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek(waluta=None)],
        "wyciag_pozycja": [_pozycja(1, "1230.00", faktura_sprzedazy_id=1)],
        "faktura_sprzedazy": [{"id": 1, "brutto": "1230.00", "waluta": "EUR"}],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _faktury_nowe(c, sprzedaz=(1,))
    bank.zaplaty(z, c)
    assert [s.kod for s in c.sprawy] == ["bank.waluta_zaplaty"]
    assert _wiersze(nowa, "SELECT id FROM zaplata") == []


def test_rachunek_bez_waluty_z_odpowiedzia_daje_zaplate_w_walucie_obcej(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek(waluta=None)],
        "wyciag_pozycja": [_pozycja(1, "1230.00", faktura_sprzedazy_id=1)],
        "faktura_sprzedazy": [{"id": 1, "brutto": "1230.00", "waluta": "EUR"}],
    }
    wybor = WyborSprawy(
        sprawa=id_sprawy("bank.waluta_zaplaty", (Pochodzenie("rachunek_bankowy", "1"),)),
        wybor="EUR",
        powod="Rachunek jest w euro",
    )
    z, nowa, c = _srodowisko(tmp_path, stare, (wybor,))
    bank.wyciagi(z, c)
    _faktury_nowe(c, sprzedaz=(1,))
    bank.zaplaty(z, c)
    assert c.sprawy == ()
    assert _wiersze(nowa, "SELECT kwota_gr, waluta, kwota_wal FROM zaplata") == [(None, "EUR", "1230.00")]


def test_decyzje_propozycji_mapuja_rodzaj_i_decyzje(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "wyciag_pozycja": [_pozycja(1, "-1230.00")],
        "bank_propozycja_decyzja": [
            {"id": 1, "pozycja_id": 1, "decyzja": "zatwierdzona", "rodzaj": "podatek", "okres": "2026-09",
             "data_wplaty": "2026-10-20", "rozstrzygnieto_ts": CZAS, "entity_id": None},
            {"id": 2, "pozycja_id": 1, "decyzja": "odrzucona", "rodzaj": None, "okres": None, "data_wplaty": None,
             "rozstrzygnieto_ts": CZAS, "entity_id": None},
            {"id": 3, "pozycja_id": 1, "decyzja": "zatwierdzona", "rodzaj": "prowizja", "okres": None,
             "data_wplaty": None, "rozstrzygnieto_ts": CZAS, "entity_id": None},
        ],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    bank.decyzje(z, c)
    assert _wiersze(nowa, "SELECT pozycja_id, rodzaj, decyzja, rodzaj_platnosci, okres, data_wplaty, utworzono "
                    "FROM wyciag_pozycja_decyzja ORDER BY id") == [
        (1, "wplata", "przyjeta", "podatek", "2026-09", "2026-10-20", CZAS),
        (1, "wplata", "odrzucona", None, None, None, CZAS),
        (1, "prowizja", "przyjeta", "prowizja", None, None, CZAS),
    ]


def test_bez_dopasowania_i_cofnieta_para_daja_rodzaje_z_faktura_tylko_gdy_trzeba(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "wyciag_pozycja": [_pozycja(1, "-40.00")],
        "wyciag_pozycja_bez_dopasowania": [{"id": 1, "pozycja_id": 1, "rozstrzygnieto_ts": CZAS, "entity_id": None}],
        "wyciag_pozycja_cofnieta_para": [
            {"id": 2, "pozycja_id": 1, "typ": "sprzedaz", "faktura_id": 1, "cofnieto_ts": CZAS, "entity_id": None},
            {"id": 3, "pozycja_id": 1, "typ": "zakup", "faktura_id": 2, "cofnieto_ts": CZAS, "entity_id": None},
        ],
        "faktura_sprzedazy": [{"id": 1, "brutto": "40.00", "waluta": "PLN"}],
        "faktura_zakupu": [{"id": 2, "brutto": "40.00", "waluta": "PLN"}],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _faktury_nowe(c, sprzedaz=(1,), zakup=(2,))
    bank.decyzje(z, c)
    assert _wiersze(nowa, "SELECT rodzaj, decyzja, faktura_sprzedazy_id, faktura_zakupu_id FROM wyciag_pozycja_decyzja "
                    "ORDER BY id") == [
        ("bez_faktury", "przyjeta", None, None),
        ("nie_ta_faktura", "przyjeta", 1, None),
        ("nie_ta_faktura", "przyjeta", None, 2),
    ]


def test_propozycja_wplaty_i_rozjazd_przenosza_wskazania(tmp_path: Path) -> None:
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "wyciag_pozycja": [_pozycja(1, "-1230.00")],
        "bank_wyciag": [
            {"id": 1, "rachunek_wlasny": IBAN, "numer": "00001", "saldo_otwarcia": "0.00",
             "saldo_zamkniecia": "-1230.00", "data_otwarcia": "2026-10-01", "data_zamkniecia": "2026-10-31",
             "zrodlo_pliku": "pazdziernik.mt940", "hash_wyciagu": None, "utworzono_ts": CZAS, "entity_id": None},
        ],
        "bank_propozycja_wplata": [
            {"id": 1, "pozycja_id": 1, "wplata_id": 9, "wplata_utworzona": 1, "entity_id": None},
        ],
        "bank_rozjazd_decyzja": [
            {"id": 1, "wyciag_id": 1, "poprzedni_wyciag_id": None, "uzasadnienie": "Brak ostatniego wiersza",
             "rozstrzygnieto_ts": CZAS, "entity_id": None},
        ],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.wyciagi(z, c)
    _wplaty_nowe(c)
    bank.decyzje(z, c)
    assert _wiersze(nowa, "SELECT pozycja_id, wplata_id, wplata_utworzona FROM wyciag_pozycja_wplata") == [(1, 9, 1)]
    assert _wiersze(nowa, "SELECT wyciag_id, poprzedni_wyciag_id, roznica_wal, powod, utworzono "
                    "FROM wyciag_rozjazd_decyzja") == [(1, None, None, "Brak ostatniego wiersza", CZAS)]


def _wplaty_nowe(c: Cel) -> None:
    c.wstaw(
        "wplata",
        {"rodzaj": "podatek", "data": "2026-10-20", "okres": "2026-09", "kwota_gr": 123000,
         "rodzaj_zapisu": "pierwotny", "utworzono": CZAS},
        zrodla=(Pochodzenie("wplata", "9"),),
        id=9,
    )


def test_wycofany_rachunek_domyslny_odmawia_zamiast_wpisu(tmp_path: Path) -> None:
    z, nowa, c = _srodowisko(tmp_path, {"rachunek_bankowy": [_rachunek(aktywny=0, domyslny=1)]})
    bank.kartoteki(z, c)
    assert [o.kod for o in c.odmowy] == ["bank.domyslny_wycofany"]
    assert _wiersze(nowa, "SELECT id FROM rachunek_bankowy") == []


def test_stara_baza_z_wyciagiem_i_kontrahentem_przenosi_sie_do_nowych_tabel(tmp_path: Path) -> None:
    # Fikcyjna stara baza: rachunek, wyciąg z jedną pozycją i kontrahent z kartoteki ze statusem VAT.
    stare: Stare = {
        "rachunek_bankowy": [_rachunek()],
        "bank_wyciag": [
            {"id": 1, "rachunek_wlasny": IBAN, "numer": "00001", "saldo_otwarcia": "1000.00",
             "saldo_zamkniecia": "960.00", "data_otwarcia": "2026-09-01", "data_zamkniecia": "2026-09-30",
             "zrodlo_pliku": "wrzesien.mt940", "hash_wyciagu": None, "utworzono_ts": CZAS, "entity_id": None},
        ],
        "wyciag_pozycja": [_pozycja(1, "-40.00", opis="Zakup towaru")],
        "kontrahenci_cache": [
            {"nip": NIP, "nazwa": "Dostawca Próbny", "adres": None, "data_zapisu": "2026-09-30 23:59:59",
             "status_vat": "Czynny", "entity_id": None},
        ],
    }
    z, nowa, c = _srodowisko(tmp_path, stare)
    bank.kartoteki(z, c)
    bank.wyciagi(z, c)
    bank.sprawdzenia(z, c)
    assert c.odmowy == ()
    assert _wiersze(nowa, "SELECT numer, saldo_otwarcia_wal, saldo_zamkniecia_wal FROM wyciag") == [
        ("00001", "1000.00", "960.00"),
    ]
    assert _wiersze(nowa, "SELECT rachunek, kwota_wal, opis FROM wyciag_pozycja") == [
        (NUMER_NORM, "-40.00", "Zakup towaru"),
    ]
    assert _wiersze(nowa, "SELECT nip, rodzaj, na_dzien, wynik FROM kontrahent_sprawdzenie") == [
        (NIP, "status_vat", "2026-09-30", 1),
    ]


def test_opis_przeniesienia_wczytuje_wszystkie_tabele(tmp_path: Path) -> None:
    plik = Path(bank.__file__).resolve().parents[1] / "opisy" / "bank.toml"
    modul = opis.wczytaj(plik)
    assert sorted(t.stara for t in modul.tabele) == sorted([
        "rachunek_bankowy", "bank_regula", "bank_wyciag", "wyciag_pozycja", "weryfikacja_rachunku",
        "status_vat_dostawcy_na_dzien", "zawiadomienie_zaw_nr", "zaplata_bez_rachunku",
        "wyciag_pozycja_przypisanie", "wyciag_pozycja_przypisanie_zakup", "bank_propozycja_decyzja",
        "wyciag_pozycja_bez_dopasowania", "wyciag_pozycja_cofnieta_para", "bank_propozycja_wplata",
        "bank_rozjazd_decyzja",
    ])
    assert [k.nazwa for k in modul.kontrole] == [
        "kwoty i salda pozycji wyciągu", "salda otwarcia i zamknięcia wyciągów", "przydziały sprzedaży",
        "przydziały zakupu", "zapłaty bez rachunku", "sumy transakcji sprawdzeń rachunków",
    ]


def test_ladowanie_laduje_fazy_w_kolejności_z_opisu() -> None:
    fazy = [(lad.funkcja.__name__, lad.faza.value) for lad in bank.LADOWANIE]
    assert fazy == [
        ("kartoteki", "KARTOTEKI"),
        ("wyciagi", "DOKUMENTY"),
        ("sprawdzenia", "DOKUMENTY"),
        ("zaplaty", "ZAPISY"),
        ("decyzje", "DECYZJE_I_OBLICZENIA"),
    ]
