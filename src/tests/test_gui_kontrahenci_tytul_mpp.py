"""Okno Kontrahenci, „Do zapłaty” (3.8): kolumny „Tytuł przelewu” i „Komunikat MPP”.

Okno pokazuje tekst z `uslugi.kontrahenci.do_zaplaty`, tej samej listy co CLI i strona. Test czyta
komórki tabeli i porównuje je z napisem złożonym z numeru faktury i numeru KSeF w bazie.
Faktura 18 450 zł brutto, więc jest na liście progu 15 000 zł.
"""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.screens.kontrahenci import EkranKontrahenci
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
from tests.test_gui_kontrahenci import (  # noqa: F401
    _odswiez_i_poczekaj,
    _zasiej_fakture_zakupu,
    watek_gotowy,
)


def _kolumna(tabela, tytul: str) -> int:
    naglowki = [tabela.horizontalHeaderItem(k).text() for k in range(tabela.columnCount())]
    return naglowki.index(tytul)


def test_do_zaplaty_pokazuje_tytul_przelewu_z_numerem_ksef_i_kolumne_mpp(
    qtbot, watek_gotowy, pomost_zadan, tmp_path
):
    cfg, watek = watek_gotowy
    id_faktury = _zasiej_fakture_zakupu(watek.conn, brutto="18450.00", numer="FZ/1")
    # P_18A = 1 czytany z XML faktury: netto 15 000,00 + VAT 23 % 3 450,00 = brutto 18 450,00.
    sciezka = tmp_path / "fz1.xml"
    sciezka.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<Faktura xmlns="http://crd.gov.pl/wzor/2025/06/25/13775/">'
        "<Fa><Adnotacje><P_18A>1</P_18A></Adnotacje></Fa></Faktura>",
        encoding="utf-8",
    )
    watek.conn.execute(
        "UPDATE faktura_zakupu SET netto = '15000.00', vat = '3450.00', sciezka_xml = ? WHERE id = ?",
        (str(sciezka), id_faktury),
    )
    watek.conn.commit()
    ekran = EkranKontrahenci(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    tabela = ekran._tabela_do_zaplaty
    assert tabela.rowCount() == 1
    tytul = tabela.item(0, _kolumna(tabela, "Tytuł przelewu")).text()
    assert tytul == "Za fakturę FZ/1; nr KSeF KSEF-FZ/1"
    # Ekran liczy listę na dzisiaj, więc zdanie porównuję z usługą na tę samą datę, a nie z
    # napisem na sztywno: wynik zależy od zegara (przed 1.01.2027 przepis „nie obowiązuje”).
    # Kolumna składa zdanie art. 108g z oznaczeniem progu i stanu sprawdzenia rachunku, tak jak lista. Faktura 18 450 zł
    # bez wpisu weryfikacji: „Powyżej 15 000 zł” i „brak pozytywnego sprawdzenia” są prawdziwe.
    zdanie = tabela.item(0, _kolumna(tabela, "Art. 108g")).text()
    platnosc = uslugi_kontrahenci.do_zaplaty(watek.conn, date.today())[0]
    assert zdanie == f"{platnosc.obowiazek_108g.zdanie} {platnosc.oznaczenie_sprawdzenia}"
    # Komunikat MPP (art. 108a ust. 3) z kwotą podatku, brutto, numerem NIP dostawcy. Od 1.01.2027 numer KSeF
    # zastępuje numer faktury, więc oczekiwany napis zależy od daty biegu.
    numer = "numer KSeF KSEF-FZ/1" if date.today() >= date(2027, 1, 1) else "numer faktury FZ/1"
    komunikat = tabela.item(0, _kolumna(tabela, "Komunikat MPP")).text()
    assert komunikat == (
        "komunikat MPP (art. 108a ust. 3 ustawy o VAT): kwota podatku 3450,00 zł; kwota brutto 18450,00 zł; "
        f"{numer}; NIP dostawcy 1111111111"
    )


def test_zaplata_nieustalona_nie_pisze_o_braku_numeru_ksef(qtbot, watek_gotowy, pomost_zadan):
    """Faktura 10 000 EUR z numerem KSeF, zapłacona 12 000 zł z rachunku w PLN bez kursu: zapłata nieustalona.
    Numer KSeF jest, więc kolumna nie mówi „brak numeru KSeF”, tylko że zapłaty nie ustalono."""
    cfg, watek = watek_gotowy
    fid = _zasiej_fakture_zakupu(watek.conn, brutto="10000.00", numer="FZ/EUR/1")
    watek.conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (fid,))
    watek.conn.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
             hash_pozycji, faktura_zakupu_id)
        VALUES ('RACHUNEK-TESTOWY-PLN', ?, '-12000.00', 'przelew', 'wyciag-fikcyjny.csv', 'csv',
                'h-eur-gui-1', ?)
        """,
        (date.today().isoformat(), fid),
    )
    watek.conn.commit()
    ekran = EkranKontrahenci(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    _odswiez_i_poczekaj(qtbot, pomost_zadan, ekran)

    tabela = ekran._tabela_do_zaplaty
    assert tabela.rowCount() == 1
    tytul = tabela.item(0, _kolumna(tabela, "Tytuł przelewu")).text()
    assert tytul == "nie ustalono zapłaty: tytuł przelewu nie jest podany"
