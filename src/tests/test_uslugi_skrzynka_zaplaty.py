"""Testy ostrzeżeń PRZED zapłatą zakupów: `uslugi.kontrahenci
.ostrzezenia_przed_zaplata_zakupow` i karty w skrzynce pracy
(`kontrola:zaplata-*`). Rachunek sprzedawcy czytany jest z DOKUMENTU
faktury (elementy `Platnosc/RachunekBankowy/NrRB`), a dokumenty w
zasiewie używają przestrzeni nazw FA(3) wersji 2023 — czytanie po
nazwach lokalnych ma być odporne na wersje schematu."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, oznacz_profil_vat

RACHUNEK_NOWY = "61109010140000071219812874"
RACHUNEK_STARY = "24114010820000321005123456"
RACHUNEK_INNY = "02102010260000000000000000"

_SZABLON_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Fa xmlns="http://crd.gov.pl/wzor/2023/06/29/12648/">\n'
    "  <Naglowek/>\n"
    "  <Platnosc>\n"
    "    <RachunekBankowy>\n"
    "      <NrRB>{rachunek}</NrRB>\n"
    "    </RachunekBankowy>\n"
    "  </Platnosc>\n"
    "</Fa>\n"
)



def _xml_z_rachunkami(rachunki: tuple[str, ...]) -> str:
    """Dokument z kilkoma rachunkami sprzedawcy (np. zwykły i VAT)."""
    elementy = "".join(
        f"<RachunekBankowy><NrRB>{r}</NrRB></RachunekBankowy>" for r in rachunki
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Fa xmlns="http://crd.gov.pl/wzor/2023/06/29/12648/">'
        f"<Naglowek/><Platnosc>{elementy}</Platnosc></Fa>\n"
    )


def _dodaj_fakture_zakupu(
    conn: sqlite3.Connection,
    tmp_path: Path,
    *,
    numer: str,
    nip: str,
    rachunek: str | None,
    data: str = "2026-11-10",
    dodatkowe: tuple[str, ...] = (),
) -> int:
    sciezka_xml = ""
    if rachunek is not None:
        plik = tmp_path / f"{numer.replace('/', '_')}.xml"
        tresc = (
            _xml_z_rachunkami((rachunek, *dodatkowe))
            if dodatkowe
            else _SZABLON_XML.format(rachunek=rachunek)
        )
        plik.write_text(tresc, encoding="utf-8")
        sciezka_xml = str(plik)
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto, sciezka_xml, status_walidacji_xsd)
        VALUES (?, ?, ?, 'Dostawca sp. z o.o.', ?, ?, '2026-11-10T10:00:00Z',
                '2026-11-10T10:00:00Z', '2026-11-10T10:00:00Z', 'PLN',
                '813.01', '186.99', '1000.00', ?, 'ok')
        """,
        (f"KSEF-{numer}", numer, nip, NIP_TESTOWY, data, sciezka_xml),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def _dopasuj_do_wyciagu(conn: sqlite3.Connection, faktura_zakupu_id: int, data: str) -> None:
    conn.execute(
        """
        INSERT INTO wyciag_pozycja (
            rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku,
            typ_zrodla, hash_pozycji, faktura_zakupu_id
        ) VALUES ('PL61', ?, '-1000.00', 'zapłata faktury', 'w.mt940',
                  'mt940', ?, ?)
        """,
        (data, f"hash-{faktura_zakupu_id}", faktura_zakupu_id),
    )
    conn.commit()


def _dodaj_sprawdzenie(
    conn: sqlite3.Connection,
    *,
    nip: str,
    rachunek_znormalizowany: str,
    przypisany: int,
    data_sprawdzenia: str = "2026-12-01",
) -> None:
    conn.execute(
        """
        INSERT INTO weryfikacja_rachunku
            (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia,
             przypisany, request_id, request_datetime)
        VALUES (?, 'PL ' || ?, ?, ?, ?, 'req', '2026-12-01 09:00:00')
        """,
        (nip, rachunek_znormalizowany, rachunek_znormalizowany, data_sprawdzenia, przypisany),
    )
    conn.commit()


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {
                "kod_urzedu_skarbowego": "2213",
                "nip_pracodawcow": ["9999999999"],
            },
            "jpk": {"kwota_przychodu_2024": "1000"},
            "sciezki": {
                "baza_danych": "dane/k.db",
                "eksport": "dane/eksport",
                "biezace": "biezace",
            },
        },
    )


