"""Wspólna scena testów rezerwy „Ile odłożyć”: profil podatkowy, faktura
sprzedaży z VAT-em, wpłata klienta z wyciągu i księgowanie marca — dla
JDG — oraz spółka z o.o. z kartoteką CIT — dla zestawienia CIT.

Testy usługi, strony i CLI budują ten sam stan, więc kwoty 230,00 zł (VAT),
190,00 zł (PIT), 432,54 zł (zdrowotna) i 852,54 zł (razem) są jedną umową,
policzoną w docstringu `test_uslugi_ile_odlozyc`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from sqlite3 import Connection

from eliczydlo.ksiegi import osoba
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.ksiegi import PozycjaBilansuOtwarcia, PozycjaDekretu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo

START_SPOLKI = date(2027, 1, 1)
KONIEC_SPOLKI = date(2027, 12, 31)


def zapisz_profil(
    conn: Connection,
    *,
    forma: str = "liniowy",
    od: date = date(2026, 1, 1),
    do: date | None = None,
    czestotliwosc_jpk: str = "miesieczna",
    zaliczki_sposob: str | None = None,
) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        obowiazuje_do=do,
        forma_opodatkowania=forma,
        status_vat="czynny",
        czestotliwosc_jpk=czestotliwosc_jpk,
        # Scena nie prowadzi metody kasowej; kwartalny profil bez tej odpowiedzi odmawia (art. 21 ust. 1 ustawy o VAT).
        metoda_kasowa=False,
        zaliczki_sposob=zaliczki_sposob,
        # Bramka art. 22k ust. 11: kwartalne w roku startu 2026 wymagają odpowiedzi o wcześniejszej działalności.
        wczesniejsza_dzialalnosc=False if zaliczki_sposob == "kwartalne" else None,
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Jagiellońska 15, 03-719 Warszawa",
    )


def faktura_z_vatem(
    conn: Connection,
    *,
    numer: str = "FV/2026/1",
    data: str = "2026-03-10",
    rok: int = 2026,
    nr_w_roku: int = 1,
) -> int:
    """Faktura netto 1000 zł + VAT 230 zł (23%), z nagłówkową sumą VAT
    wpisaną jak robi to `faktury.wystaw` — rezerwa czyta tę kolumnę."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status
        ) VALUES (?, ?, ?, ?, ?, '1122003017', '1111111111',
                  'Gmina Testowa', 'ul. Testowa 1', 'vat',
                  '1000.00', '230.00', '1230.00', 'przyjeta')
        """,
        (numer, rok, nr_w_roku, data, data),
    )
    faktura_id = int(cur.lastrowid)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa', '1', 'szt', '1000.00', '1000.00',
                  '23', '230.00', '1230.00')
        """,
        (faktura_id,),
    )
    conn.commit()
    return faktura_id


#: Rachunek własny w złotych (IBAN o poprawnej sumie kontrolnej, dane fikcyjne).
RACHUNEK_PLN = "PL61109010140000071219812874"
#: Drugi rachunek własny, w euro.
RACHUNEK_EUR = "PL34109010140000071219812875"


def _rachunek_w_kartotece(conn: Connection, iban: str, waluta: str) -> None:
    """Rachunek własny z walutą w kartotece: z niego program bierze walutę wyciągu."""
    if conn.execute("SELECT 1 FROM rachunek_bankowy WHERE iban = ?", (iban,)).fetchone() is None:
        conn.execute(
            """
            INSERT INTO rachunek_bankowy
                (wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban,
                 nazwa_banku, waluta, zrodlo, aktywny, domyslny)
            VALUES ('wlasny', NULL, 'Testowa firma', ?, NULL, ?, 'recznie', 1, 0)
            """,
            (iban, waluta),
        )


