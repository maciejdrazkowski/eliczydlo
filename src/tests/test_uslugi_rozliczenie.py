"""Testy `uslugi.rozliczenie` — stan procesu miesięcznego i dwie bramy.

Najważniejszy test tego pliku to `test_nieuzgodniony_bank_nie_blokuje_
zamkniecia`. Ekran Kontrola maluje nieuzgodnioną pozycję wyciągu na
„Wysoki", a `zamknij_miesiac` nie pyta o nierozliczony bank. Łatwo
z tych dwóch faktów wyprowadzić
regułę „każda nieuzgodniona wpłata blokuje zamknięcie" — i zablokować
księgę na prywatnym przelewie, który nigdy nie będzie miał faktury.
Ten test pilnuje rozstrzygnięcia: priorytet jest wysoki (patrz na to
najpierw), blokady nie ma (wyciąg nie jest dowodem księgowym)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.bledy import NieprawidloweDaneError, RozliczenieError
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import rozliczenie
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy as _dodaj_fakture_sprzedazy_vat

OKRES = "2026-08"

#: Prywatna, ale testowana wprost — to jest reguła „brak daty = może
#: należeć do tego miesiąca", a nie szczegół implementacji.
_nalezy_do_okresu_publiczne = rozliczenie._nalezy_do_okresu

@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

def _cfg(data_rozpoczecia: date = date(2026, 1, 1)) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=Path("."),
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Test", "nip": "1111111111", "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": data_rozpoczecia},
            "podatki": {},
            "jpk": {},
        },
    )

def _krok(stan: rozliczenie.StanRozliczenia, numer: int) -> rozliczenie.StanKroku:
    return stan.kroki[numer - 1]

def _dodaj_pozycje_wyciagu(conn: sqlite3.Connection, *, data: str, opis: str) -> None:
    """Pozycja wyciągu bez powiązania z fakturą — obie FK `NULL`."""
    conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
             hash_pozycji)
        VALUES ('PL00', ?, '-123.45', ?, 'test.csv', 'csv', ?)
        """,
        (data, opis, f"hash-{data}-{opis}"),
    )
    conn.commit()

def _dodaj_fakture_sprzedazy(
    conn: sqlite3.Connection, *, numer: str, data_wystawienia: str, status: str = "wyslana"
) -> int:
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             netto, vat, brutto, status)
        VALUES (?, ?, ?, ?, '2222222222', 'Nabywca', '100.00', '23.00', '123.00', ?)
        """,
        (numer, int(data_wystawienia[:4]), int(numer.rsplit("/", 1)[1]), data_wystawienia, status),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)

def _dodaj_fakture_zakupu(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data_wystawienia: str,
    status_xsd: str = "ok",
    status_ksiegowania: str = "niezaksiegowana",
    sprzedawca_nip: str | None = None,
    sprzedawca_nazwa: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO faktura_zakupu
            (nr_ksef, numer_faktury, data_wystawienia, data_przyjecia_ksef,
             data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta,
             sciezka_xml, status_walidacji_xsd, status_ksiegowania,
             sprzedawca_nip, sprzedawca_nazwa)
        VALUES (?, ?, ?, ?, ?, ?, 100.0, 23.0, 123.0, 'PLN', 'x.xml', ?, ?, ?, ?)
        """,
        (
            f"KSEF-{numer}",
            numer,
            data_wystawienia,
            data_wystawienia,
            data_wystawienia,
            data_wystawienia,
            status_xsd,
            status_ksiegowania,
            sprzedawca_nip,
            sprzedawca_nazwa,
        ),
    )
    conn.commit()

def zaksiegowana_faktura_zakupu(
    conn: sqlite3.Connection, *, nr_ksef: str, data: str, netto: str = "1000.00", vat: str = "230.00"
) -> int:
    """Faktura zakupu z PRAWDZIWYM wpisem KPiR (`kpir_model.zaksieguj_fakture_zakupu`), nie samym powiązaniem.

    Dokument wskazujący taką fakturę jest zapisem w księgach, więc dwa takie dokumenty to podwójny koszt.
    `data` ma zapis RRRR-MM-DD, a miesiąc wpisu jest z niej. Zaksięgowanie wymaga remanentu początkowego roku
    (pozycja nr 1 KPiR), więc scena zapisuje zerowy, gdy go jeszcze nie ma."""
    from decimal import Decimal

    from eliczydlo.core import db
    from eliczydlo.kpir import model as kpir_model

    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/1', '1112223344', 'Dostawca', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', 'x.xml', 'ok')
        """,
        (nr_ksef, data, data, data, data, netto, vat, str(Decimal(netto) + Decimal(vat))),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    rok = int(data[:4])
    if not kpir_model.czy_remanent_istnieje(conn, rok, "poczatkowy"):
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac=data[:7], kolumna_kosztu="15")
    return faktura_id


_MIGRACJA_0488 = Path(eliczydlo.__file__).resolve().parent / "core" / "migrations" / "0488_rodzaj_faktury_zakupu_z_ksef.sql"


def _korekta_zaksiegowana_jak_zwykly_zakup(
    conn: sqlite3.Connection, *, nr_ksef: str, numer: str, data: str, netto: str, vat: str
) -> int:
    """Korekta z KSeF zaksięgowana w KPiR, zanim migracja 0488 zamieniła rodzaj `Kor` na `KOR`. KPiR bierze ją
    jak zwykły zakup, więc wpis idzie w miesiąc otrzymania z kwotą ujemną."""
    from decimal import Decimal

    from eliczydlo.kpir import model as kpir_model

    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, sciezka_xml, rodzaj_faktury, status_walidacji_xsd, zrodlo
        ) VALUES (?, ?, '1112223344', 'Dostawca', '1122003017', ?, ?, ?, ?, ?, ?, ?, 'PLN', 'x.xml', 'Kor', 'ok', 'ksef')
        """,
        (nr_ksef, numer, data, data, data, data, netto, vat, str(Decimal(netto) + Decimal(vat))),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    rok = int(data[:4])
    if not kpir_model.czy_remanent_istnieje(conn, rok, "poczatkowy"):
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac=data[:7], kolumna_kosztu="15")
    return faktura_id


