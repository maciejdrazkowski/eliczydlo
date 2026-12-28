"""Ekran „Środki trwałe” i dialogi środków trwałych na stronie.

Dowody: ewidencja i plan odpisów = wynik tych samych funkcji `polecenia.*`;
po POST wiersz w `srodek_trwaly` / `odpis_amortyzacyjny`, wpis KPiR, wpis w
dzienniku i bajty w `dane/eksport/`; odpis i zbycie wymagają pisemnego
potwierdzenia, wszystkie operacje jednorazowego tokenu. Tor odpisu
wybiera adapter: KPiR dostaje wpis w kolumnie 15, spółka dekret (bez wpisu w
KPiR) — strona nazywa ślad, który powstał.

MUTACJA-DOWOD: w `web/trasy/srodki_trwale.py::zaksieguj_odpis`
`sprawdz_potwierdzenie` zamienione na `pass` → czerwony
`test_odpis_wymaga_pisemnego_potwierdzenia`; w `zbadz_skladnik` pominięty
`PRZYCZYNY_ZBYCIA` → czerwony `test_zbycie_walidacja_i_jedno_zbycie`; w
`_slad_odpisu` zawsze `kpir_wpis_id` → czerwony test odpisu spółki. Po cofnięciu zielono.
"""

from __future__ import annotations

import html
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.core.kwoty import formatuj_procent, parsuj_kwote, parsuj_procent
from eliczydlo.klienci import polecenia
from eliczydlo.worker import petla
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.kursy import nbp
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksiegi.model import PODSTAWA_NKUP_LIMIT_ODPISU
from tests.conftest import kontekst_testowy
from tests.web.dane_ekranow import ROK, liczba
from tests.web.dane_faktur import wiersz, wiersze, wstaw_fakture_zakupu
from tests.web import dane_testowe
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.test_web_cit import _okres_i_kartoteka

TOKEN = "token-srodka-0123456789abcdef"


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")


def _przyjmij(ustawienia, conn, nazwa="Laptop", kst="491", wartosc="6000,00", stawka="20", kategoria=None):
    return polecenia.przyjmij_srodek_trwaly(
        ustawienia.cfg,
        conn,
        kontekst=_kontekst(ustawienia),
        nazwa=nazwa,
        kst=kst,
        data_przyjecia=date(ROK, 1, 10),
        wartosc_poczatkowa=parsuj_kwote(wartosc),
        stawka_amortyzacji_roczna=parsuj_procent(stawka),
        kategoria_samochodu=kategoria,
    )


def _remanent_poczatkowy(conn):
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0"))


def _dane(csrf, token=TOKEN, **reszta):
    return {"csrf": csrf, "token_operacji": token, **reszta}


def test_widok_zgadza_sie_z_adapterem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    odp = klient.get("/srodki-trwale")
    assert odp.status_code == 200
    (wiersz,) = polecenia.pobierz_srodki_trwale(ustawienia.cfg, baza_ksiegowa, kontekst=_kontekst(ustawienia))
    assert wiersz.id == srodek
    for napis in (wiersz.nazwa, wiersz.kst, wiersz.data_przyjecia, formatuj_procent(wiersz.stawka_amortyzacji_roczna)):
        assert napis in odp.text
    szczegoly = klient.get(f"/srodki-trwale?id={srodek}")
    plan = polecenia.pobierz_plan_odpisow(ustawienia.cfg, baza_ksiegowa, srodek, kontekst=_kontekst(ustawienia))
    assert plan and plan[0].miesiac in szczegoly.text
    assert "zaplanowany" in szczegoly.text
    assert klient.get("/srodki-trwale?id=999").status_code == 404
    assert klient.get("/srodki-trwale?id=x").status_code == 400


@pokrywa_mutacje("przyjmij_srodek_trwaly")
def test_przyjecie_srodka_zostawia_wiersz_dziennik_i_eksport(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    dane = _dane(
        csrf, nazwa="Drukarka", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="3 000,00", stawka="20"
    )
    odp = klient.post("/srodki-trwale/przyjmij", data=dane)
    assert odp.status_code == 200, odp.text
    wiersz = baza_ksiegowa.execute("SELECT nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna FROM srodek_trwaly").fetchone()
    assert wiersz[:3] == ("Drukarka", "491", f"{ROK}-03-01")
    assert Decimal(wiersz[3]) == Decimal("3000.00") and Decimal(wiersz[4]) == Decimal("0.20")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed
    assert list(ustawienia.cfg.sciezka("eksport").glob("*"))
    #: ten sam token = jeden środek.
    klient.post("/srodki-trwale/przyjmij", data=dane)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly") == 1


@pytest.mark.parametrize(
    "zle",
    [
        {"nazwa": ""},
        {"kst": " "},
        {"data_przyjecia": "wczoraj"},
        {"wartosc_poczatkowa": "dużo"},
        {"stawka": "0"},
        {"stawka": "250"},
    ],
)
def test_przyjecie_zlych_danych_to_400_i_nic_nie_powstaje(klient, konto, zegar, ustawienia, baza_ksiegowa, zle):
    csrf = zaloguj(klient, zegar)
    dane = _dane(csrf, nazwa="X", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="100", stawka="20")
    odp = klient.post("/srodki-trwale/przyjmij", data={**dane, **zle})
    assert odp.status_code in (400, 409), odp.text[:200]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly") == 0


@pokrywa_mutacje("zaksieguj_odpis")
def test_odpis_kpir_zostawia_wpis_w_kolumnie_15_i_dziennik(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    _remanent_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    dane = _dane(csrf, id=str(srodek), miesiac=f"{ROK}-02", potwierdzenie=f"ODPIS {ROK}-02")
    odp = klient.post("/srodki-trwale/odpis", data=dane)
    assert odp.status_code == 200, odp.text
    assert "kpir_wpis id=" in odp.text
    wiersz = baza_ksiegowa.execute("SELECT srodek_trwaly_id, miesiac, kwota, kpir_wpis_id FROM odpis_amortyzacyjny").fetchone()
    assert wiersz[:2] == (srodek, f"{ROK}-02") and Decimal(wiersz[2]) == Decimal("100.00") and wiersz[3] is not None
    assert baza_ksiegowa.execute("SELECT count(*) FROM kpir_wpis WHERE id = ?", (wiersz[3],)).fetchone()[0] == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed
    assert list(ustawienia.cfg.sciezka("eksport").glob("*"))
    # i druga próba tego samego miesiąca z nowym tokenem: odmowa, bez drugiego odpisu.
    assert "nic nie zapisano drugi raz" in klient.post("/srodki-trwale/odpis", data=dane).text
    nowy = klient.post("/srodki-trwale/odpis", data={**dane, "token_operacji": TOKEN + "x"})
    assert nowy.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 1


def test_odmowa_odpisu_za_przyszly_miesiac_zwalnia_token_i_poprawiony_odpis_sie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    # Odpis za miesiąc przyszły odmawia przed zapisem, więc token zostaje zwolniony. Poprawiony miesiąc pod tym
    # samym tokenem ma zapisać jeden odpis, a nie oddać zapamiętaną odmowę. Zegar rdzenia zamrożony w 2026 r.,
    # żeby ROK-02 był miniony niezależnie od daty uruchomienia testu.
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2026, 10, 1, 10, 0, tzinfo=UTC))
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    _remanent_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    przyszly = "2027-01"
    dane = _dane(csrf, id=str(srodek), miesiac=przyszly, potwierdzenie=f"ODPIS {przyszly}")

    odmowa = klient.post("/srodki-trwale/odpis", data=dane)

    assert odmowa.status_code == 409, odmowa.text
    assert "miesiąc przyszły" in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 0

    poprawiony = klient.post("/srodki-trwale/odpis", data={**dane, "miesiac": f"{ROK}-02", "potwierdzenie": f"ODPIS {ROK}-02"})

    assert poprawiony.status_code == 200, poprawiony.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 1