def wplata_klienta(
    conn: Connection,
    *,
    faktura_id: int | None,
    kwota: str = "1230.00",
    data: str = "2026-03-20",
    hash_pozycji: str | None = None,
    rachunek: str = RACHUNEK_PLN,
    waluta_rachunku: str = "PLN",
) -> int:
    """Wpływ w wyciągu. `hash_pozycji` jest kluczem idempotencji (UNIQUE w
    migracji 0007), więc domyślnie składa się z treści pozycji. Zwraca `id`
    pozycji wyciągu. Rachunek trafia do kartoteki z walutą `waluta_rachunku`, jeśli go tam jeszcze nie ma."""
    _rachunek_w_kartotece(conn, rachunek, waluta_rachunku)
    klucz = hash_pozycji or f"hash-{faktura_id}-{kwota}-{data}"
    cur = conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, faktura_sprzedazy_id, pewnosc_dopasowania
        ) VALUES (
            ?, ?, ?, 'Zapłata FV/2026/1',
            'test.csv', 'csv', ?, ?, 'pewne'
        )
        """,
        (rachunek, data, kwota, klucz, faktura_id),
    )
    conn.commit()
    return int(cur.lastrowid or 0)


def zaksieguj_marzec(conn: Connection, cfg) -> None:
    """Remanent 2026 i jedna sprzedaż 1000 zł netto w marcu, z wpisem VAT-u
    do rejestru sprzedaży (faktura o id 1). P_39 lutego i marca wpisuje człowiek (zero),
    bo deklaracji za styczeń i luty w programie nie ma, a program nie zgaduje nadwyżki.
    Styczeń ma zero z początku działalności, więc bez wpisu."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    for okres in ("2026-02", "2026-03"):
        uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, okres, "0", kontekst=kontekst_testowy("nadwyżka P_39"))
    rv.zasilanie_sprzedaz(conn, faktura_z_vatem(conn))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("1000"),
        nip_pracodawcow=[],
    )


def _ustal_polityke(conn: Connection, *, od: date = START_SPOLKI) -> None:
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst_testowy("polityka rachunkowości"),
        obowiazuje_od=od,
        # Uchwała nie może być późniejsza niż początek obowiązywania (silnik odrzuca
        # politykę obowiązującą przed swoją uchwałą).
        uchwala_data=min(date(2026, 12, 15), od),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )


def zbuduj_spolke(
    katalog: Path,
    *,
    od: date = START_SPOLKI,
    do: date = KONIEC_SPOLKI,
    nazwa_okresu: str = "2027",
    podstawa: str | None = None,
) -> Connection:
    """Spółka z o.o. z okresem obrotowym `od`..`do` (domyślnie 2027), planem
    kont, polityką, bilansem otwarcia i JEDNĄ sprzedażą: 10 000 zł netto
    + VAT 2300 zł w marcu 2027 (dekret 10.03). Dochód podatkowy = 10 000 zł,
    bez kosztów i korekt. Kartoteki CIT NIE zakłada — robi to
    `ustal_kartoteke_cit`, żeby odmowa „brak kartoteki” była prawdziwa.

    Ten sam zestaw wywołań co fixture `spolka` w `test_podatki_cit.py`,
    który przechodzi w CI; tu bez korekt, amortyzacji i kosztów."""
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=od,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=nazwa_okresu, data_od=od, data_do=do, podstawa=podstawa
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=od)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=od)
    _ustal_polityke(conn, od=od)
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_id,
        pozycje=[
            PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 10),
        data_zaksiegowania=date(2027, 3, 10),
        opis="Faktura sprzedaży 1/2027",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=Decimal("12300.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("10000.00")),
            PozycjaDekretu(konto_numer="221", strona="Ma", kwota=Decimal("2300.00")),
        ],
    )
    return conn


def ustal_kartoteke_cit(conn: Connection, *, od: date = START_SPOLKI) -> None:
    """Mały podatnik, zaliczki miesięczne: stawka 9% z rejestru 2027."""
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=od,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2027 poniżej limitu — protokół ZW nr 3/2027",
    )
    potwierdz_stawke_cit_testowo(conn)
