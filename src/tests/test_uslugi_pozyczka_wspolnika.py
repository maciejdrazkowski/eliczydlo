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
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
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
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"), oprocentowana=False)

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
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=kwota, oprocentowana=False)

    assert wynik.rozstrzygniecie.zwolniona is zwolniona
    assert (wynik.rozstrzygniecie.platnik is None) is zwolniona
    assert ("Stawka" in wynik.komunikat) is (not zwolniona)


def test_wpis_trafia_do_dziennika_z_kierunkiem_i_kwota(spolka):
    cfg, conn = spolka
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA)

    wpisy = conn.execute(
        "SELECT encja_id, dane_po FROM dziennik_zdarzen WHERE operacja = 'pozyczka_wspolnika_wpis'"
    ).fetchall()
    assert [w["encja_id"] for w in wpisy] == [wynik.id]
    assert '"kierunek": "dla_wspolnika"' in wpisy[0]["dane_po"]
    assert '"kwota_grosze": 2000000' in wpisy[0]["dane_po"]


def test_oprocentowana_pozyczka_dla_wspolnika_przy_czynnym_vat_jest_poza_pcc(spolka, monkeypatch):
    """Oprocentowana pożyczka to usługa zwolniona z VAT (art. 43 ust. 1 pkt 38 ustawy o VAT), a spółka jest
    czynnym podatnikiem VAT, więc art. 2 pkt 4 lit. b ustawy o PCC wyłącza PCC. Bez 0,5 % (50 000 zł × 0,5 % = 250 zł)."""
    cfg, conn = spolka
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda cfg, conn, dzien: "czynny")
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"), oprocentowana=True)

    assert wynik.rozstrzygniecie.zwolniona is True
    assert wynik.rozstrzygniecie.platnik is None
    assert "art. 2 pkt 4 lit. b" in wynik.komunikat
    assert "Stawka" not in wynik.komunikat
    assert [tuple(w) for w in _wiersze(conn)] == [
        ("dla_wspolnika", "Wspólnik Pierwszy", "2027-03-10", 5000000),
    ]


def test_oprocentowana_pozyczka_od_spolki_bez_vat_wraca_pod_pcc(spolka, monkeypatch):
    """Spółka zwolniona podmiotowo z VAT nie wykonuje usługi opodatkowanej ani zwolnionej z VAT, więc PCC wraca:
    50 000 zł × 0,5 % = 250 zł płaci wspólnik."""
    cfg, conn = spolka
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda cfg, conn, dzien: "zwolniony")
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"), oprocentowana=True)

    assert wynik.rozstrzygniecie.zwolniona is False
    assert wynik.rozstrzygniecie.platnik == "wspólnik"
    assert "Stawka 0,5 % od kwoty pożyczki." in wynik.komunikat


def test_dla_wspolnika_bez_odpowiedzi_albo_bez_statusu_vat_odmawia_bez_zapisu(spolka, monkeypatch):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as bez_odpowiedzi:
        _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"))
    assert bez_odpowiedzi.value.kod == "pozyczka_wspolnika.oprocentowanie"

    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda cfg, conn, dzien: "nieustalony")
    with pytest.raises(NieprawidloweDaneError) as bez_statusu:
        _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"), oprocentowana=True)
    assert bez_statusu.value.kod == "pozyczka_wspolnika.status_vat"
    assert _wiersze(conn) == []


def test_lista_zwraca_wpisy_od_najstarszego_z_kwota_w_zlotych(spolka):
    cfg, conn = spolka
    pierwsza = _pozyczka(cfg, conn, kwota=Decimal("20000"))
    druga = _pozyczka(cfg, conn, kwota=Decimal("500.50"), data=date(2027, 4, 1))

    wpisy = uslugi_pozyczka.lista(cfg, conn)

    assert [(w.id, w.kierunek, w.data, w.kwota) for w in wpisy] == [
        (pierwsza.id, "od_wspolnika", date(2027, 3, 10), Decimal("20000.00")),
        (druga.id, "od_wspolnika", date(2027, 4, 1), Decimal("500.50")),
    ]


def test_usuniecie_zdejmuje_wiersz_i_zostawia_stan_sprzed_w_dzienniku(spolka):
    """Pomyłka 500 000 zł zamiast 50 000 zł: wiersz znika, a dziennik trzyma kwotę w groszach sprzed usunięcia."""
    cfg, conn = spolka
    wynik = _pozyczka(cfg, conn, kwota=Decimal("500000"))

    uslugi_pozyczka.usun(cfg, conn, kontekst=kontekst_testowy("pomyłka", nip=NIP_TESTOWY_SPOLKA), wpis_id=wynik.id)

    assert _wiersze(conn) == []
    slad = conn.execute(
        "SELECT operacja, dane_przed FROM dziennik_zdarzen WHERE operacja = 'pozyczka_wspolnika_usuniecie'"
    ).fetchall()
    assert [w["operacja"] for w in slad] == ["pozyczka_wspolnika_usuniecie"]
    assert '"kwota_grosze": 50000000' in slad[0]["dane_przed"]
    assert '"wspolnik": "Wspólnik Pierwszy"' in slad[0]["dane_przed"]


