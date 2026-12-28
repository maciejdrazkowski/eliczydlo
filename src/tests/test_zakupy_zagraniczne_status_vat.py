"""Import usług a status VAT podatnika (C215#2) i zmiana prawa do odliczenia po zaksięgowaniu
(decyzja właściciela: jawny wpis korygujący koszt, a nie ciche przeliczenie).

Podstawy w tekście ustawy o VAT: art. 88 ust. 4 (podatnik niebędący czynnym nie obniża podatku
należnego o naliczony), art. 17 ust. 1 pkt 4 i art. 86 ust. 2 pkt 4 lit. a (import usług jako
VAT naliczony usługobiorcy), art. 99 ust. 9 (deklaracja do 25. dnia miesiąca po miesiącu obowiązku
dla podatników z art. 17 ust. 1 pkt 4, którzy nie składają deklaracji okresowych).

Liczby policzone ręcznie: reklama z Irlandii 1000,00 zł netto, VAT 23 % = 230,00 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import ile_odlozyc as uslugi_ile_odlozyc
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.uslugi import zakupy_zagraniczne
from tests.conftest import oznacz_profil_vat
from tests.test_jpk_v7m import _zapisz_config
from tests.test_zakupy_zagraniczne import _DOSTAWCA_A, _dodaj, _koszty_kpir, _kontekst, _zegar_2027, cfg, conn  # noqa: F401 (fixtury)

_REKLAMA = ("2026-09-08", "DA-NCZ-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1230.00", "230.00")
#: Dzień testów ustalony na sztywno: bieg w innym dniu (także w 2027, gdy bramka „usługa zwolniona” wchodzi
#: w życie) nie zmienia wyniku. Remanent za 2026 zasiewa fikstura `conn`.
_DZIS = date(2026, 12, 20)
# Ta sama reklama wystawiona dziś: zmiana prawa dziś to zmiana w miesiącu importu (bez pytania o rodzaj).
_REKLAMA_BIEZACA = (_DZIS.isoformat(),) + _REKLAMA[1:]


class _DzisZamrozone(date):
    @classmethod
    def today(cls) -> date:
        return _DZIS


@pytest.fixture(autouse=True)
def _dzis_zamrozone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(zakupy_zagraniczne, "date", _DzisZamrozone)


def _krotki(conn) -> None:
    """Odczyt surowych krotek: usługi zostawiają w połączeniu `sqlite3.Row` (wyciek `row_factory`),
    a asercje porównują wartości, nie typ wiersza."""
    conn.row_factory = None


@pytest.mark.parametrize("status", ["zwolniony", "niezarejestrowany"])
def test_nieczynny_ksieguje_koszt_z_vat_i_wykazuje_vat_w_vat9m(cfg, conn, status):
    """W-K7 C215#2: JDG zwolniona, reklama z Irlandii 1000 zł: VAT do zapłaty 230 zł w VAT-9M,
    K_43 = 0 (brak wiersza JPK), koszt 1230 zł. Termin ustawowy: 25.10.2026, to niedziela, więc
    przesunięty na 26.10.2026 (art. 12 § 5 Ordynacji podatkowej)."""
    oznacz_profil_vat(conn, status_vat=status)

    wynik = _dodaj(cfg, conn, _REKLAMA, odliczenie=None)

    assert wynik.koszt_pln == Decimal("1230.00")
    assert wynik.vat_9m_pln == Decimal("230.00")
    assert wynik.termin_vat_9m == date(2026, 10, 26)
    assert "VAT-9M" in wynik.opis_vat
    assert wynik.pola_jpk is None
    assert wynik.rejestr_zakup_id is None
    assert wynik.rejestr_import_id is None
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 0


def test_nieczynny_nie_moze_wybrac_odliczenia_i_nic_nie_zapisuje(cfg, conn):
    """Art. 88 ust. 4: nieczynny nie odlicza VAT, więc wybór „pelne” to odmowa przed zapisem."""
    oznacz_profil_vat(conn, status_vat="zwolniony")

    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, _REKLAMA, odliczenie="pelne")

    assert blad.value.kod == "rejestr_vat.import_uslug_odliczenie"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'").fetchone()[0] == 0


@pytest.mark.parametrize("status", ["zwolniony", "niezarejestrowany"])
def test_nieczynny_ze_srodkiem_trafia_do_skrzynki_i_do_przyjecia(cfg, conn, status):
    """Nieczynny kupuje usługę z Irlandii za 12 000 zł netto, VAT 2 760 zł (VAT-9M), i oznacza zakup jako środek.
    Nie ma wiersza rejestru VAT, więc flagę trzyma faktura. Wartość początkowa 12 000 + 2 760 = 14 760 zł > 10 000 zł:
    koszt w KPiR zero, a skrzynka pokazuje pozycję z wartością 14 760 zł. Przyjęcie z 14 000 zł odmawia, z 14 760 zł zamyka."""
    oznacz_profil_vat(conn, status_vat=status)
    faktura = ("2026-09-08", "DA-NCZ-SRODEK", _DOSTAWCA_A, "PLN", "12000.00", None, None, "14760.00", "2760.00")

    wynik = _dodaj(cfg, conn, faktura, odliczenie=None, srodek_trwaly=True)

    assert wynik.koszt_pln == Decimal("14760.00")
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_zakup").fetchone()[0] == 0
    assert _koszty_kpir(conn, "2026-09") == Decimal("0")
    (pozycja,) = uslugi_kpir.zakupy_bez_przyjetego_srodka(conn)
    assert pozycja.wartosc == Decimal("14760.00")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
            cfg, conn, kontekst=_kontekst(), nazwa="Licencja", kst="491", data_przyjecia=date(2026, 9, 9),
            wartosc_poczatkowa=Decimal("14000.00"), faktura_zakupu_id=wynik.faktura_zakupu_id,
        )
    assert blad.value.kod == "kpir.wartosc_srodka_za_niska"
    uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg, conn, kontekst=_kontekst(), nazwa="Licencja", kst="491", data_przyjecia=date(2026, 9, 9),
        wartosc_poczatkowa=Decimal("14760.00"), faktura_zakupu_id=wynik.faktura_zakupu_id,
    )
    assert uslugi_kpir.zakupy_bez_przyjetego_srodka(conn) == ()


def test_termin_vat_9m_przechodzi_przez_swieta_na_dzien_roboczy():
    """Import z listopada 2026: termin 25.12.2026 to Święto Boże Narodzenie, sobota 26.12 i niedziela 27.12
    wolne, więc termin wypada 28.12.2026 (art. 12 § 5 Ordynacji podatkowej)."""
    assert zakupy_zagraniczne._termin_vat_9m(date(2026, 11, 8)) == date(2026, 12, 28)


def test_brak_statusu_vat_odmawia_przed_zapisem(tmp_path, conn):
    """Program nie zgaduje statusu: bez profilu na dzień obowiązku to odmowa. Config z pustym `status_vat`
    (firma, której status jest do uzupełnienia), bo brak klucza dałby domyślne `niezarejestrowany`."""
    plik = _zapisz_config(tmp_path)
    plik.write_text(
        plik.read_text(encoding="utf-8").replace(
            "data_rozpoczecia = 2026-07-14", 'data_rozpoczecia = 2026-07-14\nstatus_vat = ""'
        ),
        encoding="utf-8",
    )
    cfg_bez_statusu = core_config.wczytaj(sciezka_config=plik)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg_bez_statusu, conn, _REKLAMA, odliczenie="pelne")

    assert blad.value.kod == "rejestr_vat.status_vat_brak"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'").fetchone()[0] == 0


def test_status_z_configu_wystarcza_gdy_nie_ma_profilu(tmp_path, conn):
    """Czynny podatnik ze `status_vat = "czynny"` w config.toml i bez profilu na ekranie 21: import idzie tak jak
    przed zmianą kartoteki, a nie odmowa `rejestr_vat.status_vat_brak`. Ręcznie: reklama 1000,00 zł netto,
    VAT 23 % = 230,00 zł, prawo pełne, więc K_29 = 1000,00 i K_30 = 230,00."""
    plik = _zapisz_config(tmp_path)
    plik.write_text(
        plik.read_text(encoding="utf-8").replace(
            "data_rozpoczecia = 2026-07-14", 'data_rozpoczecia = 2026-07-14\nstatus_vat = "czynny"'
        ),
        encoding="utf-8",
    )
    cfg_z_statusem = core_config.wczytaj(sciezka_config=plik)

    wynik = _dodaj(cfg_z_statusem, conn, _REKLAMA, odliczenie="pelne")

    assert wynik.podatek_import_pln == Decimal("230.00")
    assert wynik.rejestr_import_id is not None
    assert conn.execute("SELECT COUNT(*) FROM profil_podatkowy").fetchone()[0] == 0
    _krotki(conn)
    assert conn.execute("SELECT k_29, k_30 FROM rejestr_vat_import_uslug").fetchall() == [("1000.00", "230.00")]


@pytest.mark.usefixtures("_zegar_2027")
def test_import_od_2027_bez_odpowiedzi_o_zwolnieniu_wymienia_art_82(cfg, conn):
    """Od 1.01.2027 pytanie o zwolnienie u dostawcy obejmuje też przepisy wydane na podstawie art. 82 ust. 3, bo ust. 1k
    wyłącza pkt 4 i 5 również dla nich. Pytanie i odmowa mają to mówić wprost. Obowiązek 10.03.2027."""
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError, match="art. 82 ust. 3") as blad:
        _dodaj(cfg, conn, ("2027-03-10", "DA-2027-82", _DOSTAWCA_A, "PLN", "1000.00", None, None, None, None))

    assert blad.value.kod == "rejestr_vat.zakup_poza_ksef"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu WHERE zrodlo = 'poza_ksef'").fetchone()[0] == 0


def test_zmiana_prawa_po_zaksiegowaniu_wpisuje_korekte_kosztu(cfg, conn):
    """Decyzja właściciela: pełne → brak zwiększa koszt o 230,00 zł jawnym wpisem KPiR w miesiącu
    zmiany (ten sam mechanizm co korekta po utracie zwolnienia), bez cichego przeliczenia."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA_BIEZACA, odliczenie="pelne")

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
    )

    _krotki(conn)
    korekty = conn.execute(
        "SELECT miesiac, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'dowod_wewnetrzny' AND kol8_opis LIKE 'Korekta kosztu o VAT importu%'"
    ).fetchall()
    assert korekty == [("2026-12", "230.00")]
    prawo = conn.execute(
        "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (wynik.faktura_zakupu_id,),
    ).fetchone()
    assert prawo == ("brak",)