def test_korekta_zakupu_zaksiegowana_jak_zwykly_zakup_daje_problem_w_swoim_miesiacu(conn):
    """Korekta -1000,00 zł netto (VAT -230,00 zł) z 1.12.2026, zaksięgowana w 2026-12 pod rodzajem `Kor` z KSeF.
    Migracja 0488 nadaje rodzaj KOR i zapisuje ślad. Problem `zakup_korekta_zly_rodzaj` pokazuje się w 2026-12 bez
    blokad zamknięcia i wysyłki, a w 2026-10 go nie ma. Liczby policzone ręcznie: koszt -1000,00, VAT -230,00."""
    _korekta_zaksiegowana_jak_zwykly_zakup(
        conn, nr_ksef="KSEF-KOR-2026-12", numer="FK/2026/12", data="2026-12-01", netto="-1000.00", vat="-230.00"
    )
    conn.executescript(_MIGRACJA_0488.read_text(encoding="utf-8"))

    problemy = rozliczenie._problemy_rodzaju_ksef(conn, "2026-12")

    assert [(p.kod, p.numer_dokumentu, p.blokuje_zamkniecie, p.blokuje_wysylke, p.obchodzalna) for p in problemy] == [
        ("zakup_korekta_zly_rodzaj", "FK/2026/12", False, False, False)
    ]
    assert rozliczenie._problemy_rodzaju_ksef(conn, "2026-10") == []


def _dwa_zaksiegowane_dokumenty(
    conn: sqlite3.Connection, *, data: str | None
) -> tuple[int, int]:
    """Dwa dowody o jednym numerze od jednego kontrahenta, OBA już
    zaksięgowane: każdy wskazuje fakturę z prawdziwym wpisem KPiR.

    Zaksięgowanie jest konieczne: dokument leżący bez wpisu jest osobną,
    nieobchodzalną blokadą (`dokument_niezaksiegowany`) i przykryłby
    miekki sygnał duplikatu, o który w tych testach chodzi."""
    identyfikatory: list[int] = []
    for i in (1, 2):
        faktura_id = zaksiegowana_faktura_zakupu(
            conn, nr_ksef=f"9999999999-2026050{i}-ABCDEF123456-D{i}", data=data or "2026-05-15"
        )
        kursor = conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, hash_sha256, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'FZ/2026/0500', '3333333333', ?, ?, ?,
                    'recznie', 'faktura_zakupu', ?)
            """,
            (data, f"hash-dup-{i}", f"dup{i}.pdf", faktura_id),
        )
        identyfikatory.append(int(kursor.lastrowid or 0))
    conn.commit()
    return identyfikatory[0], identyfikatory[1]

def _otwarta_proba_ksef(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Próba wysyłki bez `zakonczono_ts` — program nie wie, czy faktura
    doszła do KSeF."""
    conn.execute(
        "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')",
        (faktura_id,),
    )
    conn.commit()

# --------------------------------------------------------------------
# Kształt stanu
# --------------------------------------------------------------------

def test_pusty_miesiac_ma_siedem_krokow_i_wolno_go_zamknac(conn):
    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert [k.nazwa for k in stan.kroki] == list(rozliczenie.NAZWY_KROKOW)
    assert [k.numer for k in stan.kroki] == [1, 2, 3, 4, 5, 6, 7]
    assert stan.problemy == ()
    assert stan.mozna_zamknac is True
    assert stan.powod_odmowy_zamkniecia == ""
    assert stan.zamkniety is False
    assert stan.poza_zakresem_ksiegi is False

def test_sprawdzenie_duplikatow_okresu_juz_istnieje(conn):
    """Wcześniej krok 3 meldował „Nieznane", bo sprawdzenia duplikatów
    okresu program NIE MIAŁ — pokazanie „Zakończone" byłoby zapewnieniem,
    że kontrola przeszła, a ona się nie odbyła.

    Dziś sprawdzenie istnieje (`uslugi.dokumenty.mozliwe_duplikaty_okresu`,
    przyjechało ze scaloną bramką zamknięcia), więc lista niewykonalnych
    sprawdzeń jest pusta, a krok mówi prawdę bez zastrzeżeń. Pole
    `niedostepne_sprawdzenia` ZOSTAJE — kolejna luka musi mieć gdzie się
    zgłosić."""
    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert stan.niedostepne_sprawdzenia == ()
    assert _krok(stan, 3).status == "Zakończone"
    assert stan.mozna_zamknac is True

def test_duplikat_dokumentow_okresu_blokuje_zamkniecie_obchodzalnie(conn):
    """Dwa zaksięgowane dowody o jednym numerze od jednego kontrahenta to
    kandydat na zdarzenie policzone dwa razy. Blokuje zamknięcie (po
    pieczęci nie da się tego wycofać inaczej niż stornem), NIE blokuje
    wysyłki i jest OBCHODZALNY — program nie ma gdzie zapisać
    „obejrzałem, w porządku", więc bez furtki miesiąc byłby nie do
    zamknięcia na zawsze."""
    pierwszy, drugi = _dwa_zaksiegowane_dokumenty(conn, data="2026-08-15")

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    (problem,) = _krok(stan, 1).problemy
    assert problem.kod == "duplikat_dokumentu"
    assert problem.blokuje_zamkniecie is True
    assert problem.blokuje_wysylke is False
    assert problem.obchodzalna is True
    assert str(pierwszy) in problem.opis and str(drugi) in problem.opis
    assert stan.mozna_zamknac is False

    rozliczenie.waliduj_gotowosc_wysylki(_cfg(), conn, OKRES)  # cicho

def test_powiazane_wersje_nie_sa_duplikatem_okresu(conn):
    """Korekta o tym samym numerze to jeden łańcuch, nie dwa dowody tego
    samego zdarzenia. Bez tego wykluczenia KAŻDA korekta blokowałaby
    zamknięcie miesiąca — i to jest ta jedna rzecz, której przeprowadzka
    zapytania do `uslugi.dokumenty` nie miała prawa zgubić."""
    pierwszy, drugi = _dwa_zaksiegowane_dokumenty(conn, data="2026-08-15")
    assert rozliczenie.stan_miesiaca(_cfg(), conn, OKRES).problemy != ()

    conn.execute(
        "UPDATE dokument SET poprzednia_wersja_id = ? WHERE id = ?", (pierwszy, drugi)
    )
    conn.commit()

    assert rozliczenie.stan_miesiaca(_cfg(), conn, OKRES).problemy == ()

def test_braki_konfiguracji_to_nie_problemy_procesu(conn):
    """`DanePulpitu.blokady` brzmi jak blokady procesu i nie jest nimi —
    pułapka nazewnicza. Nieuzupełnione pola
    `config.toml` idą do `braki_konfiguracji` (stan 9 ekranów), nigdy do
    `problemy` (stan 7, blokada regulaminowa)."""
    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert len(stan.braki_konfiguracji) == 5
    assert stan.problemy == ()
    assert stan.mozna_zamknac is True

def test_miesiac_przed_rozpoczeciem_dzialalnosci(conn):
    stan = rozliczenie.stan_miesiaca(_cfg(date(2026, 7, 14)), conn, "2026-05")

    assert stan.poza_zakresem_ksiegi is True
    assert stan.mozna_zamknac is False
    assert "poza zakresem" in stan.powod_odmowy_zamkniecia

