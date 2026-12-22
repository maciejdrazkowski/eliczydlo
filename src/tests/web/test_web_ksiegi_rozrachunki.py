"""Rozrachunki na stronie dziennika: otwarcie, ręczne rozliczenie wpłatą spoza wyciągu i cofnięcie.

Każdy POST woła te same adaptery co CLI `ksiegi rozrachunki` i okno. Testy sprawdzają skutek w bazie
(wiersz `rozrachunek`, wiersz `rozliczenie_rozrachunku`, liczba zapisów), nie tylko tekst odpowiedzi.

Kwoty liczone ręcznie: faktura 1230,00 zł = 123000 groszy na koncie 200.1122003017 (Wn), wpłata gotówką
1230,00 zł (Wn 130 = Ma 200.1122003017). Rozliczenie pełne: 123000 groszy, bez pozycji wyciągu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.ksiegi import dziennik
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, zasiej_ksiegi

ADRES = "/ksiegi/dziennik"
NIP_KONTRAHENTA = "1122003017"
TOKEN_OTWORZ = "token-rozrachunek-0a1b2c3d4e5f6071"
TOKEN_ROZLICZ = "token-rozrachunek-1b2c3d4e5f607182"
TOKEN_COFNIJ = "token-rozrachunek-2c3d4e5f60718293"


def _zapis_na_koncie(baza, dekret_id: int, konto: str) -> int:
    return int(baza.execute(
        "SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (dekret_id, konto)
    ).fetchone()[0])


def _faktura_i_wplata(ustawienia, baza) -> tuple[int, int, str]:
    """Faktura 1230,00 zł na koncie kontrahenta i wpłata gotówką 1230,00 zł. Zwraca
    (zapis faktury, zapis wpłaty, numer konta kontrahenta)."""
    zasiej_ksiegi(baza, ustawienia.cfg.firma_nip)
    konto = ksiegi_rozrachunki.zapewnij_konto_rozrachunkowe(
        baza, nip=NIP_KONTRAHENTA, obowiazuje_od=date(2026, 1, 1), konto_syntetyczne="200"
    )
    faktura = dziennik.zaksieguj(
        baza,
        data_operacji=date(2026, 6, 1),
        data_zaksiegowania=date(2026, 6, 1),
        opis="Faktura testowa",
        pozycje=[
            PozycjaDekretu(konto, "Wn", Decimal("1230.00")),
            PozycjaDekretu("700", "Ma", Decimal("1000.00")),
            PozycjaDekretu("221", "Ma", Decimal("230.00")),
        ],
    )
    wplata = dziennik.zaksieguj(
        baza,
        data_operacji=date(2026, 6, 20),
        data_zaksiegowania=date(2026, 6, 20),
        opis="Wpłata gotówką",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal("1230.00")),
            PozycjaDekretu(konto, "Ma", Decimal("1230.00")),
        ],
    )
    return _zapis_na_koncie(baza, faktura, konto), _zapis_na_koncie(baza, wplata, konto), konto


@pokrywa_mutacje("otworz_rozrachunek")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_otworz_rozrachunek_nazywa_zapis_z_terminem(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zapis_faktury, _zapis_wplaty, _konto = _faktura_i_wplata(ustawienia, baza_ksiegowa)

    odp = klient.post(
        f"{ADRES}/rozrachunki/otworz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "zapis": str(zapis_faktury), "termin": "2026-07-01"},
    )

    assert odp.status_code == 200
    assert "jest rozrachunkiem" in odp.text
    terminy = [r[0] for r in baza_ksiegowa.execute(
        "SELECT termin FROM rozrachunek WHERE zapis_id = ?", (zapis_faktury,)
    ).fetchall()]
    assert terminy == ["2026-07-01"]


@pokrywa_mutacje("otworz_rozrachunek")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_otworz_rozrachunek_bez_terminu_odmawia_bez_wiersza(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zapis_faktury, _zapis_wplaty, _konto = _faktura_i_wplata(ustawienia, baza_ksiegowa)

    odp = klient.post(
        f"{ADRES}/rozrachunki/otworz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "zapis": str(zapis_faktury), "termin": ""},
    )

    assert "Uzupełnij" in odp.text
    # Zasiew ksiąg zakłada własne rozrachunki, więc liczy się tylko wiersz dla zapisu tego testu.
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rozrachunek WHERE zapis_id = ?", (zapis_faktury,)).fetchone()[0] == 0


@pokrywa_mutacje("rozlicz_rozrachunek")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_rozlicz_wplata_gotowka_zdejmuje_cala_fakture_bez_wyciagu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zapis_faktury, zapis_wplaty, _konto = _faktura_i_wplata(ustawienia, baza_ksiegowa)
    rozrachunek_id = ksiegi_rozrachunki.otworz_rozrachunek(
        baza_ksiegowa, zapis_id=zapis_faktury, termin=date(2026, 7, 1)
    )

    odp = klient.post(
        f"{ADRES}/rozrachunki/rozlicz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_ROZLICZ,
            "rozrachunek": str(rozrachunek_id),
            "zapis": str(zapis_wplaty),
            "kwota": "",
        },
    )

    assert odp.status_code == 200
    assert "rozliczenie nr" in odp.text
    # 1230,00 zł = 123000 groszy: pełne rozliczenie, bez dowodu z wyciągu.
    rozliczenia = baza_ksiegowa.execute(
        "SELECT kwota_grosze, wyciag_pozycja_id FROM rozliczenie_rozrachunku WHERE rozrachunek_id = ?",
        (rozrachunek_id,),
    ).fetchall()
    assert [(r[0], r[1]) for r in rozliczenia] == [(123000, None)]


@pokrywa_mutacje("cofnij_rozliczenie")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_cofnij_rozliczenie_usuwa_powiazanie_i_nie_rusza_zapisow(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zapis_faktury, zapis_wplaty, _konto = _faktura_i_wplata(ustawienia, baza_ksiegowa)
    rozrachunek_id = ksiegi_rozrachunki.otworz_rozrachunek(
        baza_ksiegowa, zapis_id=zapis_faktury, termin=date(2026, 7, 1)
    )
    rozliczenie_id = ksiegi_rozrachunki.rozlicz(
        baza_ksiegowa, rozrachunek_id=rozrachunek_id, zapis_id=zapis_wplaty
    )
    zapisy_przed = baza_ksiegowa.execute("SELECT COUNT(*) FROM zapis").fetchone()[0]
    dekrety_przed = baza_ksiegowa.execute("SELECT COUNT(*) FROM dekret").fetchone()[0]

    odp = klient.post(
        f"{ADRES}/rozrachunki/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_COFNIJ, "rozliczenie": str(rozliczenie_id)},
    )

    assert odp.status_code == 200
    assert "cofnięte" in odp.text
    # Zasiew ksiąg zakłada własne rozliczenie, więc sprawdza się tylko to, które cofnięto.
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku WHERE id = ?", (rozliczenie_id,)).fetchone()[0] == 0
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zapis").fetchone()[0] == zapisy_przed
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety_przed


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_pokazuje_rozrachunki_i_zapisy_do_rozliczenia(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zapis_faktury, zapis_wplaty, _konto = _faktura_i_wplata(ustawienia, baza_ksiegowa)
    ksiegi_rozrachunki.otworz_rozrachunek(
        baza_ksiegowa, zapis_id=zapis_faktury, termin=date(2026, 7, 1)
    )

    strona = klient.get(ADRES).text

    assert "Rozrachunki" in strona
    assert "200.1122003017" in strona
    assert "2026-07-01" in strona
    # Zapis wpłaty jest w tabeli zapisów do rozliczenia z zostającą kwotą 1230,00.
    assert f">{zapis_wplaty}<" in strona
    assert "Rozlicz rozrachunek" in strona and "Cofnij rozliczenie" in strona
