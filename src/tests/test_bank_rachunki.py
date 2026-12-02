"""Testy `bank.rachunki` — walidacja IBAN (suma kontrolna ISO 7064
MOD 97-10) i surowy zapis do kartoteki `rachunek_bankowy` (migracja
0026)."""

from __future__ import annotations

import pytest

from eliczydlo.bank import rachunki
from eliczydlo.core import db

#: IBAN-y prawdziwie poprawne (suma kontrolna sprawdzona ręcznie, MOD 97
#: == 1) — jeden z nich to ten sam numer, który `test_bank_model.py`
#: używa jako `rachunek_wlasny` przykładowej pozycji wyciągu.
_IBAN_OK_1 = "PL61109010140000071219812874"
_IBAN_OK_2 = "PL51101000710000000000000077"
#: Ten sam numer co `_IBAN_OK_1`, ale z dwiema przestawionymi cyframi —
#: dokładnie klasa literówki, przed którą suma kontrolna ma chronić.
_IBAN_ZLA_SUMA = "PL02101000710000000000000099"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.mark.parametrize("iban", [_IBAN_OK_1, _IBAN_OK_2])
def test_waliduj_iban_akceptuje_poprawny_numer(iban):
    rachunki.waliduj_iban(iban)  # nie podnosi wyjątku


def test_waliduj_iban_akceptuje_numer_ze_spacjami_i_myslnikami():
    with_formatting = "PL61 1090-1014 0000-0712 1981 2874"
    rachunki.waliduj_iban(with_formatting)


def test_waliduj_iban_odrzuca_zla_sume_kontrolna():
    with pytest.raises(rachunki.RachunekBankowyError, match="sumy kontrolnej"):
        rachunki.waliduj_iban(_IBAN_ZLA_SUMA)


def test_waliduj_iban_odrzuca_zla_dlugosc_dla_polski():
    with pytest.raises(rachunki.RachunekBankowyError, match="28 znaków"):
        rachunki.waliduj_iban("PL6110901014000007121981287")  # 27 znaków


def test_waliduj_iban_odrzuca_zbyt_krotki_lancuch():
    with pytest.raises(rachunki.RachunekBankowyError, match="niepoprawną długość"):
        rachunki.waliduj_iban("PL123")


def test_waliduj_iban_odrzuca_brak_prefiksu_kraju():
    with pytest.raises(rachunki.RachunekBankowyError, match="postaci IBAN"):
        rachunki.waliduj_iban("12" + _IBAN_OK_1[2:])


def test_wstaw_rachunek_zapisuje_wiersz_i_zwraca_id(conn):
    rachunek_id = rachunki.wstaw_rachunek(
        conn,
        wlasciciel_typ="wlasny",
        wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa",
        iban=_IBAN_OK_1,
        nazwa_banku="mBank",
        waluta="PLN",
        zrodlo="recznie",
        domyslny=False,
    )
    conn.commit()

    wiersz = conn.execute(
        "SELECT wlasciciel_typ, wlasciciel_nip, wlasciciel_nazwa, iban, "
        "nazwa_banku, waluta, zrodlo, aktywny, domyslny "
        "FROM rachunek_bankowy WHERE id = ?",
        (rachunek_id,),
    ).fetchone()
    assert wiersz == ("wlasny", "1122003017", "Testowa", _IBAN_OK_1, "mBank", "PLN", "recznie", 1, 0)


def test_wstaw_rachunek_odrzuca_zly_iban_bez_zapisu(conn):
    with pytest.raises(rachunki.RachunekBankowyError):
        rachunki.wstaw_rachunek(
            conn,
            wlasciciel_typ="wlasny",
            wlasciciel_nip="1122003017",
            wlasciciel_nazwa="Testowa",
            iban=_IBAN_ZLA_SUMA,
            nazwa_banku=None,
            waluta="PLN",
            zrodlo="recznie",
            domyslny=False,
        )
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 0