def test_miesiac_juz_zamkniety(conn):
    kpir_zamkniecie.zamknij_miesiac(conn, OKRES)

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert stan.zamkniety is True
    assert _krok(stan, 7).status == "Zakończone"
    assert stan.mozna_zamknac is False
    assert "już zamknięty" in stan.powod_odmowy_zamkniecia

def test_walidator_nie_dubluje_wyjatku_o_miesiacu_juz_zamknietym(conn):
    """Odmowa zamkniętego miesiąca (`kpir.miesiac_juz_zamkniety`) ma swoje miejsce w `kpir.zamkniecie`.
    Drugi wyjątek o tym samym stanie dałby dwa różne komunikaty na jedną
    sytuację, zależnie od tego, która warstwa zdążyła pierwsza."""
    kpir_zamkniecie.zamknij_miesiac(conn, OKRES)

    rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)  # cicho

# --------------------------------------------------------------------
# Krok 1 — dokumenty
# --------------------------------------------------------------------

def test_dokument_bez_ksiegowania_blokuje_zamkniecie_i_wysylke(conn, tmp_path):
    plik = tmp_path / "fz.xml"
    plik.write_bytes(b"<Faktura/>")
    uslugi_dokumenty.zarejestruj_plik(
        conn,
        plik,
        rodzaj="faktura_zakupu",
        kontekst=kontekst_testowy(),
        numer_dokumentu="FZ/2026/0872",
        data_dokumentu="2026-08-14",
    )

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert _krok(stan, 1).status == "Wymaga uwagi"
    (problem,) = _krok(stan, 1).problemy
    assert problem.numer_dokumentu == "FZ/2026/0872"
    assert problem.blokuje_zamkniecie is True
    assert problem.blokuje_wysylke is True
    assert stan.mozna_zamknac is False

    with pytest.raises(rozliczenie.RozliczenieError) as blad:
        rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)
    assert "FZ/2026/0872" in str(blad.value)
    assert f"Nie można zamknąć miesiąca {OKRES}" in str(blad.value)

    with pytest.raises(rozliczenie.RozliczenieError):
        rozliczenie.waliduj_gotowosc_wysylki(_cfg(), conn, OKRES)

def test_dokument_z_innego_miesiaca_nie_wchodzi_do_stanu(conn, tmp_path):
    plik = tmp_path / "fz-lipiec.xml"
    plik.write_bytes(b"<Faktura>lipiec</Faktura>")
    uslugi_dokumenty.zarejestruj_plik(
        conn,
        plik,
        rodzaj="faktura_zakupu",
        kontekst=kontekst_testowy(),
        numer_dokumentu="FZ/2026/0700",
        data_dokumentu="2026-07-14",
    )

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert _krok(stan, 1).problemy == ()
    assert rozliczenie.stan_miesiaca(_cfg(), conn, "2026-07").kroki[0].problemy != ()

def test_faktura_zakupu_z_ksef_niezaksiegowana_blokuje(conn):
    _dodaj_fakture_zakupu(conn, numer="FZ/2026/0811", data_wystawienia="2026-08-03")

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    (problem,) = _krok(stan, 1).problemy
    assert problem.numer_dokumentu == "FZ/2026/0811"
    assert problem.blokuje_zamkniecie is True

def test_faktura_zakupu_niezaksiegowana_identyfikuje_fakture_w_opisie(conn):
    """Sam komunikat „niezaksięgowana" nie mówi, KTÓRĄ fakturę zaksięgować
    — właściciel z listą dziesięciu takich blokad nie ma jak ich odróżnić
    bez otwierania ekranu Faktury zakupu. `opis` ma nieść numer faktury,
    sprzedawcę z NIP-em, kwotę brutto i datę wystawienia.

    W JEDNEJ LINII. Cztery ekrany wkładają `opis` wprost do
    `QTableWidgetItem`, a ten pokazuje wyłącznie pierwszą linię: gotowe
    polecenie CLI dopisane pod spodem nie docierało do nikogo, kto patrzy
    na ekran, a wcięcie ośmiu spacji robiło w komórce dziurę. Polecenie
    mieszka w `rozwiazanie` (`QLabel`, `wysylki_miesiaca.py:585`) — tak
    samo jak przy `zakup_pominiety`, czyli zgodnie z konwencją tego
    modułu. Kosztem jest to, że `rozliczenie status` (wypisuje sam
    `opis`) polecenia już nie pokazuje; `etykieta_akcji`/`cel_nawigacji`
    prowadzą wtedy do ekranu Faktury zakupu."""
    _dodaj_fakture_zakupu(
        conn,
        numer="FZ/2026/0900",
        data_wystawienia="2026-08-07",
        sprzedawca_nip="4444444444",
        sprzedawca_nazwa="Dostawca Testowy sp. z o.o.",
    )

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    (problem,) = _krok(stan, 1).problemy
    assert "FZ/2026/0900" in problem.opis
    assert "4444444444" in problem.opis
    assert "Dostawca Testowy sp. z o.o." in problem.opis
    assert "123,00" in problem.opis
    assert "2026-08-07" in problem.opis
    assert "\n" not in problem.opis
    assert (
        "python -m eliczydlo kpir zaksieguj zakup --faktura-id 1 --miesiac 2026-08"
        in problem.rozwiazanie
    )
    assert "--faktura-id" in problem.rozwiazanie
    assert problem.blokuje_zamkniecie is True

def test_faktura_zakupu_niezaksiegowana_bez_sprzedawcy_pokazuje_brak(conn):
    """Faktura bez `sprzedawca_nip`/`sprzedawca_nazwa` w bazie (pola
    nullowalne, migracja 0002) nie ma dostać komunikatu z pustym miejscem
    ani wyjątkiem — `(brak)` jest uczciwe, `None` wypisane wprost nie."""
    _dodaj_fakture_zakupu(conn, numer="FZ/2026/0901", data_wystawienia="2026-08-08")

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    (problem,) = _krok(stan, 1).problemy
    assert "(brak)" in problem.opis
    assert "None" not in problem.opis

def test_faktura_zakupu_w_kwarantannie_xsd_nie_blokuje(conn):
    """Faktura, która nie przeszła XSD, NIE weszła do księgi — księga
    jest o nią spójna. Blokowanie zamknięcia zmuszałoby do zaksięgowania
    dowodu wadliwego albo do wiecznie otwartego miesiąca."""
    _dodaj_fakture_zakupu(
        conn, numer="FZ/2026/0829", data_wystawienia="2026-08-05", status_xsd="blad"
    )

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert _krok(stan, 1).problemy == ()
    (problem,) = _krok(stan, 3).problemy
    assert problem.priorytet == "Średni"
    assert problem.blokuje_zamkniecie is False
    assert stan.mozna_zamknac is True

