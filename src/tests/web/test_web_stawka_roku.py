"""Strona: stawka amortyzacyjna składnika na rok (art. 22i ust. 9 PIT, art. 16i ust. 9 CIT).

Formularz woła `polecenia.zmien_stawke_roku`, tę samą funkcję co wiersz poleceń i okno.
Dowody: po POST wiersz w `srodek_stawka_roku` z ustaloną stawką i przypadkiem; złe dane to
400 bez zapisu; token operacji jest jednorazowy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.core.kwoty import parsuj_kwote, parsuj_procent
from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from tests.web.dane_ekranow import ROK, liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "token-stawki-na-rok-0123456789"


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")


def _przyjmij_maszyne(ustawienia, conn) -> int:
    return polecenia.przyjmij_srodek_trwaly(
        ustawienia.cfg,
        conn,
        kontekst=_kontekst(ustawienia),
        nazwa="Maszyna",
        kst="803",
        data_przyjecia=date(ROK, 1, 10),
        wartosc_poczatkowa=parsuj_kwote("100000,00"),
        stawka_amortyzacji_roczna=parsuj_procent("14"),
    )


def _dane(csrf, token=TOKEN, **reszta):
    return {"csrf": csrf, "token_operacji": token, **reszta}


@pokrywa_mutacje("zmien_stawke_roku")
def test_stawka_na_rok_zapisuje_wiersz_i_odmawia_zlych_danych(klient, konto, zegar, ustawienia, baza_ksiegowa):
    srodek = _przyjmij_maszyne(ustawienia, baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    rok = str(ROK + 1)

    zle = [
        ("rok", _dane(csrf, token=TOKEN + "1", id=str(srodek), rok="27", stawka="20", podstawa="szybki_postep")),
        ("stawka", _dane(csrf, token=TOKEN + "2", id=str(srodek), rok=rok, stawka="abc", podstawa="szybki_postep")),
        ("składnik", _dane(csrf, token=TOKEN + "3", id="", rok=rok, stawka="20", podstawa="szybki_postep")),
    ]
    for nazwa, dane in zle:
        odp = klient.post("/srodki-trwale/stawka-roku", data=dane)
        assert odp.status_code == 400, (nazwa, odp.text[:200])
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_stawka_roku") == 0

    dobre = _dane(csrf, id=str(srodek), rok=rok, stawka="20", podstawa="szybki_postep")
    odp = klient.post("/srodki-trwale/stawka-roku", data=dobre)
    assert odp.status_code == 200, odp.text
    assert "zapisana" in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT rok, stawka, podstawa FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?", (srodek,)
    ).fetchone()
    assert wiersz[0] == ROK + 1 and wiersz[2] == "szybki_postep"
    assert Decimal(wiersz[1]) == Decimal("0.20")

    # Ten sam token drugi raz: operacja nie idzie drugi raz.
    assert "nie została wykonana drugi raz" in klient.post("/srodki-trwale/stawka-roku", data=dobre).text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM srodek_stawka_roku") == 1
