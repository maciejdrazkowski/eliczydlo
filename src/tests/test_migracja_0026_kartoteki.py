"""Migracja 0026 — fundament kartotek: bieg na świeżej bazie, bieg na
bazie z danymi sprzed migracji, odmowa na bazie w złym stanie oraz
blokady schematu, które ta migracja zakłada.

Każda blokada ma tu test, który ją NARUSZA i sprawdza, że baza odmawia —
bo blokada bez takiego testu jest deklaracją, a nie więzem. Wszystko na
`tmp_path`, nigdy na bazie produkcyjnej.
"""

from __future__ import annotations

import json
import shutil
import sqlite3

import pytest

from eliczydlo.bledy import BazaError
from eliczydlo.core import db

#: Ostatnia migracja przed tą, którą ten plik bada.
POPRZEDNIA = "0025_jedna_otwarta_proba_ksef"
BADANA = "0026_kartoteki_i_historie"


def _katalog_do(numer: str, tmp_path):
    """Kopia katalogu migracji obcięta do `numer` włącznie — pozwala
    zbudować bazę w stanie SPRZED badanej migracji i dopiero potem ją
    zastosować."""
    katalog = tmp_path / f"migracje_do_{numer[:4]}"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem <= numer:
            shutil.copy(plik, katalog / plik.name)
    return katalog


def _baza_przed_0026(tmp_path, nazwa: str = "przed.db"):
    katalog = _katalog_do(POPRZEDNIA, tmp_path)
    conn = db.polacz(tmp_path / nazwa)
    zastosowane = db.migruj(conn, katalog)
    assert BADANA not in zastosowane
    return conn


def _dolacz_0026(tmp_path, conn) -> list[str]:
    katalog = _katalog_do(BADANA, tmp_path)
    return db.migruj(conn, katalog)


def _oznacz_podmiot(conn, nip: str = "1122003017", nazwa: str = "Kowalski.example") -> None:
    conn.execute(
        "INSERT OR REPLACE INTO podmiot (id, entity_id, nazwa) VALUES (1, ?, ?)",
        (nip, nazwa),
    )
    conn.commit()


