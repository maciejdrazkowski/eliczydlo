"""Księgi handlowe na stronie: plan kont, dziennik, obroty i salda,
sprawozdanie (odczyt zgodny z adapterem, wydruk jako pobranie pliku).
Ekrany tylko dla podmiotu na księgach handlowych (KPiR: 404, pozycji nie
ma w menu).

MUTACJA-DOWOD: w `ekrany.dostepny` zwrot `handlowe if tor ==
TOR_KSIEGI_HANDLOWE else not handlowe` zamieniony na `True` → czerwone
`test_jdg_nie_ma_ekranow_ksiag_handlowych` (4 adresy),
`test_jdg_wydruk_sprawozdania_to_404` i `test_menu_toru`; w
`trasy/sprawozdanie.py::eksport` wywołanie `eksportuj_sprawozdanie`
zastąpione zwrotem `Path("brak.csv")` → czerwone
`test_wydruk_sprawozdania_zapisuje_plik_i_wpis_dziennika` i
`test_wydruk_bez_okresu_to_odmowa_bez_pliku`. Po cofnięciu zielono.
"""

from __future__ import annotations

import csv
import io
import re

import pytest

from datetime import date
from decimal import Decimal

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, tekst_widoczny, zasiej_ksiegi

STRONY = ["/ksiegi/plan-kont", "/ksiegi/dziennik", "/ksiegi/obroty-salda", "/sprawozdanie"]


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="t")


