"""Usługa pożyczki między spółką a wspólnikiem na bazie: wiersz, komunikat PCC i odmowa bez zapisu.

Przepis: pożyczka od wspólnika jest zwolniona z PCC (art. 9 pkt 10 lit. i ustawy o PCC), a pożyczka
spółki wspólnikowi nie ma pozycji spółki; podatek 0,5 % płaci wspólnik (art. 4 pkt 7). Spółka nie
ma terminu w skrzynce w żadnym kierunku, więc test sprawdza wiersz, dziennik i komunikat.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.podatki import pcc
from eliczydlo.uslugi import pozyczka_wspolnika as uslugi_pozyczka
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy


def _otworz(wynik):
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    polaczenie = db.polacz(wynik.sciezka_bazy)
    polaczenie.row_factory = sqlite3.Row
    return cfg, polaczenie


@pytest.fixture
def spolka(dwa_podmioty_jdg_i_spolka):
    cfg, conn = _otworz(dwa_podmioty_jdg_i_spolka.spolka)
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(dwa_podmioty_jdg_i_spolka):
    cfg, conn = _otworz(dwa_podmioty_jdg_i_spolka.jdg)
    yield cfg, conn
    conn.close()


def _pozyczka(cfg, conn, nip=NIP_TESTOWY_SPOLKA, **zmiany):
    dane = dict(
        kontekst=kontekst_testowy("pożyczka wspólnika", nip=nip),
        kierunek=pcc.POZYCZKA_OD_WSPOLNIKA,
        wspolnik="Wspólnik Pierwszy",
        data=date(2027, 3, 10),
        kwota=Decimal("20000.00"),
    )
    dane.update(zmiany)
    return uslugi_pozyczka.zapisz_pozyczke_wspolnika(cfg, conn, **dane)


def _wiersze(conn):
    return conn.execute("SELECT kierunek, wspolnik, data, kwota_grosze FROM pozyczka_wspolnika").fetchall()


def test_wspolnik_pozycza_spolce_jest_zwolniony_i_bez_pozycji(spolka):
    cfg, conn = spolka
    wynik = _pozyczka(cfg, conn)

    assert wynik.rozstrzygniecie.zwolniona is True
    assert wynik.rozstrzygniecie.platnik is None
    assert "art. 9 pkt 10 lit. i" in wynik.komunikat
    assert "nie wpisuje pozycji" in wynik.komunikat
    assert [tuple(w) for w in _wiersze(conn)] == [
        ("od_wspolnika", "Wspólnik Pierwszy", "2027-03-10", 2000000),
    ]
    # Pożyczka spółki nie wchodzi do rejestru czynności JDG, a więc nie ma terminu PCC.
    assert conn.execute("SELECT COUNT(*) FROM czynnosc_cywilnoprawna").fetchone()[0] == 0


def test_spolka_pozycza_wspolnikowi_komunikat_mowi_ze_podatek_placi_wspolnik(spolka):
    cfg, conn = spolka
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"), podatnik_vat=False)

    assert wynik.rozstrzygniecie.zwolniona is False
    assert wynik.rozstrzygniecie.platnik == "wspólnik"
    assert "spółka nie ma pozycji PCC" in wynik.komunikat
    assert "płaci wspólnik (art. 4 pkt 7" in wynik.komunikat
    # Stawka 0,5 % idzie z reguły PCC_POZYCZKA_STAWKA (art. 7 ust. 1 pkt 4 ustawy o PCC), nie z tekstu.
    assert "Stawka 0,5 % od kwoty pożyczki." in wynik.komunikat
    assert [tuple(w) for w in _wiersze(conn)] == [
        ("dla_wspolnika", "Wspólnik Pierwszy", "2027-03-10", 5000000),
    ]


@pytest.mark.parametrize(
    ("kwota", "zwolniona"),
    [(Decimal("500.00"), True), (Decimal("1000.00"), True), (Decimal("1000.01"), False)],
)
def test_spolka_pozycza_wspolnikowi_do_1000_zl_jest_zwolniona(spolka, kwota, zwolniona):
    # Art. 9 pkt 10 lit. d ustawy o PCC: 1000,00 zł jeszcze się mieści (nie przekracza), 1000,01 zł już nie.
    cfg, conn = spolka
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=kwota, podatnik_vat=False)

    assert wynik.rozstrzygniecie.zwolniona is zwolniona
    assert (wynik.rozstrzygniecie.platnik is None) is zwolniona
    assert ("Stawka" in wynik.komunikat) is (not zwolniona)


def test_wpis_trafia_do_dziennika_z_kierunkiem_i_kwota(spolka):
    cfg, conn = spolka
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, podatnik_vat=False)

    wpisy = conn.execute(
        "SELECT encja_id, dane_po FROM dziennik_zdarzen WHERE operacja = 'pozyczka_wspolnika_wpis'"
    ).fetchall()
    assert [w["encja_id"] for w in wpisy] == [wynik.id]
    assert '"kierunek": "dla_wspolnika"' in wpisy[0]["dane_po"]
    assert '"kwota_grosze": 2000000' in wpisy[0]["dane_po"]
    assert '"podatnik_vat": false' in wpisy[0]["dane_po"]


def test_dla_wspolnika_bez_odpowiedzi_o_podatniku_vat_odmawia_przed_zapisem(spolka):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("100000.00"))

    assert blad.value.kod == "pozyczka_wspolnika.podatnik_vat"
    assert _wiersze(conn) == []
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'pozyczka_wspolnika_wpis'"
    ).fetchone()[0] == 0


def test_dla_wspolnika_od_podatnika_vat_jest_zwolniona_przy_100_000_zl(spolka):
    # 100 000 zł = 10 000 000 gr. Zwolnienie z VAT pożyczki wyłącza PCC, więc 0,5 % (500 zł) nie powstaje.
    cfg, conn = spolka
    wynik = _pozyczka(
        cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("100000.00"), podatnik_vat=True
    )

    assert wynik.rozstrzygniecie.zwolniona is True
    assert wynik.rozstrzygniecie.platnik is None
    assert "art. 2 pkt 4 lit. b" in wynik.komunikat
    assert "Stawka" not in wynik.komunikat
    assert [tuple(w) for w in _wiersze(conn)] == [
        ("dla_wspolnika", "Wspólnik Pierwszy", "2027-03-10", 10000000),
    ]


def test_dla_wspolnika_od_podatnika_nie_vat_100_000_zl_placi_wspolnik_0_5_procent(spolka):
    # 100 000 zł x 0,5 % = 500 zł po stronie wspólnika (art. 4 pkt 7 ustawy o PCC).
    cfg, conn = spolka
    wynik = _pozyczka(
        cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("100000.00"), podatnik_vat=False
    )

    assert wynik.rozstrzygniecie.zwolniona is False
    assert wynik.rozstrzygniecie.platnik == "wspólnik"
    assert "Stawka 0,5 % od kwoty pożyczki." in wynik.komunikat


def test_dla_wspolnika_sprzed_okna_progu_zapisuje_z_komunikatem_bez_rozstrzygniecia(spolka):
    # Pożyczka 15.12.2025 na 1 500 zł. Próg 1000 zł obowiązuje od 1.01.2026, więc dla tej daty program nie zna zwolnienia
    # i nie rozstrzyga go. Wpis się zapisuje z komunikatem, a zwolniona i płatnik zostają nieustalone.
    cfg, conn = spolka
    wynik = _pozyczka(
        cfg,
        conn,
        kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA,
        kwota=Decimal("1500.00"),
        podatnik_vat=False,
        data=date(2025, 12, 15),
    )

    assert wynik.rozstrzygniecie.zwolniona is None
    assert wynik.rozstrzygniecie.platnik is None
    assert "2025-12-15" in wynik.komunikat
    assert "program nie rozstrzyga" in wynik.komunikat
    assert [tuple(w) for w in _wiersze(conn)] == [
        ("dla_wspolnika", "Wspólnik Pierwszy", "2025-12-15", 150000),
    ]


@pytest.mark.parametrize("kierunek", ["", "kto_wie", "od_wspolnika_ale_zle"])
def test_nieznany_kierunek_odmawia_i_nic_nie_zapisuje(spolka, kierunek):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozyczka(cfg, conn, kierunek=kierunek)

    assert blad.value.kod == "pozyczka_wspolnika.kierunek"
    assert _wiersze(conn) == []


@pytest.mark.parametrize("kwota", [Decimal("0"), Decimal("-5"), Decimal("100.001")])
def test_kwota_zero_ujemna_lub_z_ulamkiem_grosza_odmawia(spolka, kwota):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozyczka(cfg, conn, kwota=kwota)

    assert blad.value.kod == "pozyczka_wspolnika.kwota"
    assert _wiersze(conn) == []


def test_brak_nazwy_wspolnika_odmawia_i_nic_nie_zapisuje(spolka):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozyczka(cfg, conn, wspolnik="   ")

    assert blad.value.kod == "pozyczka_wspolnika.wspolnik"
    assert _wiersze(conn) == []


@pytest.mark.parametrize("kierunek", [pcc.POZYCZKA_OD_WSPOLNIKA, pcc.POZYCZKA_DLA_WSPOLNIKA])
def test_jdg_odmawia_pozyczki_ze_wspolnikiem_zanim_cokolwiek_zapisze(jdg, kierunek):
    cfg, conn = jdg

    with pytest.raises(NieprawidloweDaneError) as blad:
        _pozyczka(cfg, conn, nip=NIP_TESTOWY, kierunek=kierunek)

    assert blad.value.kod == "place.wspolnik_tylko_spolka"
    assert "ekran Czynności cywilnoprawne" in str(blad.value)
    assert _wiersze(conn) == []
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'pozyczka_wspolnika_wpis'"
    ).fetchone()[0] == 0