def test_rachunki_z_dokumentu_sa_znormalizowane_i_odporne_na_przestrzen_nazw(
    conn, tmp_path
):
    identyfikator = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek="PL " + RACHUNEK_NOWY
    )

    assert uslugi_kontrahenci.rachunki_faktury_zakupu(conn, identyfikator) == (
        RACHUNEK_NOWY,
    )


def test_rachunki_z_dokumentu_bez_pliku_sa_puste(conn, tmp_path):
    identyfikator = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=None
    )

    assert uslugi_kontrahenci.rachunki_faktury_zakupu(conn, identyfikator) == ()
    assert uslugi_kontrahenci.rachunki_faktury_zakupu(conn, 999999) == ()


def test_odmowne_sprawdzenie_wykazu_daje_karte_spoza_wykazu(conn, cfg, tmp_path):
    identyfikator = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=0
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7))
    assert len(ostrzezenia) == 1
    assert ostrzezenia[0].rodzaj == "spoza_wykazu"
    assert ostrzezenia[0].rachunek == RACHUNEK_NOWY
    assert ostrzezenia[0].faktura_zakupu_id == identyfikator

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7))
    klucze = {p.identyfikator for p in wynik.pozycje}
    assert f"kontrola:zaplata-spoza-wykazu:{identyfikator}" in klucze
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator.startswith("kontrola:zaplata-spoza-wykazu")
    )
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert "SPOZA wykazem MF" in pozycja.tytul
    assert "art. 22p ust. 1 ustawy o PIT" in pozycja.zdanie


def test_inny_rachunek_niz_poprzednia_platnosc_daje_karte(conn, cfg, tmp_path):
    """Poprzednia płatność temu samemu sprzedawcy szła na stary rachunek;
    nowa faktura wskazuje inny. Porównanie bierze dokument OSTATNIEJ
    opłaconej faktury (po dacie waluty pozycji wyciągu)."""
    poprzednia = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_STARY
    )
    _dopasuj_do_wyciagu(conn, poprzednia, "2026-10-05")
    nowa = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/2", nip="7250001018", rachunek=RACHUNEK_NOWY
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7))

    assert [(o.rodzaj, o.rachunek, o.rachunek_poprzedni) for o in ostrzezenia] == [
        ("inny_rachunek", RACHUNEK_NOWY, RACHUNEK_STARY)
    ]
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7))
    pozycja = next(
        p for p in wynik.pozycje if p.identyfikator.startswith("kontrola:zaplata-inny-rachunek")
    )
    assert pozycja.tytul.endswith("inny niż przy wcześniejszych płatnościach")
    assert RACHUNEK_STARY in pozycja.zdanie


def test_ten_sam_rachunek_i_dodatnie_sprawdzenie_nie_daja_karty(conn, cfg, tmp_path):
    poprzednia = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dopasuj_do_wyciagu(conn, poprzednia, "2026-10-05")
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=1
    )
    nowa = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/2", nip="7250001018", rachunek=RACHUNEK_NOWY
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7)) == ()
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7))
    assert not [p for p in wynik.pozycje if p.identyfikator.startswith("kontrola:zaplata-")]


def test_pozytywne_sprawdzenie_nowego_rachunku_zdejmuje_karte_inny_rachunek(conn, cfg, tmp_path):
    """Poprzednia płatność szła na RACHUNEK_STARY, nowa faktura wskazuje RACHUNEK_NOWY, który wykaz
    potwierdził (przypisany = 1). Najświeższe sprawdzenie jest dodatnie, więc porównanie z poprzednimi
    rachunkami nie tworzy karty. Przed poprawką kod porównywał dalej i zwracał jeden `inny_rachunek`."""
    poprzednia = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_STARY
    )
    _dopasuj_do_wyciagu(conn, poprzednia, "2026-10-05")
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=1
    )
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/2", nip="7250001018", rachunek=RACHUNEK_NOWY
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7)) == ()
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7))
    assert not [p for p in wynik.pozycje if p.identyfikator.startswith("kontrola:zaplata-inny-rachunek")]


