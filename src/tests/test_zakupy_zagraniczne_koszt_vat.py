"""Nieodliczony VAT importu usług wchodzi do kosztu KPiR albo wartości początkowej środka (C080#1, C215#1).

Oczekiwane kwoty liczone ręcznie: import 10 000 zł netto w PLN, VAT 23 % = 2 300 zł.
  - `brak`: nic nie odliczasz, koszt 10 000 + 2 300 = 12 300 zł;
  - `pojazd-50`: połowa VAT odliczona przy proporcji 100 %, koszt 10 000 + 1 150 = 11 150 zł;
  - `pojazd-50` przy proporcji 60 %: odliczasz 2 300 × 0,5 × 0,6 = 690 zł, koszt 10 000 + 1 610 = 11 610 zł;
  - proporcja 60 %: odliczasz 1 380 zł, koszt 10 000 + 920 = 10 920 zł.
Środek trwały 9 000 zł z `brak`: wartość początkowa 9 000 + 2 070 = 11 070 zł, więc koszt
w KPiR zostaje zerem, a koszt idzie odpisami.
"""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi import zakupy_zagraniczne
from tests.conftest import oznacz_profil_vat
from tests.test_zakupy_zagraniczne import (
    _DOSTAWCA_A,
    _IMPORT_10000,
    _dodaj,
    _dodaj_z_datami,
    _kontekst,
    _koszty_kpir,
    cfg,
    conn,
)

_IMPORT_9000_SRODEK = ("2026-09-08", "DA-SRODEK-1", _DOSTAWCA_A, "PLN", "9000.00", None, None, "9000.00", "0")


@pytest.mark.parametrize(
    ("odliczenie", "oczekiwany_koszt"),
    [("brak", "12300.00"), ("pojazd-50", "11150.00")],
)
def test_nieodliczony_vat_importu_wchodzi_do_kosztu_kpir(cfg, conn, monkeypatch, odliczenie, oczekiwany_koszt):
    # Proporcja art. 90 ustawiona na 100 %: pojazd-50 odlicza połowę VAT, a brak nie odlicza nic.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    # pojazd-50 daje podstawę pojazd_86a: bez rodzaju samochodu program odmawia. Ten test bada VAT i koszt, a nie
    # limit samochodu, więc rodzaj `bez_limitu` (zakup, którego limit nie dotyczy).
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000, odliczenie=odliczenie, samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu")
    )

    assert _koszty_kpir(conn, wynik.okres) == Decimal(oczekiwany_koszt)
    assert wynik.koszt_pln == Decimal(oczekiwany_koszt)


def test_nieodliczony_vat_przy_proporcji_art90_wchodzi_do_kosztu(cfg, conn, monkeypatch):
    monkeypatch.setattr(
        korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("0.60"))
    )
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_10000, odliczenie="proporcja-art90")

    assert _koszty_kpir(conn, wynik.okres) == Decimal("10920.00")
    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup"
    ).fetchall()] == [("10000.00", "1380.00")]


def test_pojazd_50_przy_proporcji_60_proc_odlicza_udzial_razy_proporcja(cfg, conn, monkeypatch):
    # Ręcznie: VAT 2 300 zł, pojazd 50 % i proporcja 60 %: 2 300 × 0,5 × 0,6 = 690 zł odliczone. Koszt 10 000 +
    # (2 300 − 690) = 11 610 zł. Samo 50 % dawałoby 1 150 zł odliczone, czyli koszt 11 150 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("0.60")))
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu"),
    )

    assert _koszty_kpir(conn, wynik.okres) == Decimal("11610.00")
    assert [tuple(w) for w in conn.execute(
        "SELECT k_42, k_43 FROM rejestr_vat_zakup"
    ).fetchall()] == [("10000.00", "690.00")]


def test_srodek_z_importem_brak_idzie_z_vat_do_wartosci_poczatkowej(cfg, conn):
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _IMPORT_9000_SRODEK, odliczenie="brak", srodek_trwaly=True)

    # Wartość początkowa 11 070 zł przekracza 10 000 zł: koszt w KPiR zero, odpisami z ewidencji.
    assert wynik.koszt_pln == Decimal("11070.00")
    assert _koszty_kpir(conn, wynik.okres) == Decimal("0")


