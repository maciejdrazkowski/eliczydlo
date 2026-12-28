"""Strona faktury sprzedaży w walucie bez kursu KPiR (usługa okresowa wystawiona przed końcem okresu):
przycisk w szczegółach i trasa `POST /faktury-sprzedaz/{id}/kurs`. Kurs z NBP idzie przez kolejkę
`faktura_sprzedazy_kurs_uzupelnij`, bo strona nie ma sieci. Dowód to zadanie w kolejce, a zapis kursu
robi worker tą samą funkcją co `kurs uzupelnij --sprzedaz`."""

from __future__ import annotations

import json
import re

from tests.web.dane_faktur import TOKEN, liczba, wiersz
from tests.web.mapa_pokrycia import pokrywa_mutacje


def _abonament(baza, *, waluta: str = "EUR") -> int:
    baza.execute(
        "INSERT INTO faktura_sprzedazy (numer, seria, rok, nr_w_roku, data_wystawienia, data_sprzedazy, "
        "status, nabywca_nazwa, netto, vat, brutto, netto_przychodu, waluta, usluga_okresowa, potwierdzono_9a) "
        "VALUES ('FV/2026/9', 'FV', 2026, 9, '2026-08-25', '2026-12-31', 'wyslana', 'Muster GmbH', "
        "'1000.00', '0.00', '1000.00', '1000.00', ?, 1, 0)",
        (waluta,),
    )
    baza.commit()
    return int(baza.execute("SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/9'").fetchone()[0])


@pokrywa_mutacje("uzupelnij_kurs_sprzedazy")
def test_kurs_sprzedazy_zleca_zadanie_w_kolejce(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    fid = _abonament(baza_ksiegowa)
    assert re.search(rf'action="/faktury-sprzedaz/{fid}/kurs[?"]', klient.get(f"/faktury-sprzedaz/{fid}?rok=2026").text)

    odp = klient.post(f"/faktury-sprzedaz/{fid}/kurs", data={"csrf": csrf_sesji, "token_operacji": TOKEN})

    assert odp.status_code == 200, odp.text
    rodzaj, parametry = wiersz(ustawienia, "SELECT rodzaj, parametry FROM kolejka_zadan")
    assert rodzaj == "faktura_sprzedazy_kurs_uzupelnij"
    assert json.loads(parametry) == {"faktura_id": fid, "z_nbp": True}
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 1


def test_faktura_w_zlotych_nie_ma_przycisku_kursu(klient, csrf_sesji, baza_ksiegowa):
    fid = _abonament(baza_ksiegowa, waluta="PLN")
    tekst = klient.get(f"/faktury-sprzedaz/{fid}?rok=2026").text
    # `[?"]` łapie adres bez zapytania i z `?okres=`, bo formularz kursu teraz je niesie.
    assert not re.search(rf'action="/faktury-sprzedaz/{fid}/kurs[?"]', tekst)