def test_faktura_oplacona_nie_daje_karty_nawet_ze_zmiana_rachunku(conn, cfg, tmp_path):
    """Ostrzeżenie służy PRZED zapłatą: faktura, którą już zapłacono
    (pozycja wyciągu), nie wraca do skrzynki."""
    faktura = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dopasuj_do_wyciagu(conn, faktura, "2026-12-05")
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=0
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7)) == ()


def test_bez_sprawdzenia_i_bez_poprzedniej_platnosci_nie_ma_karty(conn, cfg, tmp_path):
    """Pierwsza faktura nowego sprzedawcy bez żadnego sprawdzenia: program
    niczego nie wie, więc niczego nie twierdzi. Ekrany zakupów mają swoją
    kartę progu 15 000 zł dla braku POTWIERDZENIA."""
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7)) == ()


def test_granica_okna_to_dwanascie_miesiecy_kalendarzowo():
    """Okno liczy 12 pełnych miesięcy kalendarzowo, nie 12 razy 31 dni (to dawało
    372 dni, czyli ponad rok). Dzień obcinany do długości miesiąca docelowego."""
    od = uslugi_kontrahenci._od_miesiecy_wstecz
    assert od(date(2026, 12, 7), 12) == date(2025, 12, 7)
    assert od(date(2026, 1, 15), 12) == date(2025, 1, 15)
    assert od(date(2028, 2, 29), 12) == date(2027, 2, 28)
    assert od(date(2028, 2, 29), 24) == date(2026, 2, 28)
    assert od(date(2026, 3, 31), 1) == date(2026, 2, 28)


def test_starsza_niz_dwanascie_miesiecy_nie_daje_karty(conn, cfg, tmp_path):
    """Skrzynka nie skanuje całej historii nieopłaconych
    faktur. Zakres to faktury z ostatnich 12 miesięcy od dzisiaj."""
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/STARA", nip="7250001018", rachunek=RACHUNEK_NOWY,
        data="2024-01-10",
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=0
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(
        conn, date(2026, 12, 7)
    ) == ()


def test_faktura_pominieta_nie_daje_karty(conn, cfg, tmp_path):
    """Pominięcie wyłącza fakturę z listy nieopłaconych, tak jak w prognozie
    gotówki: nie ma jej ani w prognozie, ani w ostrzeżeniach."""
    faktura = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=0
    )
    conn.execute(
        "INSERT INTO pominiecie_faktury_zakupu (faktura_zakupu_id, powod) "
        "VALUES (?, 'zapłacona gotówką')",
        (faktura,),
    )
    conn.commit()

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(
        conn, date(2026, 12, 7)
    ) == ()


def test_rachunek_nalezacy_do_zestawu_poprzednich_nie_daje_karty(conn, cfg, tmp_path):
    """Porównanie idzie z zestawem WSZYSTKICH rachunków
    dokumentu ostatniej opłaconej faktury (dostawca ze zwykłym i VAT). Rachunek
    z tego zestawu, nawet drugi w kolejności, nie daje karty."""
    poprzednia = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_STARY,
        dodatkowe=(RACHUNEK_NOWY,),
    )
    _dopasuj_do_wyciagu(conn, poprzednia, "2026-10-05")
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/2", nip="7250001018", rachunek=RACHUNEK_NOWY
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(
        conn, date(2026, 12, 7)
    ) == ()


def test_rachunek_spoza_zestawu_poprzednich_daje_karte(conn, cfg, tmp_path):
    """Rachunek spoza zestawu ostatniej płatności daje kartę, a kolumna
    `rachunek_poprzedni` niesie wszystkie rachunki poprzedniej faktury."""
    poprzednia = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_STARY,
        dodatkowe=(RACHUNEK_NOWY,),
    )
    _dopasuj_do_wyciagu(conn, poprzednia, "2026-10-05")
    nowa = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/2", nip="7250001018",
        rachunek="PL 02 1020 1026 0000 0000 0000 0000",
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(
        conn, date(2026, 12, 7)
    )

    assert [o.rodzaj for o in ostrzezenia] == ["inny_rachunek"]
    assert ostrzezenia[0].faktura_zakupu_id == nowa
    assert RACHUNEK_STARY in ostrzezenia[0].rachunek_poprzedni
    assert RACHUNEK_NOWY in ostrzezenia[0].rachunek_poprzedni


