"""Środowisko KSeF strony (`web/srodowisko_ksef.py`) i zmiana podmiotu
sesji (`konta.magazyn.zmien_podmiot_sesji`): wybór per sesja i podmiot,
start od `srodowisko_domyslne` z configu, odmowa przy braku klucza.

MUTACJA-DOWOD: w `srodowisko_ksef.srodowisko_ksef` zwrot
domyślnego przy braku wyboru zamieniony na stałe "test" → czerwony
`test_domyslne_pochodzi_z_configu`; `_klucz` bez NIP-u (wspólny klucz dla
podmiotów) → czerwony `test_wybor_dotyczy_tylko_jednego_podmiotu`. Po
cofnięciu zielono."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import Any

import pytest
from fastapi import HTTPException

from eliczydlo.konta import magazyn
from eliczydlo.web import srodowisko_ksef
from tests.conftest import NIP_TESTOWY_SPOLKA


def _sesja(web_db: Any, ustawienia: Any, zegar: Any, skrot: str = "s" * 16) -> magazyn.Sesja:
    magazyn.zaloz_konto(web_db, "u", "h", teraz=zegar())
    konto = magazyn.konto_po_loginie(web_db, "u")
    assert konto is not None
    magazyn.zapisz_sesje(
        web_db,
        skrot_tokenu=skrot,
        konto_id=konto.id,
        stan="zalogowana",
        entity_id=ustawienia.cfg.firma_nip,
        csrf="c" * 16,
        teraz=zegar(),
        wygasa=zegar() + timedelta(hours=1),
    )
    wynik = magazyn.sesja_po_skrocie(web_db, skrot)
    assert wynik is not None
    return wynik


def test_domyslne_pochodzi_z_configu(web_db, ustawienia, zegar):
    """R207#2. Config ma 'prod', więc stała 'test' w `srodowisko_ksef` daje wynik inny niż config i test pada.
    Config piaskownicy ma 'test' i to nie wystarcza: stała i config dałyby ten sam napis."""
    sesja = _sesja(web_db, ustawienia, zegar)
    ksef = ustawienia.cfg.dane_surowe["ksef"]
    cfg_prod = dataclasses.replace(
        ustawienia.cfg,
        dane_surowe={**ustawienia.cfg.dane_surowe, "ksef": {**ksef, "srodowisko_domyslne": "prod"}},
    )
    assert cfg_prod.ksef_srodowisko_domyslne == "prod"
    assert srodowisko_ksef.srodowisko_ksef(sesja, cfg_prod) == "prod"


def test_wybor_zapisuje_sie_w_sesji_i_nie_gubi_innych_kluczy(web_db, ustawienia, zegar):
    sesja = _sesja(web_db, ustawienia, zegar)
    magazyn.ustaw_dana_sesji(web_db, sesja.skrot_tokenu, "inny_klucz", "x")
    srodowisko_ksef.ustaw_srodowisko_ksef(ustawienia, sesja, ustawienia.cfg, "prod")
    po = magazyn.sesja_po_skrocie(web_db, sesja.skrot_tokenu)
    assert po is not None
    assert srodowisko_ksef.srodowisko_ksef(po, ustawienia.cfg) == "prod"
    assert po.dane["inny_klucz"] == "x"


def test_wybor_dotyczy_tylko_jednego_podmiotu(web_db, ustawienia, zegar):
    sesja = _sesja(web_db, ustawienia, zegar)
    srodowisko_ksef.ustaw_srodowisko_ksef(ustawienia, sesja, ustawienia.cfg, "prod")
    po = magazyn.sesja_po_skrocie(web_db, sesja.skrot_tokenu)
    assert po is not None
    inny = dataclasses.replace(ustawienia.cfg, dane_surowe={**ustawienia.cfg.dane_surowe, "firma": {"nip": NIP_TESTOWY_SPOLKA}})
    assert inny.firma_nip == NIP_TESTOWY_SPOLKA
    assert srodowisko_ksef.srodowisko_ksef(po, inny) == inny.ksef_srodowisko_domyslne


def test_nieznane_srodowisko_to_400_a_baza_sesji_bez_zmian(web_db, ustawienia, zegar):
    sesja = _sesja(web_db, ustawienia, zegar)
    with pytest.raises(HTTPException) as blad:
        srodowisko_ksef.ustaw_srodowisko_ksef(ustawienia, sesja, ustawienia.cfg, "produkcja")
    assert blad.value.status_code == 400
    po = magazyn.sesja_po_skrocie(web_db, sesja.skrot_tokenu)
    assert po is not None and po.dane == {}


@pytest.mark.parametrize("wartosc", [None, "", "stage"])
def test_brak_albo_zle_srodowisko_domyslne_to_odmowa_503(web_db, ustawienia, zegar, wartosc):
    sesja = _sesja(web_db, ustawienia, zegar)
    ksef = {k: v for k, v in ustawienia.cfg.dane_surowe["ksef"].items() if k != "srodowisko_domyslne"}
    if wartosc is not None:
        ksef["srodowisko_domyslne"] = wartosc
    cfg = dataclasses.replace(ustawienia.cfg, dane_surowe={**ustawienia.cfg.dane_surowe, "ksef": ksef})
    with pytest.raises(HTTPException) as blad:
        srodowisko_ksef.srodowisko_ksef(sesja, cfg)
    assert blad.value.status_code == 503


def test_zepsute_zapisane_srodowisko_to_503(web_db, ustawienia, zegar):
    sesja = _sesja(web_db, ustawienia, zegar)
    magazyn.ustaw_dana_sesji(web_db, sesja.skrot_tokenu, f"ksef_srodowisko_{ustawienia.cfg.firma_nip}", "stage")
    po = magazyn.sesja_po_skrocie(web_db, sesja.skrot_tokenu)
    assert po is not None
    with pytest.raises(HTTPException) as blad:
        srodowisko_ksef.srodowisko_ksef(po, ustawienia.cfg)
    assert blad.value.status_code == 503


def test_zly_klucz_danych_sesji_odrzucony(web_db, ustawienia, zegar):
    sesja = _sesja(web_db, ustawienia, zegar)
    for klucz in ("", "a.b", 'a"b', "zażółć", "a" * 81):
        with pytest.raises(ValueError):
            magazyn.ustaw_dana_sesji(web_db, sesja.skrot_tokenu, klucz, "x")


def test_zmien_podmiot_sesji_zmienia_tylko_ta_sesje(web_db, ustawienia, zegar):
    a = _sesja(web_db, ustawienia, zegar, "a" * 16)
    magazyn.zapisz_sesje(
        web_db, skrot_tokenu="b" * 16, konto_id=a.konto_id, stan="zalogowana", entity_id="1111111111",
        csrf="c" * 16, teraz=zegar(), wygasa=a.wygasa,
    )
    assert magazyn.zmien_podmiot_sesji(web_db, "a" * 16, NIP_TESTOWY_SPOLKA, "d" * 16) is True
    po_a = magazyn.sesja_po_skrocie(web_db, "a" * 16)
    po_b = magazyn.sesja_po_skrocie(web_db, "b" * 16)
    assert po_a is not None and po_a.entity_id == NIP_TESTOWY_SPOLKA and po_a.csrf == "d" * 16
    assert po_b is not None and po_b.entity_id == "1111111111" and po_b.csrf == "c" * 16
    assert magazyn.zmien_podmiot_sesji(web_db, "n" * 16, NIP_TESTOWY_SPOLKA, "d" * 16) is False


def test_zmien_podmiot_odmawia_sesji_niezalogowanej(web_db, ustawienia, zegar):
    magazyn.zaloz_konto(web_db, "u", "h", teraz=zegar())
    konto = magazyn.konto_po_loginie(web_db, "u")
    assert konto is not None
    magazyn.zapisz_sesje(
        web_db, skrot_tokenu="d" * 16, konto_id=konto.id, stan="drugi_skladnik", entity_id="1",
        csrf="c" * 16, teraz=zegar(), wygasa=zegar(),
    )
    assert magazyn.zmien_podmiot_sesji(web_db, "d" * 16, NIP_TESTOWY_SPOLKA, "e" * 16) is False


def test_ustawienia_mowia_ze_bramke_jpk_ustawia_tylko_sekcja_jpk(klient, konto, csrf_sesji, ustawienia):
    """Opis przełącznika środowiska KSeF mówi, że JPK idzie na bramkę z sekcji [jpk] w config.toml, a przełącznik jej nie
    zmienia. Stary tekst wymieniał JPK wśród operacji, które biorą środowisko z przełącznika, więc asercja o „wysyłka faktur i JPK”
    przed poprawką pada."""
    strona = klient.get("/ustawienia")
    assert strona.status_code == 200, strona.text[:300]
    assert "[jpk]" in strona.text
    assert "ten przełącznik jej nie zmienia" in strona.text
    assert "wysyłka faktur i JPK" not in strona.text
