"""Źródło proporcji zakupu z częściowym odliczeniem (art. 90 ust. 4 i 8) przez usługę `korekty_vat`.

Zakup sprzed migracji 0407 ma wiersz bez źródła. Zapis bez źródła odmawia (`rejestr_vat.podstawa_brak`), więc w teście
pusty wiersz powstaje UPDATE-em po zapisie ze źródłem. Kwoty liczy się ręcznie w komentarzach, nie z funkcji testowanej.
"""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu

_NR_KSEF_A = "9999999999-20260905-ABCDEF123456-A1"
_NR_KSEF_B = "9999999999-20260905-ABCDEF123456-B2"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _zakup_bez_zrodla(conn, *, nr_ksef=_NR_KSEF_A, netto="1000.00", vat="230.00", data="2026-06-04") -> int:
    """Zakup 230 zł VAT przy proporcji 50 %, z pustym źródłem jak wiersz sprzed migracji 0407."""
    faktura = _dodaj_fakture_zakupu(conn, nr_ksef=nr_ksef, netto=netto, vat=vat, data=data, przyjecie_ksef=data)
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="art90"
    )
    conn.execute("UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL WHERE faktura_zakupu_id = ?", (faktura,))
    conn.commit()
    return faktura


def _sprzedaz_2026_proporcja_60(conn) -> None:
    # Sprzedaż 2026: 60 000 zł netto z prawem (VAT 13 800 zł) i 40 000 zł zwolnione: proporcja roku 60 %.
    faktura_op = _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "60000.00", "13800.00"),), data="2026-06-10")
    rv.zasilanie_sprzedaz(conn, faktura_op)
    faktura_zw = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("zw", "40000.00", "0.00"),), data="2026-07-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_zw)


def _wiersz(conn, faktura: int) -> dict:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)).fetchone()
    conn.row_factory = None
    return dict(wiersz)


def _podstawa(conn, faktura: int) -> str | None:
    return conn.execute(
        "SELECT podstawa_czesciowego FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()[0]


def _slady_uzupelnienia(conn) -> list:
    return [
        w
        for w in dziennik.wpisy(conn, encja="rejestr_vat_zakup")
        if w["operacja"] == "rejestr_vat_zakup_uzupelnij_podstawe"
    ]


def _uzupelnij(conn, faktura: int, podstawa: str) -> str:
    return korekty_vat.uzupelnij_zrodlo_proporcji(
        conn, faktura_zakupu_id=faktura, podstawa=podstawa, kontekst=kontekst_testowy()
    )


def _pojazd_50_szacunek_0_8(conn) -> int:
    # Zakup 2026, pojazd 50 %. Obrotu 2025 nie ma, więc proporcja art. 90 się nie liczy: szacunek z ust. 8 to 0,8.
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    korekty_vat.wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001",
        udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        rodzaj_wiersza="nabycie",
        kontekst=kontekst_testowy(),
        proporcja_szacunkowa=Decimal("0.8"),
    )
    return faktura


# --- uzupełnienie źródła zakupu bez źródła ---


def test_lista_pokazuje_zakup_bez_zrodla_a_nie_zakup_z_zrodlem(conn):
    bez_zrodla = _zakup_bez_zrodla(conn)
    z_zrodlem = _dodaj_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_B, netto="500.00", vat="115.00", data="2026-07-02", przyjecie_ksef="2026-07-02"
    )
    rv.zasilanie_zakup(
        conn, z_zrodlem, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="szacunek_ust8"
    )

    zakupy = korekty_vat.zakupy_bez_zrodla(conn)
    assert [z.faktura_zakupu_id for z in zakupy] == [bez_zrodla]
    assert zakupy[0].kwota_vat == Decimal("230.00")
    assert zakupy[0].proporcja == Decimal("0.5")
    zdania = korekty_vat.zdania_zakupow_bez_zrodla(conn)
    assert any(f"#{bez_zrodla}" in zdanie and "VAT 230" in zdanie for zdanie in zdania)
    assert not any(f"#{z_zrodlem}" in zdanie for zdanie in zdania)


def test_lista_bez_zakupow_bez_zrodla_mowi_brak(conn):
    assert korekty_vat.zdania_zakupow_bez_zrodla(conn) == (korekty_vat.ZDANIE_BRAKU_ZAKUPOW_BEZ_ZRODLA,)