def test_import_pojazd_50_bez_rodzaju_samochodu_odmawia_bez_wiersza(cfg, conn, monkeypatch):
    # pojazd-50 daje podstawę pojazd_86a: bez rodzaju program nie zna limitu z pkt 46, 46a, 47, więc odmawia przed zapisem
    # faktury. Nie zostaje ani faktura, ani wpis KPiR. Dla kontrastu rodzaj `bez_limitu` przechodzi: koszt 10 000 +
    # połowa VAT 1 150 = 11 150 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pojazd-50")
    assert blad.value.kod == "kpir.pojazd_86a_bez_rodzaju_samochodu"
    assert "bez_limitu" in str(blad.value)
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    # Fixture zapisuje remanent początkowy jako wpis KPiR (zrodlo_typ = 'remanent_poczatkowy'), więc liczy się
    # tylko wpis z tej faktury.
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0

    wynik = _dodaj(
        cfg, conn, _IMPORT_10000, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu"),
    )
    assert _koszty_kpir(conn, wynik.okres) == Decimal("11150.00")


# Import z grudnia 2026: zmiana prawa w miesiącu importu, więc bez pytania o rodzaj zmiany. Zegar ustalony na sztywno,
# żeby wynik nie zależał od dnia, w którym biegną testy.
_REKLAMA_GRUDZIEN = ("2026-12-20", "DA-POZA-1", _DOSTAWCA_A, "PLN", "1000.00", None, None, "1230.00", "230.00")


@pytest.fixture
def zegar_grudzien(monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 12, 20, 10, 0, tzinfo=UTC))


def _import_w_zamknietym_grudniu(cfg, conn) -> int:
    """Reklama 1000 zł netto, VAT 23 % = 230 zł, pełne odliczenie; potem zamknięty grudzień KPiR."""
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(cfg, conn, _REKLAMA_GRUDZIEN, odliczenie="pelne")
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-12")
    return wynik.faktura_zakupu_id


def test_zamkniety_miesiac_z_potwierdzeniem_zmienia_rejestr_a_nie_kpir(cfg, conn, zegar_grudzien):
    # Ręcznie: pełne → brak. VAT 230 zł przestaje być odliczony i wchodzi do kosztu, czyli koszt rośnie o 230 zł.
    # Miesiąc 2026-12 jest zamknięty: rejestr VAT przechodzi na brak (K_43 = 0), koszt w KPiR zostaje 1000 zł,
    # a korekta −230 zł (zwiększenie kosztu) idzie do dziennika operacją poza programem, nie do KPiR.
    faktura_id = _import_w_zamknietym_grudniu(cfg, conn)

    uwaga = zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id, odliczenie="brak",
        koszt_poza_programem=True,
    )

    assert "230.00 zł" in uwaga
    assert "2026-12" in uwaga
    conn.row_factory = None
    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_zakup").fetchone() == ("brak",)
    assert Decimal(conn.execute("SELECT k_43 FROM rejestr_vat_zakup").fetchone()[0] or "0") == Decimal("0")
    assert _koszty_kpir(conn, "2026-12") == Decimal("1000.00")
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0
    wpisy = conn.execute(
        "SELECT json_extract(dane_po, '$.kwota_vat'), json_extract(dane_po, '$.faktura_zakupu_id') "
        "FROM dziennik_zdarzen WHERE operacja = 'korekta_kosztu_vat_poza_programem'"
    ).fetchall()
    assert [(Decimal(kwota), id_faktury) for kwota, id_faktury in wpisy] == [(Decimal("-230.00"), faktura_id)]


def test_zamkniety_miesiac_bez_potwierdzenia_odmawia_i_nic_nie_zmienia(cfg, conn, zegar_grudzien):
    # Bez `koszt_poza_programem` korekta do zamkniętego grudnia to odmowa przed zmianą rejestru. Odmowa podaje,
    # czym potwierdzić, i nic nie zostaje zapisane.
    faktura_id = _import_w_zamknietym_grudniu(cfg, conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id, odliczenie="brak"
        )

    assert blad.value.kod == "kpir.miesiac_zamkniety"
    assert "--koszt-poza-programem" in str(blad.value)
    assert "zaznacz pole potwierdzenia" in str(blad.value)
    conn.row_factory = None
    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_zakup").fetchone() == ("pelne",)
    assert conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'korekta_kosztu_vat_poza_programem'").fetchone()[0] == 0