# --------------------------------------------------------------------
# Krok 2 — bank. Rozstrzygnięcie priorytet vs blokada.
# --------------------------------------------------------------------

def test_nieuzgodniony_bank_nie_blokuje_zamkniecia(conn):
    _dodaj_pozycje_wyciagu(conn, data="2026-08-11", opis="Przelew bez faktury")

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    (problem,) = _krok(stan, 2).problemy
    assert _krok(stan, 2).status == "Wymaga uwagi"
    assert problem.priorytet == "Wysoki", "ekran Kontrola maluje ten wiersz na Wysoki"
    assert problem.blokuje_zamkniecie is False, (
        "wyciąg bankowy nie jest dowodem księgowym — nieuzgodniona wpłata nie "
        "czyni księgi niekompletną"
    )
    assert problem.blokuje_wysylke is False
    assert problem.cel_nawigacji == "Bank"
    assert stan.mozna_zamknac is True

    rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)
    rozliczenie.waliduj_gotowosc_wysylki(_cfg(), conn, OKRES)

def test_pozycja_wyciagu_z_innego_miesiaca_nie_wchodzi(conn):
    _dodaj_pozycje_wyciagu(conn, data="2026-07-11", opis="Lipcowy przelew")

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert _krok(stan, 2).problemy == ()

# --------------------------------------------------------------------
# Krok 3 — kontrola
# --------------------------------------------------------------------

def test_faktura_sprzedazy_bez_wpisu_kpir_blokuje(conn):
    _dodaj_fakture_sprzedazy(conn, numer="FV/2026/7", data_wystawienia="2026-08-20")

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    (problem,) = _krok(stan, 3).problemy
    assert _krok(stan, 3).status == "Wymaga uwagi"
    assert problem.numer_dokumentu == "FV/2026/7"
    assert "wpisu w KPiR" in problem.opis
    assert problem.blokuje_zamkniecie is True
    assert problem.blokuje_wysylke is True

def test_faktura_robocza_nie_jest_problemem(conn):
    """Szkic bez wysyłki to inny tryb awarii (`ksef proby`), nie brak w
    księdze — `uslugi.faktury.niezaksiegowane` celowo go pomija."""
    _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/8", data_wystawienia="2026-08-21", status="robocza"
    )

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert _krok(stan, 3).problemy == ()

# --------------------------------------------------------------------
# Krok 5 — wysyłki
# --------------------------------------------------------------------

def test_otwarta_proba_ksef_blokuje_zamkniecie_i_wysylke_jpk(conn):
    """Nie wiadomo, czy faktura jest w KSeF. Zapieczętowanie miesiąca utrwaliłoby tę niewiedzę,
    a JPK poszedłby do urzędu bez tej sprzedaży, bo faktura robocza nie ma wiersza w rejestrze VAT."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/9", data_wystawienia="2026-08-22"
    )
    _otwarta_proba_ksef(conn, faktura_id)

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    (problem,) = _krok(stan, 5).problemy
    assert problem.blokuje_zamkniecie is True
    assert problem.blokuje_wysylke is True
    assert problem.krok == 5
    with pytest.raises(RozliczenieError):
        rozliczenie.waliduj_gotowosc_wysylki(_cfg(), conn, OKRES)


def test_otwarta_proba_ksef_blokuje_miesiac_sprzedazy(conn):
    # Usługa z sierpnia, faktura z września: obowiązek VAT jest w sierpniu.
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/9", data_wystawienia="2026-09-03")
    conn.execute("UPDATE faktura_sprzedazy SET data_sprzedazy = '2026-08-31' WHERE id = ?", (faktura_id,))
    _otwarta_proba_ksef(conn, faktura_id)

    (problem,) = _krok(rozliczenie.stan_miesiaca(_cfg(), conn, OKRES), 5).problemy
    assert problem.kod == "ksef_otwarta_proba"

def test_otwarta_proba_przy_fakturze_bez_daty_blokuje_kazdy_miesiac(conn):
    """Usterka znaleziona przy scalaniu z bramką
    `uslugi.kpir.blokady_zamkniecia_miesiaca` (zgłosił worker
    `zamkniecie-blokady`).

    `faktura_sprzedazy.data_wystawienia` jest NULLowalna (migracja 0004).
    Poprzednie `str(proba["data_wystawienia"])[:7] != okres` dawało dla
    `None` napis `"None"`, czyli „nie ten miesiąc" — i otwarta,
    nierozstrzygnięta próba wysyłki przechodziła niezauważona przez
    WSZYSTKIE miesiące naraz. Dokładnie stan „wysłane do KSeF, nieujęte
    w księdze", przed którym ta bramka ma bronić.

    Status `robocza` jest tu NAJBARDZIEJ realistyczny, nie wygodny:
    próba wysyłki powstaje ZANIM status faktury przeskoczy na `wyslana`,
    więc proces zabity w locie zostawia dokładnie ten stan — szkic z
    otwartą próbą. (Ten sam wiersz ze statusem `wyslana` wywraca dziś
    `uslugi.faktury.niezaksiegowane` wyjątkiem `TypeError` (osobna usterka
    usterka, w innym module.)"""
    kursor = conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, netto, status)
        VALUES ('FV/2026/11', 2026, 11, NULL, '100.00', 'robocza')
        """
    )
    conn.commit()
    _otwarta_proba_ksef(conn, int(kursor.lastrowid or 0))

    for okres in ("2026-08", "2026-09", "2027-01"):
        stan = rozliczenie.stan_miesiaca(_cfg(), conn, okres)
        problemy_ksef = [p for p in _krok(stan, 5).problemy if p.krok == 5]
        assert problemy_ksef, f"próba bez daty przepuszczona w {okres}"
        assert "BEZ DATY WYSTAWIENIA" in problemy_ksef[0].opis
        assert problemy_ksef[0].blokuje_zamkniecie is True

    with pytest.raises(rozliczenie.RozliczenieError):
        rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, "2026-08")

def test_dokument_bez_daty_blokuje_kazdy_miesiac(conn, tmp_path):
    """Ta sama zasada co wyżej dla `dokument.data_dokumentu` (też
    NULLowalna, migracja 0019). Poprzednie `(x or "")[:7] != okres`
    przepuszczało dokument bez daty przez każdy miesiąc."""
    plik = tmp_path / "bez-daty.pdf"
    plik.write_bytes(b"%PDF-bez-daty")
    uslugi_dokumenty.zarejestruj_plik(
        conn,
        plik,
        rodzaj="faktura_zakupu",
        kontekst=kontekst_testowy(),
        numer_dokumentu="FZ/????",
    )

    for okres in ("2026-08", "2026-12"):
        stan = rozliczenie.stan_miesiaca(_cfg(), conn, okres)
        (problem,) = _krok(stan, 1).problemy
        assert "BEZ DATY" in problem.opis
        assert stan.mozna_zamknac is False