def test_nieczynny_z_zapisanym_pelnym_odliczeniem_odmawia_bez_zmiany(cfg, conn):
    """Import zapisany, gdy JDG była czynna (pełne odliczenie, wiersz rejestru z K_43 = 230 zł), a potem profil
    pokazuje zwolnienie. Zmiana na „brak” nie może udać się po cichu: prawo i wiersz zostają jak były."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA, odliczenie="pelne")
    conn.execute("UPDATE profil_podatkowy SET status_vat = 'zwolniony'")
    conn.commit()

    with pytest.raises(NieprawidloweDaneError, match="nieczynny") as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
        )

    assert blad.value.kod == "rejestr_vat.import_uslug_odliczenie"
    _krotki(conn)
    assert conn.execute(
        "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone() == ("pelne",)
    prawo, k_43 = conn.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (wynik.faktura_zakupu_id,),
    ).fetchone()
    assert (prawo, Decimal(k_43)) == ("pelne", Decimal("230.00"))
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0


def test_nieczynny_z_zapisanym_brakiem_jest_zgodny_a_pelne_odmawia(cfg, conn):
    """Nieczynny już z prawem „brak” (zapis w tej gałęzi): ponowne „brak” nie zmienia nic, a „pelne” to odmowa."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    wynik = _dodaj(cfg, conn, _REKLAMA, odliczenie="brak")

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
    )

    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0
    assert conn.execute(
        "SELECT SUM(CAST(kol16_razem_wydatki AS REAL)) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchone()[0] == 1230.0
    with pytest.raises(NieprawidloweDaneError, match="nie odlicza") as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
        )
    assert blad.value.kod == "rejestr_vat.import_uslug_odliczenie"