@pytest.mark.parametrize("forma_prawna", ["jdg"])
@pytest.mark.parametrize("adres", STRONY)
def test_jdg_nie_ma_ekranow_ksiag_handlowych(klient, konto, csrf_sesji, adres):
    assert klient.get(adres).status_code == 404


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_jdg_wydruk_sprawozdania_to_404(klient, konto, csrf_sesji):
    odp = klient.post("/sprawozdanie/eksport", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert odp.status_code == 404


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_menu_toru(klient, konto, csrf_sesji, forma_prawna):
    strona = klient.get("/ksiegi/dziennik")
    assert strona.status_code == 200
    for adres in STRONY:
        assert re.search(rf'href="{re.escape(adres)}(\?okres=[0-9]{{4}}-[0-9]{{2}})?"', strona.text), adres
    assert re.search(r'href="/ksiegi/dziennik\?okres=[0-9]{4}-[0-9]{2}" aria-current="page"', strona.text)
    assert not re.search(r'href="/profile-(podatkowe|ubezpieczeniowe)[?"]', strona.text)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pytest.mark.parametrize("adres", STRONY)
def test_swiezy_podmiot_bez_okresu_pokazuje_stan_pusty_nie_blad(klient, konto, csrf_sesji, adres):
    strona = klient.get(adres)
    assert strona.status_code == 200
    tekst = tekst_widoczny(strona.text)
    if adres == "/ksiegi/plan-kont":
        assert "Plan kont" in tekst
    else:
        assert "Nie ma żadnego okresu obrotowego" in tekst


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_widoki_zgodne_z_adapterem(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    kontekst = _kontekst(ustawienia)
    # Sprawozdanie bez zatrudnienia odmawia (brak to odmowa, nie zero), więc widok ma je mieć.
    uslugi_ksiegi.zapisz_zatrudnienie(
        baza_ksiegowa,
        kontekst=kontekst,
        okres_id=baza_ksiegowa.execute("SELECT max(id) FROM okres_obrotowy").fetchone()[0],
        zatrudnienie=Decimal("5"),
        oswiadczyl="Testowy Kierownik",
        dzien=date(2027, 1, 20),
    )

    plan = polecenia.pobierz_plan_kont(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    strona = klient.get("/ksiegi/plan-kont").text
    assert len(plan) > 20
    assert all(k.numer in strona and k.nazwa in strona for k in plan[:25])

    dziennik = polecenia.pobierz_dziennik(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    strona = klient.get("/ksiegi/dziennik").text
    assert dziennik.okres_nazwa in strona and dziennik.okres_zakres in strona
    assert len(dziennik.wiersze) >= 3
    assert all(w.opis in strona for w in dziennik.wiersze)

    obroty = polecenia.pobierz_obroty_i_salda(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    strona = tekst_widoczny(klient.get("/ksiegi/obroty-salda").text)
    assert obroty.zgadza_sie and "zestawienie się domyka" in strona
    assert obroty.sumy is not None and obroty.sumy.obroty_wn in strona and "RAZEM" in strona
    assert all(w.konto_numer in strona for w in obroty.wiersze)

    sprawozdanie = polecenia.pobierz_sprawozdanie(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    strona = tekst_widoczny(klient.get("/sprawozdanie").text)
    assert sprawozdanie.zgadza_sie and "sprawozdanie się domyka" in strona
    assert f"Suma aktywów: {sprawozdanie.suma_aktywow}. Suma pasywów: {sprawozdanie.suma_pasywow}." in strona
    assert f"Wynik netto: {sprawozdanie.wynik_netto}" in strona
    assert all(w.tytul in strona for w in sprawozdanie.aktywa)
    assert "Rok poprzedni" in strona


@pokrywa_mutacje("eksportuj_sprawozdanie")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_wydruk_sprawozdania_zapisuje_plik_i_wpis_dziennika(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    uslugi_ksiegi.zapisz_zatrudnienie(
        baza_ksiegowa,
        kontekst=_kontekst(ustawienia),
        okres_id=baza_ksiegowa.execute("SELECT max(id) FROM okres_obrotowy").fetchone()[0],
        zatrudnienie=Decimal("5"),
        oswiadczyl="Testowy Kierownik",
        dzien=date(2027, 1, 20),
    )
    okres = baza_ksiegowa.execute("SELECT max(id) FROM okres_obrotowy").fetchone()[0]
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "okres_id": str(okres)}
    odp = klient.post("/sprawozdanie/eksport", data=dane)
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    pliki = list((ustawienia.cfg.sciezka("biezace") / "2026" / "sprawozdanie").glob("*"))
    assert len(pliki) == 1
    assert pliki[0].read_bytes() == odp.content and len(odp.content) > 0
    assert liczba_dziennika(ustawienia, "sprawozdanie_eksport") == 1
    #: powtórka z tym samym tokenem buduje plik od nowa: zawartość CSV jest ta sama, a wpis w dzienniku
    #: jest drugi. Plik na dysku zostaje jeden, bo nazwa jest stała i nadpisanie idzie do `dane_przed`.
    powtorka = klient.post("/sprawozdanie/eksport", data=dane)
    assert powtorka.status_code == 200 and powtorka.content == odp.content
    assert len(list((ustawienia.cfg.sciezka("biezace") / "2026" / "sprawozdanie").glob("*"))) == 1
    assert liczba_dziennika(ustawienia, "sprawozdanie_eksport") == 2


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_wydruk_bez_okresu_to_odmowa_bez_pliku(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    odp = klient.post("/sprawozdanie/eksport", data={"csrf": csrf_sesji, "token_operacji": TOKEN})
    assert odp.status_code == 409 and "Nie ma żadnego okresu obrotowego" in odp.text
    assert not (ustawienia.cfg.sciezka("biezace") / "2026" / "sprawozdanie").exists()
    assert liczba_dziennika(ustawienia, "sprawozdanie_eksport") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_zestawienie_obrotow_csv")
def test_zestawienie_obrotow_csv_zapisuje_plik_i_oddaje_go_do_pobrania(
    klient, csrf_sesji, konto, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    odp = klient.post(
        "/ksiegi/obroty-salda/csv", data={"csrf": csrf_sesji, "token_operacji": TOKEN}
    )
    assert odp.status_code == 200, odp.text
    plik = max(ustawienia.cfg.sciezka("eksport").iterdir(), key=lambda p: p.stat().st_mtime)
    assert plik.name in odp.headers["content-disposition"]
    assert odp.content == plik.read_bytes()


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zapisz_ksiege_glowna_csv")
def test_ksiega_konta_csv_bez_numeru_i_z_nieistniejacym_kontem_nie_zapisuje_pliku(
    klient, csrf_sesji, konto, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    eksport = ustawienia.cfg.sciezka("eksport")
    przed = sorted(eksport.iterdir()) if eksport.exists() else []
    assert klient.post(
        "/ksiegi/obroty-salda/ksiega-csv",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "konto": "  "},
    ).status_code == 400
    odp = klient.post(
        "/ksiegi/obroty-salda/ksiega-csv",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "konto": "99999"},
    )
    assert odp.status_code == 409
    assert (sorted(eksport.iterdir()) if eksport.exists() else []) == przed


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ksiega_konta_csv_zapisuje_zapisy_konta(klient, csrf_sesji, konto, ustawienia, baza_ksiegowa, forma_prawna):
    """Udane pobranie księgi konta 130 z zasiewu: bilans otwarcia 5000,00 Wn i wpłata 1230,00 Wn z 20.05.2026.
    Saldo narastające ręcznie: 5000,00 + 1230,00 = 6230,00. Plik ma kropkę dziesiętną i dwa miejsca po przecinku
    (`ksiegi/eksport.py::_kwota`), więc liczby w nim są w tej postaci. Pierwszy wiersz danych to saldo sprzed okresu,
    0,00; dekret otwarcia jest zwykłym wierszem księgi (`ksiegi/ksiega_glowna.py`, `KsiegaKonta`), więc saldo idzie 5000,00."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)

    odp = klient.post(
        "/ksiegi/obroty-salda/ksiega-csv",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "konto": "130"},
    )

    assert odp.status_code == 200, odp.text
    wiersze = list(csv.reader(io.StringIO(odp.content.decode("utf-8"))))
    # Cztery wiersze nagłówka pliku i wiersz nazw kolumn, potem zapisy: data, konto, strona, kwota, saldo, opis.
    zapisy = [[w[0], w[3], w[4], w[5], w[6], w[8]] for w in wiersze[5:]]
    assert zapisy == [
        ["2026-01-01", "130", "", "", "0.00", "bilans otwarcia"],
        ["2026-01-01", "130", "Wn", "5000.00", "5000.00", "Bilans otwarcia"],
        ["2026-05-20", "130", "Wn", "1230.00", "6230.00", "Wpłata odbiorcy"],
    ]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dziennik_i_obroty_pokazuja_okres_z_zapytania(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Dziennik i obroty pokazują okres wybrany w adresie (`okres_id`), a nie ostatni.

    Dwa okresy: 2027 z danymi i pusty 2028 (ostatni). Bez przekazania `okres_id` do adaptera
    strona dla okresu 2027 pokazałaby pusty 2028 i zapis z 2027 nie dałby się obejrzeć.

    MUTACJA-DOWOD: w `web/trasy/ksiegi_dziennik.py::dziennik` zastąp `okres_id=okres_id_z_napisu(okres_id)`
    przez brak argumentu — asercja o dekretach 2027 jest czerwona."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip, rok=2027)
    kontekst = _kontekst(ustawienia)
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa,
        kontekst=kontekst,
        nazwa="2028",
        data_od=date(2028, 1, 1),
        data_do=date(2028, 12, 31),
    )
    okresy = {o.data_od.year: o for o in uslugi_ksiegi.okresy(baza_ksiegowa)}
    assert set(okresy) == {2027, 2028}

    dziennik = polecenia.pobierz_dziennik(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst, okres_id=okresy[2027].id
    )
    strona = klient.get(f"/ksiegi/dziennik?okres_id={okresy[2027].id}").text
    assert dziennik.okres_nazwa in strona
    assert len(dziennik.wiersze) >= 3
    assert all(w.opis in strona for w in dziennik.wiersze)

    pusty = tekst_widoczny(klient.get(f"/ksiegi/dziennik?okres_id={okresy[2028].id}").text)
    assert "W tym okresie nie ma jeszcze żadnego dekretu" in pusty

    obroty = tekst_widoczny(klient.get(f"/ksiegi/obroty-salda?okres_id={okresy[2028].id}").text)
    assert f"Okres obrotowy: {okresy[2028].nazwa}" in obroty


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ksiega_konta_csv_przekazuje_zaznaczona_analityke(klient, csrf_sesji, konto, ustawienia, monkeypatch, forma_prawna):
    """Pole `z_analityka` ze strony idzie do tej samej funkcji co `ksiegi ksiega --z-analityka`.
    Bez zaznaczenia pole nie przychodzi i funkcja dostaje `False`."""
    wolania: list[dict] = []

    def _spy(cfg, conn, *, kontekst, **kwargs):
        wolania.append(kwargs)
        plik = cfg.sciezka("eksport") / "ksiega-spy.csv"
        plik.parent.mkdir(parents=True, exist_ok=True)
        plik.write_text("x", encoding="utf-8")
        return plik

    monkeypatch.setattr(polecenia, "zapisz_ksiege_glowna_csv", _spy)
    odp = klient.post(
        "/ksiegi/obroty-salda/ksiega-csv",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "konto": "200", "z_analityka": "1", "okres_id": "7"},
    )
    assert odp.status_code == 200, odp.text
    odp = klient.post(
        "/ksiegi/obroty-salda/ksiega-csv",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "konto": "200"},
    )
    assert odp.status_code == 200, odp.text
    assert wolania == [
        {"konto_numer": "200", "okres_id": 7, "z_analityka": True},
        {"konto_numer": "200", "okres_id": None, "z_analityka": False},
    ]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_obrotow_ostrzega_o_niezamknietym_poprzednim_okresie(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Okres 2026 otwarty przed okresem 2027: strona zestawienia 2027 pokazuje uwagę z nazwą 2026 i tę samą
    wartość, co adapter. Po zamknięciu 2026 (SQL, bo samo zamknięcie nie jest tu przedmiotem testu) uwagi nie ma.
    Przed poprawką szablon nie dostawał pola `ostrzezenie`, więc pierwsza asercja pada."""
    from eliczydlo.ksiegi import osoba
    from eliczydlo.ksiegi.dziennik import PozycjaDekretu

    kontekst = _kontekst(ustawienia)
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31)
    )
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=date(2026, 1, 1))
    # 2027 idzie bez bilansu otwarcia: bilans wolno wpisać tylko do pierwszego okresu, a 2026 już istnieje.
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    osoba.ustal(baza_ksiegowa, nazwa="Anna Testowa", od=date(2027, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(baza_ksiegowa, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))
    uslugi_ksiegi.zaksieguj_dekret(
        baza_ksiegowa,
        kontekst=kontekst,
        data_operacji=date(2027, 3, 1),
        data_zaksiegowania=date(2027, 3, 1),
        opis="wpłata 2027",
        pozycje=[
            PozycjaDekretu("130", "Wn", Decimal("100.00")),
            PozycjaDekretu("700", "Ma", Decimal("100.00")),
        ],
    )

    obroty = polecenia.pobierz_obroty_i_salda(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst)
    assert obroty.ostrzezenie is not None and "„2026”" in obroty.ostrzezenie
    strona = tekst_widoczny(klient.get("/ksiegi/obroty-salda").text)
    assert "Okres „2026” nie jest zamknięty." in strona
    assert obroty.zgadza_sie and "zestawienie się domyka" in strona

    baza_ksiegowa.execute("UPDATE okres_obrotowy SET status = 'zamkniety' WHERE nazwa = '2026'")
    baza_ksiegowa.commit()
    assert "nie jest zamknięty" not in tekst_widoczny(klient.get("/ksiegi/obroty-salda").text)