def test_usuniecie_nieistniejacego_wpisu_odmawia(spolka):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_pozyczka.usun(cfg, conn, kontekst=kontekst_testowy("brak", nip=NIP_TESTOWY_SPOLKA), wpis_id=99)
    assert blad.value.kod == "pozyczka_wspolnika.brak_wpisu"


def test_oprocentowana_pozyczka_dla_wspolnika_przy_czynnym_vat_jest_poza_pcc(spolka, monkeypatch):
    """Oprocentowana pożyczka to usługa zwolniona z VAT (art. 43 ust. 1 pkt 38 ustawy o VAT), a spółka jest
    czynnym podatnikiem VAT, więc art. 2 pkt 4 lit. b ustawy o PCC wyłącza PCC. Bez 0,5 % (50 000 zł × 0,5 % = 250 zł)."""
    cfg, conn = spolka
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda cfg, conn, dzien: "czynny")
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"), oprocentowana=True)

    assert wynik.rozstrzygniecie.zwolniona is True
    assert wynik.rozstrzygniecie.platnik is None
    assert "art. 2 pkt 4 lit. b" in wynik.komunikat
    assert "Stawka" not in wynik.komunikat
    assert [tuple(w) for w in _wiersze(conn)] == [
        ("dla_wspolnika", "Wspólnik Pierwszy", "2027-03-10", 5000000),
    ]


def test_oprocentowana_pozyczka_od_spolki_bez_vat_wraca_pod_pcc(spolka, monkeypatch):
    """Spółka zwolniona podmiotowo z VAT nie wykonuje usługi opodatkowanej ani zwolnionej z VAT, więc PCC wraca:
    50 000 zł × 0,5 % = 250 zł płaci wspólnik."""
    cfg, conn = spolka
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda cfg, conn, dzien: "zwolniony")
    wynik = _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"), oprocentowana=True)

    assert wynik.rozstrzygniecie.zwolniona is False
    assert wynik.rozstrzygniecie.platnik == "wspólnik"
    assert "Stawka 0,5 % od kwoty pożyczki." in wynik.komunikat


def test_dla_wspolnika_bez_odpowiedzi_albo_bez_statusu_vat_odmawia_bez_zapisu(spolka, monkeypatch):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as bez_odpowiedzi:
        _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"))
    assert bez_odpowiedzi.value.kod == "pozyczka_wspolnika.oprocentowanie"

    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda cfg, conn, dzien: "nieustalony")
    with pytest.raises(NieprawidloweDaneError) as bez_statusu:
        _pozyczka(cfg, conn, kierunek=pcc.POZYCZKA_DLA_WSPOLNIKA, kwota=Decimal("50000"), oprocentowana=True)
    assert bez_statusu.value.kod == "pozyczka_wspolnika.status_vat"
    assert _wiersze(conn) == []


def test_lista_zwraca_wpisy_od_najstarszego_z_kwota_w_zlotych(spolka):
    cfg, conn = spolka
    pierwsza = _pozyczka(cfg, conn, kwota=Decimal("20000"))
    druga = _pozyczka(cfg, conn, kwota=Decimal("500.50"), data=date(2027, 4, 1))

    wpisy = uslugi_pozyczka.lista(cfg, conn)

    assert [(w.id, w.kierunek, w.data, w.kwota) for w in wpisy] == [
        (pierwsza.id, "od_wspolnika", date(2027, 3, 10), Decimal("20000.00")),
        (druga.id, "od_wspolnika", date(2027, 4, 1), Decimal("500.50")),
    ]


def test_usuniecie_zdejmuje_wiersz_i_zostawia_stan_sprzed_w_dzienniku(spolka):
    """Pomyłka 500 000 zł zamiast 50 000 zł: wiersz znika, a dziennik trzyma kwotę w groszach sprzed usunięcia."""
    cfg, conn = spolka
    wynik = _pozyczka(cfg, conn, kwota=Decimal("500000"))

    uslugi_pozyczka.usun(cfg, conn, kontekst=kontekst_testowy("pomyłka", nip=NIP_TESTOWY_SPOLKA), wpis_id=wynik.id)

    assert _wiersze(conn) == []
    slad = conn.execute(
        "SELECT operacja, dane_przed FROM dziennik_zdarzen WHERE operacja = 'pozyczka_wspolnika_usuniecie'"
    ).fetchall()
    assert [w["operacja"] for w in slad] == ["pozyczka_wspolnika_usuniecie"]
    assert '"kwota_grosze": 50000000' in slad[0]["dane_przed"]
    assert '"wspolnik": "Wspólnik Pierwszy"' in slad[0]["dane_przed"]


def test_usuniecie_nieistniejacego_wpisu_odmawia(spolka):
    cfg, conn = spolka
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_pozyczka.usun(cfg, conn, kontekst=kontekst_testowy("brak", nip=NIP_TESTOWY_SPOLKA), wpis_id=99)
    assert blad.value.kod == "pozyczka_wspolnika.brak_wpisu"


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