def test_brak_daty_blokuje_twardo_a_duplikat_obchodzalnie(conn, tmp_path):
    """Rozróżnienie, na którym stoi cały moduł, po scaleniu bramek
    przesunięte z „blokuje / nie blokuje" na „blokuje twardo / blokuje
    obchodzalnie".

    Warunek niepotwierdzony blokuje ZAWSZE — data nieznana należy do
    każdego okresu. Różnica jest w drodze wyjścia: brak daty właściciel
    uzupełnia (blokada nieobchodzalna, bo da się ją zdjąć czynnością),
    a miękkiego duplikatu program nie umie rozstrzygnąć żadnym zapisem —
    więc blokada jest obchodzalna, inaczej byłaby wieczna."""
    assert _nalezy_do_okresu_publiczne(None, "2026-08") is True
    assert _nalezy_do_okresu_publiczne("2026-08-11", "2026-08") is True
    assert _nalezy_do_okresu_publiczne("2026-07-11", "2026-08") is False

    plik = tmp_path / "bez-daty-2.pdf"
    plik.write_bytes(b"%PDF-bez-daty-2")
    uslugi_dokumenty.zarejestruj_plik(
        conn,
        plik,
        rodzaj="faktura_zakupu",
        kontekst=kontekst_testowy(),
        numer_dokumentu="FZ/9999",
    )
    _dwa_zaksiegowane_dokumenty(conn, data="2026-08-15")

    problemy = {p.kod: p for p in rozliczenie.stan_miesiaca(_cfg(), conn, "2026-08").problemy}

    assert problemy["dokument_bez_daty"].blokuje_zamkniecie is True
    assert problemy["dokument_bez_daty"].obchodzalna is False
    assert problemy["duplikat_dokumentu"].blokuje_zamkniecie is True
    assert problemy["duplikat_dokumentu"].obchodzalna is True

@pytest.mark.parametrize("rodzaj", ["wyciag_bankowy", "upo", "inny"])
def test_dokument_rodzaju_bez_ksiegowania_nie_blokuje_zamkniecia(conn, tmp_path, rodzaj):
    """: `rodzaj` spoza `{'faktura_sprzedazy', 'faktura_zakupu'}` nie ma
    dokąd się zaksięgować (`upo`/`inny` — CHECK na `encja_typ` z migracji
    0019/0026 tego nie dopuszcza) albo z innego powodu nie jest dowodem
    księgowym (`wyciag_bankowy` — ten sam precedens co `_problemy_bank`:
    „wyciąg bankowy nie jest dowodem księgowym"). Leżący, niepowiązany
    dokument tego rodzaju nie generuje żadnego problemu i nie blokuje
    zamknięcia.

    To jest twierdzenie o ZDJĘCIU blokady, nie tylko o nieobecności
    jednego kodu — dowodem jest cały miesiąc, który realnie daje się
    zamknąć (`stan.mozna_zamknac`), nie samo `stan.problemy`."""
    plik = tmp_path / f"nie-do-ksiegowania-{rodzaj}.pdf"
    plik.write_bytes(f"tresc-{rodzaj}".encode())
    uslugi_dokumenty.zarejestruj_plik(
        conn,
        plik,
        rodzaj=rodzaj,
        kontekst=kontekst_testowy(),
        data_dokumentu="2026-08-10",
    )

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert stan.problemy == ()
    assert stan.mozna_zamknac is True

def test_problemy_ksiegi_blokuja_krok_wysylek(conn):
    _dodaj_fakture_zakupu(conn, numer="FZ/2026/0790", data_wystawienia="2026-08-02")

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert _krok(stan, 5).status == "Zablokowane"
    assert "1 problem" in _krok(stan, 5).powod_blokady

# --------------------------------------------------------------------
# Kroki 4 i 6
# --------------------------------------------------------------------

def test_brak_stawek_na_rok_blokuje_wyliczenia_zamiast_pokazac_zero(conn):
    """Stan 9 ekranu Wyliczenia: karty pokazują „—", NIGDY 0,00 zł. Program
    odmawia zamiast podstawić wartość zastępczą — kwot na 2099 r. nikt
    nie zakodował i nie wolno ich zmyślić."""
    stan = rozliczenie.stan_miesiaca(_cfg(date(2026, 1, 1)), conn, "2099-08")

    assert _krok(stan, 4).status == "Zablokowane"
    assert "2099" in _krok(stan, 4).powod_blokady

def test_jdg_bez_pracodawcow_wymaga_jawnej_deklaracji_a_nie_zmyslonego_nip(conn):
    """Pusta lista `nip_pracodawcow` nie jest deklaracją, że podatnik nigdy nie miał pracodawcy. Bez
    pola `brak_pracodawcow` braki wymagają wpisu, a z deklaracją pracodawców nie ma. Zestaw braku NIP-u
    i innych pól JDG jest ten sam co dotychczas (pięć pozycji w `_cfg()`).
    Dawniej pusta lista była brakiem zawsze, a deklaracja nie istniała."""
    cfg = _cfg()
    braki = rozliczenie._blokady_uzytkownika(cfg, conn, date(2026, 8, 1))
    assert len(braki) == 5
    assert any("nip_pracodawcow" in brak for brak in braki)

    z_deklaracja = Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={**cfg.dane_surowe, "podatki": {"brak_pracodawcow": True}},
    )
    braki_z_deklaracja = rozliczenie._blokady_uzytkownika(z_deklaracja, conn, date(2026, 8, 1))
    assert len(braki_z_deklaracja) == 4
    assert not any("nip_pracodawcow" in brak for brak in braki_z_deklaracja)

    sprzeczna = Konfiguracja(
        katalog_glowny=cfg.katalog_glowny,
        dane_surowe={
            **cfg.dane_surowe,
            "podatki": {"brak_pracodawcow": True, "nip_pracodawcow": ["1234563218"]},
        },
    )
    braki_sprzeczne = rozliczenie._blokady_uzytkownika(sprzeczna, conn, date(2026, 8, 1))
    assert any("wykluczaj" in brak for brak in braki_sprzeczne)

ODMOWA_PROFILU_2025_12 = "Żaden profil podatkowy nie obejmuje dnia 2025-12-01"