def test_druga_zmiana_z_potwierdzeniem_podaje_roznice_od_poprzedniego_stanu(cfg, conn, zegar_grudzien):
    # Pełne → brak: dziennik −230 zł. Brak → pełne: VAT 230 zł znów odliczony, więc z kosztu schodzi 230 zł.
    # Po pierwszej zmianie VAT w koszcie to 230 zł, po drugiej 0, więc różnica to 230 zł, a nie 460 zł.
    # Suma dziennika wraca do zera, koszt do 1000 zł.
    faktura_id = _import_w_zamknietym_grudniu(cfg, conn)
    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id, odliczenie="brak",
        koszt_poza_programem=True,
    )

    uwaga = zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id, odliczenie="pelne",
        koszt_poza_programem=True,
    )

    assert "230.00 zł" in uwaga
    conn.row_factory = None
    kwoty = conn.execute(
        "SELECT json_extract(dane_po, '$.kwota_vat') FROM dziennik_zdarzen "
        "WHERE operacja = 'korekta_kosztu_vat_poza_programem' ORDER BY id"
    ).fetchall()
    assert [Decimal(k) for (k,) in kwoty] == [Decimal("-230.00"), Decimal("230.00")]
    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_zakup").fetchone() == ("pelne",)
    assert _koszty_kpir(conn, "2026-12") == Decimal("1000.00")


def test_import_uslug_bez_kolumny_kosztu_ksieguje_do_kolumny_15(cfg, conn):
    # Kolumna bez wyboru to przy imporcie usług nadal 15 (pozostałe wydatki): odmowa dotyczy tylko dostawy towaru z art. 17.
    oznacz_profil_vat(conn, status_vat="czynny")
    _dodaj(cfg, conn, _IMPORT_10000, odliczenie="pelne", kolumna_kosztu=None)

    conn.row_factory = None
    kolumny = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'"
    ).fetchall()
    assert [Decimal(k) for (k,) in kolumny] == [Decimal("10000.00")]


# Import 10 000 zł netto, VAT 23 % = 2 300 zł, w grudniu 2026 (zmiana w miesiącu importu, bez pytania o rodzaj).
_IMPORT_10000_GRUDZIEN = ("2026-12-20", "DA-LIMIT-1", _DOSTAWCA_A, "PLN", "10000.00", None, None, "10000.00", "0")


def test_korekta_po_zmianie_na_pelne_zmniejsza_koszt_o_vat_objety_limitem_samochodu(cfg, conn, zegar_grudzien, monkeypatch):
    # Ręcznie: pojazd 50 % przy proporcji 100 %: odlicza 2 300 × 0,5 = 1 150 zł, nieodliczone 1 150 zł. Samochód mieszany:
    # koszt używania to 75 % wydatku (art. 23 ust. 1 pkt 46a), więc koszt = 0,75 × (10 000 + 1 150) = 8 362,50 zł.
    # Po zmianie na pełne koszt = 0,75 × 10 000 = 7 500 zł. Korekta zmniejsza koszt o 862,50 zł, a nie o VAT 1 150 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000_GRUDZIEN, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="uzywanie_mieszane"),
    )
    assert _koszty_kpir(conn, "2026-12") == Decimal("8362.50")

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
    )

    conn.row_factory = None
    korekty = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'"
    ).fetchall()
    assert [Decimal(k) for (k,) in korekty] == [Decimal("-862.50")]
    assert _koszty_kpir(conn, "2026-12") == Decimal("7500.00")


def _usluga_grudzien_faktura_styczen(cfg, conn):
    """Usługa wykonana 20.12.2026 (obowiązek w 2026), faktura z 5.01.2027, zapisane prawo „brak”. Netto 1000,00 zł w PLN."""
    oznacz_profil_vat(conn, status_vat="czynny")
    # Faktura z 2027 księguje się w KPiR 2027, a ten rok potrzebuje własnego remanentu początkowego.
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    return _dodaj_z_datami(
        cfg,
        conn,
        wystawienia="2027-01-05",
        wykonania="2026-12-20",
        zaplaty="2027-01-05",
        numer="DA-ROK-1",
        waluta="PLN",
        netto="1000.00",
        odliczenie="brak",
    )


