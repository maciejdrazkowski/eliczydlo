"""Odczyty pomijające wycofaną dostawę art. 17 (filtr `anulowany_powod IS NULL`).

Tu jest test tylko dla odczytu, do którego dostawa art. 17 może realnie dojść: licznik białej listy w
`uslugi/kontrahenci.py`. Pozostałe odczyty z D3 nie mają testu, bo dostawa art. 17 nie może spełnić ich warunków
bez obejścia zapisu. Warunki są opisane w raporcie W68-recenzja-F.md.
"""

from __future__ import annotations

from eliczydlo.uslugi import kontrahenci
from tests.test_zakup_towaru_art17 import _dodaj, _wycofaj, cfg, conn  # noqa: F401 (fixtury)


def test_wycofana_dostawa_nie_liczy_sie_w_licznikach_bialej_listy(cfg, conn):
    """Pilnuje filtra `f.anulowany_powod IS NULL` w `liczniki_bialej_listy` (uslugi/kontrahenci.py).

    Dostawa art. 17 na 20 000,00 zł przekracza próg 15 000 zł i nie ma sprawdzenia rachunku, więc wlicza się do
    kategorii „niesprawdzone”. Niewycofana faktura PL z tego samego miesiąca też tam jest.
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
    assert kontrahenci.liczniki_bialej_listy(conn, okres="2026-10") == (0, 0, 2)

    _wycofaj(cfg, conn, dostawa)

    assert kontrahenci.liczniki_bialej_listy(conn, okres="2026-10") == (0, 0, 1)
