"""Opis dokończenia na stronie po odmowie po wysyłce. Odmowa wraca wynikiem bez dekretu i rejestru, więc zdanie o
zapisie nie może zaczynać się od sukcesu."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from eliczydlo.uslugi.faktury import FakturaNiezaksiegowana, WynikDokonczenia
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


def test_opis_ponowionego_pdf_nie_mowi_o_niedomknieciu() -> None:
    """Dekret i rejestr VAT są w księgach od pierwszego dokończenia, a drugi raz padł tylko PDF. Zdanie nie może mówić,
    że księgowanie nie jest domknięte, ani że nie zapisano dekretu i rejestru, bo oba już są. Stary kod widział pusty
    `czesci` i pisał „Księgowanie NIE jest domknięte: nie zapisano ani dekretu, ani wiersza rejestru VAT.”"""
    faktura = replace(_faktura_fk(), brak_kpir=False, brak_rejestru_vat=False)
    wynik = WynikDokonczeniaDekretacji(
        faktura=faktura, dekret_id=None, rejestr_vat_id=None, nie_dokonczono="PDF nie powstał (brak certyfikatu)."
    )

    tekst = _opis_dokonczenia(wynik)

    assert not tekst.startswith("Księgowanie NIE jest domknięte")
    assert "nie zapisano ani dekretu" not in tekst
    assert tekst.startswith("Dokończono księgowanie: nic nie wymagało dopisania.")
    assert "NIE wszystko dokończone: PDF nie powstał" in tekst


def test_opis_brakujacego_rejestru_pokazuje_zapisane_i_mowi_o_niedomknieciu() -> None:
    """Dekret zapisany, rejestr VAT brakuje: księgowanie nie jest domknięte, a zdanie wymienia to, co zapisano.
    Stary kod, widząc niepusty `czesci`, pisał „Dokończono księgowanie: dekret 7.”, czyli mówił o sukcesie."""
    faktura = replace(_faktura_fk(), brak_kpir=False, brak_rejestru_vat=True)
    wynik = WynikDokonczeniaDekretacji(
        faktura=faktura, dekret_id=7, rejestr_vat_id=None, nie_dokonczono="rejestr VAT nie został zasilony."
    )

    tekst = _opis_dokonczenia(wynik)

    assert tekst.startswith("Księgowanie NIE jest domknięte. Zapisano: dekret 7.")


def test_opis_dekret_i_rejestr_zapisane_a_padl_pdf_nie_mowi_o_niedomknieciu() -> None:
    """Przed dokończeniem brakowało wpisu (dekretu) i rejestru VAT, a to wywołanie je zapisało. Potem padł PDF. Brak
    należy oceniać po tym, czego nie było przed wywołaniem i czego wywołanie nadal nie zapisało, a nie po stanie
    listy sprzed zapisu. Dekret 7 i rejestr 3 są w księgach, więc zdanie ma mówić o sukcesie z uwagą o PDF-ie.

    Ręcznie: brak dekretu i rejestru zostaje w `faktura` (stan przed wywołaniem), ale `dekret_id=7` i `rejestr_vat_id=3`
    pochodzą z tego wywołania. Stary kod czytał `faktura.brak_kpir` i wypisywał „Księgowanie NIE jest domknięte.
    Zapisano: dekret 7, rejestr VAT id=3.”, co mija się z prawdą, bo księgi są pełne."""
    faktura = replace(_faktura_fk(), brak_kpir=True, brak_rejestru_vat=True)
    wynik = WynikDokonczeniaDekretacji(
        faktura=faktura, dekret_id=7, rejestr_vat_id=3, nie_dokonczono="PDF nie powstał (brak certyfikatu)."
    )

    tekst = _opis_dokonczenia(wynik)

    assert tekst.startswith("Dokończono księgowanie: dekret 7, rejestr VAT id=3.")
    assert "NIE jest domknięte" not in tekst
    assert "NIE wszystko dokończone: PDF nie powstał" in tekst


def test_opis_brak_dekretu_przy_zapisanym_rejestrze_mowi_o_niedomknieciu() -> None:
    """Dekret nie powstał (brak wpisu w księgach spółki), a rejestr VAT tak. Brak dekretu został, więc księgowanie nie
    jest domknięte, a zdanie wymienia tylko to, co zapisano."""
    faktura = replace(_faktura_fk(), brak_kpir=True, brak_rejestru_vat=False)
    wynik = WynikDokonczeniaDekretacji(
        faktura=faktura, dekret_id=None, rejestr_vat_id=3, nie_dokonczono="dekret nie został zapisany."
    )

    tekst = _opis_dokonczenia(wynik)

    assert tekst.startswith("Księgowanie NIE jest domknięte. Zapisano: rejestr VAT id=3.")


def test_opis_jdg_wpis_kpir_zapisany_a_padl_pdf_nie_mowi_o_niedomknieciu() -> None:
    """JDG na KPiR: wpis KPiR i rejestr VAT zapisane przez wywołanie, potem PDF. Brak wpisu KPiR nie jest już brakiem,
    więc zdanie mówi o sukcesie z uwagą. Stary kod oceniał brak po `faktura.brak_kpir` i pisał „NIE jest domknięte”."""
    faktura = replace(_faktura_fk(), brak_kpir=True, brak_rejestru_vat=True)
    wynik = WynikDokonczenia(
        faktura=faktura,
        kpir_wpis_id=5,
        rejestr_vat_id=3,
        eksport=[],
        nie_dokonczono="PDF nie powstał (brak certyfikatu).",
    )

    tekst = _opis_dokonczenia(wynik)

    assert tekst.startswith("Dokończono księgowanie: wpis KPiR id=5, rejestr VAT id=3.")
    assert "NIE jest domknięte" not in tekst
