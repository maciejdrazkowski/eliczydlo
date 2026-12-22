"""Ekran „Remanenty” na stronie: katalog, pozycje spisu, eksport CSV i
wpis remanentu w dwóch krokach (podgląd bez zapisu, potem zapis po pisemnym
potwierdzeniu i z jednorazowym tokenem).

Dowody: dane widoku = wynik `polecenia.pobierz_remanenty_roku`; spis składa TA
SAMA funkcja co okno (`klienci.formularze_remanentu.zbierz_spis`); po zapisie
wiersz w `remanent`, pozycje w `pozycja_remanentu`, wpis KPiR nr 1,
`dziennik_zdarzen` i `dane/eksport/remanenty.csv`; eksport bajt w bajt jak
`uslugi.kpir.eksportuj_remanenty` (CLI).

MUTACJA-DOWOD: w `web/trasy/remanenty.py::zapisz` wywołanie
`sprawdz_potwierdzenie` zamienione na `pass` → czerwony
`test_zapis_wymaga_pisemnego_potwierdzenia`; w `formularze_remanentu.zbierz_spis`
warunek `z_arkusza != pozycja.wartosc` zamieniony na `False` → czerwony
`test_niezgodnosc_z_arkuszem_odmawia_i_odsyla_formularz`; w
`web/trasy/remanenty.py::podglad` doklejone wywołanie `polecenia.zapisz_remanent_poczatkowy`
→ czerwony `test_podglad_niczego_nie_zapisuje`. Po cofnięciu zielono.
"""

from __future__ import annotations

import csv
import re
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.klienci.formularze_remanentu import zbierz_spis
from eliczydlo.core.kwoty import parsuj_kwote
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.web.dane_ekranow import ROK, liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "token-remanentu-0123456789abcdef"
SPIS = [
    ("Mąka", "10", "kg", "2,50", ""),
    ("Cukier", "4,5", "kg", "3,00", "13,50"),
]

def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")

def _pola(wiersze, *, rodzaj="poczatkowy", rok=ROK, **dodatkowe):
    """Dane formularza: powtarzalne pola jako listy (tak wysyła je przeglądarka)."""
    pola = {
        "rodzaj": rodzaj,
        "rok": str(rok),
        "data_spisu": f"{rok}-01-01",
        "nazwa": [w[0] for w in wiersze],
        "ilosc": [w[1] for w in wiersze],
        "jm": [w[2] for w in wiersze],
        "cena": [w[3] for w in wiersze],
        "arkusz": [w[4] for w in wiersze],
    }
    pola.update(dodatkowe)
    return pola

def _zapisz(klient, csrf, wiersze, *, rodzaj="poczatkowy", token=TOKEN, potwierdzenie=None, **dodatkowe):
    fraza = potwierdzenie if potwierdzenie is not None else f"ZAPISZ REMANENT {rodzaj.upper()} {ROK}"
    return klient.post(
        "/remanenty/zapisz",
        data={**_pola(wiersze, rodzaj=rodzaj, **dodatkowe), "csrf": csrf, "token_operacji": token, "potwierdzenie": fraza},
    )

def _remanenty(conn):
    return [tuple(w) for w in conn.execute("SELECT typ, rok, wartosc FROM remanent ORDER BY id")]

def test_formularz_zbierz_spis_to_ta_sama_funkcja_co_okno():
    spis = zbierz_spis(SPIS, spis_pusty=False)
    assert [p.nazwa for p in spis.pozycje] == ["Mąka", "Cukier"]
    assert spis.wartosc == parsuj_kwote("38,50")  # 10 × 2,50 + 4,5 × 3,00
    assert zbierz_spis([("", "", "", "", "")], spis_pusty=True).pozycje == []
    with pytest.raises(NieprawidloweDaneError):
        zbierz_spis([("", "", "", "", "")], spis_pusty=False)
    with pytest.raises(NieprawidloweDaneError):
        zbierz_spis([("Mąka", "10", "kg", "2,50", "26,00")], spis_pusty=False)
    with pytest.raises(NieprawidloweDaneError):
        zbierz_spis([("Mąka", "dużo", "kg", "2,50", "")], spis_pusty=False)
    with pytest.raises(NieprawidloweDaneError):
        zbierz_spis([("Mąka", "1", "kg", "1", "")], spis_pusty=True)