def test_granica_okna_wlacznie_z_dniem_granicznym(conn, cfg, tmp_path):
    """Okno obejmuje dzień graniczny, a dzień wcześniej już nie: granicą jest
    dokładnie dwanaście miesięcy wstecz od dzisiaj. Karta jest przy fakturze z tego
    dnia, a przy fakturze z dnia wcześniej jej nie ma."""
    graniczna = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/GRANICA", nip="7250001018", rachunek=RACHUNEK_NOWY,
        data="2025-12-07",
    )
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/PRZED", nip="7250001018", rachunek=RACHUNEK_NOWY,
        data="2025-12-06",
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=0
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(
        conn, date(2026, 12, 7)
    )

    assert [o.faktura_zakupu_id for o in ostrzezenia] == [graniczna]


def test_okno_z_dnia_przestepnego_obcina_do_konca_lutego(conn, cfg, tmp_path):
    """Dzień obcinany do długości miesiąca docelowego: w roku przestępnym granica
    okna wypada na ostatnim dniu lutego roku poprzedzającego, włącznie. Dzień
    wcześniej karty już nie ma."""
    graniczna = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/GRANICA", nip="7250001018", rachunek=RACHUNEK_NOWY,
        data="2027-02-28",
    )
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/PRZED", nip="7250001018", rachunek=RACHUNEK_NOWY,
        data="2027-02-27",
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY, przypisany=0
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(
        conn, date(2028, 2, 29)
    )

    assert [o.faktura_zakupu_id for o in ostrzezenia] == [graniczna]


def test_xml_z_encja_zewnetrzna_nie_jest_rozwijany(conn, cfg, tmp_path):
    """Dokument dostawcy czytany bezpiecznym parserem.
    Encja zewnętrzna nie może wstrzyknąć treści do odczytanego rachunku."""
    # Encja wskazuje na plik z cyframi rachunku. Domyślny parser lxml od 5.0 też nie czyta
    # encji zewnętrznych, więc ten przypadek sam nie odróżnia parsera od domyślnego; pilnuje
    # tego test encji wewnętrznej na końcu pliku.
    ext = tmp_path / "encja.txt"
    ext.write_text("61109010140000071219812874", encoding="utf-8")
    plik = tmp_path / "ZLO.xml"
    plik.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<!DOCTYPE Fa [<!ENTITY ext SYSTEM "{ext.as_uri()}">]>\n'
        '<Fa xmlns="http://crd.gov.pl/wzor/2023/06/29/12648/">'
        "<Platnosc><RachunekBankowy><NrRB>&ext;</NrRB></RachunekBankowy></Platnosc>"
        "</Fa>\n",
        encoding="utf-8",
    )
    identyfikator = int(
        conn.execute(
            """
            INSERT INTO faktura_zakupu
                (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
                 nabywca_nip, data_wystawienia, data_przyjecia_ksef,
                 data_nadania_numeru, data_trwalego_zapisu, waluta,
                 netto, vat, brutto, sciezka_xml, status_walidacji_xsd)
            VALUES ('KSEF-ZLO', 'FZ/ZLO', '7250001018', 'Dostawca sp. z o.o.', ?,
                    '2026-11-10', '2026-11-10T10:00:00Z', '2026-11-10T10:00:00Z',
                    '2026-11-10T10:00:00Z', 'PLN', '813.01', '186.99', '1000.00', ?, 'ok')
            """,
            (NIP_TESTOWY, str(plik)),
        ).lastrowid
        or 0
    )
    conn.commit()

    # Parser nie rozwija encji zewnętrznej: rachunek nie może zawierać
    # treści pliku. Cyfry z `&ext;` są pustym wynikiem, nie wartością.
    rachunki = uslugi_kontrahenci.rachunki_faktury_zakupu(conn, identyfikator)
    assert rachunki == ()