def test_odpis_wymaga_pisemnego_potwierdzenia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    for zle in ("", "ODPIS", f"odpis {ROK}-02", f"ODPIS {ROK}-03"):
        odp = klient.post(
            "/srodki-trwale/odpis", data=_dane(csrf, id=str(srodek), miesiac=f"{ROK}-02", potwierdzenie=zle)
        )
        assert odp.status_code == 400
    for zly_miesiac in ("2026-13", "luty", ""):
        odp = klient.post(
            "/srodki-trwale/odpis", data=_dane(csrf, id=str(srodek), miesiac=zly_miesiac, potwierdzenie="ODPIS x")
        )
        assert odp.status_code == 400
    assert klient.post("/srodki-trwale/odpis", data=_dane(csrf, id="", miesiac=f"{ROK}-02", potwierdzenie=f"ODPIS {ROK}-02")).status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 0


@pokrywa_mutacje("zbadz_skladnik")
def test_zbycie_zapisuje_date_zbycia_wpis_i_eksport_a_drugie_zbycie_odmawia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    _remanent_poczatkowy(baza_ksiegowa)
    polecenia.zaksieguj_odpis(ustawienia.cfg, baza_ksiegowa, srodek, f"{ROK}-02", kontekst=_kontekst(ustawienia))
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}")
    assert f"ZBYCIE SKLADNIKA {srodek}" in strona.text
    dane = _dane(
        csrf,
        id=str(srodek),
        data_zbycia=f"{ROK}-02-28",
        przyczyna="S",
        dokument="Faktura sprzedaży nr 12/2026",
        przychod="1 500,00",
        potwierdzenie=f"ZBYCIE SKLADNIKA {srodek}",
    )
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = klient.post("/srodki-trwale/zbycie", data=dane)
    assert odp.status_code == 200, odp.text
    assert tuple(baza_ksiegowa.execute("SELECT data_zbycia, przyczyna_zbycia FROM srodek_trwaly WHERE id = ?", (srodek,)).fetchone()) == (f"{ROK}-02-28", "S")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed
    assert list(ustawienia.cfg.sciezka("eksport").glob("*"))
    assert "już zbyty" in klient.get(f"/srodki-trwale?id={srodek}").text  # formularz zastąpiony powodem
    drugie = klient.post("/srodki-trwale/zbycie", data={**dane, "token_operacji": TOKEN + "x"})
    assert drugie.status_code == 409


def test_zbycie_walidacja_i_jedno_zbycie(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    dobre = _dane(
        csrf, id=str(srodek), data_zbycia=f"{ROK}-06-30", przyczyna="S", dokument="FV 1", przychod="0,00",
        potwierdzenie=f"ZBYCIE SKLADNIKA {srodek}",
    )
    for zle in (
        {"potwierdzenie": "zbycie"},
        {"przyczyna": "ZZ"},
        {"dokument": " "},
        {"data_zbycia": "jutro"},
        {"przychod": "dużo"},
        {"id": "abc"},
    ):
        assert klient.post("/srodki-trwale/zbycie", data={**dobre, **zle}).status_code == 400
    assert baza_ksiegowa.execute("SELECT data_zbycia FROM srodek_trwaly").fetchone()[0] is None


@pokrywa_mutacje("zbadz_skladnik")
def test_zbycie_likwidacji_samochodu_wymaga_odpowiedzi_o_ubezpieczeniu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Ręcznie: 60 000 zł × 20 % / 12 = 1 000,00 zł; odpis za luty 1 000,00 zł; wartość niezamortyzowana 59 000,00 zł.
    # Bez odpowiedzi strona odmawia i nic nie zapisuje; z „nie” koszt wynosi 0, a odpowiedź trafia do ewidencji.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Ciężarówka", kst="742", wartosc="60000,00", stawka="20")
    _remanent_poczatkowy(baza_ksiegowa)
    polecenia.zaksieguj_odpis(ustawienia.cfg, baza_ksiegowa, srodek, f"{ROK}-02", kontekst=_kontekst(ustawienia))
    csrf = zaloguj(klient, zegar)
    dane = _dane(
        csrf,
        id=str(srodek),
        data_zbycia=f"{ROK}-02-28",
        przyczyna="I",
        powod_innego="likwidacja",
        dokument="Protokół likwidacji 1/2026",
        przychod="0,00",
        potwierdzenie=f"ZBYCIE SKLADNIKA {srodek}",
    )

    odmowa = klient.post("/srodki-trwale/zbycie", data=dane)
    assert "objęty ubezpieczeniem dobrowolnym" in odmowa.text
    assert baza_ksiegowa.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek,)).fetchone()[0] is None

    odp = klient.post("/srodki-trwale/zbycie", data={**dane, "token_operacji": TOKEN + "x", "ubezpieczony_dobrowolnie": "nie"})
    assert odp.status_code == 200, odp.text
    assert tuple(
        baza_ksiegowa.execute("SELECT data_zbycia, ubezpieczony_przy_zbyciu FROM srodek_trwaly WHERE id = ?", (srodek,)).fetchone()
    ) == (f"{ROK}-02-28", 0)


@pokrywa_mutacje("zbadz_skladnik")
def test_zbycie_sprzedazy_z_faktury_wskazuje_wpis_kpir_z_listy(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    _remanent_poczatkowy(baza_ksiegowa)
    polecenia.zaksieguj_odpis(ustawienia.cfg, baza_ksiegowa, srodek, f"{ROK}-02", kontekst=_kontekst(ustawienia))
    wpis = kpir_model.zaksieguj_przychod(
        baza_ksiegowa,
        rok=ROK,
        miesiac=f"{ROK}-02",
        data_zdarzenia=date(ROK, 2, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Nabywca sp. z o.o.",
        opis="Faktura FV/2026/3",
        kwota_netto=Decimal("1500"),
        nip_pracodawcow=[],
        zrodlo_id=3,
        nr_dowodu="FV/2026/3",
    )
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}")
    assert f'<option value="{wpis}">' in strona.text
    dane = _dane(
        csrf,
        id=str(srodek),
        data_zbycia=f"{ROK}-02-28",
        przyczyna="S",
        dokument="Faktura FV/2026/3",
        przychod="0,00",
        wpis_kpir=str(wpis),
        potwierdzenie=f"ZBYCIE SKLADNIKA {srodek}",
    )
    odp = klient.post("/srodki-trwale/zbycie", data=dane)
    assert odp.status_code == 200, odp.text
    assert baza_ksiegowa.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek,)).fetchone()[0] == f"{ROK}-02-28"
    przychod, wpis_wylaczenia = baza_ksiegowa.execute(
        "SELECT przychod, kpir_wpis_id FROM wylaczenie_ze_skladki WHERE srodek_trwaly_id = ?", (srodek,)
    ).fetchone()
    assert (Decimal(przychod), wpis_wylaczenia) == (Decimal("1500"), wpis)