def test_zmiana_prawa_w_innym_okresie_bez_rodzaju_pyta_i_nic_nie_zapisuje(cfg, conn):
    """Import z 09.2026, zmiana dziś: program nie zgaduje, czym to jest. Bez rodzaju odmowa z pytaniem,
    prawo i koszt zostają jak były."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA, odliczenie="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
        )

    assert blad.value.kod == "rejestr_vat.rodzaj_zmiany_wymagany"
    _krotki(conn)
    assert conn.execute(
        "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone() == ("pelne",)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0


def test_zmiana_przeznaczenia_w_innym_okresie_jest_odmawiana(cfg, conn):
    """Art. 91 ust. 7c-7d: zmiany przeznaczenia program nie obsługuje, więc odmawia i nic nie zapisuje."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA, odliczenie="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            faktura_zakupu_id=wynik.faktura_zakupu_id,
            odliczenie="brak",
            rodzaj_zmiany="zmiana_przeznaczenia",
        )

    assert blad.value.kod == "rejestr_vat.zmiana_przeznaczenia_nieobslugiwana"
    _krotki(conn)
    assert conn.execute(
        "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone() == ("pelne",)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0


def test_poprawa_bledu_w_innym_okresie_wpisuje_korekte_w_miesiacu_importu(cfg, conn):
    """Poprawa błędnego wyboru: import 1000 zł netto, VAT 230 zł (ręcznie). Pełne → koszt 1000 zł bez VAT.
    Brak → VAT 230 zł wchodzi do kosztu, więc korekta +230,00 zł idzie do miesiąca importu 2026-09,
    a nie do miesiąca zmiany."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA, odliczenie="pelne")

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="brak",
        rodzaj_zmiany="poprawa_bledu",
    )

    _krotki(conn)
    korekty = conn.execute(
        "SELECT miesiac, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'dowod_wewnetrzny' AND kol8_opis LIKE 'Korekta kosztu o VAT importu%'"
    ).fetchall()
    assert korekty == [("2026-09", "230.00")]
    assert conn.execute(
        "SELECT prawo_do_odliczenia FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone() == ("brak",)


def test_korekta_po_poprawie_idzie_do_miesiaca_kosztu_a_nie_obowiazku_vat(cfg, conn):
    """Faktura wystawiona 5.04.2026 za usługę wykonaną 31.03.2026: obowiązek VAT w marcu, koszt w KPiR w kwietniu.
    Ręcznie: netto 4 000,00 zł, VAT 23 % = 920,00 zł. Wybór „brak” wpisuje 920,00 zł do kosztu kwietnia (4 920,00 zł).
    Poprawa na „pelne” w innym miesiącu zmniejsza koszt o 920,00 zł w KWIETNIU, bo tam jest koszt. Marzec nie ma kosztów,
    więc korekta tam dałaby przychód 920,00 zł."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg,
        conn,
        kontekst=_kontekst(),
        numer_faktury="IE-OBOW-1",
        nazwa_dostawcy=_DOSTAWCA_A[0],
        kraj_dostawcy=_DOSTAWCA_A[1],
        nr_vat_dostawcy=_DOSTAWCA_A[2],
        adres_dostawcy="Testowa 1, Dublin",
        data_wystawienia="2026-04-05",
        data_wykonania="2026-03-31",
        data_zaplaty="2026-04-05",
        waluta="PLN",
        kwota_netto="4000.00",
        odliczenie="brak",
        stawka_vat="23",
        potwierdzam_art_28b=True,
    )
    assert wynik.okres == "2026-04"
    assert wynik.okres_vat == "2026-03"

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="pelne",
        rodzaj_zmiany="poprawa_bledu",
    )

    _krotki(conn)
    korekty = conn.execute(
        "SELECT miesiac, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'dowod_wewnetrzny' AND kol8_opis LIKE 'Korekta kosztu o VAT importu%'"
    ).fetchall()
    assert [(miesiac, Decimal(kol15)) for miesiac, kol15 in korekty] == [("2026-04", Decimal("-920.00"))]