def test_xml_z_encja_wewnetrzna_nie_jest_rozwijany(conn, tmp_path):
    """Encja wewnętrzna zadeklarowana w DOCTYPE to przypadek, w którym domyślny parser lxml
    (`resolve_entities='internal'`) rozwija treść i zwraca rachunek. Bezpieczny parser zostawia
    węzeł pusty, więc wynik to (). Bez tego testu usunięcie argumentów parsera przechodzi
    poprzedni test, bo encja zewnętrzna nie jest czytana także przez domyślny parser."""
    kontrola = tmp_path / "WPROST.xml"
    kontrola.write_text(_SZABLON_XML.format(rachunek=RACHUNEK_NOWY), encoding="utf-8")
    plik = tmp_path / "WEWNETRZNA.xml"
    plik.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<!DOCTYPE Fa [<!ENTITY nr "{RACHUNEK_NOWY}">]>\n'
        '<Fa xmlns="http://crd.gov.pl/wzor/2023/06/29/12648/">'
        "<Platnosc><RachunekBankowy><NrRB>&nr;</NrRB></RachunekBankowy></Platnosc>"
        "</Fa>\n",
        encoding="utf-8",
    )
    identyfikator = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/WEW", nip="7250001018", rachunek=None
    )

    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(kontrola), identyfikator))
    conn.commit()
    # Kontrola dodatnia: ten sam rachunek zapisany wprost w NrRB czyta się, więc dokument jest wczytywany.
    assert uslugi_kontrahenci.rachunki_faktury_zakupu(conn, identyfikator) == (RACHUNEK_NOWY,)

    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(plik), identyfikator))
    conn.commit()
    assert uslugi_kontrahenci.rachunki_faktury_zakupu(conn, identyfikator) == ()


def test_najswiezsze_sprawdzenie_to_odmowa_z_pozniejsza_data_nawet_gdy_wstawiona_pierwsza(
    conn, tmp_path
):
    """Dwa sprawdzenia tego samego rachunku: 1.12.2026 odmowne, 1.11.2026 dodatnie. Odmowne wstawione
    pierwsze, więc sortowanie po id malejąco wskazałoby dodatnie. Najświeższe jest odmowne: karta."""
    faktura = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY,
        przypisany=0, data_sprawdzenia="2026-12-01",
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY,
        przypisany=1, data_sprawdzenia="2026-11-01",
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7))

    assert [(o.rodzaj, o.faktura_zakupu_id) for o in ostrzezenia] == [("spoza_wykazu", faktura)]


def test_najswiezsze_sprawdzenie_dodatnie_nie_daje_karty_nawet_gdy_odmowa_starsza(
    conn, tmp_path
):
    """Odmiana: 1.11.2026 odmowne, 1.12.2026 dodatnie. Najświeższe jest dodatnie, więc karty nie ma.
    Sortowanie rosnąco po dacie (albo po id malejąco, gdy wstawiono odmowną pierwszą) dałoby kartę."""
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY,
        przypisany=0, data_sprawdzenia="2026-11-01",
    )
    _dodaj_sprawdzenie(
        conn, nip="7250001018", rachunek_znormalizowany=RACHUNEK_NOWY,
        przypisany=1, data_sprawdzenia="2026-12-01",
    )

    assert uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7)) == ()


