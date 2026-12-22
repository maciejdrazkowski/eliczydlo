"""Źródło proporcji zakupu z częściowym odliczeniem (art. 90 ust. 4 i 8) przez usługę `korekty_vat`.

Zakup sprzed migracji 0407 ma wiersz bez źródła. Zapis bez źródła odmawia (`rejestr_vat.podstawa_brak`), więc w teście
pusty wiersz powstaje UPDATE-em po zapisie ze źródłem. Kwoty liczy się ręcznie w komentarzach, nie z funkcji testowanej.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.klienci import polecenia
from eliczydlo.kpir import srodki_trwale
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import korekty_vat
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy, _dodaj_fakture_zakupu
from tests.test_uslugi_skrzynka import cfg  # noqa: F401 (fikstura konfiguracji dla adaptera okna)

_NR_KSEF_A = "9999999999-20260905-ABCDEF123456-A1"
_NR_KSEF_B = "9999999999-20260905-ABCDEF123456-B2"


@pytest.fixture(autouse=True)
def _bez_terminu_platnosci(monkeypatch):
    # Zakupy w tych testach mają w `sciezka_xml` ślepy wpis `x.xml`, którego plik nie istnieje. Bez stubu program
    # czytałby z niego płatności i terminy: przy zakupie sprzed okna odczyt płatności odmawia całego okresu, a to
    # nie jest scenariusz tych testów. Stub mówi tyle, co dokument bez terminu i bez zapłaty w XML: zapłaty idą
    # tylko z ewidencji, a dokument bez terminu nie daje korekty art. 89b.
    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_zakupu_z_xml", lambda _conn, _id: None)
    monkeypatch.setattr(faktury_odtworz, "zaplaty_zakupu_z_xml", lambda _conn, _id, _brutto: [])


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


def test_podstawa_spoza_kodow_programu_to_odmowa_bez_zapisu(conn):
    faktura = _zakup_bez_zrodla(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _uzupelnij(conn, faktura, "inne")

    assert blad.value.kod == "korekty.zrodlo_nieobslugiwane"
    assert _podstawa(conn, faktura) is None
    assert _slady_uzupelnienia(conn) == []


def test_pojazd_86a_uzupelniony_daje_wyjasnienie_a_nie_k45(conn):
    oznacz_profil_vat(conn)
    # Zakup 2026: VAT 230 zł, proporcja 50 %. Źródło pojazd_86a wpisane tą drogą nie daje udziału pojazdu przy wierszu
    # (`udzial_pojazdu` puste), więc korekta roczna go nie bierze, a wiersz idzie do wyjaśnień w 01.2027.
    # Z przepisu to nie jest oczywiste: art. 86a ust. 1 daje 50 % VAT (115 zł) jako podatek naliczony, a art. 90 i art. 91
    # ust. 1 stosują proporcję do tej kwoty. Jeżeli 50 % wiersza to sam udział pojazdu przy proporcji wstępnej 100 %, to przy
    # proporcji roku 60 % odliczenie wynosi 115 × 0,6 = 69 zł, czyli korekta −46 zł. Wiersz bez udziału nie mówi, czy tak
    # jest, więc program tej kwoty nie liczy; rozstrzygnięcie należy do właściciela.
    faktura = _zakup_bez_zrodla(conn)
    _sprzedaz_2026_proporcja_60(conn)

    zdanie = _uzupelnij(conn, faktura, "pojazd_86a")

    assert _podstawa(conn, faktura) == "pojazd_86a"
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {}
    _, zakup_styczen = korekty_vat.wiersze_okresu(conn, "2027-01")
    assert zakup_styczen == ()
    # Udział pojazdu nieznany: nie wiadomo, czy korekta jest zerem, więc pozycja zostaje.
    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2027-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("pojazd_86a_bez_wiersza", faktura, Decimal("230.00"))
    ]
    assert "trafia do wyjaśnień" in zdanie
    assert not any(f"#{faktura}" in zdanie_listy for zdanie_listy in korekty_vat.zdania_zakupow_bez_zrodla(conn))


def test_prewspolczynnik_idzie_do_wyjasnien_tylko_w_okresie_korekty(conn):
    oznacz_profil_vat(conn)
    # Zakup 2026: VAT 230 zł, proporcja 50 % z prewspółczynnika art. 86 ust. 2a. Program nie liczy korekty z art. 90c,
    # więc w 01.2027 jest pozycja do wyjaśnienia na 230 zł, a w następnych okresach już nie.
    faktura = _zakup_bez_zrodla(conn)
    _sprzedaz_2026_proporcja_60(conn)

    zdanie = _uzupelnij(conn, faktura, "prewspolczynnik_86_2a")

    assert _podstawa(conn, faktura) == "prewspolczynnik_86_2a"
    assert "w okresie korekty rocznej 2027-01" in zdanie
    assert "po tym okresie nie wraca" in zdanie
    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {}
    styczen = list(korekty_vat.wyjasnienia_okresu(conn, "2027-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in styczen] == [("podstawa_nieznana", faktura, Decimal("230.00"))]
    assert "art. 86 ust. 2a" in styczen[0].powod
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2027-02")) == []
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2028-01")) == []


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
        f"Pojazd z faktury zakupu #{faktura}: udział 50 % VAT, odliczenie 40 % "
        "(udział × proporcja art. 90 80 %), źródło: szacunek z art. 90 ust. 8 (podaje podatnik)."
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


# --- korekta z proporcji środka trwałego (K_44, art. 91 ust. 1–3 w związku z ust. 2) ---


def _srodek_bez_danych(conn, *, netto: str, vat: str, proporcja: str = "0.6") -> int:
    """Środek trwały z częściowym odliczeniem i źródłem art. 90 ust. 4, bez danych oddania (rok, rodzaj)."""
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_A, netto=netto, vat=vat, data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(
        conn,
        faktura,
        prawo_do_odliczenia="czesciowe",
        proporcja=Decimal(proporcja),
        podstawa_czesciowego="art90",
        srodek_trwaly=True,
    )
    conn.commit()
    return faktura


def _zapisz_dane(conn, faktura: int, *, rok: int | None = None, miesiac: int | None = None, nieruchomosc=None) -> None:
    korekty_vat.zapisz_dane_srodka(
        conn,
        faktura_zakupu_id=faktura,
        rok_oddania=rok,
        miesiac_oddania=miesiac,
        nieruchomosc=nieruchomosc,
        kontekst=kontekst_testowy(),
    )


def _srodek_z_proporcja(
    conn, *, netto: str, vat: str, rok_oddania: int | None = 2026, nieruchomosc: bool | None = False, proporcja: str = "0.6"
) -> int:
    """Środek z częściowym odliczeniem i wpisanymi danymi oddania. Bez `rok_oddania` zostaje bez danych: wtedy program
    ma pozycję do wyjaśnienia."""
    faktura = _srodek_bez_danych(conn, netto=netto, vat=vat, proporcja=proporcja)
    if rok_oddania is not None:
        _zapisz_dane(conn, faktura, rok=rok_oddania, nieruchomosc=nieruchomosc)
    return faktura


def _sprzedaz_proporcja(conn, rok: int, procent: int) -> None:
    """Sprzedaż roku `rok` na 100 000 zł netto: `procent` % z prawem do odliczenia (23 %), reszta zwolniona.
    Proporcja roku wychodzi dokładnie `procent` %."""
    if procent > 0:
        faktura = _dodaj_fakture_sprzedazy(
            conn, numer=f"FV/{rok}/1", pozycje=(("23", f"{procent * 1000}.00", f"{procent * 230}.00"),), data=f"{rok}-06-10"
        )
        rv.zasilanie_sprzedaz(conn, faktura)
    if procent < 100:
        faktura = _dodaj_fakture_sprzedazy(
            conn,
            numer=f"FV/{rok}/2",
            pozycje=(("zw", f"{(100 - procent) * 1000}.00", "0.00"),),
            data=f"{rok}-07-10",
        )
        rv.zasilanie_sprzedaz(conn, faktura)


def _sprzedaz_2026_proporcja_80(conn) -> None:
    # Sprzedaż 2026: 80 000 zł netto z prawem (VAT 18 400 zł) i 20 000 zł zwolnione: proporcja roku 80 %.
    faktura_op = _dodaj_fakture_sprzedazy(conn, pozycje=(("23", "80000.00", "18400.00"),), data="2026-06-10")
    rv.zasilanie_sprzedaz(conn, faktura_op)
    faktura_zw = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/2", pozycje=(("zw", "20000.00", "0.00"),), data="2026-07-10"
    )
    rv.zasilanie_sprzedaz(conn, faktura_zw)


def _k44_w_okresie(conn, okres: str) -> list[Decimal]:
    _, zakup = korekty_vat.wiersze_okresu(conn, okres)
    return [w.kwoty["k_44"] for w in zakup if "k_44" in w.kwoty]


def test_komputer_do_15000_korekta_z_proporcji_roku_raz_w_k44(conn):
    # Komputer: 5 000 zł netto, VAT 1 150 zł, proporcja zakupu 60 %, rok oddania 2026 zakończony proporcją 80 %.
    # Nieodliczony VAT: 1 150 × 0,4 = 460 zł przy 60 %, 1 150 × 0,2 = 230 zł przy 80 %. Korekta +460 − 230 = +230 zł.
    # Wartość początkowa 5 000 + 460 = 5 460 zł nie przekracza 15 000 zł, więc jedna korekta w 01.2027.
    oznacz_profil_vat(conn)
    _srodek_z_proporcja(conn, netto="5000.00", vat="1150.00", nieruchomosc=None)
    _sprzedaz_2026_proporcja_80(conn)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("230.00")]
    assert _k44_w_okresie(conn, "2027-02") == []
    assert _k44_w_okresie(conn, "2028-01") == []


def test_srodek_powyzej_15000_korekta_z_proporcji_rozlozona_na_piec_lat_po_460(conn):
    # Środek 50 000 zł netto, VAT 11 500 zł. Wartość początkowa 50 000 + 4 600 = 54 600 zł > 15 000 zł.
    # Nieodliczony VAT: 11 500 × 0,4 = 4 600 zł przy 60 %, 11 500 × 0,2 = 2 300 zł przy 80 %: korekta +2 300 zł.
    # Nieruchomość nie: 5 lat od 2026, 2 300 / 5 = 460 zł w pierwszym okresie każdego roku 2027–2031. Każdy rok
    # 2026–2030 ma własną proporcję (80 %), bo korekta za rok liczy się z proporcji tego roku.
    oznacz_profil_vat(conn)
    _srodek_z_proporcja(conn, netto="50000.00", vat="11500.00")
    for rok in range(2026, 2031):
        _sprzedaz_proporcja(conn, rok, 80)

    for rok in range(2027, 2032):
        assert _k44_w_okresie(conn, f"{rok}-01") == [Decimal("460.00")]
    assert _k44_w_okresie(conn, "2026-01") == []
    assert _k44_w_okresie(conn, "2032-01") == []


def test_srodek_bez_danych_oddania_to_pozycja_do_wyjasnien_a_nie_zero(conn):
    oznacz_profil_vat(conn)
    faktura = _srodek_z_proporcja(conn, netto="50000.00", vat="11500.00", rok_oddania=None)
    _sprzedaz_2026_proporcja_80(conn)

    assert _k44_w_okresie(conn, "2027-01") == []
    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2027-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("podstawa_nieznana", faktura, Decimal("11500.00"))
    ]
    assert "Brak danych środka" in wyjasnienia[0].powod


def test_srodek_z_nieznanym_udzialem_pojazdu_to_wyjasnienie_a_nie_k44(conn):
    # Środek 50 000 zł netto, VAT 11 500 zł, częściowe prawo sprzed udziału pojazdu (migracja 0452): nie wiadomo, czy to
    # pojazd-50, więc K_44 nie ma, a w 01.2027 jest pozycja do wyjaśnień na cały VAT z faktury.
    oznacz_profil_vat(conn)
    faktura = _srodek_z_proporcja(conn, netto="50000.00", vat="11500.00")
    conn.execute("UPDATE rejestr_vat_zakup SET udzial_pojazdu = 'nieznany' WHERE faktura_zakupu_id = ?", (faktura,))
    conn.commit()
    _sprzedaz_2026_proporcja_80(conn)

    assert _k44_w_okresie(conn, "2027-01") == []
    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2027-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("udzial_nieznany", faktura, Decimal("11500.00"))
    ]


def test_srodek_bez_zrodla_z_nieznanym_udzialem_nie_ginie_z_wyjasnien(conn):
    # Ten sam środek bez źródła proporcji: korekta roczna K_45 środków nie czyta, więc pozycję musi podać lista
    # wierszy bez źródła.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="50000.00", vat="11500.00")
    conn.execute(
        "UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL, udzial_pojazdu = 'nieznany' "
        "WHERE faktura_zakupu_id = ?",
        (faktura,),
    )
    conn.commit()

    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2027-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("podstawa_nieznana", faktura, Decimal("11500.00"))
    ]


def test_srodek_powyzej_15000_bez_rodzaju_to_pozycja_do_wyjasnien_a_nie_blad_jpk(conn):
    # Rok oddania 2026 jest, ale rodzaju (nieruchomość czy nie) nie ma: przy 50 000 zł okres korekty to 5 albo 10 lat,
    # więc program nie zgaduje. Zamiast błędu całego JPK jest pozycja do wyjaśnień z kwotą VAT 11 500 zł i bez K_44.
    oznacz_profil_vat(conn)
    faktura = _srodek_z_proporcja(conn, netto="50000.00", vat="11500.00")
    conn.execute("UPDATE rejestr_vat_srodek_korekty SET nieruchomosc = NULL WHERE faktura_zakupu_id = ?", (faktura,))
    conn.commit()
    _sprzedaz_2026_proporcja_80(conn)

    assert _k44_w_okresie(conn, "2027-01") == []
    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2027-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("podstawa_nieznana", faktura, Decimal("11500.00"))
    ]
    assert "Brak danych do korekty z proporcji" in wyjasnienia[0].powod


def test_srodek_ze_zmiana_przeznaczenia_nie_dostaje_korekty_z_proporcji_drugi_raz(conn):
    oznacz_profil_vat(conn)
    faktura = _srodek_z_proporcja(conn, netto="50000.00", vat="11500.00", rok_oddania=None)
    _sprzedaz_2026_proporcja_80(conn)
    # Zmiana na pełne odliczenie od 1.03.2027 zapisuje dane oddania i wiersz zmiany. Korekty z proporcji nie wolno dodać
    # obok korekty ze zmiany: w 01.2027 nie ma K_44, a w wyjaśnieniach jest pozycja, że trzeba rozliczyć ją ręcznie.
    korekty_vat.zmiana_przeznaczenia(
        conn,
        faktura_zakupu_id=faktura,
        data_zmiany=date(2027, 3, 1),
        prawo_do_odliczenia="pelne",
        proporcja=None,
        rok_oddania=2026,
        miesiac_oddania=None,
        nieruchomosc=False,
        podstawa_pelnego=None,
        kontekst=kontekst_testowy(),
    )

    assert _k44_w_okresie(conn, "2027-01") == []
    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2027-01"))
    assert [(w.rodzaj, w.faktura_id) for w in wyjasnienia] == [("zmiana_przeznaczenia", faktura)]
    assert "ze zmianą przeznaczenia" in wyjasnienia[0].powod
    # K_44 w pozostałych okresach to dokładnie kwoty ze zmiany, bez dublowania z proporcji.
    for okres, kwota in korekty_vat.korekty_zmiany_przeznaczenia(conn, faktura).items():
        assert _k44_w_okresie(conn, okres) == [kwota]


# --- dane środka: rok i rodzaj wpisywane poleceniem `korekty-vat dane-srodka` ---


def test_dane_srodka_wpisane_poleceniem_daja_k44_w_okresie(conn):
    # Zakup 100 000 zł netto, VAT 23 000 zł, proporcja zakupu 50 %, oddanie w 2026 bez ewidencji. Proporcja 2026 to 60 %.
    # Różnica 23 000 × (0,6 − 0,5) = 2 300 zł. Wartość początkowa 111 500 zł przekracza 15 000 zł, więc część roczna to
    # 1/5: 460 zł w pierwszym okresie 2027.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")
    _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)
    _sprzedaz_proporcja(conn, 2026, 60)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("460.00")]
    assert _k44_w_okresie(conn, "2027-02") == []


def test_rok_z_ewidencji_wystarcza_bez_wpisu_danych_srodka(conn):
    # Środek przyjęty do użytkowania 10.03.2026 jest w ewidencji, więc rok oddania bierze się z niej. Wpis danych
    # niesie tylko rodzaj (nieruchomość nie). Wynik jak wyżej: 460 zł w 01.2027.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")
    srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        nazwa="Maszyna",
        kst="491",
        data_przyjecia=date(2026, 3, 10),
        wartosc_poczatkowa=Decimal("111500"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=faktura,
    )
    _zapisz_dane(conn, faktura, nieruchomosc=False)
    _sprzedaz_proporcja(conn, 2026, 60)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("460.00")]
    assert conn.execute("SELECT rok_oddania FROM rejestr_vat_srodek_korekty").fetchone()[0] is None


def test_dane_srodka_powyzej_15000_bez_rodzaju_to_odmowa_bez_wpisu(conn):
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_dane(conn, faktura, rok=2026)

    assert blad.value.kod == "korekty.brak_nieruchomosci"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_srodek_korekty").fetchone()[0] == 0


def test_dane_srodka_bez_roku_i_bez_ewidencji_to_odmowa_bez_wpisu(conn):
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_dane(conn, faktura, nieruchomosc=False)

    assert blad.value.kod == "korekty.brak_roku_oddania"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_srodek_korekty").fetchone()[0] == 0


def test_dane_srodka_rodzaj_przy_wartosci_do_15000_to_odmowa(conn):
    # Netto 5 000 zł, VAT 1 150 zł, proporcja 60 %: nieodliczone 460 zł, wartość początkowa 5 460 zł, poniżej progu.
    faktura = _srodek_bez_danych(conn, netto="5000.00", vat="1150.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)

    assert blad.value.kod == "korekty.nieruchomosc_zbedna"


def _zlozony_jpk(conn, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, ?, 'przyjete', 'recznie')",
        (okres, f"{okres}-10"),
    )
    conn.commit()


def _slady_srodka(conn, operacja: str) -> list[dict]:
    return [
        json.loads(w["dane_po"]) | {"_przed": json.loads(w["dane_przed"]) if w["dane_przed"] else None}
        for w in dziennik.wpisy(conn, encja="rejestr_vat_srodek_korekty")
        if w["operacja"] == operacja
    ]


def test_poprawka_roku_przed_zlozeniem_zmienia_korekte_i_zostawia_slad(conn):
    # Zakup 100 000 zł netto, VAT 23 000 zł, odliczenie 50 %, wpisany rok 2026. Proporcja 2026 to 60 %, 2027 to 40 %.
    # Rok 2026 daje +460 zł w 01.2027 (2 300 / 5). Poprawka roku na 2027 zdejmuje tę korektę: w 01.2027 nic,
    # a rok 2027 daje −460 zł w 01.2028 (−2 300 / 5).
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")
    _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)
    _sprzedaz_proporcja(conn, 2026, 60)
    _sprzedaz_proporcja(conn, 2027, 40)
    assert _k44_w_okresie(conn, "2027-01") == [Decimal("460.00")]

    _zapisz_dane(conn, faktura, rok=2027, nieruchomosc=False)

    assert _k44_w_okresie(conn, "2027-01") == []
    assert _k44_w_okresie(conn, "2028-01") == [Decimal("-460.00")]
    assert len(_slady_srodka(conn, "rejestr_vat_srodek_korekty_zapisany")) == 1
    poprawki = _slady_srodka(conn, "rejestr_vat_srodek_korekty_poprawiony")
    assert len(poprawki) == 1
    assert poprawki[0]["_przed"]["rok_oddania"] == 2026
    assert poprawki[0]["rok_oddania"] == 2027
    assert poprawki[0]["faktura_zakupu_id"] == faktura


def test_poprawka_po_zlozeniu_jpk_odmawia_i_zostawia_dane_bez_zmian(conn):
    # Ta sama faktura co wyżej, ale JPK za 01.2027 (okres korekty za 2026) jest już złożony. Poprawka roku odmawia,
    # komunikat podaje ten okres, wiersz zostaje z rokiem 2026 i nie ma wpisu poprawki.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")
    _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)
    _sprzedaz_proporcja(conn, 2026, 60)
    _zlozony_jpk(conn, "2027-01")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_dane(conn, faktura, rok=2027, nieruchomosc=False)

    assert blad.value.kod == "korekty.dane_srodka_zablokowane"
    assert "2027-01" in str(blad.value)
    assert conn.execute(
        "SELECT rok_oddania, nieruchomosc FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone() == (2026, 0)
    assert _slady_srodka(conn, "rejestr_vat_srodek_korekty_poprawiony") == []


def test_nieruchomosc_rozklada_korekte_na_dziesiec_lat(conn):
    # Zakup 100 000 zł netto, VAT 23 000 zł, odliczenie 50 %, nieruchomość. Każdy rok 2026–2035 ma proporcję 60 %,
    # więc każdy rok daje +2 300 zł. 1/10 to 230 zł w pierwszym okresie każdego roku 2027–2036; 2037 nie ma nic.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")
    _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=True)
    for rok in range(2026, 2036):
        _sprzedaz_proporcja(conn, rok, 60)

    for rok in range(2027, 2037):
        assert _k44_w_okresie(conn, f"{rok}-01") == [Decimal("230.00")], rok
    assert _k44_w_okresie(conn, "2037-01") == []


def test_proporcja_kazdego_roku_daje_swoja_korekte(conn):
    # VAT 23 000 zł, wartość 100 000 zł, odliczenie zakupu 50 %. Proporcje lat 2026–2030: 60, 40, 50, 100, 0 %.
    # Nieodliczony VAT: 11 500 przy 50 %, 9 200 przy 60 %, 13 800 przy 40 %, 0 przy 100 %, 23 000 przy 0 %.
    # Różnice: +2 300, −2 300, 0, +11 500, −11 500. Jedna piąta: +460, −460, 0, +2 300, −2 300 w 01 kolejnych lat.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")
    _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)
    for rok, procent in zip(range(2026, 2031), (60, 40, 50, 100, 0)):
        _sprzedaz_proporcja(conn, rok, procent)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("460.00")]
    assert _k44_w_okresie(conn, "2028-01") == [Decimal("-460.00")]
    assert _k44_w_okresie(conn, "2029-01") == []
    assert _k44_w_okresie(conn, "2030-01") == [Decimal("2300.00")]
    assert _k44_w_okresie(conn, "2031-01") == [Decimal("-2300.00")]
    assert _k44_w_okresie(conn, "2032-01") == []


def test_rok_bez_obrotu_daje_wyjasnienie_w_swoim_okresie_a_nastepne_lata_sie_licza(conn):
    # VAT 23 000 zł, odliczenie 50 %, rok 2026 z proporcją 60 %, rok 2027 bez obrotu, rok 2028 z proporcją 60 %.
    # 01.2027: +460 zł (rok 2026). Rok 2027 nie ma proporcji: 01.2028 to pozycja do wyjaśnień na 23 000 zł VAT, bez K_44.
    # Rok 2028 liczy się dalej: +460 zł w 01.2029.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="100000.00", vat="23000.00", proporcja="0.5")
    _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)
    _sprzedaz_proporcja(conn, 2026, 60)
    _sprzedaz_proporcja(conn, 2028, 60)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("460.00")]
    assert _k44_w_okresie(conn, "2028-01") == []
    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2028-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("proporcja_roku_nieznana", faktura, Decimal("23000.00"))
    ]
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2028-02")) == []
    assert _k44_w_okresie(conn, "2029-01") == [Decimal("460.00")]


def test_dane_srodka_zakupu_bez_srodka_trwalego_to_odmowa(conn):
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)

    assert blad.value.kod == "korekty.nie_srodek_trwaly"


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


# --- adapter okna: napis z formularza to numer z faktury albo numer w programie ---


def test_okno_zrodlo_numer_z_faktury_z_odstepami_trafia_do_wlasciwego_zakupu(cfg, conn):
    # Zakup z numerem „F/1” (domyślny numer testowej faktury). Okno podaje napis z odstępami; `wskaz_fakture`
    # go przycina i szuka po numerze faktury. Źródło ma trafić na ten zakup, a napis nie może trafić do SQL jako id.
    faktura = _zakup_bez_zrodla(conn)
    polecenia.uzupelnij_zrodlo_proporcji_vat(
        cfg, conn, faktura_zakupu_id=" F/1 ", podstawa="art90", kontekst=kontekst_testowy()
    )
    assert _podstawa(conn, faktura) == "art90"


def test_okno_zrodlo_cyfry_pasujace_do_id_i_do_numeru_odmawiaja_bez_zapisu(cfg, conn):
    # Napis z samych cyfr (id pierwszej faktury) jest jednocześnie jej numerem w programie i numerem faktury drugiej.
    # Program ma odmówić i nie zapisać źródła żadnej z nich. Samo id nie rozstrzyga, bo wtedy źródło trafiłoby do
    # pierwszej faktury bez pytania.
    pierwsza = _zakup_bez_zrodla(conn)
    druga = _zakup_bez_zrodla(conn, nr_ksef=_NR_KSEF_B, netto="500.00", vat="115.00", data="2026-07-02")
    conn.execute("UPDATE faktura_zakupu SET numer_faktury = ? WHERE id = ?", (str(pierwsza), druga))
    conn.commit()
    with pytest.raises(NieprawidloweDaneError) as blad:
        polecenia.uzupelnij_zrodlo_proporcji_vat(
            cfg, conn, faktura_zakupu_id=str(pierwsza), podstawa="art90", kontekst=kontekst_testowy()
        )
    assert blad.value.kod == "korekty.faktura_niejednoznaczna"
    assert _podstawa(conn, pierwsza) is None
    assert _podstawa(conn, druga) is None


# --- samochód będący środkiem trwałym: korekta z proporcji (art. 91 ust. 1 i 2), nie z art. 90b ---
# Udział 50 % (art. 86a ust. 1) i proporcja roku z obrotu roku poprzedniego. Zakup 2026, proporcja 2025 = 80 %,
# więc odliczenie wstępne to 0,5 × 0,8 = 0,4. Kwoty liczone ręcznie w komentarzach, nie funkcją testowaną.


def _samochod_srodek(
    conn, *, netto: str, vat: str, udzial_procent: int, ewidencja: bool = False, rok_oddania: int = 2026
) -> int:
    """Samochód-środek z zakupu 2026 wpisany przez `wejscie_pojazdu` (wiersz `rejestr_vat_pojazd`) z danymi oddania.
    Pojazd nie przyjmuje danych przez `zapisz_dane_srodka` (odmawia, bo jego korektę liczy się z udziału), więc rok
    oddania i rodzaj wpisuje się wprost do `rejestr_vat_srodek_korekty`, tak jak robi to zmiana przeznaczenia."""
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_A, netto=netto, vat=vat, data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    korekty_vat.wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00001",
        udzial_procent=udzial_procent,
        ewidencja_przebiegu=ewidencja,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        rodzaj_wiersza="nabycie",
        kontekst=kontekst_testowy(),
    )
    # Rodzaj (nieruchomość) wpisuje się tylko przy wartości powyżej 15 000 zł (art. 91 ust. 7b i 7c), poniżej progu zostaje NULL.
    # Używane przypadki mają netto 10 000 zł (wartość poniżej progu) albo 50 000 zł (powyżej), więc próg liczy się z netto.
    duzy = Decimal(netto) > Decimal("15000")
    conn.execute(
        "INSERT INTO rejestr_vat_srodek_korekty (faktura_zakupu_id, rok_oddania, miesiac_oddania, nieruchomosc) "
        "VALUES (?, ?, NULL, ?)",
        (faktura, rok_oddania, 0 if duzy else None),
    )
    conn.commit()
    return faktura


def test_samochod_srodek_proporcja_roku_rosnie_daje_plus_w_k44(conn):
    # Samochód 10 000 zł netto, VAT 2 300 zł, udział 50 %. Wstępnie 0,5 × 0,8 = 0,4: odliczone 920 zł, nieodliczony
    # 2 300 × 0,6 = 1 380 zł. Proporcja 2026 = 100 %: nieodliczony 2 300 × (1 − 0,5) = 1 150 zł. Różnica 1 380 − 1 150
    # = +230 zł w 01.2027. Wartość początkowa 10 000 + 1 380 = 11 380 zł ≤ 15 000 zł, więc jedna kwota po roku oddania.
    oznacz_profil_vat(conn)
    _sprzedaz_proporcja(conn, 2025, 80)
    _samochod_srodek(conn, netto="10000.00", vat="2300.00", udzial_procent=50)
    _sprzedaz_proporcja(conn, 2026, 100)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("230.00")]
    assert _k44_w_okresie(conn, "2027-02") == []


def test_samochod_srodek_proporcja_roku_maleje_daje_minus_w_k44(conn):
    # Ten sam samochód, proporcja 2026 = 60 %: nieodliczony 2 300 × (1 − 0,5 × 0,6) = 2 300 × 0,7 = 1 610 zł.
    # Różnica 1 380 − 1 610 = −230 zł w 01.2027 (mniej odliczenia).
    oznacz_profil_vat(conn)
    _sprzedaz_proporcja(conn, 2025, 80)
    _samochod_srodek(conn, netto="10000.00", vat="2300.00", udzial_procent=50)
    _sprzedaz_proporcja(conn, 2026, 60)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("-230.00")]


def test_samochod_srodek_proporcja_roku_bez_zmiany_nie_daje_korekty(conn):
    # Proporcja 2026 = 80 %: 2 300 × (1 − 0,5 × 0,8) = 1 380 zł, tyle samo co przy zakupie. Różnica 0, więc ani
    # pozycji K_44, ani pozycji do wyjaśnień.
    oznacz_profil_vat(conn)
    _sprzedaz_proporcja(conn, 2025, 80)
    _samochod_srodek(conn, netto="10000.00", vat="2300.00", udzial_procent=50)
    _sprzedaz_proporcja(conn, 2026, 80)

    assert _k44_w_okresie(conn, "2027-01") == []
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2027-01")) == []


def test_samochod_srodek_powyzej_15000_korekta_w_piatych_czesciach(conn):
    # Samochód 50 000 zł netto, VAT 11 500 zł, udział 50 %: wstępnie 0,4, nieodliczony 11 500 × 0,6 = 6 900 zł.
    # Wartość początkowa 50 000 + 6 900 = 56 900 zł > 15 000 zł, okres 5 lat. Proporcja 2026 i 2027 = 60 %:
    # nieodliczony 11 500 × (1 − 0,3) = 8 050 zł, różnica 6 900 − 8 050 = −1 150 zł, a jedna piąta to −230 zł w każdym roku.
    oznacz_profil_vat(conn)
    _sprzedaz_proporcja(conn, 2025, 80)
    _samochod_srodek(conn, netto="50000.00", vat="11500.00", udzial_procent=50)
    _sprzedaz_proporcja(conn, 2026, 60)
    _sprzedaz_proporcja(conn, 2027, 60)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("-230.00")]
    assert _k44_w_okresie(conn, "2028-01") == [Decimal("-230.00")]
    assert _k44_w_okresie(conn, "2027-02") == []


def test_samochod_srodek_bez_udzialu_to_wyjasnienie_a_nie_k44(conn):
    # Środek 10 000 zł netto, VAT 2 300 zł, źródło pojazd_86a bez zapisanego udziału (wiersz nie niesie 50 %): nie wiadomo,
    # czy to pojazd-50, więc K_44 nie ma, a w 01.2027 jest pozycja do wyjaśnień na cały VAT z faktury. Wartość początkowa
    # 10 000 + 2 300 × 0,4 = 10 920 zł nie przekracza 15 000 zł, więc rodzaju (nieruchomość) się nie wpisuje.
    oznacz_profil_vat(conn)
    faktura = _srodek_z_proporcja(conn, netto="10000.00", vat="2300.00", nieruchomosc=None)
    conn.execute(
        "UPDATE rejestr_vat_zakup SET podstawa_czesciowego = 'pojazd_86a' WHERE faktura_zakupu_id = ?", (faktura,)
    )
    conn.commit()
    _sprzedaz_proporcja(conn, 2026, 60)

    assert _k44_w_okresie(conn, "2027-01") == []
    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2027-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("udzial_nieznany", faktura, Decimal("2300.00"))
    ]
    assert "pojazd" in wyjasnienia[0].powod


def test_samochod_100_procent_srodek_spadek_proporcji_daje_minus_w_k44(conn):
    # Samochód 100 % z ewidencją, 10 000 zł netto, VAT 2 300 zł. Rok 2025 bez sprzedaży zwolnionej: proporcja 100 %,
    # odliczenie pełne, wiersz bez proporcji. Proporcja 2026 = 60 %: nieodliczony 2 300 × (1 − 0,6) = 920 zł,
    # różnica 0 − 920 = −920 zł w 01.2027. Wartość początkowa 10 000 zł, więc jedna kwota.
    oznacz_profil_vat(conn)
    _sprzedaz_proporcja(conn, 2025, 100)
    faktura = _samochod_srodek(conn, netto="10000.00", vat="2300.00", udzial_procent=100, ewidencja=True)
    assert _wiersz(conn, faktura)["prawo_do_odliczenia"] == "pelne"
    _sprzedaz_proporcja(conn, 2026, 60)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("-920.00")]


@pytest.mark.parametrize(
    ("udzial", "ewidencja", "proporcja_2025", "czesc"),
    [(50, False, 80, "-230.00"), (100, True, 100, "-920.00")],
)
def test_sprzedany_samochod_srodek_nie_dostaje_czesci_rocznej_od_roku_sprzedazy(
    conn, udzial, ewidencja, proporcja_2025, czesc
):
    # Samochód 50 000 zł netto, VAT 11 500 zł, powyżej 15 000 zł, więc okres 5 lat od 2026. Udział 50 %: wstępnie
    # nieodliczone 11 500 × 0,6 = 6 900 zł, przy proporcji 60 % 8 050 zł, jedna piąta różnicy to −230 zł. Udział 100 %:
    # wstępnie 0 zł, przy 60 % 4 600 zł, jedna piąta to −920 zł. Sprzedaż 15.03.2028: korekta za 2027 (w 01.2028) zostaje,
    # a rok 2028 i dalsze obejmuje korekta jednorazowa (art. 91 ust. 4 i 5), więc w 01.2029 części rocznej już nie ma.
    # W okresie sprzedaży jest jedna pozycja do wyjaśnień na VAT z faktury 11 500 zł.
    oznacz_profil_vat(conn)
    _sprzedaz_proporcja(conn, 2025, proporcja_2025)
    faktura = _samochod_srodek(conn, netto="50000.00", vat="11500.00", udzial_procent=udzial, ewidencja=ewidencja)
    for rok in (2026, 2027, 2028):
        _sprzedaz_proporcja(conn, rok, 60)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna, "
        "faktura_zakupu_id) VALUES ('Samochód', '741', '2026-06-04', '56900', '0.20', ?)",
        (faktura,),
    )
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = '2028-03-15', przyczyna_zbycia = 'S' WHERE faktura_zakupu_id = ?",
        (faktura,),
    )
    conn.commit()

    assert _k44_w_okresie(conn, "2028-01") == [Decimal(czesc)]
    assert _k44_w_okresie(conn, "2029-01") == []
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in korekty_vat.wyjasnienia_okresu(conn, "2028-03")] == [
        ("zbycie_w_okresie_korekty", faktura, Decimal("11500.00"))
    ]


# --- poprawka danych środka przy złożonym JPK (art. 91 ust. 3) ---


@pytest.mark.parametrize(("zlozony_okres", "przechodzi"), [("2026-12", True), ("2027-01", False)])
def test_poprawka_danych_srodka_zakupu_przechodzi_tylko_przy_jpk_za_wczesniejszy_okres(conn, zlozony_okres, przechodzi):
    # Środek zakupu z 2026 wpisany z rokiem oddania 2027, potem poprawiony na 2026. Korekta za 2026 wchodzi w 2027-01,
    # więc poprawka odmawia tylko, gdy JPK za 2027-01 albo późniejszy jest złożony. Złożony JPK za 2026-12 jej nie blokuje.
    oznacz_profil_vat(conn)
    faktura = _srodek_z_proporcja(conn, netto="50000.00", vat="11500.00", rok_oddania=2027, nieruchomosc=False)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, ?, 'przyjete', 'recznie')",
        (zlozony_okres, "2027-01-10"),
    )
    conn.commit()

    if przechodzi:
        _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)
        assert conn.execute(
            "SELECT rok_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
        ).fetchone()[0] == 2026
        return
    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)
    assert blad.value.kod == "korekty.dane_srodka_zablokowane"
    assert "2027-01" in str(blad.value)
    assert conn.execute(
        "SELECT rok_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?", (faktura,)
    ).fetchone()[0] == 2027


@pytest.mark.parametrize(("zlozony_okres", "przechodzi"), [("2026-12", True), ("2027-01", False)])
def test_poprawka_danych_srodka_nabycia_przechodzi_tylko_przy_jpk_za_wczesniejszy_okres(conn, zlozony_okres, przechodzi):
    # Ta sama kontrola dla nabycia WNT albo importu towarów: wspólna funkcja `_odmow_poprawki_srodka_nabycia` z rokami
    # [2026, 2027] (poprawka 2027 na 2026) daje okres 2027-01, jak dla zakupu.
    oznacz_profil_vat(conn)
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, ?, 'przyjete', 'recznie')",
        (zlozony_okres, "2027-01-10"),
    )
    conn.commit()

    if przechodzi:
        korekty_vat._odmow_poprawki_srodka_nabycia(conn, [2026, 2027])
        return
    with pytest.raises(NieprawidloweDaneError) as blad:
        korekty_vat._odmow_poprawki_srodka_nabycia(conn, [2026, 2027])
    assert blad.value.kod == "korekty.dane_srodka_zablokowane"
    assert "2027-01" in str(blad.value)


# --- zakup z udziałem pojazdu zapisanym przy wierszu (art. 86a ust. 1) ---


def test_zakup_pojazd_86a_z_udzialem_liczy_k45_i_nie_daje_pozycji(conn):
    # Zakup 2026: VAT 230 zł, źródło pojazd_86a, udział 50 % zapisany przy wierszu, bez wpisu pojazdu. Proporcja zapisana
    # 0,5 (udział × 100 %). Odliczone 115 zł przy zakupie. Proporcja roku 2026 to 60 %: odliczenie 0,5 × 0,6 = 0,3,
    # czyli 69 zł, nieodliczone 230 − 69 = 161 zł. Korekta 115 − 161 = −46 zł w K_45 (01.2027). Pozycji do wyjaśnień nie ma:
    # wiersz z udziałem liczy się w korekcie rocznej, a `pojazd_86a_bez_wiersza` dotyczy tylko udziału nieznanego.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_A, netto="1000.00", vat="230.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    rv.zasilanie_zakup(
        conn, faktura, prawo_do_odliczenia="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="pojazd_86a"
    )
    conn.execute("UPDATE rejestr_vat_zakup SET udzial_pojazdu = '0.5' WHERE faktura_zakupu_id = ?", (faktura,))
    conn.commit()
    _sprzedaz_2026_proporcja_60(conn)

    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {faktura: Decimal("-46.00")}
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2027-01")) == []


# --- pojazd z wpisem i prawem brak (proporcja wstępna 0 %, art. 90b i 91 ust. 1) ---


def test_pojazd_z_proporcja_zero_daje_korekte_na_plus_w_k44(conn):
    # VAT 11 500 zł, udział 50 %, proporcja wstępna 0 % (wpis pojazdu z prawem brak, szacunek 0), proporcja 2026 = 60 %.
    # Nieodliczone przy zakupie: 11 500 zł. Przy roku: 11 500 × (1 − 0,5 × 0,6) = 11 500 × 0,7 = 8 050 zł.
    # Różnica 11 500 − 8 050 = +3 450 zł. Wartość początkowa 50 000 + 11 500 > 15 000 zł, okres 5 lat, nie nieruchomość:
    # pierwsza piąta to 3 450 / 5 = 690 zł w 01.2027.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_A, netto="50000.00", vat="11500.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    korekty_vat.wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00002",
        udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        rodzaj_wiersza="nabycie",
        kontekst=kontekst_testowy(),
        proporcja_szacunkowa=Decimal("0"),
    )
    assert _wiersz(conn, faktura)["prawo_do_odliczenia"] == "brak"
    # Dane oddania bez ewidencji: rok 2026, nie nieruchomość (okres 5 lat).
    conn.execute(
        "INSERT INTO rejestr_vat_srodek_korekty (faktura_zakupu_id, rok_oddania, miesiac_oddania, nieruchomosc) "
        "VALUES (?, 2026, NULL, 0)",
        (faktura,),
    )
    conn.commit()
    _sprzedaz_proporcja(conn, 2026, 60)

    assert _k44_w_okresie(conn, "2027-01") == [Decimal("690.00")]
    assert _k44_w_okresie(conn, "2027-02") == []


def test_zbycie_pojazdu_z_proporcja_zero_idzie_do_wyjasnien(conn):
    # Ten sam pojazd (wpis z prawem brak, 11 500 zł VAT) sprzedany 10.02.2027 (w oknie korekty, rok oddania 2026).
    # Zbycie idzie do wyjaśnień w 2027-02 bez kwoty, tak jak zbycie pojazdu z częściowym prawem.
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(
        conn, nr_ksef=_NR_KSEF_A, netto="50000.00", vat="11500.00", data="2026-06-04", przyjecie_ksef="2026-06-04"
    )
    korekty_vat.wejscie_pojazdu(
        conn,
        faktura_zakupu_id=faktura,
        numer_pojazdu="WA00003",
        udzial_procent=50,
        ewidencja_przebiegu=False,
        przewoz_10_osob=False,
        srodek_trwaly=True,
        rodzaj_wiersza="nabycie",
        kontekst=kontekst_testowy(),
        proporcja_szacunkowa=Decimal("0"),
    )
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna, "
        "faktura_zakupu_id, data_zbycia, przyczyna_zbycia) VALUES ('Samochód', '741', '2026-06-04', '61500', '0.20', ?, "
        "'2027-02-10', 'S')",
        (faktura,),
    )
    conn.execute(
        "INSERT INTO rejestr_vat_srodek_korekty (faktura_zakupu_id, rok_oddania, miesiac_oddania, nieruchomosc) "
        "VALUES (?, 2026, NULL, 0)",
        (faktura,),
    )
    conn.commit()

    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2027-02"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("zbycie_w_okresie_korekty", faktura, Decimal("11500.00"))
    ]


# --- rok bez zmiany proporcji nie daje pozycji (art. 91 ust. 1) ---


def test_srodek_bez_danych_bez_zmiany_proporcji_nie_daje_pozycji(conn):
    # Środek 50 000 zł netto, VAT 11 500 zł, proporcja zakupu 60 %, bez danych oddania. Proporcja 2026 też 60 %, więc
    # różnica to zero: ani kwoty K_44, ani pozycji do wyjaśnień (pozycja tylko gdy korekta może być różna od zera).
    oznacz_profil_vat(conn)
    _srodek_z_proporcja(conn, netto="50000.00", vat="11500.00", rok_oddania=None, proporcja="0.6")
    _sprzedaz_proporcja(conn, 2026, 60)

    assert _k44_w_okresie(conn, "2027-01") == []
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2027-01")) == []


# --- brak danych środka: pozycja w każdym roku okresu, w którym różnica jest niezerowa (art. 91 ust. 1 i 2) ---


def test_srodek_bez_danych_pozycja_wchodzi_w_roku_z_roznica_a_nie_w_pierwszym(conn):
    # Środek 50 000 zł netto, VAT 11 500 zł, proporcja zakupu 60 %, bez danych oddania (rodzaj nieznany, okres nieznany).
    # Proporcja 2026 = 60 %: różnica zero (nieodliczony 11 500 × 0,4 przy zakupie i przy roku), więc za 2026 nic nie wchodzi
    # i 01.2027 jest bez pozycji. Proporcja 2027 = 80 %: nieodliczony przy zakupie 11 500 × 0,4 = 4 600 zł, przy roku
    # 11 500 × 0,2 = 2 300 zł, różnica +2 300 zł. Ten rok ma pozycję w 01.2028 (za 2027), a nie w 01.2027.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="50000.00", vat="11500.00", proporcja="0.6")
    _sprzedaz_proporcja(conn, 2026, 60)
    _sprzedaz_proporcja(conn, 2027, 80)

    assert _k44_w_okresie(conn, "2027-01") == []
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2027-01")) == []
    wyjasnienia = list(korekty_vat.wyjasnienia_okresu(conn, "2028-01"))
    assert [(w.rodzaj, w.faktura_id, w.kwota) for w in wyjasnienia] == [
        ("podstawa_nieznana", faktura, Decimal("11500.00"))
    ]
    assert "Brak danych" in wyjasnienia[0].powod
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2028-02")) == []


def test_srodek_bez_danych_uzupelnienie_zamyka_pozycje_i_liczy_k44(conn):
    # Ten sam środek, co wyżej. Po uzupełnieniu danych (rok oddania 2026, nie nieruchomość, okres 5 lat) pozycja do
    # wyjaśnień znika, a część roczna za 2027 to 2 300 / 5 = 460 zł w 01.2028.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="50000.00", vat="11500.00", proporcja="0.6")
    _sprzedaz_proporcja(conn, 2026, 60)
    _sprzedaz_proporcja(conn, 2027, 80)
    assert list(korekty_vat.wyjasnienia_okresu(conn, "2028-01"))

    _zapisz_dane(conn, faktura, rok=2026, nieruchomosc=False)

    assert list(korekty_vat.wyjasnienia_okresu(conn, "2028-01")) == []
    assert _k44_w_okresie(conn, "2028-01") == [Decimal("460.00")]


def test_zbyty_srodek_bez_danych_po_roku_zbycia_nie_daje_pozycji(conn):
    # Środek przyjęty do ewidencji 2026, bez rodzaju (nieruchomość nieznana), zbyty 15.03.2027 przyczyną `S`. Zbycie wymaga
    # wpisu w ewidencji, więc rok oddania bierze się z niej, a rodzaj nie. Okres jest nieznany, więc bez zbycia pozycje szłyby
    # do 2036 (za 2027 różnica +2 300 zł daje pozycję w 01.2028). Zbycie w 2027 kończy części roczne: korekta jednorazowa
    # z art. 91 ust. 4 i 5 obejmuje pozostały okres (`_zbycia_srodkow_w_okresie`), więc w 01.2028 pozycji nie ma.
    oznacz_profil_vat(conn)
    faktura = _srodek_bez_danych(conn, netto="50000.00", vat="11500.00", proporcja="0.6")
    _sprzedaz_proporcja(conn, 2026, 60)
    _sprzedaz_proporcja(conn, 2027, 80)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna, "
        "faktura_zakupu_id, data_zbycia, przyczyna_zbycia) VALUES ('Maszyna', '491', '2026-06-04', '61500', '0.20', ?, "
        "'2027-03-15', 'S')",
        (faktura,),
    )
    conn.commit()

    assert list(korekty_vat.wyjasnienia_okresu(conn, "2028-01")) == []
    assert _k44_w_okresie(conn, "2028-01") == []
