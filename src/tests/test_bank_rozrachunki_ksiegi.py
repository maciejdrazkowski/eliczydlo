"""Pokrycie faktury walutowej zapłaconej złotówkami w księgach spółki (uwaga 9 recenzji W53).

Księgi handlowe zamykają rozrachunek kwotą w złotych, a różnicę kursową liczą przy domknięciu. Bank nie zna
więc kwoty w walucie faktury. Gdy rozrachunek jest zamknięty w księgach w całości, faktura jest opłacona
i nie wraca na listę nieopłaconych. Gdy domknięcia w księgach nie ma, należność zostaje na liście z uwagą.

Liczby: faktura brutto 1230,00 zł, wpłata 1230,00 zł z rachunku w złotych. Fakturę dekretuje fixture spółki
w złotych, więc walutę ustawiamy na EUR po dekretacji. Test sprawdza logikę pokrycia w banku, a nie kurs.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.bank import rozrachunki
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.stare_fikstury import kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.test_uslugi_ksiegi_dokumenty import (  # noqa: F401 (fikstura spolka)
    _TERMIN,
    _wstaw_fakture_sprzedazy,
    _wstaw_pozycje_wyciagu,
    spolka,
)

_DZIEN_KONTROLNY = date(2027, 3, 31)


def _rachunek_zlotowy(conn) -> None:
    wstaw_rachunek_wlasny_domyslny(conn)
    conn.execute("UPDATE rachunek_bankowy SET waluta = 'PLN' WHERE domyslny = 1")
    conn.commit()


def test_faktura_walutowa_zamknieta_w_ksiegach_zlotowkami_jest_oplacona(spolka):
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    _rachunek_zlotowy(conn)
    _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu"))
    conn.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.commit()

    raport = rozrachunki.zbuduj_raport(conn, _DZIEN_KONTROLNY)

    assert raport.nieoplacone_faktury == ()


def test_faktura_walutowa_zaplacona_zlotowkami_bez_domkniecia_zostaje_z_uwaga(spolka):
    """Wpłata 1230,00 zł z rachunku w złotych, bez rozliczenia w księgach i bez różnicy kursowej: nie wiadomo,
    ile wpłata pokryła w walucie faktury. Należność 1230,00 zł zostaje na liście z uwagą, a nie znika."""
    _cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    _rachunek_zlotowy(conn)
    _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    conn.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE id = ?", (faktura_id,))
    conn.commit()

    raport = rozrachunki.zbuduj_raport(conn, _DZIEN_KONTROLNY)

    assert [(f.numer, f.do_zaplaty) for f in raport.nieoplacone_faktury] == [("FV/2027/1", Decimal("1230.00"))]
    assert raport.nieoplacone_faktury[0].uwaga_pokrycia is not None
    assert "bez kwoty w walucie faktury" in raport.nieoplacone_faktury[0].uwaga_pokrycia