def test_srodek_bez_prawa_z_wpisu_sprzed_migracji_dostaje_pierwszy_wybor_bez_korekty(cfg, conn):
    """Licencja zapisana przed migracją 0216 jako środek trwały, prawo puste. Pierwszy wybór „pelne” niczego w koszcie
    nie zmienia (VAT nieodliczony 0,00 zł), więc nie ma ani korekty, ani odmowy. Ręcznie: netto 1 000,00 zł, VAT 230,00 zł,
    K_41 po wyborze = 230,00 zł, a wiersz zakupu idzie jako środek."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA_BIEZACA, odliczenie="pelne", srodek_trwaly=True)
    _zasiej_wpis_sprzed_klucza(conn, wynik.faktura_zakupu_id)

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
    )

    _krotki(conn)
    assert conn.execute(
        "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone() == ("pelne",)
    assert conn.execute(
        "SELECT srodek_trwaly, k_41 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone() == (1, "230.00")
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0


def test_import_bez_wiersza_po_zmianie_statusu_dostaje_wiersz_przy_wyborze_prawa(cfg, conn):
    """Import z dnia dzisiejszego zapisany, gdy podatnik był zwolniony: bez wiersza rejestru. Potem status na czynny
    (rejestracja z datą wsteczną). Wybór „pelne” zakłada wiersz. Ręcznie: 1000,00 zł netto, VAT 23 % = 230,00 zł,
    więc K_29 = 1000,00, K_30 = 230,00 i K_43 = 230,00 zł. Przed poprawką odmowa „nie ma wiersza zakupu”."""
    oznacz_profil_vat(conn, status_vat="zwolniony")
    wynik = _dodaj(cfg, conn, _REKLAMA_BIEZACA, odliczenie=None)
    assert wynik.rejestr_import_id is None
    conn.execute("UPDATE profil_podatkowy SET status_vat = 'czynny'")
    conn.commit()

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
    )

    _krotki(conn)
    assert conn.execute("SELECT k_29, k_30 FROM rejestr_vat_import_uslug").fetchall() == [("1000.00", "230.00")]
    assert conn.execute(
        "SELECT prawo_do_odliczenia, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (wynik.faktura_zakupu_id,),
    ).fetchone() == ("pelne", "230.00")


def test_jpk_odmawia_importu_bez_wiersza_gdy_podatnik_jest_czynny(cfg, conn):
    """Ten sam import po zmianie statusu na czynny, zanim ktoś ustawił prawo: JPK za wrzesień odmawia z poleceniem,
    zamiast wygenerować plik bez importu, który do rejestru po cichu nie wszedł."""
    oznacz_profil_vat(conn, status_vat="zwolniony")
    _dodaj(cfg, conn, _REKLAMA, odliczenie=None)
    conn.execute("UPDATE profil_podatkowy SET status_vat = 'czynny'")
    conn.commit()

    with pytest.raises(NieprawidloweDaneError, match="import-uslug-odliczenie") as blad:
        jpk_dane.zbierz(conn, "2026-09", cfg=cfg)

    assert blad.value.kod == "rejestr_vat.import_uslug_bez_wiersza"


def test_korekta_po_zmianie_odswieza_plik_kpir_roku(cfg, conn):
    """Zmiana „pelne” na „brak” dopisuje korektę kosztu do KPiR. Plik `kpir-2026.csv` z eksportu po dodaniu faktury
    nie ma jej, a po zmianie ma ją od razu, bez czekania na następną operację, która go przepisze."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA_BIEZACA, odliczenie="pelne")
    assert wynik.eksport, "po dodaniu faktury program musi wyeksportować KPiR"
    assert not any(b"Korekta kosztu o VAT importu" in sciezka.read_bytes() for sciezka in wynik.eksport)

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
    )

    assert any(b"Korekta kosztu o VAT importu" in sciezka.read_bytes() for sciezka in wynik.eksport)