def test_miesiac_bez_profilu_zatrzymuje_zamkniecie_wysylke_i_rok(conn):
    """Odmowa `podatki.brak_profilu` blokuje to, co dotąd blokował wyjątek: zamknięcie miesiąca, wysyłkę JPK
    i zamknięcie roku. Odmowa jest w treści błędu bramy, a nie w wyjątku wyrzuconym przez `stan_miesiaca`."""
    oznacz_profil_vat(conn, obowiazuje_od=date(2026, 1, 1))
    cfg = _cfg(data_rozpoczecia=date(2025, 6, 1))

    with pytest.raises(RozliczenieError) as zamkniecie:
        rozliczenie.waliduj_gotowosc_miesiaca(cfg, conn, "2025-12")
    assert zamkniecie.value.kod == "rozliczenie.miesiac_niegotowy"
    assert ODMOWA_PROFILU_2025_12 in str(zamkniecie.value)

    with pytest.raises(RozliczenieError) as wysylka:
        rozliczenie.waliduj_gotowosc_wysylki(cfg, conn, "2025-12")
    assert wysylka.value.kod == "rozliczenie.wysylka_zablokowana"
    assert ODMOWA_PROFILU_2025_12 in str(wysylka.value)

    with pytest.raises(RozliczenieError) as rok:
        rozliczenie.waliduj_gotowosc_roku(cfg, conn, 2025)
    assert rok.value.kod == "rozliczenie.rok_niegotowy"


def test_spolka_bez_profilu_nie_dostaje_blokady_profilu(conn):
    """Spółka na księgach handlowych nie ma profilu JDG i go nie zakłada. Jej miesiąc bez profilu nie dostaje
    odmowy `podatki.brak_profilu`, a urząd bierze się z configu, jak przy braku profilu w ogóle."""
    spolka = Konfiguracja(
        katalog_glowny=Path("."),
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Test", "nip": "1111111111", "forma_prawna": "sp_zoo"},
            "dzialalnosc": {"data_rozpoczecia": date(2025, 6, 1)},
            "jpk": {"kod_urzedu_skarbowego": "2213"},
        },
    )

    assert rozliczenie._odmowa_profilu(spolka, conn, date(2025, 12, 1)) is None
    assert rozliczenie._problemy_profilu(spolka, conn, "2025-12") == []


def test_brak_kodu_urzedu_w_configu_nie_jest_odmowa_profilu(conn):
    """Bez profilu i bez kodu urzędu w configu zgłasza to `_blokady_uzytkownika` jako brak `config.toml`.
    Odmowa profilu tego nie przejmuje, więc `stan_miesiaca` nie wywraca się na `KonfiguracjaError`."""
    cfg = _cfg(data_rozpoczecia=date(2025, 6, 1))

    assert rozliczenie._odmowa_profilu(cfg, conn, date(2025, 12, 1)) is None
    braki = rozliczenie._blokady_uzytkownika(cfg, conn, date(2025, 12, 1))
    assert any("kod_urzedu_skarbowego" in brak for brak in braki)


def test_platnosci_nigdy_nie_blokuja_zamkniecia(conn):
    """Decyzja kontraktu: wpłata podatku jest faktem gospodarczym,
    wolno jej dokonać przed złożeniem deklaracji. Brak wpłaty nie jest
    blokadą wynikającą z przepisu."""
    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert _krok(stan, 6).status == "Oczekuje"
    assert _krok(stan, 6).problemy == ()
    assert stan.mozna_zamknac is True

def test_wplaty_bez_naleznej_kwoty_nie_koncza_kroku_platnosci(conn):
    """Bez KPiR nie ma zaliczki PIT, więc pozycja toru PIT nie ma kwoty (odmowa wyliczenia) i wpłaty
    tego rodzaju nie domykają kroku 6: zostaje „Oczekuje”. Dawniej sama obecność wpłaty każdego
    rodzaju za okres dawała „Zakończone”, nawet 100,00 zł przy należnej kwocie, której program nie zna.
    Dopłata z zeznania ma okres roczny, więc nie należy do toru miesiąca."""
    from eliczydlo.podatki import wplaty

    for rodzaj in wplaty.RODZAJE_TORU_PIT:
        wplaty.zapisz(
            conn,
            rodzaj=rodzaj,
            data_wplaty=date(2026, 9, 18),
            okres=OKRES,
            kwota=Decimal("100.00"),
        )
    conn.commit()

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert _krok(stan, 6).status == "Oczekuje"

# --------------------------------------------------------------------
# Komunikaty
# --------------------------------------------------------------------

@pytest.mark.parametrize(
    ("ile", "oczekiwane"),
    [
        (1, "1 warunek"),
        (2, "2 warunki"),
        (4, "4 warunki"),
        (5, "5 warunków"),
        (12, "12 warunków"),
        (22, "22 warunki"),
        (25, "25 warunków"),
    ],
)
def test_liczebnik_odmienia_sie_po_polsku(ile, oczekiwane):
    """„3 warunek niespełniony" wygląda jak usterka programu i podważa
    zaufanie do reszty komunikatu, który mówi o pieczętowaniu księgi."""
    assert rozliczenie.liczebnik(ile, "warunek", "warunki", "warunków") == oczekiwane


def test_zobowiazanie_zerowe_jest_oplacone_nie_nieoplacone():
    """C187#9: zobowiązanie 0,00 zł (nadwyżka VAT naliczonego, zerowa zaliczka) nie ma czego wpłacić.
    Przed poprawką `_status_zobowiazania(0,00; 0,00)` daje „nieoplacone” (0,00 ≤ 0 wpłat), a Płatności
    dokładają do tego plakietkę „uwaga”, której nie da się zdjąć. Oczekiwane: „oplacone”."""
    assert rozliczenie._status_zobowiazania(Decimal("0.00"), Decimal("0.00")) == "oplacone"
    assert rozliczenie._status_zobowiazania(Decimal("0.00"), Decimal("100.00")) == "oplacone"
    assert rozliczenie._status_zobowiazania(Decimal("250.00"), Decimal("0.00")) == "nieoplacone"


def test_skladki_wspolnika_platnika_nie_dubluja_dra(conn, monkeypatch):
    """C187#10: JDG jest wspólnikiem i płatnikiem pracowników. Składki właściciela są w DRA płatnika, a pozycja
    właściciela bez kwoty dublowała wpłatę DRA w „zarejestrowano" i psuła „Do zapłaty razem". Oczekiwane: brak
    pozycji właściciela (`None`). Przed poprawką funkcja zwraca pozycję bez kwoty, której `zaplacono` to cała wpłata DRA."""
    from eliczydlo.place import kartoteka as place_kartoteka

    monkeypatch.setattr(place_kartoteka, "czy_platnik_skladek", lambda conn, okres: True)
    monkeypatch.setattr(rozliczenie, "okres_wspolnika_w_miesiacu", lambda conn, okres: True)
    assert rozliczenie._zobowiazanie_skladek_wspolnika(_cfg(), conn, OKRES, date(2026, 9, 1)) is None


