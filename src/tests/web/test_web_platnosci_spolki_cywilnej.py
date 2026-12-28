"""Ekran „Płatności” (krok 6) spółki cywilnej na stronie: wiersz VAT spółki, bez PIT-36L, a zaliczki
wspólników jako informacja w tekście strony. Strona czyta tę samą funkcję co okno i CLI
(`klienci.polecenia.pobierz_platnosci_miesiaca`), więc liczby i zdania porównuje z nią.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import oznacz_profil_vat
from tests.web.pomocnicze_miesiaca import OKRES, kontekst, tekst_strony

#: Faktura 1000,00 netto i 230,00 VAT w `OKRES`, bez wpłat: do zapłaty 230,00 zł.
KWOTA_VAT = Decimal("230.00")
#: 25.10.2026 wypada w niedzielę, więc termin przechodzi na poniedziałek 26.10.2026.
TERMIN_VAT = "2026-10-26"
#: Mikrorachunek NIP 1122003017 policzony ręcznie: ciąg BBAN 101000712222112200301700 + 252100 (PL jako 2521, 00)
#: daje mod 97 = 19, więc cyfra kontrolna to 98 − 19 = 79. Formater ma własny test (test_podatki_mikrorachunek).
RACHUNEK_VAT = "PL79 1010 0071 2222 1122 0030 1700"


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_platnosci_spolki_cywilnej_vat_bez_pit_zaliczki_jako_informacja(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """VAT czynny (profil miesięczny i status w configu), faktura 2026-09 z 230,00 VAT. Spółka ma wtedy dokładnie
    jedną pozycję VAT z kwotą, terminem i mikrorachunkiem spółki, a ekran ją pokazuje. Piaskownica bez tego
    ustawienia ma status „niezarejestrowany”, pozycji nie ma, a stara asercja `<= {"vat"}` i tak przechodziła."""
    from eliczydlo.rejestr_vat import model as rv
    from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

    oznacz_profil_vat(baza_ksiegowa)
    ustawienia.cfg.dane_surowe.setdefault("dzialalnosc", {})["status_vat"] = "czynny"
    faktura_id = _dodaj_fakture_sprzedazy(baza_ksiegowa, numer="FV/2026/9")
    rv.zasilanie_sprzedaz(baza_ksiegowa, faktura_id)
    baza_ksiegowa.commit()

    # Bez deklaracji za poprzedni miesiąc program nie zgaduje P_39: zero wpisane jawnie, jak z deklaracji poza programem.
    uslugi_jpk.ustaw_nadwyzke_otwarcia(ustawienia.cfg, baza_ksiegowa, OKRES, "0", kontekst=kontekst())
    dane = polecenia.pobierz_platnosci_miesiaca(
        ustawienia.cfg, baza_ksiegowa, OKRES, kontekst=kontekst()
    )
    assert [p.rodzaj for p in dane.pozycje] == ["vat"]
    (vat,) = dane.pozycje
    assert vat.kwota == KWOTA_VAT
    assert vat.termin == TERMIN_VAT
    assert vat.rachunek == RACHUNEK_VAT

    # Spółka nie ma PIT-36L ani składki zdrowotnej: poza wierszem VAT nie ma żadnej pozycji.
    odp = klient.get(f"/platnosci?okres={OKRES}")
    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert "230,00 zł" in tekst
    assert TERMIN_VAT in tekst
    assert RACHUNEK_VAT in tekst
    assert "PIT-36L" not in tekst
    assert dane.informacje
    for zdanie in dane.informacje:
        assert zdanie in tekst
    assert "nie są policzone" in tekst
