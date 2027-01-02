"""Reszty ulg na bazie SQLite: wpis kwot, odliczenia, cofnięcia, osoby i dostępność (przykłady R1-R11, R15-R17)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit import usluga_ulgi as usluga
from eliczydlo.moduly.pit.dane_ulgi import SposobUlgi, Ulga
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import ZEGAR_TESTOWY, baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "ulgi.sqlite")
    # Osoby testowe nie mają wierszy w tabeli osoba, więc klucz obcy tylko zapisuje numer.
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, '1234567890', '2020-01-01', '')")
    conn.commit()
    yield kontekst_testowy(conn)
    conn.close()


def _zapisz(
    k: Kontekst,
    ulga: Ulga = Ulga.BR,
    rok_powstania: int = 2025,
    rok_liczenia: int = 2025,
    kwota: str = "5000",
    dodatkowa: str = "0",
) -> int:
    return usluga.zapisz_kwote_ulgi(k, ulga, rok_powstania, rok_liczenia, None, Decimal(kwota), Decimal(dodatkowa))


def _obliczenie(k: Kontekst) -> int:
    o = Obliczenie(regula="pit.ulgi:test", dzien=date(2026, 12, 31), kwoty=(), ustalenia=(), wyniki=())
    return zapisz_obliczenie(k.conn, o, rodzaj="pit.ulga", okres=Okres.rok(2026), teraz=ZEGAR_TESTOWY.teraz())


def _firma(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Firma:
    cechy = Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.ZWOLNIONY)
    return Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),),
    )


# R1: reszta to kwota minus odliczenie z innego roku.
def test_reszta_po_odliczeniu_z_innego_roku(k: Kontekst) -> None:
    kwota_id = _zapisz(k)
    usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("2000"))
    (reszta,) = usluga.reszty_ulgi(k, Ulga.BR, 2027, None)
    assert reszta.reszta == Decimal("3000")
    assert reszta.wykorzystano == Decimal("2000")


# R2: własne odliczenie roku się nie liczy.
def test_wlasne_odliczenie_roku_sie_nie_liczy(k: Kontekst) -> None:
    kwota_id = _zapisz(k)
    usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("2000"))
    (reszta,) = usluga.reszty_ulgi(k, Ulga.BR, 2026, None)
    assert reszta.reszta == Decimal("5000")


# R3: ulga z tego samego roku co rok powstania nie wchodzi do reszt.
def test_reszty_roku_powstania_sa_puste(k: Kontekst) -> None:
    _zapisz(k)
    assert usluga.reszty_ulgi(k, Ulga.BR, 2025, None) == ()


# R4: odliczenie ponad resztę odmawia, a równe resztę przechodzi i zostawia zero.
def test_odliczenie_ponad_reszte_odmawia_a_rowne_przechodzi(k: Kontekst) -> None:
    kwota_id = _zapisz(k)
    usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("2000"))
    with pytest.raises(Odmowa) as blad:
        usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("3000.01"))
    assert blad.value.kod == "pit.ulga_za_duza"
    usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("3000.00"))
    (reszta,) = usluga.reszty_ulgi(k, Ulga.BR, 2027, None)
    assert reszta.reszta == Decimal("0")


# R5: kwotę z odliczeniem cofnąć nie wolno, dopóki odliczenie jest czynne.
def test_cofniecie_kwoty_z_czynnym_odliczeniem_odmawia(k: Kontekst) -> None:
    kwota_id = _zapisz(k)
    odliczenie_id = usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("2000"))
    with pytest.raises(Odmowa) as blad:
        usluga.cofnij_kwote_ulgi(k, kwota_id, "pomyłka")
    assert blad.value.kod == "pit.ulga_uzyta"
    usluga.cofnij_odliczenie_ulgi(k, odliczenie_id, "pomyłka")
    usluga.cofnij_kwote_ulgi(k, kwota_id, "pomyłka")


# R6: ta sama ulga, rok i osoba nie mogą być czynne dwa razy.
def test_dwa_takie_same_wpisy_odmawia(k: Kontekst) -> None:
    _zapisz(k)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k)
    assert blad.value.kod == "baza.jest_czynny"


# R7: każda osoba widzi tylko swoją kwotę.
def test_kazda_osoba_widzi_tylko_swoja_kwote(k: Kontekst) -> None:
    usluga.zapisz_kwote_ulgi(k, Ulga.BR, 2025, 2025, 1, Decimal("100"))
    usluga.zapisz_kwote_ulgi(k, Ulga.BR, 2025, 2025, 2, Decimal("200"))
    (reszta,) = usluga.reszty_ulgi(k, Ulga.BR, 2026, 1)
    assert reszta.kwota == Decimal("100")


# R8: kwota zero odmawia; spółka bez wspólnika i spółka z o.o. odmawiają przy podatniku roku.
def test_kwota_zero_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, kwota="0")
    assert blad.value.kod == "pit.ulga_kwota_niedodatnia"


def test_spolka_bez_wspolnika_i_spolka_zoo_odmawiaja(k: Kontekst) -> None:
    cywilna = replace(k, firma=_firma(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW))
    with pytest.raises(Odmowa) as blad:
        usluga.podatnik_roku(cywilna, 2026, None)
    assert blad.value.kod == "pit.ulga_wymaga_wspolnika"
    zoo = replace(k, firma=_firma(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT))
    with pytest.raises(Odmowa) as blad_zoo:
        usluga.podatnik_roku(zoo, 2026, None)
    assert blad_zoo.value.kod == "pit.ulga_nie_dla_spolki"


# R9: każdy kod ulgi i każdy sposób przechodzi przy zapisie.
def test_kazdy_kod_ulgi_i_kazdy_sposob_przechodzi(k: Kontekst) -> None:
    for ulga in Ulga:
        _zapisz(k, ulga=ulga, kwota="100")
    kwota_id = _zapisz(k, ulga=Ulga.BR, rok_powstania=2024, rok_liczenia=2024, kwota="1000")
    usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("100"), SposobUlgi.ZWROT, obliczenie_id=_obliczenie(k))
    usluga.zapisz_odliczenie_ulgi(
        k,
        kwota_id,
        2026,
        Decimal("100"),
        SposobUlgi.POMNIEJSZENIE_ZALICZEK,
        miesiac=Okres.miesiac(2026, 3),
        obliczenie_id=_obliczenie(k),
    )
    liczba_ulg = k.conn.execute("SELECT COUNT(DISTINCT ulga) FROM ulga_kwota").fetchone()[0]
    liczba_sposobow = k.conn.execute("SELECT COUNT(DISTINCT sposob) FROM ulga_odliczenie").fetchone()[0]
    assert liczba_ulg == 9
    assert liczba_sposobow == 2


# R10: pomniejszenie zaliczek w roku następnym odejmuje się od reszty.
def test_pomniejszenia_zaliczek_zmniejszaja_reszte(k: Kontekst) -> None:
    kwota_id = _zapisz(k, rok_powstania=2026, rok_liczenia=2026, kwota="100000")
    usluga.zapisz_odliczenie_ulgi(
        k,
        kwota_id,
        2027,
        Decimal("40000"),
        SposobUlgi.POMNIEJSZENIE_ZALICZEK,
        miesiac=Okres.miesiac(2027, 3),
        obliczenie_id=_obliczenie(k),
    )
    (reszta,) = usluga.reszty_ulgi(k, Ulga.BR, 2027, None)
    assert reszta.reszta == Decimal("60000")


# R11: rok liczenia przed rokiem powstania odmawia, poza termomodernizacją.
def test_rok_liczenia_przed_powstaniem_odmawia_poza_termomodernizacja(k: Kontekst) -> None:
    _zapisz(k, ulga=Ulga.TERMOMODERNIZACJA, rok_powstania=2026, rok_liczenia=2025)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, ulga=Ulga.BR, rok_powstania=2026, rok_liczenia=2025)
    assert blad.value.kod == "pit.ulga_rok_liczenia"
    _zapisz(k, ulga=Ulga.BR, rok_powstania=2026, rok_liczenia=2026)


# R15: odliczenie bez obliczenia przy zwrocie i z obliczeniem przy odliczeniu odrzuca CHECK bazy.
def test_zly_uklad_sposobu_i_obliczenia_odrzuca_baza(k: Kontekst) -> None:
    kwota_id = _zapisz(k)
    with pytest.raises(sqlite3.IntegrityError):
        usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("100"), SposobUlgi.ZWROT)
    with pytest.raises(sqlite3.IntegrityError):
        usluga.zapisz_odliczenie_ulgi(
            k, kwota_id, 2026, Decimal("100"), SposobUlgi.ODLICZENIE, obliczenie_id=_obliczenie(k)
        )


# R16: reszta dodatkowa to mniejsza z reszty i kwoty dodatkowej.
def test_dodatkowa_to_mniejsza_z_reszty_i_dodatkowej(k: Kontekst) -> None:
    kwota_id = _zapisz(k, kwota="5000", dodatkowa="2000")
    usluga.zapisz_odliczenie_ulgi(k, kwota_id, 2026, Decimal("4000"))
    (reszta,) = usluga.reszty_ulgi(k, Ulga.BR, 2027, None)
    assert reszta.reszta == Decimal("1000")
    assert reszta.dodatkowa == Decimal("1000")


# R16a: dodatkowa poza zakresem 0 do kwoty odmawia, a kwota równa całości przechodzi.
def test_dodatkowa_poza_zakresem_odmawia(k: Kontekst) -> None:
    for dodatkowa in ("5000.01", "-0.01"):
        with pytest.raises(Odmowa) as blad:
            _zapisz(k, kwota="5000", dodatkowa=dodatkowa)
        assert blad.value.kod == "pit.ulga_dodatkowa_za_duza"
    _zapisz(k, kwota="5000", dodatkowa="5000")


# R17: dostępność ulg i B+R według opodatkowania.
@pytest.mark.parametrize(
    ("forma", "ksiega", "opodatkowanie", "stan_ulg", "kod_ulg", "stan_br", "kod_br"),
    [
        (Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, Stan.LICZY, None, Stan.LICZY, None),
        (
            Forma.JDG,
            Ksiega.EWIDENCJA_RYCZALTU,
            Opodatkowanie.RYCZALT,
            Stan.LICZY,
            None,
            Stan.NIE_DOTYCZY,
            "pit.br_koszty_ryczalt",
        ),
        (Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, Stan.LICZY, None, Stan.LICZY, None),
        (
            Forma.SPOLKA_ZOO,
            Ksiega.KSIEGI_RACHUNKOWE,
            Opodatkowanie.CIT,
            Stan.NIE_DOTYCZY,
            "pit.ulga_nie_dla_spolki",
            Stan.NIE_DOTYCZY,
            "pit.br_koszty_spolka",
        ),
    ],
)
def test_dostepnosc_ulg_i_br(
    k: Kontekst,
    forma: Forma,
    ksiega: Ksiega,
    opodatkowanie: Opodatkowanie,
    stan_ulg: Stan,
    kod_ulg: str | None,
    stan_br: Stan,
    kod_br: str | None,
) -> None:
    dzien = date(2026, 12, 31)
    firma = replace(k, firma=_firma(forma, ksiega, opodatkowanie))
    ulgi = usluga.dostepnosc_ulg(firma, dzien)
    br = usluga.dostepnosc_br(firma, dzien)
    assert ulgi.stan is stan_ulg
    assert br.stan is stan_br
    assert (ulgi.odmowa.kod if ulgi.odmowa else None) == kod_ulg
    assert (br.odmowa.kod if br.odmowa else None) == kod_br
