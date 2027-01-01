"""Oznaczenie rodzaju towar/usługa pozycji z załącznika nr 15 na wystawionej fakturze (`uslugi.faktury.ustaw_rodzaj_zal15`).

Próg kwartalnego JPK_V7K (art. 99 ust. 3a pkt 2 ustawy o VAT) liczy tylko towary, a program nie zgaduje rodzaju, więc
rodzaj zapisuje człowiek. Testy sprawdzają skutek w bazie i w dzienniku zdarzeń: zapis, zmianę z poprzednią wartością,
odmowy oraz to, że wiersz faktury i XML nie są ruszane przez odmowę.
"""

import json

import pytest

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.stare_fikstury import oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy


@pytest.fixture
def conn(tmp_path):
    """Migrowana baza z podmiotem, tak jak w `test_uslugi_jpk.py`."""
    polaczenie = db.polacz(tmp_path / "rodzaj.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _faktura(conn, *, zal15: bool = True, numer: str = "FV/2026/6") -> int:
    """Faktura z jedną pozycją netto 10 000,00 zł, VAT 23% = 2 300,00 zł (liczone ręcznie)."""
    fid = _dodaj_fakture_sprzedazy(conn, numer=numer, data="2026-06-10", pozycje=(("23", "10000.00", "2300.00"),))
    if zal15:
        conn.execute("UPDATE pozycja_faktury_sprzedazy SET zalacznik_15 = 1 WHERE faktura_id = ?", (fid,))
        conn.commit()
    return fid


def _rodzaj(conn, fid: int):
    return tuple(conn.execute("SELECT towar_zal15 FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (fid,)).fetchone())


def _wpisy_dziennika(conn, fid: int) -> list[tuple[str, object, object]]:
    wiersze = conn.execute(
        "SELECT operacja, dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'faktura_rodzaj_zal15' AND encja_id = ? ORDER BY id",
        (fid,),
    ).fetchall()
    return [
        (operacja, json.loads(przed) if przed else None, json.loads(po) if po else None)
        for operacja, przed, po in (tuple(w) for w in wiersze)
    ]


def test_towar_zapisany_w_pozycji_i_w_dzienniku_z_poprzednia_wartoscia(conn, kontekst):
    fid = _faktura(conn)
    uslugi_faktury.ustaw_rodzaj_zal15(conn, kontekst=kontekst, faktura_id=fid, lp=1, rodzaj="towar")

    assert _rodzaj(conn, fid) == (1,)
    assert _wpisy_dziennika(conn, fid) == [
        ("faktura_rodzaj_zal15", {"lp": 1, "towar_zal15": None}, {"lp": 1, "towar_zal15": "towar"}),
    ]


def test_zmiana_rodzaju_zapisuje_poprzednia_i_nowa_wartosc(conn, kontekst):
    """Najpierw towar, potem usługa: drugi wpis niesie poprzednie „towar” i nowe „usluga”, a wiersz ma 0."""
    fid = _faktura(conn)
    uslugi_faktury.ustaw_rodzaj_zal15(conn, kontekst=kontekst, faktura_id=fid, lp=1, rodzaj="towar")
    uslugi_faktury.ustaw_rodzaj_zal15(conn, kontekst=kontekst, faktura_id=fid, lp=1, rodzaj="usluga")

    assert _rodzaj(conn, fid) == (0,)
    assert _wpisy_dziennika(conn, fid)[1] == (
        "faktura_rodzaj_zal15",
        {"lp": 1, "towar_zal15": "towar"},
        {"lp": 1, "towar_zal15": "usluga"},
    )


def test_pozycja_bez_zalacznika_15_jest_odrzucona_bez_zapisu(conn, kontekst):
    fid = _faktura(conn, zal15=False)
    with pytest.raises(FakturyError) as info:
        uslugi_faktury.ustaw_rodzaj_zal15(conn, kontekst=kontekst, faktura_id=fid, lp=1, rodzaj="towar")

    assert info.value.kod == "faktury.zal15_bez_zalacznika"
    assert _rodzaj(conn, fid) == (None,)
    assert _wpisy_dziennika(conn, fid) == []


def test_rodzaj_spoza_towar_usluga_jest_odrzucony_bez_zapisu(conn, kontekst):
    fid = _faktura(conn)
    with pytest.raises(NieprawidloweDaneError) as info:
        uslugi_faktury.ustaw_rodzaj_zal15(conn, kontekst=kontekst, faktura_id=fid, lp=1, rodzaj="hurt")

    assert info.value.kod == "faktury.zal15_rodzaj"
    assert _rodzaj(conn, fid) == (None,)
    assert _wpisy_dziennika(conn, fid) == []


def test_faktura_niewystawiona_nie_dostaje_rodzaju(conn, kontekst):
    """Szkic (`robocza`) nie wchodzi do obrotu, więc jego rodzaj wpisuje się w formularzu, nie tym poleceniem."""
    fid = _faktura(conn)
    conn.execute("UPDATE faktura_sprzedazy SET status = 'robocza' WHERE id = ?", (fid,))
    conn.commit()
    with pytest.raises(FakturyError) as info:
        uslugi_faktury.ustaw_rodzaj_zal15(conn, kontekst=kontekst, faktura_id=fid, lp=1, rodzaj="towar")

    assert info.value.kod == "faktury.zal15_nie_wystawiona"
    assert _rodzaj(conn, fid) == (None,)
    assert _wpisy_dziennika(conn, fid) == []


def test_nieistniejaca_pozycja_jest_odrzucona(conn, kontekst):
    fid = _faktura(conn)
    with pytest.raises(NieprawidloweDaneError) as info:
        uslugi_faktury.ustaw_rodzaj_zal15(conn, kontekst=kontekst, faktura_id=fid, lp=7, rodzaj="towar")

    assert info.value.kod == "faktury.pozycja_brak"
    assert _rodzaj(conn, fid) == (None,)
