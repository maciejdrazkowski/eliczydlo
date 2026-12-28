"""Opis dokończenia na stronie po odmowie po wysyłce. Odmowa wraca wynikiem bez dekretu i rejestru, więc zdanie o
zapisie nie może zaczynać się od sukcesu."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.uslugi.faktury import FakturaNiezaksiegowana
from eliczydlo.uslugi.ksiegi_dokumenty import WynikDokonczeniaDekretacji
from eliczydlo.web.trasy.faktury_sprzedaz import _opis_dokonczenia


def _faktura_fk() -> FakturaNiezaksiegowana:
    return FakturaNiezaksiegowana(
        faktura_id=1,
        numer="FK/2027/1",
        rok=2027,
        data_wystawienia=None,
        data_sprzedazy=None,
        miesiac=None,
        status="wyslana",
        nr_ksef="1122003017-20270410-1A2B3C400002-12",
        netto=Decimal("-500.00"),
        nabywca_nip="1111111111",
        nabywca_nazwa="Odbiorca testowy",
        nabywca_kod_kraju="PL",
        potwierdzono_9a=False,
        brak_kpir=True,
        brak_rejestru_vat=True,
        brak_daty_wystawienia=True,
        miesiac_zamkniety=False,
    )


def test_opis_odmowy_po_wysylce_nie_zaczyna_od_sukcesu() -> None:
    """Dekret i rejestr VAT są puste, a `nie_dokonczono` niesie numer KSeF. Pierwsze zdanie ma mówić, że księgowanie
    nie jest domknięte. Stary kod pisał „Dokończono księgowanie: nic nie wymagało dopisania”, więc asercje padają."""
    wynik = WynikDokonczeniaDekretacji(
        faktura=_faktura_fk(),
        dekret_id=None,
        rejestr_vat_id=None,
        nie_dokonczono="Faktura FK/2027/1 JEST w KSeF (numer KSeF 1122003017-20270410-1A2B3C400002-12).",
    )

    tekst = _opis_dokonczenia(wynik)

    assert tekst.startswith("Księgowanie NIE jest domknięte")
    assert "Dokończono" not in tekst
    assert "nic nie wymagało" not in tekst
    assert "NIE wszystko dokończone" in tekst


def test_opis_dokonczenia_z_dekretem_zostaje_sukcesem() -> None:
    """Dekret zapisany, a eksport bez błędu: zdanie o dokończeniu zostaje jak dotąd, z numerem dekretu."""
    wynik = WynikDokonczeniaDekretacji(faktura=_faktura_fk(), dekret_id=7, rejestr_vat_id=3)

    tekst = _opis_dokonczenia(wynik)

    assert tekst.startswith("Dokończono księgowanie: dekret 7, rejestr VAT id=3.")
    assert "NIE jest domknięte" not in tekst
