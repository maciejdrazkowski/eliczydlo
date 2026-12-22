"""Komunikaty odmów domenowych czytają limity i stawki z rejestru reguł.

Odmowa, która podaje limit albo stawkę wpisane na sztywno, po nowelizacji mówi
przepisem to, czego program już nie liczy. Każdy test podmienia regułę w rejestrze
i sprawdza, że tekst odmowy idzie za nią, a nie za literałem w kodzie.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.podatki import cit, cit_straty, rejestr_regul, skladki_spoleczne


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _podmien_wartosc(monkeypatch, klucz: str, wartosc: Decimal) -> None:
    nowe = tuple(replace(r, wartosc=wartosc) if r.klucz == klucz else r for r in rejestr_regul.REGULY)
    monkeypatch.setattr(rejestr_regul, "REGULY", nowe)


def test_mzp_brak_przychodu_podaje_limit_z_rejestru(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.ZUS_MZP_LIMIT_ROCZNEJ_BAZY, Decimal("130000"))

    with pytest.raises(PodatkiError) as blad:
        skladki_spoleczne.wylicz_podstawe_mzp(
            rok=2026,
            forma_opodatkowania="skala",
            dochod_roczny=Decimal("50000"),
            przychod_roczny=None,
            dni=365,
            skladki_w_kup=Decimal("0"),
            na_dzien=date(2026, 12, 31),
        )

    # Limit przychodu Małego ZUS Plus z art. 18c ust. 1 u.s.u.s., odczytany z rejestru: 130 000 zł.
    assert "(limit 130 000 zł)" in str(blad.value)


def test_mzp_przychod_ponad_limit_podaje_limit_z_rejestru(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.ZUS_MZP_LIMIT_ROCZNEJ_BAZY, Decimal("130000"))

    # W roku 365 dni limit jest równy pełnej kwocie z rejestru: 130 000 × 365 / 365 = 130 000 zł.
    with pytest.raises(PodatkiError) as blad:
        skladki_spoleczne.wylicz_podstawe_mzp(
            rok=2026,
            forma_opodatkowania="skala",
            dochod_roczny=Decimal("50000"),
            przychod_roczny=Decimal("200000"),
            dni=365,
            skladki_w_kup=Decimal("0"),
            na_dzien=date(2026, 12, 31),
        )

    assert "(130 000 zł proporcjonalnie do 365 dni" in str(blad.value)


def test_tekst_liczby_i_procentu_idzie_za_rejestrem(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY, Decimal("1250000"))
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, Decimal("0.049"))
    dzien = date(2026, 12, 16)

    # Liczba z tysiącami oddzielonymi spacją, procent z przecinkiem; 0,049 × 100 = 4,9.
    assert rejestr_regul.liczba_tekst(rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY, dzien) == "1 250 000"
    assert rejestr_regul.procent_tekst(rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, dzien) == "4,9"


def test_strata_cit_w_roku_podaje_udzial_z_rejestru(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, Decimal("0.4"))
    strata = cit_straty.Strata(id=1, rok_powstania=2026, kwota=Decimal("100000"))

    # 40% z 100 000 zł = 40 000 zł; odliczenie 60 000 zł przekracza limit roku.
    with pytest.raises(PodatkiError) as blad:
        cit_straty.sprawdz_odliczenie(strata, [], rok=2027, kwota=Decimal("60000"), jednorazowe=False)

    assert "(art. 7 ust. 5: w roku do 40% straty)" in str(blad.value)


def test_strata_cit_jednorazowo_podaje_limit_z_rejestru(monkeypatch):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY, Decimal("4000000"))
    strata = cit_straty.Strata(id=1, rok_powstania=2026, kwota=Decimal("6000000"))

    # Jednorazowo najwyżej 4 000 000 zł; 5 000 000 zł przekracza ten limit.
    with pytest.raises(PodatkiError) as blad:
        cit_straty.sprawdz_odliczenie(strata, [], rok=2027, kwota=Decimal("5000000"), jednorazowe=True)

    assert "(art. 7 ust. 5 pkt 2: jednorazowo do 4 000 000 zł)" in str(blad.value)


def test_profil_cit_bez_kartoteki_podaje_stawki_z_rejestru(monkeypatch, conn):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STAWKA_OBNIZONA, Decimal("0.07"))
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STAWKA_PODSTAWOWA, Decimal("0.23"))

    with pytest.raises(PodatkiError) as blad:
        cit.profil(conn, date(2027, 3, 1))

    assert "stawką 7% czy 23%." in str(blad.value)


def test_kartoteka_cit_bez_podstawy_podaje_stawke_z_rejestru(monkeypatch, conn):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STAWKA_OBNIZONA, Decimal("0.07"))

    with pytest.raises(NieprawidloweDaneError) as blad:
        cit.ustal_profil(
            conn,
            obowiazuje_od=date(2027, 1, 1),
            status_podatnika="maly",
            czestotliwosc_zaliczek="miesieczna",
            podstawa="   ",
        )

    assert "przy stawce 7%." in str(blad.value)


def test_stawka_cit_bez_potwierdzenia_podaje_stawke_z_rejestru(monkeypatch, conn):
    _podmien_wartosc(monkeypatch, rejestr_regul.CIT_STAWKA_OBNIZONA, Decimal("0.07"))
    cit.ustal_profil(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="uchwała testowa",
    )
    karta = cit.profil(conn, date(2027, 3, 1))
    okres = OkresObrotowy(
        id=1, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31), status="otwarty"
    )

    with pytest.raises(PodatkiError) as blad:
        cit.stawka_cit(
            conn,
            okres=okres,
            karta=karta,
            na_dzien=date(2027, 3, 1),
            poczatek_dzialalnosci=date(2027, 1, 1),
            zaliczka=True,
        )

    assert "nie ma potwierdzenia warunków stawki 7% (art. 19 ust. 1 pkt 2" in str(blad.value)