def test_wstaw_rachunek_odrzuca_domyslny_na_rachunku_kontrahenta(conn):
    """Ten sam więz co CHECK w migracji 0026: domyślny może być
    wyłącznie rachunek WŁASNY."""
    with pytest.raises(rachunki.RachunekBankowyError, match="WŁASNY"):
        rachunki.wstaw_rachunek(
            conn,
            wlasciciel_typ="kontrahent",
            wlasciciel_nip="1111111111",
            wlasciciel_nazwa="Gmina Testowa",
            iban=_IBAN_OK_1,
            nazwa_banku=None,
            waluta="PLN",
            zrodlo="recznie",
            domyslny=True,
        )


def test_wstaw_rachunek_z_domyslny_zdejmuje_flage_ze_starego(conn):
    """Indeks częściowy `uq_rachunek_bankowy_domyslny` (migracja 0026)
    dopuszcza co najwyżej JEDEN wiersz z `domyslny=1` — druga wstawka z
    `domyslny=True` musi więc najpierw zdjąć flagę ze starego, inaczej
    SQLite odmówiłby `IntegrityError`-em zamiast po prostu przełączyć."""
    pierwszy = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=True,
    )
    drugi = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_2, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=True,
    )
    conn.commit()

    wiersze = conn.execute(
        "SELECT id, domyslny FROM rachunek_bankowy ORDER BY id"
    ).fetchall()
    assert wiersze == [(pierwszy, 0), (drugi, 1)]


def test_ustaw_domyslny_rachunek_przelacza_flage(conn):
    a = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=True,
    )
    b = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_2, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )

    rachunki.ustaw_domyslny_rachunek(conn, b)
    conn.commit()

    wiersze = dict(conn.execute("SELECT id, domyslny FROM rachunek_bankowy").fetchall())
    assert wiersze == {a: 0, b: 1}


def test_ustaw_domyslny_rachunek_odrzuca_rachunek_kontrahenta(conn):
    kontrahent_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="kontrahent", wlasciciel_nip="1111111111",
        wlasciciel_nazwa="Gmina Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    with pytest.raises(rachunki.RachunekBankowyError, match="WŁASNY"):
        rachunki.ustaw_domyslny_rachunek(conn, kontrahent_id)


def test_ustaw_domyslny_rachunek_odrzuca_nieistniejacy_id(conn):
    with pytest.raises(rachunki.RachunekBankowyError, match="Nie ma rachunku"):
        rachunki.ustaw_domyslny_rachunek(conn, 999)


def test_ustaw_domyslny_rachunek_odrzuca_nieaktywny(conn):
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    conn.execute(
        "UPDATE rachunek_bankowy SET aktywny = 0, powod_dezaktywacji = 'test' WHERE id = ?",
        (rachunek_id,),
    )
    with pytest.raises(rachunki.RachunekBankowyError, match="nieaktywny"):
        rachunki.ustaw_domyslny_rachunek(conn, rachunek_id)


def test_wstaw_rachunek_z_iban_juz_aktywnym_odmawia(conn):
    """IBAN musi być unikalny w całej tabeli (`uq_rachunek_bankowy_iban`,
    migracja 0026) — druga wstawka tego samego numeru, gdy pierwszy
    wiersz jest AKTYWNY, dostaje czytelny błąd, nie goły
    `IntegrityError`."""
    rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    with pytest.raises(rachunki.RachunekBankowyError, match="AKTYWNY"):
        rachunki.wstaw_rachunek(
            conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
            wlasciciel_nazwa="Testowa druga", iban=_IBAN_OK_1, nazwa_banku=None,
            waluta="PLN", zrodlo="recznie", domyslny=False,
        )