def test_uzupelnienie_zmienia_tylko_zrodlo_i_zostawia_slad_w_dzienniku(conn):
    faktura = _zakup_bez_zrodla(conn)
    przed = _wiersz(conn, faktura)

    zdanie = _uzupelnij(conn, faktura, "art90")

    po = _wiersz(conn, faktura)
    assert przed["podstawa_czesciowego"] is None
    assert po["podstawa_czesciowego"] == "art90"
    bez_zrodla = lambda w: {k: v for k, v in w.items() if k != "podstawa_czesciowego"}  # noqa: E731
    assert bez_zrodla(po) == bez_zrodla(przed)
    assert len(_slady_uzupelnienia(conn)) == 1
    assert json.loads(_slady_uzupelnienia(conn)[0]["dane_po"]) == {"podstawa_czesciowego": "art90"}
    assert zdanie.startswith(f"Źródło proporcji zakupu #{faktura}")


def test_zapisanego_zrodla_nie_zmienia_ani_inne_ani_to_samo(conn):
    faktura = _zakup_bez_zrodla(conn)
    _uzupelnij(conn, faktura, "art90")

    for podstawa in ("szacunek_ust8", "art90"):
        with pytest.raises(VatJpkError) as blad:
            _uzupelnij(conn, faktura, podstawa)
        assert blad.value.kod == "rejestr_vat.podstawa_juz_jest"

    assert _podstawa(conn, faktura) == "art90"
    assert len(_slady_uzupelnienia(conn)) == 1


def test_podstawa_spoza_uzupelnianych_to_odmowa_bez_zapisu(conn):
    faktura = _zakup_bez_zrodla(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _uzupelnij(conn, faktura, "pojazd_86a")

    assert blad.value.kod == "korekty.zrodlo_nieobslugiwane"
    assert _podstawa(conn, faktura) is None
    assert _slady_uzupelnienia(conn) == []


def test_korekta_roczna_po_uzupelnieniu_zrodla_policzona_recznie(conn):
    oznacz_profil_vat(conn)
    # Zakup 2026: VAT 230 zł przy proporcji 50 %: odliczone 115 zł, nieodliczone 115 zł.
    # Proporcja roku 2026 to 60 %: nieodliczone 230 × 0,4 = 92 zł.
    # Korekta art. 91 ust. 1: 115 − 92 = +23 zł (odliczono więcej, niż wynika z proporcji roku).
    faktura = _zakup_bez_zrodla(conn)
    _sprzedaz_2026_proporcja_60(conn)

    # Bez źródła wiersz idzie do wyjaśnień, a nie do kwoty K_45.
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {}

    _uzupelnij(conn, faktura, "art90")

    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {faktura: Decimal("23.00")}
    _, zakup_styczen = korekty_vat.wiersze_okresu(conn, "2027-01")
    assert [w.kwoty for w in zakup_styczen] == [{"k_45": Decimal("23.00")}]


def test_uzupelnienie_art90_zdejmuje_nieznany_udzial_i_korekta_liczy_wiersz(conn):
    oznacz_profil_vat(conn)
    # Wiersz importu sprzed udziału pojazdu (migracja 0452): źródło art. 90 odpowiada, że to nie pojazd-50,
    # więc liczy się jak wyżej: 115 − 92 = +23 zł.
    faktura = _zakup_bez_zrodla(conn)
    conn.execute("UPDATE rejestr_vat_zakup SET udzial_pojazdu = 'nieznany' WHERE faktura_zakupu_id = ?", (faktura,))
    _sprzedaz_2026_proporcja_60(conn)

    _uzupelnij(conn, faktura, "art90")

    wynik = korekty_vat.korekty_roczne(conn, 2026)
    assert wynik.zakup == {faktura: Decimal("23.00")}
    assert wynik.nieznane == ()


def test_zlozony_jpk_nie_blokuje_uzupelnienia_i_mowi_o_korekcie_poza_programem(conn):
    oznacz_profil_vat(conn)
    faktura = _zakup_bez_zrodla(conn)
    _sprzedaz_2026_proporcja_60(conn)
    # JPK za styczeń 2027 (okres korekty rocznej za 2026) już złożony.
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, ?, 'przyjete', 'recznie')",
        ("2027-01", "2027-02-10"),
    )
    conn.commit()

    zdanie = _uzupelnij(conn, faktura, "art90")

    assert _podstawa(conn, faktura) == "art90"
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {faktura: Decimal("23.00")}
    assert "Za 2027-01 złożono już JPK" in zdanie
    assert "poza programem" in zdanie


# --- proporcja szacunkowa art. 90 ust. 8 przy pojeździe ---