def test_widok_zgadza_sie_z_adapterem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    spis = zbierz_spis(SPIS, spis_pusty=False)
    polecenia.zapisz_remanent_poczatkowy(
        ustawienia.cfg, baza_ksiegowa, ROK, date(ROK, 1, 1), spis.wartosc, kontekst=_kontekst(ustawienia), pozycje=spis.pozycje
    )
    zaloguj(klient, zegar)
    odp = klient.get(f"/remanenty?rok={ROK}")
    assert odp.status_code == 200
    dane = polecenia.pobierz_remanenty_roku(ustawienia.cfg, baza_ksiegowa, ROK, kontekst=_kontekst(ustawienia))
    assert dane.kafel_poczatkowy_tekst and f"{dane.kafel_poczatkowy_tekst} zł" in odp.text
    for wiersz in dane.wiersze:
        assert wiersz.typ_tekst in odp.text and wiersz.data in odp.text
        szczegoly = klient.get(f"/remanenty?rok={ROK}&remanent={wiersz.id}")
        assert szczegoly.status_code == 200
        for pozycja in polecenia.pobierz_pozycje_remanentu(ustawienia.cfg, baza_ksiegowa, wiersz.id, kontekst=_kontekst(ustawienia)):
            assert pozycja.nazwa in szczegoly.text
            assert f"{pozycja.wartosc_tekst} zł" in szczegoly.text
    assert dane.blokada_poczatkowy  # remanent początkowy już istnieje: formularz zastąpiony powodem
    assert dane.blokada_poczatkowy in odp.text
    assert klient.get(f"/remanenty?rok={ROK}&remanent=abc").status_code == 400

def test_podglad_niczego_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post("/remanenty/podglad", data={**_pola(SPIS), "csrf": csrf})
    assert odp.status_code == 200, odp.text
    spis = zbierz_spis(SPIS, spis_pusty=False)
    assert "Mąka" in odp.text and "Cukier" in odp.text
    assert "38,50" in odp.text  # suma z funkcji wspólnej, nie z szablonu
    assert f"ZAPISZ REMANENT POCZATKOWY {ROK}" in odp.text
    assert spis.wartosc == parsuj_kwote("38,50") and [p.nazwa for p in spis.pozycje] == ["Mąka", "Cukier"]
    assert _remanenty(baza_ksiegowa) == []
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM pozycja_remanentu") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kpir_wpis") == 0