@pokrywa_mutacje("zbadz_skladnik")
def test_zbycie_odplatne_bez_kwoty_i_bez_faktury_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    _remanent_poczatkowy(baza_ksiegowa)
    polecenia.zaksieguj_odpis(ustawienia.cfg, baza_ksiegowa, srodek, f"{ROK}-02", kontekst=_kontekst(ustawienia))
    csrf = zaloguj(klient, zegar)
    dane = _dane(
        csrf,
        id=str(srodek),
        data_zbycia=f"{ROK}-02-28",
        przyczyna="S",
        dokument="Umowa sprzedaży",
        przychod="0,00",
        potwierdzenie=f"ZBYCIE SKLADNIKA {srodek}",
    )
    odp = klient.post("/srodki-trwale/zbycie", data=dane)
    # Odmowa domeny to 409 z treścią, a nie cisza: trasa istnieje i odrzuciła żądanie tym powodem.
    assert odp.status_code == 409, odp.text
    assert "Odpłatne zbycie bez przychodu" in odp.text
    assert baza_ksiegowa.execute("SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek,)).fetchone()[0] is None
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM wylaczenie_ze_skladki") == 0


@pokrywa_mutacje("uzupelnij_dane_jpk_st")
def test_metadane_jpk_st_zapisuja_wiersz_i_eksport(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    dane = _dane(csrf, id=str(srodek), rodzaj="srodek_trwaly", sposob="F", data_nabycia=f"{ROK}-01-05", dokument_przyjecia="FV 5/2026")
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = klient.post("/srodki-trwale/jpk-st-dane", data=dane)
    assert odp.status_code == 200, odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT rodzaj_skladnika, sposob_nabycia, data_nabycia, dokument_przyjecia FROM srodek_trwaly WHERE id = ?", (srodek,)
    ).fetchone()
    assert tuple(wiersz) == ("srodek_trwaly", "F", f"{ROK}-01-05", "FV 5/2026")
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed
    assert list(ustawienia.cfg.sciezka("eksport").glob("*"))
    # Puste pola = „nie zmieniaj”; całkiem puste = odmowa.
    assert klient.post("/srodki-trwale/jpk-st-dane", data=_dane(csrf, token=TOKEN + "p", id=str(srodek))).status_code == 400
    assert klient.post("/srodki-trwale/jpk-st-dane", data=_dane(csrf, token=TOKEN + "q", id=str(srodek), rodzaj="zly")).status_code == 400
    assert klient.post("/srodki-trwale/jpk-st-dane", data=_dane(csrf, token=TOKEN + "r", id=str(srodek), sposob="Z")).status_code == 400


@pokrywa_mutacje("uzupelnij_dane_jpk_st")
def test_wydatki_nabycia_z_formularza_zapisuja_sie_w_kartotece(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Darowizna: wydatki na nabycie 0,00 zł zapisują się jako 0.00, a nie jako wartość początkowa 6000.
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    odp = klient.post("/srodki-trwale/jpk-st-dane", data=_dane(csrf, id=str(srodek), wydatki_nabycia="0,00"))
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT wydatki_nabycia FROM srodek_trwaly") == [("0.00",)]


@pokrywa_mutacje("uzupelnij_dane_jpk_st")
def test_kategoria_samochodu_ze_strony_dopisuje_brakujaca_i_nie_zmienia_zapisanej(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Samochód z 0.1.0 bez kategorii (6 000 zł, poniżej limitu): strona dopisuje kategorię, a zapisanej nie zmienia.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Samochód", kst="741", wartosc="6000,00", stawka="20")
    csrf = zaloguj(klient, zegar)
    assert "gdy składnik przyjęto bez niej" in klient.get(f"/srodki-trwale?id={srodek}").text

    odp = klient.post("/srodki-trwale/jpk-st-dane", data=_dane(csrf, id=str(srodek), kategoria_samochodu="b"))
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT kategoria_samochodu FROM srodek_trwaly") == [("b",)]

    inna = klient.post(
        "/srodki-trwale/jpk-st-dane",
        data=_dane(csrf, token=TOKEN + "p", id=str(srodek), kategoria_samochodu="a"),
    )
    assert "już kategorię" in inna.text
    assert wiersze(ustawienia, "SELECT kategoria_samochodu FROM srodek_trwaly") == [("b",)]

    zla = klient.post(
        "/srodki-trwale/jpk-st-dane",
        data=_dane(csrf, token=TOKEN + "q", id=str(srodek), kategoria_samochodu="x"),
    )
    assert zla.status_code == 400, zla.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("uzupelnij_dane_jpk_st")
def test_spolka_widzi_w_uzupelnieniu_tylko_odpowiedz_nie_osobowy(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    # Spółka z o.o. liczy limit z napędu i CO2, więc lit. a, b ani c nie wybiera, a POST z kategorią odmawia.
    # Odpowiedź „nie_osobowy” dla KŚT 745 jest jej potrzebna, bo bez niej odpis odmawia.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Samochód", kst="741", wartosc="6000,00", stawka="20")
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    pole = strona.split('id="jpk-kategoria_samochodu"', 1)[1].split("</select>", 1)[0]
    assert re.findall(r'<option value="([^"]*)"', pole) == ["", "nie_osobowy"]

    odp = klient.post("/srodki-trwale/jpk-st-dane", data=_dane(csrf, id=str(srodek), kategoria_samochodu="a"))
    assert "nie podaje kategorii samochodu" in odp.text
    assert wiersze(ustawienia, "SELECT kategoria_samochodu FROM srodek_trwaly") == [(None,)]


@pokrywa_mutacje("uzupelnij_dane_jpk_st")
def test_potwierdzenie_placowki_ze_strony_zdejmuje_odmowe_odpisu_starego_wiersza(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Wiersz KST 110 bez potwierdzenia (sprzed migracji 0351): odpis dostaje odmowę z podaniem, jak potwierdzić.
    # Ta sama strona składa potwierdzenie, po nim odpis wchodzi do KPiR.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, kst="491", wartosc="500000,00", stawka="2,5")
    _remanent_poczatkowy(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE srodek_trwaly SET kst = '110' WHERE id = ?", (srodek,))
    baza_ksiegowa.commit()
    csrf = zaloguj(klient, zegar)

    odmowa = klient.post(
        "/srodki-trwale/odpis",
        data=_dane(csrf, id=str(srodek), miesiac=f"{ROK}-02", potwierdzenie=f"ODPIS {ROK}-02"),
    )
    assert odmowa.status_code == 409, odmowa.text
    assert "--potwierdzam-placowke" in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 0

    odp = klient.post(
        "/srodki-trwale/jpk-st-dane",
        data=_dane(csrf, token=TOKEN + "p", id=str(srodek), potwierdzam_placowke="1"),
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT potwierdzenie_placowki FROM srodek_trwaly") == [(1,)]

    ok = klient.post(
        "/srodki-trwale/odpis",
        data=_dane(csrf, token=TOKEN + "o", id=str(srodek), miesiac=f"{ROK}-02", potwierdzenie=f"ODPIS {ROK}-02"),
    )
    assert ok.status_code == 200, ok.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 1
    # Ręcznie: 500 000 zł × 2,5 % / 12 = 1 041,67 zł.
    kwoty = wiersze(ustawienia, "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'odpis_amortyzacyjny'")
    assert [Decimal(kwota) for (kwota,) in kwoty] == [Decimal("1041.67")]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odpis_spolki_idzie_dekretem_a_nie_wpisem_kpir(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    assert klient.get("/srodki-trwale").status_code == 200  # ekran dla obu torów
    dane = _dane(csrf, id=str(srodek), miesiac=f"{ROK}-02", potwierdzenie=f"ODPIS {ROK}-02")
    brak = klient.post("/srodki-trwale/odpis", data=dane)  # reguła 5: bez stawki bilansowej odmowa, nie domyślna
    assert brak.status_code == 409 and "ustalonej stawki amortyzacji bilansowej" in brak.text
    assert "KsiegiError" not in brak.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 0
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), nazwa=str(ROK), data_od=date(ROK, 1, 1), data_do=date(ROK, 12, 31)
    )
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=date(ROK, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=_kontekst(ustawienia), obowiazuje_od=date(ROK, 1, 1))
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), srodek_trwaly_id=srodek, stawka=Decimal("0.20")
    )
    odp = klient.post("/srodki-trwale/odpis", data={**dane, "token_operacji": TOKEN + "2"})
    assert odp.status_code == 200, odp.text[odp.text.find("<main"):][:900]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kpir_wpis") == 0  # tor spółki nigdy nie pisze do KPiR
    assert "Dekret" in odp.text and "Bez wpisu w KPiR" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dekret") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_karta_pokazuje_nastepny_nieksiegowany_odpis_z_miesiacem(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Pierwszy odpis wolno za miesiąc NASTĘPUJĄCY po przyjęciu (10.01, więc luty, art. 22h ust. 1 pkt 1 PIT).
    # Po zaksięgowaniu lutego karta ma podać ratę marca z jej miesiącem, a nie pierwszą ratę planu (luty).
    # Ręcznie: 6 000 zł × 20 % / 12 = 100,00 zł za miesiąc.
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), nazwa=str(ROK), data_od=date(ROK, 1, 1), data_do=date(ROK, 12, 31)
    )
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=date(ROK, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=_kontekst(ustawienia), obowiazuje_od=date(ROK, 1, 1))
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), srodek_trwaly_id=srodek, stawka=Decimal("0.20")
    )
    odp = klient.post(
        "/srodki-trwale/odpis",
        data=_dane(csrf, token=TOKEN + "3", id=str(srodek), miesiac=f"{ROK}-02", potwierdzenie=f"ODPIS {ROK}-02"),
    )
    assert odp.status_code == 200, odp.text[odp.text.find("<main"):][:900]
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    assert f"Następny odpis miesięczny za {ROK}-03:" in strona
    assert f"za {ROK}-02:" not in strona