def test_pojazd_50_proc_z_szacunkiem_zapisuje_iloczyn_udzialu_i_zrodlo(conn):
    oznacz_profil_vat(conn)
    faktura = _pojazd_50_szacunek_0_8(conn)

    prawo, proporcja, k_43, podstawa = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43, podstawa_czesciowego "
        "FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    # Odliczenie: 50 % × 0,8 = 0,4. VAT 230 zł × 0,4 = 92 zł w K_43.
    assert prawo == "czesciowe"
    assert Decimal(proporcja) == Decimal("0.4")
    assert Decimal(k_43) == Decimal("92.00")
    assert podstawa == "szacunek_ust8"
    assert korekty_vat.zdanie_pojazdu_vat(conn, faktura) == (
        f"Pojazd z faktury zakupu #{faktura}: udział 50 % VAT, prawo do odliczenia częściowe, "
        "proporcja 40 %, źródło: szacunek z art. 90 ust. 8 (podaje podatnik)."
    )


def test_korekta_roczna_pojazdu_z_szacunku_policzona_recznie(conn):
    oznacz_profil_vat(conn)
    faktura = _pojazd_50_szacunek_0_8(conn)
    _sprzedaz_2026_proporcja_60(conn)
    # Zakup: udział 50 % × 0,4 odliczenia → nieodliczone 230 × 0,6 = 138 zł.
    # Rok zakończony: udział 50 % × proporcja roku 0,6 = 0,3 → nieodliczone 230 × 0,7 = 161 zł.
    # Korekta art. 91 ust. 1: 138 − 161 = −23 zł (odliczono mniej, niż wynika z proporcji roku).
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {faktura: Decimal("-23.00")}


def test_szacunek_zly_poza_zakresem_to_odmowa_bez_zapisu(conn):
    _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    faktura = conn.execute("SELECT id FROM faktura_zakupu").fetchone()[0]

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wejscie_pojazdu(
            conn,
            faktura_zakupu_id=faktura,
            numer_pojazdu="WA00001",
            udzial_procent=50,
            ewidencja_przebiegu=False,
            przewoz_10_osob=False,
            srodek_trwaly=False,
            rodzaj_wiersza="nabycie",
            kontekst=kontekst_testowy(),
            proporcja_szacunkowa=Decimal("1.5"),
        )

    assert blad.value.kod == "korekty.szacunek_zly"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def _np_i_obok_zwolnionej_2026(conn) -> None:
    # 2026: 100 000 zł „np I” (K_11 bez K_12) i 100 000 zł zwolnione (K_10). Czy np I dałoby prawo w kraju, program
    # nie wie, więc proporcji za 2027 nie liczy. Proporcja roku nie istnieje, dopóki podatnik nie poda szacunku.
    rv.zasilanie_sprzedaz(
        conn, _dodaj_fakture_sprzedazy(conn, pozycje=(("np I", "100000.00", "0.00"),), data="2026-06-10")
    )
    rv.zasilanie_sprzedaz(
        conn, _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", pozycje=(("zw", "100000.00", "0.00"),), data="2026-07-10")
    )


def test_np_bez_wskazania_pojazd_bez_szacunku_odmawia_bez_wpisu(conn):
    oznacz_profil_vat(conn)
    _np_i_obok_zwolnionej_2026(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")

    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat.wejscie_pojazdu(
            conn,
            faktura_zakupu_id=faktura,
            numer_pojazdu="WA00001",
            udzial_procent=100,
            ewidencja_przebiegu=True,
            przewoz_10_osob=False,
            srodek_trwaly=False,
            rodzaj_wiersza="nabycie",
            kontekst=kontekst_testowy(),
        )

    assert blad.value.kod == "korekty.np_bez_wskazania"
    assert "np II" not in str(blad.value).replace("bez oznaczenia np II", "")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_pojazd").fetchone()[0] == 0


def test_np_bez_wskazania_pojazd_z_szacunkiem_zapisuje_zrodlo_szacunek(conn):
    # Pojazd 100 % z ewidencją na zakupie 2027 i szacunek 80 %: odlicza 230 zł × 0,8 = 184 zł, źródło to szacunek.
    oznacz_profil_vat(conn)
    _np_i_obok_zwolnionej_2026(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-03-10", przyjecie_ksef="2027-03-10")
    korekty_vat.wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001",
        udzial_procent=100,
        ewidencja_przebiegu=True,
        przewoz_10_osob=False,
        srodek_trwaly=False,
        rodzaj_wiersza="nabycie",
        kontekst=kontekst_testowy(),
        proporcja_szacunkowa=Decimal("0.8"),
    )

    prawo, proporcja, k_43, podstawa = conn.execute(
        "SELECT prawo_do_odliczenia, proporcja_odliczenia, k_43, podstawa_czesciowego "
        "FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura,),
    ).fetchone()
    assert prawo == "czesciowe"
    assert Decimal(proporcja) == Decimal("0.8")
    assert Decimal(k_43) == Decimal("184.00")
    assert podstawa == "szacunek_ust8"
