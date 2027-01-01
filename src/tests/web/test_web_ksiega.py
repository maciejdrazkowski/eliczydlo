"""Ekran `ksiega` (KPiR): widok równa się wynikowi `polecenia.pobierz_wiersze_ksiegi`,
eksport księgi zostawia plik w `dane/eksport/` i oddaje te same bajty, podmiot
na księgach handlowych nie ma ekranu.

Wartości oczekiwane budujemy Z WYNIKU ADAPTERA (tymi samymi funkcjami
formatującymi co strona), nie z liczb wpisanych w teście.
"""

from __future__ import annotations

import csv
import logging

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.web.formaty import kwota
from tests.stare_fikstury import kontekst_testowy
from tests.web import dane_testowe
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.narzedzia_html import tabele, tekst_widoczny

TOKEN = "token-eksportu-0123456789abcdef"


def _adapter(ustawienia, baza_ksiegowa, rok=2026):
    return polecenia.pobierz_wiersze_ksiegi(ustawienia.cfg, baza_ksiegowa, rok, kontekst=kontekst_testowy())


def test_ksiega_pokazuje_to_samo_co_adapter(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    wiersze = _adapter(ustawienia, baza_ksiegowa)
    assert len(wiersze) == 3

    odp = klient.get("/ksiega?rok=2026")

    assert odp.status_code == 200
    (tabela,) = tabele(odp.text)
    oczekiwane = [
        [
            str(w.lp),
            w.data_zdarzenia,
            w.kol8_opis,
            kwota(w.kol11_razem_przychod),
            kwota(w.kol16_razem_wydatki),
            kwota(w.przychod_narastajaco),
            kwota(w.koszty_narastajaco),
        ]
        for w in wiersze
    ]
    # Każdy wpis ma też wiersz szczegółów (jedna komórka na całą szerokość) — porównujemy wiersze danych.
    assert [wiersz[:7] for wiersz in tabela[1:] if len(wiersz) > 1] == oczekiwane
    ostatni = wiersze[-1]
    tekst = tekst_widoczny(odp.text)
    assert f"Zapisów w roku {len(wiersze)}" in tekst
    assert f"Przychód narastająco {kwota(ostatni.przychod_narastajaco)}" in tekst
    assert f"Koszty narastająco {kwota(ostatni.koszty_narastajaco)}" in tekst
    # Panel szczegółów: wszystkie kolumny wzoru księgi dla każdego wiersza.
    for etykieta in ("Kraj/NIP kontrahenta", "Wartość sprzedanych towarów", "Koszty B+R", "Przychód narastająco"):
        assert tekst.count(etykieta) >= len(wiersze)


def test_ksiega_filtr_miesiaca(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    wiersze = [w for w in _adapter(ustawienia, baza_ksiegowa) if w.miesiac == "2026-09"]
    (tabela,) = tabele(klient.get("/ksiega?rok=2026&miesiac=2026-09").text)
    assert [w[0] for w in tabela[1:] if w[0].isdigit()] == [str(w.lp) for w in wiersze]
    # Stopka tabeli: przychód i koszty miesiąca z gotowego stanu księgi (bez liczenia w szablonie).
    stopka = next(w for w in tabela[1:] if w[0].startswith("Razem"))
    assert "wrzesień 2026" in stopka[0]
    # Kwoty stopki z zasiewu: we wrześniu jedna faktura 500,50 zł netto i żadnego kosztu. Komórki: etykieta, przychód, koszty.
    assert stopka[1] == "500,50 zł"
    assert stopka[2] == "0,00 zł"
    assert klient.get("/ksiega?miesiac=wrzesien").status_code == 400
    assert klient.get("/ksiega?rok=abc").status_code == 400


def test_ksiega_blad_sumy_miesiaca_zdejmuje_tylko_stopke_i_idzie_do_logu(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch, caplog
):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    wiersze = [w for w in _adapter(ustawienia, baza_ksiegowa) if w.miesiac == "2026-09"]

    def zepsuj(*args, **kwargs):
        raise KeyError("brak-miesiaca-w-stanie")

    monkeypatch.setattr(polecenia, "pobierz_stan_ksiegi", zepsuj)
    with caplog.at_level(logging.ERROR):
        odp = klient.get("/ksiega?rok=2026&miesiac=2026-09")

    assert odp.status_code == 200
    (tabela,) = tabele(odp.text)
    assert [w[0] for w in tabela[1:] if w[0].isdigit()] == [str(w.lp) for w in wiersze]  # wpisy zostały
    assert not any(w[0].startswith("Razem") for w in tabela[1:])  # stopki nie ma
    zapis = next(r for r in caplog.records if r.levelno == logging.ERROR)
    assert zapis.exc_info is not None and zapis.exc_info[0] is KeyError


def test_ksiega_pusty_rok_mowi_o_braku_wpisow_a_nie_o_zerach(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    assert _adapter(ustawienia, baza_ksiegowa, 2025) == ()
    odp = klient.get("/ksiega?rok=2025")
    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert "Brak wpisów w KPiR za rok 2025." in tekst
    assert not tabele(odp.text)


def test_ksiega_jest_w_menu_toru_kpir(klient, csrf_sesji):
    menu = tekst_widoczny(klient.get("/").text)
    assert "KPiR" in menu and "Historia" in menu and "Skrzynka pracy" in menu


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ksiega_dla_spolki_to_404_i_nie_ma_jej_w_menu(klient, csrf_sesji, forma_prawna):
    assert klient.get("/ksiega").status_code == 404
    assert klient.post("/ksiega/eksport", data={"csrf": csrf_sesji, "token_operacji": TOKEN}).status_code == 404
    pulpit = klient.get("/")
    assert pulpit.status_code == 200
    assert "KPiR" not in tekst_widoczny(pulpit.text)


@pokrywa_mutacje("eksportuj_ksiege")
def test_eksport_ksiegi_zapisuje_plik_i_oddaje_te_same_bajty(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    wiersze = _adapter(ustawienia, baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("eksport") / "kpir-2026.csv"
    plik.unlink(missing_ok=True)  # zasiew też eksportuje; skutek ma pochodzić z POST-a

    odp = klient.post("/ksiega/eksport", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"})

    assert odp.status_code == 200
    assert plik.is_file()
    assert odp.content == plik.read_bytes()
    assert odp.headers["content-disposition"].startswith("attachment;") and "kpir-2026.csv" in odp.headers["content-disposition"]
    assert odp.headers["content-type"].startswith("text/csv")
    with plik.open(encoding="utf-8", newline="") as f:
        zapisane = list(csv.reader(f, delimiter=","))
    assert len(zapisane) == len(wiersze) + 1  # nagłówek + wiersze księgi


def test_eksport_ksiegi_powtorzony_token_nie_wykonuje_eksportu_drugi_raz(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """: ten sam token = jeden eksport. Plik skasowany po pierwszym
    POST-cie nie powstaje ponownie, a nowy token odtwarza go."""
    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    plik = ustawienia.cfg.sciezka("eksport") / "kpir-2026.csv"
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"}
    assert klient.post("/ksiega/eksport", data=dane).status_code == 200
    plik.unlink()
    drugi = klient.post("/ksiega/eksport", data=dane)
    assert drugi.status_code == 404 and not plik.exists()
    nowy = klient.post("/ksiega/eksport", data={**dane, "token_operacji": TOKEN + "x"})
    assert nowy.status_code == 200 and plik.is_file()


def test_eksport_ksiegi_zly_rok_i_zly_token(klient, csrf_sesji):
    assert klient.post("/ksiega/eksport", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "20x6"}).status_code == 400
    assert klient.post("/ksiega/eksport", data={"csrf": csrf_sesji, "token_operacji": "krotki", "rok": "2026"}).status_code == 400
