"""Strona KPiR: korekta kosztu o VAT po utracie zwolnienia idzie tą samą funkcją co CLI i okno.

Bez utraty zwolnienia nie ma czego korygować: strona odmawia (400) i nie zapisuje wpisu.
Dodatni scenariusz (utrata zwolnienia, wpis w KPiR i komunikat) jest niżej, na fixturach z
`tests/test_kpir_korekta_vat_utrata.py`. Reguły usługi testuje tamten plik.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from tests.conftest import kontekst_testowy
from tests.test_kpir_korekta_vat_utrata import _wpisy_korekty, _zaksieguj_zakup_zwolniony
from tests.test_vat_utrata_cd import _scenariusz_utraty
from tests.web import dane_testowe
from tests.web.dane_faktur import liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "token-korekty-vat-0123456789abcdef"


@pokrywa_mutacje("korekta_vat_po_utracie")
def test_korekta_vat_bez_utraty_odmawia_i_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)

    strona = klient.get("/ksiega?rok=2026")
    assert strona.status_code == 200
    assert "Korekta VAT po utracie zwolnienia" in strona.text

    odp = klient.post(
        "/ksiega/korekta-vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"},
    )

    assert odp.status_code == 400, odp.text
    assert "Nie ma czego korygować" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE kol8_opis LIKE 'Korekta kosztu o VAT%'") == 0


@pokrywa_mutacje("korekta_vat_po_utracie")
def test_korekta_vat_po_utracie_zapisuje_wpis_i_pokazuje_kwoty(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    # Scenariusz z `test_korekta_bez_kosztow_w_miesiacu_daje_caly_vat_jako_przychod`: zakup z marca, netto 500,00 zł,
    # VAT 115,00 zł, zwiazek z decyzja o utracie w sierpniu. Korekta idzie za wrzesien: przychod 115,00 zł, koszty 0,00 zł.
    cfg = ustawienia.cfg
    kpir_model.zapisz_remanent_poczatkowy(baza_ksiegowa, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _scenariusz_utraty(baza_ksiegowa)
    z0 = _zaksieguj_zakup_zwolniony(cfg, baza_ksiegowa, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, baza_ksiegowa, z0, kontekst=kontekst_testowy("zakup z marca"))

    odp = klient.post(
        "/ksiega/korekta-vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"},
    )

    assert odp.status_code == 200, odp.text
    assert "Korekta kosztu o VAT zapisana za 2026-09" in odp.text
    assert "VAT 115,00 zł, koszty zmniejszone o 0,00 zł, przychód 115,00 zł." in odp.text
    assert "zł zł" not in odp.text
    wpisy = [(Decimal(przychod), Decimal(koszt)) for przychod, koszt in _wpisy_korekty(baza_ksiegowa, "2026-09")]
    assert wpisy == [(Decimal("115.00"), Decimal("0"))]
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE kol8_opis LIKE 'Korekta kosztu o VAT%'") == 1


@pokrywa_mutacje("korekta_vat_po_utracie")
def test_odmowa_zwalnia_token_i_ta_sama_korekta_po_utracie_zapisuje_jeden_wpis(
    klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    # Odmowa „nie ma czego korygować” pada przed zapisem, więc token zostaje zwolniony. Ten sam formularz z tym
    # samym tokenem po utracie zwolnienia ma zapisać jeden wpis, a nie oddać zapamiętaną odmowę.
    cfg = ustawienia.cfg
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"}

    odmowa = klient.post("/ksiega/korekta-vat", data=dane)

    assert odmowa.status_code == 400, odmowa.text
    assert "Nie ma czego korygować" in odmowa.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE kol8_opis LIKE 'Korekta kosztu o VAT%'") == 0

    kpir_model.zapisz_remanent_poczatkowy(baza_ksiegowa, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    _scenariusz_utraty(baza_ksiegowa)
    z0 = _zaksieguj_zakup_zwolniony(cfg, baza_ksiegowa, numer="F/Z0", wplyw="2026-03-10", netto="500.00", vat="115.00")
    uslugi_zwolnienie_vat.ustaw_zwiazek_zakupu(cfg, baza_ksiegowa, z0, kontekst=kontekst_testowy("zakup z marca"))

    poprawiona = klient.post("/ksiega/korekta-vat", data=dane)

    assert poprawiona.status_code == 200, poprawiona.text
    assert "Korekta kosztu o VAT zapisana za 2026-09" in poprawiona.text
    assert liczba(ustawienia, "SELECT count(*) FROM kpir_wpis WHERE kol8_opis LIKE 'Korekta kosztu o VAT%'") == 1