def _zasiej_wpis_sprzed_klucza(conn, faktura_zakupu_id: int, *, kol15: str | None = None) -> None:
    """Wpis taki, jaki zapisało wydanie 0.1.0: w dzienniku nie ma `vat_nieodliczony`, a prawo importu jest puste
    (migracja 0216 przyszła później). `kol15` nadpisuje koszt KPiR, gdy trzeba zasymulować inny zapis."""
    conn.execute(
        "UPDATE dziennik_zdarzen SET dane_po = json_remove(dane_po, '$.vat_nieodliczony') "
        "WHERE operacja = 'ksiegowanie_faktury_zakupu' AND json_extract(dane_po, '$.faktura_zakupu_id') = ?",
        (faktura_zakupu_id,),
    )
    conn.execute("UPDATE faktura_zakupu SET prawo_do_odliczenia_importu = NULL WHERE id = ?", (faktura_zakupu_id,))
    if kol15 is not None:
        conn.execute(
            "UPDATE kpir_wpis SET kol15_pozostale_wydatki = ? WHERE id = (SELECT json_extract(dane_po, '$.kpir_wpis_id') "
            "FROM dziennik_zdarzen WHERE operacja = 'ksiegowanie_faktury_zakupu' "
            "AND json_extract(dane_po, '$.faktura_zakupu_id') = ?)",
            (kol15, faktura_zakupu_id),
        )
    conn.commit()