def test_zmiana_prawa_odswieza_csv_roku_obowiazku_i_roku_korekty(cfg, conn, monkeypatch):
    """Zmiana z „brak” na „pelne” (poprawa błędu) zmienia K_43 w rejestrze za 2026, bo tam jest wiersz importu, a korekta
    kosztu idzie do 2027. Eksport odświeża oba lata, więc plik za 2026 pokazuje VAT 230,00 zł od razu. Ręcznie:
    1000,00 zł netto, VAT 23 % = 230,00 zł."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))
    wynik = _usluga_grudzien_faktura_styczen(cfg, conn)
    csv_zakupu = cfg.sciezka("eksport") / "rejestr-vat-zakup-2026.csv"

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg,
        conn,
        kontekst=_kontekst(),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
        odliczenie="pelne",
        rodzaj_zmiany="poprawa_bledu",
    )

    with csv_zakupu.open(encoding="utf-8", newline="") as f:
        wiersze = list(csv.DictReader(f))
    assert [w["k_43"] for w in wiersze] == ["230.00"]


def test_zmiana_wycofana_nie_odswieza_csv(cfg, conn, monkeypatch):
    """Ta sama zmiana w transakcji, która pęka po wywołaniu: nic nie zostało zatwierdzone, więc plik za 2026 i 2027
    zostaje taki, jaki był przed zmianą. Eksport idzie dopiero po zatwierdzeniu."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))
    wynik = _usluga_grudzien_faktura_styczen(cfg, conn)
    csv_zakupu = cfg.sciezka("eksport") / "rejestr-vat-zakup-2026.csv"
    csv_kpir_2027 = cfg.sciezka("eksport") / "kpir-2027.csv"
    przed = csv_zakupu.read_bytes()
    przed_kpir_2027 = csv_kpir_2027.read_bytes()

    with pytest.raises(RuntimeError):
        with transakcja(conn):
            zakupy_zagraniczne.ustaw_odliczenie(
                cfg,
                conn,
                kontekst=_kontekst(),
                faktura_zakupu_id=wynik.faktura_zakupu_id,
                odliczenie="pelne",
                rodzaj_zmiany="poprawa_bledu",
            )
            raise RuntimeError("wycofanie w teście")

    assert csv_zakupu.read_bytes() == przed
    assert csv_kpir_2027.read_bytes() == przed_kpir_2027


def test_powrot_do_pojazd_50_po_limicie_nie_liczy_vat_dwa_razy(cfg, conn, zegar_grudzien, monkeypatch):
    # Ciąg: pojazd 50 % → pełne (koszt −862,50 zł) → pojazd 50 % (koszt +862,50 zł). Dziennik niesie VAT (1 150 zł, potem
    # −1 150 zł), więc druga korekta liczy się od 0 VAT w koszcie, a nie od 1 150 zł drugi raz. Koszt wraca do 8 362,50 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000_GRUDZIEN, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="uzywanie_mieszane"),
    )
    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne"
    )

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pojazd-50"
    )

    conn.row_factory = None
    korekty = conn.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny' ORDER BY id"
    ).fetchall()
    assert [Decimal(k) for (k,) in korekty] == [Decimal("-862.50"), Decimal("862.50")]
    assert _koszty_kpir(conn, "2026-12") == Decimal("8362.50")


def test_zamkniety_miesiac_zapisuje_w_dzienniku_kwote_kosztu_obok_vat(cfg, conn, zegar_grudzien, monkeypatch):
    """Ręcznie: 10 000 zł netto, VAT 2 300 zł, pojazd 50 % przy proporcji 100 %: odlicza 1 150 zł, koszt
    0,75 × (10 000 + 1 150) = 8 362,50 zł. Po pełnym odliczeniu koszt 0,75 × 10 000 = 7 500 zł, więc zmiana kosztu
    to 862,50 zł, a zmiana VAT 1 150 zł. Komunikat i dziennik niosą 862,50 zł, bo tę kwotę rozlicza się poza programem."""
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000_GRUDZIEN, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="uzywanie_mieszane"),
    )
    kpir_zamkniecie.zamknij_miesiac(conn, "2026-12")

    uwaga = zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne",
        koszt_poza_programem=True,
    )

    assert "862.50 zł" in uwaga
    assert _koszty_kpir(conn, "2026-12") == Decimal("8362.50")
    conn.row_factory = None
    wpisy = conn.execute(
        "SELECT json_extract(dane_po, '$.kwota_vat'), json_extract(dane_po, '$.kwota_kosztu') "
        "FROM dziennik_zdarzen WHERE operacja = 'korekta_kosztu_vat_poza_programem' ORDER BY id"
    ).fetchall()
    assert [(Decimal(vat), Decimal(koszt)) for vat, koszt in wpisy] == [(Decimal("1150.00"), Decimal("862.50"))]