def _wyciag_pozycja(conn, rachunek: str, hash_pozycji: str) -> int:
    kursor = conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
             typ_zrodla, hash_pozycji)
        VALUES (?, '2026-08-01', '-1200.00', 'ZUS', 'wyciag.csv', 'csv', ?)
        """,
        (rachunek, hash_pozycji),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def _srodek(conn, nazwa: str = "Samochód dostawczy") -> int:
    kursor = conn.execute(
        """
        INSERT INTO srodek_trwaly
            (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna)
        VALUES (?, '741-2', '2026-02-15', '120000.00', '0.20')
        """,
        (nazwa,),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


@pytest.fixture
def conn(tmp_path):
    """Baza po WSZYSTKICH migracjach, łącznie z 0026."""
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


# --- bieg 1: świeża baza -------------------------------------------------


def test_migracja_przechodzi_na_swiezej_bazie(tmp_path):
    polaczenie = db.polacz(tmp_path / "swieza.db")
    zastosowane = db.migruj(polaczenie)

    assert BADANA in zastosowane
    tabele = {
        r[0]
        for r in polaczenie.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert {
        "rachunek_bankowy",
        "profil_podatkowy",
        "ubezpieczony",
        "okres_ubezpieczenia",
        "zakres_skladek_okresu",
        "ulga_skladkowa",
        "zmiana_ustawienia",
        "kopia_zapasowa",
    } <= tabele
    # Więzy zostają WŁĄCZONE — przebudowa tabeli `dokument` ich nie gasi.
    assert polaczenie.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert polaczenie.execute("PRAGMA foreign_key_check").fetchall() == []
    assert polaczenie.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    polaczenie.close()


# --- bieg 2: baza z danymi sprzed migracji -------------------------------


def test_migracja_na_bazie_z_danymi_zachowuje_dane_i_zasiewa_rachunki(tmp_path):
    przed = _baza_przed_0026(tmp_path)
    _oznacz_podmiot(przed)
    srodek_id = _srodek(przed)
    _wyciag_pozycja(przed, "PL61109010140000071219812874", "h1")
    _wyciag_pozycja(przed, "PL61109010140000071219812874", "h2")
    _wyciag_pozycja(przed, "PL27114020040000300201355387", "h3")

    # Dwa dokumenty w łańcuchu wersji: korekta wskazuje na pierwotny.
    pierwotny = przed.execute(
        "INSERT INTO dokument (rodzaj, sciezka, zrodlo, numer_dokumentu) "
        "VALUES ('faktura_zakupu', 'a.xml', 'ksef', 'FZ/1')",
    ).lastrowid
    # Korekta ma wszystkie 17 przepisywanych kolumn niepuste, żeby zgubiona kolumna była widoczna.
    korekta = przed.execute(
        "INSERT INTO dokument (rodzaj, sciezka, zrodlo, numer_dokumentu, "
        "poprzednia_wersja_id, wersja, nr_ksef, kontrahent_nip, data_dokumentu, kwota_brutto, "
        "hash_sha256, rozmiar_bajtow, encja_typ, encja_id, dodano_ts, entity_id) VALUES "
        "('faktura_zakupu', 'b.xml', 'ksef', 'FZ/1', ?, 2, 'KSEF-1', '1111111111', '2026-03-05', "
        "'1234.50', 'abc123', 4096, 'faktura_zakupu', 7, '2026-03-05T10:00:00Z', 'ent-7')",
        (pierwotny,),
    ).lastrowid
    # Wpis dziennika w kształcie, jaki pisze `kpir.srodki_trwale`.
    przed.execute(
        "INSERT INTO dziennik_zdarzen (operacja, encja, dane_po) VALUES "
        "('przyjecie_srodka_trwalego', 'srodek_trwaly', ?)",
        (json.dumps({"id": srodek_id, "nazwa": "Samochód"}, ensure_ascii=False),),
    )
    przed.commit()
    kolumny_dokumentu = (
        "id, rodzaj, numer_dokumentu, nr_ksef, kontrahent_nip, data_dokumentu, kwota_brutto, "
        "hash_sha256, rozmiar_bajtow, sciezka, zrodlo, wersja, poprzednia_wersja_id, encja_typ, "
        "encja_id, dodano_ts, entity_id"
    )
    wiersz_przed = tuple(
        przed.execute(f"SELECT {kolumny_dokumentu} FROM dokument WHERE id = ?", (korekta,)).fetchone()
    )

    zastosowane = _dolacz_0026(tmp_path, przed)
    assert zastosowane == [BADANA]

    # (a) Kolumny kartotekowe istnieją i są PUSTE — migracja niczego nie
    #     wymyśliła za składnik przyjęty przed nią.
    wiersz = przed.execute(
        "SELECT numer_inwentarzowy, lokalizacja, osoba_odpowiedzialna, numer_vin "
        "FROM srodek_trwaly WHERE id = ?",
        (srodek_id,),
    ).fetchone()
    assert tuple(wiersz) == (None, None, None, None)

    # (b) Wiersz ogniwa łańcucha przeżył przebudowę tabeli w całości: każda z 17 przepisywanych kolumn
    #     ma wartość sprzed migracji, w tym `poprzednia_wersja_id` odtwarzane osobnym UPDATE.
    assert tuple(
        przed.execute(f"SELECT {kolumny_dokumentu} FROM dokument WHERE id = ?", (korekta,)).fetchone()
    ) == wiersz_przed
    assert przed.execute("SELECT count(*) FROM dokument").fetchone()[0] == 2

    # (c) Indeksy i wyzwalacz z 0019 zostały odtworzone.
    obiekty = {
        r[0]
        for r in przed.execute(
            "SELECT name FROM sqlite_master WHERE tbl_name = 'dokument'"
        )
    }
    assert {
        "idx_dokument_hash",
        "idx_dokument_nr_ksef",
        "idx_dokument_numer_kontrahent",
        "idx_dokument_encja",
        "idx_dokument_wersja",
        "trg_dokument_entity_id",
    } <= obiekty

    # (d) `encja_id` uzupełniony wstecz dla środka trwałego.
    assert przed.execute(
        "SELECT encja_id FROM dziennik_zdarzen WHERE encja = 'srodek_trwaly'"
    ).fetchone()[0] == srodek_id

    # (e) Kartoteka rachunków własnych zasiana z wyciągów: DWA rachunki,
    #     nie trzy — trzecia pozycja dotyczy tego samego numeru.
    rachunki = przed.execute(
        "SELECT wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "       nazwa_banku, waluta, zrodlo, domyslny "
        "FROM rachunek_bankowy ORDER BY iban"
    ).fetchall()
    assert len(rachunki) == 2
    assert rachunki[0][0] == "wlasny"
    assert rachunki[0][1] == "1122003017"
    assert rachunki[0][2] == "Kowalski.example"
    assert rachunki[0][6] == "import_z_banku"
    # Waluta i nazwa banku ZOSTAJĄ NIEZNANE — plik wyciągu ich nie niesie.
    assert rachunki[0][4] is None
    assert rachunki[0][5] is None
    # Żaden zasiany rachunek nie jest domyślny — tego nikt nie wskazał.
    assert {r[7] for r in rachunki} == {0}

    assert przed.execute("PRAGMA foreign_key_check").fetchall() == []
    przed.close()


def test_migracja_nie_zasiewa_rachunkow_gdy_nie_ma_podmiotu(tmp_path):
    """Bez wiersza `podmiot` nie wiadomo, do kogo należy rachunek —
    a napis zastępczy w `wlasciciel_nazwa` byłby wymyśleniem właściciela."""
    przed = _baza_przed_0026(tmp_path)
    _wyciag_pozycja(przed, "PL61109010140000071219812874", "h1")

    _dolacz_0026(tmp_path, przed)

    assert przed.execute("SELECT count(*) FROM rachunek_bankowy").fetchone()[0] == 0
    # Pozycja wyciągu nietknięta — migracja niczego nie skasowała.
    assert przed.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 1
    przed.close()


# --- odmowa na bazie w złym stanie --------------------------------------


def test_migracja_odmawia_gdy_ten_sam_rachunek_zapisano_dwoma_sposobami(tmp_path):
    przed = _baza_przed_0026(tmp_path)
    _oznacz_podmiot(przed)
    _wyciag_pozycja(przed, "PL61109010140000071219812874", "h1")
    _wyciag_pozycja(przed, "61 1090 1014 0000 0712 1981 2874", "h2")

    with pytest.raises(BazaError) as awaria:
        _dolacz_0026(tmp_path, przed)

    assert awaria.value.kod == "baza.migracja_nieudana"
    assert isinstance(awaria.value.__cause__, sqlite3.IntegrityError)
    assert "Migracja 0026 nie może przejść" in str(awaria.value)
    # NIC nie zostało skasowane ani naprawione po cichu.
    assert przed.execute("SELECT count(*) FROM wyciag_pozycja").fetchone()[0] == 2
    assert BADANA not in db.zastosowane_migracje(przed)
    przed.close()


def test_migracja_odmawia_gdy_dokument_wskazuje_nieistniejaca_wersje(tmp_path):
    przed = _baza_przed_0026(tmp_path)
    # Wiszące wskazanie da się w ogóle zbudować wyłącznie przy
    # wyłączonych więzach — i właśnie takie zastane bazy straż ma złapać.
    przed.execute("PRAGMA foreign_keys = OFF")
    przed.execute(
        "INSERT INTO dokument (rodzaj, sciezka, zrodlo, poprzednia_wersja_id) "
        "VALUES ('inny', 'a.pdf', 'recznie', 4242)"
    )
    przed.commit()
    przed.execute("PRAGMA foreign_keys = ON")

    with pytest.raises(BazaError) as awaria:
        _dolacz_0026(tmp_path, przed)

    assert awaria.value.kod == "baza.migracja_nieudana"
    assert isinstance(awaria.value.__cause__, sqlite3.IntegrityError)
    assert "Migracja 0026 nie może przejść" in str(awaria.value)
    assert przed.execute("SELECT count(*) FROM dokument").fetchone()[0] == 1
    przed.close()


# --- blokady schematu: środek trwały ------------------------------------


def test_numer_inwentarzowy_jest_niepowtarzalny(conn):
    _srodek(conn, "A")
    _srodek(conn, "B")
    conn.execute("UPDATE srodek_trwaly SET numer_inwentarzowy = 'ST/2026/001' WHERE id = 1")

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE srodek_trwaly SET numer_inwentarzowy = 'ST/2026/001' WHERE id = 2"
        )


def test_dwa_skladniki_bez_numeru_inwentarzowego_wspolistnieja(conn):
    """Indeks jest CZĘŚCIOWY: brak numeru nie koliduje z brakiem numeru."""
    _srodek(conn, "A")
    _srodek(conn, "B")
    assert conn.execute(
        "SELECT count(*) FROM srodek_trwaly WHERE numer_inwentarzowy IS NULL"
    ).fetchone()[0] == 2


def test_numer_vin_jest_niepowtarzalny(conn):
    _srodek(conn, "A")
    _srodek(conn, "B")
    conn.execute("UPDATE srodek_trwaly SET numer_vin = 'WBA12345678901234' WHERE id = 1")

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE srodek_trwaly SET numer_vin = 'WBA12345678901234' WHERE id = 2"
        )


def test_pusty_numer_inwentarzowy_jest_odrzucany(conn):
    _srodek(conn, "A")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE srodek_trwaly SET numer_inwentarzowy = '   ' WHERE id = 1")


# --- blokady schematu: rachunek bankowy ---------------------------------


def _rachunek(conn, iban: str, **nadpisz) -> int:
    dane = {
        "wlasciciel_typ": "wlasny",
        "wlasciciel_nip": "1122003017",
        "wlasciciel_nazwa": "Kowalski.example",
        "iban": iban,
        "zrodlo": "recznie",
    }
    dane.update(nadpisz)
    kolumny = ", ".join(dane)
    znaki = ", ".join("?" for _ in dane)
    kursor = conn.execute(
        f"INSERT INTO rachunek_bankowy ({kolumny}) VALUES ({znaki})",
        tuple(dane.values()),
    )
    return int(kursor.lastrowid or 0)


def test_ten_sam_rachunek_zapisany_inaczej_nie_wchodzi_dwa_razy(conn):
    _rachunek(conn, "PL61109010140000071219812874")
    with pytest.raises(sqlite3.IntegrityError):
        _rachunek(conn, "61 1090 1014 0000 0712 1981 2874")


def test_najwyzej_jeden_rachunek_domyslny(conn):
    _rachunek(conn, "PL61109010140000071219812874", domyslny=1)
    with pytest.raises(sqlite3.IntegrityError):
        _rachunek(conn, "PL27114020040000300201355387", domyslny=1)


def test_wiele_rachunkow_niedomyslnych_wspolistnieje(conn):
    _rachunek(conn, "PL61109010140000071219812874")
    _rachunek(conn, "PL27114020040000300201355387")
    assert conn.execute("SELECT count(*) FROM rachunek_bankowy").fetchone()[0] == 2


def test_rachunek_kontrahenta_nie_moze_byc_domyslny(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _rachunek(
            conn,
            "PL61109010140000071219812874",
            wlasciciel_typ="kontrahent",
            domyslny=1,
        )


def test_rachunek_nieaktywny_nie_moze_byc_domyslny(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _rachunek(conn, "PL61109010140000071219812874", domyslny=1, aktywny=0)


def test_waluta_moze_byc_nieznana_ale_nie_moze_byc_bylejaka(conn):
    _rachunek(conn, "PL61109010140000071219812874", waluta=None)
    with pytest.raises(sqlite3.IntegrityError):
        _rachunek(conn, "PL27114020040000300201355387", waluta="złoty")


# --- blokady schematu: profil podatkowy ---------------------------------


def _profil(conn, od: str, do: str | None = None, forma: str = "liniowy") -> int:
    kursor = conn.execute(
        """
        INSERT INTO profil_podatkowy
            (obowiazuje_od, obowiazuje_do, forma_opodatkowania, status_vat,
             czestotliwosc_jpk, kod_urzedu_skarbowego, nazwa_urzedu, adres_urzedu)
        VALUES (?, ?, ?, 'czynny', 'miesieczna', '1471',
                'Urząd Skarbowy Warszawa-Śródmieście',
                'ul. Marszałkowska 100/102, 00-017 Warszawa')
        """,
        (od, do, forma),
    )
    return int(kursor.lastrowid or 0)


def test_najwyzej_jeden_profil_otwarty(conn):
    _profil(conn, "2024-01-01", "2025-12-31")
    _profil(conn, "2026-01-01", None)
    with pytest.raises(sqlite3.IntegrityError):
        _profil(conn, "2027-01-01", None)


def test_indeks_pilnuje_jednego_otwartego_profilu_takze_bez_wyzwalaczy(conn):
    """Indeks częściowy i wyzwalacz nakładania zachodzą na siebie
    CELOWO: dwa profile otwarte zawsze się nakładają, więc w normalnym
    biegu odmawia ten, który zdąży pierwszy.

    Ten test zdejmuje wyzwalacze i pokazuje, że sam indeks wystarcza —
    inaczej „najwyżej jeden otwarty profil" byłoby własnością programu
    w wyzwalaczu, którą kolejna migracja mogłaby zdjąć razem z nim, nie
    zauważywszy, co przy okazji przestało obowiązywać."""
    conn.execute("DROP TRIGGER trg_profil_podatkowy_nakladanie_insert")
    conn.execute("DROP TRIGGER trg_profil_podatkowy_nakladanie_update")

    _profil(conn, "2024-01-01", None)
    with pytest.raises(sqlite3.IntegrityError) as awaria:
        _profil(conn, "2026-01-01", None)
    assert "uq_profil_podatkowy_otwarty" in str(awaria.value)


def test_profil_nie_moze_nachodzic_na_istniejacy(conn):
    _profil(conn, "2024-01-01", "2025-12-31")
    with pytest.raises(sqlite3.IntegrityError) as awaria:
        _profil(conn, "2025-06-01", "2026-12-31")
    assert "nachodzi" in str(awaria.value)


def test_profil_otwarty_nachodzi_na_kazdy_pozniejszy_okres(conn):
    """NULL w `obowiazuje_do` znaczy „obowiązuje nadal" — a więc NALEŻY
    do każdego późniejszego dnia. Gdyby czytelnik potraktował go jak
    „nie ten okres", drugi profil wszedłby bez oporu."""
    _profil(conn, "2024-01-01", None)
    with pytest.raises(sqlite3.IntegrityError):
        _profil(conn, "2030-01-01", "2030-12-31")


