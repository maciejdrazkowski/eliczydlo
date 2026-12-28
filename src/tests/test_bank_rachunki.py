"""Testy `bank.rachunki` — walidacja IBAN (suma kontrolna ISO 7064
MOD 97-10) i surowy zapis do kartoteki `rachunek_bankowy` (migracja
0026)."""

from __future__ import annotations

import pytest

from eliczydlo.bank import rachunki
from eliczydlo.bledy import BankError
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
    with pytest.raises(BankError, match="sumy kontrolnej"):
        rachunki.waliduj_iban(_IBAN_ZLA_SUMA)


def test_waliduj_iban_odrzuca_zla_dlugosc_dla_polski():
    with pytest.raises(BankError, match="28 znaków") as exc:
        rachunki.waliduj_iban("PL6110901014000007121981287")  # 27 znaków
    assert exc.value.kod == "bank.rachunek_bankowy"


def test_waliduj_iban_odrzuca_zbyt_krotki_lancuch():
    with pytest.raises(BankError, match="niepoprawną długość"):
        rachunki.waliduj_iban("PL123")


def test_waliduj_iban_odrzuca_brak_prefiksu_kraju():
    with pytest.raises(BankError, match="postaci IBAN"):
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
    with pytest.raises(BankError):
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
    with pytest.raises(BankError, match="WŁASNY"):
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
    with pytest.raises(BankError, match="WŁASNY"):
        rachunki.ustaw_domyslny_rachunek(conn, kontrahent_id)


def test_ustaw_domyslny_rachunek_odrzuca_nieistniejacy_id(conn):
    with pytest.raises(BankError, match="Nie ma rachunku") as exc:
        rachunki.ustaw_domyslny_rachunek(conn, 999)
    assert exc.value.kod == "bank.rachunek_bankowy"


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
    with pytest.raises(BankError, match="nieaktywny"):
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
    with pytest.raises(BankError, match="AKTYWNY"):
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
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    conn.commit()

    assert drugi_id == pierwszy_id
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 1
    wiersz = conn.execute(
        "SELECT wlasciciel_nazwa, nazwa_banku, waluta, aktywny, powod_dezaktywacji "
        "FROM rachunek_bankowy WHERE id = ?",
        (pierwszy_id,),
    ).fetchone()
    assert wiersz == ("Nowa nazwa", "Nowy Bank", "PLN", 1, None)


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
    with pytest.raises(BankError, match="powod"):
        rachunki.dezaktywuj_rachunek(conn, rachunek_id, powod="   ")


def test_dezaktywuj_rachunek_odrzuca_nieistniejacy_id(conn):
    with pytest.raises(BankError, match="Nie ma rachunku"):
        rachunki.dezaktywuj_rachunek(conn, 999, powod="cokolwiek")


def test_dezaktywuj_rachunek_odrzuca_domyslny(conn):
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=True,
    )
    with pytest.raises(BankError, match="domyślny"):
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


def _pozycja_na_rachunku(conn, rachunek: str) -> None:
    """Pozycja wyciągu na rachunku: od tej chwili zmiana znanej waluty jest odmową."""
    conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, hash_pozycji) "
        "VALUES (?, '2026-09-01', '100.00', 'Wplata', 'wyciag.csv', 'csv', ?)",
        (rachunek, "test-" + rachunek),
    )
    conn.commit()


def test_reaktywacja_w_innej_walucie_z_pozycja_odmawia_i_nie_rusza_wiersza(conn):
    """Znana waluta nie zmienia się przy reaktywacji (C003#5), gdy rachunek ma już pozycje: dopasowania liczono
    w EUR. Rachunek EUR dodany ponownie w PLN nie może zostać rachunkiem PLN: odmowa, wiersz bez zmian."""
    pierwszy_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="EUR", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, pierwszy_id, powod="Zamknięty")
    conn.commit()
    _pozycja_na_rachunku(conn, _IBAN_OK_1)

    with pytest.raises(BankError, match="walutę EUR"):
        rachunki.wstaw_rachunek(
            conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
            wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
            waluta="PLN", zrodlo="recznie", domyslny=False,
        )
    conn.commit()

    wiersz = conn.execute(
        "SELECT waluta, aktywny FROM rachunek_bankowy WHERE id = ?", (pierwszy_id,)
    ).fetchone()
    assert wiersz == ("EUR", 0)


def test_reaktywacja_bez_pozycji_zmienia_znana_walute(conn):
    """Rachunek bez pozycji i wyciągu nie ma nic policzonego w swojej walucie, więc reaktywacja w innej walucie
    ją zmienia, zamiast zostawiać błędną walutę bez wyjścia."""
    pierwszy_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="EUR", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, pierwszy_id, powod="Zamknięty")
    conn.commit()

    drugi_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    conn.commit()

    assert drugi_id == pierwszy_id
    assert conn.execute(
        "SELECT waluta, aktywny FROM rachunek_bankowy WHERE id = ?", (pierwszy_id,)
    ).fetchone() == ("PLN", 1)