@pokrywa_mutacje("oznacz_zakup_jako_nie_srodek")
def test_nie_srodek_zamyka_pozycje_wpisem_w_dzienniku_i_nie_rusza_kosztu(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    faktura = wstaw_fakture_zakupu(baza_ksiegowa, faktura_id=7, netto="12300.00", vat="2829.00", brutto="15129.00")
    polecenia.zaksieguj_fakture_zakupu(
        ustawienia.cfg,
        baza_ksiegowa,
        faktura,
        kontekst=_kontekst(ustawienia),
        miesiac=f"{ROK}-08",
        srodek_trwaly=True,
    )
    koszt_przed = wiersz(ustawienia, "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_id = ?", (faktura,))
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/srodki-trwale/nie-srodek",
        data=_dane(csrf, token=TOKEN + "nie", faktura_zakupu=str(faktura), uzasadnienie="materia\u0142 zu\u017cyty"),
    )

    assert odp.status_code == 200, odp.text[:200]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_nie_srodek' AND encja_id = ?", faktura) == 1
    assert wiersz(ustawienia, "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_id = ?", (faktura,)) == koszt_przed


def test_nie_srodek_bez_uzasadnienia_to_400_i_nic_nie_powstaje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    faktura = wstaw_fakture_zakupu(baza_ksiegowa, faktura_id=8, netto="12300.00", vat="2829.00", brutto="15129.00")
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/srodki-trwale/nie-srodek",
        data=_dane(csrf, token=TOKEN + "bez", faktura_zakupu=str(faktura), uzasadnienie="   "),
    )

    assert odp.status_code == 400, odp.text[:200]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_nie_srodek'") == 0


def test_strona_podaje_zakup_do_wyboru_i_znika_po_przyjeciu_z_ta_faktura(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Adapter `faktury_zakupu_do_przyjecia_srodka` na stronie: zakup powyżej progu bez środka
    # jest opcją wyboru; po przyjęciu środka z tą fakturą opcja znika.
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    faktura = wstaw_fakture_zakupu(baza_ksiegowa, faktura_id=9, netto="12300.00", vat="2829.00", brutto="15129.00")
    polecenia.zaksieguj_fakture_zakupu(
        ustawienia.cfg,
        baza_ksiegowa,
        faktura,
        kontekst=_kontekst(ustawienia),
        miesiac=f"{ROK}-08",
        srodek_trwaly=True,
    )
    zaloguj(klient, zegar)
    strona = klient.get("/srodki-trwale").text
    assert f'<option value="{faktura}"' in strona
    # Zakup nie jest wybrany z góry: domyślnie opcja „brak”, nie pierwsza faktura.
    assert f'<option value="{faktura}" selected' not in strona
    assert '<option value="" selected>' in strona

    polecenia.przyjmij_srodek_trwaly(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=_kontekst(ustawienia),
        nazwa="Ploter",
        kst="491",
        data_przyjecia=date(ROK, 3, 10),
        # Firma bez rejestracji do VAT nie odlicza podatku, więc wartość to 12 300,00 + 2 829,00.
        wartosc_poczatkowa=parsuj_kwote("15129,00"),
        stawka_amortyzacji_roczna=parsuj_procent("20"),
        faktura_zakupu_id=faktura,
    )
    assert f'<option value="{faktura}"' not in klient.get("/srodki-trwale").text


@pokrywa_mutacje("przyjmij_srodek_trwaly")
def test_przyjecie_degresywne_bez_stawki_bierze_wykaz(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Pusta stawka: Wykaz dla KŚT 491 (po przekodowaniu 487) daje 30 %.
    csrf = zaloguj(klient, zegar)
    dane = _dane(
        csrf, nazwa="Serwer", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="3 000,00",
        stawka="", metoda="degresywna",
    )
    odp = klient.post("/srodki-trwale/przyjmij", data=dane)
    assert odp.status_code == 200, odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT metoda_amortyzacji, stawka_amortyzacji_roczna FROM srodek_trwaly"
    ).fetchone()
    assert wiersz[0] == "degresywna"
    assert Decimal(wiersz[1]) == Decimal("0.30")


def test_przyjecie_jednorazowe_bez_potwierdzenia_odmawia_przed_zleceniem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Brak potwierdzenia uprawnienia odmawia od razu, bez zadania w kolejce: worker zapisałby tylko błąd,
    # którego strona nie pokazuje.
    csrf = zaloguj(klient, zegar)
    dane = _dane(
        csrf, nazwa="Drukarka", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="3 000,00",
        stawka="", metoda="jednorazowa",
    )
    odp = klient.post("/srodki-trwale/przyjmij", data=dane)
    assert odp.status_code == 400, odp.text
    assert "potwierdzenia uprawnienia" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan WHERE rodzaj = 'srodek_przyjmij'") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly") == 0


def test_przyjecie_jednorazowe_pobiera_kurs_i_pilnuje_limitu_50_000_euro(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    # Kurs 4,3770 (art. 22k ust. 12) daje limit 50 000 euro = 219 000 zł. Odpis 230 000 zł przekracza
    # limit i nie zapisuje środka; odpis 100 000 zł mieści się i zostaje zapisany.
    def kurs_z_dnia(waluta, dzien, client=None):
        return nbp.WynikKursu(waluta=waluta, na_dzien=dzien, kurs=Decimal("4.3770"), tabela="x", data_publikacji=dzien)

    monkeypatch.setattr(nbp, "kurs_dnia", kurs_z_dnia)
    csrf = zaloguj(klient, zegar)
    odmowa = _dane(
        csrf, token="token-jednorazowy-odmowa-0123456789", nazwa="Prasa", kst="487",
        data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="230 000,00", stawka="", metoda="jednorazowa",
        potwierdzam_uprawnienie_jednorazowe="1",
    )
    odp = klient.post("/srodki-trwale/przyjmij", data=odmowa)
    assert odp.status_code == 202, odp.text
    # Strona nie ma sieci: kurs i limit liczy worker z zadania, więc po POST środka jeszcze nie ma.
    # Odpowiedź niesie fragment zadania, który odpytuje /zadania/{token} aż do stanu końcowego.
    assert 'hx-get="/zadania/token-jednorazowy-odmowa-0123456789"' in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan WHERE rodzaj = 'srodek_przyjmij'") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly") == 0
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "blad"
    assert "219000" in zadanie.wynik["blad"]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly") == 0
    stan = klient.get("/zadania/token-jednorazowy-odmowa-0123456789")
    assert stan.status_code == 200 and "219000" in stan.text

    przyjecie = _dane(
        csrf, token="token-jednorazowy-przyjecie-0123456789", nazwa="Prasa", kst="487",
        data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="100 000,00", stawka="", metoda="jednorazowa",
        potwierdzam_uprawnienie_jednorazowe="1",
    )
    odp = klient.post("/srodki-trwale/przyjmij", data=przyjecie)
    assert odp.status_code == 202, odp.text
    zadanie = petla.obsluz_jedno(ustawienia.cfg, baza_ksiegowa)
    assert zadanie is not None and zadanie.stan == "zakonczone"
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly WHERE metoda_amortyzacji = 'jednorazowa'") == 1


def _znacznik_przed(strona: str, znacznik: str) -> str:
    """Znacznik HTML, w którym stoi `znacznik`: od `<` przed nim do najbliższego `>`."""
    poczatek = strona.index(znacznik)
    return strona[strona.rindex("<", 0, poczatek): strona.index(">", poczatek) + 1]


def _formularz_nie_jest_htmx(strona: str, akcja: str) -> None:
    formularz = _znacznik_przed(strona, f'action="{akcja}"')
    assert formularz.startswith("<form"), formularz
    assert "hx-" not in formularz, formularz