def _cfg_z_jpk(jpk: dict[str, str]) -> Konfiguracja:
    dane = dict(_cfg().dane_surowe)
    dane["jpk"] = jpk
    return Konfiguracja(katalog_glowny=Path("."), dane_surowe=dane)


def test_kwota_przychodu_pochodzi_z_roku_wysylki_minus_dwa(conn, monkeypatch):
    """C185#4: JPK wysyłany w styczniu 2027 r. (za grudzień 2026) autoryzuje się kwotą za 2025 r.,
    czyli rok wysyłki minus 2. Klucz `kwota_przychodu_2024` nie wystarcza: bez `kwota_przychodu_2025`
    to brak blokujący. Liczby: sam klucz 2024 (1000,00 zł) zostawia brak za 2025, a klucz 2025 (2000,00 zł)
    usuwa go. Bez poprawki sprawdzany jest stale klucz 2024, więc brak za 2025 nie pojawia się wcale."""
    monkeypatch.setattr(rozliczenie, "_dzis", lambda: date(2027, 1, 10))

    braki = rozliczenie.stan_miesiaca(
        _cfg_z_jpk({"kwota_przychodu_2024": "1000.00"}), conn, "2026-12"
    ).braki_konfiguracji
    assert any("kwota_przychodu_2025" in brak for brak in braki)
    assert not any("kwota_przychodu_2024" in brak for brak in braki)

    braki = rozliczenie.stan_miesiaca(
        _cfg_z_jpk({"kwota_przychodu_2025": "2000.00"}), conn, "2026-12"
    ).braki_konfiguracji
    assert not any("kwota_przychodu" in brak for brak in braki)


def test_krok_4_odmowa_ewidencji_vat_blokuje_krok_zamiast_wyjatku(conn, monkeypatch):
    """Uwaga E105: odmowa ewidencji VAT w kroku 4 (tu import usług bez prawa do odliczenia) ma dać „Zablokowane”
    z treścią odmowy. Przed poprawką `odczyt_lub_powod` łapał tylko brak P_39, więc wyjątek wychodził z
    `_stan_kroku_wyliczen_vat` i ze `stan_miesiaca`, a ekran rozliczenia padał."""
    odmowa = "Import usług bez prawa do odliczenia: wybierz odliczenie przy fakturze."

    def odmowa_vat(*_a, **_k):
        raise NieprawidloweDaneError(odmowa, kod="rejestr_vat.import_uslug_bez_odliczenia")

    monkeypatch.setattr(rozliczenie, "_kwoty_vat_wg_metody", odmowa_vat)

    assert rozliczenie._stan_kroku_wyliczen_vat(_cfg(), conn, OKRES) == ("Zablokowane", odmowa)


def test_krok_4_jdg_z_odmowa_pit_nie_jest_zakonczony(conn, monkeypatch):
    """C186#11: JDG z wpisami KPiR w miesiącu, a PIT-36L odmowny (np. brak okresu ubezpieczenia albo ryczałt).
    Karta PIT i składki pokazuje myślnik z powodem, więc krok 4 nie może być „Zakończone”. Test podmienia
    tylko odmowę wyliczenia i listę miesięcy KPiR. Bez poprawki krok 4 dostaje „Zakończone”."""
    monkeypatch.setattr(rozliczenie, "_dane_pit_lub_powod", lambda cfg, conn, okres: (None, "odmowa testowa"))
    monkeypatch.setattr(rozliczenie.kpir_widok, "miesiace_dostepne", lambda conn, rok: [OKRES])

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)
    assert _krok(stan, 4).status == "Zablokowane"
    assert _krok(stan, 4).powod_blokady == "odmowa testowa"


# --- Odpis amortyzacji niezaksiegowany w KPiR (krok 3) ---

KOD_ODPISU = "odpis_amortyzacji_niezaksiegowany"

def _kpir_z_remanentem(conn: sqlite3.Connection) -> None:
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))

def _srodek_liniowy(conn: sqlite3.Connection) -> int:
    # Ręcznie: 12 000 zł × 20 % / 12 = 200,00 zł miesięcznie. Przyjęty 15.07.2026, pierwsza rata wypada w sierpniu.
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

def _odpisy_w_problemach(stan: rozliczenie.StanRozliczenia) -> list[rozliczenie.Problem]:
    return [p for p in stan.problemy if p.kod == KOD_ODPISU]

KOD_BRAKU_PLACOWKI = "odpis_placowka_bez_potwierdzenia"

def _srodek_kst_110_bez_potwierdzenia(conn: sqlite3.Connection) -> int:
    """Środek KŚT 110 z potwierdzeniem placówki, które potem znika (stan sprzed migracji 0351: NULL)."""
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Budynek placówki",
        kst="110",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.025"),
        potwierdzam_placowke=True,
    )
    conn.execute("UPDATE srodek_trwaly SET potwierdzenie_placowki = NULL WHERE id = ?", (srodek_id,))
    return srodek_id

def test_srodek_kst_110_bez_potwierdzenia_placowki_nie_blokuje_miesiaca(conn):
    """Bez potwierdzenia placówki program nie zaksięguje odpisu, więc nie może na nim zatrzymywać zamknięcia.
    Zamiast blokady jest brak danych z drogą do potwierdzenia."""
    _kpir_z_remanentem(conn)
    _srodek_kst_110_bez_potwierdzenia(conn)

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)
    (brak,) = [p for p in stan.problemy if p.kod == KOD_BRAKU_PLACOWKI]
    assert brak.blokuje_zamkniecie is False
    assert brak.blokuje_wysylke is False
    assert "--potwierdzam-placowke" in brak.rozwiazanie
    assert _odpisy_w_problemach(stan) == []

def test_po_potwierdzeniu_placowki_odpis_znow_blokuje_miesiac(conn):
    _kpir_z_remanentem(conn)
    srodek_id = _srodek_kst_110_bez_potwierdzenia(conn)
    conn.execute("UPDATE srodek_trwaly SET potwierdzenie_placowki = 1 WHERE id = ?", (srodek_id,))

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)
    assert [p for p in stan.problemy if p.kod == KOD_BRAKU_PLACOWKI] == []
    (problem,) = _odpisy_w_problemach(stan)
    assert problem.blokuje_zamkniecie is True