@pokrywa_mutacje("zapisz_remanent_poczatkowy")
def test_zapis_remanentu_poczatkowego_zostawia_wiersze_dziennik_i_eksport(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = _zapisz(klient, csrf, SPIS)
    assert odp.status_code == 200, odp.text
    assert "zapisany (2 pozycji, 38,50 zł)" in odp.text
    assert [(t, r, str(w)) for t, r, w in _remanenty(baza_ksiegowa)] == [("poczatkowy", ROK, "38.50")]
    pozycje = [tuple(w) for w in baza_ksiegowa.execute(
        "SELECT lp, nazwa, ilosc, jm, cena_jednostkowa, wartosc FROM pozycja_remanentu ORDER BY lp")]
    # Ręcznie: Mąka 10 × 2,50 = 25,00 zł; Cukier 4,5 × 3,00 = 13,50 zł. Ilość nie może zamienić się z ceną.
    assert [(lp, nazwa, Decimal(ilosc), jm, Decimal(cena), Decimal(wartosc))
            for lp, nazwa, ilosc, jm, cena, wartosc in pozycje] == [
        (1, "Mąka", Decimal("10"), "kg", Decimal("2.50"), Decimal("25.00")),
        (2, "Cukier", Decimal("4.5"), "kg", Decimal("3.00"), Decimal("13.50")),
    ]
    assert baza_ksiegowa.execute("SELECT lp FROM kpir_wpis WHERE rok = ? ORDER BY lp", (ROK,)).fetchone()[0] == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed
    plik = ustawienia.cfg.sciezka("eksport") / "remanenty.csv"
    assert plik.is_file()
    with plik.open(encoding="utf-8", newline="") as f:
        wiersze_csv = list(csv.DictReader(f))
    # Plik niesie wiersz remanentu, nie pozycje (kpir/eksport.py: eksportuj_remanenty): typ, rok i wartość 38,50 zł.
    assert [(w["typ"], w["rok"], w["wartosc"]) for w in wiersze_csv] == [("poczatkowy", str(ROK), "38.50")]
    # Katalog po zapisie: blokada zamiast formularza.
    assert "już istnieje" in klient.get(f"/remanenty?rok={ROK}").text

def test_zapis_jeden_wiersz(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    pierwszy = _zapisz(klient, csrf, SPIS)
    drugi = _zapisz(klient, csrf, SPIS)
    assert pierwszy.status_code == drugi.status_code == 200
    assert "nic nie zapisano drugi raz" in drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM remanent") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM pozycja_remanentu") == 2
    # Nowy token na już zapisany remanent: odmowa domeny, nic się nie dubluje.
    trzeci = _zapisz(klient, csrf, SPIS, token=TOKEN + "x")
    assert trzeci.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM remanent") == 1

def test_zapis_wymaga_pisemnego_potwierdzenia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    for zle in ("", "zapisz", f"ZAPISZ REMANENT KONCOWY {ROK}", f"zapisz remanent poczatkowy {ROK}"):
        assert _zapisz(klient, csrf, SPIS, potwierdzenie=zle).status_code == 400
    assert _remanenty(baza_ksiegowa) == []

def test_niezgodnosc_z_arkuszem_odmawia_i_odsyla_formularz(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    zle = [("Mąka", "10", "kg", "2,50", "26,00")]
    odp = klient.post("/remanenty/podglad", data={**_pola(zle), "csrf": csrf})
    assert odp.status_code == 400
    assert "ilość × cena daje 25,00 zł" in odp.text and "26,00 zł" in odp.text
    assert 'value="Mąka"' in odp.text  # wpisane dane wracają do formularza
    assert _zapisz(klient, csrf, zle).status_code == 400
    assert _remanenty(baza_ksiegowa) == []

def test_brak_pozycji_bez_deklaracji_pustego_spisu_odmawia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    puste = [("", "", "", "", "")] * 3
    odp = klient.post("/remanenty/podglad", data={**_pola(puste), "csrf": csrf})
    assert odp.status_code == 400 and "co najmniej jedną pozycję" in odp.text
    assert _zapisz(klient, csrf, puste).status_code == 400
    assert _remanenty(baza_ksiegowa) == []

def test_jawnie_pusty_spis_zapisuje_remanent_zerowy_bez_pozycji(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    puste = [("", "", "", "", "")] * 2
    podglad = klient.post("/remanenty/podglad", data={**_pola(puste, spis_pusty="tak"), "csrf": csrf})
    assert podglad.status_code == 200 and "NIC NIE BYŁO DO WYMIENIENIA" in podglad.text
    assert _zapisz(klient, csrf, puste, spis_pusty="tak").status_code == 200
    assert [(t, Decimal(str(w))) for t, _, w in _remanenty(baza_ksiegowa)] == [("poczatkowy", Decimal("0"))]
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM pozycja_remanentu") == 0
    # Sprzeczność: spis pusty i wpisane pozycje naraz.
    assert klient.post("/remanenty/podglad", data={**_pola(SPIS, spis_pusty="tak"), "csrf": csrf}).status_code == 400

@pokrywa_mutacje("zapisz_remanent_koncowy")
def test_zapis_remanentu_koncowego_z_data_ustalona_przez_program(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    assert _zapisz(klient, csrf, SPIS, token=TOKEN + "p").status_code == 200  # początkowy: warunek końcowego
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = _zapisz(klient, csrf, SPIS[:1], rodzaj="koncowy", data_spisu="1999-05-05")  # data z formularza ignorowana
    assert odp.status_code == 200, odp.text
    wiersze = _remanenty(baza_ksiegowa)
    assert [(t, str(w)) for t, _, w in wiersze] == [("poczatkowy", "38.50"), ("koncowy", "25.00")]
    assert baza_ksiegowa.execute("SELECT data FROM remanent WHERE typ = 'koncowy'").fetchone()[0] == f"{ROK}-12-31"
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed

def test_odmowa_remanentu_koncowego_przed_jego_dniem_zostawia_wpisane_wiersze(
    klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch
):
    """Remanent końcowy na 31.12 roku, a dziś 22.12: domena odmawia (409), niczego nie zapisuje, a wiersz wpisany
    w formularzu zostaje w polu zamiast pustego formularza."""
    csrf = zaloguj(klient, zegar)
    assert _zapisz(klient, csrf, SPIS, token=TOKEN + "p").status_code == 200  # początkowy: warunek końcowego
    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date(ROK, 12, 22))
    przed = _remanenty(baza_ksiegowa)

    odp = _zapisz(klient, csrf, [("Pszenica graham", "3", "kg", "1,5", "")], rodzaj="koncowy", token=TOKEN + "k")

    assert odp.status_code == 409
    assert f"Spis na dzień {ROK}-12-31 jeszcze nie nadszedł" in odp.text
    assert _remanenty(baza_ksiegowa) == przed
    assert "Pszenica graham" in odp.text


def test_zle_dane_formularza_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    assert _zapisz(klient, csrf, SPIS, rodzaj="okresowy").status_code == 400
    assert _zapisz(klient, csrf, SPIS, data_spisu="wczoraj").status_code == 400
    assert _zapisz(klient, csrf, SPIS, rok="abc").status_code == 400
    nierowne = {**_pola(SPIS), "csrf": csrf, "token_operacji": TOKEN, "potwierdzenie": f"ZAPISZ REMANENT POCZATKOWY {ROK}"}
    nierowne["cena"] = nierowne["cena"][:1]
    assert klient.post("/remanenty/zapisz", data=nierowne).status_code == 400
    za_duzo = [("T", "1", "szt.", "1", "")] * 51
    assert klient.post("/remanenty/podglad", data={**_pola(za_duzo), "csrf": csrf}).status_code == 400
    assert _remanenty(baza_ksiegowa) == []

@pokrywa_mutacje("eksportuj_remanenty")
def test_eksport_to_ten_sam_plik_co_cli(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    brak = klient.post("/remanenty/eksport", data={"csrf": csrf, "token_operacji": TOKEN})
    assert brak.status_code == 404  # nic do wyeksportowania
    assert _zapisz(klient, csrf, SPIS, token=TOKEN + "p").status_code == 200
    odp = klient.post("/remanenty/eksport", data={"csrf": csrf, "token_operacji": TOKEN + "e"})
    assert odp.status_code == 200
    assert odp.headers["content-disposition"].startswith("attachment;")
    plik = ustawienia.cfg.sciezka("eksport") / "remanenty.csv"
    assert odp.content == plik.read_bytes()  # bajt w bajt jak plik w dane/eksport
    cli = uslugi_kpir.eksportuj_remanenty(ustawienia.cfg, baza_ksiegowa)  # funkcja, którą woła CLI
    assert cli == plik and odp.content == cli.read_bytes()
    assert b"\r\n" not in odp.content or plik.read_bytes().count(b"\r\n") == odp.content.count(b"\r\n")

@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_tor_spolki_nie_ma_remanentow(klient, konto, zegar, ustawienia, forma_prawna):
    csrf = zaloguj(klient, zegar)
    assert klient.get(f"/remanenty?rok={ROK}").status_code == 404
    assert klient.post("/remanenty/eksport", data={"csrf": csrf, "token_operacji": TOKEN}).status_code == 404

def test_wypelniony_wiersz_bez_nazwy_odmawia_z_numerem():
    """Wiersz 2: 10 szt. po 500,00 zł, czyli 5000,00 zł, bez nazwy. Przed poprawką wiersz był
    cicho pomijany i spis wychodził na 25,00 zł zamiast 5025,00 zł."""
    wiersze = [("Mąka", "10", "kg", "2,50", ""), ("", "10", "", "500,00", "")]
    with pytest.raises(NieprawidloweDaneError) as blad:
        zbierz_spis(wiersze, spis_pusty=False)
    assert blad.value.kod == "remanent.pozycja_bez_nazwy"
    assert "Wiersz 2" in str(blad.value)

def test_wypelniony_wiersz_bez_nazwy_przy_spisie_pustym_odmawia():
    with pytest.raises(NieprawidloweDaneError) as blad:
        zbierz_spis([("", "10", "", "500,00", "")], spis_pusty=True)
    assert blad.value.kod == "remanent.brak_pozycji_spisu"

def test_wiersz_bez_nazwy_z_samym_arkuszem_odmawia():
    """Sam wpis w „Wartość z arkusza” (26,00 zł) bez nazwy i bez ilości to też wypełniony wiersz."""
    wiersze = [("Mąka", "10", "kg", "2,50", ""), ("", "", "", "", "26,00")]
    with pytest.raises(NieprawidloweDaneError) as blad:
        zbierz_spis(wiersze, spis_pusty=False)
    assert blad.value.kod == "remanent.pozycja_bez_nazwy"

def test_podglad_odmawia_wypelnionego_wiersza_bez_nazwy(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    zle = [("Mąka", "10", "kg", "2,50", ""), ("", "10", "", "500,00", "")]
    odp = klient.post("/remanenty/podglad", data={**_pola(zle), "csrf": csrf})
    assert odp.status_code == 400
    assert "Wiersz 2" in odp.text
    assert _zapisz(klient, csrf, zle).status_code == 400
    assert _remanenty(baza_ksiegowa) == []

def test_strona_mowi_gdzie_wpisac_spis_ponad_limit_wierszy(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Strona przyjmuje do 50 pozycji spisu (większy spis to odmowa 400, patrz wyżej). Właściciel z 80 towarami
    musi wiedzieć, że reszta idzie przez okno, które limitu nie ma (`gui/screens/remanenty.py`). Bez tego zdania
    strona milczy, a zapisany remanent zaniża dochód."""
    zaloguj(klient, zegar)
    odp = klient.get(f"/remanenty?rok={ROK}")
    assert odp.status_code == 200
    assert "Strona przyjmuje do 50 pozycji spisu" in odp.text
    assert "Okno nie ma limitu pozycji." in odp.text


def test_po_odmowie_podgladu_wraca_wpisana_data_spisu_poczatkowego(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Spis na 15.05: 10 × 2,50 zł = 25,00 zł, arkusz 26,00 zł, wiec odmowa. Data 15.05 wraca do formularza,
    a nie 1 stycznia, inaczej poprawiony wiersz zapisze remanent z 1 stycznia."""
    csrf = zaloguj(klient, zegar)
    zle = [("Mąka", "10", "kg", "2,50", "26,00")]
    odp = klient.post("/remanenty/podglad", data={**_pola(zle, data_spisu=f"{ROK}-05-15"), "csrf": csrf})
    assert odp.status_code == 400
    assert "ilość × cena daje 25,00 zł" in odp.text
    assert f'id="data-spisu-poczatkowy" name="data_spisu" value="{ROK}-05-15"' in odp.text
    assert f'id="data-spisu-poczatkowy" name="data_spisu" value="{ROK}-01-01"' not in odp.text


def test_po_odmowie_podgladu_zostaje_zaznaczenie_spisu_pustego(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Zaznaczony spis pusty przy wpisanych pozycjach to odmowa; zaznaczenie wraca do formularza."""
    csrf = zaloguj(klient, zegar)
    zle = [("Mąka", "10", "kg", "2,50", "")]
    odp = klient.post("/remanenty/podglad", data={**_pola(zle, spis_pusty="tak"), "csrf": csrf})
    assert odp.status_code == 400
    assert 'name="spis_pusty" value="tak" checked' in odp.text


def test_formularze_spisu_maja_50_wierszy_bez_odsylacza_przeladowujacego(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Każdy renderowany formularz spisu ma od razu 50 wierszy (n formularzy × 50 bloków „Pozycja”). Formularz
    końcowy bywa zablokowany, więc liczymy te, które są na stronie. Bez odsyłacza, który przeładowywał stronę
    i gubił wpisane pozycje."""
    zaloguj(klient, zegar)
    odp = klient.get(f"/remanenty?rok={ROK}")
    assert odp.status_code == 200
    formularze = odp.text.count('class="spis-remanentu"')
    assert formularze >= 1
    assert odp.text.count("<legend>Pozycja ") == 50 * formularze
    assert "wiersze=50" not in odp.text


def test_wpis_krs_mowi_o_korekcie_zamiast_usuniecia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    odp = klient.get(f"/remanenty?rok={ROK}")
    assert odp.status_code == 200
    assert 'class="przeksztalcenie-data nieodwracalne"' in odp.text
    assert "Wpisu daty do KRS nie da się usunąć." in odp.text
    assert '<button type="submit" class="nieodwracalny">Zapisz wpis przekształcenia</button>' in odp.text


def _csrf_formularza(klient, klasa: str) -> str:
    """Pole `csrf` z formularza na stronie remanentów. Przeglądarka wysyła to, co jest w HTML formularza,
    a nie token z sesji, więc test czyta pole z tego formularza."""
    strona = klient.get(f"/remanenty?rok={ROK}")
    assert strona.status_code == 200, strona.text
    formularz = re.search(rf'<form [^>]*class="{klasa}">(.*?)</form>', strona.text, re.S)
    assert formularz, f"brak formularza {klasa} na stronie remanentów"
    pole = re.search(r'<input type="hidden" name="csrf" value="([^"]+)"', formularz.group(1))
    assert pole, f"formularz {klasa} nie ma pola csrf"
    return pole.group(1)


@pokrywa_mutacje("zapisz_remanent_miesieczny", "wycofaj_remanent_miesieczny")
def test_wycofanie_miesiecznego_wymaga_frazy_z_tym_miesiacem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Remanent czerwca zapisany stroną znika dopiero po frazie `WYCOFAJ REMANENT 2026-06`. Fraza z innym
    miesiącem to 400 i wiersz zostaje."""
    csrf = zaloguj(klient, zegar)
    assert _zapisz(klient, csrf, SPIS, token=TOKEN + "p").status_code == 200  # początkowy: warunek miesięcznego
    zapis = klient.post(
        "/remanenty/miesieczny",
        data={"rok": str(ROK), "miesiac": "2026-06", "wartosc": "50000",
              "potwierdzenie": "ZAPISZ REMANENT MIESIECZNY",
              "csrf": _csrf_formularza(klient, "remanent-miesieczny")},
    )
    assert zapis.status_code == 200, zapis.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM remanent_miesieczny") == 1

    zle = klient.post(
        "/remanenty/miesieczny/wycofanie",
        data={"rok": str(ROK), "miesiac": "2026-06", "potwierdzenie": "WYCOFAJ REMANENT 2026-07",
              "csrf": _csrf_formularza(klient, "remanent-miesieczny-wycofanie")},
    )
    assert zle.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM remanent_miesieczny") == 1

    dobre = klient.post(
        "/remanenty/miesieczny/wycofanie",
        data={"rok": str(ROK), "miesiac": "2026-06", "potwierdzenie": "WYCOFAJ REMANENT 2026-06",
              "csrf": _csrf_formularza(klient, "remanent-miesieczny-wycofanie")},
    )
    assert dobre.status_code == 200, dobre.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM remanent_miesieczny") == 0


def test_wiersz_bez_nazwy_z_cena_odmawia_zamiast_znikac_z_remanentu():
    """C102#4: pozycja bez nazwy, ale z ilością i ceną, nie znika po cichu. Ręcznie: 10 kg × 2,50 zł = 25,00 zł;
    wiersz 2 szt. × 5000,00 zł bez nazwy to 10000,00 zł, których remanent nie może zgubić. Wiersz całkowicie pusty
    (jednostka „szt.” z góry nic nie znaczy) nadal jest pomijany, więc spis zostaje na 25,00 zł."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        zbierz_spis([("Mąka", "10", "kg", "2,50", ""), ("", "2", "szt.", "5000,00", "")], spis_pusty=False)
    assert blad.value.kod == "remanent.pozycja_bez_nazwy"

    spis = zbierz_spis([("Mąka", "10", "kg", "2,50", ""), ("", "", "szt.", "", "")], spis_pusty=False)
    assert spis.wartosc == parsuj_kwote("25,00")


def test_spis_pusty_odmawia_wiersza_z_sama_cena():
    """C102#3 na poziomie wspólnej funkcji: zaznaczone „spis pusty” nie zjada wiersza z ceną bez nazwy.
    Ręcznie: 5000,00 zł zapisane jako zero byłoby błędne o tę kwotę."""
    with pytest.raises(NieprawidloweDaneError) as blad:
        zbierz_spis([("", "", "szt.", "5000,00", "")], spis_pusty=True)
    assert blad.value.kod == "remanent.brak_pozycji_spisu"


def test_odmowa_daty_spisu_zwalnia_token_i_poprawiona_data_zapisuje_jeden_remanent(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Spis z datą spoza roku odmawia w usłudze, w transakcji, więc nic nie zostaje zapisane i token zostaje zwolniony.
    # Poprawiona data pod tym samym tokenem ma zapisać jeden remanent, a nie oddać zapamiętany stan odmowy.
    csrf = zaloguj(klient, zegar)

    odmowa = _zapisz(klient, csrf, SPIS, data_spisu=f"{ROK - 1}-06-30")

    assert odmowa.status_code == 409, odmowa.text
    assert "nie leży w roku" in odmowa.text
    assert _remanenty(baza_ksiegowa) == []

    poprawiony = _zapisz(klient, csrf, SPIS)

    assert poprawiony.status_code == 200, poprawiony.text
    assert [(typ, rok) for typ, rok, _ in _remanenty(baza_ksiegowa)] == [("poczatkowy", ROK)]