def test_zaokraglenie_kosztu_do_zera_zmienia_rejestr_i_zostawia_wpis_w_dzienniku(
    cfg, conn, zegar_grudzien, monkeypatch
):
    """Ręcznie: pojazd 50 % przy proporcji 100 %, VAT 2 300 zł, nieodliczone 1 150 zł. Przejście na „pełne” zmienia VAT
    w koszcie o 1 150 zł, ale koszt po limicie samochodu zostaje 8 362,50 zł (0,75 × (10 000 + 1 150)), bo zmiana
    kosztu zaokrągla się do zera. Rejestr VAT przechodzi na „pełne” (K_43 = 2 300 zł), KPiR zostaje bez korekty,
    a dziennik niesie 1 150 zł VAT z zerową zmianą kosztu, bo `_vat_zaksiegowany` liczy VAT w koszcie z dziennika.
    Zaokrąglenie do zera symuluje stała z `_koszt_po_limicie`, ustawiona dopiero po księgowaniu importu."""
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000_GRUDZIEN, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="uzywanie_mieszane"),
    )
    monkeypatch.setattr(zakupy_zagraniczne, "_koszt_po_limicie", lambda *_a, **_k: Decimal("8362.50"))

    uwaga = zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne",
    )

    assert "1150.00 zł" in uwaga
    assert _koszty_kpir(conn, "2026-12") == Decimal("8362.50")
    conn.row_factory = None
    assert conn.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_zakup").fetchone() == ("pelne",)
    assert Decimal(conn.execute("SELECT k_43 FROM rejestr_vat_zakup").fetchone()[0]) == Decimal("2300.00")
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0
    wpisy = conn.execute(
        "SELECT json_extract(dane_po, '$.kwota_vat'), json_extract(dane_po, '$.kwota_kosztu') "
        "FROM dziennik_zdarzen WHERE operacja = 'korekta_vat_bez_zmiany_kosztu' ORDER BY id"
    ).fetchall()
    assert [(Decimal(vat), Decimal(koszt)) for vat, koszt in wpisy] == [(Decimal("1150.00"), Decimal("0.00"))]


def test_powrot_po_zaokragleniu_do_zera_liczy_vat_z_dziennika(cfg, conn, zegar_grudzien, monkeypatch):
    """Ciąg z poprzedniego testu, potem powrót na pojazd 50 %. VAT w koszcie z dziennika to 1 150 − 1 150 = 0 zł, więc
    powrót zapisuje −1 150 zł (VAT wraca do odliczenia od zera w koszcie, a nie od 2 300 zł). Rejestr wraca na K_43
    = 1 150 zł, a koszt zostaje 8 362,50 zł, bo zmiana kosztu znów zaokrągla się do zera."""
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    oznacz_profil_vat(conn, status_vat="czynny")
    wynik = _dodaj(
        cfg, conn, _IMPORT_10000_GRUDZIEN, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="uzywanie_mieszane"),
    )
    monkeypatch.setattr(zakupy_zagraniczne, "_koszt_po_limicie", lambda *_a, **_k: Decimal("8362.50"))
    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pelne",
    )

    zakupy_zagraniczne.ustaw_odliczenie(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="pojazd-50",
    )

    conn.row_factory = None
    wpisy = conn.execute(
        "SELECT json_extract(dane_po, '$.kwota_vat') FROM dziennik_zdarzen "
        "WHERE operacja = 'korekta_vat_bez_zmiany_kosztu' ORDER BY id"
    ).fetchall()
    assert [Decimal(vat) for (vat,) in wpisy] == [Decimal("1150.00"), Decimal("-1150.00")]
    assert Decimal(conn.execute("SELECT k_43 FROM rejestr_vat_zakup").fetchone()[0]) == Decimal("1150.00")
    assert _koszty_kpir(conn, "2026-12") == Decimal("8362.50")