def test_profil_przyjmuje_okresy_stykajace_sie_bez_nachodzenia(conn):
    _profil(conn, "2024-01-01", "2025-12-31")
    _profil(conn, "2026-01-01", "2026-12-31")
    assert conn.execute("SELECT count(*) FROM profil_podatkowy").fetchone()[0] == 2


def test_profil_odrzuca_date_ktora_nie_jest_data(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _profil(conn, "01.01.2026")


def test_profil_odrzuca_koniec_wczesniejszy_niz_poczatek(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _profil(conn, "2026-06-01", "2026-01-01")


def test_profil_odrzuca_forme_spoza_slownika(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _profil(conn, "2026-01-01", None, forma="karta_podatkowa")


def test_profil_nie_ma_domyslnej_formy_opodatkowania(conn):
    """Forma jest NOT NULL BEZ wartości domyślnej — program nie ma prawa
    założyć liniowego za właściciela."""
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO profil_podatkowy
                (obowiazuje_od, status_vat, czestotliwosc_jpk,
                 kod_urzedu_skarbowego, nazwa_urzedu, adres_urzedu)
            VALUES ('2026-01-01', 'czynny', 'miesieczna', '1471', 'US', 'adres')
            """
        )


# --- blokady schematu: ubezpieczenia ------------------------------------


def _ubezpieczony(conn, pesel: str = "87010112349", rola: str = "wlasciciel") -> int:
    kursor = conn.execute(
        "INSERT INTO ubezpieczony (imie, nazwisko, pesel, rola) "
        "VALUES ('Anna', 'Kowalska', ?, ?)",
        (pesel, rola),
    )
    return int(kursor.lastrowid or 0)


def _okres(conn, osoba: int, od: str, do: str | None, kod: str = "051100") -> int:
    kursor = conn.execute(
        "INSERT INTO okres_ubezpieczenia "
        "(ubezpieczony_id, kod_tytulu, obowiazuje_od, obowiazuje_do, podstawa_zdrowotnej) "
        "VALUES (?, ?, ?, ?, 'dochod')",
        (osoba, kod, od, do),
    )
    return int(kursor.lastrowid or 0)


def test_pesel_musi_miec_jedenascie_cyfr(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _ubezpieczony(conn, pesel="870101 12345")
    with pytest.raises(sqlite3.IntegrityError):
        _ubezpieczony(conn, pesel="8701011234")


def test_pesel_jest_niepowtarzalny(conn):
    _ubezpieczony(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _ubezpieczony(conn)


def test_kod_tytulu_musi_byc_szescioma_cyframi(conn):
    osoba = _ubezpieczony(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _okres(conn, osoba, "2024-07-01", None, kod="05 11 00")


def test_okresy_ubezpieczenia_nie_moga_nachodzic(conn):
    osoba = _ubezpieczony(conn)
    _okres(conn, osoba, "2024-07-01", "2026-06-30")
    with pytest.raises(sqlite3.IntegrityError) as awaria:
        _okres(conn, osoba, "2026-01-01", "2026-12-31")
    assert "nachodzi" in str(awaria.value)


def test_okresy_roznych_osob_moga_sie_pokrywac(conn):
    a = _ubezpieczony(conn, "87010112349")
    b = _ubezpieczony(conn, "90020212345")
    _okres(conn, a, "2024-07-01", "2026-06-30")
    _okres(conn, b, "2024-07-01", "2026-06-30")
    assert conn.execute("SELECT count(*) FROM okres_ubezpieczenia").fetchone()[0] == 2


def test_najwyzej_jeden_okres_otwarty_na_osobe(conn):
    osoba = _ubezpieczony(conn)
    _okres(conn, osoba, "2020-01-01", "2023-12-31")
    _okres(conn, osoba, "2024-07-01", None)
    with pytest.raises(sqlite3.IntegrityError):
        _okres(conn, osoba, "2030-01-01", None)


def test_indeks_pilnuje_jednego_otwartego_okresu_takze_bez_wyzwalaczy(conn):
    """Jak przy profilu podatkowym: indeks częściowy jest tu drugą,
    niezależną od wyzwalacza odpowiedzią na to samo pytanie."""
    conn.execute("DROP TRIGGER trg_okres_ubezpieczenia_nakladanie_insert")
    conn.execute("DROP TRIGGER trg_okres_ubezpieczenia_nakladanie_update")
    osoba = _ubezpieczony(conn)

    _okres(conn, osoba, "2024-07-01", None)
    with pytest.raises(sqlite3.IntegrityError) as awaria:
        _okres(conn, osoba, "2026-01-01", None)
    # Indeks na zwykłej kolumnie melduje się nazwą kolumny, nie nazwą
    # indeksu — to i tak wystarcza, żeby odróżnić go od wyzwalacza,
    # którego komunikat mówi „nachodzi".
    assert "UNIQUE constraint failed: okres_ubezpieczenia.ubezpieczony_id" in str(
        awaria.value
    )


def test_zakres_skladek_nie_powtarza_tej_samej_skladki(conn):
    osoba = _ubezpieczony(conn)
    okres = _okres(conn, osoba, "2024-07-01", None)
    # Jawna lista kolumn (nie goły VALUES) — dołożyło
    # `entity_id` (migracja 0028), więc tabela ma dziś trzy kolumny, nie
    # dwie; jawna lista przeżywa taką zmianę schematu bez modyfikacji.
    conn.execute(
        "INSERT INTO zakres_skladek_okresu (okres_ubezpieczenia_id, skladka) "
        "VALUES (?, 'chorobowe')",
        (okres,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO zakres_skladek_okresu (okres_ubezpieczenia_id, skladka) "
            "VALUES (?, 'chorobowe')",
            (okres,),
        )


def test_ulga_wymaga_podstawy_prawnej(conn):
    osoba = _ubezpieczony(conn)
    okres = _okres(conn, osoba, "2024-07-01", None)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO ulga_skladkowa "
            "(okres_ubezpieczenia_id, rodzaj, obowiazuje_od, podstawa_prawna) "
            "VALUES (?, 'ulga_na_start', '2024-07-01', '  ')",
            (okres,),
        )


def test_schemat_nie_ogranicza_dlugosci_ulgi_na_start(conn):
    """Sześć miesięcy z art. 18 ust. 1 ustawy o Prawie przedsiębiorców to
    PRZEPIS, a przepisy mieszkają w rejestrze reguł, nie w CHECK-u.
    Schemat przyjmuje dłuższy okres; odmówić ma warstwa usług, która
    czyta regułę na dzień."""
    osoba = _ubezpieczony(conn)
    okres = _okres(conn, osoba, "2024-07-01", None)
    conn.execute(
        "INSERT INTO ulga_skladkowa "
        "(okres_ubezpieczenia_id, rodzaj, obowiazuje_od, obowiazuje_do, podstawa_prawna) "
        "VALUES (?, 'ulga_na_start', '2024-07-01', '2026-07-01', "
        "'art. 18 ust. 1 ustawy z 6.03.2018 — Prawo przedsiębiorców')",
        (okres,),
    )
    assert conn.execute("SELECT count(*) FROM ulga_skladkowa").fetchone()[0] == 1


# --- blokady schematu: historie i wpłaty --------------------------------


def test_zmiana_ustawienia_odrzuca_zmiane_ktora_niczego_nie_zmienia(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO zmiana_ustawienia (klucz, z_wartosci, na_wartosc, obowiazuje_od) "
            "VALUES ('firma.nazwa', 'AUTO', 'AUTO', '2026-01-01')"
        )


def test_jeden_klucz_nie_ma_dwoch_wartosci_od_tego_samego_dnia(conn):
    conn.execute(
        "INSERT INTO zmiana_ustawienia (klucz, z_wartosci, na_wartosc, obowiazuje_od) "
        "VALUES ('firma.nazwa', 'A', 'B', '2026-01-01')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO zmiana_ustawienia (klucz, z_wartosci, na_wartosc, obowiazuje_od) "
            "VALUES ('firma.nazwa', 'A', 'C', '2026-01-01')"
        )


def test_kopia_zapasowa_wymaga_rozstrzygnietego_wyniku(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO kopia_zapasowa (rodzaj) VALUES ('zrzut')")


def _wplata(conn, okres: str = "2026-08") -> int:
    kursor = conn.execute(
        "INSERT INTO wplata (rodzaj, data_wplaty, okres, kwota) "
        "VALUES ('skladka_zdrowotna', '2026-09-18', ?, '381.78')",
        (okres,),
    )
    return int(kursor.lastrowid or 0)


def test_jedna_pozycja_wyciagu_uzgadnia_najwyzej_jedna_wplate_na_rodzaj_i_okres(conn):
    # Od migracji 0422 (podział przelewu ZUS) pozycja przyjmuje po jednej wpłacie na rodzaj i okres, więc druga
    # wpłata tego samego rodzaju i okresu jest odrzucana. Suma podziału względem przelewu pilnuje `uslugi.bank`.
    pozycja = _wyciag_pozycja(conn, "PL61109010140000071219812874", "h1")
    a = _wplata(conn, "2026-08")
    b = _wplata(conn, "2026-08")
    conn.execute(
        "UPDATE wplata SET wyciag_pozycja_id = ?, pewnosc_uzgodnienia = 'pewne' WHERE id = ?",
        (pozycja, a),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE wplata SET wyciag_pozycja_id = ?, pewnosc_uzgodnienia = 'pewne' "
            "WHERE id = ?",
            (pozycja, b),
        )
    # Ten sam rodzaj w innym okresie to inna składka tego samego przelewu, więc przechodzi.
    c = _wplata(conn, "2026-09")
    conn.execute(
        "UPDATE wplata SET wyciag_pozycja_id = ?, pewnosc_uzgodnienia = 'pewne' WHERE id = ?",
        (pozycja, c),
    )
    assert conn.execute(
        "SELECT COUNT(*) FROM wplata WHERE wyciag_pozycja_id = ?", (pozycja,)
    ).fetchone()[0] == 2


def test_uzgodnienie_bez_podanej_pewnosci_jest_odrzucane(conn):
    pozycja = _wyciag_pozycja(conn, "PL61109010140000071219812874", "h1")
    wplata_id = _wplata(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE wplata SET wyciag_pozycja_id = ? WHERE id = ?", (pozycja, wplata_id)
        )


def test_pewnosc_bez_pozycji_wyciagu_jest_odrzucana(conn):
    wplata_id = _wplata(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE wplata SET pewnosc_uzgodnienia = 'pewne' WHERE id = ?", (wplata_id,)
        )


# --- poszerzony słownik `dokument.encja_typ` ----------------------------


def test_dokument_wiaze_sie_ze_srodkiem_trwalym(conn):
    srodek_id = _srodek(conn)
    conn.execute(
        "INSERT INTO dokument (rodzaj, sciezka, zrodlo, encja_typ, encja_id) "
        "VALUES ('inny', 'ot.pdf', 'recznie', 'srodek_trwaly', ?)",
        (srodek_id,),
    )
    assert conn.execute(
        "SELECT count(*) FROM dokument WHERE encja_typ = 'srodek_trwaly'"
    ).fetchone()[0] == 1


def test_dokument_nadal_odrzuca_encje_spoza_slownika(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO dokument (rodzaj, sciezka, zrodlo, encja_typ, encja_id) "
            "VALUES ('inny', 'x.pdf', 'recznie', 'remanent', 1)"
        )
