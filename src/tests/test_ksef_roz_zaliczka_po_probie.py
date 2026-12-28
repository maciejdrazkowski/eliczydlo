"""Faktura ROZ po nieudanej próbie: zaliczka zaksięgowana po próbie blokuje ponowienie przed wysyłką.

Próba ROZ zamknięta jako „nie doszła” zostawia szkic. Potem nabywca dopłaca resztę drugą zaliczką, a obie, bo razem
pokrywają całe zamówienie, zostają zaksięgowane przy wykonaniu (wpisy KPiR). Ponowienie wysłałoby pełne netto zamówienia drugi raz, więc `sprawdz_zaliczki_do_rozliczenia` ma odmówić
PRZED wysyłką. Atrapa KSeF ma jedno żądanie, a w KPiR zostaje tylko wpis z wykonania zaliczki.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import BladProgramuError, KsefError
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, PozycjaFaktury
from eliczydlo.faktury.numeracja import zarezerwuj_numer
from eliczydlo.ksef import rozstrzygnij as ksef_rozstrzygnij
from eliczydlo.uslugi import faktury as uslugi_faktury
from tests.conftest import kontekst_testowy
from tests.test_ksef_tresc_po_probie import (  # noqa: F401  (fixtury pytest)
    _ProcesZabityWTrakcieZadania,
    _biala_lista_bez_sieci,
    _dane,
    _ustaw_zegar,
    wysylki,
)
from tests.test_uslugi_faktury_kpir_odmowy import (  # noqa: F401  (fixtury pytest)
    _zaliczka_na_zamowienie,
    cfg,
    conn,
)


def _roz_dane(conn, zaliczki_ids: tuple[int, ...]) -> Callable[[str], DaneFaktury]:
    """Treść ROZ tak jak buduje ją klient: zamówienie zaliczki (1000,00 zł netto, 23 %, 1230,00 zł brutto)
    i zaliczki do rozliczenia z bazy. Reszta do zapłaty (615,00 zł brutto) wychodzi z sum programu."""
    rozliczane = uslugi_faktury.zaliczki_do_rozliczenia(conn, zaliczki_ids)

    def zbuduj(numer: str) -> DaneFaktury:
        return replace(
            _dane(numer, "1000.00"),
            tryb_vat="vat",
            pozycje=(
                PozycjaFaktury(
                    nazwa="Strona", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("1000.00"), stawka_vat="23"
                ),
            ),
            rozliczone_zaliczki=rozliczane,
        )

    return zbuduj


def test_zaliczka_zaksiegowana_po_probie_roz_blokuje_ponowienie_przed_wysylka(cfg, conn, kontekst, wysylki, monkeypatch):
    _ustaw_zegar(monkeypatch, godzina=10)
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="615.00")

    with pytest.raises(_ProcesZabityWTrakcieZadania):
        faktury_wystaw.wystaw(
            cfg,
            conn,
            _roz_dane(conn, (zal_id,)),
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            seria="ROZ",
            zaliczki_ids=(zal_id,),
        )
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
    )
    roz_id = int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])

    # Już PO próbie ROZ przychodzi druga zaliczka na resztę: 615,00 + 615,00 = 1230,00 zł, czyli całe zamówienie.
    # Wykonanie księguje obie, więc od tej chwili netto zaliczki ze szkicu ROZ jest w KPiR.
    druga_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="615.00")
    uslugi_faktury.zaksieguj_wykonanie_zaliczki(
        cfg, conn, (zal_id, druga_id), data_wykonania=date(2026, 9, 10), kontekst=kontekst
    )
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", (zal_id,)
    ).fetchone()[0] == 1

    with pytest.raises(BladProgramuError) as odmowa:
        uslugi_faktury.ponow_wysylke_zapisanej(cfg, conn, roz_id, kontekst=kontekst_testowy())

    assert "drugi raz" in str(odmowa.value)
    assert len(wysylki) == 1, "odmowa stoi przed wysyłką: atrapa KSeF ma tylko pierwsze, zerwane żądanie"
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (roz_id,)).fetchone()[0] == "robocza"
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?", (roz_id,)
    ).fetchone()[0] == 0


def test_roz_z_zaliczka_po_korekcie_z_otwarta_proba_odmawia_przed_wysylka(cfg, conn, kontekst, wysylki, monkeypatch):
    """Zaliczka 369,00 zł brutto ma korektę KOR_ZAL na 123,00 zł, której wysyłka nie ma wyniku. KSeF mógł ją przyjąć,
    więc ROZ z tą zaliczką odliczyłaby stan, którego program nie zna. Odmowa ma paść przed numerem i przed wysyłką."""
    _ustaw_zegar(monkeypatch, godzina=10)
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="369.00")
    kor = zarezerwuj_numer(conn, 2026, "FK", koryguje_fakture_id=zal_id, typ_korekty=2)
    conn.execute("INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')", (kor.id,))
    faktury_przed = conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]

    with pytest.raises(KsefError) as blad:
        faktury_wystaw.wystaw(
            cfg,
            conn,
            _roz_dane(conn, (zal_id,)),
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            seria="ROZ",
            zaliczki_ids=(zal_id,),
        )
    assert blad.value.kod == "ksef.nierozstrzygnieta_wysylka"
    assert kor.numer in str(blad.value)
    assert wysylki == [], "odmowa stoi przed wysyłką: żadne żądanie do KSeF"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == faktury_przed
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'ROZ'").fetchone()[0] == 0


def test_wznowienie_szkicu_roz_bez_korekty_zaliczki_przechodzi(cfg, conn, kontekst, wysylki, monkeypatch):
    """Odmowa z korektą zaliczki nie dotyczy własnego szkicu ROZ: po zamknięciu próby „nie doszła” ten sam szkic
    wysyła się ponownie i wyniku nie blokuje."""
    _ustaw_zegar(monkeypatch, godzina=10)
    zal_id = _zaliczka_na_zamowienie(conn, cfg, kontekst, nazwa="Strona", kwota="369.00")
    with pytest.raises(_ProcesZabityWTrakcieZadania):
        faktury_wystaw.wystaw(
            cfg,
            conn,
            _roz_dane(conn, (zal_id,)),
            rok=2026,
            nabywca_nip="1111111111",
            tryb="online",
            srodowisko="test",
            seria="ROZ",
            zaliczki_ids=(zal_id,),
        )
    proba_id = conn.execute("SELECT id FROM proba_wysylki_ksef ORDER BY id DESC LIMIT 1").fetchone()[0]
    ksef_rozstrzygnij.rozstrzygnij_recznie(
        conn, proba_id, doszla=False, uzasadnienie="sprawdzono w aplikacji KSeF", potwierdzono=True
    )
    roz_id = int(conn.execute("SELECT faktura_id FROM proba_wysylki_ksef WHERE id = ?", (proba_id,)).fetchone()[0])

    faktury_wystaw.wystaw(
        cfg,
        conn,
        _roz_dane(conn, (zal_id,)),
        rok=2026,
        nabywca_nip="1111111111",
        tryb="online",
        srodowisko="test",
        seria="ROZ",
        zaliczki_ids=(zal_id,),
    )

    assert len(wysylki) == 2, "szkic ROZ z tą samą treścią wysyła się drugi raz"
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy WHERE seria = 'ROZ'").fetchone()[0] == 1
    assert conn.execute("SELECT status FROM faktura_sprzedazy WHERE id = ?", (roz_id,)).fetchone()[0] != "robocza"
