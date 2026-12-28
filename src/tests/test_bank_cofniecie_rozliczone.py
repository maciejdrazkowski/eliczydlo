"""Cofnięcie przypisania pozycji, która już weszła do ksiąg spółki (uwaga 7 recenzji).

Cofnięcie zdejmuje tylko przypisanie w wyciągu. Zapis rozliczenia w księgach zostaje, więc po cofnięciu
pozycja wyglądałaby na nierozliczoną, a wpłata księgowałaby się drugi raz. Stąd odmowa przed zapisem.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bledy import BankError
from eliczydlo.uslugi import bank_miesiac as bm
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import kontekst_testowy
from tests.test_uslugi_ksiegi_dokumenty import (  # noqa: F401 (fikstura spolka)
    _TERMIN,
    _wstaw_fakture_sprzedazy,
    _wstaw_fakture_zakupu,
    _wstaw_pozycje_wyciagu,
    spolka,
)


def test_cofniecie_odmawia_pozycji_rozliczonej_w_ksiegach(spolka):
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domkni\u0119cie z wyci\u0105gu"))
    rozliczen_przed = conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0]

    with pytest.raises(BankError) as blad:
        dop.cofnij_przypisanie(conn, pozycja_id)

    assert blad.value.kod == "bank.cofniecie_rozliczone"
    assert "ksiegi rozrachunki cofnij --rozliczenie" in str(blad.value)
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == (
        faktura_id
    )
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == rozliczen_przed


def test_rozdzial_wplaty_odmawia_pozycji_rozliczonej_w_ksiegach(spolka):
    """Rozdział to druga droga, która mogłaby zapisać tę samą wpłatę drugi raz: zdejmuje dług z wyciągu, a księgi już
    go zdjęły rozliczeniem. Pozycja z rozliczeniem nie może przejść przez `rozdziel_wplate`."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu"))
    # Domknięcie zapisało rozliczenie na tej pozycji i zostawiło FK. Zdejmujemy FK wprost, żeby odmowa była tą z
    # rozdziału (rozliczenie), a nie „pozycja już przypisana”.
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = NULL, pewnosc_dopasowania = 'niepewne' WHERE id = ?",
        (pozycja_id,),
    )
    conn.commit()

    with pytest.raises(BankError) as blad:
        dop.rozdziel_wplate(conn, pozycja_id, przydzialy=[(faktura_id, Decimal("1230.00"))])

    assert blad.value.kod == "bank.rozdzial_rozliczona"
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie").fetchone()[0] == 0


def test_rozdzial_wydatku_odmawia_pozycji_rozliczonej_w_ksiegach(spolka):
    """Rozdział wydatku na faktury zakupu zdjąłby dług z wyciągu, który księgi już zdjęły rozliczeniem. Pozycja z
    rozliczeniem nie może przejść przez `rozdziel_zaplate_zakupu`. Kwoty fikcyjne: faktura zakupu 1230,00 zł (1000,00
    netto + 230,00 VAT), wydatek -1230,00 zł, przydział 1230,00 zł."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_zakupu(conn)
    ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("dekretacja zakupu"),
        faktura_id=faktura_id,
        konto_kosztu="402",
        termin=_TERMIN,
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )
    kursor = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania) VALUES ('PL61109010140000071219812874', ?, '-1230.00', "
        "'Przelew za FZ 7/2027', 'wyciag.mt940', 'mt940', 'hash-rozdzial-zakupu-ksiegi', ?, 'pewne')",
        (_TERMIN.isoformat(), faktura_id),
    )
    pozycja_id = int(kursor.lastrowid or 0)
    conn.commit()
    wynik = ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(
        cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu")
    )
    assert [d.pozycja_id for d in wynik.domkniete] == [pozycja_id]
    # Zdejmujemy FK wprost, żeby odmowa była tą z rozdziału (rozliczenie), a nie „pozycja już przypisana”.
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_zakupu_id = NULL, pewnosc_dopasowania = 'niepewne' WHERE id = ?",
        (pozycja_id,),
    )
    conn.commit()

    with pytest.raises(BankError) as blad:
        dop.rozdziel_zaplate_zakupu(
            conn, pozycja_id, przydzialy=[(faktura_id, Decimal("1230.00"))]
        )

    assert blad.value.kod == "bank.rozdzial_rozliczona"
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup").fetchone()[0] == 0


def test_cofnij_przelew_odmawia_przypisania_rozliczonego_w_ksiegach_i_nic_nie_zmienia(spolka):
    """Ta sama odmowa przez listę przelewów miesiąca (`bank cofnij`): usługa wybiera czynność po stanie wyciągu,
    więc przypisanie rozliczone w księgach dociera do `cofnij_przypisanie` i odmawia bez zmian."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domkni\u0119cie z wyci\u0105gu"))
    rozliczen_przed = conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0]

    with pytest.raises(BankError) as blad:
        bm.cofnij_pozycje(cfg, conn, pozycja_id, kontekst=kontekst_testowy("cofni\u0119cie rozliczonej pozycji"))

    assert blad.value.kod == "bank.cofniecie_rozliczone"
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == (
        faktura_id
    )
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == rozliczen_przed