def test_wpis_sprzed_klucza_odtwarza_vat_z_kpir_i_rejestru(cfg, conn):
    # Koszt KPiR 1000,00 zł to netto, a rejestr ma K_43 230,00 zł (pełne): VAT w koszcie to 1000,00 − 1000,00 = 0,00 zł,
    # zgodnie z 230,00 − 230,00. Odmowy nie ma. Wybór „brak” dopisuje 230,00 zł do kosztu w miesiącu importu.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA_BIEZACA, odliczenie="pelne")
    _zasiej_wpis_sprzed_klucza(conn, wynik.faktura_zakupu_id)

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
    )

    _krotki(conn)
    assert conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny' "
        "AND kol8_opis LIKE 'Korekta kosztu o VAT importu%'"
    ).fetchall() == [("230.00",)]


def test_wpis_sprzed_klucza_bez_odtworzenia_prosi_o_kwote_i_przyjmuje_ja(cfg, conn):
    # Koszt KPiR 0,00 zł przy wpisie sprzed klucza nie godzi się z netto (różnica −1000,00 zł), więc program
    # nie zgaduje: odmawia i prosi o kwotę VAT w koszcie. Podanie 0,00 zł przyjmuje, korekta to +230,00 zł.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA_BIEZACA, odliczenie="pelne")
    _zasiej_wpis_sprzed_klucza(conn, wynik.faktura_zakupu_id, kol15="0.00")

    with pytest.raises(NieprawidloweDaneError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
        )

    assert blad.value.kod == "kpir.vat_zaksiegowany_wymagany"
    assert "230.00 zł" in str(blad.value)
    _krotki(conn)
    assert conn.execute("SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)).fetchone() == (None,)
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="brak",
        vat_zaksiegowany="0",
    )

    _krotki(conn)
    assert conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny' "
        "AND kol8_opis LIKE 'Korekta kosztu o VAT importu%'"
    ).fetchall() == [("230.00",)]