def test_wstaw_rachunek_z_iban_juz_nieaktywnym_reaktywuje_zamiast_dublowac(conn):
    """Realny przypadek: właściciel wraca do banku, z
    którego wcześniej wyszedł. Bez reaktywacji naiwny INSERT wpadłby na
    `uq_rachunek_bankowy_iban` i skończyłby `IntegrityError`, mimo że
    logicznie to nie jest duplikat, tylko powrót."""
    pierwszy_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Stara nazwa", iban=_IBAN_OK_1, nazwa_banku="Stary Bank",
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, pierwszy_id, powod="Zamknięty w banku")
    conn.commit()

    drugi_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Nowa nazwa", iban=_IBAN_OK_1, nazwa_banku="Nowy Bank",
        waluta="EUR", zrodlo="recznie", domyslny=False,
    )
    conn.commit()

    assert drugi_id == pierwszy_id
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 1
    wiersz = conn.execute(
        "SELECT wlasciciel_nazwa, nazwa_banku, waluta, aktywny, powod_dezaktywacji "
        "FROM rachunek_bankowy WHERE id = ?",
        (pierwszy_id,),
    ).fetchone()
    assert wiersz == ("Nowa nazwa", "Nowy Bank", "EUR", 1, None)


def test_wstaw_rachunek_reaktywacja_dziala_tez_ze_spacjami_w_iban(conn):
    """Reaktywacja musi trafić ten sam wiersz niezależnie od tego, czy
    IBAN jest wpisany ze spacjami/myślnikami — dokładnie tak, jak
    liczy to `iban_znormalizowany` (migracja 0026)."""
    pierwszy_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, pierwszy_id, powod="Zamknięty")
    conn.commit()

    sformatowany = "PL61 1090-1014 0000-0712 1981 2874"
    drugi_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=sformatowany, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    assert drugi_id == pierwszy_id


def test_dezaktywuj_rachunek_ustawia_nieaktywny_i_powod(conn):
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="kontrahent", wlasciciel_nip="1111111111",
        wlasciciel_nazwa="Gmina Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod="Kontrahent zmienił bank")
    conn.commit()

    wiersz = conn.execute(
        "SELECT aktywny, powod_dezaktywacji FROM rachunek_bankowy WHERE id = ?",
        (rachunek_id,),
    ).fetchone()
    assert wiersz == (0, "Kontrahent zmienił bank")


def test_dezaktywuj_rachunek_nigdy_nie_kasuje_wiersza(conn):
    """Reguła z migracji 0026, powtórzona wprost w zadaniu: rachunek
    się dezaktywuje, nie kasuje — bo migawka faktury (migracja 0027)
    niesie WYŁĄCZNIE IBAN, nazwa banku i właściciel żyją tylko tutaj."""
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="kontrahent", wlasciciel_nip="1111111111",
        wlasciciel_nazwa="Gmina Testowa", iban=_IBAN_OK_1, nazwa_banku="mBank",
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod="Zamknięty")
    conn.commit()

    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 1
    wiersz = conn.execute(
        "SELECT wlasciciel_nazwa, nazwa_banku FROM rachunek_bankowy WHERE id = ?",
        (rachunek_id,),
    ).fetchone()
    assert wiersz == ("Gmina Testowa", "mBank")


def test_dezaktywuj_rachunek_odrzuca_pusty_powod(conn):
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="kontrahent", wlasciciel_nip="1111111111",
        wlasciciel_nazwa="Gmina Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    with pytest.raises(rachunki.RachunekBankowyError, match="powod"):
        rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod="   ")


def test_dezaktywuj_rachunek_odrzuca_nieistniejacy_id(conn):
    with pytest.raises(rachunki.RachunekBankowyError, match="Nie ma rachunku"):
        rachunki.dezaktywuj_rachunek(conn, 999, powod="cokolwiek")


def test_dezaktywuj_rachunek_odrzuca_domyslny(conn):
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=True,
    )
    with pytest.raises(rachunki.RachunekBankowyError, match="domyślny"):
        rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod="Zamknięty")


def test_dezaktywuj_rachunek_jest_idempotentna(conn):
    """Dezaktywacja już nieaktywnego rachunku nie jest błędem — właściciel
    mógł zamknąć rachunek dawno, a powód dopisać dopiero teraz."""
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="kontrahent", wlasciciel_nip="1111111111",
        wlasciciel_nazwa="Gmina Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod="Pierwszy powod")
    rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod="Drugi powod")
    conn.commit()

    wiersz = conn.execute(
        "SELECT aktywny, powod_dezaktywacji FROM rachunek_bankowy WHERE id = ?",
        (rachunek_id,),
    ).fetchone()
    assert wiersz == (0, "Drugi powod")