def test_formularz_wyposazenia_nie_jest_htmx(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Te formularze idą pełnym POST-em jak reszta ekranu: odmowa (400, 409) i sukces dają nową stronę
    # z nowymi tokenami. Z hx-post odmowa nie była widoczna, a sukces wklejał całą stronę do małego diva.
    # Ewidencja wyposażenia jest tylko na księgach JDG (KPiR), więc test idzie na JDG.
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    _formularz_nie_jest_htmx(strona, "/srodki-trwale/wyposazenie")


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_formularz_samochodu_nie_jest_htmx(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Formularz samochodu osobowego (KŚT 741) pokazuje się tylko na księgach handlowych spółki.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Samochód osobowy", kst="741")
    zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    _formularz_nie_jest_htmx(strona, "/srodki-trwale/samochod")


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_formularz_napedu_pokazuje_sie_dla_745_z_kategoria(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # KŚT 745 z kategorią samochodu osobowego (art. 23 ust. 1 pkt 4) to samochód osobowy: odpis wymaga napędu,
    # więc formularz napędu i CO2 ma się pokazać jak przy KŚT 741. Dane fikcyjne: 6 000 zł, stawka 18 % z Wykazu.
    srodek = _przyjmij(
        ustawienia, baza_ksiegowa, nazwa="Samochód elektryczny", kst="745", stawka="18", kategoria="a"
    )
    zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    assert 'action="/srodki-trwale/samochod"' in strona
    _formularz_nie_jest_htmx(strona, "/srodki-trwale/samochod")
    assert "Bez tych danych odpis od samochodu nie zostanie zaksięgowany" in strona
    assert "takiej zmiany nie da się cofnąć" not in strona


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_formularz_napedu_pokazuje_sie_dla_745_nieosobowy_bez_odpisow(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # KŚT 745 z odpowiedzią „nie_osobowy” bez odpisów: zmiana odpowiedzi na osobowy nie cofa żadnego kosztu w księgach,
    # więc formularz napędu ma się pokazać (ta sama reguła co odmowa zapisu, `naped_samochodu_do_wpisu`). Dane fikcyjne: 6 000 zł.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Ciężarówka elektryczna", kst="745", stawka="14", kategoria="nie_osobowy")
    zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    assert 'action="/srodki-trwale/samochod"' in strona
    _formularz_nie_jest_htmx(strona, "/srodki-trwale/samochod")
    # Przy „nieosobowy” zdanie nad formularzem mówi, że zapis jest nieodwracalny, a nie to, że bez danych odpisu nie ma.
    assert "Ten formularz wypełnia się tylko, gdy samochód jest jednak osobowy" in strona
    assert "takiej zmiany nie da się cofnąć" in strona
    assert "Bez tych danych odpis od samochodu nie zostanie zaksięgowany" not in strona


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_formularz_napedu_nie_pokazuje_sie_dla_745_nieosobowy_z_odpisami(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Odpis od „nie_osobowy” nie ma limitu, więc księguje się bez napędu. Gdy odpis jest w księgach, zmiana odpowiedzi
    # zmieniłaby koszt odpisu, a storno nie ma, więc formularza napędu nie ma. Dane fikcyjne: 6 000 zł, odpis luty.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Ciężarówka elektryczna", kst="745", stawka="14", kategoria="nie_osobowy")
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), nazwa=str(ROK), data_od=date(ROK, 1, 1), data_do=date(ROK, 12, 31)
    )
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=date(ROK, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=_kontekst(ustawienia), obowiazuje_od=date(ROK, 1, 1))
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), srodek_trwaly_id=srodek, stawka=Decimal("0.14")
    )
    polecenia.zaksieguj_odpis(ustawienia.cfg, baza_ksiegowa, srodek, f"{ROK}-02", kontekst=_kontekst(ustawienia))
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 1
    zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    assert 'action="/srodki-trwale/samochod"' not in strona
    assert "Rodzaj napędu" not in strona


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("ustaw_dane_samochodu")
def test_zapis_napedu_dla_745_z_kategoria_przechodzi(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Ten sam zapis co dla KŚT 741: napęd elektryczny bez emisji CO2 zostaje w składniku, a odmowy nie ma.
    csrf = zaloguj(klient, zegar)
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Samochód elektryczny", kst="745", stawka="18", kategoria="a")
    odp = klient.post(
        "/srodki-trwale/samochod",
        data=_dane(csrf, token="token-samochodu-745-0123456789", id=str(srodek), naped="elektryczny", emisja_co2=""),
    )
    assert odp.status_code == 200, odp.text
    assert "Zapisano napęd elektryczny i emisję CO2 samochodu." in odp.text
    naped = baza_ksiegowa.execute("SELECT naped_samochodu FROM srodek_trwaly WHERE id = ?", (srodek,)).fetchone()[0]
    assert naped == "elektryczny"


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_naprawa_limitu_nie_pokazuje_sie_bez_napedu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Samochód bez napędu nie ma planu naprawy: usługa odmawia podglądu, a karta nie pokazuje sekcji ani formularza.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Samochód bez napędu", kst="741", stawka="20")
    zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    assert "naglowek-naprawa" not in strona
    assert 'action="/srodki-trwale/naprawa-limitu"' not in strona


def _kod_i_token_naprawy(strona: str) -> tuple[str, str]:
    """Kod planu i jednorazowy token formularza zatwierdzenia z karty składnika (wartości z formularza, nie z tekstu)."""
    sekcja = strona[strona.index('action="/srodki-trwale/naprawa-limitu"') :]
    kod = re.search(r'name="kod" value="([0-9a-f]{12})"', sekcja)
    token = re.search(r'name="token_operacji" value="([^"]+)"', sekcja)
    assert kod is not None and token is not None, strona
    return kod.group(1), token.group(1)


def _skladnik_z_odpisem_bez_nkup(ustawienia, conn) -> int:
    """KŚT 741 za 300 000 zł, stawka 20 %: napęd elektryczny i odpis kwietnia z nkup, a nkup usuwa się wprost, żeby
    odpis został sprzed limitu. Ręcznie: rata 300 000 × 0,20 / 12 = 5 000 zł; udział 225 000 / 300 000 = 0,75; koszt
    3 750 zł; nkup 1 250 zł. Napęd wpisuje dopiero test, tak jak strona."""
    _okres_i_kartoteka(ustawienia, conn)
    srodek = _przyjmij(ustawienia, conn, nazwa="Samochód elektryczny", kst="741", wartosc="300000", stawka="20")
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst_testowy("stawka bilansowa"), srodek_trwaly_id=srodek, stawka=Decimal("0.20")
    )
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst_testowy("dane samochodu"), srodek_trwaly_id=srodek, emisja_co2=None, naped="elektryczny"
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(
        conn, kontekst=kontekst_testowy("odpis"), srodek_trwaly_id=srodek, miesiac=f"{ROK}-04"
    )
    conn.execute(
        "UPDATE srodek_trwaly SET naped_samochodu = NULL, emisja_co2 = NULL, samochod_osobowy = NULL WHERE id = ?",
        (srodek,),
    )
    conn.execute("DELETE FROM roznica_podatkowa WHERE rodzaj = 'nkup'")
    conn.commit()
    return srodek


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zatwierdz_naprawe_limitu_samochodu")
def test_naprawa_limitu_stary_kod_odmawia_bez_zapisu_i_pokazuje_swiezy_podglad(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    csrf = zaloguj(klient, zegar)
    srodek = _skladnik_z_odpisem_bez_nkup(ustawienia, baza_ksiegowa)
    naped = klient.post(
        "/srodki-trwale/samochod",
        data=_dane(csrf, token="token-samochodu-naprawa-0123456789", id=str(srodek), naped="elektryczny", emisja_co2=""),
    )
    assert naped.status_code == 200, naped.text
    kod_swiezy, _ = _kod_i_token_naprawy(naped.text)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa")

    odp = klient.post(
        "/srodki-trwale/naprawa-limitu",
        data=_dane(csrf, token="token-naprawa-stary-0123456789", id=str(srodek), kod="000000000000"),
    )

    assert odp.status_code == 409
    tekst = html.unescape(odp.text)
    assert "Stan zmienił się od podglądu" in tekst
    assert "ksiegi.naprawa_kod" not in tekst
    assert "Nic nie zapisano" in tekst
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa") == przed
    # Odmowa pokazuje świeży podgląd: kod w formularzu to ten z aktualnego stanu, nie ze starego wysłania.
    assert _kod_i_token_naprawy(odp.text)[0] == kod_swiezy


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zatwierdz_naprawe_limitu_samochodu")
def test_naprawa_limitu_zatwierdzona_ze_strony_zapisuje_nkup_raz(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    csrf = zaloguj(klient, zegar)
    srodek = _skladnik_z_odpisem_bez_nkup(ustawienia, baza_ksiegowa)
    naped = klient.post(
        "/srodki-trwale/samochod",
        data=_dane(csrf, token="token-samochodu-naprawa-0123456789", id=str(srodek), naped="elektryczny", emisja_co2=""),
    )
    assert naped.status_code == 200, naped.text
    kod, token = _kod_i_token_naprawy(klient.get(f"/srodki-trwale?id={srodek}").text)
    dane = _dane(csrf, token=token, id=str(srodek), kod=kod)

    odp = klient.post("/srodki-trwale/naprawa-limitu", data=dane)

    assert odp.status_code == 200, odp.text
    assert f"Dopisano nkup 1250,00 zł za {ROK}-04" in html.unescape(odp.text)
    dekret = baza_ksiegowa.execute(
        "SELECT dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek,)
    ).fetchone()[0]
    nkupy = baza_ksiegowa.execute(
        "SELECT kwota_grosze, dekret_id, podstawa_prawna FROM roznica_podatkowa WHERE rodzaj = 'nkup'"
    ).fetchall()
    # Ręcznie: 1 250,00 zł to 125000 groszy na dekrecie odpisu, z podstawą limitu.
    assert [tuple(n) for n in nkupy] == [(125000, dekret, PODSTAWA_NKUP_LIMIT_ODPISU)]

    # Ten sam formularz z tym samym tokenem to powtórka wyniku, a nie drugi zapis.
    powtorka = klient.post("/srodki-trwale/naprawa-limitu", data=dane)

    assert powtorka.status_code == 200, powtorka.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'") == 1


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_naprawa_limitu_w_kpir_nie_ma_sekcji_a_trasa_odmawia(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    csrf = zaloguj(klient, zegar)
    _remanent_poczatkowy(baza_ksiegowa)
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Laptop KPiR")
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    assert "naglowek-naprawa" not in strona

    odp = klient.post(
        "/srodki-trwale/naprawa-limitu",
        data=_dane(csrf, token="token-naprawa-kpir-0123456789", id=str(srodek), kod="000000000000"),
    )

    assert odp.status_code == 409
    assert "ksiąg handlowych" in html.unescape(odp.text)
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM roznica_podatkowa") == 0


def test_pole_przychodu_nie_ma_wstepnej_kwoty(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Wstępne „0,00” zgadywało przychód: sprzedaż bez wpisu KPiR mogła pójść z zerem. Pole jest puste,
    # a wpisanie 0,00 to świadoma decyzja (przy wpisie z listy: cały wpis).
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    strona = klient.get(f"/srodki-trwale?id={srodek}").text
    pole = _znacznik_przed(strona, 'name="przychod"')
    assert "value=" not in pole, pole

@pokrywa_mutacje("dodaj_wyposazenie")
def test_wyposazenie_zapisuje_pozycje_ewidencji(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Wyposażenie ze strony: pozycja w ewidencji z datą przyjęcia i ceną. Ta sama usługa co CLI
    `wyposazenie dodaj`; odmowa bez daty przyjęcia nie zostawia pozycji."""
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "w",
        "nazwa": "Monitor 27 cali",
        "data_nabycia": "2027-03-02",
        "data_przyjecia": "2027-03-03",
        "dowod": "FV/2027/11",
        "cena": "899.00",
        "uwagi": "",
    }
    odp = klient.post("/srodki-trwale/wyposazenie", data=dane)
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT nazwa, data_przyjecia FROM wyposazenie") == [("Monitor 27 cali", "2027-03-03")]


def test_wyposazenie_bez_daty_przyjecia_to_odmowa_bez_pozycji(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "z",
        "nazwa": "Krzesło",
        "data_nabycia": "2027-03-02",
        "data_przyjecia": "",
        "dowod": "FV/2027/12",
        "cena": "300.00",
        "uwagi": "",
    }
    odp = klient.post("/srodki-trwale/wyposazenie", data=dane)
    assert odp.status_code == 400, odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM wyposazenie") == [(0,)]


def test_zbycie_bez_wpisu_kpir_pokazuje_ostrzezenie_o_koszcie(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Kradzież (przyczyna K) bez przychodu: kosztu nie ma, więc nie ma nowego wpisu KPiR. Wartość
    # niezamortyzowana 6000,00 zł (bez zaksięgowanych odpisów) zostaje w ewidencji i nie idzie do księgi.
    # Strona ma to powiedzieć, a nie pokazywać `id=None` jak przed poprawką.
    # Zbycie w stycznia: pierwszy odpis przypada na luty, więc przed zbyciem nie ma rat do zaksięgowania.
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    _remanent_poczatkowy(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    dane = _dane(
        csrf,
        id=str(srodek),
        data_zbycia=f"{ROK}-01-31",
        przyczyna="K",
        dokument="Zgłoszenie kradzieży",
        przychod="0,00",
        wpis_kpir="",
        potwierdzenie=f"ZBYCIE SKLADNIKA {srodek}",
    )
    odp = klient.post("/srodki-trwale/zbycie", data=dane)
    assert odp.status_code == 200, odp.text
    assert "Zbycie zapisane bez nowego wpisu w KPiR" in odp.text
    assert "id=None" not in odp.text
    assert "UWAGA: Przyczyna zbycia to" in odp.text
    assert "Wartość niezamortyzowana 6000.00 zł" in odp.text
    assert "nie trafiła do księgi" in odp.text


@pokrywa_mutacje("zlikwiduj_wyposazenie")
def test_wyposazenie_likwidacja_zapisuje_date_i_przyczyne(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Likwidacja ze strony zapisuje datę i przyczynę w wierszu, który zostaje w ewidencji. Ta sama usługa co
    CLI `wyposazenie zlikwiduj`."""
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "w",
        "nazwa": "Monitor 27 cali",
        "data_nabycia": "2027-03-02",
        "data_przyjecia": "2027-03-03",
        "dowod": "FV/2027/11",
        "cena": "899.00",
        "uwagi": "",
    }
    assert klient.post("/srodki-trwale/wyposazenie", data=dane).status_code == 200
    pozycja_id = wiersze(ustawienia, "SELECT id FROM wyposazenie")[0][0]

    odp = klient.post(
        "/srodki-trwale/wyposazenie/zlikwiduj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "l",
            "pozycja_id": str(pozycja_id),
            "data_likwidacji": "2027-06-30",
            "przyczyna": "zużycie",
        },
    )
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT data_likwidacji, przyczyna_likwidacji FROM wyposazenie") == [
        ("2027-06-30", "zużycie")
    ]


def test_wyposazenie_zlikwidowana_pozycja_ma_date_w_tabeli(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Po likwidacji tabela ewidencji pokazuje datę i przyczynę w wierszu tej pozycji, a nie tylko znika z listy wyboru.

    Stary kod nie ma kolumny likwidacji w tabeli, więc wiersz wygląda jak czynny. Oczekiwane: w tabeli kolumna
    „Likwidacja” z datą 2027-06-30 i przyczyną „zużycie”, a numer w kolumnie „Nr” to lp (1), nie id.
    """
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "w",
        "nazwa": "Monitor 27 cali",
        "data_nabycia": "2027-03-02",
        "data_przyjecia": "2027-03-03",
        "dowod": "FV/2027/11",
        "cena": "899.00",
        "uwagi": "",
    }
    assert klient.post("/srodki-trwale/wyposazenie", data=dane).status_code == 200
    pozycja_id = wiersze(ustawienia, "SELECT id FROM wyposazenie")[0][0]
    assert klient.post(
        "/srodki-trwale/wyposazenie/zlikwiduj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "l",
            "pozycja_id": str(pozycja_id),
            "data_likwidacji": "2027-06-30",
            "przyczyna": "zużycie",
        },
    ).status_code == 200

    odp = klient.get("/srodki-trwale")

    assert odp.status_code == 200
    assert 'data-label="Likwidacja"' in odp.text
    assert "2027-06-30" in odp.text and "zużycie" in odp.text
    assert '<td data-label="Nr">1</td>' in odp.text


def test_wyposazenie_powtorka_pokazuje_ze_wynik_jest_wczesniejszy(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Drugie wysłanie tych samych danych tym samym tokenem (powrót w przeglądarce) nie zapisuje nic i strona to mówi.
    # Inna pozycja z tego samego formularza to nowy zapis, a nie wynik pierwszej.
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": TOKEN + "p",
        "nazwa": "Monitor 27 cali",
        "data_nabycia": "2027-03-02",
        "data_przyjecia": "2027-03-03",
        "dowod": "FV/2027/11",
        "cena": "899.00",
        "uwagi": "",
    }
    assert klient.post("/srodki-trwale/wyposazenie", data=dane).status_code == 200
    odp = klient.post("/srodki-trwale/wyposazenie", data=dane)
    assert odp.status_code == 200, odp.text
    assert "nic nie zapisano drugi raz" in odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM wyposazenie") == [(1,)]

    inna = klient.post("/srodki-trwale/wyposazenie", data={**dane, "nazwa": "Drugi monitor"})
    assert inna.status_code == 200, inna.text
    assert "nic nie zapisano drugi raz" not in inna.text
    assert wiersze(ustawienia, "SELECT nazwa FROM wyposazenie ORDER BY lp") == [("Monitor 27 cali",), ("Drugi monitor",)]


# --- C034#11: rodzaj i rodzaj WNiP przy przyjęciu w formularzu; C246#7 i C246#8: formularze strony ---


@pokrywa_mutacje("przyjmij_srodek_trwaly")
def test_wnip_przez_strone_zapisuje_rodzaj_i_rodzaj_wnip(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Licencja na program przyjmowana jako WNiP z formularza. Stawka 20 % z art. 22m ust. 1: okres 60 miesięcy,
    # minimum dla licencji na program 24 miesiące, więc przechodzi. Raćta: 12 000 zł × 20 % / 12 = 200,00 zł.
    csrf = zaloguj(klient, zegar)
    dane = {
        **_dane(csrf, nazwa="Licencja", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="12000", stawka="20"),
        "rodzaj_skladnika": "wnip",
        "rodzaj_wnip": "licencja_program",
    }
    odp = klient.post("/srodki-trwale/przyjmij", data=dane)
    assert odp.status_code == 200, odp.text
    wiersz_srodka = baza_ksiegowa.execute("SELECT rodzaj_skladnika, rodzaj_wnip FROM srodek_trwaly").fetchone()
    assert tuple(wiersz_srodka) == ("wnip", "licencja_program")


@pokrywa_mutacje("przyjmij_srodek_trwaly")
def test_wnip_bez_rodzaju_wnip_to_odmowa_bez_wiersza(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Okres WNiP zależy od rodzaju (art. 22m), więc WNiP bez rodzaju odmawia i nic nie zapisuje.
    csrf = zaloguj(klient, zegar)
    dane = {
        **_dane(csrf, nazwa="Licencja", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="12000", stawka="20"),
        "rodzaj_skladnika": "wnip",
    }
    odp = klient.post("/srodki-trwale/przyjmij", data=dane)
    assert odp.status_code in (400, 409), odp.text[:200]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_trwaly") == 0


@pokrywa_mutacje("przyjmij_srodek_trwaly")
def test_jednorazowy_odpis_zlecony_przez_kolejke_niesie_rodzaj_wnip(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Odpis jednorazowy idzie przez kolejkę. Rodzaj składnika i rodzaj WNiP z formularza muszą dojść do zadania,
    # inaczej przyjęcie zapisze środek bez rodzaju WNiP.
    csrf = zaloguj(klient, zegar)
    dane = {
        **_dane(
            csrf, token="token-jednorazowy-wnip-0123456789", nazwa="Licencja", kst="491",
            data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="1000", stawka="", metoda="jednorazowa",
            potwierdzam_uprawnienie_jednorazowe="1",
        ),
        "rodzaj_skladnika": "wnip",
        "rodzaj_wnip": "licencja_program",
    }
    odp = klient.post("/srodki-trwale/przyjmij", data=dane)
    assert odp.status_code == 202, odp.text
    parametry = json.loads(
        baza_ksiegowa.execute("SELECT parametry FROM kolejka_zadan WHERE rodzaj = 'srodek_przyjmij'").fetchone()[0]
    )
    assert parametry["rodzaj_skladnika"] == "wnip"
    assert parametry["rodzaj_wnip"] == "licencja_program"


def test_strona_nie_pokazuje_napedu_samochodu_dla_srodka_spoza_741(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # KST 491 nie jest samochodem, więc sekcja napędu i CO2 nie ma się pokazywać (C246#8).
    csrf = zaloguj(klient, zegar)
    klient.post("/srodki-trwale/przyjmij", data=_dane(csrf, nazwa="Drukarka", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="100", stawka="20"))
    sid = baza_ksiegowa.execute("SELECT id FROM srodek_trwaly").fetchone()[0]
    odp = klient.get(f"/srodki-trwale?id={sid}")
    assert odp.status_code == 200, odp.text[:200]
    assert "Rodzaj napędu" not in odp.text


def test_formularz_zbycia_nie_zaznacza_domyslnie_przyczyny(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Nieodwracalne zbycie: żadna przyczyna nie jest zaznaczona z góry, a wybór jest wymagany (C246#7).
    csrf = zaloguj(klient, zegar)
    klient.post("/srodki-trwale/przyjmij", data=_dane(csrf, nazwa="Drukarka", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="100", stawka="20"))
    sid = baza_ksiegowa.execute("SELECT id FROM srodek_trwaly").fetchone()[0]
    odp = klient.get(f"/srodki-trwale?id={sid}")
    assert odp.status_code == 200, odp.text[:200]
    assert 'name="przyczyna" value="S" checked' not in odp.text
    assert 'name="przyczyna" value="S" required' in odp.text


def test_linki_wyboru_skladnika_prowadza_na_ewidencje_takze_po_post(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Po POST strona jest renderowana pod adresem trasy POST. Względny `?id=` prowadziłby tam i kończył się 405.
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/srodki-trwale/przyjmij",
        data=_dane(csrf, nazwa="Drukarka", kst="491", data_przyjecia=f"{ROK}-03-01", wartosc_poczatkowa="3 000,00", stawka="20"),
    )
    assert odp.status_code == 200, odp.text
    sid = baza_ksiegowa.execute("SELECT id FROM srodek_trwaly").fetchone()[0]
    assert f'href="/srodki-trwale?id={sid}"' in odp.text
    assert 'href="?id=' not in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odpis_spolki_pokazuje_kwote_bilansowa_nie_podatkowa(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Laptop 6 000 zł: stawka podatkowa 20 % daje ratę 100,00 zł, a bilansowa 10 % daje 50,00 zł. Przycisk
    # księguje kwotę bilansową, więc ekran i plan muszą pokazać 50,00 zł, a nie 100,00 zł z KPiR.
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), nazwa=str(ROK), data_od=date(ROK, 1, 1), data_do=date(ROK, 12, 31)
    )
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=date(ROK, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=_kontekst(ustawienia), obowiazuje_od=date(ROK, 1, 1))
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        baza_ksiegowa, kontekst=_kontekst(ustawienia), srodek_trwaly_id=srodek, stawka=Decimal("0.10")
    )
    plan = polecenia.pobierz_plan_odpisow(ustawienia.cfg, baza_ksiegowa, srodek, kontekst=_kontekst(ustawienia))
    assert plan[0].kwota == Decimal("50.00")
    zaloguj(klient, zegar)
    odp = klient.get(f"/srodki-trwale?id={srodek}")
    assert odp.status_code == 200, odp.text
    assert 'class="kwota-duza">50,00' in odp.text
    assert 'class="kwota-duza">100,00' not in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_nie_widzi_ewidencji_wyposazenia_na_stronie(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Wyposażenie towarzyszy KPiR (kolumna 15). Spółka na księgach handlowych nie dostaje sekcji ani formularza.
    zaloguj(klient, zegar)
    odp = klient.get("/srodki-trwale")
    assert odp.status_code == 200, odp.text
    assert "naglowek-wyposazenie" not in odp.text
    assert 'action="/srodki-trwale/wyposazenie"' not in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_nie_widzi_storna_odpisu_na_stronie(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Storno odpisu to tor KPiR. Na księgach handlowych usługa zawsze odmawia, więc formularz z przyciskiem
    „Stornuj odpis” nie może tam być pułapką. Zwykły odpis spółki zostaje na stronie.

    MUTACJA-DOWOD: usunięcie `{% if pokaz_storno %}` z szablonu czerwieni asercję o formularzu storna."""
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    zaloguj(klient, zegar)
    odp = klient.get(f"/srodki-trwale?id={srodek}")
    assert odp.status_code == 200, odp.text
    assert 'action="/srodki-trwale/odpis-storno"' not in odp.text
    assert 'action="/srodki-trwale/odpis"' in odp.text


def test_zbycie_bez_faktury_zapisuje_przychod_i_koszt_w_kpir_i_skladce(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Laptop 6 000 zł, stawka 20 %: odpis w lutym to 100,00 zł (6 000 × 20 % / 12). Zbycie 28.02 bez faktury z
    # przychodem 1 500,00 zł. Koszt to wartość niezamortyzowana 6 000,00 − 100,00 = 5 900,00 zł; przychód trafia do
    # kol. 10 wpisu KPiR i do wyłączenia ze składki zdrowotnej, a koszt do kol. 15.
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    _remanent_poczatkowy(baza_ksiegowa)
    polecenia.zaksieguj_odpis(ustawienia.cfg, baza_ksiegowa, srodek, f"{ROK}-02", kontekst=_kontekst(ustawienia))
    csrf = zaloguj(klient, zegar)
    dane = _dane(
        csrf,
        id=str(srodek),
        data_zbycia=f"{ROK}-02-28",
        przyczyna="S",
        dokument="Faktura sprzedaży nr 12/2026",
        przychod="1 500,00",
        potwierdzenie=f"ZBYCIE SKLADNIKA {srodek}",
    )
    odp = klient.post("/srodki-trwale/zbycie", data=dane)
    assert odp.status_code == 200, odp.text
    przychod, koszt = baza_ksiegowa.execute(
        "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE zrodlo_typ = 'dowod_wewnetrzny' AND zrodlo_id = ? ORDER BY id DESC LIMIT 1",
        (srodek,),
    ).fetchone()
    assert (Decimal(przychod), Decimal(koszt)) == (Decimal("1500.00"), Decimal("5900.00"))
    wylaczony_przychod, wylaczony_koszt = baza_ksiegowa.execute(
        "SELECT przychod, koszt FROM wylaczenie_ze_skladki WHERE srodek_trwaly_id = ?", (srodek,)
    ).fetchone()
    assert (Decimal(wylaczony_przychod), Decimal(wylaczony_koszt)) == (Decimal("1500.00"), Decimal("5900.00"))


@pokrywa_mutacje("stornuj_odpis")
def test_storno_odpisu_zdejmuje_wiersz_zapisuje_wpis_ujemny_i_dziennik(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Skutek w bazie: storno odpisu za luty usuwa wiersz `odpis_amortyzacyjny`, KPiR dostaje wpis ujemny na
    kwotę odpisu (100,00 zł) obok pierwotnego, a dziennik zapisuje `odpis_amortyzacyjny_storno`. Storno za miesiąc
    bez odpisu to odmowa (409, jak każda odmowa domeny na stronie) i nic się nie zmienia."""
    srodek = _przyjmij(ustawienia, baza_ksiegowa)
    _remanent_poczatkowy(baza_ksiegowa)
    polecenia.zaksieguj_odpis(ustawienia.cfg, baza_ksiegowa, srodek, f"{ROK}-02", kontekst=_kontekst(ustawienia))
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'odpis_amortyzacyjny_storno'")
    dane = _dane(csrf, id=str(srodek), miesiac=f"{ROK}-02", potwierdzenie=f"STORNO {ROK}-02")

    odp = klient.post("/srodki-trwale/odpis-storno", data=dane)

    assert odp.status_code == 200, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM odpis_amortyzacyjny") == 0
    kwoty = baza_ksiegowa.execute(
        "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'odpis_amortyzacyjny' ORDER BY id"
    ).fetchall()
    assert [Decimal(k[0]) for k in kwoty] == [Decimal("100.00"), Decimal("-100.00")]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'odpis_amortyzacyjny_storno'") == przed + 1

    odmowa = klient.post(
        "/srodki-trwale/odpis-storno",
        data=_dane(csrf, token=TOKEN + "x", id=str(srodek), miesiac=f"{ROK}-03", potwierdzenie=f"STORNO {ROK}-03"),
    )
    assert odmowa.status_code == 409, odmowa.text
    assert "nie ma czego stornować" in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ = 'odpis_amortyzacyjny'") == 2


def test_stawka_na_rok_tym_samym_tokenem_z_inna_stawka_to_nowy_zapis(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Skrót danych wiąże wynik z formularzem: inna stawka pod tym samym tokenem to nowy zapis na ten rok.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Maszyna", kst="803", wartosc="100000,00", stawka="14")
    csrf = zaloguj(klient, zegar)
    token = "token-stawki-dwa-0123456789abcdef"
    rok = str(ROK + 1)

    pierwsza = klient.post(
        "/srodki-trwale/stawka-roku",
        data=_dane(csrf, token=token, id=str(srodek), rok=rok, stawka="20", podstawa="szybki_postep"),
    )
    assert pierwsza.status_code == 200, pierwsza.text

    druga = klient.post(
        "/srodki-trwale/stawka-roku",
        data=_dane(csrf, token=token, id=str(srodek), rok=rok, stawka="18", podstawa="szybki_postep"),
    )
    assert druga.status_code == 200, druga.text
    stawki = [Decimal(s) for (s,) in baza_ksiegowa.execute("SELECT stawka FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek,))]
    assert stawki == [Decimal("0.18")]


def test_odmowa_podwyzszenia_bez_przypadku_zwalnia_token_i_poprawiona_stawka_sie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Podwyższenie bez przypadku z art. 22i ust. 2 odmawia przed zapisem, więc poprawiona stawka z tym samym tokenem ma się zapisać.
    srodek = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Maszyna", kst="803", wartosc="100000,00", stawka="14")
    csrf = zaloguj(klient, zegar)
    token = "token-stawki-zwolnij-0123456789abcdef"
    rok = str(ROK + 1)

    odmowa = klient.post(
        "/srodki-trwale/stawka-roku",
        data=_dane(csrf, token=token, id=str(srodek), rok=rok, stawka="20", podstawa=""),
    )

    assert odmowa.status_code == 409
    assert "Podwyższenie stawki wymaga przypadku z art. 22i ust. 2" in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_stawka_roku") == 0

    poprawiona = klient.post(
        "/srodki-trwale/stawka-roku",
        data=_dane(csrf, token=token, id=str(srodek), rok=rok, stawka="20", podstawa="szybki_postep"),
    )

    assert poprawiona.status_code == 200, poprawiona.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_stawka_roku") == 1


def test_odmowa_nie_srodka_zwalnia_token_i_poprawiony_zakup_sie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Zakup spoza listy środków to odmowa przed zapisem, więc poprawiony wybór z tym samym tokenem ma się wykonać.
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    faktura = wstaw_fakture_zakupu(baza_ksiegowa, faktura_id=10, netto="12300.00", vat="2829.00", brutto="15129.00")
    polecenia.zaksieguj_fakture_zakupu(
        ustawienia.cfg,
        baza_ksiegowa,
        faktura,
        kontekst=_kontekst(ustawienia),
        miesiac=f"{ROK}-08",
        srodek_trwaly=True,
    )
    csrf = zaloguj(klient, zegar)
    token = "token-nie-srodek-zwolnij-0123456789"

    odmowa = klient.post(
        "/srodki-trwale/nie-srodek",
        data=_dane(csrf, token=token, faktura_zakupu="999", uzasadnienie="materiał zużyty"),
    )

    assert odmowa.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_nie_srodek'") == 0

    poprawiony = klient.post(
        "/srodki-trwale/nie-srodek",
        data=_dane(csrf, token=token, faktura_zakupu=str(faktura), uzasadnienie="materiał zużyty"),
    )

    assert poprawiony.status_code == 200, poprawiony.text[:200]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'zakup_nie_srodek' AND encja_id = ?", faktura) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_pokazuje_naped_dla_745_bez_odpowiedzi(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # KŚT 745 bez kategorii i bez odpowiedzi: odmowa odpisu prosi o podanie napędu, więc formularz napędu ma się pokazać
    # (warunek `is not False`). Stan z migracji 0485 wprost w bazie, bo przyjęcie zawsze zapisuje odpowiedź.
    sid = _przyjmij(ustawienia, baza_ksiegowa, nazwa="Elektryk", kst="745", stawka="14", kategoria="nie_osobowy")
    zaloguj(klient, zegar)
    baza_ksiegowa.execute(
        "UPDATE srodek_trwaly SET kategoria_samochodu = NULL, samochod_osobowy = NULL WHERE id = ?", (sid,)
    )
    baza_ksiegowa.commit()
    odp = klient.get(f"/srodki-trwale?id={sid}")
    assert odp.status_code == 200, odp.text[:200]
    assert "Rodzaj napędu" in odp.text
