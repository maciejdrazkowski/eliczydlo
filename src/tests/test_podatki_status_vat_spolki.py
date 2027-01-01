"""Kartoteka statusu VAT spółki (migracja 0093) i jeden odczyt statusu dla obu form.

Daty i statusy są wpisane ręcznie, bez liczenia w kodzie testowanym. Spółka z
configiem `status_vat = "niezarejestrowany"` dostaje kartotekę `czynny` od
1 marca 2027 r. Przed tą datą obowiązuje config, po niej kartoteka.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

_START = date(2027, 1, 1)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zaloz(tmp_path: Path, nazwa_katalogu: str, forma_prawna: str):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / nazwa_katalogu,
        kontekst=kontekst_testowy("kartoteka statusu VAT: założenie"),
        nip=NIP_TESTOWY,
        nazwa="Testowa",
        data_rozpoczecia=_START,
        forma_prawna=forma_prawna,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    polaczenie = db.polacz(wynik.sciezka_bazy)
    return cfg, polaczenie


@pytest.fixture
def spolka(tmp_path: Path):
    cfg, polaczenie = _zaloz(tmp_path, "spolka", "sp_zoo")
    yield cfg, polaczenie
    polaczenie.close()


@pytest.fixture
def jdg(tmp_path: Path):
    cfg, polaczenie = _zaloz(tmp_path, "jdg", "jdg")
    yield cfg, polaczenie
    polaczenie.close()


def _ile(conn: sqlite3.Connection, tabela: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])  # noqa: S608


def test_ustal_domyka_poprzednia_i_otwiera_nowa(conn):
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2027, 1, 1), status_vat="niezarejestrowany", podstawa="założenie spółki"
    )
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2027, 7, 1), status_vat="czynny", podstawa="VAT-R przyjęty 20.06.2027"
    )

    okresy = podatki_status_vat.kartoteka_spolki(conn)

    assert [(o.obowiazuje_od, o.obowiazuje_do, o.status_vat) for o in okresy] == [
        (date(2027, 1, 1), date(2027, 6, 30), "niezarejestrowany"),
        (date(2027, 7, 1), None, "czynny"),
    ]


def test_na_dzien_zwraca_okres_obejmujacy_dzien(conn):
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2027, 1, 1), status_vat="niezarejestrowany", podstawa="założenie"
    )
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2027, 7, 1), status_vat="czynny", podstawa="VAT-R"
    )

    assert podatki_status_vat.na_dzien(conn, date(2026, 12, 31)) is None
    assert podatki_status_vat.na_dzien(conn, date(2027, 6, 30)).status_vat == "niezarejestrowany"
    assert podatki_status_vat.na_dzien(conn, date(2027, 7, 1)).status_vat == "czynny"


def test_nowy_okres_nie_moze_zaczac_sie_przed_otwartym(conn):
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2027, 1, 1), status_vat="niezarejestrowany", podstawa="założenie"
    )

    with pytest.raises(NieprawidloweDaneError, match="nie wcześniej"):
        podatki_status_vat.ustal_spolki(
            conn, obowiazuje_od=date(2027, 1, 1), status_vat="czynny", podstawa="VAT-R"
        )

    assert _ile(conn, "profil_vat_spolki") == 1


@pytest.mark.parametrize(
    ("status", "podstawa"),
    [
        ("zwolniony_113", "zwolnienie z art. 113"),
        ("zwolniony", "   "),
    ],
    ids=["status_spoza_zbioru", "pusta_podstawa"],
)
def test_odmawia_zlego_statusu_i_pustej_podstawy(conn, status, podstawa):
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_status_vat.ustal_spolki(
            conn, obowiazuje_od=date(2027, 1, 1), status_vat=status, podstawa=podstawa
        )

    assert blad.value.kod == "podatki.status_vat_spolki"
    assert _ile(conn, "profil_vat_spolki") == 0


def test_obie_kartoteki_naraz_odmawiaja_odczytu(conn):
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy",
        adres_urzedu="ul. Testowa 1",
    )
    podatki_status_vat.ustal_spolki(
        conn, obowiazuje_od=date(2027, 1, 1), status_vat="zwolniony", podstawa="zwolnienie"
    )

    with pytest.raises(PodatkiError) as blad:
        podatki_status_vat.okresy(conn)

    assert blad.value.kod == "podatki.vat_dwie_kartoteki"


def test_status_biezacy_czyta_kartoteke_spolki_a_przed_nia_config(spolka):
    cfg, conn = spolka
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: VAT-R"),
        obowiazuje_od=date(2027, 3, 1),
        status_vat="czynny",
        podstawa="VAT-R przyjęty 20.02.2027",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
    )

    # Szablon `uslugi.inicjacja` zostawia `[dzialalnosc] status_vat` pusty, dopóki właściciel go
    # nie poda. Przed kartoteką nie ma okresu, a config nie podaje statusu, więc program nie
    # zgaduje „niezarejestrowany”: status jest nieustalony.
    assert podatki_profil.status_vat_biezacy(cfg, conn, date(2027, 2, 28)) == "nieustalony"
    assert podatki_profil.status_vat_biezacy(cfg, conn, date(2027, 3, 1)) == "czynny"


def test_jdg_nie_zapisze_ani_nie_odczyta_kartoteki_spolki(jdg):
    cfg, conn = jdg
    przed = _ile(conn, "profil_vat_spolki")

    with pytest.raises(KonfiguracjaError) as zapis:
        uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst_testowy("kartoteka statusu VAT: JDG"),
            obowiazuje_od=_START,
            status_vat="zwolniony",
            podstawa="zwolnienie z art. 113",
        )
    with pytest.raises(KonfiguracjaError) as odczyt:
        uslugi_vat_spolki.dane(cfg, conn, dzisiaj=_START)

    assert zapis.value.kod == "konfiguracja.forma_prawna_bez_ksieg"
    assert odczyt.value.kod == "konfiguracja.forma_prawna_bez_ksieg"
    assert _ile(conn, "profil_vat_spolki") == przed == 0


def test_dane_dla_ekranu_z_kartoteka_obejmujaca_dzien(spolka):
    """Kartoteka `czynny` od 1 marca 2027 r. obejmuje 10 marca: zdanie mówi, że źródłem
    jest kartoteka, a nie config (config spółki ma pusty status VAT)."""
    cfg, conn = spolka
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: ekran"),
        obowiazuje_od=date(2027, 3, 1),
        status_vat="czynny",
        podstawa="VAT-R przyjęty 20.02.2027",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
    )

    dane = uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 3, 10))

    assert dane.wiersze == (("2027-03-01", "nadal", "czynny", "miesięczna", "nie"),)
    assert dane.status_na_dzien == "czynny"
    assert dane.zrodlo == "Status VAT na dziś: czynny. Źródło: kartoteka statusu VAT spółki."


def test_dane_przed_kartoteka_bez_statusu_w_configu_sa_nieustalone(spolka):
    cfg, conn = spolka
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: ekran przed"),
        obowiazuje_od=date(2027, 3, 1),
        status_vat="czynny",
        podstawa="VAT-R przyjęty 20.02.2027",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
    )

    dane = uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 2, 28))

    assert dane.wiersze == (("2027-03-01", "nadal", "czynny", "miesięczna", "nie"),)
    assert dane.status_na_dzien == "nieustalony"
    assert dane.zrodlo == (
        "Status VAT na dziś: nieustalony. Kartoteki statusu VAT spółki na dziś nie ma, "
        "a status nie pochodzi z config.toml: zapisz kartotekę od dnia, który go wyjaśnia."
    )


def test_dane_pusta_kartoteka_nie_ma_wierszy(spolka):
    cfg, conn = spolka

    dane = uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 2, 28))

    assert dane.wiersze == ()
    assert dane.status_na_dzien == "nieustalony"


def _ustal_czynny(cfg, conn) -> None:
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: przed korektą"),
        obowiazuje_od=_START,
        status_vat="czynny",
        podstawa="zgłoszenie VAT-R",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
    )


def _popraw_na_zwolniony(cfg, conn, *, powod: str = "wpisano czynny zamiast zwolnionego"):
    return uslugi_vat_spolki.popraw(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: korekta"),
        obowiazuje_od=_START,
        status_vat="zwolniony",
        podstawa="zwolnienie z art. 113",
        powod=powod,
    )


def test_popraw_zmienia_status_wpisu_bez_zmiany_dat(spolka):
    cfg, conn = spolka
    _ustal_czynny(cfg, conn)

    _popraw_na_zwolniony(cfg, conn)

    dane = uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 3, 10))
    assert dane.wiersze == (("2027-01-01", "nadal", "zwolniony", "—", "—"),)
    assert dane.status_na_dzien == "zwolniony"


def test_popraw_zapisuje_dziennik_z_wartoscia_przed_i_po(spolka):
    cfg, conn = spolka
    _ustal_czynny(cfg, conn)

    _popraw_na_zwolniony(cfg, conn)

    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'korekta_statusu_vat_spolki'"
    ).fetchone()
    assert wpis is not None
    assert json.loads(wpis[0]) == {
        "status_vat": "czynny",
        "podstawa": "zgłoszenie VAT-R",
        "czestotliwosc_jpk": "miesieczna",
        "metoda_kasowa": False,
    }
    assert json.loads(wpis[1]) == {
        "status_vat": "zwolniony",
        "podstawa": "zwolnienie z art. 113",
        "czestotliwosc_jpk": None,
        "metoda_kasowa": None,
        "powod": "wpisano czynny zamiast zwolnionego",
    }


def test_popraw_bez_powodu_odmawia_i_nie_rusza_wpisu(spolka):
    cfg, conn = spolka
    _ustal_czynny(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _popraw_na_zwolniony(cfg, conn, powod="   ")

    assert blad.value.kod == "podatki.status_vat_spolki"
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 3, 10)).wiersze == (
        ("2027-01-01", "nadal", "czynny", "miesięczna", "nie"),
    )


def test_popraw_okresu_ktorego_nie_ma_odmawia(spolka):
    cfg, conn = spolka
    _ustal_czynny(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_spolki.popraw(
            cfg,
            conn,
            kontekst=kontekst_testowy("kartoteka statusu VAT: korekta bez okresu"),
            obowiazuje_od=date(2027, 6, 1),
            status_vat="zwolniony",
            podstawa="zwolnienie z art. 113",
            powod="brak okresu",
        )

    assert blad.value.kod == "podatki.status_vat_spolki"


def test_popraw_okresu_z_zlozonym_jpk_odmawia(spolka):
    cfg, conn = spolka
    _ustal_czynny(cfg, conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2027-02', '2027-03-25', 'przyjete', 'recznie')"
    )

    with pytest.raises(PodatkiError) as blad:
        _popraw_na_zwolniony(cfg, conn)

    assert blad.value.kod == "podatki.status_vat_spolki_rozliczony"
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 3, 10)).wiersze == (
        ("2027-01-01", "nadal", "czynny", "miesięczna", "nie"),
    )
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'korekta_statusu_vat_spolki'"
    ).fetchone()[0] == 0


def test_popraw_nie_blokuje_jpk_sprzed_poczatku_okresu(spolka):
    cfg, conn = spolka
    _ustal_czynny(cfg, conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-12', '2027-01-25', 'przyjete', 'recznie')"
    )

    _popraw_na_zwolniony(cfg, conn)

    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 3, 10)).wiersze == (
        ("2027-01-01", "nadal", "zwolniony", "—", "—"),
    )


def _ustal(cfg, conn, od: date, status: str) -> None:
    """Wpis tylko dla statusu czynny, bo każdy wołający go podaje; czynny wymaga odpowiedzi JPK i metody."""
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: wpis"),
        obowiazuje_od=od,
        status_vat=status,
        podstawa="zgłoszenie VAT-R",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
    )


def _przesun_poczatek(cfg, conn, *, od: date, nowy_od: date):
    return uslugi_vat_spolki.popraw(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: przesunięcie początku"),
        obowiazuje_od=od,
        status_vat="zwolniony",
        podstawa="zwolnienie z art. 113",
        powod="data początku wpisana błędnie",
        nowy_od=nowy_od,
    )


def test_przesuniecie_poczatku_domyka_poprzedni_okres_dniem_przed_nowym(spolka):
    """Okres A od 1.01.2025 (czynny), okres B wpisany z błędną datą od 1.01.2027 (zamiast 1.01.2026).
    Ustal domknął A na 31.12.2026. Po korekcie B zaczyna się 1.01.2026, więc A kończy się
    31.12.2025, dzień przed nowym początkiem. Przed poprawką `popraw` nie przyjmuje `nowy_od`."""
    cfg, conn = spolka
    _ustal(cfg, conn, date(2025, 1, 1), "czynny")
    _ustal(cfg, conn, date(2027, 1, 1), "czynny")

    _przesun_poczatek(cfg, conn, od=date(2027, 1, 1), nowy_od=date(2026, 1, 1))

    dane = uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2026, 6, 1))
    assert dane.wiersze == (
        ("2025-01-01", "2025-12-31", "czynny", "miesięczna", "nie"),
        ("2026-01-01", "nadal", "zwolniony", "—", "—"),
    )
    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'korekta_statusu_vat_spolki'"
    ).fetchone()
    assert json.loads(wpis[0]) == {
        "status_vat": "czynny",
        "podstawa": "zgłoszenie VAT-R",
        "czestotliwosc_jpk": "miesieczna",
        "metoda_kasowa": False,
        "obowiazuje_od": "2027-01-01",
        "poprzedni_obowiazuje_do": "2026-12-31",
    }
    assert json.loads(wpis[1])["obowiazuje_od"] == "2026-01-01"
    assert json.loads(wpis[1])["poprzedni_obowiazuje_do"] == "2025-12-31"


def test_przesuniecie_jedynego_okresu_bez_poprzedniego(spolka):
    cfg, conn = spolka
    _ustal(cfg, conn, date(2027, 1, 1), "czynny")

    _przesun_poczatek(cfg, conn, od=date(2027, 1, 1), nowy_od=date(2026, 1, 1))

    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2026, 6, 1)).wiersze == (
        ("2026-01-01", "nadal", "zwolniony", "—", "—"),
    )


def test_przesuniecie_nie_wchodzi_przed_poczatek_poprzedniego_okresu(spolka):
    cfg, conn = spolka
    _ustal(cfg, conn, date(2025, 1, 1), "czynny")
    _ustal(cfg, conn, date(2027, 1, 1), "czynny")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _przesun_poczatek(cfg, conn, od=date(2027, 1, 1), nowy_od=date(2025, 1, 1))

    assert blad.value.kod == "podatki.status_vat_spolki"
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2026, 6, 1)).wiersze == (
        ("2025-01-01", "2026-12-31", "czynny", "miesięczna", "nie"),
        ("2027-01-01", "nadal", "czynny", "miesięczna", "nie"),
    )


def test_przesuniecie_odmawia_okresu_ktory_ma_nastepce(spolka):
    """Zmiana początku środkowego okresu przesunęłaby dni sąsiada, więc odmowa."""
    cfg, conn = spolka
    _ustal(cfg, conn, date(2025, 1, 1), "czynny")
    _ustal(cfg, conn, date(2026, 1, 1), "czynny")
    _ustal(cfg, conn, date(2027, 1, 1), "czynny")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _przesun_poczatek(cfg, conn, od=date(2026, 1, 1), nowy_od=date(2025, 6, 1))

    assert blad.value.kod == "podatki.status_vat_spolki"
    assert len(uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2026, 6, 1)).wiersze) == 3


def test_przesuniecie_w_dol_do_okresu_z_zlozonym_jpk_odmawia(spolka):
    """Okres zaczyna się 1.01.2027. Nowy start 1.01.2026 obejmuje dni od stycznia 2026, a JPK za 2026-01
    jest złożony, więc korekta odmawia, mimo że stary start był w 2027. Bramka liczy od wcześniejszej z dat."""
    cfg, conn = spolka
    _ustal(cfg, conn, date(2027, 1, 1), "czynny")
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-01', '2026-02-25', 'przyjete', 'recznie')"
    )

    with pytest.raises(PodatkiError) as blad:
        _przesun_poczatek(cfg, conn, od=date(2027, 1, 1), nowy_od=date(2026, 1, 1))

    assert blad.value.kod == "podatki.status_vat_spolki_rozliczony"
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 3, 10)).wiersze == (
        ("2027-01-01", "nadal", "czynny", "miesięczna", "nie"),
    )


def test_czynny_bez_czestotliwosci_i_metody_odmawia_bez_zapisu(spolka):
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError) as bez_czestotliwosci:
        uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst_testowy("kartoteka statusu VAT: czynny bez częstotliwości"),
            obowiazuje_od=_START,
            status_vat="czynny",
            podstawa="zgłoszenie VAT-R",
        )
    with pytest.raises(NieprawidloweDaneError) as bez_metody:
        uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst_testowy("kartoteka statusu VAT: czynny bez metody"),
            obowiazuje_od=_START,
            status_vat="czynny",
            podstawa="zgłoszenie VAT-R",
            czestotliwosc_jpk="miesieczna",
        )

    assert bez_czestotliwosci.value.kod == "podatki.status_vat_spolki"
    assert bez_metody.value.kod == "podatki.status_vat_spolki"
    assert _ile(conn, "profil_vat_spolki") == 0


def test_kwartalna_czynny_bez_odpowiedzi_o_metode_odmawia(spolka):
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst_testowy("kartoteka statusu VAT: kwartalna bez metody"),
            obowiazuje_od=_START,
            status_vat="czynny",
            podstawa="zgłoszenie VAT-R",
            czestotliwosc_jpk="kwartalna",
            metoda_kasowa=None,
        )

    # Brak odpowiedzi o metodę odmawia kartoteka spółki (`uslugi.vat_spolki._sprawdz_jpk`), tak jak przy miesięcznej.
    assert blad.value.kod == "podatki.status_vat_spolki"
    assert _ile(conn, "profil_vat_spolki") == 0


def test_nieczynny_z_odpowiedzia_o_jpk_odmawia(spolka):
    """Zwolniony nie ma częstotliwości JPK ani metody kasowej: wpisana odpowiedź to sprzeczność, nie dane."""
    cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst_testowy("kartoteka statusu VAT: zwolniony z JPK"),
            obowiazuje_od=_START,
            status_vat="zwolniony",
            podstawa="zwolnienie z art. 113",
            czestotliwosc_jpk="miesieczna",
        )

    assert blad.value.kod == "podatki.status_vat_spolki"
    assert _ile(conn, "profil_vat_spolki") == 0


def test_kwartalna_czynny_daje_odczyt_z_czestotliwoscia_i_metoda(spolka):
    """Kartoteka spółki niesie to samo, co profil JDG: odczyt metody przez wspólne miejsce
    daje „kwartalna” i metodę, a nie cichą miesięczną."""
    cfg, conn = spolka
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: kwartalna"),
        obowiazuje_od=_START,
        status_vat="czynny",
        podstawa="zgłoszenie VAT-R",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=True,
    )

    okres = podatki_status_vat.na_dzien(conn, date(2027, 2, 1))

    assert okres is not None
    assert (okres.czestotliwosc_jpk, okres.metoda_kasowa) == ("kwartalna", True)


def test_stary_wiersz_bez_odpowiedzi_odmawia_i_daje_sie_poprawic(spolka):
    """Wiersz sprzed migracji 0480: nowe kolumny są puste. Odczyt zwraca `None`, a metoda
    kasowa nie zgaduje „nie”: `metoda_kasowa_w_dniach` odmawia, a `popraw` uzupełnia wpis."""
    cfg, conn = spolka
    conn.execute(
        "INSERT INTO profil_vat_spolki (obowiazuje_od, obowiazuje_do, status_vat, podstawa) "
        "VALUES ('2027-01-01', NULL, 'czynny', 'zgłoszenie VAT-R')"
    )
    conn.commit()

    okres = podatki_status_vat.na_dzien(conn, date(2027, 6, 1))
    assert okres is not None
    assert (okres.czestotliwosc_jpk, okres.metoda_kasowa) == (None, None)
    assert podatki_profil.metoda_kasowa_w_dniach(conn, [date(2027, 6, 1)]) is None
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 6, 1)).wiersze == (
        ("2027-01-01", "nadal", "czynny", "brak odpowiedzi", "brak odpowiedzi"),
    )

    uslugi_vat_spolki.popraw(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: uzupełnienie starego wiersza"),
        obowiazuje_od=date(2027, 1, 1),
        status_vat="czynny",
        podstawa="zgłoszenie VAT-R",
        powod="uzupełnienie odpowiedzi sprzed migracji",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=False,
    )

    poprawiony = podatki_status_vat.na_dzien(conn, date(2027, 6, 1))
    assert (poprawiony.czestotliwosc_jpk, poprawiony.metoda_kasowa) == ("kwartalna", False)
    assert podatki_profil.metoda_kasowa_w_dniach(conn, [date(2027, 6, 1)]) is False


def _wiersz_sprzed_0480(conn, *, od: date = _START) -> None:
    """Wiersz czynny sprzed migracji 0480: częstotliwość JPK i metoda kasowa puste."""
    conn.execute(
        "INSERT INTO profil_vat_spolki (obowiazuje_od, obowiazuje_do, status_vat, podstawa) "
        "VALUES (?, NULL, 'czynny', 'zgłoszenie VAT-R')",
        (od.isoformat(),),
    )
    conn.commit()


def _zlozony_jpk(conn, rodzaj: str, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', ?, ?, '2027-03-25', 'przyjete', 'recznie')",
        (rodzaj, okres),
    )
    conn.commit()


def _popraw_uzupelnienie(cfg, conn, **zmiana):
    """Popraw wiersza od 1.01.2027 z częstotliwością i metodą; `zmiana` nadpisuje pola wywołania."""
    parametry = {
        "status": "czynny",
        "podstawa": "zgłoszenie VAT-R",
        "czestotliwosc": "miesieczna",
        "kasowa": False,
        "nowy_od": None,
    }
    parametry.update(zmiana)
    return uslugi_vat_spolki.popraw(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: uzupełnienie odpowiedzi"),
        obowiazuje_od=_START,
        status_vat=parametry["status"],
        podstawa=parametry["podstawa"],
        powod="odpowiedź wpisana po migracji 0480",
        czestotliwosc_jpk=parametry["czestotliwosc"],
        metoda_kasowa=parametry["kasowa"],
        nowy_od=parametry["nowy_od"],
    )


_WIERSZ_BEZ_ODPOWIEDZI = (("2027-01-01", "nadal", "czynny", "brak odpowiedzi", "brak odpowiedzi"),)


def test_uzupelnienie_pustych_pol_przy_zlozonym_jpk_przechodzi_i_zostaje_w_dzienniku(spolka):
    """Wpis sprzed 0480 z pustymi polami, za 2027-02 złożony V7M. Uzupełnienie miesięczną i „nie” nie zmienia
    złożonego pliku, bo status, podstawa i data zostają. Wpis w dzienniku niesie wartość przed (puste) i po."""
    cfg, conn = spolka
    _wiersz_sprzed_0480(conn)
    _zlozony_jpk(conn, "JPK_V7M", "2027-02")

    _popraw_uzupelnienie(cfg, conn)

    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 3, 10)).wiersze == (
        ("2027-01-01", "nadal", "czynny", "miesięczna", "nie"),
    )
    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'korekta_statusu_vat_spolki'"
    ).fetchone()
    assert json.loads(wpis[0])["czestotliwosc_jpk"] is None
    assert json.loads(wpis[1])["czestotliwosc_jpk"] == "miesieczna"
    assert json.loads(wpis[1])["powod"] == "odpowiedź wpisana po migracji 0480"


def test_uzupelnienie_kwartalnej_przy_zlozonym_v7k_przechodzi(spolka):
    """Za 2027-03 złożono V7K, czyli kwartalny plik. Uzupełnienie kwartalną zgadza się z nim."""
    cfg, conn = spolka
    _wiersz_sprzed_0480(conn)
    _zlozony_jpk(conn, "JPK_V7K", "2027-03")

    _popraw_uzupelnienie(cfg, conn, czestotliwosc="kwartalna", kasowa=False)

    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 4, 10)).wiersze == (
        ("2027-01-01", "nadal", "czynny", "kwartalna", "nie"),
    )


def test_uzupelnienie_kwartalnej_przy_zlozonym_v7m_odmawia_i_nie_rusza_wpisu(spolka):
    """Kwartalna przy złożonym V7M za 2027-02 przeczy plikowi, który rodzaj niesie w bazie: odmowa przed zapisem."""
    cfg, conn = spolka
    _wiersz_sprzed_0480(conn)
    _zlozony_jpk(conn, "JPK_V7M", "2027-02")

    with pytest.raises(PodatkiError) as blad:
        _popraw_uzupelnienie(cfg, conn, czestotliwosc="kwartalna", kasowa=False)

    assert blad.value.kod == "podatki.status_vat_spolki_rozliczony"
    assert "2027-02" in str(blad.value)
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 4, 10)).wiersze == _WIERSZ_BEZ_ODPOWIEDZI
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'korekta_statusu_vat_spolki'"
    ).fetchone()[0] == 0


def test_zmiana_wypelnionej_odpowiedzi_przy_zlozonym_jpk_odmawia(spolka):
    """Wpis z wypełnioną miesięczną i „nie” nie zmienia się na kwartalną, gdy za 2027-02 złożono V7M."""
    cfg, conn = spolka
    _ustal_czynny(cfg, conn)
    _zlozony_jpk(conn, "JPK_V7M", "2027-02")

    with pytest.raises(PodatkiError) as blad:
        _popraw_uzupelnienie(cfg, conn, czestotliwosc="kwartalna", kasowa=False)

    assert blad.value.kod == "podatki.status_vat_spolki_rozliczony"
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 4, 10)).wiersze == (
        ("2027-01-01", "nadal", "czynny", "miesięczna", "nie"),
    )


@pytest.mark.parametrize(
    "zmiana",
    [
        {"status": "zwolniony", "czestotliwosc": None, "kasowa": None},
        {"podstawa": "inna podstawa"},
        {"nowy_od": date(2026, 12, 1)},
    ],
    ids=["status", "podstawa", "poczatek"],
)
def test_uzupelnienie_nie_przepuszcza_zmiany_statusu_podstawy_ani_dat(spolka, zmiana):
    cfg, conn = spolka
    _wiersz_sprzed_0480(conn)
    _zlozony_jpk(conn, "JPK_V7M", "2027-02")

    with pytest.raises(PodatkiError) as blad:
        _popraw_uzupelnienie(cfg, conn, **zmiana)

    assert blad.value.kod == "podatki.status_vat_spolki_rozliczony"
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 4, 10)).wiersze == _WIERSZ_BEZ_ODPOWIEDZI


def _ustal_od(cfg, conn, od: date, *, czestotliwosc: str, kasowa: bool, status: str = "czynny") -> None:
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: granica kwartału"),
        obowiazuje_od=od,
        status_vat=status,
        podstawa="zgłoszenie VAT-R",
        czestotliwosc_jpk=czestotliwosc,
        metoda_kasowa=kasowa,
    )


def test_ustal_zmiany_metody_od_lutego_odmawia_a_od_kwietnia_przechodzi(spolka):
    """Wpis miesięczny od 1.01.2027. Zmiana na kwartalną od 1.02.2027 wchodzi w środku kwartału: odmowa przed zapisem.
    Od 1.04.2027 wchodzi od pierwszego dnia kwartału: przechodzi, a pierwszy wpis kończy się 31.03.2027."""
    cfg, conn = spolka
    _ustal(cfg, conn, date(2027, 1, 1), "czynny")

    with pytest.raises(NieprawidloweDaneError, match="2027-02-01") as blad:
        _ustal_od(cfg, conn, date(2027, 2, 1), czestotliwosc="kwartalna", kasowa=False)
    assert blad.value.kod == "podatki.profil"
    assert _ile(conn, "profil_vat_spolki") == 1

    _ustal_od(cfg, conn, date(2027, 4, 1), czestotliwosc="kwartalna", kasowa=False)
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 5, 10)).wiersze == (
        ("2027-01-01", "2027-03-31", "czynny", "miesięczna", "nie"),
        ("2027-04-01", "nadal", "czynny", "kwartalna", "nie"),
    )


def test_popraw_zmiany_metody_w_srodku_kwartalu_odmawia_bez_zapisu(spolka):
    """Dwa wpisy miesięczne: od 1.01.2027 i od 1.03.2027. Zmiana drugiego na kwartalną nie zaczyna się od początku
    kwartału, więc odmowa, a pierwszy wpis zostaje do 28.02.2027."""
    cfg, conn = spolka
    _ustal(cfg, conn, date(2027, 1, 1), "czynny")
    _ustal(cfg, conn, date(2027, 3, 1), "czynny")

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_spolki.popraw(
            cfg,
            conn,
            kontekst=kontekst_testowy("kartoteka statusu VAT: granica przy popraw"),
            obowiazuje_od=date(2027, 3, 1),
            status_vat="czynny",
            podstawa="zgłoszenie VAT-R",
            powod="zmiana metody bez granicy kwartału",
            czestotliwosc_jpk="kwartalna",
            metoda_kasowa=False,
        )

    assert blad.value.kod == "podatki.profil"
    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 4, 1)).wiersze == (
        ("2027-01-01", "2027-02-28", "czynny", "miesięczna", "nie"),
        ("2027-03-01", "nadal", "czynny", "miesięczna", "nie"),
    )


def test_sasiad_bez_odpowiedzi_nie_blokuje_granicy_kwartalu(spolka):
    """Wiersz sprzed 0480 zamknięty 28.02.2027 nie ma odpowiedzi. Kwartalny wpis od 1.03.2027 przechodzi: pusty sąsiad
    nie jest metodą, a inaczej zamknęłaby się droga uzupełnienia starego wiersza."""
    cfg, conn = spolka
    conn.execute(
        "INSERT INTO profil_vat_spolki (obowiazuje_od, obowiazuje_do, status_vat, podstawa) "
        "VALUES ('2027-01-01', '2027-02-28', 'czynny', 'zgłoszenie VAT-R')"
    )
    conn.commit()

    _ustal_od(cfg, conn, date(2027, 3, 1), czestotliwosc="kwartalna", kasowa=False)

    assert uslugi_vat_spolki.dane(cfg, conn, dzisiaj=date(2027, 4, 1)).wiersze == (
        ("2027-01-01", "2027-02-28", "czynny", "brak odpowiedzi", "brak odpowiedzi"),
        ("2027-03-01", "nadal", "czynny", "kwartalna", "nie"),
    )


def test_ustal_odmawia_wpisu_od_miesiaca_ze_zlozonym_jpk(spolka):
    """JPK za 2027-02 złożony. Wpis od 15.02.2027 odmawia (ten miesiąc niesie złożony plik), a od 1.03.2027 przechodzi."""
    cfg, conn = spolka
    _ustal(cfg, conn, date(2027, 1, 1), "czynny")
    _zlozony_jpk(conn, "JPK_V7M", "2027-02")

    with pytest.raises(PodatkiError) as blad:
        uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst_testowy("kartoteka statusu VAT: zwolnienie w rozliczonym miesiącu"),
            obowiazuje_od=date(2027, 2, 15),
            status_vat="zwolniony",
            podstawa="zwolnienie z art. 113",
        )
    assert blad.value.kod == "podatki.status_vat_spolki_rozliczony"
    assert _ile(conn, "profil_vat_spolki") == 1

    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("kartoteka statusu VAT: zwolnienie od nierozliczonego miesiąca"),
        obowiazuje_od=date(2027, 3, 1),
        status_vat="zwolniony",
        podstawa="zwolnienie z art. 113",
    )
    assert _ile(conn, "profil_vat_spolki") == 2