def _rachunek_w_walucie(conn, waluta: str | None) -> int:
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="EUR", zrodlo="recznie", domyslny=False,
    )
    conn.execute("UPDATE rachunek_bankowy SET waluta = ? WHERE id = ?", (waluta, rachunek_id))
    conn.commit()
    return rachunek_id


def _waluta_rachunku(conn, rachunek_id: int) -> str | None:
    return conn.execute("SELECT waluta FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)).fetchone()[0]


def test_ustaw_walute_bez_pozycji_zmienia_znana_walute(conn):
    rachunek_id = _rachunek_w_walucie(conn, "EUR")

    rachunki.ustaw_walute_rachunku(conn, rachunek_id, "PLN")

    assert _waluta_rachunku(conn, rachunek_id) == "PLN"


def test_ustaw_walute_z_pozycja_odmawia_i_nie_rusza_waluty(conn):
    rachunek_id = _rachunek_w_walucie(conn, "EUR")
    _pozycja_na_rachunku(conn, _IBAN_OK_1)

    with pytest.raises(BankError, match="ma już walutę EUR"):
        rachunki.ustaw_walute_rachunku(conn, rachunek_id, "PLN")

    assert _waluta_rachunku(conn, rachunek_id) == "EUR"


@pytest.mark.parametrize("rachunek_w_pozycji", [_IBAN_OK_1, "/PL61 1090 1014 0000 0712 1981 2874/PLN"])
def test_ustaw_walute_z_pozycja_zapisana_starym_parserem_odmawia(conn, rachunek_w_pozycji):
    # Pozycja zapisana surowym numerem z ukosnikiem albo walutą też liczy się jako pozycja tego rachunku.
    rachunek_id = _rachunek_w_walucie(conn, "EUR")
    _pozycja_na_rachunku(conn, rachunek_w_pozycji)

    with pytest.raises(BankError, match="ma już walutę EUR"):
        rachunki.ustaw_walute_rachunku(conn, rachunek_id, "PLN")


def test_ustaw_walute_z_wyciagiem_odmawia(conn):
    rachunek_id = _rachunek_w_walucie(conn, "EUR")
    conn.execute(
        "INSERT INTO bank_wyciag (rachunek_wlasny, numer, saldo_otwarcia, saldo_zamkniecia, data_otwarcia, "
        "data_zamkniecia, zrodlo_pliku, hash_wyciagu, waluta) "
        "VALUES (?, 'STMT0001', '0.00', '0.00', '2026-09-01', '2026-09-30', 'wyciag.sta', 'test-wyciag', 'EUR')",
        (_IBAN_OK_1,),
    )
    conn.commit()

    with pytest.raises(BankError, match="ma już walutę EUR"):
        rachunki.ustaw_walute_rachunku(conn, rachunek_id, "PLN")


def test_ustaw_ta_sama_walute_odmawia_bez_zmiany(conn):
    rachunek_id = _rachunek_w_walucie(conn, "EUR")

    with pytest.raises(BankError, match="nic do zmiany"):
        rachunki.ustaw_walute_rachunku(conn, rachunek_id, "EUR")


def test_ustaw_walute_brakujacej_zapisuje_ja_mimo_pozycji(conn):
    # Rachunek bez waluty nie miał nic policzonego w walucie, więc jej ustawienie jest zawsze dozwolone.
    rachunek_id = _rachunek_w_walucie(conn, None)
    _pozycja_na_rachunku(conn, _IBAN_OK_1)

    rachunki.ustaw_walute_rachunku(conn, rachunek_id, "EUR")

    assert _waluta_rachunku(conn, rachunek_id) == "EUR"


def _rachunek_vat(conn) -> int:
    return _rachunek_w_walucie(conn, "PLN")


def _flaga_vat(conn, rachunek_id: int) -> int:
    return conn.execute("SELECT rachunek_vat FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)).fetchone()[0]


def test_ustaw_rachunek_vat_zapisuje_flage_i_nie_rusza_pozycji(conn):
    """Flaga rachunku VAT idzie w obie strony, także przy rachunku z pozycją: od niej zależy tylko konto kolejnych
    zapisów (131 zamiast 130), a dopasowań nie przelicza."""
    rachunek_id = _rachunek_vat(conn)
    _pozycja_na_rachunku(conn, _IBAN_OK_1)
    assert _flaga_vat(conn, rachunek_id) == 0

    rachunki.ustaw_rachunek_vat(conn, rachunek_id, True)
    assert _flaga_vat(conn, rachunek_id) == 1

    rachunki.ustaw_rachunek_vat(conn, rachunek_id, False)
    assert _flaga_vat(conn, rachunek_id) == 0


def test_ustaw_rachunek_vat_ta_sama_wartosc_odmawia(conn):
    rachunek_id = _rachunek_vat(conn)

    with pytest.raises(BankError, match="nic do zmiany"):
        rachunki.ustaw_rachunek_vat(conn, rachunek_id, False)
    assert _flaga_vat(conn, rachunek_id) == 0


def test_ustaw_rachunek_vat_dezaktywowanego_i_obcego_odmawia(conn):
    rachunek_id = _rachunek_vat(conn)
    conn.execute("UPDATE rachunek_bankowy SET aktywny = 0, powod_dezaktywacji = 'test' WHERE id = ?", (rachunek_id,))
    conn.commit()
    with pytest.raises(BankError, match="dezaktywowany"):
        rachunki.ustaw_rachunek_vat(conn, rachunek_id, True)

    kontrahent = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="kontrahent", wlasciciel_nip="1122003017", wlasciciel_nazwa="Dostawca",
        iban=_IBAN_OK_1, nazwa_banku=None, waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    with pytest.raises(BankError, match="nie jest rachunkiem WŁASNYM"):
        rachunki.ustaw_rachunek_vat(conn, kontrahent, True)


def test_ustaw_rachunek_vat_nieistniejacego_odmawia(conn):
    with pytest.raises(BankError, match="Nie ma rachunku bankowego"):
        rachunki.ustaw_rachunek_vat(conn, 999999, True)


def test_reaktywacja_ustawia_walute_nieznana_zamiast_zgadywac(conn):
    """Waluta NULL (rachunek z wyciągu CSV) jest nieznana, nie PLN: reaktywacja podaje ją jawnie."""
    pierwszy_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, pierwszy_id, powod="Zamknięty")
    conn.execute("UPDATE rachunek_bankowy SET waluta = NULL WHERE id = ?", (pierwszy_id,))
    conn.commit()

    drugi_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="EUR", zrodlo="recznie", domyslny=False,
    )
    conn.commit()

    assert drugi_id == pierwszy_id
    assert conn.execute(
        "SELECT waluta FROM rachunek_bankowy WHERE id = ?", (pierwszy_id,)
    ).fetchone() == ("EUR",)


