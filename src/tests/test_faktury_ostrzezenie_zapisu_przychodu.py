"""Ostrzeżenie o zapisie przychodu po terminie z KPiR (§ 11 ust. 2 rozporządzenia o KPiR), które
liczy `uslugi.faktury` przy wystawieniu, a CLI, okno i strona pokazują z tego samego pola.

Termin za 11.2026 to 20.12.2026, niedziela, więc przesuwa się na poniedziałek 21.12.2026."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

from eliczydlo.core import zegar
from eliczydlo.uslugi import faktury as uslugi_faktury
from eliczydlo.web import podsumowania_zadan


def _dane(data: str):
    return SimpleNamespace(
        data_sprzedazy=date.fromisoformat(data),
        data_wystawienia=date.fromisoformat(data),
        usluga_okresowa=False,
    )


def _ustaw_dzien(monkeypatch, dzien: str) -> None:
    monkeypatch.setattr(zegar, "teraz", lambda: datetime.fromisoformat(dzien + "T12:00:00").replace(tzinfo=UTC))


def test_w_dniu_terminu_brak_ostrzezenia(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-21")
    assert uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=7) is None


def test_po_terminie_ostrzezenie_z_przesunietym_terminem(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-22")
    tekst = uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=7)
    assert tekst is not None
    assert "za 2026-11 zapisano po terminie: do 21.12.2026" in tekst


def test_bez_wpisu_kpir_nie_ma_czego_pilnowac(monkeypatch):
    _ustaw_dzien(monkeypatch, "2026-12-22")
    assert uslugi_faktury._ostrzezenie_zapisu_przychodu(_dane("2026-11-05"), kpir_wpis_id=None) is None


def test_web_wypisuje_ostrzezenie_z_wyniku_wystawienia():
    wynik = {
        "wystawienie": {"numer": "FV/1/2026", "status": "wysłana", "nr_ksef": None},
        "kpir_wpis_id": 7,
        "ostrzezenie_zapisu": "Przychód za 2026-11 zapisano po terminie: do 21.12.2026.",
    }
    linie = podsumowania_zadan._faktura_wystaw(wynik)
    assert "OSTRZEŻENIE (termin zapisu KPiR): Przychód za 2026-11 zapisano po terminie: do 21.12.2026." in linie


def test_web_online_wyslana_bez_numeru_ksef_nie_mowi_o_trybie_offline():
    """Online w statusie wyslana czeka na numer z sesji KSeF. Przed poprawką strona pisała „tryb offline”
    i zachęcała do ponownego wysłania faktury."""
    wynik = {
        "wystawienie": {"numer": "FV/2026/2", "status": "wyslana", "tryb_wystawienia": "online", "nr_ksef": None}
    }
    assert podsumowania_zadan._faktura_wystaw(wynik)[0] == (
        "Faktura FV/2026/2: status wyslana, numer KSeF: (brak — wysłana, numeru jeszcze brak, nie wysyłaj ponownie)."
    )


def test_web_offline_bez_numeru_ksef_zostaje_trybem_offline():
    wynik = {
        "wystawienie": {"numer": "FV/2026/3", "status": "offline", "tryb_wystawienia": "offline", "nr_ksef": None}
    }
    assert podsumowania_zadan._faktura_wystaw(wynik)[0] == (
        "Faktura FV/2026/3: status offline, numer KSeF: (brak — tryb offline)."
    )


def test_web_rozstrzygniecie_doszlej_bez_wpisu_kpir_mowi_co_dokonczyc():
    wynik = {
        "rozstrzygniecie": {"wynik": "doszla", "numer": "FV/2026/4", "nr_ksef": "KSEF-4", "powod": "w sesji"},
        "kpir": {"brak_wpisu_kpir": True},
    }
    assert podsumowania_zadan.podsumuj("ksef_rozstrzygnij_probe", {"wynik": wynik}) == [
        "Faktura FV/2026/4 JEST w KSeF — numer KSEF-4. w sesji",
        "Próba zamknięta, faktura oznaczona jako przyjęta.",
        podsumowania_zadan._DOKONCZ_KSIEGOWANIE,
    ]


def test_web_rozstrzygniecie_doszlej_z_wpisem_kpir_bez_uwagi():
    wynik = {
        "rozstrzygniecie": {"wynik": "doszla", "numer": "FV/2026/4", "nr_ksef": "KSEF-4", "powod": "w sesji"},
        "kpir": {"brak_wpisu_kpir": False, "kpir_wpis_id": 9},
    }
    assert podsumowania_zadan.podsumuj("ksef_rozstrzygnij_probe", {"wynik": wynik}) == [
        "Faktura FV/2026/4 JEST w KSeF — numer KSEF-4. w sesji",
        "Próba zamknięta, faktura oznaczona jako przyjęta.",
    ]


def test_web_dosylka_pokazuje_brak_wpisu_kpir_i_nieudane_domkniecie():
    wynik = [
        {
            "dosylka": {"faktura_id": 1, "numer": "FV/2026/5", "status": "przyjeta", "nr_ksef": "KSEF-5"},
            "brak_wpisu_kpir": True,
            "blad_domkniecia": None,
        },
        {
            "dosylka": {"faktura_id": 2, "numer": "FV/2026/6", "status": "przyjeta", "nr_ksef": "KSEF-6"},
            "brak_wpisu_kpir": False,
            "blad_domkniecia": "ksef.zapis: zapis kolumny 3",
        },
    ]
    assert podsumowania_zadan.podsumuj("ksef_dosylka", {"wynik": wynik}) == [
        "Faktura FV/2026/5: status przyjeta, numer KSeF: KSEF-5.",
        podsumowania_zadan._DOKONCZ_KSIEGOWANIE,
        "Faktura FV/2026/6: status przyjeta, numer KSeF: KSEF-6.",
        "NIE DOMKNIĘTO księgowania faktury FV/2026/6: ksef.zapis: zapis kolumny 3. "
        "Ponowi się przy następnym biegu dosyłki.",
    ]


def test_web_rozstrzygniecie_doszlej_bez_dekretu_spolki_mowi_co_dokonczyc():
    # Spółka nie prowadzi KPiR, więc ostrzeżenie idzie z `brak_dekretu` (jak w CLI `_wypisz_kolumne3`).
    wynik = {
        "rozstrzygniecie": {"wynik": "doszla", "numer": "FV/2026/4", "nr_ksef": "KSEF-4", "powod": "w sesji"},
        "kpir": {"brak_wpisu_kpir": False, "brak_dekretu": True},
    }
    assert podsumowania_zadan.podsumuj("ksef_rozstrzygnij_probe", {"wynik": wynik}) == [
        "Faktura FV/2026/4 JEST w KSeF — numer KSEF-4. w sesji",
        "Próba zamknięta, faktura oznaczona jako przyjęta.",
        podsumowania_zadan._DOKONCZ_KSIEGOWANIE,
    ]


def test_web_dosylka_spolki_bez_dekretu_mowi_co_dokonczyc():
    wynik = [
        {
            "dosylka": {"faktura_id": 3, "numer": "FV/2026/7", "status": "przyjeta", "nr_ksef": "KSEF-7"},
            "brak_wpisu_kpir": False,
            "brak_dekretu": True,
            "blad_domkniecia": None,
        },
    ]
    assert podsumowania_zadan.podsumuj("ksef_dosylka", {"wynik": wynik}) == [
        "Faktura FV/2026/7: status przyjeta, numer KSeF: KSEF-7.",
        podsumowania_zadan._DOKONCZ_KSIEGOWANIE,
    ]


def test_web_dosylka_nazywa_eksport_i_pdf_osobno_bez_obietnicy_ponowienia():
    """E088. Eksport KPiR po zapisanej kolumnie 3 i odmowa PDF-u to inne stany. Dosyłka nie ponowi ani jednego z nich,
    więc strona nie może obiecywać ponowienia dosyłki, a PDF ma być nazwany jako PDF."""
    wynik = [
        {
            "dosylka": {"faktura_id": 5, "numer": "FV/2026/5", "status": "przyjeta", "nr_ksef": "KSEF-5"},
            "brak_wpisu_kpir": False,
            "brak_dekretu": False,
            "blad_domkniecia": None,
            "blad_eksportu": "kolumna 3 KPiR zapisana, eksport KPiR NIE wykonany.",
            "wizualizacja": {"zapisano": False, "powod_odmowy": "Faktura FV/2026/5 JEST w KSeF, ale PDF nie powstal"},
        },
    ]
    linie = podsumowania_zadan.podsumuj("ksef_dosylka", {"wynik": wynik})
    assert any("NIE DOMKNIĘTO eksportu KPiR faktury FV/2026/5" in linia for linia in linie)
    assert not any("Ponowi się przy następnym biegu" in linia for linia in linie)
    assert any("PDF faktury FV/2026/5 NIE ZOSTAŁ ODŚWIEŻONY" in linia for linia in linie)
