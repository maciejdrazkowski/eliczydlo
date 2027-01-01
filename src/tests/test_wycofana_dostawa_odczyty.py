"""Odczyty pomijające wycofaną dostawę art. 17 (filtr `anulowany_powod IS NULL`).

Licznik białej listy w `uslugi/kontrahenci.py` ma test dla wycofanej dostawy. Odczyty zwolnienia
(`naliczony_przed_utrata`, `_zakup_przed_utrata`) mają test z dostawą z czerwca, zapisaną przez bramkę tylko na czas
zapisu (`_dostawa_art17` w test_vat_utrata_cd.py). Pozostałe odczyty nie mają testu: dostawa art. 17 nie spełnia
ich warunków bez obejścia zapisu (termin z XML, wpis pojazdu, źródło KSeF, rozpięta płatność, rachunek z XML).
"""

from __future__ import annotations

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.uslugi import kontrahenci
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from tests.stare_fikstury import kontekst_testowy
from tests.test_vat_utrata_cd import (  # noqa: F401 (fixtury i pomocnicze)
    _dostawa_art17,
    _sprzedaz_utraty,
    cfg_conn,
    cfg_conn_kpir,
)
from tests.test_zakup_towaru_art17 import _dodaj, _wycofaj, cfg, conn  # noqa: F401 (fixtury)


def test_wycofana_dostawa_nie_liczy_sie_w_licznikach_bialej_listy(cfg, conn):
    """Pilnuje filtra `f.anulowany_powod IS NULL` w `liczniki_bialej_listy` (uslugi/kontrahenci.py).

    Dostawca z zagranicy nie ma polskiego NIP, więc jego dostawy licznik nie obejmuje (wykaz podatników VAT jej nie
    dotyczy). Żeby zmierzyć sam filtr wycofania, test wpisuje dostawie NIP wprost: wtedy 20 000,00 zł przekracza próg
    15 000 zł bez sprawdzenia rachunku i wlicza się do „niesprawdzone”, tak jak faktura PL z tego samego miesiąca.
    Ręcznie: przed wycofaniem (sprawdzone, ostrzeżenie, niesprawdzone) = (0, 0, 2); po wycofaniu (0, 0, 1).
    Bez filtra po wycofaniu wynik byłby (0, 0, 2), więc test jest wtedy czerwony."""
    dostawa = _dodaj(cfg, conn, kwota_netto="20000,00").faktura_zakupu_id
    conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip, "
        "data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, "
        "waluta, sciezka_xml, status_walidacji_xsd) "
        "VALUES (?, 'FZ/10', '1112223344', 'Dostawca Sp. z o.o.', '1122003017', '2026-10-07', '2026-10-07', "
        "'2026-10-07', '2026-10-07', '16260.16', '3739.84', '20000.00', 'PLN', 'x.xml', 'ok')",
        ("9999999999-20261007-ABCDEF123456-C3",),
    )
    conn.commit()
    assert kontrahenci.liczniki_bialej_listy(conn, okres="2026-10") == (0, 0, 1)
    conn.execute("UPDATE faktura_zakupu SET sprzedawca_nip = '1111111111' WHERE id = ?", (dostawa,))
    conn.commit()
    assert kontrahenci.liczniki_bialej_listy(conn, okres="2026-10") == (0, 0, 2)

    _wycofaj(cfg, conn, dostawa)

    assert kontrahenci.liczniki_bialej_listy(conn, okres="2026-10") == (0, 0, 1)


def test_wycofana_dostawa_z_czerwca_znika_z_listy_i_nie_przyjmuje_decyzji(cfg_conn_kpir, monkeypatch):
    """Dostawa art. 17 z obowiązkiem 10.06.2026 jest na liście „Do decyzji” (utrata 05.08). Po wycofaniu 03.11
    (storno w KPiR) nie ma jej w `naliczony_przed_utrata` i `ustaw_zwiazek_zakupu` odmawia: nie ma aktywnego wiersza
    rejestru. Pilnuje filtra `anulowany_powod IS NULL` w obu odczytach zwolnienia."""
    cfg, conn = cfg_conn_kpir
    _sprzedaz_utraty(conn)
    czerwiec = _dostawa_art17(
        cfg, conn, monkeypatch,
        numer_faktury="DE-0001", data_wystawienia="2026-06-10", data_wykonania="2026-06-10", data_zaplaty="",
    )
    assert [w.faktura_zakupu_id for w in uslugi_zwolnienie_vat.naliczony_przed_utrata(cfg, conn, 2026)] == [czerwiec]

    _wycofaj(cfg, conn, czerwiec)

    assert uslugi_zwolnienie_vat.naliczony_przed_utrata(cfg, conn, 2026) == ()
    with pytest.raises(NieprawidloweDaneError, match="nie ma aktywnego wiersza"):
        uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, conn, czerwiec, kontekst=kontekst_testowy("decyzja"))
    assert conn.execute("SELECT COUNT(*) FROM zakup_zwiazany_ze_sprzedaza").fetchone()[0] == 0
