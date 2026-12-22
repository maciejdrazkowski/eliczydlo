"""Poprawki po recenzji E011 i E013: pewność automatu przy KPiR i fakturze w walucie obcej, uzupełnienie różnicy
kursowej dla pary z automatu, profil CSV z konfiguracji i cena szablonu z trzema miejscami po przecinku.

Dane fikcyjne. Pomocnicy zapisu (faktura obca, pozycja wyciągu, różnice) są z `test_bank_roznice_kursowe`.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bank import csv_import
from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bledy import BankError, NieprawidloweDaneError
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.faktury.kartoteka import PozycjaKartoteki, wiersz_pozycji
from tests.test_bank_roznice_kursowe import (  # noqa: F401 — `conn` i `kurs_nbp` (autouse) to fixture, reszta to pomocnicy zapisu
    _faktura_sprzedazy_zagraniczna,
    _pozycja,
    _przypisanie,
    _roznice,
    conn,
    kurs_nbp,
)


def test_jdg_faktura_eur_i_wplyw_eur_z_numerem_idzie_do_rozstrzygniecia(conn):
    """JDG na KPiR: faktura 1000 EUR i wpływ 1000 EUR z numerem faktury w tytule. Automat nie przypisuje
    pozycji jako pewnej, bo bez kursu nie ma różnicy art. 24c. Pozycja zostaje do rozstrzygnięcia z kursem."""
    _faktura_sprzedazy_zagraniczna(conn, numer="FV/2026/1")
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-15", rachunek="PL1", opis="Zaplata FV/2026/1")

    raport = dop.dopasuj_wszystkie(conn, roznica_w_kpir=True)

    assert raport.dopasowane_automatycznie == ()
    assert [w.pozycja_id for w in raport.do_przejrzenia] == [pozycja_id]
    kandydat = raport.do_przejrzenia[0].kandydat
    assert kandydat is not None and kandydat.pewnosc == "niepewne"
    assert "kurs" in kandydat.powod
    assert _przypisanie(conn, pozycja_id) == (None, None)
    assert _roznice(conn) == []


def test_spolka_dopasowuje_fakture_eur_jak_dotad(conn):
    """Spółka na księgach handlowych: różnicę liczy domknięcie rozrachunków, więc automat zapisuje
    parę jak dotąd i nie odsyła jej do przejrzenia."""
    _faktura_sprzedazy_zagraniczna(conn, numer="FV/2026/1")
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-15", rachunek="PL1", opis="Zaplata FV/2026/1")

    raport = dop.dopasuj_wszystkie(conn, roznica_w_kpir=False)

    assert raport.dopasowane_automatycznie == (pozycja_id,)
    assert raport.do_przejrzenia == ()


def test_uzupelnienie_roznicy_dla_pary_z_automatu_ksieguje_raz_i_odmawia_powtorki(conn):
    """Para zapisana przez automat bez różnicy: uzupełnienie kursem księguje wiersz różnicy. Drugie
    uzupełnienie tej samej pozycji odmawia, bo różnica za tę zapłatę już jest."""
    faktura_id = _faktura_sprzedazy_zagraniczna(conn, numer="FV/2026/1")
    pozycja_id = _pozycja(conn, kwota="1000.00", data="2026-10-15", rachunek="PL1", opis="Zaplata FV/2026/1")
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = ?, pewnosc_dopasowania = 'pewne' WHERE id = ?",
        (faktura_id, pozycja_id),
    )
    conn.commit()

    dop.uzupelnij_roznice_kursowa(conn, pozycja_id, kurs_platnosci=Decimal("4.2500"))
    assert len(_roznice(conn)) == 1

    with pytest.raises(BankError) as blad:
        dop.uzupelnij_roznice_kursowa(conn, pozycja_id, kurs_platnosci=Decimal("4.2500"))
    assert blad.value.kod == "bank.roznica_juz_zaksiegowana"
    assert len(_roznice(conn)) == 1


def test_profil_z_konfiguracji_odmawia_naglowka_bez_nazwanej_kolumny():
    """Kolumna salda nazwana w configu jako „Saldo”, a w pliku „Saldo po”: profil z konfiguracji odmawia
    z nazwą brakującej kolumny, zamiast wczytać wyciąg bez salda."""
    profil = csv_import.profil_z_sekcji(
        {
            "kolumna_data_waluty": "Data",
            "kolumna_opis": "Opis",
            "kolumna_kwota": "Kwota",
            "kolumna_saldo_po": "Saldo",
            "separator": ";",
        }
    )

    with pytest.raises(NieprawidloweDaneError) as blad:
        csv_import.parsuj("Data;Opis;Kwota;Saldo po\n2026-10-01;Zaplata;-10,00;100,00\n", "x.csv", profil)

    assert blad.value.kod == "bank.csv_nieznany_naglowek"
    assert "Saldo" in str(blad.value)


def test_separator_dluzszy_niz_jeden_znak_odmawia_profilu_z_konfiguracji():
    with pytest.raises(NieprawidloweDaneError) as blad:
        csv_import.profil_z_sekcji(
            {"kolumna_data_waluty": "Data", "kolumna_opis": "Opis", "kolumna_kwota": "Kwota", "separator": ";;"}
        )
    assert blad.value.kod == "bank.csv_profil"


def test_cena_z_kropka_w_kartotece_zapisuje_sie_w_szablonie_jako_przecinek():
    """Cena 6,459 w kartotece to Decimal 6.459. Szablon czyta ją przez `parsuj_kwote`, które zapis z kropką
    bierze za tysiące, więc wiersz idzie z przecinkiem jak w formularzu. Wartość zostaje 6,459."""
    pozycja = PozycjaKartoteki(
        id=1,
        nazwa="Paliwo",
        jm="l",
        cena_netto=Decimal("6.459"),
        stawka_vat="23",
        zalacznik_15=False,
        towar_zal15=None,
        aktywna=True,
        utworzono_ts="2026-12-22T00:00:00Z",
        zaktualizowano_ts="2026-12-22T00:00:00Z",
    )

    wiersz = wiersz_pozycji(pozycja, "100")

    assert wiersz["cena_netto"] == "6,459"
    assert parsuj_kwote(wiersz["cena_netto"]) == Decimal("6.459")