def test_odpis_niezaksiegowany_blokuje_zamkniecie_miesiaca_kpir(conn):
    _kpir_z_remanentem(conn)
    _srodek_liniowy(conn)

    (problem,) = _odpisy_w_problemach(rozliczenie.stan_miesiaca(_cfg(), conn, OKRES))
    assert problem.numer_dokumentu == "Laptop roboczy"
    assert problem.opis == "Środek trwały „Laptop roboczy” nie ma w księdze odpisu amortyzacji za 2026-08: 200,00 zł"
    assert problem.blokuje_zamkniecie is True
    assert problem.blokuje_wysylke is False
    assert problem.obchodzalna is False
    assert problem.cel_nawigacji == "Środki trwałe"
    assert "kpir srodek-trwaly odpis --id" in problem.rozwiazanie

    with pytest.raises(RozliczenieError):
        rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)

def test_zaksiegowany_odpis_zdejmuje_blokade_zamkniecia_kpir(conn):
    _kpir_z_remanentem(conn)
    srodek_id = _srodek_liniowy(conn)
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, OKRES)

    assert _odpisy_w_problemach(rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)) == []
    rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)

def test_srodek_nieamortyzowany_nie_blokuje_zamkniecia_kpir(conn):
    # KST 111 to budynek: program go nie przyjmuje i nie liczy dla niego odpisu, więc wiersz wstawiamy wprost.
    _kpir_z_remanentem(conn)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_nabycia, data_przyjecia, wartosc_poczatkowa, "
        "wydatki_nabycia, stawka_amortyzacji_roczna) "
        "VALUES ('Budynek biurowy', '111', '2026-07-10', '2026-07-14', '300000', '300000', '0.025')"
    )
    conn.commit()

    assert _odpisy_w_problemach(rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)) == []

def test_odpis_niezaksiegowany_nie_blokuje_ryczaltu(conn):
    _kpir_z_remanentem(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    _srodek_liniowy(conn)

    assert _odpisy_w_problemach(rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)) == []


KOD_RYCZALTU_BEZ_EWIDENCJI = "faktura_sprzedazy_bez_ewidencji_ryczaltu"


def _ryczalt_od_2026(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy w Bolesławcu",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _faktura_ryczaltu(
    conn: sqlite3.Connection,
    *,
    numer: str,
    netto: str = "1000.00",
    seria: str = "FV",
    koryguje: int | None = None,
    data: str = "2027-03-10",
) -> int:
    """Faktura sprzedaży z wierszem rejestru VAT i nr KSeF. Netto ustawiamy wprost w nagłówku, bo pomocnik
    testów rejestru VAT zostawia nagłówek na zero, a pozycje niosą kwotę."""
    faktura_id = _dodaj_fakture_sprzedazy_vat(
        conn,
        numer=numer,
        data=data,
        nr_ksef=f"KSEF-{numer.replace('/', '-')}",
        pozycje=(("23", netto, "0.00"),),
        seria=seria,
        koryguje_fakture_id=koryguje,
        typ_korekty=1 if koryguje is not None else None,
    )
    conn.execute("UPDATE faktura_sprzedazy SET netto = ? WHERE id = ?", (netto, faktura_id))
    conn.commit()
    return faktura_id


def _problemy_ryczaltu(stan: rozliczenie.StanRozliczenia) -> list[rozliczenie.Problem]:
    return [p for p in stan.problemy if p.kod == KOD_RYCZALTU_BEZ_EWIDENCJI]


def test_faktura_ryczaltu_bez_wpisu_w_ewidencji_pojawia_sie_w_kontroli(conn):
    """Ryczałtowiec z fakturą 1000,00 zł netto z marca 2027 bez przychodu w ewidencji. Problem kroku 3 bez blokad.
    Po dopisaniu przychodu z numerem dowodu FV/2027/1 problem znika."""
    _ryczalt_od_2026(conn)
    faktura_id = _faktura_ryczaltu(conn, numer="FV/2027/1")
    rv_model.zasilanie_sprzedaz(conn, faktura_id)

    problemy = _problemy_ryczaltu(rozliczenie.stan_miesiaca(_cfg(), conn, "2027-03"))
    assert [(p.numer_dokumentu, p.krok, p.blokuje_zamkniecie, p.blokuje_wysylke) for p in problemy] == [
        ("FV/2027/1", 3, False, False)
    ]

    uslugi_ryczalt.dodaj_przychod(
        _cfg(),
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2027, 3, 10),
        kwota=Decimal("1000.00"),
        punkt="1",
        numer_dowodu="FV/2027/1",
        data_wpisu=date(2027, 3, 10),
        dzisiaj=date(2027, 4, 1),
    )
    assert _problemy_ryczaltu(rozliczenie.stan_miesiaca(_cfg(), conn, "2027-03")) == []


def test_korekta_zaliczki_i_faktury_do_paragonu_ryczaltu_nie_jest_problemem(conn):
    """Zaliczka ZAL, jej korekta KOR_ZAL (seria FK) oraz korekta faktury do paragonu nie trafiają do listy:
    ZAL i faktura do paragonu nie są przychodem w ewidencji, a korekta dziedziczy to po korygowanej."""
    _ryczalt_od_2026(conn)
    zaliczka_id = _faktura_ryczaltu(conn, numer="ZAL/2027/1", seria="ZAL")
    _faktura_ryczaltu(conn, numer="FK/2027/1", seria="FK", netto="-500.00", koryguje=zaliczka_id)
    paragon_id = _faktura_ryczaltu(conn, numer="FV/2027/2")
    conn.execute("UPDATE faktura_sprzedazy SET faktura_do_paragonu = 1 WHERE id = ?", (paragon_id,))
    _faktura_ryczaltu(conn, numer="FK/2027/2", seria="FK", netto="-100.00", koryguje=paragon_id)
    conn.commit()

    assert _problemy_ryczaltu(rozliczenie.stan_miesiaca(_cfg(), conn, "2027-03")) == []


def test_korekta_faktury_bez_zmiany_netto_nie_jest_problemem(conn):
    """Korekta FK z zerową zmianą netto nie zmienia przychodu, więc nie czeka na wpis. Korekta z niezerową zmianą
    netto (-100,00 zł) czeka, bo zmienia przychód miesiąca."""
    _ryczalt_od_2026(conn)
    faktura_id = _faktura_ryczaltu(conn, numer="FV/2027/1")
    _faktura_ryczaltu(conn, numer="FK/2027/3", seria="FK", netto="0.00", koryguje=faktura_id)
    _faktura_ryczaltu(conn, numer="FK/2027/4", seria="FK", netto="-100.00", koryguje=faktura_id)

    numery = sorted(p.numer_dokumentu for p in _problemy_ryczaltu(rozliczenie.stan_miesiaca(_cfg(), conn, "2027-03")))
    assert numery == ["FK/2027/4", "FV/2027/1"]