def test_znane_rachunki_to_rachunki_wszystkich_oplaconych_faktur_bez_wzgledu_na_date(
    conn, tmp_path
):
    """Dwie opłacone faktury tego sprzedawcy: STARY (5.11.2026) i INNY (5.10.2026), wyciąg bez rachunku
    kontrahenta, więc rachunki idą z dokumentów. Znane są oba, nie tylko z ostatniej płatności: nowa faktura
    na rachunek NOWY dostaje ostrzeżenie z oboma, a faktura na INNY, na który już płacono, nie dostaje go."""
    pozniejsza = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/1", nip="7250001018", rachunek=RACHUNEK_STARY
    )
    _dopasuj_do_wyciagu(conn, pozniejsza, "2026-11-05")
    wczesniejsza = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/2", nip="7250001018", rachunek=RACHUNEK_INNY
    )
    _dopasuj_do_wyciagu(conn, wczesniejsza, "2026-10-05")
    nowa = _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/3", nip="7250001018", rachunek=RACHUNEK_NOWY
    )
    _dodaj_fakture_zakupu(
        conn, tmp_path, numer="FZ/4", nip="7250001018", rachunek=RACHUNEK_INNY
    )

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7))

    assert [(o.rodzaj, o.faktura_zakupu_id, o.rachunek_poprzedni) for o in ostrzezenia] == [
        ("inny_rachunek", nowa, f"{RACHUNEK_INNY}, {RACHUNEK_STARY}")
    ]


def _faktura_z_brakujacym_xml(conn: sqlite3.Connection, tmp_path: Path, *, numer: str) -> int:
    """Faktura zakupu, której ścieżka XML jest ustawiona, a pliku nie ma."""
    kursor = conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa,
             nabywca_nip, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, waluta,
             netto, vat, brutto, sciezka_xml, status_walidacji_xsd)
        VALUES (?, ?, '7250001018', 'Dostawca sp. z o.o.', ?, '2026-11-10',
                '2026-11-10T10:00:00Z', '2026-11-10T10:00:00Z',
                '2026-11-10T10:00:00Z', 'PLN', '813.01', '186.99', '1000.00', ?, 'ok')
        """,
        (f"KSEF-{numer}", numer, NIP_TESTOWY, str(tmp_path / f"{numer.replace('/', '_')}-brak.xml")),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def test_brak_pliku_xml_zakupu_odmawia_kodem_zamiast_pustego_rachunku(conn, tmp_path):
    """Ścieżka XML jest ustawiona, pliku nie ma. Pusta krotka wyglądałaby jak faktura bez rachunku w dokumencie,
    więc usługa rzuca `NieprawidloweDaneError` z kodem `zakup.brak_xml`. Dziś zwraca `()`, więc asercja
    `pytest.raises` pada."""
    identyfikator = _faktura_z_brakujacym_xml(conn, tmp_path, numer="FZ/BRAK-1")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kontrahenci.rachunki_faktury_zakupu(conn, identyfikator)

    assert blad.value.kod == "zakup.brak_xml"


def test_brak_pliku_xml_daje_karte_w_skrzynce_a_na_kopii_wpis_w_bledach(conn, cfg, tmp_path):
    """Nieopłacona faktura z brakującym XML, skrzynka liczona na 7.12.2026. Zwykła skrzynka: jedna karta
    `kontrola:zaplata-brak-xml` i jedno ostrzeżenie rodzaju `brak_xml`. Skrzynka z kopii (`certyfikat_sprawdzony=False`):
    zero takich kart i jeden wpis ('Zapłaty zakupów', powód) w `bledy_zrodel`, bo na kopii nie ma XML faktur zakupu.
    Dziś obie skrzynki nie mają ani karty, ani wpisu, więc asercje padają."""
    identyfikator = _faktura_z_brakujacym_xml(conn, tmp_path, numer="FZ/BRAK-2")

    ostrzezenia = uslugi_kontrahenci.ostrzezenia_przed_zaplata_zakupow(conn, date(2026, 12, 7))
    assert [(o.rodzaj, o.faktura_zakupu_id) for o in ostrzezenia] == [("brak_xml", identyfikator)]

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7))
    karty = [p for p in wynik.pozycje if p.identyfikator.startswith("kontrola:zaplata-brak-xml")]
    assert [p.identyfikator for p in karty] == [f"kontrola:zaplata-brak-xml:{identyfikator}"]
    assert karty[0].kategoria == "Do decyzji"

    kopia = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 7), certyfikat_sprawdzony=False)
    assert not [p for p in kopia.pozycje if p.identyfikator.startswith("kontrola:zaplata-brak-xml")]
    assert len([powod for zrodlo, powod in kopia.bledy_zrodel if zrodlo == "Zapłaty zakupów"]) == 1