#: Ten sam numer co `_IBAN_OK_1`, ale ze spacjami niełamliwymi, jak wkleja się je ze strony banku.
_IBAN_Z_NBSP = "PL61\u00a01090\u00a01014\u00a00000\u00a00712\u00a01981\u00a02874"


def test_wstaw_rachunek_zapisuje_iban_w_postaci_kanonicznej(conn):
    """Kartoteka trzyma same litery i cyfry (C003#6). Klucz dopasowania bez prefiksu PL to 26 cyfr."""
    rachunek_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_Z_NBSP, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    conn.commit()

    wiersz = conn.execute(
        "SELECT iban, iban_znormalizowany FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)
    ).fetchone()
    assert wiersz == (_IBAN_OK_1, "61109010140000071219812874")


def test_wstaw_rachunek_z_iban_ze_spacja_niełamliwa_trafia_w_ten_sam_wiersz(conn):
    """Ten sam rachunek wpisany drugi raz ze spacją niełamliwą to powrót, nie drugi wiersz (C003#6)."""
    pierwszy_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    rachunki.dezaktywuj_rachunek(conn, pierwszy_id, powod="Zamknięty")
    conn.commit()

    drugi_id = rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_Z_NBSP, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    conn.commit()

    assert drugi_id == pierwszy_id
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 1


def test_wstaw_rachunek_odmawia_drugiego_aktywnego_z_inna_postacia_iban(conn):
    """Aktywny rachunek nie dubluje się, nawet gdy drugi zapis ma spacje niełamliwe (C003#6)."""
    rachunki.wstaw_rachunek(
        conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
        wlasciciel_nazwa="Testowa", iban=_IBAN_OK_1, nazwa_banku=None,
        waluta="PLN", zrodlo="recznie", domyslny=False,
    )
    with pytest.raises(BankError, match="AKTYWNY"):
        rachunki.wstaw_rachunek(
            conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
            wlasciciel_nazwa="Testowa", iban=_IBAN_Z_NBSP, nazwa_banku=None,
            waluta="PLN", zrodlo="recznie", domyslny=False,
        )


def test_wstaw_rachunek_odrzuca_znak_spoza_liter_i_cyfr_bez_zapisu(conn):
    """Ukośnik nie jest spacją ani myślnikiem: odmowa, a nie cicha zamiana na poprawny numer (C003#6)."""
    with pytest.raises(BankError, match="spoza liter i cyfr"):
        rachunki.wstaw_rachunek(
            conn, wlasciciel_typ="wlasny", wlasciciel_nip="1122003017",
            wlasciciel_nazwa="Testowa", iban="PL61/" + _IBAN_OK_1[4:], nazwa_banku=None,
            waluta="PLN", zrodlo="recznie", domyslny=False,
        )
    assert conn.execute("SELECT COUNT(*) FROM rachunek_bankowy").fetchone()[0] == 0


def test_kanoniczny_iban_odrzuca_znak_ktory_upper_zamienia_w_ascii():
    """`ß`.upper() daje `SS`, więc walidacja musi iść przed `upper()`, inaczej znak przepisałby się po cichu (C003#6)."""
    with pytest.raises(BankError, match="spoza liter i cyfr"):
        rachunki.kanoniczny_iban("PLß1090101400000712198128")