@pytest.mark.parametrize("podana", ["100", "300"])
def test_podana_kwota_vat_w_koszcie_sprzeczna_albo_poza_zakresem_odmawia(cfg, conn, podana):
    # Wpis z kluczem mówi 0,00 zł. Podane 100,00 zł jest sprzeczne z zapisem; 300,00 zł jest poza zakresem 0..230,00 zł.
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA_BIEZACA, odliczenie="pelne")

    with pytest.raises(NieprawidloweDaneError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg,
            conn,
            kontekst=_kontekst(),
            faktura_zakupu_id=wynik.faktura_zakupu_id,
            odliczenie="brak",
            vat_zaksiegowany=podana,
        )

    assert blad.value.kod == "kpir.vat_zaksiegowany_zly"
    _krotki(conn)
    assert conn.execute(
        "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone() == ("pelne",)


def test_zestawienie_zwolnionego_pokazuje_vat_9m_jako_nalezny_az_do_wplaty(cfg, conn):
    """Zwolniona JDG, reklama z Irlandii 1000,00 zł netto: VAT-9M 230,00 zł (23 % z 1000,00) za wrzesień 2026,
    termin 26.10.2026 (25.10.2026 to niedziela). Zestawienie za 2026 na 20.12.2026: należne VAT 230,00 zł,
    bez wpłaty brakuje 230,00 zł, a uwaga niesie kwotę, miesiąc i termin VAT-9M. Po wpłacie 230,00 zł za wrzesień
    różnica wynosi zero."""
    oznacz_profil_vat(conn, status_vat="zwolniony")
    _dodaj(cfg, conn, _REKLAMA, odliczenie=None)

    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZIS)
    wiersz_vat = dane.wiersze[0]
    assert wiersz_vat.nalezne.kwota == Decimal("230.00")
    assert wiersz_vat.roznica_tekst == "brakuje 230,00 zł"
    assert any("VAT-9M" in uwaga and "2026-09" in uwaga and "2026-10-26" in uwaga for uwaga in dane.uwagi)

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 10, 26),
        okres="2026-09",
        kwota=Decimal("230.00"),
    )
    dane = uslugi_ile_odlozyc.zestawienie_roczne(cfg, conn, 2026, dzisiaj=_DZIS)
    assert dane.wiersze[0].roznica_tekst == "wyrównane"


def test_wycofanie_importu_zwolnionego_nie_ma_wiersza_i_mowi_o_vat_9m(cfg, conn):
    """Podatnik zwolniony nie ma wiersza rejestru ani JPK: VAT z importu idzie do VAT-9M, a koszt z VAT stornuje się
    w miesiącu wycofania. Reklama z Irlandii 1000 zł: VAT 230 zł, koszt 1230 zł. Po wycofaniu koszty miesiąca to 0,00 zł,
    a komunikat wskazuje VAT-9M, nie JPK. Przed poprawką wycofanie nie przyjmuje rodzaju (TypeError)."""
    oznacz_profil_vat(conn, status_vat="zwolniony")
    wynik = _dodaj(cfg, conn, _REKLAMA, odliczenie=None)
    assert _koszty_kpir(conn, "2026-09") == Decimal("1230.00")

    komunikat = uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id,
        data_storna="2026-09-08", powod="pomyłka", rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
    )

    assert _koszty_kpir(conn, "2026-09") == Decimal("0")
    assert "VAT-9M" in komunikat and "JPK" not in komunikat
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_import_uslug").fetchone()[0] == 0
